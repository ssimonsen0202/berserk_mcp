"""Normalized Berserk schema snapshots and compact schema context.

This module is stdlib-only and contains no subprocess execution. The caller
supplies a ``fetcher`` that returns raw ``.show tables``, ``getschema``,
``fieldstats``, and structural sample text. Cache files contain only schema
metadata, safe field names, and bounded examples; raw log bodies are never
stored.
"""

import difflib
import hashlib
import json
import re
import threading
from datetime import datetime, UTC
from pathlib import Path

import _store


DEFAULT_TTL_SECONDS = 3600
MAX_EXAMPLES_PER_FIELD = 3
MAX_EXAMPLE_CHARS = 80
MAX_CONTEXT_CHARS = 12000

_LOCK = threading.RLock()


def _now_iso():
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _safe_example(value):
    text = str(value or "").strip()
    if not text:
        return ""
    if re.search(r"(?i)(secret|token|password|api[_-]?key|bearer\s+[a-z0-9._-]+)", text):
        return ""
    if any(ord(c) < 32 for c in text):
        return ""
    return text[:MAX_EXAMPLE_CHARS]


_COLUMN_NAME_RE = re.compile(r"^\$?[A-Za-z_][A-Za-z0-9_]*$")
# Keys may start with a digit; junk numbers are kept out by requiring a
# resource/attributes prefix (_BAG_PATH_RE), not by this pattern.
_FIELD_KEY_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,79}$")
_BAG_PATH_RE = re.compile(
    r"\b(resource|attributes)(?:\[\s*['\"]([^'\"]{1,80})['\"]\s*\]|\.([A-Za-z_][A-Za-z0-9._-]{0,79}))"
)

# Top-level OTLP fields every Berserk table carries. getschema lists only the
# columns it has seen materialised, so these are added once getschema answers.
BUILTIN_COLUMNS = {
    "$raw": "dynamic",
    "timestamp": "datetime",
    "ingest_time": "datetime",
    "start_time": "datetime",
    "end_time": "datetime",
    "body": "string",
    "severity_text": "string",
    "severity_number": "long",
    "metric_name": "string",
    "value": "real",
    "trace_id": "string",
    "span_id": "string",
    "parent_span_id": "string",
    "span_name": "string",
    "duration": "timespan",
    "status_code": "string",
    "resource": "dynamic",
    "attributes": "dynamic",
}


def _json_table_rows(raw):
    """Return rows as dicts from ``bzrk --json`` output, or None if not JSON."""
    text = str(raw or "").strip()
    if not text.startswith("{"):
        return None
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    rows = []
    for table in parsed.get("Tables", parsed.get("tables")) or []:
        schema = table.get("schema") or {}
        names = [str(c.get("name", "")) for c in schema.get("columns") or []]
        for row in table.get("rows") or []:
            if isinstance(row, list):
                rows.append(dict(zip(names, row, strict=False)))
    return rows


def _text_rows(raw):
    """Split a bzrk text table into token lists, dropping headers and the row index."""
    for line in str(raw or "").splitlines():
        line = line.strip()
        if not line or line.startswith(("==", "-", "|", "#")):
            continue
        parts = re.split(r"\s+", line)
        if len(parts) > 2 and parts[0].isdigit():
            parts = parts[1:]  # bzrk 2026-08-19 prints a row-index column
        yield parts


def _parse_getschema(raw):
    columns = {}
    rows = _json_table_rows(raw)
    if rows is not None:
        for row in rows:
            name, typ = str(row.get("ColumnName") or ""), str(row.get("ColumnType") or "dynamic")
            if _COLUMN_NAME_RE.match(name):
                columns[name] = {"type": typ.lower(), "nullable": True}
        return columns
    for parts in _text_rows(raw):
        if len(parts) < 2 or parts[0].lower().startswith(("column", "name")):
            continue
        # Old format: "name type". Current format: "name ordinal DataType ColumnType".
        name, typ = parts[0].strip("|"), (parts[-1] if len(parts) >= 4 else parts[1]).strip("|")
        if _COLUMN_NAME_RE.match(name):
            columns[name] = {"type": typ.lower(), "nullable": True}
    return columns


def _extract_bracketed_keys(raw, label):
    rows = _json_table_rows(raw)
    if rows is not None:
        column = "resource_keys" if label == "resource" else "attribute_keys"
        keys = []
        for row in rows:
            for token in row.get(column) or []:
                token = str(token)
                if _FIELD_KEY_RE.match(token) and token not in keys:
                    keys.append(token)
        return keys
    keys = []
    for line in str(raw or "").splitlines():
        if label and label not in line:
            continue
        for bracketed in re.findall(r"\[([^\]]+)\]", line):
            for token in re.findall(r"['\"]([^'\"]+)['\"]", bracketed):
                if _FIELD_KEY_RE.match(token) and token not in keys:
                    keys.append(token)
    return keys


