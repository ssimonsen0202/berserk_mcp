#!/usr/bin/env python3
"""Layer-A router eval for berserk-mcp — which model picks the right tool?

Connects to the MCP server over stdio, pulls the real tool list (and the server's
`instructions`), then for each labelled prompt asks a candidate model to choose a
tool. It records the model's FIRST tool call and scores tool-selection + argument
correctness against the expected answer. Tool execution is NOT performed, so this
runs WITHOUT a live Berserk — it isolates routing, the MCP's one hard job.

Zero dependencies: pure stdlib (urllib). One runner, many backends — anything that
speaks the OpenAI-compatible /chat/completions tools API (OpenAI, Ollama, LM Studio,
Gemini) or the Anthropic /v1/messages tools API.

Examples:
  # local, free (start `ollama serve` and pull a tool-capable model first):
  python run_eval.py --backend ollama --model qwen2.5:7b router_cases.jsonl

  # OpenAI GPT-4o (export OPENAI_API_KEY yourself; this script only reads the env var):
  python run_eval.py --backend openai --model gpt-4o router_cases.jsonl

  # Anthropic Claude (export ANTHROPIC_API_KEY yourself):
  python run_eval.py --backend anthropic --model claude-haiku-4-5-20251001 router_cases.jsonl

  # plumbing check, no model/network:
  python run_eval.py --backend mock router_cases.jsonl
"""

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = HERE.parent / "berserk_mcp.py"
sys.path.insert(0, str(HERE.parent))

import contextlib  # noqa: E402
import _http  # noqa: E402


# ---------- MCP stdio handshake ----------
def get_mcp_tools_and_instructions(saved_queries=None):
    """Launch berserk_mcp.py, do the MCP handshake, return (tools, instructions).

    saved_queries: optional JSON file of saved queries. The server gets a
    temporary copy as its learned-query store, so the eval sees those
    `saved__*` tools and never touches the operator's real store. The copy is
    removed once the handshake is done, whether it succeeded or not."""
    if not saved_queries:
        return _mcp_handshake(None)
    store_dir = tempfile.mkdtemp(prefix="berserk-eval-store-")
    try:
        store = Path(store_dir) / "learned.json"
        shutil.copyfile(saved_queries, store)
        return _mcp_handshake(dict(os.environ, BERSERK_MCP_LEARNED_PATH=str(store)))
    finally:
        shutil.rmtree(store_dir, ignore_errors=True)


def _mcp_handshake(env):
    """Start the server with `env` (None: inherit), return (tools, instructions)."""
    proc = subprocess.Popen(
        [sys.executable, str(SERVER)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        env=env,
    )

    def send(obj):
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()

    def recv():
        line = proc.stdout.readline()
        if not line:
            try:
                _, stderr = proc.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                proc.terminate()
                _, stderr = proc.communicate(timeout=2)
            detail = str(stderr or "").strip()[:2000]
            raise RuntimeError("MCP server exited before completing the handshake" + (f": {detail}" if detail else ""))
        return json.loads(line)

    send(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "berserk-mcp-eval", "version": "1"},
            },
        }
    )
    init = recv()
    instructions = init.get("result", {}).get("instructions", "")
    send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools = recv()["result"]["tools"]
    try:
        proc.stdin.close()
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.terminate()
        proc.wait(timeout=2)
    finally:
        for stream in (proc.stdout, proc.stderr):
            with contextlib.suppress(Exception):
                stream.close()
    return tools, instructions


def to_openai_tools(tools):
    return [
        {
            "type": "function",
            "function": {"name": t["name"], "description": t["description"], "parameters": t["inputSchema"]},
        }
        for t in tools
    ]


def to_anthropic_tools(tools):
    return [{"name": t["name"], "description": t["description"], "input_schema": t["inputSchema"]} for t in tools]


def tool_schema_version(tools):
    """Content hash of the server's static tool definitions. A description or
    schema edit changes it, so drift checks can tell a schema change from a
    model change. saved__* tools are left out: they come from each deployment's
    saved-query store and change on every save, which would reset drift history."""
    static = sorted(
        (t for t in tools if not str(t.get("name", "")).startswith("saved__")), key=lambda t: t.get("name", "")
    )
    return hashlib.sha256(json.dumps(static, sort_keys=True).encode("utf-8")).hexdigest()[:12]


# ---------- backends: return (tool_name, args, latency_s, usage) ----------
def _post(url, headers, body, timeout=120):
    t0 = time.time()
    data = _http.request_json(
        url,
        headers,
        body,
        timeout=timeout,
        label="eval backend endpoint",
    )
    return data, time.time() - t0


def _http_error_message(error):
    """Return a bounded credential-safe provider error without reading its body."""
    code = error.code
    error.close()
    return f"HTTP {code} from backend"


LEDGER_PATH = HERE / "run_ledger.jsonl"


