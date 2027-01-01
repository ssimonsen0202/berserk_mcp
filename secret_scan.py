"""Secret detection, output redaction, and aggregate Berserk audits."""

from collections import defaultdict
import ipaddress
import json
import math
import re

import _tag_guard

_bzrk_search = None
_table = None

MAX_MATCHES = 100
ALL_PII_TYPES = frozenset({"email", "ipv4", "ipv6", "credit_card"})


class AuditParseError(ValueError):
    """Raised when audit response cannot be fully decoded as a supported format."""


# Ordered most-specific-first. Later matches never replace an earlier overlap.
# Private keys are matched by _private_key_matches (a linear scan), not a regex:
# a BEGIN...END regex backtracks quadratically over many unterminated markers.
_SECRET_PATTERNS = (
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("aws_secret", re.compile(r"(?i)\baws[_ -]?secret(?:[_ -]?(?:access)?[_ -]?key)?\s*[=:]\s*[A-Za-z0-9+/]{40}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("github_token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,255}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("api_key", re.compile(r"\bsk-[A-Za-z0-9-]{20,}\b")),
    ("bearer", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._-]{20,}\b")),
    (
        "authorization",
        re.compile(
            r"(?i)\b(?:proxy-)?authorization[ \t]*[=:][ \t]*[\"']?(?:basic|digest|ntlm|negotiate)[ \t]+[^\r\n]+"
        ),
    ),
)
# A credential key, bare or quoted, with an optional dotted/underscored/dashed
# prefix: password, "db_password", client_secret, X-Api-Key,
# spring.datasource.password. The key must end the name, so "tokens",
# "max_tokens" and "password_policy" do not match. The value is found by
# _credential_matches, not by this pattern.
_CREDENTIAL_KEYS = (
    r"password|passwd|pwd|passphrase|secret|token|credentials?"
    r"|(?:api|access|secret|private|signing|encryption|client)[_-]?key"
)
_CREDENTIAL_KEY = re.compile(
    r"(?i)(?<![\w./-])(?P<q>[\"']?)(?:[A-Za-z0-9]+[_.-])*(?P<key>" + _CREDENTIAL_KEYS + r")(?P=q)[ \t]*[=:][ \t]*"
)
# Opening quote -> pattern for the body up to (not including) the closing
# quote. ASCII quotes honour backslash escapes; typographic quotes have none.
# One alternative per character: no backtracking.
_QUOTED_BODY = {
    '"': re.compile(r'(?:[^"\\]|\\.)*', re.DOTALL),
    "'": re.compile(r"(?:[^'\\]|\\.)*", re.DOTALL),
    "`": re.compile(r"[^`]*"),
    "“": re.compile(r"[^”“]*"),
    "„": re.compile(r"[^”“]*"),
    "‘": re.compile(r"[^’]*"),
    "«": re.compile(r"[^»]*"),
}
# A value that spans lines (a quoted value with line breaks, an unterminated
# quote, a YAML block scalar) is redacted in full up to this size. Past it, the
# whole input fails closed: a partial redaction would leak the tail.
MAX_MULTILINE_VALUE_CHARS = 65536
# After a quoted key (JSON/YAML), a bare scalar ends at , } ] or the line end.
_STRUCTURED_BARE_VALUE = re.compile(r"[^,}\]\r\n]*")
# After a bare key, the value runs to the end of the line, but stops before a
# following logfmt field (" user=bob"), so one key does not swallow a record.
_LINE_BARE_VALUE = re.compile(r"(?:(?![ \t]+[A-Za-z_][\w.-]*=)[^\r\n])*")
# A bare value that is one of these is a setting, not a secret
# ("persist-credentials: false", "password": null).
_NON_SECRET_SCALARS = frozenset({"true", "false", "null", "none", "nil", "~", "yes", "no"})
# A trailing YAML comment is ignored when checking for such a value.
_TRAILING_COMMENT = re.compile(r"[ \t]+#.*\Z", re.DOTALL)
# Nothing but a YAML block indicator (| > |- >+ |2) or a comment after the key.
_BLOCK_INDICATOR = re.compile(r"[ \t]*(?:[|>][0-9+-]{0,2})?[ \t]*(?:#[^\r\n]*)?(?=\r?\n|\Z)")
_PEM_BEGIN = re.compile(r"-----BEGIN ((?:[A-Z]+ )?PRIVATE KEY)-----")
_PEM_END_PREFIX = "-----END "
MAX_PRIVATE_KEY_MARKERS = 100
_ENTROPY_TOKEN = re.compile(r"\b[A-Za-z0-9_+/=-]{20,}\b")
_EMAIL = re.compile(r"\b[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
_IPV6_CANDIDATE = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:])")
_CARD_CANDIDATE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")