def _bag_key(path):
    """Return the key inside ``resource['k']`` / ``resource.k``, or None."""
    match = _BAG_PATH_RE.search(str(path or ""))
    if not match:
        return None
    key = match.group(2) or match.group(3)
    return key if _FIELD_KEY_RE.match(key) else None


def _examples(values, path):
    examples = []
    for ex in values:
        safe = _safe_example(ex)
        if safe and safe != path and safe not in examples:
            examples.append(safe)
        if len(examples) >= MAX_EXAMPLES_PER_FIELD:
            break
    return examples


def _parse_fieldstats(raw, prefix="resource"):
    fields = {}
    rows = _json_table_rows(raw)
    if rows is not None:
        for row in rows:
            key = _bag_key(row.get("AttributePath"))
            if key:
                hint = row.get("Hint")
                fields[key] = {
                    "type": str(row.get("Type") or "string").lower(),
                    "examples": _examples(hint if isinstance(hint, list) else [], key),
                }
        return fields
    for line in str(raw or "").splitlines():
        # Only bag-qualified paths count; never bare numbers or versions.
        key = _bag_key(line)
        if not key:
            continue
        fields[key] = {"type": "string", "examples": _examples(re.findall(r"['\"]([^'\"]{1,120})['\"]", line), key)}
    return fields


def _merge_field(fields, key, typ="string", examples=None):
    if not key or not _FIELD_KEY_RE.match(key):
        return
    item = fields.setdefault(key, {"type": typ, "examples": []})
    if typ and item.get("type") == "string":
        item["type"] = typ
    for ex in examples or []:
        safe = _safe_example(ex)
        if safe and safe not in item["examples"]:
            item["examples"].append(safe)
        item["examples"] = item["examples"][:MAX_EXAMPLES_PER_FIELD]


def normalize_snapshot(
    table="default",
    tables_text="",
    getschema_text="",
    fieldstats_text="",
    sample_text="",
    supported_idioms=None,
    source_status="fresh",
):
    columns = _parse_getschema(getschema_text)
    if columns:
        for name, typ in BUILTIN_COLUMNS.items():
            columns.setdefault(name, {"type": typ, "nullable": True})
    resource_fields = {}
    attribute_fields = {}
    for key, val in _parse_fieldstats(fieldstats_text, "resource").items():
        _merge_field(resource_fields, key, val.get("type", "string"), val.get("examples", []))
    for key in _extract_bracketed_keys(sample_text, "resource"):
        _merge_field(resource_fields, key)
    for key in _extract_bracketed_keys(sample_text, "attribute"):
        _merge_field(attribute_fields, key)
    idioms = sorted(set(supported_idioms or ["tail", "take", "top", "summarize", "make-series", "fieldstats"]))
    snapshot = {
        "table": str(table or "default"),
        "schema_hash": "",
        "fetched_at": _now_iso(),
        "columns": dict(sorted(columns.items())),
        "resource_fields": dict(sorted(resource_fields.items())),
        "attribute_fields": dict(sorted(attribute_fields.items())),
        "supported_idioms": idioms,
        "source_status": source_status,
    }
    snapshot["schema_hash"] = schema_hash(snapshot)
    return snapshot


def schema_hash(snapshot):
    normalized = {
        "table": snapshot.get("table"),
        "columns": snapshot.get("columns", {}),
        "resource_fields": snapshot.get("resource_fields", {}),
        "attribute_fields": snapshot.get("attribute_fields", {}),
        "supported_idioms": snapshot.get("supported_idioms", []),
    }
    encoded = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def schema_fields(snapshot):
    fields = set(snapshot.get("columns", {}).keys())
    for key in snapshot.get("resource_fields", {}):
        fields.add(f"resource['{key}']")
        fields.add(f"resource.{key}")
        fields.add(key)
    for key in snapshot.get("attribute_fields", {}):
        fields.add(f"attributes['{key}']")
        fields.add(f"attributes.{key}")
        fields.add(key)
    return fields