def append_to_ledger(
    *, backend, model, cases_path, tool_count, rows, tool_accuracy, arg_accuracy, agg, lat, extra=None, tools=None
):
    """Append one distilled, committed record per real-model eval run.

    `evals/results/` is gitignored and rotates -- raw per-case JSONs from
    the 2026-08-23 sweep were already gone by 2026-09-03, so the numbers
    this project's decisions cite could not be re-derived from anything
    in the repo. This ledger is the durable counterpart: small enough to
    commit and diff, complete enough to re-read a decision's evidence
    months later. Distilled, not raw -- the miss list is what decisions
    actually turn on.

    Skipped for the mock backend: `ci_gate.py` runs it on every CI pass
    and would bury the real runs.
    """
    if backend == "mock":
        return
    cases_file = Path(cases_path)
    try:
        version = hashlib.sha256(cases_file.read_bytes()).hexdigest()[:12]
    except OSError:
        version = ""
    record = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "backend": backend,
        "model": model,
        "cases_file": cases_file.name,
        "case_set_version": version,
        "case_count": len(rows),
        "role": os.environ.get("BERSERK_MCP_ROLE", "all").strip().lower() or "all",
        "tier": os.environ.get("BERSERK_MCP_TIER", "").strip().lower(),
        "discovery": os.environ.get("BERSERK_MCP_DISCOVERY", "").strip().lower(),
        "tool_count": tool_count,
        "tool_schema_version": tool_schema_version(tools) if tools else "",
        "tool_accuracy": round(tool_accuracy, 4),
        "arg_accuracy": round(arg_accuracy, 4),
        "misses": [{"id": r["id"], "expect": r["expect"], "got": r["got"]} for r in rows if not r.get("tool_ok")],
        "total_cost_usd": agg.get("total_cost_usd") if agg else None,
        "latency_median_ms": round(statistics.median(lat) * 1000) if lat and any(lat) else None,
    }
    if extra:
        record.update(extra)
    with LEDGER_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
    print(f"ledger:  evals/{LEDGER_PATH.name} (+1 record)")


def _call_with_retry(fn, max_retries=3, base_delay=2.0):
    """Retry one backend call on a transient failure (HTTP error, or a
    malformed response missing 'choices') instead of aborting the whole
    eval run over a single flaky call. Exponential backoff between
    attempts. Raises the last error if every retry is exhausted -- a case
    that genuinely can't be answered still fails loudly, it just isn't
    given up on after one blip."""
    last_err = None
    for attempt in range(max_retries + 1):
        try:
            return fn()
        except urllib.error.HTTPError as e:
            last_err = _http_error_message(e)
        except Exception as e:
            last_err = str(e)
        if attempt < max_retries:
            delay = base_delay * (2**attempt)
            print(f"  [retry {attempt + 1}/{max_retries} in {delay:.0f}s: {last_err}]", file=sys.stderr)
            time.sleep(delay)
    raise RuntimeError(last_err)


_CACHE_BREAKPOINT = {"type": "ephemeral"}


def _is_openrouter(base_url):
    from urllib.parse import urlsplit

    host = urlsplit(base_url).hostname or ""
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")


def _with_cached_system(messages):
    """Mark the system message as an Anthropic cache breakpoint. Anthropic renders
    tools before system, so this one marker caches the whole tool list; OpenRouter
    forwards content-part cache_control to Anthropic. Other providers cache
    automatically or may reject content arrays, so only anthropic/* models get it."""
    out = []
    for msg in messages:
        if msg.get("role") == "system" and isinstance(msg.get("content"), str):
            msg = {**msg, "content": [{"type": "text", "text": msg["content"], "cache_control": _CACHE_BREAKPOINT}]}
        out.append(msg)
    return out


def _openai_chat_call(base_url, api_key, model, messages, tools, tool_choice):
    """Shared by the single-turn and multi-turn OpenAI-compatible callers --
    both just build a different `messages` list and hand it here."""
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    if model.lstrip("~").startswith("anthropic/") and _is_openrouter(base_url):
        messages = _with_cached_system(messages)
    body = {
        "model": model,
        "temperature": 0,
        "max_tokens": 512,
        "tools": tools,
        "tool_choice": tool_choice,
        "messages": messages,
    }
    data, dt = _post(base_url.rstrip("/") + "/chat/completions", headers, body)
    msg = data["choices"][0]["message"]
    calls = msg.get("tool_calls") or []
    if calls:
        fn = calls[0]["function"]
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except Exception:
            args = {}
        return fn["name"], args, dt, data.get("usage", {})
    return None, {}, dt, data.get("usage", {})


def call_openai_compatible(base_url, api_key, model, system, user, tools, tool_choice):
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    return _openai_chat_call(base_url, api_key, model, messages, tools, tool_choice)


def call_openai_compatible_multi_turn(base_url, api_key, model, system, prior_messages, tools, tool_choice):
    """Like call_openai_compatible, but `prior_messages` is a full OpenAI-shaped
    conversation (user ask, assistant tool_call, tool result) instead of a bare
    user string -- issue #75, testing whether a model continues a multi-hop tool
    flow correctly, not just picks the first tool."""
    messages = [{"role": "system", "content": system}] + prior_messages
    return _openai_chat_call(base_url, api_key, model, messages, tools, tool_choice)


