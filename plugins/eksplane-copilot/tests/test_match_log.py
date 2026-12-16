"""match_log.py on synthetic logs. Run: python3 -m unittest discover -s plugins/eksplane-copilot/tests"""
import json
import unittest

from support import CANARY, FIXTURES, run

SCRIPT = "triage-failed-release/scripts/match_log.py"
LOGS = FIXTURES / "logs"
EXPECTED = {
    "image-pre-build.log": "image-no-tag",
    "image-not-ecr.log": "image-repository-not-ecr",
    "artifact-input.log": "image-artifact-setting",
    "release-chart.log": "chart-ingress-hosts",
    "production-refused.log": "script-production-terminal",
    "start-codebuilds.log": "script-state-unreadable",
}


class MatchLog(unittest.TestCase):
    def test_known_messages_are_found(self):
        for name, signature in EXPECTED.items():
            with self.subTest(log=name):
                status, out, _ = run(SCRIPT, LOGS / name, "--json")
                self.assertEqual(status, 0)
                self.assertEqual(json.loads(out)["findings"][0]["id"], signature)

    def test_unknown_log_exits_1(self):
        status, out, _ = run(SCRIPT, LOGS / "unknown.log")
        self.assertEqual(status, 1)
        self.assertIn("No known Eksplane message", out)

    def test_other_log_lines_are_not_echoed(self):
        self.assertIn(CANARY, (LOGS / "release-chart.log").read_text())
        for extra in ([], ["--json"]):
            _, out, err = run(SCRIPT, "-", *extra, stdin=(LOGS / "release-chart.log").read_text())
            self.assertNotIn(CANARY, out + err)

    def test_list_names_every_signature_with_its_source(self):
        status, out, _ = run(SCRIPT, "--list")
        rows = [line.split("\t") for line in out.splitlines()]
        self.assertEqual(status, 0)
        self.assertGreaterEqual(len(rows), 20)
        self.assertTrue(all(len(row) == 3 and row[1] for row in rows))
        self.assertEqual(run(SCRIPT, LOGS / "missing.log")[0], 2)


if __name__ == "__main__":
    unittest.main()