# Operators can extend this list locally with (type_name, compiled_regex).
EXTRA_PII_PATTERNS = []


# Telemetry-derived text (service names, timestamps, backend error text) is
# fenced before it reaches the model. berserk_mcp configures the package's
# fence; until then this default fences too, so an unconfigured module fails
# closed rather than passing telemetry through as trusted prose.
_UNTRUSTED_TAG_RE = _tag_guard.tag_pattern("untrusted_log_data")


def _default_fence(text):
    body = _tag_guard.neutralize(str(text), _UNTRUSTED_TAG_RE, "untrusted_log_data")
    return f"<untrusted_log_data>{body}</untrusted_log_data>"


_fence = _default_fence


def _fence_label(text):
    """Fence a telemetry-derived label. The package fence leaves exact server
    sentinels such as "(no rows)" unfenced; a label that equals one is still
    telemetry, so fall back to the default fence."""
    fenced = _fence(text)
    return fenced if fenced != text else _default_fence(text)


def configure(bzrk_search, table, fence=None):
    global _bzrk_search, _table, _fence
    _bzrk_search = bzrk_search
    _table = table
    _fence = fence or _default_fence


def _entropy(value):
    if not value:
        return 0.0
    counts = defaultdict(int)
    for char in value:
        counts[char] += 1
    length = float(len(value))
    return -sum((count / length) * math.log2(count / length) for count in counts.values())