def _anthropic_messages_call(api_key, model, system, messages, tools, tool_choice):
    """Shared by the single-turn and multi-turn Anthropic callers."""
    headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    body = {
        "model": model,
        "max_tokens": 512,
        "temperature": 0,
        "system": [{"type": "text", "text": system, "cache_control": _CACHE_BREAKPOINT}],
        "tools": tools,
        "tool_choice": tool_choice,
        "messages": messages,
    }
    data, dt = _post("https://api.anthropic.com/v1/messages", headers, body)
    for block in data.get("content", []):
        if block.get("type") == "tool_use":
            return block["name"], block.get("input", {}), dt, data.get("usage", {})
    return None, {}, dt, data.get("usage", {})


def call_anthropic(api_key, model, system, user, tools, tool_choice):
    return _anthropic_messages_call(api_key, model, system, [{"role": "user", "content": user}], tools, tool_choice)


def call_anthropic_multi_turn(api_key, model, system, prior_messages, tools, tool_choice):
    """Like call_anthropic, but `prior_messages` is a full Anthropic-shaped
    conversation (user ask, assistant tool_use block, user tool_result block)
    instead of a bare user string -- see call_openai_compatible_multi_turn."""
    return _anthropic_messages_call(api_key, model, system, prior_messages, tools, tool_choice)


# Keyword-routing table for _mock_route, in priority order. Each entry is
# (condition, result) where both are callables of (p, host, cc_agent) ->
# bool / str. A table-driven dispatch keeps _mock_route's own cyclomatic
# complexity low (it's just a loop) while each condition/result lambda is
# its own trivially-simple callable -- this is a pure structural refactor
# of the original if/elif chain, entry order and semantics unchanged.
_MOCK_ROUTES = [
    (
        lambda p, host, cc: "question" in p and any(w in p for w in ("queue", "record that", "hand the")),
        lambda p, host, cc: "request_query",
    ),
    (lambda p, host, cc: "exact phrase" in p or "exact log" in p or "exact term" in p, lambda p, host, cc: "search"),
    (lambda p, host, cc: "show" in p and "log" in p and "service" in p, lambda p, host, cc: "logs_for_service"),
    (
        lambda p, host, cc: "forecast" in p or ("capacity" in p and "trend" in p),
        lambda p, host, cc: "forecast_capacity",
    ),
    (lambda p, host, cc: "similar" in p or "meaning" in p, lambda p, host, cc: "find_similar"),
    (lambda p, host, cc: "anomal" in p or "abnormal" in p, lambda p, host, cc: "detect_anomalies"),
    (lambda p, host, cc: "saved" in p and ("list" in p or "what" in p), lambda p, host, cc: "list_saved"),
    (lambda p, host, cc: "save" in p, lambda p, host, cc: "save_query"),
    (lambda p, host, cc: "kql" in p or "query:" in p, lambda p, host, cc: "search"),
    (lambda p, host, cc: "schema" in p or "tables" in p or "columns" in p, lambda p, host, cc: "schema"),
    (
        lambda p, host, cc: "cost per successful outcome" in p or "harness configuration" in p,
        lambda p, host, cc: "claude_efficiency_insights",
    ),
    (
        lambda p, host, cc: "token burn" in p or "burn breakdown" in p,
        lambda p, host, cc: "claude_token_burn",
    ),
    (
        lambda p, host, cc: ("breaks" in p and "tool" in p) or ("burning" in p and "token" in p),
        lambda p, host, cc: "claude_workflow_insights",
    ),
    (
        lambda p, host, cc: cc and ("hotspot" in p or "efficiently" in p or ("keep" in p and "fail" in p)),
        lambda p, host, cc: "claude_workflow_insights",
    ),
    (
        lambda p, host, cc: cc and "loop" in p,
        lambda p, host, cc: "claude_session_deep_dive" if any(ch.isdigit() for ch in p) else "claude_loop_check",
    ),
    (lambda p, host, cc: cc and "error" in p, lambda p, host, cc: "claude_errors"),
    (lambda p, host, cc: cc and ("tool" in p and "use" in p), lambda p, host, cc: "claude_tools"),
    (lambda p, host, cc: cc and "session" in p, lambda p, host, cc: "claude_sessions"),
    (
        lambda p, host, cc: cc and ("search" in p or ("find" in p and "word" in p)),
        lambda p, host, cc: "claude_search",
    ),
    (lambda p, host, cc: cc, lambda p, host, cc: "claude_recent"),
    (lambda p, host, cc: "healthy" in p or "rollback signal" in p, lambda p, host, cc: "sre_service_health"),
    (lambda p, host, cc: "log" in p, lambda p, host, cc: "logs_for_service"),
    (
        lambda p, host, cc: "root cause" in p or "causing" in p or ("investigat" in p and "error" in p),
        lambda p, host, cc: "investigate_error_rate",
    ),
    (
        lambda p, host, cc: "climbing" in p or "burning error budget" in p or "rollback first" in p,
        lambda p, host, cc: "sre_error_rate",
    ),
    (lambda p, host, cc: "error" in p, lambda p, host, cc: "errors_by_service"),
    (lambda p, host, cc: "cpu" in p, lambda p, host, cc: "host_cpu" if host else "top_cpu"),
    (lambda p, host, cc: "memory" in p or "ram" in p, lambda p, host, cc: "host_memory" if host else "top_memory"),
    (lambda p, host, cc: "service" in p, lambda p, host, cc: "list_services"),
    (lambda p, host, cc: host, lambda p, host, cc: "list_hosts"),
    (lambda p, host, cc: True, lambda p, host, cc: "list_containers"),
]


