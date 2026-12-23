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
        self.assertIn(("MCP tool calls", "unavailable", "unavailable", "—", "PostHog and Cloud Run"), model["funnel"])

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
        model = rules.build(dt.date(2026, 12, 14), sources)
        self.assertEqual(model["actions"][0]["key"], "get-users")
        self.assertIn("0 tool calls yesterday", model["subject"])

    def test_sends_once_per_day(self):
        sent = []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(cli.collectors, "collect", lambda day: fixture()), \
                mock.patch.object(cli, "deliver", lambda m, h, t: sent.append(m["subject"]) or f"id{len(sent)}"):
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

    def test_usage_falls_back_to_server_logs(self):
        sources = fixture()
        sources["posthog"] = {"ok": True, "as_of": "2026-12-08T13:31:02+00:00", "data": None, "error": None,
                              "skipped": "not configured (POSTHOG_API_KEY not set)"}
        sources["logs"] = {"ok": True, "as_of": "2026-12-08T13:31:02+00:00", "error": None, "data": {
            "calls": [{"day": "2026-12-07", "class": "assistant", "client": "Claude-User", "calls": 2},
                      {"day": "2026-12-07", "class": "crawler", "client": "GoogleStackdriverMonitoring-UptimeChecks",
                       "calls": 864}],
            "connects": [{"day": "2026-12-07", "class": "assistant", "n": 3}],
            "first_seen_in_window": {"Claude-User": "2026-12-07"}}}
        model = rules.build(DAY, sources)
        self.assertIn("2 tool calls yesterday", model["subject"])
        self.assertFalse([a for a in model["actions"] if a["key"] in ("source-posthog", "source-logs")])
        rows = {r[0]: r for r in model["funnel"]}
        self.assertEqual(rows["MCP tool calls"][1], "2")
        self.assertNotIn("Got value · passed", rows)
        self.assertIn("not configured", render.text_report(model))

    def test_markdown_issue(self):
        model = rules.build(DAY, fixture())
        md = render.markdown_report(model, mention="khalidsaidi")
        self.assertTrue(md.startswith("@khalidsaidi"))
        self.assertIn("## Actions", md)
        self.assertIn("| Activity | Dec 07 | Dec 06 |", md)
        got = {}
        with mock.patch.dict("os.environ", {"REPORT_REPO": "khalidsaidi/eksplane-reports", "REPORT_REPO_TOKEN": "t"}):
            url = cli.deliver_github(model, md, post=lambda repo, p: got.update(p, repo=repo) or "u")
        self.assertEqual(url, "u")
        self.assertEqual(got["title"], model["subject"])
        self.assertEqual(got["repo"], "khalidsaidi/eksplane-reports")

    def test_previous_day_drives_since_yesterday(self):
        prev = copy.deepcopy(fixture())
        prev["github"]["data"]["stars"] = 0
        prev["github"]["data"]["open_prs"] = []
        model = rules.build(DAY, fixture(), prev)
        self.assertIn("1 new star on GitHub (1 total).", model["wins"])
        self.assertIn("1 new dependency PR", model["chips"])

    def test_renovate_reports_commit_status_failures_and_skips_automatic_work(self):
        http = mock.Mock()
        pr = {"title": "Update example", "user": {"login": "renovate[bot]"}, "draft": False,
              "html_url": "https://example.org", "body": "🚦 **Automerge**: Enabled."}
        http.get.return_value.json.return_value = [dict(pr, number=i, head={"sha": str(i)}) for i in (1, 2, 3)]
        def result(sha, state, contexts):
            rollup = {"state": state, "contexts": {"nodes": contexts}}
            return {"headRefOid": sha, "mergeable": "MERGEABLE",
                    "commits": {"nodes": [{"commit": {"statusCheckRollup": rollup}}]}}
        passed = {"name": "test", "conclusion": "SUCCESS"}
        failed = {"context": "renovate/artifacts", "state": "FAILURE"}
        nodes = [result("1", "SUCCESS", [passed]), result("2", "FAILURE", [passed, failed]),
                 result("old-sha", "SUCCESS", [passed])]
        http.post.return_value.json.return_value = {"data": {"repository": {"pullRequests": {"nodes": nodes}}}}
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN_PUBLIC_READ": "test"}):
            pulls = collectors._open_prs(http, "/repos/example/project")
        builder = rules.Builder(DAY, {})
        builder.dependencies(pulls[:1])
        self.assertFalse(builder.actions)
        builder.dependencies(pulls)
        action, = builder.actions
        self.assertIn("1 blocked", action["title"])
        self.assertIn("1 passing with auto-merge enabled", action["title"])
        self.assertIn("#2 example (renovate/artifacts)", action["evidence"])
        self.assertIn("Checks unavailable for #3", action["evidence"])


if __name__ == "__main__":
    unittest.main()
