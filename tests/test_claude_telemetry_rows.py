"""Claude Code writes bookkeeping rows that repeat its real calls.

Newer releases log pieces of each model request (``api-request-blob``) beside
the transcript. Those rows carry the same tool names and error flags, so
counting them inflated calls, doubled errors and made healthy sessions look
like loops.
"""

import re
import unittest
from pathlib import Path
from unittest import mock

import agent_analytics as aa
import ai_finops
import berserk_mcp as bm
from berserk_mcp import queries as bm_queries


def event(**fields):
    row = {"session": "s1", "ts": "2026-12-27T10:00:00+00:00", "typ": "assistant", "tools": "", "body": ""}
    return aa._normalize_row({**row, **fields})


def tool_call(n, call, tool="Bash", **fields):
    # A real transcript line starts with an id that differs on every row.
    return event(
        ts=f"2026-12-27T10:00:{n:02d}+00:00",
        tools=tool,
        call=call,
        body=f'{{"parentUuid":"{n:08d}","message"',
        **fields,
    )


class QueryFilterTests(unittest.TestCase):
    def test_every_transcript_query_leaves_out_bookkeeping_rows(self):
        with mock.patch.object(aa, "_table", "default"):
            queries = [
                aa._events_query(),
                aa._burn_events_query(),
                aa._session_events_query("abc"),
                aa._cost_daily_query(),
                aa._cost_trend_query(),
            ]
        queries += [
            bm_queries.q_cc_recent(),
            bm_queries.q_cc_sessions(),
            bm_queries.q_cc_tools(),
            bm_queries.q_cc_errors(),
            bm_queries.q_cc_search("term"),
        ]
        for query in queries:
            with self.subTest(query[:60]):
                self.assertEqual(query.count(aa.TRANSCRIPT_ROWS), 1)
                # Rows must be dropped before any limit or total is applied.
                for stage in ("| take", "| tail", "| summarize"):
                    if stage in query:
                        self.assertLess(query.index(aa.TRANSCRIPT_ROWS), query.index(stage))

    def test_the_filter_keeps_native_rows_without_a_type(self):
        self.assertIn("isempty(tostring(attributes['claude.type']))", aa.TRANSCRIPT_ROWS)
        self.assertIn("'assistant'", aa.TRANSCRIPT_ROWS)
        self.assertIn("'user'", aa.TRANSCRIPT_ROWS)
        self.assertNotIn("blob", aa.TRANSCRIPT_ROWS)

    def test_the_call_is_found_with_or_without_spaces(self):
        pattern = re.search(r"extract\('(.*)', 1,", aa._CALL_KQL).group(1)
        for row in (
            '{"content":[{"type":"tool_use","id":"t1","name":"Bash","input":{"command":"ls"}}]}',
            '{"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]}',
        ):
            found = re.search(pattern, row)
            self.assertIsNotNone(found, row)
            self.assertEqual(aa._call_input(found.group(1)), '{"command": "ls"}')

    def test_codex_queries_are_unchanged(self):
        for query in (bm_queries.q_cc_tools("codex"), bm_queries.q_cc_errors("codex")):
            self.assertNotIn(aa.TRANSCRIPT_ROWS, query)


class LoopTests(unittest.TestCase):
    def one(self, events):
        return aa.analyze_loop_events(events)[0]

    def test_the_same_call_again_and_again_is_a_loop(self):
        report = self.one([tool_call(n, '{"command":"make test"}') for n in range(10)])
        self.assertEqual((report["verdict"], report["top_repeated_count"]), ("likely-looping", 10))

    def test_different_calls_are_healthy(self):
        report = self.one([tool_call(n, f'{{"command":"step {n}"}}') for n in range(10)])
        self.assertEqual((report["verdict"], report["repetition_ratio"]), ("healthy", 0.0))

    def test_what_follows_the_input_in_a_row_is_ignored(self):
        def row(n):
            rest = f',"caller":{{"type":"direct"}}}}],"usage":{{"output_tokens":{n}}},"uuid":"{n}"'
            return tool_call(n, '{"command":"make test"}' + rest)

        report = self.one([row(n) for n in range(10)])
        self.assertEqual((report["verdict"], report["distinct_tool_calls"]), ("likely-looping", 1))

    def test_calls_that_differ_only_late_are_different(self):
        start = '{"command":"cd ~/projects/a-rather-long-folder-name-that-fills-the-label && '
        report = self.one([tool_call(n, start + f'step {n}"}}') for n in range(10)])
        self.assertEqual((report["verdict"], report["distinct_tool_calls"]), ("healthy", 10))

    def test_rows_without_a_call_still_use_the_body(self):
        report = self.one([event(tools="Read", body="same body") for _ in range(4)])
        self.assertEqual(report["top_repeated_call"], "Read(same body)")

    def test_a_secret_is_redacted_before_the_label_is_shortened(self):
        secret = "S" * 80
        call = '{"command":"curl -H ' + secret + '"}'
        with mock.patch.object(aa, "_redact", lambda text: text.replace(secret, "[REDACTED]")):
            text, _ = aa.claude_loop_check(_events=[tool_call(n, call) for n in range(3)])
        self.assertIn("[REDACTED]", text)
        self.assertNotIn("SSSS", text)

    def test_the_label_shown_is_short(self):
        text, _ = aa.claude_loop_check(_events=[tool_call(n, "x" * 400) for n in range(3)])
        self.assertIn("x" * 40, text)
        self.assertNotIn("x" * 90, text)