def _mock_route(p, host):
    """Keyword-routing logic for call_mock, extracted to a module-level
    function so its complexity is measured independently of call_mock.
    Walks _MOCK_ROUTES in order and returns the first matching result."""
    cc_agent = "claude" in p or "codex" in p
    for condition, result in _MOCK_ROUTES:
        if condition(p, host, cc_agent):
            return result(p, host, cc_agent)
    return "list_containers"  # unreachable: the last table entry always matches


def call_mock(user, tools):
    """A dumb keyword router — no network. Proves the harness + scoring, and gives a
    'can a regex beat this?' baseline to compare real models against."""
    p = user.lower()
    host = any(w in p for w in ("host", "vm", "machine", "node"))
    result = _mock_route(p, host)
    return result, {}, 0.0, {}


# ---------- multi-turn fixtures (issue #75) ----------
def build_investigate_hop1_fixture(top_service="checkout", top_errors=700, since="1h ago"):
    """Run the real investigate_error_rate dispatch (start node) against a
    mocked bzrk backend, returning the exact fenced response text a real MCP
    client would see. Reused as fixture content for multi-turn eval cases so
    the fixture can never drift from actual server behavior -- imports
    berserk_mcp directly and monkeypatches run_bzrk, the same pattern
    tests/test_berserk_mcp.py's InvestigateErrorRateTest already uses. This
    is fixture generation, not a routing-accuracy measurement, so importing
    the module directly (rather than going through the MCP stdio protocol
    like the rest of this file does) is the right tool here."""
    import berserk_mcp as bm

    doc = {
        "Tables": [
            {
                "schema": {"columns": [{"name": "service"}, {"name": "errors"}]},
                "rows": [[top_service, top_errors]],
            }
        ]
    }
    orig_run_bzrk = bm.run_bzrk
    bm.run_bzrk = lambda args, timeout=bm.DEFAULT_TIMEOUT: (json.dumps(doc), False)
    try:
        text, _is_err = bm.handle_call("investigate_error_rate", {"since": since})
    finally:
        bm.run_bzrk = orig_run_bzrk
    return text


def build_multi_turn_messages(is_anthropic, prompt, hop1_text):
    """Build the prior-turn conversation for a multi-turn case: the user's
    original question, the assistant's first investigate_error_rate call
    (with no arguments, matching how a real model starts an investigation),
    and the tool's real fenced hop-1 response. Shaped per-backend since
    OpenAI-compatible and Anthropic APIs represent a tool call/result
    differently."""
    if is_anthropic:
        return [
            {"role": "user", "content": prompt},
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_hop1",
                        "name": "investigate_error_rate",
                        "input": {},
                    }
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_hop1",
                        "content": hop1_text,
                    }
                ],
            },
        ]
    return [
        {"role": "user", "content": prompt},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_hop1",
                    "type": "function",
                    "function": {"name": "investigate_error_rate", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_hop1", "content": hop1_text},
    ]


# ---------- usage/cost extraction ----------
def usage_fields(usage):
    """Extract the per-call fields worth persisting from a raw `usage` dict.
    Token counts default to 0 -- an empty/missing usage means no tokens were
    used (e.g. the mock backend). cost_usd/cached_tokens default to None --
    their absence means "this backend doesn't report it", not "it was free"
    or "nothing was cached"; a fabricated 0 there would be misleading."""
    usage = usage or {}
    cache_read = usage.get("cache_read_input_tokens")
    if "prompt_tokens" in usage:
        prompt_tokens = usage.get("prompt_tokens") or 0
    else:
        # Anthropic's input_tokens excludes cache reads and writes; add them back so
        # prompt_tokens means total input tokens on every backend.
        prompt_tokens = (
            (usage.get("input_tokens") or 0) + (cache_read or 0) + (usage.get("cache_creation_input_tokens") or 0)
        )
    cached_tokens = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    if cached_tokens is None:
        cached_tokens = cache_read
    completion_tokens = usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0
    cost_usd = usage.get("cost")
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cost_usd": cost_usd,
        "cached_tokens": cached_tokens,
    }


