"""Report tests. Regenerate the golden files after an intended change with:
python -m report --dry-run --date 2026-12-07 --fixture report/tests/fixtures/sources.json --data /tmp/rd --out report/tests/golden
"""

import copy
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from report import __main__ as cli
from report import collectors, render, rules

HERE = Path(__file__).parent
DAY = dt.date(2026, 12, 7)


def fixture():
    return json.loads((HERE / "fixtures/sources.json").read_text())


class Report(unittest.TestCase):
    def test_matches_golden(self):
        model = rules.build(DAY, fixture())
        self.assertEqual(render.html_report(model), (HERE / "golden/report.html").read_text())
        self.assertEqual(render.text_report(model), (HERE / "golden/report.txt").read_text())

    def test_broken_source_is_a_watch_action_not_a_zero(self):
        sources = fixture()
        sources["posthog"] = {"ok": False, "as_of": "2026-12-08T13:31:02+00:00", "data": None,
                              "error": "HTTPStatusError: 401 Unauthorized"}
        model = rules.build(DAY, sources)
        watch = [a for a in model["actions"] if a["key"] == "source-posthog"]
        self.assertEqual(len(watch), 1)
        self.assertEqual(watch[0]["kind"], "Watch")
        self.assertIn("usage not readable", model["subject"])
        self.assertNotIn("0 tool calls", model["subject"])
        self.assertIn(("Activated", "not readable today", "", "", "PostHog"), model["funnel"])

    def test_collector_exception_is_captured(self):
        def boom(http, day):
            raise RuntimeError("down")

        with mock.patch.dict(collectors.COLLECTORS, {"eks": boom}, clear=True):
            out = collectors.collect(DAY, http=object())
        self.assertFalse(out["eks"]["ok"])
        self.assertIn("RuntimeError: down", out["eks"]["error"])

    def test_alerts_raise_actions(self):
        sources = fixture()
        sources["gcp"]["data"]["checks"]["MCP tool call"] = {"passed": 800, "total": 864}
        sources["sentry"]["data"]["new"] = [{"title": "KeyError: x", "count": 3, "link": "https://e/1"}]
        sources["expiry"]["data"]["tls_days"] = 10
        model = rules.build(DAY, sources)
        keys = [a["key"] for a in model["actions"]]
        self.assertIn("uptime-MCP tool call", keys)
        self.assertIn("sentry", keys)
        self.assertIn("tls", keys)
        self.assertTrue(model["subject"].endswith("· down"))
        self.assertEqual(model["actions"][0]["kind"], "Act")

    def test_no_use_is_the_top_action(self):
        sources = fixture()
        sources["posthog"]["data"]["calls"] = []
        sources["posthog"]["data"]["first_seen"] = []
        model = rules.build(DAY, sources)
        self.assertEqual(model["actions"][0]["key"], "get-users")
        self.assertIn("0 tool calls yesterday", model["subject"])

    def test_small_numbers_never_show_percentages(self):
        self.assertEqual(rules.compare(3, [1, 2, 1]), "vs 1.3/day")
        self.assertEqual(rules.compare(40, [20, 20]), "+100%")
        self.assertEqual(rules.compare(22, [20, 20]), "flat")

    def test_sends_once_per_day(self):
        sent = []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(cli.collectors, "collect", lambda day: fixture()), \
                mock.patch.object(cli, "send", lambda m, h, t: sent.append(m["subject"]) or f"id{len(sent)}"):
            args = ["--date", "2026-12-07", "--data", d, "--out", d + "/out"]
            cli.main(args)
            cli.main(args)
            self.assertEqual(len(sent), 1)
            cli.main(args + ["--resend"])
            self.assertEqual(len(sent), 2)
            snap = json.loads(Path(d, "snapshots/2026-12-07.json").read_text())
            self.assertEqual(snap["sent"]["id"], "id2")

    def test_email_payload(self):
        model = rules.build(DAY, fixture())
        got = {}
        cli.send(model, "<html>", "text", post=lambda p: got.update(p) or "x")
        self.assertEqual(got["to"], ["khalidsaidi66@gmail.com"])
        self.assertTrue(got["from"].endswith("@send.eksplane.xyz>"))
        self.assertEqual((got["html"], got["text"]), ("<html>", "text"))
        self.assertNotIn("List-Unsubscribe", json.dumps(got))

    def test_previous_day_drives_since_yesterday(self):
        prev = copy.deepcopy(fixture())
        prev["github"]["data"]["stars"] = 0
        prev["github"]["data"]["open_prs"] = []
        model = rules.build(DAY, fixture(), prev)
        self.assertIn("1 new star on GitHub (1 total).", model["wins"])
        self.assertIn("1 new dependency PR", model["chips"])


if __name__ == "__main__":
    unittest.main()