def _luhn(value):
    digits = [int(c) for c in value if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    parity = len(digits) % 2
    for index, digit in enumerate(digits):
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def _credential_type(match):
    key = match.group("key").lower().replace("-", "_")
    if key in {"password", "passwd", "pwd", "passphrase"}:
        return "password"
    if key.endswith("key") and not key.endswith("_key"):
        key = key[:-3] + "_key"  # signingKey -> signing_key, apikey -> api_key
    if key == "credentials":
        return "credential"
    return key


def _pii_matches(text, pii_types):
    if "email" in pii_types:
        for match in _EMAIL.finditer(text):
            yield match.start(), match.end(), "email"
    if "ipv4" in pii_types:
        for match in _IPV4.finditer(text):
            try:
                ipaddress.IPv4Address(match.group(0))
            except ipaddress.AddressValueError:
                continue
            yield match.start(), match.end(), "ipv4"
    if "ipv6" in pii_types:
        for match in _IPV6_CANDIDATE.finditer(text):
            value = match.group(0)
            if not value or value == ":":
                continue
            try:
                ipaddress.IPv6Address(value)
            except ipaddress.AddressValueError:
                continue
            yield match.start(), match.end(), "ipv6"
    if "credit_card" in pii_types:
        for match in _CARD_CANDIDATE.finditer(text):
            if _luhn(match.group(0)):
                yield match.start(), match.end(), "credit_card"
    for pii_type, pattern in EXTRA_PII_PATTERNS:
        if pii_type in pii_types:
            for match in pattern.finditer(text):
                if match.end() <= match.start():
                    # A zero-width match (e.g. a lookahead) would insert a marker
                    # and leave the value in place: fail the input closed instead.
                    raise _RedactionLimit("invalid_extension_match")
                yield match.start(), match.end(), pii_type


class _RedactionLimit(Exception):
    """Raised inside candidate generation to fail the whole input closed."""


def _private_key_matches(text):
    """Linear replacement for the old BEGIN...END regex.

    After one failed search for any END marker, nothing later can match, so the
    scan stops. Past MAX_PRIVATE_KEY_MARKERS markers the input fails closed, so
    many distinct unterminated labels cannot force repeated full scans."""
    pos = 0
    for count, begin in enumerate(_PEM_BEGIN.finditer(text), 1):
        if count > MAX_PRIVATE_KEY_MARKERS:
            raise _RedactionLimit("too_many_private_key_markers")
        if begin.start() < pos:
            continue
        if text.find(_PEM_END_PREFIX, begin.end()) == -1:
            return
        end_marker = f"-----END {begin.group(1)}-----"
        end = text.find(end_marker, begin.end())
        if end == -1:
            continue
        pos = end + len(end_marker)
        yield begin.start(), pos, "private_key"


def _line_end(text, pos):
    end = text.find("\n", pos)
    return len(text) if end == -1 else end


def _block_end(text, pos, key_indent):
    """End of the lines after `pos` that are blank or indented deeper than the
    key: a YAML block scalar or an indented continuation. A block larger than
    MAX_MULTILINE_VALUE_CHARS fails the whole input closed."""
    end = pos
    while end < len(text):
        start = end + 1
        stop = _line_end(text, start)
        line = text[start:stop]
        body = line.lstrip(" \t")
        if body.strip() and len(line) - len(body) <= key_indent:
            break
        end = stop
        if end - pos > MAX_MULTILINE_VALUE_CHARS:
            raise _RedactionLimit("multiline_value_too_large")
    return end


def _quoted_value_end(text, start, close):
    """End of a quoted value that opens at `start` and whose body scan
    stopped at `close`. On one line the value runs to its closing quote. Across
    lines it runs to the closing quote, or, with none, to the end of the text,
    if that is within MAX_MULTILINE_VALUE_CHARS; past that the whole input
    fails closed."""
    if close < len(text) and text.find("\n", start, close) == -1:
        return close + 1
    end = close + 1 if close < len(text) else len(text)
    if end - start > MAX_MULTILINE_VALUE_CHARS:
        raise _RedactionLimit("multiline_value_too_large")
    return end


def _credential_matches(text):
    """Credential keys with their whole value removed.

    - Quoted value: to the closing quote, across lines if need be; an
      unterminated quote runs to the end of the text (redacting too much beats
      leaking a tail). See _quoted_value_end for the size limit.
    - Nothing after the key but a YAML block indicator or a comment: the
      following lines indented deeper than the key.
    - Bare value after a quoted key: to , } ] or the line end.
    - Bare value after a bare key: to the line end, or to the next logfmt field.
    - A bare true/false/null-style value (optionally with a trailing YAML
      comment) is a setting and is left alone.

    Keys inside an already matched value are skipped, except that keys on the
    later lines of a multi-line quoted value are still scanned. Such a key's
    body scan stops at the next key's opening quote, or at the end of the text
    within MAX_MULTILINE_VALUE_CHARS, so the pass stays near-linear."""
    pos = 0
    for key in _CREDENTIAL_KEY.finditer(text):
        if key.start() < pos:
            continue
        start = key.end()
        quote = text[start : start + 1]
        body = _QUOTED_BODY.get(quote)
        if body is not None:
            end = _quoted_value_end(text, start, body.match(text, start + 1).end())
            # A quote on a later line may open another key's value rather than
            # close this one, so keys on later lines are still scanned; the
            # overlapping spans are merged by redact().
            resume = min(end, _line_end(text, start))
        elif _BLOCK_INDICATOR.match(text, start):
            line_start = text.rfind("\n", 0, key.start()) + 1
            prefix = text[line_start : key.start()]
            key_indent = len(prefix) - len(prefix.lstrip(" \t"))
            end = _block_end(text, _line_end(text, start), key_indent)
            if not text[_line_end(text, start) : end].strip():
                continue
            resume = end
        else:
            pattern = _STRUCTURED_BARE_VALUE if key.group("q") else _LINE_BARE_VALUE
            value = pattern.match(text, start).group(0).rstrip()
            if not value or _TRAILING_COMMENT.sub("", value).lower() in _NON_SECRET_SCALARS:
                continue
            end = start + len(value)
            resume = end
        pos = resume
        yield key.start(), end, _credential_type(key)


def _candidate_matches(text, include_entropy, pii_types):
    yield from _private_key_matches(text)
    for secret_type, pattern in _SECRET_PATTERNS:
        for match in pattern.finditer(text):
            yield match.start(), match.end(), secret_type
    yield from _credential_matches(text)
    if include_entropy:
        for match in _ENTROPY_TOKEN.finditer(text):
            value = match.group(0)
            if _entropy(value) >= 4.0:
                yield match.start(), match.end(), "high_entropy"
    yield from _pii_matches(text, pii_types)


MAX_REDACT_CHARS = 1_000_000
MAX_REDACT_CANDIDATES = 50_000


LIMIT_MARKER = "[REDACTED:redaction_limit]"
_LIMIT_REASONS = frozenset(
    {
        "input_too_large",
        "too_many_matches",
        "too_many_private_key_markers",
        "invalid_extension_match",
        "multiline_value_too_large",
    }
)


def _limit_result(reason):
    return (
        LIMIT_MARKER,
        [{"type": reason, "count": 1, "first_offset": 0}],
    )


def redact(text, include_entropy=False, pii_types=ALL_PII_TYPES):
    """Return (redacted text, aggregate findings) without retaining values.

    Uses a sort-merge-join pipeline with explicit bounds. If input exceeds
    MAX_REDACT_CHARS or candidates exceed MAX_REDACT_CANDIDATES, the entire
    input is replaced with a fail-closed marker — no partial original is
    ever returned.
    """
    original = str(text or "")
    if len(original) > MAX_REDACT_CHARS:
        return _limit_result("input_too_large")

    enabled_pii = frozenset(pii_types or ())
    candidates = []
    try:
        for order, (start, end, finding_type) in enumerate(_candidate_matches(original, include_entropy, enabled_pii)):
            if order >= MAX_REDACT_CANDIDATES:
                return _limit_result("too_many_matches")
            candidates.append((start, end, finding_type, order))
    except _RedactionLimit as limit:
        return _limit_result(str(limit))

    candidates.sort(key=lambda c: (c[0], c[1]))

    merged = []
    for start, end, finding_type, order in candidates:
        if merged and start < merged[-1][1]:
            prev_start, prev_end, prev_type, prev_order = merged[-1]
            merged[-1] = (
                prev_start,
                max(prev_end, end),
                prev_type if prev_order <= order else finding_type,
                min(prev_order, order),
            )
        else:
            merged.append((start, end, finding_type, order))

    pieces = []
    cursor = 0
    summary = {}
    for start, end, finding_type, _order in merged:
        pieces.append(original[cursor:start])
        pieces.append(f"[REDACTED:{finding_type}]")
        cursor = end
        item = summary.setdefault(
            finding_type,
            {
                "type": finding_type,
                "count": 0,
                "first_offset": start,
            },
        )
        item["count"] += 1
        item["first_offset"] = min(item["first_offset"], start)
    pieces.append(original[cursor:])
    clean = "".join(pieces)

    findings = sorted(summary.values(), key=lambda item: (item["first_offset"], item["type"]))
    return clean, findings


def apply_output_filter(text, mode="flag", include_entropy=False, pii_types=()):
    mode = str(mode or "flag").strip().lower()
    if mode == "off":
        return str(text or "")
    clean, findings = redact(text, include_entropy=include_entropy, pii_types=pii_types)
    if not findings:
        return str(text or "")
    if mode == "redact":
        return clean
    count = sum(item["count"] for item in findings)
    types = ", ".join(sorted(item["type"] for item in findings))
    banner = (
        f"⚠ {count} potential secrets detected in this result "
        f"(types: {types}) - source logs should be scrubbed at ingest."
    )
    return banner + "\n" + str(text or "")


def _audit_query():
    return (
        f"{_table} | where isnotnull(body) "
        f"| project service=tostring(resource['service.name']), ts=timestamp, body=tostring(body) "
        f"| tail 2000"
    )


def _normalize_audit_record(value):
    """Validate and normalize one audit record. Raises AuditParseError on invalid shape."""
    if not isinstance(value, dict):
        raise AuditParseError("row_not_object")
    if "body" not in value:
        raise AuditParseError("row_missing_body")
    if "service" not in value:
        raise AuditParseError("row_missing_service")
    if "ts" not in value and "timestamp" not in value:
        raise AuditParseError("row_missing_timestamp")
    return {
        "service": str(value.get("service") or "(unknown)"),
        "ts": str(value.get("ts") or value.get("timestamp") or ""),
        "body": str(value.get("body") or ""),
    }


def _require_complete(parsed):
    """Since Berserk 1.1.13 a reply can succeed with parts missing. Rows that
    were never read must not count as clean ones."""
    if parsed.get("partial_failures") or ("tables" in parsed and parsed.get("status") != "complete"):
        raise AuditParseError("incomplete_result")


def _json_records(parsed):
    """Extract and validate rows from a whole-document JSON value.

    Raises AuditParseError on any unrecognized or structurally invalid shape.
    Returns a list of validated audit-record dicts on success.
    """
    if isinstance(parsed, list):
        return [_normalize_audit_record(item) for item in parsed]

    if not isinstance(parsed, dict):
        raise AuditParseError("unsupported_shape")

    _require_complete(parsed)
    tables = parsed.get("Tables", parsed.get("tables"))
    if isinstance(tables, list):
        if not tables:
            raise AuditParseError("malformed_tables")
        if len(tables) != 1:
            raise AuditParseError("multiple_tables")
        table = tables[0]
        if not isinstance(table, dict):
            raise AuditParseError("malformed_tables")
        schema = table.get("schema")
        if not isinstance(schema, dict):
            raise AuditParseError("malformed_tables_schema")
        columns_raw = schema.get("columns")
        if not isinstance(columns_raw, list):
            raise AuditParseError("malformed_tables_columns")
        columns = []
        for c in columns_raw:
            if not isinstance(c, dict) or not c.get("name") or not isinstance(c["name"], str):
                raise AuditParseError("malformed_tables_column_entry")
            columns.append(c["name"])
        if len(columns) != len(set(columns)):
            raise AuditParseError("duplicate_column_names")
        rows = table.get("rows")
        if not isinstance(rows, list):
            raise AuditParseError("malformed_tables_rows")
        result = []
        for row in rows:
            if not isinstance(row, list):
                raise AuditParseError("tables_row_not_list")
            if len(row) != len(columns):
                raise AuditParseError("tables_row_length_mismatch")
            result.append(_normalize_audit_record(dict(zip(columns, row, strict=False))))
        return result

    for key in ("rows", "data", "results", "records"):
        if key in parsed:
            value = parsed[key]
            if not isinstance(value, list):
                raise AuditParseError("wrapper_value_not_list")
            return [_normalize_audit_record(item) for item in value]

    if "body" in parsed and "service" in parsed:
        return [_normalize_audit_record(parsed)]

    raise AuditParseError("unsupported_shape")


def _parse_audit_rows(text):
    """Return a fully validated list of audit records or raise AuditParseError.

    A successful return of [] means the input was validly empty (e.g. "(no rows)"
    or a zero-row Tables response with valid schema). Any unrecognized, malformed,
    or truncated input raises rather than returning an ambiguous empty list.
    """
    whole = str(text or "").strip()
    if not whole or whole == "(no rows)":
        return []

    if whole[0] in "[{":
        try:
            parsed = json.loads(whole)
        except json.JSONDecodeError:
            pass
        else:
            return _json_records(parsed)

        lines = [line for line in whole.splitlines() if line.strip()]
        jsonl_candidate = all(line.lstrip().startswith("{") for line in lines)
        if not jsonl_candidate:
            raise AuditParseError("malformed_json")

        rows = []
        for line in lines:
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise AuditParseError("malformed_jsonl") from exc
            rows.append(_normalize_audit_record(value))
        return rows

    lines = [line for line in whole.splitlines() if line.strip()]
    if not lines:
        return []

    jsonl_candidate = all(line.lstrip().startswith("{") for line in lines)
    if jsonl_candidate:
        rows = []
        for line in lines:
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise AuditParseError("malformed_jsonl") from exc
            rows.append(_normalize_audit_record(value))
        return rows

    header = re.split(r"\t+|\s{2,}", lines[0].strip())
    if not {"service", "ts", "body"}.issubset(set(header)):
        raise AuditParseError("unknown_table_header")
    if len(header) != len(set(header)):
        raise AuditParseError("duplicate_table_columns")

    rows = []
    for line in lines[1:]:
        parts = re.split(r"\t+|\s{2,}", line.strip(), maxsplit=len(header) - 1)
        if len(parts) < len(header):
            raise AuditParseError("table_row_too_short")
        rows.append({header[i]: parts[i] for i in range(len(header))})
    return rows


def scan_secrets(since="1h ago", include_entropy=False, pii_types=()):
    text, is_err = _bzrk_search(_audit_query(), since)
    if is_err:
        # The backend's error text can carry partial result rows.
        return _fence(text), True
    try:
        audit_rows = _parse_audit_rows(text)
    except AuditParseError:
        return (
            "Secret scan failed: the query response was malformed or unsupported; no clean result was produced."
        ), True
    by_service = {}
    total = 0
    unscanned = defaultdict(int)
    for row in audit_rows:
        clean, findings = redact(
            row.get("body", ""),
            include_entropy=include_entropy,
            pii_types=pii_types,
        )
        service = row.get("service") or "(unknown)"
        if clean == LIMIT_MARKER and any(f["type"] in _LIMIT_REASONS for f in findings):
            # The row hit a redaction bound and was never scanned; its limit
            # finding is not a secret count.
            unscanned[service] += 1
            continue
        if not findings:
            continue
        report = by_service.setdefault(service, {"types": defaultdict(int), "first_seen": ""})
        for finding in findings:
            report["types"][finding["type"]] += finding["count"]
            total += finding["count"]
        timestamp = str(row.get("ts") or "")
        if timestamp and (not report["first_seen"] or timestamp < report["first_seen"]):
            report["first_seen"] = timestamp

    if unscanned:
        rows = sum(unscanned.values())
        services = _fence_label(", ".join(f"{name} x{count}" for name, count in sorted(unscanned.items())))
        return (
            f"Secret scan incomplete: {rows} row(s) exceeded the redaction limits and could not be scanned "
            f"({services}). The result is not conclusive; {total} potential secrets were found in the other rows."
        ), True
    if not by_service:
        return "Secret scan: no potential secrets detected in this window.", False
    lines = [f"Secret scan: {total} potential secrets detected (values withheld)."]
    for service in sorted(by_service):
        report = by_service[service]
        # Use "name x{count}", NOT "name={count}": this report is itself passed
        # through the global output-redaction filter in dispatch(), and a
        # "password=1" / "api_key=1" token would trip the _GENERIC_CREDENTIAL
        # pattern and get banner-flagged (flag mode) or corrupted (redact mode).
        type_counts = ", ".join(f"{name} x{count}" for name, count in sorted(report["types"].items()))
        first_seen = _fence_label(report["first_seen"]) if report["first_seen"] else "unknown"
        lines.append(f"- {_fence_label(service)}: {type_counts}; first_seen={first_seen}")
    lines.append("Remediation: scrub secrets at ingest, rotate exposed credentials, and re-run this audit.")
    return "\n".join(lines), False