def aggregate_usage(rows):
    """Sum per-row token/cost fields into the top-level report fields.
    total_cost_usd is None (not 0) when no row reported a cost -- absence of
    cost data must not be misread as a free run."""
    total_input_tokens = sum(r.get("prompt_tokens", 0) or 0 for r in rows)
    total_output_tokens = sum(r.get("completion_tokens", 0) or 0 for r in rows)
    costs = [r.get("cost_usd") for r in rows if r.get("cost_usd") is not None]
    total_cost_usd = sum(costs) if costs else None
    return {
        "total_input_tokens": total_input_tokens,
        "total_output_tokens": total_output_tokens,
        "total_cost_usd": total_cost_usd,
    }


# ---------- scoring ----------
def resolve_case(case, served):
    """The case as scored against this server, or None if not applicable.

    `expect_tool` is the answer when served. When it is hidden (by role or
    tier) and the case names `expect_tool_when_hidden`, that tool becomes the
    answer, with `expect_args_when_hidden` as its arguments: e.g. `search` in
    the deep tier, a `saved__*` query in the small tier. `also_accept` lists
    other tools that also count as correct wherever they are served.
    """
    if case["expect_tool"] in served:
        return case
    fallback = case.get("expect_tool_when_hidden")
    if fallback and fallback in served:
        resolved = {k: v for k, v in case.items() if k not in ("expect_args", "expect_since_any", "expect_since_valid")}
        resolved["expect_tool"] = fallback
        if case.get("expect_args_when_hidden"):
            resolved["expect_args"] = case["expect_args_when_hidden"]
        return resolved
    return None


def applicable(case, served):
    """True when the server under test can answer the case."""
    return resolve_case(case, served) is not None


def split_applicable(cases, tools):
    """(resolved cases to score, ids not applicable) for the served tool
    list. Both run modes use this, so a lane run never scores a case for a
    tool the lane cannot see as a routing miss."""
    served = {t["name"] for t in tools}
    resolved = [resolve_case(c, served) for c in cases]
    return [r for r in resolved if r is not None], [c["id"] for c, r in zip(cases, resolved, strict=True) if r is None]


def _print_not_applicable(cases, not_applicable):
    for case in cases:
        if case["id"] in not_applicable:
            print(f"{case['id']:<22}{case['expect_tool']:<20}{'(not served)':<20}{'n/a':<6}{'n/a':<5}")


def score_case(case, tool_name, args):
    tool_ok = tool_name == case["expect_tool"] or tool_name in (case.get("also_accept") or ())
    arg_ok = True
    for k, v in (case.get("expect_args") or {}).items():
        got = str(args.get(k, "")).strip().lower()
        if got != str(v).strip().lower():
            arg_ok = False
    since = str(args.get("since", "")).lower()
    if case.get("expect_since_any"):
        arg_ok = arg_ok and any(s in since for s in case["expect_since_any"])
    if case.get("expect_since_valid"):
        arg_ok = arg_ok and _server_accepts_since(args.get("since"))
    return tool_ok, arg_ok


def _server_accepts_since(value):
    """True when the server would accept `value` as `since`, judged by the
    server's own normaliser and validator rather than a copy of them. The
    advertised schema pattern is deliberately looser than the server (it
    accepts any unit word), so this is what shows whether a model sends
    values the server then rejects. A missing value fails: these cases name
    a time window, so falling back to the tool's default is wrong."""
    if value is None or not str(value).strip():
        return False
    import berserk_mcp as bm  # repo root is on sys.path (module top)

    return bm.valid_since(bm._normalize_since(str(value)))


def _make_tier_caller(backend, model, base_url, api_key, system, oa_tools, an_tools):
    """Return a callable (prompt) -> (tool_name, args, latency, usage) for a tier."""
    _OA_DEFAULTS = {
        "openai": "https://api.openai.com/v1",
        "ollama": "http://127.0.0.1:11434/v1",
        "lmstudio": "http://127.0.0.1:1234/v1",
    }
    if backend == "anthropic":
        tc = {"type": "any"}

        def _call(prompt):
            return call_anthropic(api_key, model, system, prompt, an_tools, tc)
    else:
        url = base_url or _OA_DEFAULTS.get(backend, "http://127.0.0.1:11434/v1")
        tc = "required" if backend == "openai" else "auto"

        def _call(prompt):
            return call_openai_compatible(url, api_key, model, system, prompt, oa_tools, tc)

    return _call