class TokenBurnTests(unittest.TestCase):
    def call(self, **fields):
        return event(
            tools="Bash", message_id="m1", tokens_in=10, tokens_out=20, cache_read=3000, cache_create=400, **fields
        )

    def test_cached_tokens_are_counted_once_per_request(self):
        report = aa.analyze_token_burn_events([self.call(uuid="a"), self.call(uuid="b")])[0]
        self.assertEqual(report["cache_read_tokens"], 3000)
        self.assertEqual(report["cache_creation_tokens"], 400)
        self.assertEqual(report["total_tokens"], 3430)
        self.assertEqual(report["burn_per_progress"], 3430.0)

    def test_the_quota_estimate_does_not_change(self):
        report = aa.analyze_token_burn_events([self.call()])[0]
        self.assertEqual(report["tokens"], 30)
        self.assertEqual(aa.total_tokens_estimate(_events=[self.call()]), (30, True, False))

    def test_the_answer_names_each_kind(self):
        text, _ = aa.claude_token_burn(_events=[self.call()])
        self.assertIn("tokens=3430 (exact)", text)
        self.assertIn("fresh=30, cache_write=400, cache_read=3000", text)

    def test_cached_tokens_count_even_when_fresh_ones_are_missing(self):
        report = aa.analyze_token_burn_events([event(body="x" * 40, cache_read=3000, cache_create=400)])[0]
        self.assertEqual((report["token_source"], report["tokens"], report["total_tokens"]), ("estimated", 10, 3410))

    def test_an_estimate_has_no_cache_part(self):
        report = aa.analyze_token_burn_events([event(body="x" * 40)])[0]
        self.assertEqual((report["token_source"], report["tokens"], report["total_tokens"]), ("estimated", 10, 10))

    def test_the_query_asks_for_cached_tokens(self):
        with mock.patch.object(aa, "_table", "default"):
            query = aa._burn_events_query()
        self.assertIn("cache_read=tostring(attributes['cache_read_tokens'])", query)
        self.assertIn("cache_create=tostring(attributes['cache_creation_tokens'])", query)


class PriceListTests(unittest.TestCase):
    def test_the_first_real_failure_is_reported(self):
        here = Path(ai_finops.__file__).resolve().parent

        def refuse(path, *args, **kwargs):
            raise PermissionError("no") if Path(path).parent == here else FileNotFoundError("no")

        with mock.patch.object(ai_finops, "open", refuse, create=True):
            with self.assertRaisesRegex(ValueError, "PermissionError"):
                ai_finops.load_pricing_catalog()

    def test_every_finops_tool_explains_a_missing_price_list(self):
        calls = {
            "claude_spend_overview": {},
            "claude_feature_cost": {"feature_id": "f1"},
            "claude_project_economics": {"project_id": "p1"},
            "claude_efficiency_insights": {},
            "claude_harness_recommendations": {},
            "claude_optimization_impact": {"agent_profile": "a", "before_harness": "1", "after_harness": "2"},
            "claude_management_report": {},
            "claude_generate_dashboard": {},
        }
        error = ai_finops.PricingCatalogError("unable to load pricing catalog: PermissionError")
        for name, arguments in calls.items():
            with (
                self.subTest(name),
                mock.patch.object(ai_finops, "_fetch_usage", lambda since: ([], False)),
                mock.patch.object(ai_finops, "load_pricing_catalog", side_effect=error),
            ):
                text, is_error = bm.handle_call(name, {**arguments, "since": "1h ago"})
                self.assertTrue(is_error)
                self.assertIn("unable to load pricing catalog: PermissionError", text)


if __name__ == "__main__":
    unittest.main()
