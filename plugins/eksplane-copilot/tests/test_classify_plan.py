"""classify_plan.py on synthetic plan JSON. Run: python3 -m unittest discover -s plugins/eksplane-copilot/tests"""
import json
import unittest

from support import CANARY, FIXTURES, run

SCRIPT = "gate-plan/scripts/classify_plan.py"
PLANS = FIXTURES / "plans"
EXPECTED = {
    "no-changes.json": (0, "safe"),
    "safe.json": (0, "safe"),
    "review-update-stateful.json": (1, "needs review"),
    "review-delete-other.json": (1, "needs review"),
    "review-forget.json": (1, "needs review"),
    "blocked-node-group.json": (2, "blocked"),
    "blocked-node-group-create-first.json": (2, "blocked"),
    "blocked-namespace.json": (2, "blocked"),
    "blocked-redis.json": (2, "blocked"),
    "errored.json": (2, "blocked"),
}


class ClassifyPlan(unittest.TestCase):
    def test_every_fixture_gets_its_verdict_and_exit_status(self):
        self.assertEqual(sorted([*EXPECTED, "not-a-plan.json", "not-json.txt"]), sorted(p.name for p in PLANS.iterdir()))
        for name, (status, verdict) in EXPECTED.items():
            with self.subTest(plan=name):
                got, out, _ = run(SCRIPT, PLANS / name)
                self.assertEqual((got, out.splitlines()[0]), (status, f"verdict: {verdict}"))

    def test_node_group_replacement_names_what_forced_it(self):
        _, out, _ = run(SCRIPT, PLANS / "blocked-node-group.json", "--json")
        finding = json.loads(out)["findings"][0]
        self.assertEqual((finding["address"], finding["action"], finding["level"]),
                         ("aws_eks_node_group.default", "replace", "blocked"))
        self.assertEqual(finding["forced_by"], ["disk_size", "instance_types"])
        self.assertEqual(finding["impact"], "worker nodes: pods are evicted and rescheduled")

    def test_namespace_deletion_is_blocked_and_other_deletes_are_listed(self):
        _, out, _ = run(SCRIPT, PLANS / "blocked-namespace.json", "--json")
        result = json.loads(out)
        levels = {f["address"]: f["level"] for f in result["findings"]}
        self.assertEqual(levels["kubernetes_namespace.namespace"], "blocked")
        self.assertEqual(levels['kubernetes_config_map.config["runtime"]'], "needs review")
        self.assertEqual(result["counts"]["delete"], 3)

    def test_plan_from_standard_input(self):
        status, out, _ = run(SCRIPT, "-", stdin=(PLANS / "blocked-redis.json").read_text())
        self.assertEqual(status, 2)
        self.assertIn('aws_elasticache_replication_group.redis["sessions"]', out)
        self.assertIn("forced by: at_rest_encryption_enabled", out)

    def test_values_from_the_plan_are_never_printed(self):
        for path in PLANS.iterdir():
            self.assertIn(CANARY, path.read_text(), f"{path.name} must carry the canary")
            for extra in ([], ["--json"]):
                with self.subTest(plan=path.name, args=extra):
                    _, out, err = run(SCRIPT, path, *extra)
                    self.assertNotIn(CANARY, out + err)

    def test_input_that_is_not_a_plan_exits_3(self):
        for name in ("not-a-plan.json", "not-json.txt", "missing.json"):
            status, out, err = run(SCRIPT, PLANS / name)
            self.assertEqual((status, out), (3, ""), name)
            self.assertTrue(err.strip())


if __name__ == "__main__":
    unittest.main()