def _run_tier_policy(args_ns, cases):
    """Run the two-tier routing eval (Phase 3.3).

    Each case is first sent to the small model. If the escalation policy says
    to escalate, the same prompt is re-sent to the deep model. The result row
    records `handled_by` (small/deep) and whether scoring passed.
    """
    import escalation_policy as ep  # local import to keep top-level clean

    if not args_ns.small_model:
        sys.exit("--tier-policy requires --small-model")
    if not args_ns.deep_model:
        sys.exit("--tier-policy requires --deep-model")

    tools, instructions = get_mcp_tools_and_instructions(args_ns.saved_queries)
    system = (
        instructions or "Use the provided tools to answer."
    ) + "\nChoose exactly one tool call that best answers the user's question."
    oa_tools = to_openai_tools(tools)
    an_tools = to_anthropic_tools(tools)

    key_env = args_ns.key_env or ""
    if not key_env:
        # pick a sensible default based on whichever backend needs a key
        if "anthropic" in (args_ns.small_backend, args_ns.deep_backend):
            key_env = "ANTHROPIC_API_KEY"
        elif args_ns.small_backend == "openai" or args_ns.deep_backend == "openai":
            key_env = "OPENAI_API_KEY"
    api_key = os.environ.get(key_env, "") if key_env else ""

    if "anthropic" in (args_ns.small_backend, args_ns.deep_backend) and not api_key:
        sys.exit("ANTHROPIC_API_KEY not set in environment.")

    small_call = _make_tier_caller(
        args_ns.small_backend,
        args_ns.small_model,
        args_ns.small_url,
        api_key,
        system,
        oa_tools,
        an_tools,
    )
    deep_call = _make_tier_caller(
        args_ns.deep_backend,
        args_ns.deep_model,
        args_ns.deep_url,
        api_key,
        system,
        oa_tools,
        an_tools,
    )

    label = f"tier-policy:{args_ns.small_model}→{args_ns.deep_model}"
    print(f"\n=== berserk-mcp two-tier eval — {label} ({len(cases)} cases) ===\n")
    print(f"{'case':<22}{'expected':<20}{'got':<20}{'by':<7}{'tool':<6}{'ms':>7}")
    print("-" * 82)

    rows, tool_hits, total = [], 0, 0
    small_handled = 0
    all_cases = cases
    cases, not_applicable = split_applicable(cases, tools)
    _print_not_applicable(all_cases, not_applicable)
    if not cases:
        sys.exit("no applicable cases for this lane/tier")

    for case in cases:
        # ── small tier ────────────────────────────────────────────────────────
        try:
            s_name, s_args, s_dt, _ = small_call(case["prompt"])
        except urllib.error.HTTPError as e:
            sys.exit("\n" + _http_error_message(e))
        except Exception as e:
            sys.exit(f"\nsmall-tier call failed: {e}")

        decision = ep.should_escalate(s_name, s_args)

        if decision.escalated:
            # ── deep tier ─────────────────────────────────────────────────────
            try:
                d_name, d_args, d_dt, _ = deep_call(case["prompt"])
            except urllib.error.HTTPError as e:
                sys.exit("\n" + _http_error_message(e))
            except Exception as e:
                sys.exit(f"\ndeep-tier call failed: {e}")
            tool_ok, _ = score_case(case, d_name, d_args)
            used_name, used_dt, handled_by = d_name, d_dt, "deep"
        else:
            tool_ok, _ = score_case(case, s_name, s_args)
            used_name, used_dt, handled_by = s_name, s_dt, "small"
            small_handled += 1

        total += 1
        tool_hits += tool_ok
        print(
            f"{case['id']:<22}{case['expect_tool']:<20}{str(used_name):<20}"
            f"{handled_by:<7}{'OK' if tool_ok else 'X':<6}{used_dt * 1000:>7.0f}"
        )
        rows.append(
            {
                "id": case["id"],
                "expect": case["expect_tool"],
                "got": used_name,
                "handled_by": handled_by,
                "tool_ok": tool_ok,
                "escalation_reason": decision.reason,
                "ms": round(used_dt * 1000),
            }
        )

    print("-" * 82)
    if not_applicable:
        print(f"not applicable          : {len(not_applicable)} case(s) expect a tool this lane/tier does not serve")
    print(f"tool-selection accuracy : {tool_hits}/{total} = {100 * tool_hits / total:.0f}%")
    print(f"small-tier handled      : {small_handled}/{total} = {100 * small_handled / total:.0f}%")
    print(f"deep-tier escalations   : {total - small_handled}/{total}")

    safe = label.replace(":", "_").replace("/", "_").replace("→", "-")
    report = {
        "mode": "tier-policy",
        "not_applicable": not_applicable,
        "small_model": args_ns.small_model,
        "small_backend": args_ns.small_backend,
        "deep_model": args_ns.deep_model,
        "deep_backend": args_ns.deep_backend,
        "tool_accuracy": tool_hits / total,
        "small_handled_pct": small_handled / total,
        "rows": rows,
    }
    out_path = _results_path(args_ns.out, safe)
    out_path.write_text(json.dumps(report, indent=2))
    print(f"\nsaved: {out_path}")


