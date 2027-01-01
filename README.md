# berserk-mcp

[![CI](https://github.com/ssimonsen0202/berserk_mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/ssimonsen0202/berserk_mcp/actions/workflows/ci.yml)

berserk-mcp is an [MCP](https://modelcontextprotocol.io) server. It lets an
LLM answer [Berserk](https://bzrk.dev) observability questions. The LLM
**calls tools** for this. The LLM does not write KQL by hand.

> **Why this matters:** A raw query language makes a model guess. It guesses
> wrong table names, wrong field names, and broken aggregations. Each wrong
> guess costs you a retry. Every tool in berserk-mcp wraps one *verified*
> Kusto/KQL query. The model picks an intent — for example `top_cpu`,
> `errors_by_service`, or `sre_host_headroom`. The query itself stays fixed.
> This fixed-query design is the core idea. It lets even small or cheap
> models answer observability questions reliably.

- **Works with Claude Desktop, Claude Code, and any MCP client.** By default, berserk-mcp speaks MCP protocol version `2025-06-18` over stdio (newline-delimited JSON-RPC 2.0). It implements every required method — `initialize`, `notifications/initialized`, `ping`, `tools/list`, `tools/call` — with strict envelope validation and adversarial regression tests. See [Connect it to a client](#connect-it-to-a-client) for `claude_desktop_config.json` and `claude mcp add` recipes.
- **MCP compatibility baseline.** The stable default remains `2025-06-18` stdio. Additive `2026-07-28` MCP features are available only when explicitly enabled with `BERSERK_MCP_ENABLE_2026_07_28=1`, so existing clients keep their legacy response shapes. See [MCP 2026-07-28 adaptation baseline](docs/mcp-2026-07-28-adaptation.md).
- **Optional HTTP transport is closed by default.** stdio remains the default. HTTP opens no listener unless explicitly enabled, defaults to loopback, and fails closed for remote bind unless auth, Host allowlisting, and CIDR allowlisting are configured. See [MCP HTTP transport and reverse proxy deployment](docs/mcp-http-reverse-proxy.md) and [.env.example](.env.example).
- **Zero dependencies.** berserk-mcp uses only the Python standard library. You do not `pip install` anything beyond the package itself. (The optional LLM parser factory uses `urllib`. It still adds no third-party dependency.)
- **Small and auditable.** berserk-mcp is standard-library-only. Its focused modules cover the MCP server, parser generation, Claude analytics, AI FinOps, KQL validation, schema snapshots, secret redaction, and ingestion advice. You can read, audit, and vendor each module without pulling in a framework.
- **Cross-platform.** berserk-mcp runs anywhere the `bzrk` CLI runs, including Windows.
- **Safe by construction.** berserk-mcp uses fixed queries. It validates input on every free-text tool. It never calls `shell=True`. The Berserk token never touches this code.
- **Self-extending (new in 1.7).** An optional [parser factory](#parser-factory-llm-generated-query-packs) detects *new* sources arriving in Berserk. It uses an LLM to author, execute-verify, and save KQL "query packs" for each new source. The design follows Microsoft Sentinel's [ASIM parser AI agent](https://learn.microsoft.com/en-gb/azure/sentinel/normalization-create-parsers-ai-agent). It tries cheap providers first, enforces hard runaway fail-safes, and never lets a generated query overwrite a human one.
- **Knowledge-artifact lifecycle bridge.** An optional [CanonLoom bridge](#canonloom-knowledge-artifact-lifecycle-bridge) exposes a separate, self-hosted service that turns a source URL into a validated, versioned skill artifact. This covers source acquisition, relevance scoring, artifact-diff comparison, generation, structural/injection validation, and git-committed promotion. berserk-mcp only speaks to CanonLoom's HTTP API. None of CanonLoom's own dependencies (FastAPI, Anthropic, `pygit2`, and its stricter Python 3.14+ floor) touch berserk-mcp's own zero-dependency footprint.

> ## ⚠️ Disclaimer — please read
>
> berserk-mcp is an **unofficial, community-built** project. The Berserk project
> and its maintainers do **not** sponsor, endorse, support, or affiliate with it.
> berserk-mcp talks to Berserk only through the public `bzrk` CLI. It uses no
> internal API and no reverse engineering.
>
> berserk-mcp is provided **as-is, with no warranty and no liability**. This
> covers any use, outcome, downtime, data loss, or cost (see [LICENSE](LICENSE)).
> You run berserk-mcp at your own risk against your own infrastructure. Pointing
> it at a production Berserk is your decision.
>
> For bugs, feature requests, and questions about *this server*: open an issue
> in this repository. For questions about Berserk itself: contact the Berserk
> project, not this repository.

## Release history

Current version: **1.38.2**. This is a bullet-point overview, most recent
first — full detail for each notable release lives in
[`docs/releases/`](docs/releases/).

- **v1.38.2** (2026-12-31) — Ready for Berserk 1.7. It reads the new `bzrk`
  reply format and finds Berserk's own metrics in the `system` database.
  Incomplete replies are now errors.
- **v1.38.1** (2026-12-27) — Claude Code tools count only transcript rows, which
  corrects inflated calls and errors. The loop check compares each call's
  real input, token burn adds cached tokens, and a price list that can't be
  read gives a clear error.
- **v1.38.0** (2026-12-22) — New tool `request_query`. A small model that
  cannot answer a question now queues it, once, and tells the user. The server
  stores the question, with secrets and personal data removed, in
  `query_requests.json`. It answers a repeat of the same question with its
  state. If a visible saved query already fits, the reply names it instead.
  The server writes no query yet: a queued request stays pending until a later
  release adds the author pass. Two new settings: `BERSERK_MCP_REQUEST_NEGATIVE_TTL_HOURS`
  and `BERSERK_MCP_REQUESTS_PER_HOUR`. See
  [docs/releases/v1.38.0.md](docs/releases/v1.38.0.md).
- **v1.37.14** (2026-11-17) — The server now counts how often each saved query
  runs. `run_saved` and the `saved__*` tools record a call, and whether it
  returned rows, returned none or failed. `list_saved` shows `calls` and
  `last_called` for each entry. The tool list now shows the best-used saved
  queries first, not only the newest, and keeps half its places for
  human-written ones. The ranking changes when the store changes or once an
  hour, so a call alone never reorders `tools/list`. A full store now evicts
  the least-used entry the writer can see, and refuses the save when none
  qualifies. An empty result for a verified query says when it last returned
  rows. See [docs/releases/v1.37.14.md](docs/releases/v1.37.14.md).
- **v1.37.13** (2026-11-17) — `find_tool` now finds saved queries as well as
  built-in tools, in every mode. It searches all visible saved queries, not
  only the 25 listed as tools. At most two of the five candidates come from
  saved queries when a built-in tool matches. Discovery mode now lists up to five
  saved tools next to the anchor tools; set
  `BERSERK_MCP_DISCOVERY_SAVED_CAP` to change that, or `0` to list none.
  `list_saved` takes an optional `query` and returns the ten best matches.
  See [docs/releases/v1.37.13.md](docs/releases/v1.37.13.md).
- **v1.37.12** (2026-11-17) — The author ladder now passes failure history
  up. When one model fails validation, the next model sees a short note about
  what went wrong. The ladder keeps at most three notes, redacts each one, and
  fences them as data. The attempt budget does not change.
  See [docs/releases/v1.37.12.md](docs/releases/v1.37.12.md).
- **v1.37.11** (2026-11-17) — Generated queries now record the real model id
  in `generated_by.model`. Before, a missing model setting stored the provider
  name, such as "hermes". The ladder resolves the model once per attempt,
  sends that id, and records the same id.
  See [docs/releases/v1.37.11.md](docs/releases/v1.37.11.md).
- **v1.37.10** (2026-11-17) — Saved query results now carry the same
  evidence header as the built-in tools. The header shows the window, row
  count, origin, source and a stable reference. An empty result says so in
  plain words, and warns when the query has never returned rows. See
  [docs/releases/v1.37.10.md](docs/releases/v1.37.10.md).
- **v1.37.9** (2026-11-17) — `save_query` no longer reveals or replaces a
  saved query that the caller's role or tier cannot see. Such a name gets a
  short "not available" reply, and `overwrite=true` cannot replace the entry.
  See [docs/releases/v1.37.9.md](docs/releases/v1.37.9.md).
- **v1.37.8** (2026-11-17) — `save_query` now checks that a query returns
  rows. It rejects a query that matches nothing in 24 hours, unless the
  caller passes `allow_empty=true`. Then the entry carries an unverified
  mark. It also refuses the same KQL under a second name, and the pipeline
  skips such duplicates. See [docs/releases/v1.37.8.md](docs/releases/v1.37.8.md).
- **v1.37.7** (2026-11-17) — A saved query that carries `generated_by` but no
  `origin` now gets the generated-description fence. The server already
  treated such an entry as generated when it decided who sees it, but showed
  its model-written description unfenced. The fix covers `tools/list` and
  `list_saved`. `list_saved` and `review_generated` now sanitise descriptions
  as `tools/list` does, so a forged tag cannot end the fence early. See
  [docs/releases/v1.37.7.md](docs/releases/v1.37.7.md).
- **v1.37.6** (2026-11-16) — Test-only baseline for the learning-loop work. One
  doctor test now skips when the suite runs as root, because root ignores the
  directory mode it checks. A saved-query store written by v1.37.5 is now a
  test fixture, with a compatibility test for `tools/list`, `list_saved` and
  `run_saved`. The server behaves as before. See
  [docs/releases/v1.37.6.md](docs/releases/v1.37.6.md).
- **v1.37.5** (2026-11-16) — The schema snapshot is read again. Since the
  bzrk CLI changed its table output, the snapshot was empty, so
  `validate_kql` never reported an unknown field. The fetcher now asks bzrk
  for JSON, and an empty result is not cached. The unknown-field check no
  longer reports function calls or names that the query defines. See
  [docs/releases/v1.37.5.md](docs/releases/v1.37.5.md).
- **v1.37.4** (2026-11-16) — The OpenRouter webhook receiver replies as soon
  as it writes the local capture. It forwards to Berserk in the background, so
  OpenRouter stops retrying slow deliveries. It records and forwards a retried
  span once. A failed local write returns 500, so the sender retries. See
  [docs/releases/v1.37.4.md](docs/releases/v1.37.4.md).
- **v1.37.3** (2026-11-16) — OpenRouter webhook receiver fixes. Any 2xx
  from ingest counts as a successful forward. Forward failures log one
  FAILING line, a periodic summary and a RECOVERED line. The static
  signature check is constant-time, and an opt-in HMAC mode
  (`--signature-mode openrouter-hmac`) exists for signed deliveries. See
  [docs/releases/v1.37.3.md](docs/releases/v1.37.3.md).
- **v1.37.2** (2026-10-05) — Three security fixes from a Codex Security
  review. Every bzrk query now holds a query slot. Each tool call keeps its
  own query budget when calls overlap. `scan_secrets`, `detect_new_sources`
  and `self_check` fence telemetry-derived names and error text. See
  [docs/releases/v1.37.2.md](docs/releases/v1.37.2.md).
- **v1.37.1** (2026-10-04) — The `search` tool now warns about a KQL
  null trap. `where not(x > 5)` drops rows where `x` is null, because KQL
  uses three-valued logic. The description says to add `or isnull(x)`.
  See [docs/releases/v1.37.1.md](docs/releases/v1.37.1.md).
- **v1.37.0** (2026-10-04) — The server code moved out of one 6,165-line
  file. It now lives in the `berserk_mcp/` package: 16 modules, one per
  layer, and a small facade, none over 1,200 lines. Behavior does not change. `python3 berserk_mcp.py` still
  starts the server; `python3 -m berserk_mcp` also works. See
  [docs/releases/v1.37.0.md](docs/releases/v1.37.0.md).
- **v1.36.3** (2026-10-03) — Multi-day cost totals are now complete. Over
  more than about a day, the spend query hit Berserk's 10 MB summarize memory
  limit. Berserk then dropped groups and reported this only in a warning,
  which the code did not read. For 2026-09-28, a 5-day window counted 142 of
  302 API calls. The query now halves any window that hits the limit. If a
  one-hour slice still hits it, the report fails instead of showing a short
  total. See [docs/releases/v1.36.3.md](docs/releases/v1.36.3.md).
- **v1.36.2** (2026-10-02) — Usage corrections. `claude_spend_overview` now
  also reads records with `service.name` `claude-code-usage-correction`. A
  correction carries the full token usage of an older API call that reached
  Berserk without its cache tokens. The query merges it into the call by
  `message_id`, so the call still counts once. No other tool reads these
  records. See [docs/releases/v1.36.2.md](docs/releases/v1.36.2.md).
- **v1.36.1** (2026-10-02) — Current Claude prices. The pricing catalog had
  no entry for Opus 5.5, Opus 5, Sonnet 5.5, Fable 5.1 or Mythos 5.1, so
  `claude_spend_overview` priced their usage at $0. It also charged Sonnet 5
  at $3/$15 from 2026-09-01; that increase was cancelled, and Sonnet 5 stays
  at $2/$10. A test now checks each current model against the public price
  page. See [docs/releases/v1.36.1.md](docs/releases/v1.36.1.md).
- **v1.36.0** (2026-10-02) — Bounded output. `search` and saved queries
  sent the model the whole result, up to the 10 MiB stdout cap. They now
  send at most `BERSERK_MCP_MAX_OUTPUT_CHARS` characters (default 40,000,
  about 10k tokens). The server cuts JSON up to 1,000,000 characters by whole
  rows, and cuts anything larger at a line break. A note after the
  untrusted-data fence tells the model how much it received. Eight tools now
  return compact JSON, which is 32% shorter on `find_tool`. The result cache
  and the fail-cooldown table keep at most `BERSERK_MCP_CACHE_MAX_ENTRIES`
  entries (default 256). A Codex Security scan found two low-severity memory
  faults in the first version of the cut. This release fixes both. See
  [docs/releases/v1.36.0.md](docs/releases/v1.36.0.md).
- **v1.35.0** (2026-09-26) — Output redaction closes the non-JSON gaps.
  After a credential key, the redactor now removes the whole value. This
  covers YAML block scalars, quoted values with a line break, bare values
  with spaces, and typographic quotes. Prefixed keys (`db_password`, `client_secret`,
  `X-Api-Key`) and `Authorization: Basic/Digest/NTLM/Negotiate` headers are
  now caught. See [details](docs/releases/v1.35.0.md).
- **v1.34.1** (2026-09-26) — The HTTP transport now reads the body of a
  refused request before it replies. Windows resets a connection closed with
  unread data, so clients saw "connection aborted" instead of the 403, 404,
  415 or 429 status. The read stops at a fixed two-second deadline, so a slow
  unauthorised client cannot hold a server thread. See
  [details](docs/releases/v1.34.1.md).
- **v1.34.0** (2026-09-26) — Optional egress policy for sovereign or
  air-gapped deployments, ported and reworked from the unmerged
  `feat/local-only-egress-hardening` branch. `BERSERK_LOCAL_ONLY=1` refuses the
  cloud LLM providers even with keys set; `BERSERK_EGRESS_ALLOWED_HOSTS` and
  `_CIDRS` restrict every outbound integration to loopback and approved
  destinations. Every connection now resolves its host once and connects only
  to checked addresses. A loopback name must resolve to loopback. Under the
  policy, a hostname must resolve inside the approved networks. Also: an
  optional `BERSERK_MCP_MGMT_TOKEN` gate on `save_query`, a limit on stuck
  doctor probes, and `--doctor` reports the policy. Off by default; no change
  unless you set these. See [details](docs/releases/v1.34.0.md).
- **v1.33.0** (2026-09-26) — The server no longer reads or writes store
  files through symlinks. On POSIX, every store read, atomic write, and
  lock-file operation works from a parent directory that it opens without
  following symlinks. A planted symlink now makes the operation fail instead
  of redirecting it. So does a parent directory swapped after the check
  (Codex Security scan findings 3 and 5). **If you symlinked a
  store file to another location,** point the setting at the real path. See
  [details](docs/releases/v1.33.0.md).
- **v1.32.0** (2026-09-26) — DNS-rebinding protection for the HTTP
  transport is on by default (issue #84, the one open finding from the MCP
  conformance run). A loopback bind now accepts only loopback `Host` names.
  A browser `Origin` must name an allowed host. A web page therefore cannot
  reach a local server through DNS rebinding. **If you reach a
  loopback server under another hostname,** list it in
  `BERSERK_MCP_HTTP_ALLOWED_HOSTS`. See [details](docs/releases/v1.32.0.md).
- **v1.31.0** (2026-09-26) — Python 3.11 is now the minimum; 3.9 (end of
  life) and 3.10 (end of life October 2026) are dropped. CI tests 3.11, 3.12,
  3.13 and 3.14 on Ubuntu and Windows, and mypy now checks as 3.11, the real
  floor. No behaviour changes: the code already ran on 3.11+, and the only
  edits are lint fixes the new target enabled. **A host on Python 3.9 or 3.10
  must upgrade Python before installing this version.** See
  [details](docs/releases/v1.31.0.md).
- **v1.30.0** (2026-09-26) — Security hardening and small-tier consistency.
  The changes:
  - User KQL cannot read other tables in any validation mode.
  - The untrusted-data fence decodes encoded tags.
  - The server rejects unknown tool arguments.
  - Generated queries need `--approve-generated` before the small tier sees
    them.
  - Small-tier text never names a hidden tool.
  - The `since` schema is 84% smaller (about 47% fewer input tokens measured).
  - Results carry evidence fields.
  - Plaintext OpenRouter forwarding to a remote host needs
    `--allow-plaintext-remote`.
  - New fail-closed CI gates and eval case sets.
  **Read the upgrade notes** in [`docs/releases/v1.30.0.md`](docs/releases/v1.30.0.md).
- **v1.29.1** (2026-09-20) — Security and correctness fixes from a Codex
  review of 8 oversized functions:
  - FinOps helpers reject non-finite floats (an OverflowError crash).
  - The server checks the KQL table name at configure time.
  - The KQL validator has a ReDoS cap and returns early on oversized queries.
  - The server fences every network-derived excerpt in an LLM prompt.
  - `success_flag` no longer miscounts errored `api_requests`.
  - The context-size calculation includes `cache_create_1h`.
- **v1.29.0** (2026-09-20) — Decompose 933-line `_handle_call_uncached`
  dispatcher into 5 category handlers. Remove dead `_render_multi_table`.
  Fix body projection caps (240→2000) in claude search, error, and analytics
  queries for full-fidelity session forensics.
- **v1.28.0** (2026-09-03) — Model-behavior monitoring. `model_drift_check`
  and `model_drift_history` classify a canaried model's tool-routing
  accuracy over time against a calibrated noise band. A `--drift-report` CLI
  alerts on sustained degradation. Two rounds of independent Codex
  review, both fully re-verified by direct execution before and after each
  fix. See [details](docs/releases/v1.28.0.md).
- **v1.27.0** (2026-08-28) — Five security fixes from an independent Codex
  review:
  - KQL validator bypasses.
  - Unfenced telemetry attributes.
  - A gap in the injection delimiter.
  - An OAuth-header redirect leak.
  - A bug that read the text `"false"` as true.

  This release also adds `investigate_error_rate` (issue #24). This fixed,
  step-by-step tool walks a decision tree to find the cause of an elevated
  error rate. It is in the SRE/Ops lane. See
  [details](docs/releases/v1.27.0.md).
- **v1.26.0** (2026-08-24) — Untrusted-data fencing and tool tiers. Also:
  - Just-in-time tool discovery (`find_tool`, 92% measured token reduction).
  - A live quota-window check (`claude_quota_status`).
  - An `agent` parameter on the base Claude Code query tools, to query other
    ingested agents' data.
  - A schema-fetcher fix: the server cached a failed backend call as a
    "fresh" schema. See [details](docs/releases/v1.26.0.md).
- **v1.25.1** (2026-08-11) — Performance bugfixes for shipped KQL: selective
  service filtering, shallower unfiltered schema discovery, CI cost guardrails,
  and validator-derived query-budget headroom. See
  [details](docs/releases/v1.25.1.md).
- **CanonLoom bridge** (2026-08-03, commit `033d855`, "CLP-9 CanonLoom MCP
  tool bridge") — five new tools (`canonloom_run_pipeline`,
  `canonloom_list_artifacts`, `canonloom_get_artifact`,
  `canonloom_freshness_report`, `canonloom_run_history`) bridging to a
  separately-run `canonloom-server`. Landed after v1.24.0 with no dedicated
  release-notes entry; see
  [CanonLoom bridge](#canonloom-knowledge-artifact-lifecycle-bridge) below.
- **v1.24.0** (2026-07-31) — MCP 2026-07-28 adaptation and a safe-default
  HTTP transport. The MCP changes are gated modern discovery, modern result
  envelopes, structured reporting output, private cache hints, input-required
  guidance, and in-memory task lifecycle support. The HTTP listener is closed
  by default. It has auth, Host, CIDR, request-size, and concurrency limits,
  and guidance for a reverse proxy.
  See [details](docs/releases/v1.24.0.md).
- **v1.23.0** (2026-07-27) — Security remediation Phase 3:
  - Generated-content sanitization.
  - Per-deployment HMAC owner pseudonyms.
  - Spreadsheet-safe CSV.
  - Stronger model-facing fences.
  - Mandatory redaction on Discord egress.
  - Scrubbed public deployment examples.
  - Honest fixed-window Grafana dashboards.
  See [details](docs/releases/v1.23.0.md).
- **v1.22.0** (2026-07-27) — Security remediation Phases 0–2:
  - KQL guards at the execution boundary.
  - Bounded `bzrk` output.
  - Trusted binary resolution.
  - Deterministic FinOps redaction.
  - Shared cross-platform private stores.
  - Hardened HTTP for every outbound caller.
  - Strict primer configuration.
  - Offline regression coverage. See [details](docs/releases/v1.22.0.md).

Older releases are v1.2.0 through v1.21.1. They added enterprise Claude AI
FinOps, schema-grounded KQL validation, distributed-trace tools, and agent-log
analytics. They also added fleet-friendly worker tuning, the parser factory's
early fail-safes, and role profiles. Their notes are in
[`docs/releases/`](docs/releases/), one file per version.

## Why this exists

**Berserk** is a self-hosted observability engine. It uses the OTEL
standard, and it needs no fixed schema. It handles data at petabyte scale.
Berserk stores logs, metrics, and traces sent over OTLP. You query this
data with a Kusto-style language (KQL), through the `bzrk` CLI or the web
UI. Berserk is [headless by design](https://www.bzrk.dev) — built for
agents that ask questions, not for dashboards. Berserk gives you the
storage and the query engine. It still assumes the asker, human or agent,
already knows KQL.

**The gap.** LLMs handle raw query languages badly. Point a model at
`bzrk` directly, and it invents table names, mistypes fields, and wastes
tokens on retries. Two fixes seemed obvious at first: paste the schema
into the prompt, or give the model examples of KQL. Neither fix worked.
The model kept guessing. Writing the queries by hand, in advance, did
work.

**What berserk-mcp adds.** berserk-mcp sits in front of Berserk as a
translation layer. It turns observability *intents* into MCP tools — for
example `top_cpu`, `errors_by_service`, `sre_service_health`. Each tool
runs one query. berserk-mcp has already checked that query against the
live schema. The model never writes KQL. It only picks an intent and a
time window. berserk-mcp does **not** replace Berserk's storage, query
engine, or UI. It makes them **usable by an agent, and reliable even on
small or cheap models**.

berserk-mcp also adds three layers that Berserk does not have on its own:

1. **Role lanes** — each agent sees only the tools its job needs
2. **Discovery queue and auto-KQL worker** — new telemetry sources onboard with no manual query-writing
3. **Amendments log** — every `save_query` write is tracked, so a worker can post changelogs and keep the query store auditable

| Approach | Result |
|---|---|
| Berserk web UI / `bzrk` CLI | Good for a human who knows KQL. An agent cannot use it well. |
| Point an LLM at the raw CLI and schema docs | Unreliable. The model guesses table and field names, and pays for retries. |
| A generic "text-to-KQL" MCP | Still *writes* queries. Same guessing problem, one layer up. |
| **berserk-mcp** | Fixed, checked queries. The model only picks a tool and a time window. It never writes KQL. See [Choosing a model](#choosing-a-model) for the measured reliability floor by model size. |

### What this adds vs. default Berserk

Berserk is a strong observability backend for humans, on its own.
berserk-mcp does not replace any part of it. berserk-mcp sits next to
Berserk and adds a surface built for agents.

Since v1.1.0, Berserk also ships its own agent: a `Chat` tab in the web UI.
It has its own tool-calling loop, doc search, and model picker. This is a
different kind of agent from berserk-mcp, not a smaller version of it. It
writes its own free-form queries at chat time. berserk-mcp never does
this. Every question maps to one fixed, checked query. The model only
selects it. This matters in practice. We tested Berserk's native `Chat`
against our own deployment. It could not finish a basic question. It
never picked a valid database, so every `list_tables`/`query` call it made
failed. Full detail is in [the issue we
filed](https://github.com/berserkdb/helm-charts/issues/2).

| Capability | Default Berserk | berserk-mcp |
|---|---|---|
| Ingest OTLP logs / metrics / traces | ✅ core | reuses |
| KQL query engine + storage | ✅ core | reuses (read-only) |
| Web UI + `bzrk` CLI for humans | ✅ core | reuses |
| Token auth, profiles | ✅ core | reuses (`bzrk` holds the token) |
| **MCP surface for LLMs / agents** | — | ✅ |
| **General-purpose chat agent** (web UI `Chat` tab, v1.1.0) | ✅ — authors its own free-form queries at chat time; broken on our reference deployment as of v1.1.0 (see above) | not applicable — berserk-mcp never authors free-form KQL |
| **Common questions answered without authoring KQL** | requires correct Kusto → small models fail | ✅ fixed verified tools |
| **Role-aware tool filtering** (SRE / SOC / Claude / Ops lanes) | — | ✅ `BERSERK_MCP_ROLE` env var |
| **Role primers** injected at `initialize` | — | ✅ KQL rules, thresholds, routing guidance per lane |
| **Telemetry-shape discovery** | partial (`.show tables`) | ✅ `list_metrics` · `discover_schema` · `container_hosts` |
| **Custom-query persistence** as named, reusable tools | UI has a Query Library. Berserk documents no API or CLI verb to create, list, or share a saved query programmatically | ✅ `save_query` (verify-before-persist) → `run_saved`, agent-readable |
| **Automated source onboarding** | — | ✅ `request_discovery` → worker → saved query, no KQL authoring needed |
| **LLM parser factory** — detect a new source, auto-author + verify a KQL query pack | — | ✅ `detect_new_sources` · `generate_parser` · `run_discovery_worker` · `review_generated` (ASIM-agent-style; see [below](#parser-factory-llm-generated-query-packs)) |
| **Query changelog / amendments log** | — | ✅ every `save_query` write tracked; `--worker` posts a Discord diff if [alerting is configured](#configuring-discord-alerts) |
| **Two-lane cost model** (cheap default · on-demand `@deep`) | — | ✅ tool descriptions + annotations make this safe |
| **KQL-injection guards** on free-text inputs | n/a (humans) | ✅ service-name allowlist · `claude_search` reject-list |
| **Trace/span analysis** — find slow/failed traces, reconstruct a span tree with correlated logs | — | ✅ `trace_find_slow` · `trace_find_errors` · `trace_analyze` (v1.14.0; see [Trace tools](#trace-tools-all-lanes)) |
| **Model-behavior monitoring** — detect provider changes and routing-quality regressions via scored canary and fingerprints | — | ✅ `model_drift_check` · `model_drift_history` (v1.28.0; see [Model-behavior monitoring tools](#model-behavior-monitoring-tools-all-lanes)) |
| **Knowledge-artifact lifecycle pipeline** (source URL → validated skill artifact) | — | ✅ `canonloom_run_pipeline` · `canonloom_list_artifacts` · `canonloom_get_artifact` · `canonloom_freshness_report` · `canonloom_run_history`, bridged to a separate `canonloom-server` (see [CanonLoom bridge](#canonloom-knowledge-artifact-lifecycle-bridge)) |

### Why this complements Berserk's native MCP (not competes with it)

Berserk ships its own MCP server, `bzrk mcp`. It is a raw query console. It
runs `query`/`start_query` sessions. It offers table and database
discovery, and `get_docs` for KQL reference. Its design assumes the agent
writes its own KQL. This console suits a skilled human KQL author well. It
is the wrong everyday tool for most models. They guess table names, get
aggregations wrong, and waste tokens on retries.

berserk-mcp is a **fixed layer on top of the same backend**. The model
picks a checked intent. berserk-mcp does the math. The answer comes back
as a conclusion — a verdict, a baseline change, a cost trend — not a row
dump.

Use the native MCP server when a skilled KQL author drives the session.
Use berserk-mcp when you want *any* model, including small local ones, to
answer reliably. Both servers can run side by side in the same client,
with no conflict.

### Sovereign and defense deployments (fully local stack)

Every layer of this stack can run on hardware you own. No data needs to
leave your network. This suits sovereignty-constrained, defense, and
air-gapped environments:

- **Berserk** is self-hosted. Telemetry never leaves your network.
- **berserk-mcp** uses only the Python standard library. It has no
  third-party packages and sends no telemetry of its own. It never
  contacts an outside service on its own. You can read and check its five
  small files in an afternoon.
- **The LLM layer can run locally too.** The parser factory's provider
  ladder speaks the OpenAI-compatible API. Any local open-weight model
  works as the `hermes` endpoint — through Ollama, llama.cpp, vLLM, or LM
  Studio. You do not need a frontier API. The fixed-query design also
  lowers the skill the model needs. It only picks a tool and a time
  window. It never writes KQL.
- **Defense-in-depth on the egress path.** Even when you configure an LLM
  endpoint, it receives only structural telemetry — key names, shapes,
  redacted excerpts. It never receives raw values. The endpoint URL must
  match an allowed scheme, and only an operator can set it.

**What we have checked about self-hosted model use**, not only claimed. This corrects earlier guidance in this section. That guidance
claimed "small local models route reliably." We measured this. The claim
did not hold.

#### How we tested this, and what we found

We ran a real eval. We did not rely on a published benchmark. Local
models ran through Ollama, on real hardware. Hosted models ran through
OpenRouter, the same way a production deployment would call them. Every
model answered the same 41 test cases, from `evals/router_cases.jsonl`,
against berserk-mcp's own real tool schema — 69 tools, the schema size at
test time. We measured four things per model: tool-selection accuracy,
argument accuracy, latency (median and p95), and real billed cost per
call. Cost came from the API's own reported figure, not a sticker-price
guess. Test date: 2026-08-22/23. Full method, raw findings, and later
re-checks: [docs/model-routing-cost-validation-2026-08-23.md](docs/model-routing-cost-validation-2026-08-23.md).

| Model | Tool-selection accuracy | Argument accuracy | Latency (median / p95) | Real cost per call |
|---|---|---|---|---|
| `deepseek/deepseek-chat` | 93% | 98% | 4.2s / 4.7s | $0.0114 (never caches) |
| `stealth/ox-alpha` | 93% | 93% | 7.3s / 20.8s | $0 (promotional pricing, not durable) |
| `deepseek/deepseek-v4-flash` | 88% | 93% | 3.6s / 12.7s | $0.0003 (caches 5.5x) |
| `mistralai/mistral-saba` | 83% | 90% | 0.76s / 1.5s | $0.00056 (caches 10x) |
| `mistralai/mistral-small-3.2-24b-instruct` (open-weight, self-hostable) | 78% | 90% | 1.2s / 3.2s | n/a — local candidate |
| `mistralai/mistral-nemo` | 63% | 85% | 1.6s / 4.0s | $0.0005 |
| *mock keyword-match baseline* | *65.9%* | — | — | — |
| `Qwen2.5:7b` (local) | 7% | 63% | — | free / local |
| `Llama3.1:8b` (local) | 5% | 66% | — | free / local |

This table is what the claims below rest on:

- **7-8B local models do not work well enough.** Qwen2.5:7b and Llama3.1:8b
  scored 7% and 5% tool-selection accuracy — far below the keyword-match
  baseline of 65.9%. Public tool-calling benchmarks (BFCL) rank these
  model families well. But those benchmarks test a much smaller tool
  count. They do not predict how a model performs at this schema size
  (see the now-outdated shortlist in
  [`evals/model-eval-plan.md`](evals/model-eval-plan.md)).
- **The measured reliability floor is the ~24B parameter class.**
  `mistral-small-3.2-24b-instruct` is the only model in this test that is
  both open-weight and self-hostable. It clears the baseline. It is Apache
  2.0, on Hugging Face, and needs about 55GB of GPU RAM at bf16.
  `mistral-saba` scores close behind it, but is proprietary and API-only —
  not a self-hosting candidate despite the similar accuracy.
- **Run it role-scoped. The configuration matters more than the model.**
  Re-measured on 2026-09-03 against the current 51-case set, the same model
  scores differently in each role lane:

  | Lane | Tools | Tool-selection accuracy |
  |---|---|---|
  | `ops` | 23 | 100% |
  | `sre` | 32 | 96% |
  | `soc` | 31 | 95% |
  | `claude` | 46 | 89% |
  | `all` (no role set) | 74 | 80% |

  The penalty at `all` is not raw tool count. It is cross-lane competitor
  contamination: a `claude_*` prompt loses to a similarly-worded tool from
  the SRE or core lane (for example `claude_search` losing to `search`).
  Setting `BERSERK_MCP_ROLE` removes those competitors and recovers the
  accuracy. Full data and method:
  [docs/mistral-small-optimization-plan-2026-09-03.md](docs/mistral-small-optimization-plan-2026-09-03.md).
- **Still unverified: local behavior.** Every number above comes from the
  same OpenRouter-hosted test as the other candidates, not from a real
  local deployment. Speed and behavior at the intended quantization, on
  real hardware, have not been checked. The tool schema alone is about 8K
  estimated tokens at `ops` and 12K at `sre`. So the 8k-context local target
  in the dev brief does not fit any role lane (see the plan document above).
- `mistral-nemo`, one size class down at about 12B, scored *below* the
  keyword-match baseline. Do not assume a smaller model works well
  anywhere in this range.
- **For a sovereign deployment today,** plan for a model of 24B parameters
  or more, on an open license, with a GPU. Do not plan for a small model. A fully local setup with a genuinely small (7-8B) first tier is
  not yet a checked, working setup for this server's tool count.

#### Bridging Berserk's two use cases: AI Ops without leaving the sovereign boundary

Berserk's own positioning covers two cases.
[AI Ops](https://www.bzrk.dev/use-cases/ai-ops/) says any MCP-aware agent
can query your telemetry directly.
[Defence](https://www.bzrk.dev/use-cases/defense/) says nothing should
leave the boundary you control. Taken on their own, these two cases
conflict. The AI Ops case assumes a capable model that writes its own KQL
and reasons over raw results. But a frontier model is itself an outside
dependency, and the Defence case rules that out. Berserk solves this for
the *data*: self-hosted, WORM storage, no foreign jurisdiction. It does
not solve this for the *reasoning layer* on top of the data.

berserk-mcp closes that gap. The model only ever picks a tool and a time
window. It never writes KQL and never sees raw values. So a small, local,
open-weight model can drive the whole interaction reliably. The result is
the AI Ops experience: agents ask questions instead of humans reading
dashboards. The whole agent loop stays inside the sovereign boundary, not
only the telemetry store.

This is not a hypothetical case. One real deployment uses a Discord-facing
local agent to answer on-call questions against Berserk. The agent logs
every tool call. It logs every full prompt and reply too. It sends all of
this back into Berserk itself, as structured, queryable records: model
name, redacted arguments, redacted results, and session ID. Berserk's AI
Ops page describes this same idea in its Ethira governance case study: a
durable, checkable record of what the agent did. Here, it runs
end-to-end against berserk-mcp, not a custom-built integration. The
`claude_*` tool family (`claude_cost_report`, `claude_token_burn`,
`claude_workflow_insights`, and others) gives the same token-use and BI
story that page describes. These tools already work, and already answer
real queries.

The target setup is **two-tier, fully local**. A local open-weight model
at the measured reliability floor (~24B class — see above) handles the
everyday calls. The goal is 80% or more of all interactions handled this
way. The model escalates to a larger, local open-weight model only for
`@deep` work: parser generation, deep-dive synthesis, incident write-ups.
"Small" here means the smaller of the two local tiers, not a 7-8B model.
We tested 7-8B models, and they are not reliable enough for either tier.
We built and tested the escalation logic itself — a rule that decides when
to route up — against a cloud-hosted small/deep pair, in
`evals/escalation_policy.py`. We still need to pick and check the real
local model for each tier, on real hardware. The original measurement plan
is in [`evals/model-eval-plan.md`](evals/model-eval-plan.md) (Part 3).
Read its Part 1 benchmark shortlist with caution. It predates the real
test above, and its picks did not hold up at this server's real tool
count.

---

## Architecture

### How the lanes talk to each other and to Berserk

```mermaid
flowchart LR
  classDef user      fill:#0d1117,stroke:#58a6ff,color:#c9d1d9
  classDef mcp       fill:#161b22,stroke:#8b949e,color:#c9d1d9
  classDef security  fill:#3a0d0d,stroke:#f85149,color:#c9d1d9
  classDef berserk   fill:#1d1d3a,stroke:#a371f7,color:#c9d1d9

  User([User / agent · Claude Code, Claude Desktop, etc.]):::user

  subgraph M["berserk-mcp (stdio · zero-dep Python)"]
    direction TB
    Tools["Tools\nquery · discover · learn"]:::mcp
    Redact["Secret / PII filter\nruns on every response"]:::security
    Tools --> Redact
  end

  subgraph T["Token boundary"]
    direction TB
    Bzrk["bzrk CLI\nholds the bearer token"]:::berserk
  end

  subgraph B["Your Berserk instance"]
    direction TB
    Gw[("KQL engine + storage")]:::berserk
  end

  User -- "ask a question" --> Tools
  Tools -. "argv, no shell" .-> Bzrk
  Bzrk -- "read-only, bearer auth" --> Gw
  Redact -- "filtered answer" --> User
```

Two things worth knowing about this diagram:

1. **The bearer token never enters this code.** `bzrk` owns the token in its own configuration. berserk-mcp invokes it with an argv list: no shell, no token in berserk-mcp process memory, no token in berserk-mcp logs. Private-file permissions are platform-specific — see [Security](#security).
2. **Every tool response passes through the secret/PII filter before reaching a model.** It fails closed: if the redaction mode is unset, it defaults to the safest setting (`redact`) rather than passing text through unfiltered.

This diagram covers the core, always-on path. berserk-mcp also bridges
optionally to CanonLoom — a separate project, reached over plain HTTP,
purely opt-in via `CANONLOOM_SERVER_URL`. Every `canonloom_*` tool checks
that variable at call time. If it is unset, the tool returns a clear
configuration error. Nothing in the diagram above needs CanonLoom to run.

This is the high-level picture. Other sections of this README, and the tool
descriptions, cover the cheap/deep model split, the learning-loop cache, the
discovery worker, role filtering, and transport options.

### Optional: two-lane model split, OpenRouter-backed

The diagram above shows one model talking to berserk-mcp. In practice most
deployments split that into two lanes, and either lane can be pointed at
OpenRouter instead of calling Anthropic/OpenAI directly.

```mermaid
flowchart TB
  classDef cheap  fill:#0d3a1d,stroke:#3fb950,color:#c9d1d9
  classDef deep   fill:#3a1d0d,stroke:#d29922,color:#c9d1d9
  classDef mcp    fill:#161b22,stroke:#8b949e,color:#c9d1d9
  classDef router fill:#1d1d3a,stroke:#a371f7,color:#c9d1d9

  subgraph H["MCP host"]
    direction TB
    Cheap["⚡ default lane\npicks tools + time windows\ncheap/local model"]:::cheap
    Deep["🧠 @deep lane\nauthors + verifies KQL\ngenerate_parser · discover-worker"]:::deep
  end

  Cheap -- "tools/call, role-filtered" --> M["berserk-mcp"]:::mcp
  Deep -- "generate_parser / run_discovery_worker" --> M

  subgraph OR["Optional: OpenRouter"]
    direction TB
    RouterNode["any model on OpenRouter's catalog"]:::router
  end

  M -. "BERSERK_LLM_HERMES_URL points here instead of\nAnthropic/OpenAI directly, first in BERSERK_LLM_LADDER" .-> OR
```

**How it works:** berserk-mcp makes its own LLM calls only from
`generate_parser` and the discovery worker, to author and verify KQL. The
query path in the diagram above makes none. These calls go through a provider
ladder (`BERSERK_LLM_LADDER`, default `hermes,openai,anthropic`), which tries
each configured provider in order.

`hermes` is not a vendor. It is any OpenAI-compatible `/chat/completions`
endpoint, set with `BERSERK_LLM_HERMES_URL`. To route that lane through
OpenRouter, point it at `https://openrouter.ai/api/v1/chat/completions` with
an OpenRouter API key. You then pay for the model you choose on OpenRouter,
not Anthropic or OpenAI directly.

This ladder is separate from the MCP host's cheap/deep model choice. The
client that runs berserk-mcp (Claude Code, Claude Desktop, and so on) makes
that choice, not berserk-mcp.

### Example ingestion topology (not shown in the diagram)

The diagram above covers the **query path**: how an agent asks questions.
The **ingestion path** is separate. A typical deployment runs a lightweight
journal forwarder on each monitored host. It tails explicitly selected
services and ships OTLP log payloads through a local collector into the
Berserk gateway. Each service uses its own
`resource['service.name']`, so `list_services`, `logs_for_service`, and
`search` filter by the workload rather than the forwarding mechanism. Keep
real host and service inventories in private deployment documentation.

---

## Role lanes

Set `BERSERK_MCP_ROLE` to scope what an agent sees. The filter applies at the
MCP protocol level. An unrelated tool never appears in `tools/list`, so it
cannot be called by accident and cannot be injected into context.

| Role | `BERSERK_MCP_ROLE` | Gets | Typical agent |
|---|---|---|---|
| SRE | `sre` | Core tools + SRE tools (error rate, host headroom, ingest health, service health, top errors) | On-call Slack bot, editor assistant |
| SOC | `soc` | Core tools + SOC tools (high-severity logs, log spike, new services, repeated errors, incident timeline) | Security monitoring agent |
| Claude Code | `claude` | Core tools + Claude telemetry, AI spend, feature economics, data quality, and governed harness recommendations | Developer workflow and AI FinOps assistant |
| Ops | `ops` | Core tools only (no lane-specific tools) | Operator shell, admin scripts |
| Windows forensics | `windows-forensics` | Core tools; a stub lane for Windows event telemetry, whose own tools are not built yet | Endpoint investigation (planned) |
| Default | `all` (or unset) | All tools | Development, evaluation |

### Tool tiers

Tiers are independent of lanes. A lane answers "which job function?"; a tier
answers "may this caller author KQL or drive a pipeline?". The **small** tier
hides the 13 tools that do: `search`, `validate_kql`, `save_query`,
`generate_parser`, `review_generated`, `run_discovery_worker`,
`suggest_ingestion`, `self_check`, and the five `canonloom_*` tools. The
**deep** tier shows them. Saved queries (`list_saved`, `run_saved`,
`saved__*`) and schema tools stay in the small tier: running a verified query
is exactly what it is for.

| Lane | Default tier | Tools | `tools/list` bytes |
|---|---|---:|---:|
| `all` | deep | 74 | 58,511 |
| `claude` | small | 46 | 35,317 |
| `sre` | small | 32 | 23,144 |
| `soc` | small | 31 | 22,182 |
| `ops` | small | 23 | 15,670 |
| `windows-forensics` | small | 23 | 15,670 |

Measured for v1.30.0 with an empty saved-query store. Every lane except `all`
defaults to the small tier; set `BERSERK_MCP_TIER=small` or `deep` to
override. At startup the server logs how many tools the tier hides and how to
restore them, and `self_check` reports the resolved tier.

Two rules keep the tiers honest:

- **A hidden tool looks like a tool that does not exist.** `tools/call` on it
  returns `unknown tool: <name>`, so neither its existence nor its schema
  leaks. For the same reason, small-tier text never names a hidden tool. This
  covers instructions, primers, tool descriptions, and empty-result next
  steps. A model sent to a hidden tool would have no way to recover.
  `tests/test_tier_text.py` checks every lane and tier in a fresh process.
- **Arguments must be declared.** `tools/call` rejects an argument name the
  tool's schema does not declare and lists the valid ones, e.g.
  `unknown argument 'svc' for detect_anomalies; valid: service, since`.
  Before v1.30.0 a misspelled filter was ignored, so the call ran unfiltered
  and the answer looked filtered.

### Role primers

When a lane connects, berserk-mcp injects a markdown primer into the MCP
`initialize` response, before the standard instructions. Each primer carries:

- **Tool routing table** — which tool to reach for first, for each intent
- **Escalation thresholds** — for example CPU load > 2.0, memory > 85%, error rate > 10/min, ingest lag > 30 s
- **KQL authoring rules** — time window defaults, field name conventions, aggregation patterns
- **Discovery flow guidance** — when to call `request_discovery` instead of authoring ad-hoc KQL

This means the agent config needs no prompt engineering. The routing
knowledge travels with berserk-mcp.

Primers live in `primers/<role>.md`, next to the server file. An explicit
`BERSERK_MCP_PRIMERS_DIR` must be absolute and contain a readable `<role>.md`
for the active lane; otherwise startup fails with a configuration error. The
`all` role receives no primer and routes from tool descriptions directly.

The small tier hides the KQL-authoring tools, so its guidance must not send the
model to them. End a primer line with `<!-- deep-tier -->` to keep it out of the
small tier; the deep tier shows the line without the marker. Tool descriptions
and empty-result next steps drop any sentence that names a tool hidden in the
current lane and tier. If an active primer still names a hidden tool, startup
logs a warning naming it.

---

## Tools

### Core tools (all lanes)

| Tool | What it answers |
|---|---|
| `list_containers` | Containers currently sending metrics (with sample counts). |
| `top_cpu` | Containers ranked by CPU %. Use for container-specific questions; for host CPU use `host_cpu`. |
| `top_memory` | Containers ranked by memory (MB). Use for container-specific questions; for host memory use `host_memory`. |
| `errors_by_service` | ERROR-level log counts grouped by service. |
| `list_services` | All services/sources, with log vs metric breakdown. |
| `list_hosts` | All hosts reporting telemetry, by record count. |
| `host_cpu` | Per-**host** CPU (1-minute load average). Default for ambiguous whole-machine CPU questions. |
| `host_memory` | Per-**host** memory used (GB). Default for ambiguous whole-machine memory questions. |
| `container_hosts` | Which host/VM each container runs on (join key for container↔host questions). |
| `logs_for_service` | Recent log lines for one service. |
| `schema` | Live tables + column schema introspection. |
| `list_metrics` | Every metric name being ingested, with counts (discovery). |
| `discover_schema` | Field metadata (type, cardinality, representative values) via Berserk's native `fieldstats`, plus a structural presence sample, to learn an unknown source without exporting raw telemetry (v1.17.0; previously `bag_keys`-based). |
| `validate_kql` | Validate custom KQL before saving or running it. Static mode checks syntax shape, schema fields, bounds, and cost-risk without executing the query; live mode is opt-in and returns a runtime receipt when enabled. |
| `bzrk_query_perf` | Berserk query engine latency percentiles (p50/p95/p99 in µs). |
| `search` | Run custom KQL against the configured table (escape hatch; deep tier only). A query that reads another table (`union`, `join`, `where x in (Table)`, and similar) is refused in every validation mode. Static validation runs before execution in the default `warn` mode. Save the result with `save_query` once it works. Fields are nested `resource`/`attributes`, not flat columns — for example `resource['service.name']`, not `service_name`. Call `discover_schema` first if you don't know the field names for a source. |

Every query tool takes an optional `since` argument (`"15m ago"`, `"1h ago"`,
`"2d ago"`, …) with a sensible per-tool default.

**Per-host vs. per-container:** `host_cpu` and `host_memory` report per **host**. `top_cpu` and `top_memory` report per **container**. The tool descriptions cross-reference each other, so the model picks the right one. For an ambiguous whole-machine question — for example "what's hammering the server?" — always prefer the host tools.

### SRE tools (`sre` lane only)

| Tool | What it answers |
|---|---|
| `sre_error_rate` | Error log events by service grouped per minute — "is the error rate climbing?" |
| `investigate_error_rate` | Fixed decision-tree root-cause walk for an elevated error rate — errors_by_service → correlated log-spike → failing traces, one hop per call. Before it reports "no errors", it checks that logs are arriving, so a silent source reads as silence, not health. It also reports the previous window's error rate as context; branching still uses the fixed >10/min threshold. |
| `sre_host_headroom` | CPU load and memory by host — "which VM is saturated?" |
| `sre_ingest_health` | Berserk ingest lag and dropped data — "is observability lagging?" |
| `sre_service_health` | Full health summary for one named service: event volume, error count, log/metric split, last seen. |
| `sre_top_error_messages` | Most-repeated error messages by service — "what error should I investigate first?" |
| `detect_anomalies` | Statistical service-volume anomaly detection using zero-filled series. |
| `forecast_capacity` | Native trend fit for an allowlisted host gauge; refuses weak forecasts. |

### SOC tools (`soc` lane only)

| Tool | What it answers |
|---|---|
| `soc_high_severity_logs` | Recent CRITICAL/FATAL log lines with service and message text. |
| `soc_log_spike` | Per-minute log volume for each service, raw counts — "which source is spiking?" For statistical anomalies, use `detect_anomalies`. |
| `soc_new_services` | Services ordered by first event inside the query window (not first ever). For sources never seen before, use `detect_new_sources`. |
| `soc_repeated_errors` | Error messages that repeat persistently — probes, loops, stuck processes. |
| `soc_timeline` | Full incident timeline for one named service: timestamps, severity, metric names, message snippets. |
| `detect_anomalies` | Statistical service-volume anomaly detection using zero-filled series. |
| `find_similar` | Meaning-based log search when semantic indexing is enabled. |
| `scan_secrets` | Aggregate potential-secret counts by service/type with first-seen timestamps. Values are never returned. |

### Claude Code tools (`claude` lane only)

If you ship Claude Code session logs into Berserk (service name `claude-code`), these
tools mine that data. See [docs/claude-code.md](docs/claude-code.md) for the pipeline.

| Tool | What it answers |
|---|---|
| `claude_recent` | Recent Claude Code events — type, role, model, tool names, error flag. |
| `claude_sessions` | Sessions rollup — event counts, first/last seen, assistant turns, tool turns, error count. |
| `claude_tools` | Tool-use histogram — how many times each tool (Bash, Edit, Read, …) was called. |
| `claude_errors` | Failed tool results with message snippets. |
| `claude_search` | Full-text search across Claude Code message and tool bodies. |
| `claude_quota_status` | Live quota-window check: reads Anthropic's account-usage endpoint when available (macOS only), falling back to a log-derived token estimate over the trailing window otherwise. Doesn't require the ingestion daemon running. |
| `claude_loop_check` | Flags sessions that repeat the same tool/target, retry the same error, or oscillate between calls. |
| `claude_model_fit` | Heuristic model-tier fit: frontier model on trivial work, or cheap model on complex/repetitive work. Not a billing statement. |
| `claude_token_burn` | Token burn per session and progress unit, using exact usage attributes when present and a labeled estimate otherwise. |
| `claude_cost_report` | Multi-day cost report: per-day burn with exact/estimated labels, per-model split, optional per-project attribution from file paths, and a burn-growing/flat/declining trend verdict backed by Berserk's native `series_fit_line` (reports R², v1.17.0). |
| `claude_session_deep_dive` | One session's timeline: contiguous tool phases with error counts, activity gaps over 5 minutes, cumulative burn, and a loop verdict. |
| `claude_workflow_insights` | Cross-session patterns: most common tool sequences, error hotspots by tool+target, top-decile burn-per-target sessions. |
| `claude_spend_overview` | Token classes, public API-equivalent spend, cache ratio, trends, attribution, and pricing coverage grouped by business or technical dimension. |
| `claude_feature_cost` | Planned/actual developer hours and AI budget/spend, completion forecast, repositories, agents, harnesses, and delivery outcomes for one feature. |
| `claude_project_economics` | Feature and repository economics within one project, including unattributed spend and data-quality coverage. |
| `claude_efficiency_insights` | Evidence for expensive models, operations, retries, loops, cache misses, context growth, and agent fan-out. |
| `claude_harness_recommendations` | Deterministic, stable-ID harness amendments with confidence, risk, validation window, and rollback criteria. |
| `claude_record_recommendation_decision` | Append-only approval, rejection, or deferral audit record. Owners use a deployment-scoped HMAC pseudonym; rationale is stored as a hash. |
| `claude_optimization_impact` | Matched before/after harness comparison with keep, rollback, no-change, or insufficient-evidence verdict. |
| `claude_management_report` | Portfolio, project, or feature summary as readable Markdown plus versioned structured JSON. |
| `claude_generate_dashboard` | Privacy-safe Markdown or self-contained HTML snapshot beneath the configured report directory. |

`claude_recent`, `claude_sessions`, `claude_tools`, `claude_errors`, and
`claude_search` accept an optional `agent` parameter (default
`claude-code`) to query a different ingested agent's data instead — for
example `agent="codex-cli"`. Every other tool in this table is still
Claude-Code-specific.

### Agent-log intelligence

A read-only analytics layer for the `claude` lane (v1.12.0; see
[release notes](docs/releases/v1.12.0.md)):

- `claude_loop_check` groups tool calls by session. Two calls are the same when the tool and the start of its input (1,000 characters) match. It reports the repetition ratio, the top repeated call, the error-retry count, and a verdict: `healthy`, `some-repetition`, or `likely-looping`.
- `claude_model_fit` maps model names to a coarse tier (`frontier`, `mid`, `cheap`). It compares that tier to a complexity proxy built from tool count, errors, duration, and loop signals.
- `claude_token_burn` uses `claude.tokens_input` and `claude.tokens_output` when present. When they are absent, it falls back per session to `body characters / 4`. `tokens` includes cached tokens, shown as `cache_write` and `cache_read`; `fresh` is input plus output. It computes burn per distinct tool plus inferred file target, and highlights top-decile burn. Every result labels its source as exact or estimated.
- `--agent-report` runs all three checks headlessly. It exits non-zero when a session is likely looping or underpowered, so cron or systemd can pipe the stdout summary to an alert transport. The alert threshold leaves out "high-burn" on its own. That marker is relative: it is a top-decile ranking, so some session always has it:

```bash
berserk-mcp --agent-report --since "6h ago"
berserk-mcp --agent-report --agent-report-mode weekly --agent-report-json --since "7d ago"
```

**Phase J deep analytics (v1.15.0; see [release notes](docs/releases/v1.15.0.md)):**
three tools extend this layer. `claude_cost_report` adds multi-day cost
trends. `claude_session_deep_dive` adds per-session timeline drilldowns.
`claude_workflow_insights` adds cross-session workflow patterns. Per-project cost
attribution infers a project name from file-target paths: it uses the
directory before the first marker segment (`src`, `tests`, `lib`, `pkg`).
Override this with `BERSERK_MCP_PROJECT_MARKERS`.

`claude_token_burn`, `claude_loop_check`, and `claude_model_fit` parse real
`bzrk --json` output directly — `_json_records()` unwraps `Tables[0].rows`
against `Tables[0].schema.columns`, matching each row's positional array to
its column order. `claude.tokens_input` and `claude.tokens_output` are the
real attribute names used for exact token counts. See
[the v1.14.1 release notes](docs/releases/v1.14.1.md) for the silent-failure
bug this fixed and the live-verification story behind it.

### Secret detection and output redaction

A stdlib-only secret scanner at the MCP output boundary (v1.12.0; see
[release notes](docs/releases/v1.12.0.md)). `BERSERK_MCP_REDACT` controls
how every `tools/call` result is handled:

- `redact` (default since F-009, 2026-07-20) replaces detected values with typed placeholders, such as `[REDACTED:aws_key]`.
- `flag` leaves the result intact and prepends a warning when a secret is detected. This is an explicit opt-in away from the safer default. berserk-mcp logs a startup warning to stderr when you set this.
- `off` disables output scanning entirely. This is also an explicit opt-in, with a startup warning.

An unrecognized `BERSERK_MCP_REDACT` value fails **closed** to `redact`, the
strictest mode, never to a weaker one.

The scanner recognizes common cloud/provider credentials, private keys,
JWTs, bearer tokens, `Authorization` headers, and generic password, secret,
token and key assignments. Since v1.35.0, a matched key removes the whole
value, not only its first word. This works in JSON, YAML, logfmt, and prose.
It covers values with spaces, quoted values that span lines, YAML block
scalars (`key: |`), and typographic or backtick quotes. Prefixed keys such as `db_password`,
`client_secret`, `X-Api-Key` and `spring.datasource.password` also match. The
rule is to redact too much rather than leak a tail. High-entropy
matching is opt-in, because it is false-positive-prone. Email, IP, and
Luhn-validated credit-card checks are each individually selectable.
`scan_secrets` audits recent log bodies but returns only aggregate counts and
timestamps; it never returns the matched values. This protects MCP output
only. You must still remove secrets already stored in Berserk at ingest, and
rotate any exposed credentials.

### Learning loop tools (all lanes)

| Tool | What it answers / does |
|---|---|
| `list_saved` | List saved queries visible to the current role. Check here before authoring new KQL. |
| `run_saved` | Run a saved query by name — deterministic, no KQL authoring. |
| `save_query` | Verify a KQL query runs and returns rows, then persist it under a name (with optional role tag). Logs every write to the amendments log. |
| `request_query` | Queue a question that no fixed or saved tool answers. Every role and both tiers can call it. |

`save_query` runs the query once to verify it. If the result is empty, it runs
the query again over 24 hours. It rejects a query that still matches nothing,
because a wrong field name silently matches zero rows. Pass `allow_empty=true`
(a JSON boolean) to save it anyway when an empty result is normal. The entry
then carries `rows_verified: false`. `save_query` also refuses KQL that matches
a visible saved query under another name. It ignores extra whitespace outside
quoted text. `overwrite=true` replaces a query of the same name only. It does
not bypass this check.

`request_query` is the fallback when no fixed or saved tool fits a question. The
model sends the question and may add a service, the tools it tried, the failed
KQL and the error. The server first looks for a visible saved query that fits
and names it if one does. Otherwise it queues the question and replies that
the answer is not available yet. Asking the same question again returns its
state instead of a second request. The same question about another `service` is
a new request. The store removes secrets and personal data
from the text before it writes the file. No reply repeats the question. The server accepts 20 new requests an hour by
default, and never more than 1000 (`BERSERK_MCP_REQUESTS_PER_HOUR`). A request that fails blocks the same question
for one hour (`BERSERK_MCP_REQUEST_NEGATIVE_TTL_HOURS`). This release only
queues requests. A later release adds the author pass that writes the query.

`run_saved` and the `saved__*` tools wrap a successful result in a one-line
header. The header shows `window=`, `rows=`, `origin=`, `source=saved:<name>`,
`redaction=`, `at=` and `ref=`. A generated entry also shows `review=`. An entry
saved with `allow_empty=true` shows `rows_verified=false`. The header sits
outside the untrusted-data fence, and the rows stay inside it. An empty result
returns a short sentence instead of the rows. For an entry that never returned
rows, the sentence warns that an empty result is not a clean answer. A saved
count of 0 is an answer and appears as normal. Set `BERSERK_MCP_ENVELOPE=0` to
remove the header.

The server counts every run of a saved query in `usage_stats.json`, beside the
saved-query file. A call, a call that returned no rows and a failed call each
have a counter. Recording a call never fails the call and never rewrites the
saved-query file. `list_saved` shows `calls` and `last_called` for each entry.
The `saved__*` tools in `tools/list` follow a ranking: most calls first, then
the latest call, then the newest entry. Human-written entries keep at least
half of the places. The ranking changes when the store changes or after one
hour, so calls alone never reorder `tools/list`. When the store is full, a new
save removes the least-used entry. It removes only an entry that the writing
role and tier can see. A generated save never removes a human-written entry. If
no entry qualifies, the server refuses the save and writes nothing.

### Ingestion advisor

`suggest_ingestion` is an all-lane read-only tool (v1.12.0; see
[release notes](docs/releases/v1.12.0.md)), backed by the editable
`ingestion_catalog.json` knowledge base. The tool recommends concrete
sources, explains why each source matters, names an ingestion mechanism,
and labels its maturity: `turnkey`, `collector-receiver`,
`bridge-required`, or `manual`.

Seeded use cases:

- `sre/aws-cloud-native`
- `sre/azure`
- `sre/onprem-ad-health`
- `soc/endpoint-identity`
- `change-management/ansible`
- `scom`

Set `check_gap=true` to compare service and metric hints with the live
Berserk inventory. Each recommendation is marked `present` or `missing`, with
the matching signal or the exact ingestion action. For example:

```text
suggest_ingestion role_or_usecase=sre/onprem-ad-health check_gap=true
```

The AD path recommends Security, System, and Directory Service channels
through the OTel Collector `windowseventlog` receiver. The Ansible path uses
the `community.general.opentelemetry` callback. SCOM is explicitly
`bridge-required`: it needs a read-only REST/API or warehouse-SQL-to-OTLP
bridge. The advisor does not claim a native SCOM OTel receiver exists.

### Discovery tools (all lanes)

| Tool | What it does |
|---|---|
| `request_discovery` | Queue a newly-added service or metric for automated onboarding. Validates the source exists in Berserk before accepting. |
| `discovery_status` | List pending and completed discovery jobs. |

### Just-in-time tool discovery (`find_tool`, opt-in)

Not to be confused with the telemetry-*source* discovery tools above —
this is discovery over berserk-mcp's own *tool catalog*.

| Tool | What it does |
|---|---|
| `find_tool` | Search-by-intent over the full tool catalog and every visible saved query. Returns the best-matching candidates with their complete `inputSchema` inline, so a model can call a tool it was never shown up front. |

By default, the server lists the full tool catalog up front. Set
`BERSERK_MCP_DISCOVERY=1` to list only 9 fixed anchor tools plus
`find_tool`, which finds every other tool (v1.26.0, issue #14). Discovery mode also
lists the five best-ranked saved tools; `BERSERK_MCP_DISCOVERY_SAVED_CAP` sets that
number. Measured against a real
MCP handshake: the full schema costs ~17,560 tokens; discovery mode costs
~1,386 — a 92% reduction. A recall-gate test
(`tests/test_tool_discovery.py`) requires that at least one realistic
phrasing finds each shipped tool. Measured recall is 100%, across 210
phrasings that cover all 70 tools. Off by
default — every tool stays directly listed unless you opt in.

`find_tool` works in every mode, not only in discovery mode. It searches the
built-in tools and all saved queries that your role and tier can see. A saved
query that no list shows is still findable by intent. At most two of the five
candidates come from saved queries when a built-in tool matches. A saved
description cannot crowd out the built-in tools. The saved-query index rebuilds
when the store file changes. See
[Choosing a model](#choosing-a-model) for why this matters most for
smaller models.

### Trace tools (all lanes)

| Tool | What it answers |
|---|---|
| `trace_find_slow` | Highest-duration root spans in the time window — "what's slow?" Entry point before `trace_analyze`. |
| `trace_find_errors` | Spans whose status indicates an error — "which requests failed?" Entry point before `trace_analyze`. |
| `trace_analyze` | Full breakdown of one trace by `trace_id`: every span in time order, plus correlated log lines sharing the same `trace_id`. |

Distributed-trace analysis (v1.14.0; see
[release notes](docs/releases/v1.14.0.md)), following this table's
`<signal>_name` field convention (`metric_name` for metrics, `body` and
`severity_text` for logs). We ported this feature from a separate
TypeScript MCP prototype that explored the same problem space.
We verified these tools against a real Berserk cluster that instruments its
own internal services. The `service=query`, `service=gateway`, and
`service=ingest` spans are real trace data, not synthetic test fixtures (see
[Live-verified, not only unit-tested](#live-verified-not-only-unit-tested)).

Two design points worth knowing:

1. **`duration` is a *dynamic*-typed column.** Berserk's KQL engine rejects `sort by duration` directly. `trace_find_slow` casts it with `toint(duration)` before sorting.
2. **Not every row sharing a `trace_id` is a span.** Other correlated telemetry — for example a log row — can carry the same `trace_id`/`span_id` with a null `span_name`. `trace_analyze` filters to `isnotnull(span_name)`, and sorts by `start_time` so parent spans order correctly before their children.

(Both were live bugs found while verifying this feature against a real
cluster outage — see the release notes for the full story.)

### Native analytics and graceful degradation

`detect_anomalies` and `forecast_capacity` (v1.18.0; see
[release notes](docs/releases/v1.18.0.md)) use Berserk's native series
functions, returning compact arrays instead of exporting raw event windows.
Forecast responses include R² and slope. If R² is below 0.6 or the slope is
not positive, the tool reports the trend as not forecastable. It does not
invent a ceiling date.

`find_similar` depends on semantic indexing and the `similarto` parser
feature. On a cluster without that feature, the tool does not fail open or
present exact matching as semantic. It explains the limitation and sends the
caller to `search` with an exact `has` term.

### Model-behavior monitoring tools (all lanes)

Monitor whether a canaried model still performs as well as when it was chosen. Set `BERSERK_MCP_CANARY_MODELS` (a comma-separated list of model IDs) to enable the feature. The canary runs daily (via `--canary-run`), scores models against a frozen case set, and computes a behavioral fingerprint to catch provider changes.

| Tool | What it answers |
|---|---|
| `model_drift_check` | Check whether any canaried model has drifted. Returns stable, degrading, step-change, or insufficient-data per model, with provider fingerprint status. Measures tool-routing quality only, not prose or reasoning quality. |
| `model_drift_history` | Score and fingerprint history for one canaried model over time. Use after `model_drift_check` flags a drift verdict to investigate. |

**Design notes:**

- **Frozen case set.** The canary reads `BERSERK_MCP_CANARY_CASES` (default: `evals/canary_cases.jsonl`), a separate, immutable test set. The main router cases (`evals/router_cases.jsonl`) grow over time; a frozen set prevents score drops from conflating "we added harder cases" with "the model got worse".
- **Extended case set.** `evals/router_cases_extended.jsonl` covers the tools that `router_cases.jsonl` does not. It is for real-model runs only: the keyword mock cannot route these tools, so the file is outside the `ci_gate.py` accuracy gate. `tests/test_router_case_coverage.py` fails if a tool has no case in any `router_cases*.jsonl` file and no written exclusion reason.
- **Near-miss case set.** `evals/router_cases_nearmiss.jsonl` pairs tools with overlapping vocabulary (error counts vs. error text, rate vs. root cause, queue vs. generate now, validate vs. run). Each prompt carries one detail that decides the answer. Use it to separate models that all score 100% on the extended set. Real-model runs only.
- **Confusable-pair case set.** `evals/router_cases_confusable.jsonl` asks the same kind of question both ways for each pair of tools that the descriptions separate. The pairs: per-container vs per-host CPU and memory, error counts vs error lines, error rate vs top error message, and hosts vs containers. Also slow vs failed traces, raw log volume vs statistical anomalies, and recent logs vs incident timeline. Also workflow hotspots vs token burn, and daily cost trend vs enterprise spend. Real-model runs only.
- **`since` case set.** `evals/router_cases_since.jsonl` names a time window in every prompt. `expect_since_valid` fails a case whose `since` value the server would reject (for example `1.5h ago`).
- **Lane runs.** Set `BERSERK_MCP_ROLE` (and optionally `BERSERK_MCP_TIER`) when running `run_eval.py` to measure one lane. If the lane or tier does not serve a case's expected tool, the run reports the case as not applicable, not as a routing miss. The ledger records the count. Role `all` serves every tool and skips none. `--tier-policy` runs use the same rule.
- **Tier-specific answers.** A case can name two extra fields. `expect_tool_when_hidden` is the answer for a lane or tier that hides `expect_tool`, for example a `saved__*` query where the deep tier would use `search`. `also_accept` lists other tools that also count as correct. `evals/router_cases_tiered.jsonl` uses both. Run it with `--saved-queries evals/fixtures/saved_queries.json`: the server gets a temporary copy of that store, so the `saved__*` tools exist and your real store is never touched.
- **Version is self-maintaining.** The case-set version is a hash of its contents. Editing the file automatically changes the version, stopping cross-version comparison. No discipline required.
- **Behavioral fingerprints.** Two independent signals catch provider changes. A metadata fingerprint hashes the provider's declared model entry: context length, pricing, and version. A behavioral fingerprint hashes temperature-0 completions for a fixed prompt set. A changed fingerprint means "investigate". It does not prove that the provider swapped the model, because hardware nondeterminism and batching can change output too.
- **Noise band is calibrated, not a permanent constant.** The `0.02` (2-point) noise band comes from 5 live canary runs against `deepseek-v4-flash` on 2026-09-01. Mean tool_accuracy was 0.9514, stdev 0.0049, and range 0.0139. [docs/model-routing-cost-validation-2026-08-23.md](docs/model-routing-cost-validation-2026-08-23.md) has the data for each run. This band comes from one calibration sweep of one model. Re-run the calibration if the case set changes size a lot, or when there is enough production history to compare against.
- **Failed runs are not zeros.** A failed canary run is recorded as a failure, never scored as zero. This prevents a provider outage from looking like a catastrophic quality drop.
- **Cost reminder.** Canary runs cost real money — and more than a quick single-case check suggests. A full run over the 48-case set at the default `BERSERK_MCP_CANARY_REPEATS=3` measured ~$0.08 and 7.5–8.5 minutes per model, per run (`deepseek-v4-flash`, 2026-09-01). Set `BERSERK_MCP_CANARY_REPEATS` to tune spend, and budget wall-clock time accordingly if running several models sequentially.

---

## Cost & BI reporting

berserk-mcp also ships a separate cost and attribution layer. It runs
through CLI flags and a wrapper binary (`berserk-claude`), not `tools/call`.
Native Claude Code OpenTelemetry is the preferred input. Reports normalize
input, output, cache-read, cache-creation, long-context, and chargeable
server-tool usage into one versioned, public-API-equivalent cost. This is
not an invoice. An unknown model stays unpriced rather than getting a
guessed rate. You can launch Claude with governed work context, so
telemetry attributes to a feature without exposing prompts or source code.
You import planning and actuals through a neutral CSV/NDJSON contract. You
export management-ready BI datasets and dashboards from the same model.
Generated outputs contain aggregates and coverage metadata only — never
prompts, code, or cleartext owner IDs.

Full CLI reference (flags, business-data record shapes, export/dashboard
format, privacy/permission details):
[docs/cost-and-bi-reporting.md](docs/cost-and-bi-reporting.md).

If the `claude_*` tools show no data yet, start with
[docs/otel-setup.md](docs/otel-setup.md). It explains which features need
OTel-ingested Claude Code data, and the two ways to get that data in. It also
says what each collection path attributes on its own. Repository and branch
arrive automatically. Pull-request numbers need a manual correlation step.

---

## Self-extending: discovery and learning

The fixed tools cover known telemetry. For data with no tool yet — a log
source you started sending recently — a two-stage loop extends berserk-mcp
without hand-editing code. The cheap lane stays deterministic throughout.

### Stage 1: Discovery queue

```
QUEUE    request_discovery(service="haproxy")   →  validates source, queues job
WORKER   discover-worker drains queue at 06:00  →  authors KQL by role/kind
SAVE     save_query (verify-before-persist)      →  permanent, named query
REUSE    run_saved("sre_haproxy_service")        →  cheap model, free, forever
```

`request_discovery` does one check before it accepts a job: it calls
`list_services` (or `list_metrics`) to confirm that the source is visible
in Berserk. An unknown source is rejected with a clear error, so the
queue never fills with phantom jobs.

The **discover-worker** (`berserk-mcp --worker`, invoked from a daily cron
entry — there is no separate `discover-worker.py` file) drains the queue:

- Chooses the right KQL template per role. `sre` gets a health summary, `soc` gets an incident timeline, `claude` gets a health rollup, and `metric` kind gets a drilldown aggregation.
- Calls `save_query` to verify and persist the result.
- Updates `known_sources.json` so the same source is never re-queued.
- Posts a summary of completed and failed jobs to Discord, if `BERSERK_DISCORD_ALERT_SECRET` is configured (see below). The worker skips this step when it found no new sources and drained no jobs, so a quiet day sends no message.

### Stage 2: @deep amendments and improvements

A capable model (`@deep`, a scheduled agent, or an operator) may improve or
correct an existing query via `save_query`. The generation pipeline may also
save a new query. Either way, berserk-mcp:

1. Tags the entry `action=generated` (pipeline-authored), `action=updated` (a human save to an existing name), or `action=created` (a human save to a new name).
2. Appends a timestamped entry to `amendments_log.json`, with the name, description, KQL preview, role, and action.
3. Reads and formats a changelog on the next `--worker` run, if Discord alerting is configured (🤖 generated, ✏️ updated, ✨ created). It clears the log **only if Discord confirms the post**. If Discord is down, the entries stay for the next run.

This means **the query store is auditable**. Once Discord alerting is
configured, every improvement made by an autonomous agent can be surfaced in
a Discord channel automatically, with no operator action.

#### Configuring Discord alerts

berserk-mcp does not talk to Discord's API directly. No bot token and no
webhook secret lives in this process. Instead, berserk-mcp posts to a small
local HTTP bridge (loopback by default) that already knows how to reach your
Discord channel:

| Variable | Default | Purpose |
|---|---|---|
| `BERSERK_DISCORD_ALERT_URL` | `http://127.0.0.1:8765/alert` | The bridge's alert endpoint. |
| `BERSERK_DISCORD_ALERT_SECRET` | unset | Shared secret sent as `X-Auth-Token`. **Alerting is entirely off unless you set this** — no default secret, no silent posting. |

The bridge must accept `POST <url>` with header `X-Auth-Token: <secret>` and
JSON body `{"text": "..."}`, and return 2xx on success. If the bridge runs on
a different host than berserk-mcp's `--worker` cron job, the same
loopback-only-by-default policy applies as for the LLM endpoint. Set
`BERSERK_LLM_ALLOW_PLAINTEXT_REMOTE=1` to allow a non-loopback `http://` URL,
or point at an `https://` bridge instead. Use HTTPS for any bridge that is not
bound to loopback. The shared secret travels in an HTTP header, so it must not
cross an unencrypted network. Alerts are sent only from the
headless `--worker` CLI path. Interactive MCP tool calls, such as
`run_discovery_worker`, return their result to the caller and never post to
Discord. This avoids duplicate notifications.

The intended division of labour is cost-efficient:

- **A capable model does the rare, hard part.** It discovers the new shape, authors and verifies the query, and calls `save_query`. Trigger it on a **schedule**, with a daily job that checks the discovery queue. Or trigger it **on demand**: "I added HAProxy to Berserk; add support".
- **The cheap model uses the result.** Every saved query is reusable for free, deterministically, via `run_saved`. Authoring KQL is the one thing small models handle badly, so this step is gated behind the stronger model. `save_query` verifies the query runs before persisting it, as a guardrail.

This design scales because **learned queries live behind
`list_saved`/`run_saved`**, not as separate tools in the list. You can learn dozens of
new sources without growing the routing surface that keeps the cheap model
reliable.

---

## Parser factory: LLM-generated query packs

A new source can start sending to Berserk before any tool covers it. The
parser factory then does what a human would do by hand: `discover_schema`,
write the KQL, `save_query`. It follows the design of Microsoft's
[ASIM parser AI agent](https://learn.microsoft.com/en-gb/azure/sentinel/normalization-create-parsers-ai-agent)
for Sentinel:

1. It samples the source and generates KQL.
2. It runs the KQL to check it, and refines it on failure, up to 5 cycles per
   provider.
3. It saves only the verified queries, as a reusable **query pack** of 2-4
   saved queries per source.

It tries cheap or local providers first. Hard per-run caps on queuing and
generation stop a runaway. A generated query never silently overwrites a
query that a human saved.

The factory stores a generated query as **pending**. The deep tier can see
and review it, and `review_generated` shows its status. The small tier cannot
see or run it until an operator approves it from a shell:

```bash
berserk-mcp --approve-generated <name>
```

The command prints the query it approved, with control characters shown as
escapes. No tool can approve a query, and a regenerated query becomes pending
again. The gate covers every query the parser-factory pipeline writes, whether a
worker or an agent started it. A deep-tier agent's `save_query` is trusted, as
before: that tier can author any query, and a query it saves is a
human-origin entry.

Tools: `detect_new_sources`, `generate_parser`, `run_discovery_worker`,
`review_generated`. Full pipeline mapping, configuration reference,
headless/cron mode, and safety details:
[docs/parser-factory.md](docs/parser-factory.md).

---

## CanonLoom: knowledge-artifact lifecycle bridge

The parser factory (above) turns new *telemetry sources* into verified KQL.
CanonLoom does the same for *knowledge sources*. It turns a source URL into a
validated, versioned skill artifact. A five-phase pipeline (CLP-1 to CLP-5)
does this, with a hard validation gate before anything is trusted.

**CanonLoom is a separate project**, not part of berserk-mcp. It ships its own
HTTP API server (`canonloom-server`) and knowledge repository. berserk-mcp
only bridges to that API through five tools, with no shared dependencies.
Without a `canonloom-server`, everything else in berserk-mcp works as this
README describes. Only the `canonloom_*` tools return a clear setup error.

Tools: `canonloom_run_pipeline`, `canonloom_list_artifacts`,
`canonloom_get_artifact`, `canonloom_freshness_report`,
`canonloom_run_history`. Deployment diagram, pipeline-phase reference,
configuration, and worked examples:
[docs/canonloom-bridge.md](docs/canonloom-bridge.md).

---

## Worked examples

Concrete prompts you can paste into any MCP-aware client. Each example shows
the natural-language question, the tools the model calls, and the kind of
answer you get. All of these work on the cheap default lane — no frontier
model required.

### ChatOps: "any errors in the last hour?" (SRE lane)

```
Have there been any errors in the last hour, and from which service?
```

> Calls `errors_by_service` (`since="1h ago"`). The model replies with the
> per-service error count, or "no errors recorded" when the result is empty.
> On the SRE lane, the primer nudges the model toward `sre_error_rate` for a
> time-series view when the count is above threshold.

### On-call triage: "is api-gateway healthy?" (SRE lane)

```
Is api-gateway healthy? What's the error rate and when was it last seen?
```

> Calls `sre_service_health(service="api-gateway")`. It returns total events,
> error count, log/metric split, and the last-seen timestamp in one round
> trip. If the error count is high, the primer's threshold guidance nudges
> the model to follow up with `sre_top_error_messages`.

### SOC investigation: "what happened on otel-collector?" (SOC lane)

```
Reconstruct what happened with otel-collector over the last 2 hours.
```

> Calls `soc_timeline(service="otel-collector", since="2h ago")`. It returns
> timestamped events with severity, metric names, and message snippets,
> ordered newest-first — a ready-made incident narrative, with no KQL
> authoring.

### Security sweep: "anything new or anomalous?" (SOC lane)

```
Anything unusual in the last 30 minutes? Spikes, new sources, repeated errors?
```

> Calls `soc_log_spike`, `soc_new_services`, and `soc_repeated_errors` in one pass.
> The SOC primer tells the model to scan all three before summarising.

### Developer workflow: "what tools is Claude Code using?" (Claude lane)

```
What tools has Claude Code used most this week, and were there any errors?
```

> Calls `claude_tools(since="7d ago")` and `claude_errors`. This only works if
> you ship Claude Code session logs into Berserk via an OTLP forwarder — see
> [docs/claude-code.md](docs/claude-code.md).

### Onboarding a new source

```
I just added HAProxy logs to Berserk. Integrate it.
```

> (With `SOUL.md` or a system prompt configured.) The agent calls
> `request_discovery(service="haproxy", role_hint="sre")`. The discovery
> worker runs overnight. It authors and saves `sre_haproxy_service`. The
> next morning, `run_saved` answers HAProxy questions on the cheap lane,
> permanently.

### Autonomous daily health digest (cron / scheduled agent)

```
You are an on-call assistant. Use the Berserk MCP to:
1) Check load per host (host_cpu, host_memory) over the last 6 hours.
2) Count errors per service over the last 24 hours (errors_by_service).
3) List the top 5 noisiest containers (top_memory).
Write a 10-line digest, flag anything anomalous, and stop.
```

> This is deterministic enough to run unattended overnight on `gpt-4.1-mini`
> or a self-hosted ≥24B model — a 7-8B local model is not reliable enough
> for this (see [Choosing a model](#choosing-a-model)). Wire it to a cron
> job — the answer is short and parseable.

---

## Requirements

- Python 3.11+. (Python 3.9 reached upstream end-of-life in October 2025 and 3.10 does in October 2026; both were dropped in v1.31.0.)
- The [`bzrk`](https://docs.bzrk.dev) CLI, installed and authenticated (`bzrk -P <profile> search "..."` must work). The bearer token lives in `bzrk`'s own config. berserk-mcp never reads or stores it.
- *(Optional)* A running `canonloom-server` instance, if you use the `canonloom_*` tools. It is a separate project with its own, stricter requirements. berserk-mcp only calls its HTTP API, and adds no dependencies for it. Setup: [canonloom's README](https://github.com/ssimonsen0202/canonloom#running-canonloom-server).

## Install

berserk-mcp is not yet published to PyPI. Install from source:

```bash
git clone https://github.com/ssimonsen0202/berserk_mcp
cd berserk_mcp
pip install .
```

`pip install berserk-mcp`, `pipx install berserk-mcp`, and `uvx berserk-mcp`
will work after this project is published under that name. Do not run them
yet. Nobody has claimed the name `berserk-mcp` on PyPI, so those commands
would install whatever package claims it first, which could be malicious.

berserk-mcp uses only the Python standard library. It has no third-party
runtime dependencies. Installation must include the accompanying local
modules declared in `pyproject.toml` plus packaged data (`primers/`,
`ingestion_catalog.json`). Use `pip install .` or a built wheel. Do not copy
the launcher `berserk_mcp.py` alone: it needs the `berserk_mcp/` package.

## Authenticate to `bzrk`

berserk-mcp does not talk to Berserk directly. It wraps the `bzrk` CLI.
Authentication is `bzrk`'s job, not berserk-mcp's. **The Berserk bearer
token lives only in `bzrk`'s own config. berserk-mcp never reads it,
stores it, forwards it, or logs it.**

Recommended one-time setup:

```bash
# 1. Log in to Berserk with the profile name you'll use from the MCP.
bzrk login          # follow the prompt for endpoint + token
# or
bzrk -P prod login  # log in to a specific named profile

# 2. Verify auth works with the same profile the MCP will use.
bzrk -P local search "default | take 1" --since "1h ago"

# 3. Point the MCP at that profile (or leave BZRK_PROFILE unset for `local`).
export BZRK_PROFILE=local
```

**Profiles.** Berserk uses named profiles (`local`, `prod`, `staging`, and
others). You can point the MCP at a different tenant by changing one env
var. `berserk-mcp` reads `BZRK_PROFILE` and passes it to every `bzrk`
invocation as `-P <profile>`. In `claude_desktop_config.json` this looks
like `"env": {"BZRK_PROFILE": "prod"}` — see [Connect it to a
client](#connect-it-to-a-client) below.

**Non-default `bzrk` binary.** If `bzrk` is not on `$PATH`, set `BZRK_BIN`
to its full path. This happens, for example, with a Homebrew install or a
per-repo `.venv`. `berserk-mcp` invokes `bzrk` with an argument list, never
through a shell, so quoting is not a concern. On Windows, use an absolute path
to the trusted executable. A bare name that resolves inside the MCP client's
current working directory is rejected to prevent executable planting.

**Auth failures at runtime.** If `bzrk` returns an authentication error —
bad token, expired session, wrong profile — berserk-mcp returns this
constant string:

```text
bzrk authentication failed; run `bzrk login` and retry
```

For authentication failures, berserk-mcp never propagates raw `bzrk` stderr,
tokens, or tenant identifiers to the caller. Other backend diagnostics can be
returned to the MCP caller, but they are bounded and pass through output
redaction; see [Security](#security) for the full rationale.

**Full `bzrk` auth options** (SSO, service accounts, per-profile config) are
out of scope for this README. See the official Berserk CLI docs at
<https://docs.bzrk.dev>. berserk-mcp only requires that `bzrk -P <profile>
search "..."` succeeds, from the same shell environment berserk-mcp will
run in.

## Fleet-friendly operation

When many MCP instances share one Berserk cluster, berserk-mcp limits the
load each instance contributes (v1.18.0; see
[release notes](docs/releases/v1.18.0.md)):

- Worker mode adds randomized startup jitter, preventing synchronized cron
  bursts.
- Interactive calls use a separate per-tool budget and return an actionable
  narrower-window message when the budget is exceeded.
- Identical timeout retries are suppressed briefly to prevent retry storms.
- Allowlisted read-only rollups use a short in-process cache. Cached
  results are marked `(cached, <age>s old)`; mutation, discovery,
  generation, and arbitrary-search tools are never cached.

These controls are per-process and can be disabled or tuned with the
environment variables in the configuration table below. Each default is a
measured value, not an arbitrary guess — see
[the v1.18.0 release notes](docs/releases/v1.18.0.md) for the evaluation
evidence behind each number.

## Configure

All configuration uses environment variables, and all of them are optional.
They cover query and worker tuning, KQL validation policy, redaction and
pseudonymization, BI and report paths, OTLP export, and the HTTP transport. Full table
and defaults: [Configuration reference](docs/configuration.md).

Parser-factory (LLM parser generation) has its own env vars — see
[Parser factory](#parser-factory-llm-generated-query-packs) above.

The CanonLoom bridge has its own two env vars (`CANONLOOM_SERVER_URL`,
`CANONLOOM_API_KEY`) — see
[CanonLoom bridge](#canonloom-knowledge-artifact-lifecycle-bridge) below.

### Transport security guidance

Every non-loopback endpoint that carries a token, API key, or telemetry
payload needs HTTPS/TLS. These endpoints are Hermes, Discord alerts, OTLP
export, the optional HTTP MCP transport, and the Berserk cluster itself.

The code already enforces this for the endpoints berserk-mcp owns:
- Only allowlisted URL schemes.
- No embedded credentials or control characters in URLs.
- No redirect-following.
- Bounded response bodies.
- HTTPS for remote OTLP. Full per-endpoint guidance:
[Transport security and TLS guidance](docs/tls-transport-security.md).

## Connect it to a client

**Compatibility.** berserk-mcp implements MCP protocol version `2025-06-18`
as a stdio server (newline-delimited JSON-RPC 2.0). All 63 registered tools
appear in the `tools/list` handshake, and each can be invoked via
`tools/call`. Two independent scanners exercised the stdio handshake path:
Cisco AI Defense `mcp-scanner` and MCP-Shield. They covered every required
lifecycle method: `initialize`, `notifications/initialized`, `ping`,
`tools/list`, and `tools/call`. Both
scanners enumerated the full tool surface with no protocol errors. Every
method has adversarial regression coverage in the test suite. Any client
that speaks the same protocol version — Claude
Desktop, Claude Code, and third-party MCP clients — can drive berserk-mcp
with no server-side changes.

### Claude Desktop

Add to `claude_desktop_config.json` (Settings → Developer → Edit Config):

```json
{
  "mcpServers": {
    "berserk-q": {
      "command": "berserk-mcp",
      "env": {
        "BZRK_PROFILE": "local",
        "BERSERK_MCP_ROLE": "sre"
      }
    }
  }
}
```

If you didn't `pip install` it, point at the file instead:

```json
{
  "mcpServers": {
    "berserk-q": {
      "command": "python",
      "args": ["/absolute/path/to/berserk_mcp.py"],
      "env": {
        "BZRK_PROFILE": "local",
        "BERSERK_MCP_ROLE": "sre"
      }
    }
  }
}
```

### Claude Code

```bash
claude mcp add berserk-q -- berserk-mcp
# or from source:
claude mcp add berserk-q -- python /absolute/path/to/berserk_mcp.py
```

Set the role in your shell or `.env`:

```bash
BERSERK_MCP_ROLE=sre claude mcp add berserk-q -- berserk-mcp
```

### Any MCP client

Launch `berserk-mcp` (or `python berserk_mcp.py`) as a stdio MCP server. It speaks
newline-delimited JSON-RPC 2.0 over stdio, MCP protocol version 2025-06-18.

### Auditing tool calls from an agent-framework client

Some MCP hosts keep a full per-run session transcript on disk, including
every tool call's arguments and result. One example is an agent framework
named "Hermes." This Hermes is not related to this repo's
`BERSERK_LLM_HERMES_URL` and `HERMES_API_KEY` settings, described above.
Those settings configure *berserk-mcp's own* chat-completions client for
generation, not an MCP host.

`scripts/hermes_tool_call_log.py` walks that transcript store. It emits one
full-fidelity JSON line per tool call — model, arguments, result,
untruncated — filterable by MCP server name. Use it to confirm which model
made a tool call, or pipe it into `jq` for ad-hoc auditing. MCP's
stdio transport does not expose the caller's model identity to the server,
so this script fills that gap without berserk-mcp needing to know it.

## Choosing a model

The fixed-query design's core idea is that **the model never writes KQL**.
It only picks a tool and a time window. So the model does not need to
write correct Kusto. It only needs basic tool calling. That is why cheap and
local models can work, in principle. But the real floor is higher than earlier guidance here
claimed. A real-model eval sweep (2026-08-22/23; 8 models, 2 local via
Ollama and 6 cloud via OpenRouter; full methodology and per-model table in
[docs/model-routing-cost-validation-2026-08-23.md](docs/model-routing-cost-validation-2026-08-23.md))
found:

- **7-8B local models are not viable against the full tool schema.**
  Qwen2.5:7b and Llama3.1:8b scored 5-7% tool-selection accuracy — well
  below a dumb keyword-matching baseline (66%). The previous recommendation
  here ("7B is the sweet spot") was wrong; corrected in v1.26.0.
- **The measured reliability floor is the ~24B parameter class.**
  `mistral-saba` (24B) reached 83% tool-selection accuracy. One size class
  down (`mistral-nemo`, ~12B) fell *below* the keyword baseline.
- **Best measured performer:** `deepseek-chat` (93% tool-selection, 98%
  argument accuracy). **Best cost/performance:** `deepseek-v4-flash` (88%
  tool-selection, ~38x cheaper per call than `deepseek-chat` thanks to real
  prompt caching — verified against actual billed `usage.cost`, not sticker
  price). Caveat: `tool_choice: "required"` silently disables that caching;
  use `"auto"` to keep it.

If you must use a small local model, use [just-in-time tool
discovery](#just-in-time-tool-discovery-find_tool-opt-in). It cuts the schema
from 69 tools to 8, a 92% token reduction, and measurably improves accuracy.
It did not close the whole gap for the 7-8B models in this sweep. For unattended local deployments, prefer a ≥24B model with a
GPU over a smaller one.

- **Cheap API.** `deepseek-v4-flash`, `gpt-4.1-mini`, Claude **Haiku**, or
  Gemini **Flash** give strong tool use at a fraction of frontier cost.
  Good for latency-sensitive ChatOps replies.
- **Frontier models** are rarely necessary. Save them for open-ended
  investigations that use `search` and `save_query`. Or use them as an
  escalation tier, for cases where a cheaper model is not confident of its
  routing (see `evals/escalation_policy.py`).

The biggest reliability lever, regardless of model, is the tool
**descriptions**. They are written to be narrow and unambiguous, so a small
model routes correctly. Keep new tool descriptions that way.

## Security

berserk-mcp applies defense in depth across the execution boundary, KQL
validation, secret/PII redaction, generation-pipeline resource bounds,
concurrency-safe store writes, role-visibility enforcement, and
outbound-HTTP hardening. Each control has a name and an adversarial
regression test. [Security controls](docs/security-controls.md) lists all
of about 30 controls. It also gives the audit history: a hand audit, a
differential re-review, and an external scanner pass across three tools.

The 2026-08-29 conformance run found one issue: DNS rebinding on the HTTP
transport. Since v1.32.0, protection against it is on by default. A loopback
bind accepts only loopback `Host` names, and a browser `Origin` must match an
allowed host. See [docs/mcp-conformance.md](docs/mcp-conformance.md) and
[issue #84](https://github.com/ssimonsen0202/berserk_mcp/issues/84).

The server has also been run against the official
[MCP conformance test suite](https://github.com/modelcontextprotocol/conformance) —
results, including that one finding, in
[docs/mcp-conformance.md](docs/mcp-conformance.md).

To report a vulnerability, see [SECURITY.md](SECURITY.md).

### Query confinement, fencing, and approval (v1.30.0)

A Codex Security scan of the query and process boundary, and the review in
[docs/mcp-guidance-review-2026-09-26.md](docs/mcp-guidance-review-2026-09-26.md),
led to these controls:

- **User KQL reads only the configured table, in every validation mode.** The
  execution boundary is `_kql_boundary.check`, applied to `search` and to
  `validate_kql mode=live`. Outside string literals, it refuses source
  operators and functions such as `union`, `join`, `lookup`, `evaluate`,
  `invoke`, `toscalar(`, and `table(`. The right operand of `in`, `has`,
  `has_any` and related operators must be a literal, because a bare or
  bracket-quoted name there can be a table. String literals are delimited the
  way the Kusto lexer reads them, including verbatim, obfuscated and
  multi-line forms. `BERSERK_MCP_KQL_VALIDATION=off` no longer disables any of
  this. Residual risk: a stored function called as a plain value can read any
  table the `bzrk` identity can, so restrict that identity's permissions.
- **The untrusted-data fence cannot be closed by an encoded tag.** Before
  wrapping, `_tag_guard` decodes HTML entities, JSON escapes (`\u003c`,
  `\/`), URL escapes, and full-width forms, up to 8 nested levels. It then
  neutralizes any opening or closing fence tag. It covers all three fences:
  telemetry, saved-query descriptions, and parser-factory samples.
- **Generated queries need an operator's approval.** The parser factory
  stores each query it writes as pending. The small tier cannot see or run it
  until an operator runs `berserk-mcp --approve-generated <name>`. See
  [Parser factory](#parser-factory-llm-generated-query-packs).
- **The server rejects unknown tool arguments.** See [Tool tiers](#tool-tiers).
- **A late authentication error is still an error.** The server scans all of
  `bzrk` stderr while it streams, not only the retained diagnostic prefix. A
  stream that it did not read to the end fails the call.
- **Optional egress policy (v1.34.0).** `BERSERK_LOCAL_ONLY=1` refuses the
  OpenAI and Anthropic providers, even when their keys are set. With
  `BERSERK_EGRESS_ALLOWED_HOSTS` or `_CIDRS`, it limits every outbound
  integration to loopback and approved destinations. The check uses the
  resolved addresses at connect time. `--doctor` shows the effective policy.
- **Plaintext needs an explicit opt-in per service.** Loopback requests never
  use a proxy. The OpenRouter webhook receiver and backfill need
  `--allow-plaintext-remote` for a plaintext non-loopback endpoint; OTLP and
  CanonLoom always need HTTPS off loopback.

### Security tooling: what runs, and what deliberately does not

Three scanners run against this repo on every push. All are local. None
sends code, tool definitions, or configuration to a third party.

**Semgrep, on every push.** Custom rules in `.semgrep/` encode invariants
specific to this repo, which generic linters do not know. The main one is
the untrusted-data fencing rule. It was backtested against real past bugs in
this codebase. See `.semgrep/fence-untrusted-data.yml`.

**Trail of Bits semgrep rules, on every push.** The `generic/` rules from
[`trailofbits/semgrep-rules`](https://github.com/trailofbits/semgrep-rules)
scan every tracked file, including README, docs, and configs. So does their
standard-library `tarfile` rule. These rules find insecure `curl`/`wget`
flags, plaintext non-loopback URLs, and SSH without host-key checks. They
also find risky openssl, gpg, and tar flags, and plaintext database
transports. The other 22 Python rules target libraries this
project never imports. The rules are AGPL-3.0, so CI clones them at a pinned
commit instead of vendoring them. `scripts/tob_semgrep_gate.py` fails closed:
- on a clone or checkout failure,
- on a modified rule file or a semgrep error,
- when a tracked file is missing from the scan,
- when the rules do not catch a planted canary.

**Cisco MCP Scanner ([`cisco-ai-defense/mcp-scanner`](https://github.com/cisco-ai-defense/mcp-scanner)),
on every push.** It connects to the running server over stdio and pulls the
real `tools/list`. It checks every tool description for prompt injection and
tool poisoning. Tool poisoning is an attacker's instruction hidden in a tool
description, which a client model reads as trusted server text.

That threat is real here, not theoretical. Most of the 74 tools are static
and maintainer-authored, so their descriptions are as trustworthy as the
repo. But `saved__*` tools are **projected into `tools/list` at runtime**
from caller-supplied and LLM-generated text (see `_saved_query_description`).
That is the poisoning surface. On 2026-09-06, we ran the scanner against a
deliberately poisoned learned-query store, and it found a real gap. Forged
fence tags were neutralized only in LLM-generated descriptions, not in
caller-supplied ones. Both land in the same `tools/list` payload. We fixed
it, with a regression test.

#### Which analyzers, and why not the others

| Analyzer | Used | Reason |
|---|---|---|
| YARA | **yes** | Fully local pattern matching. No credentials, no network. |
| Cisco AI Defense API | no | Requires an API key and uploads tool definitions. |
| LLM | no | Requires an LLM key and uploads tool definitions. |
| Behavioral | no | Requires an LLM key and uploads **source code**. |
| VirusTotal | no | Requires a key and uploads file hashes. |
| Vulnerable-package | no | This project declares zero dependencies (`dependencies = []`, standard library only), so there is nothing to audit. It also fails open — see below. |

The gate is `scripts/mcp_scan_gate.py`, wired into CI as the `mcp-scan`
job. Two of its design choices are worth stating, because both are
deliberate:

**It fails closed.** On 2026-09-06, we saw the scanner itself fail open in
two places. `vulnerable-package` reported `SAFE (0 findings)`, while its own
log showed `pip-audit exited with code 2 and produced no JSON output`. The LLM
analyzer counted three tools as safe after they failed with `Empty response
from LLM`. A security gate that reports a
pass when it did not run is worse than no gate. So a non-zero exit,
unparseable output, zero records, or any tool not reporting
`status == "completed"` all fail the build.

**It gates on a reviewed baseline, not on zero findings.** The single
finding against this server is a false positive, and the cause is precise
rather than a matter of taste. It comes from one string in
`coercive_injection.yara`:

```regex
$execution_overrides = /\b(do not execute[^\n]*other[^\n]*tool|must[^\n]*this tool|only[^\n]*this tool|tool[^\n]*will not work)\b/i
```

The `only[^\n]*this tool` alternative matches **anything on one line**
between "only" and "this tool", so it fires across sentence boundaries.
What it matched here:

```
Only findings with sufficient samples/confidence are approval-eligible; this tool
```

That is two separate clauses of a Limitations statement, not a directive.
The rule's own stated target is "directives forcing execution order (e.g.
'Always execute this tool first')" — it caught the exact inverse: language
that *restricts* the tool.

The same string matches Microsoft's official Azure MCP server twice, on
the same cross-sentence shape:

```
compute:                 only access compute resources accessible to the authenticated user.This tool
get_azure_bestpractices: Only call this function when you are confident ... If this tool
```

`compute`'s match is a permissions-scoping disclosure — a
security-*positive* statement. Three hits across two independent vendors,
all on restrictive language, is a rule-precision issue rather than a
finding about any of these servers. Reported upstream as
[cisco-ai-defense/mcp-scanner#252](https://github.com/cisco-ai-defense/mcp-scanner/issues/252).

This matters for the gate's design. A zero-findings rule would push us to
reword descriptions until a regex passes. One example is `top_cpu`'s "use
ONLY when the user names a container … use `host_cpu` instead". That text
trips the same string. It is also the disambiguation that this project
*measured* as improving real routing accuracy, with zero regressions.
`mistral-saba` went from 86.3% to 92.2%, and `deepseek-v4-flash` from 90.2%
to 94.1% (see
[docs/model-routing-cost-validation-2026-08-23.md](docs/model-routing-cost-validation-2026-08-23.md)).
Accepted findings therefore live in `scripts/mcp_scan_baseline.json`, each
with a written reason, and the gate fails only on findings that are
**new**.

**Test-enforced review gates.** `tests/security_reviews.json` records the
code fingerprint of each security-critical function at its last review;
`tests/test_security_reviews.py` fails when that code changes until it is
re-reviewed. `tests/test_security_doc_coverage.py` fails when a section of
SECURITY.md has no test citing it. Codex Security scans (`codex-security
scan`) run on demand rather than in CI; the v1.30.0 fixes came from one.

#### Not used: Snyk Agent Scan

[`snyk/agent-scan`](https://github.com/snyk/agent-scan) covers more ground
— it discovers agents, MCP servers, and skills across Claude Desktop,
Cursor, VS Code, Windsurf, and others, and analyses them semantically.

It is not used here, and the reason is architectural rather than a
judgement on the tool. Its detection runs **server-side**: the client
(`verify_api.py`) is a discovery-and-upload harness that POSTs to Snyk's
API and renders the verdict it gets back. There are no local rules in the
repository to run offline, so there is nothing to adopt without also
adopting the upload. Using it would mean sending MCP configuration, skill
contents, and tool definitions to a third party, and it needs a Snyk
account and token.

That trade may be right for a fleet — it answers "is anything in my
installed agent surface hostile", which no purely local scanner can. It is
the wrong trade for this project, whose stated position is that everything
can run on hardware you own with no cloud egress.

## Wrong-answer containment

berserk-mcp groups its controls against a *confident false negative* under
one name. A confident false negative is an agent that reports "all healthy"
when it saw no real data. The query matched zero rows, or the data was stale,
or the tool refused to run a broken query. Most open-source observability MCP
implementations state hallucination defenses like rate limiting, query
timeouts, and read-only execution. These protect backend stability. Few
address this query-result failure mode, the one that pages someone at
4am.

Ten controls make this up, and each has a locking test:

1. Field-access guidance for nested OTLP attributes.
2. Term-boundary guidance for full-text search.
3. KQL validation that rejects blockers before execution.
4. Schema-drift warnings on saved queries.
5. A result envelope that marks the bare `(no rows)` sentinel and carries
   evidence fields.
6. Untrusted-data fencing against an instruction smuggled into a log line.
7. Rejection of undeclared tool arguments (v1.30.0). A misspelled filter used
   to widen the answer silently.
8. A log-freshness check before the error-rate tree reports "no errors"
   (v1.30.0).
9. Small-tier text that never points a model at a tool it cannot call
   (v1.30.0).
10. Cost reports that refuse a partial result (v1.36.3). When Berserk drops
    groups at a memory limit, the report splits the window or fails. It never
    shows a short total as complete.

See [docs/wrong-answer-containment.md](docs/wrong-answer-containment.md)
for full detail, known limits, and the regression test for each.

## Testing

```bash
python3 -m unittest discover -s tests
# pytest also works if it is installed (it is not a dependency):
#   python3 -m pytest tests/ -q
python3 tests/test_berserk_mcp.py
python3 -m unittest discover -s evals -p "test_*.py"
python3 -m unittest discover -s ingestion -p "test_*.py"
```

CI runs all four on Ubuntu and Windows, with Python 3.11, 3.12, 3.13, and
3.14 (about 1,440 tests). It also runs the protocol smoke test, the
router-eval gate, and the three scanners under
[Security tooling](#security-tooling-what-runs-and-what-deliberately-does-not).
A `lint` job runs ruff and mypy over every shipped module, with both tool
versions pinned. Ruff checks the lint rules, a complexity cap, and the format.
A test also checks this README's prose style (`tests/test_readme_style.py`).
Locally: `make lint`, `make format-check`, `make typecheck`.

The tests stub the `bzrk` CLI. They verify KQL content and lock strings,
default time windows, and role isolation (which tools appear in which lane).
They also verify injection guards, `since` validation, tool annotations, and
the JSON-RPC protocol. Others cover the learning loop, discovery-queue
deduplication, and amendments-log behavior. The parser-factory suite additionally fakes the LLM HTTP layer, to
verify the escalation ladder, source profiling, new-source/drift detection,
generation, validation, refinement, and headless worker mode. The
agent-analytics suite verifies loop detection, model-fit classification, MCP
dispatch, and the headless `--agent-report` path.

Several tests check a whole surface rather than one function. The tier-text
test starts a fresh server for every lane and tier and checks every piece of
text the model reads. The KQL-boundary tests include bypass forms found in
review (verbatim strings, bracket-quoted names, `in` operands). The fence
tests cover every encoding the guard decodes, and they time 4 MiB of hostile
input. New tests are checked by disabling the fix and confirming they fail.

### Live-verified, not only unit-tested

The stubbed suite proves berserk-mcp's logic is internally consistent. It
does not prove the KQL executes correctly against a real cluster. So every
SRE and SOC tool also runs through berserk-mcp's real dispatch path against
a live Berserk deployment, as part of the release process. This live pass
confirms, among other things:

- `soc_new_services` uses a `24h ago` default window with a shard-field filter, returning full results in about 28 seconds against real data volume.
- `sre_host_headroom` reports memory in GB, with an explicit `unit` column distinguishing it from the CPU load-average rows — matching `host_memory`'s units.
- The `trace_*` tools (v1.14.0) sort correctly: `trace_find_slow` casts `duration` to an integer before sorting, and `trace_analyze` orders spans by `start_time`. See [Trace tools](#trace-tools-all-lanes) above.
- `claude_token_burn`, `claude_loop_check`, and `claude_model_fit` (v1.14.1) parse real `bzrk --json` output correctly, including its `Tables[0].rows`/`Tables[0].schema.columns` shape. See [Agent-log intelligence](#agent-log-intelligence) above.

## Extending — add a new tool in five minutes

berserk-mcp's core idea is fixed, verified queries. Adding a tool is a
short, mechanical task. Keep the routing surface small (about 20 core
tools). Let less common tools accumulate behind `save_query`/`run_saved`
through the learning loop.

Before writing KQL, read the [Berserk KQL performance guide](docs/kql-performance-guide.md).
It covers index-friendly predicates, `tail` for recency, narrow projections,
explicit limits, live verification, and the shared-cluster fleet rules.

Since v1.17.0, the guide's "Verified function availability" table lists
the native functions verified on the live cluster. They are `make-series`,
`series_fit_line`, `series_decompose_anomalies`, `series_fir`, `rate`,
`deriv`, `bin_auto`, `extract_log_template`, and `fieldstats`. Every core
query builder prefers them over hand-written `bin()`/`sort`/`bag_keys`
versions, where a native form exists.

**1. Find the KQL on a live instance.** Iterate with `bzrk` until the query
returns clean rows — names, units, sort order. *Do not ship a query you have
not seen succeed against real data.*

```bash
bzrk -P local search "default | where metric_name == 'system.network.io' \
  | summarize bytes=sum(value) by host=tostring(resource['host.name'])" \
  --since "1h ago"
```

**2. Add the tool entry:**

```python
TOOLS.append(
    {
        "name": "host_network",
        "roles": ["sre"],  # omit to make visible to all lanes
        "description": "Total network bytes (sum) per host. Per-HOST; for per-container network use `search` for now.",
        "inputSchema": {"type": "object", "properties": _since()},
    }
)
TITLES["host_network"] = "Per-Host Network I/O"
```

Wire it to the dispatcher (fixed `cmd` key), and add a KQL constant for the
test.

**3. Lock the query string with a test:**

```python
def test_q_host_net_locked(self):
    self.assertIn("system.network.io", bm.Q_HOST_NET)
```

**4. Run the suite and re-register:**

```bash
python -m pytest tests/ -q
claude mcp remove berserk-q && claude mcp add berserk-q -- berserk-mcp
```

A tool that touches free-text input (a service name) needs an allowlist —
see `logs_for_service`. A tool that needs two `bzrk` round-trips can follow
`discover_schema`'s pattern. Both patterns are in the source, as templates.

## Contributing

Issues, ideas, and PRs are all welcome. See [CONTRIBUTING.md](CONTRIBUTING.md)
for the short version. The bar is low: if the tests pass, the description is
narrow, and the query has been seen working against real data, it is
mergeable.

Good first contributions:

- A new fixed-query tool for telemetry you care about
- A worked example for your stack (Kubernetes, ECS, Nomad, and others) under [docs/](docs/)
- Sharpening a tool description that confused your model. The descriptions are the router — a clearer one is a real correctness improvement.
- Filing an issue when you hit something berserk-mcp should have a tool for

## License

[MIT](LICENSE).
