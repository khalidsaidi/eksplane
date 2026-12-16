"""check_render.py on rendered manifests. Run: python3 -m unittest discover -s plugins/eksplane-copilot/tests"""
import unittest

from support import FIXTURES, run

SCRIPT = "prepare-app-for-eksplane/scripts/check_render.py"
RENDER = FIXTURES / "render"
IMAGE = "probe.invalid/app:probe-1"


class CheckRender(unittest.TestCase):
    def test_workload_chart_output_passes(self):
        status, out, _ = run(SCRIPT, RENDER / "workload-chart.yaml", "--image", IMAGE, "--port", "8080", "--strict")
        self.assertEqual(status, 0, out)
        self.assertIn("ready-required-by-wait=1", out)

    def test_missing_readiness_probe_is_a_warning(self):
        status, out, _ = run(SCRIPT, RENDER / "workload-chart-no-probe.yaml", "--image", IMAGE)
        self.assertEqual(status, 0)
        self.assertIn("WARNING  Deployment/shop: no readinessProbe", out)
        self.assertEqual(run(SCRIPT, RENDER / "workload-chart-no-probe.yaml", "--image", IMAGE, "--strict")[0], 1)

    def test_chart_that_ignores_the_image_inputs(self):
        status, out, _ = run(SCRIPT, RENDER / "own-chart-ignores-image.yaml", "--image", IMAGE)
        self.assertEqual(status, 1)
        self.assertIn(f"no container uses image {IMAGE}", out)

    def test_one_replica_that_may_be_unavailable(self):
        status, out, _ = run(SCRIPT, "-", "--image", IMAGE, stdin=(RENDER / "own-chart-zero-ready.yaml").read_text())
        self.assertEqual(status, 1)
        self.assertIn("replicas 1 with maxUnavailable 1 permits zero ready replicas", out)

    def test_wrong_port_and_empty_input(self):
        status, out, _ = run(SCRIPT, RENDER / "workload-chart.yaml", "--image", IMAGE, "--port", "3000")
        self.assertEqual(status, 1)
        self.assertIn("no container declares containerPort 3000 (declared: [8080])", out)
        self.assertEqual(run(SCRIPT, "-", stdin="")[0], 2)


if __name__ == "__main__":
    unittest.main()