def _build_backend_runners(args_ns, tools, system):
    """Build the (run_one, run_multi_turn) callables for the requested
    backend, plus a display label. Extracted from main() to keep its
    McCabe complexity down; behavior is unchanged."""
    backend = args_ns.backend
    if backend in ("openai", "ollama", "lmstudio"):
        oa_tools = to_openai_tools(tools)
        if args_ns.with_foreign_tools:
            import foreign_tools_fixture

            oa_tools = oa_tools + foreign_tools_fixture.to_openai_foreign_tools()
        base = (
            args_ns.base_url
            or {
                "openai": "https://api.openai.com/v1",
                "ollama": "http://127.0.0.1:11434/v1",
                "lmstudio": "http://127.0.0.1:1234/v1",
            }[backend]
        )
        key_env = args_ns.key_env or ("OPENAI_API_KEY" if backend == "openai" else "")
        key = os.environ.get(key_env, "") if key_env else ""
        tc = args_ns.tool_choice or ("required" if backend == "openai" else "auto")

        def run_one(user):
            return call_openai_compatible(base, key, args_ns.model, system, user, oa_tools, tc)

        def run_multi_turn(prior_messages):
            return call_openai_compatible_multi_turn(base, key, args_ns.model, system, prior_messages, oa_tools, tc)
    elif backend == "anthropic":
        an_tools = to_anthropic_tools(tools)
        if args_ns.with_foreign_tools:
            import foreign_tools_fixture

            an_tools = an_tools + foreign_tools_fixture.to_anthropic_foreign_tools()
        key = os.environ.get(args_ns.key_env or "ANTHROPIC_API_KEY", "")
        if not key:
            sys.exit("ANTHROPIC_API_KEY not set in environment.")
        tc = {"type": "any"}

        def run_one(user):
            return call_anthropic(key, args_ns.model, system, user, an_tools, tc)

        def run_multi_turn(prior_messages):
            return call_anthropic_multi_turn(key, args_ns.model, system, prior_messages, an_tools, tc)
    else:  # mock

        def run_one(user):
            return call_mock(user, tools)

        def run_multi_turn(prior_messages):
            # A keyword matcher has no way to extract a value out of the
            # fenced tool-result text -- an honest, always-wrong floor,
            # not a harness limitation. Multi-turn cases are never added
            # to the mock-gated router_cases.jsonl / ci_gate.py file, so
            # this never affects the CI accuracy threshold.
            return None, {}, 0.0, {}

    label = f"{backend}:{args_ns.model or 'mock'}"
    return run_one, run_multi_turn, label


_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]")