def suggest_field(name, snapshot, limit=3):
    target = str(name or "")
    choices = []
    for key in snapshot.get("columns", {}):
        choices.append(key)
    for key in snapshot.get("resource_fields", {}):
        choices.append(f"resource['{key}']")
    for key in snapshot.get("attribute_fields", {}):
        choices.append(f"attributes['{key}']")
    aliases = {
        "$time": "timestamp",
        "time": "timestamp",
        "service": "resource['service.name']",
        "service_name": "resource['service.name']",
        "host": "resource['host.name']",
        "host_name": "resource['host.name']",
        "container": "resource['container.name']",
        "container_name": "resource['container.name']",
    }
    ranked = []
    if target in aliases and aliases[target] in choices:
        ranked.append(aliases[target])
    comparable = {
        c: c.replace("resource['", "").replace("attributes['", "").replace("']", "").replace(".", "_") for c in choices
    }
    for match in difflib.get_close_matches(target, list(comparable.values()), n=limit * 3, cutoff=0.55):
        for choice, comp in comparable.items():
            if comp == match and choice not in ranked:
                ranked.append(choice)
    return ranked[:limit]


def schema_context(snapshot, max_chars=MAX_CONTEXT_CHARS):
    lines = [
        "Berserk schema is evidence, not a suggestion. Use only fields listed below.",
        "Rows: " + str(snapshot.get("table", "default")),
    ]
    cols = [
        f"{k}:{v.get('type', 'unknown')}"
        for k, v in sorted(snapshot.get("columns", {}).items())
        if k not in {"body", "$raw"}
    ]
    if cols:
        lines.append("Fields: " + ", ".join(cols))
    res = [f"{k}:{v.get('type', 'string')}" for k, v in sorted(snapshot.get("resource_fields", {}).items())]
    if res:
        lines.append("resource paths: " + ", ".join(res))
    attrs = [f"{k}:{v.get('type', 'string')}" for k, v in sorted(snapshot.get("attribute_fields", {}).items())]
    if attrs:
        lines.append("attribute paths: " + ", ".join(attrs))
    idioms = snapshot.get("supported_idioms") or []
    if idioms:
        lines.append("supported idioms: " + ", ".join(idioms))
    lines.append("Aliases: service -> resource['service.name']; host -> resource['host.name'].")
    lines.append("Rules: time comes from --since; filter before aggregation; bound results; do not invent fields.")
    lines.append("schema_hash: " + str(snapshot.get("schema_hash", "")))
    text = "\n".join(lines)
    # Defensive scrub: no raw bodies/secrets in context.
    text = re.sub(r"(?i)(password|secret|token|api[_-]?key)[^\n,;]*", "[redacted]", text)
    return text[:max_chars]


def _cache_file(config_dir, table):
    return Path(config_dir) / f"schema_snapshot_{re.sub(r'[^A-Za-z0-9_.-]+', '_', table)}.json"


def _read_cache(path):
    data = _store.load_json_dict(path)
    return data or None


def _write_cache(path, snapshot):
    _store.atomic_write_json(path, snapshot, private=True, sort_keys=True)


def _fresh(snapshot, ttl_seconds):
    try:
        fetched = datetime.fromisoformat(str(snapshot.get("fetched_at", "")))
        return (datetime.now(UTC) - fetched).total_seconds() <= ttl_seconds
    except (TypeError, ValueError):
        return False


def get_schema_snapshot(
    *, force=False, table="default", config_dir=None, ttl_seconds=DEFAULT_TTL_SECONDS, fetcher=None
):
    """Return a bounded normalized snapshot; refresh when stale."""
    config_dir = config_dir or (Path.home() / ".config" / "berserk-mcp")
    path = _cache_file(config_dir, table)
    with _LOCK:
        cached = _read_cache(path)
        if cached and not cached.get("columns"):
            cached = None  # an empty snapshot is a failed read, not a schema
        if cached and not force and _fresh(cached, ttl_seconds):
            cached = dict(cached)
            cached["source_status"] = cached.get("source_status") or "fresh"
            return cached
        if fetcher is None:
            if cached:
                cached = dict(cached)
                cached["source_status"] = "stale"
                return cached
            return normalize_snapshot(table=table, source_status="unavailable")
        try:
            raw = fetcher()
            snapshot = normalize_snapshot(
                table=table,
                tables_text=raw.get("tables", ""),
                getschema_text=raw.get("getschema", ""),
                fieldstats_text=raw.get("fieldstats", ""),
                sample_text=raw.get("sample", ""),
                supported_idioms=raw.get("supported_idioms"),
                source_status="fresh",
            )
            if not snapshot["columns"]:
                raise ValueError("getschema returned no columns")
            _write_cache(path, snapshot)
            return snapshot
        except Exception:
            if cached:
                cached = dict(cached)
                cached["source_status"] = "stale"
                return cached
            return normalize_snapshot(table=table, source_status="unavailable")
