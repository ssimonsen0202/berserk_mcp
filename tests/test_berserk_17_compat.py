"""Berserk 1.1.13 and later answer in another shape and keep their own metrics elsewhere.

The bzrk CLI released with them writes ``tables`` instead of ``Tables``, names
partial failures, and prints times as text. Berserk's own ``bzrk.*`` metrics
moved from the default table to ``database('system').metrics``. Shapes below
are copied from real replies (rehearsal, 2026-12-31).
"""

import json
import unittest
from unittest import mock

import agent_analytics
import ai_finops
import berserk_mcp as bm
import schema_registry
import secret_scan
from berserk_mcp import config as bm_config
from berserk_mcp import fencing as bm_fencing
from berserk_mcp import runner as bm_runner

NO_SYSTEM = (
    '{"message": "Catalog error: database \'system\' not found", "status": 422}\n'
    "Catalog error: database 'system' not found"
)


def reply(columns, rows, **extra):
    doc = {
        "status": "complete",
        "tables": [
            {
                "schema": {"name": "PrimaryResult", "columns": [{"name": c, "type": "string"} for c in columns]},
                "rows": rows,
            }
        ],
        "warnings": [],
        "advice": [],
        "partial_failures": [],
        "stats": None,
    }
    doc.update(extra)
    return doc


class ReplyShapeTests(unittest.TestCase):
    def test_every_reader_understands_the_new_shape(self):
        doc = reply(["service", "n"], [["web", 3]])
        want = [{"service": "web", "n": 3}]
        self.assertEqual(agent_analytics._json_records(doc), want)
        self.assertEqual(ai_finops._json_records(doc), want)
        self.assertEqual(schema_registry._json_table_rows(json.dumps(doc)), want)

    def test_long_results_are_still_cut_by_whole_rows(self):
        doc = reply(["body"], [["x" * 100] for _ in range(50)])
        out, note = bm_fencing._limit_model_output(json.dumps(doc), 1500)
        self.assertIn("of 50 rows", note)
        self.assertLess(len(json.loads(out)["tables"][0]["rows"]), 50)

    def test_secret_scan_reads_the_new_shape(self):
        rows = secret_scan._parse_audit_rows(
            json.dumps(reply(["service", "ts", "body"], [["web", "2026-12-31T12:18:43.699654Z", "hello"]]))
        )
        self.assertEqual([(r["service"], r["body"]) for r in rows], [("web", "hello")])

    def test_secret_scan_refuses_an_incomplete_reply(self):
        columns, rows = ["service", "ts", "body"], [["web", "2026-12-31T12:18:43Z", "hello"]]
        for extra in ({"status": "partial"}, {"partial_failures": [{"message": "segment unavailable"}]}):
            with self.subTest(extra=extra), self.assertRaises(secret_scan.AuditParseError):
                secret_scan._parse_audit_rows(json.dumps(reply(columns, rows, **extra)))


class IncompleteReplyTests(unittest.TestCase):
    """The CLI exits with 0 when parts are missing, and prints indented JSON."""

    def call(self, name, args, **extra):
        out = json.dumps(reply(["service", "n"], [["web", 'x "partial_failures": [1]']], **extra), indent=2)
        with mock.patch.object(bm_runner, "run_bzrk", return_value=(out, False)):
            return bm.handle_call(name, args)

    def test_an_incomplete_reply_is_an_error(self):
        for extra in ({"status": "partial"}, {"partial_failures": [{"message": "segment unavailable"}]}):
            for name, args in (("search", {"kql": "default | take 1"}), ("claude_loop_check", {})):
                with self.subTest(name, extra=extra):
                    text, err = self.call(name, args, **extra)
                    self.assertTrue(err, text)
                    self.assertIn("only part of the data", text)

    def test_text_in_a_row_does_not_make_a_reply_incomplete(self):
        text, err = self.call("search", {"kql": "default | take 1"})
        self.assertFalse(err, text)

    def test_an_incomplete_status_is_seen_without_indentation(self):
        out = '{"status":"partial","tables":[],"partial_failures":[]}'
        with mock.patch.object(bm_runner, "run_bzrk", return_value=(out, False)):
            self.assertTrue(bm_runner.bzrk_search_json("default | take 1", "1h ago")[1])

    def test_an_empty_list_over_two_lines_is_complete(self):
        out = '{\n  "status": "complete",\n  "tables": [],\n  "partial_failures": [\n  ]\n}'
        with mock.patch.object(bm_runner, "run_bzrk", return_value=(out, False)):
            self.assertEqual(bm_runner.bzrk_search_json("default | take 1", "1h ago"), (out, False))


class OwnMetricsTests(unittest.TestCase):
    TOOLS = ("bzrk_query_perf", "sre_ingest_health")

    def call(self, name, *replies):
        with mock.patch.object(bm_runner, "run_bzrk", side_effect=list(replies)) as run:
            text, err = bm.handle_call(name, {})
        return text, err, [c.args[0][3] for c in run.call_args_list]

    def test_both_places_are_read(self):
        for name in self.TOOLS:
            with self.subTest(name):
                text, err, queries = self.call(name, ("p50\n1", False))
                self.assertFalse(err, text)
                self.assertEqual(len(queries), 1)
                self.assertTrue(
                    queries[0].startswith(f"union {bm_config.TABLE}, database('system').metrics | where metric_name"),
                    queries[0],
                )

    def test_space_before_the_table_name_is_harmless(self):
        with mock.patch.object(bm_runner, "run_bzrk", return_value=("n\n1", False)) as run:
            bm_runner.bzrk_search_own_metrics("  default | count", "1h ago")
        self.assertEqual(run.call_args.args[0][3], "union default, database('system').metrics | count")

    def test_a_server_without_the_system_database_gets_the_old_query(self):
        for name in self.TOOLS:
            with self.subTest(name):
                text, err, queries = self.call(name, (NO_SYSTEM, True), ("p50\n1", False))
                self.assertFalse(err, text)
                self.assertEqual(queries[1], bm.SIMPLE[name][0])

    def test_other_errors_are_reported_without_a_second_query(self):
        text, err, queries = self.call("bzrk_query_perf", ("connection refused", True))
        self.assertTrue(err)
        self.assertIn("connection refused", text)
        self.assertEqual(len(queries), 1)

    def test_a_users_query_still_cannot_reach_the_system_database(self):
        with mock.patch.object(bm_runner, "run_bzrk") as run:
            text, err = bm.handle_call("search", {"kql": "union default, database('system').metrics | take 1"})
        self.assertTrue(err, text)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