def _results_path(out, safe_label):
    """Where to write this run's results JSON. An explicit --out wins;
    otherwise an auto-named file in evals/results/. The random suffix keeps
    two runs of the same label in the same second from sharing (and
    overwriting) one filename -- second-resolution stamps alone collided."""
    if out:
        path = Path(out)
    else:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        # Allowlist, not a denylist: "\\" is a separator on Windows and model ids are free text.
        name = _SAFE_FILENAME_RE.sub("_", safe_label)
        path = HERE / "results" / f"{name}-{stamp}-{secrets.token_hex(4)}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", help="router_cases.jsonl")
    ap.add_argument("--backend", default="", choices=["openai", "anthropic", "ollama", "lmstudio", "mock", ""])
    ap.add_argument("--model", default="")
    ap.add_argument("--base-url", default="")
    ap.add_argument("--key-env", default="", help="env var holding the API key")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument(
        "--saved-queries",
        default="",
        help="JSON file of saved queries to serve as saved__* tools (e.g. evals/fixtures/saved_queries.json)",
    )
    ap.add_argument("--limit", type=int, default=0, help="run only first N cases")
    ap.add_argument("--tool-choice", default="", help="override tool_choice")
    ap.add_argument(
        "--out",
        default="",
        help="write the results JSON to exactly this path instead of an "
        "auto-named file in evals/results/ -- lets a caller (ci_gate.py, "
        "canary.py) read back its own run without racing concurrent runs",
    )
    ap.add_argument(
        "--call-delay-ms",
        type=int,
        default=0,
        help="pause this many ms before each backend call (after the first), "
        "to throttle request/token rate against a provider route with a "
        "tight per-minute cap -- useful for a no-cache model like "
        "deepseek-chat that resends the full schema every call",
    )
    ap.add_argument(
        "--with-foreign-tools",
        action="store_true",
        help="also send a fixture Slack/GitHub-shaped tool schema alongside "
        "berserk-mcp's own tools, simulating a real agent that has other, "
        "unrelated MCP servers loaded in the same context (issue #78)",
    )
    # Two-tier routing flags (Phase 3.3)
    ap.add_argument(
        "--tier-policy",
        action="store_true",
        help="enable two-tier routing: small model routes, deep model handles "
        "escalations; requires --small-model and --deep-model",
    )
    ap.add_argument("--small-model", default="", help="model ID for the small routing tier")
    ap.add_argument("--small-url", default="", help="base URL for the small model (OpenAI-compat)")
    ap.add_argument(
        "--small-backend",
        default="openai",
        choices=["openai", "anthropic", "ollama", "lmstudio"],
        help="backend type for the small tier (default: openai)",
    )
    ap.add_argument("--deep-model", default="", help="model ID for the deep generation tier")
    ap.add_argument("--deep-url", default="", help="base URL for the deep model (OpenAI-compat)")
    ap.add_argument(
        "--deep-backend",
        default="openai",
        choices=["openai", "anthropic", "ollama", "lmstudio"],
        help="backend type for the deep tier (default: openai)",
    )
    args_ns = ap.parse_args()

    cases = [json.loads(line) for line in Path(args_ns.cases).read_text(encoding="utf-8").splitlines() if line.strip()]
    if args_ns.limit:
        cases = cases[: args_ns.limit]

    if args_ns.tier_policy:
        _run_tier_policy(args_ns, cases)
        return

    if not args_ns.backend:
        ap.error("--backend is required (or use --tier-policy for two-tier mode)")

    tools, instructions = get_mcp_tools_and_instructions(args_ns.saved_queries)
    system = (
        instructions or "Use the provided tools to answer."
    ) + "\nChoose exactly one tool call that best answers the user's question."

    run_one, run_multi_turn, label = _build_backend_runners(args_ns, tools, system)
    print(f"\n=== berserk-mcp router eval — {label} ({len(cases)} cases × {args_ns.repeats}) ===\n")
    print(f"{'case':<22}{'expected':<20}{'got':<20}{'tool':<6}{'arg':<5}{'ms':>7}")
    print("-" * 80)

    is_anthropic = args_ns.backend == "anthropic"
    rows, tool_hits, arg_hits, lat = [], 0, 0, []
    total = 0
    # A case whose expected tool this server does not serve (hidden by
    # BERSERK_MCP_ROLE / BERSERK_MCP_TIER) cannot be answered in this lane:
    # count it as not applicable rather than as a routing miss, so a lane
    # run measures that lane. Role `all` serves every tool and skips none.
    all_cases = cases
    cases, not_applicable = split_applicable(cases, tools)
    _print_not_applicable(all_cases, not_applicable)
    for case in cases:
        for _ in range(args_ns.repeats):
            if total > 0 and args_ns.call_delay_ms > 0:
                time.sleep(args_ns.call_delay_ms / 1000.0)
            try:
                if "multi_turn" in case:
                    mt = case["multi_turn"]
                    hop1_text = build_investigate_hop1_fixture(
                        top_service=mt.get("top_service", "checkout"),
                        top_errors=mt.get("top_errors", 700),
                        since=mt.get("since", "1h ago"),
                    )
                    prior_messages = build_multi_turn_messages(is_anthropic, case["prompt"], hop1_text)
                    name, cargs, dt, usage = _call_with_retry(lambda pm=prior_messages: run_multi_turn(pm))
                else:
                    name, cargs, dt, usage = _call_with_retry(lambda c=case: run_one(c["prompt"]))
            except Exception as e:
                sys.exit(f"\nbackend call failed after retries: {e}")
            tool_ok, arg_ok = score_case(case, name, cargs)
            total += 1
            tool_hits += tool_ok
            arg_hits += arg_ok
            lat.append(dt)
            print(
                f"{case['id']:<22}{case['expect_tool']:<20}{str(name):<20}"
                f"{'OK' if tool_ok else 'X':<6}{'OK' if arg_ok else '-':<5}{dt * 1000:>7.0f}"
            )
            rows.append(
                {
                    "id": case["id"],
                    "expect": case["expect_tool"],
                    "got": name,
                    "tool_ok": tool_ok,
                    "arg_ok": arg_ok,
                    "args": cargs,
                    "ms": round(dt * 1000),
                    **usage_fields(usage),
                }
            )

    agg = aggregate_usage(rows)
    print("-" * 80)
    if not_applicable:
        print(f"not applicable          : {len(not_applicable)} case(s) expect a tool this lane/tier does not serve")
    if total == 0:
        sys.exit("no applicable cases for this lane/tier")
    print(f"tool-selection accuracy : {tool_hits}/{total} = {100 * tool_hits / total:.0f}%")
    print(f"argument accuracy       : {arg_hits}/{total} = {100 * arg_hits / total:.0f}%")
    if any(lat):
        print(
            f"latency median/p95      : {statistics.median(lat) * 1000:.0f} ms / "
            f"{sorted(lat)[max(0, int(0.95 * len(lat)) - 1)] * 1000:.0f} ms"
        )
    if agg["total_input_tokens"] or agg["total_output_tokens"]:
        print(f"tokens in/out           : {agg['total_input_tokens']} / {agg['total_output_tokens']}")
    if agg["total_cost_usd"] is not None:
        print(f"total cost              : ${agg['total_cost_usd']:.4f}")

    safe = label.replace(":", "_").replace("/", "_")
    report = {
        "backend": args_ns.backend,
        "tool_schema_version": tool_schema_version(tools),
        "not_applicable": not_applicable,
        "model": args_ns.model,
        "repeats": args_ns.repeats,
        "tool_accuracy": tool_hits / total,
        "arg_accuracy": arg_hits / total,
        **agg,
        "rows": rows,
    }
    out_path = _results_path(args_ns.out, safe)
    out_path.write_text(json.dumps(report, indent=2))
    print(f"\nsaved: {out_path}")
    append_to_ledger(
        backend=args_ns.backend,
        model=args_ns.model,
        cases_path=args_ns.cases,
        tool_count=len(tools),
        tools=tools,
        rows=rows,
        tool_accuracy=tool_hits / total,
        arg_accuracy=arg_hits / total,
        agg=agg,
        lat=lat,
        extra={"not_applicable": len(not_applicable)},
    )


if __name__ == "__main__":
    main()
