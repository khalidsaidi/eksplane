"""check_release_pins.py on synthetic tfvars. Run: python3 -m unittest discover -s plugins/eksplane-copilot/tests"""
import json
import unittest

from support import FIXTURES, run

SCRIPT = "pin-release/scripts/check_release_pins.py"
PINS = FIXTURES / "pins"
COMMIT = "3f2c1e0d9b8a7f6e5d4c3b2a1908f7e6d5c4b3a2"
MUST_MATCH = "; the release deploys the image the build pushed, so they must match"


def check(name, *args):
    status, out, err = run(SCRIPT, PINS / name, "--json", *args)
    return status, json.loads(out) if out.strip() else None, err


def issues(result, level="errors"):
    return [f"{item['input']}: {item['issue']}" for item in result[level]]


class ReleasePins(unittest.TestCase):
    def test_a_consistent_pair_passes(self):
        status, result, _ = check("ok.tfvars.example", "--region", "us-west-2", "--expect-commit", COMMIT,
                                  "--expect-tag", "release-3f2c1e0", "--strict")
        self.assertEqual((status, result["errors"], result["warnings"]), (0, [], []))
        self.assertEqual(result["pins"]["release"]["source_version"], COMMIT)

    def test_build_and_release_must_match(self):
        status, result, _ = check("mismatch.tfvars.example", "--region", "us-west-2")
        self.assertEqual(status, 1)
        self.assertEqual(issues(result), [f"codebuild_projects: image and release use different {label}{MUST_MATCH}"
                                          for label in ("source_version", "IMAGE_REPOSITORY", "IMAGE_TAG")])

    def test_duplicate_assignment(self):
        status, result, _ = check("duplicate.tfvars.example", "--region", "us-west-2")
        self.assertEqual(status, 1)
        self.assertEqual(issues(result), ["codebuild_projects: assigned more than once (lines 1, 4); "
                                          "merge the values into one assignment"])

    def test_auto_on_an_unresolved_variable(self):
        status, result, _ = check("auto.tfvars.example", "--region", "us-west-2")
        self.assertEqual(status, 1)
        self.assertEqual(issues(result), [
            "codebuild_projects.release: RELEASE_NAME = AUTO is not resolved; AUTO works only for EKS_CLUSTER_NAME, "
            "EKS_KUBECTL_ROLE_ARN, CLUSTER_REGION, ARTIFACT_REGION, ECR_REGISTRY, NAMESPACE, ENVIRONMENT"])

    def test_registry_in_another_region_is_a_warning_and_fails_when_strict(self):
        status, result, _ = check("wrong-region.tfvars.example", "--region", "us-west-2")
        self.assertEqual((status, result["errors"]), (0, []))
        self.assertEqual(issues(result, "warnings"), [
            f"codebuild_projects.{name}: IMAGE_REPOSITORY is in us-east-1 but this environment is in us-west-2"
            for name in ("image", "release")])
        self.assertEqual(check("wrong-region.tfvars.example", "--region", "us-west-2", "--strict")[0], 1)
        self.assertEqual(check("wrong-region.tfvars.example", "--region", "us-east-1", "--strict")[0], 0)

    def test_not_a_private_ecr_uri(self):
        status, result, _ = check("not-ecr.tfvars.example")
        self.assertEqual(status, 1)
        self.assertIn("codebuild_projects.image: IMAGE_REPOSITORY must be a private ECR URI "
                      "(<account>.dkr.ecr.<region>.amazonaws.com/<name>)", issues(result))

    def test_build_image_needs_privileged_mode(self):
        status, result, _ = check("unprivileged.tfvars.example", "--region", "us-west-2")
        self.assertEqual((status, issues(result)),
                         (1, ["codebuild_projects.image: build-image needs privileged_mode = true to run Docker"]))

    def test_branch_names_and_wrong_commits(self):
        status, result, _ = check("branch.tfvars.example", "--region", "us-west-2")
        self.assertEqual((status, len(result["warnings"])), (0, 2))
        status, result, _ = check("branch.tfvars.example", "--region", "us-west-2", "--expect-commit", COMMIT)
        self.assertEqual(status, 1)
        self.assertIn(f"codebuild_projects.image: source_version is 'main' but the commit to release is '{COMMIT}'",
                      issues(result))
        status, result, _ = check("ok.tfvars.example", "--region", "us-west-2", "--expect-tag", "release-002")
        self.assertEqual((status, len(result["errors"])), (1, 2))

    def test_promotion_reuses_the_tested_release(self):
        tested = PINS / "ok.tfvars.example"
        self.assertEqual(check("staging.tfvars.example", "--region", "us-west-2", "--promote-from", tested)[0], 0)
        status, result, _ = check("staging-rebuilt.tfvars.example", "--region", "us-west-2", "--promote-from", tested)
        self.assertEqual(status, 1)
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("IMAGE_TAG is 'release-rebuilt'", result["errors"][0]["issue"])
        self.assertIn("without rebuilding it", result["errors"][0]["issue"])

    def test_several_applications_need_the_pair_named(self):
        self.assertEqual(check("two-apps.tfvars.example", "--region", "us-west-2")[0], 0,
                         "as in the original rule, nothing is compared when the map holds two pairs")
        self.assertEqual(check("two-apps.tfvars.example", "--region", "us-west-2", "--projects",
                               "shop-image,shop-release", "--expect-tag", "release-3f2c1e0")[0], 0)
        status, result, _ = check("two-apps.tfvars.example", "--region", "us-west-2", "--projects",
                                  "cart-image,cart-release")
        self.assertEqual((status, issues(result)), (1, [
            f"codebuild_projects: cart-image and cart-release use different IMAGE_TAG{MUST_MATCH}"]))
        status, result, _ = check("ok.tfvars.example", "--projects", "absent")
        self.assertEqual((status, issues(result)), (1, [
            "codebuild_projects.absent: no build-image or deploy-helm project with this key"]))

    def test_region_comes_from_the_config_directory(self):
        import shutil
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "config/non-prod/dev/us-west-2/non-prod-dev-us-west-2.tfvars"
            target.parent.mkdir(parents=True)
            shutil.copy(PINS / "wrong-region.tfvars.example", target)
            status, out, _ = run(SCRIPT, target, "--json")
            self.assertEqual(json.loads(out)["region"], "us-west-2")
            self.assertEqual(len(json.loads(out)["warnings"]), 2)

    def test_unreadable_input_exits_2(self):
        status, out, err = run(SCRIPT, PINS / "not-literal.tfvars.example")
        self.assertEqual((status, out), (2, ""))
        self.assertIn("Not valid HCL: line 2", err)
        self.assertEqual(run(SCRIPT, PINS / "missing.tfvars.example")[0], 2)

    def test_text_output_names_the_pins(self):
        status, out, _ = run(SCRIPT, PINS / "ok.tfvars.example", "--region", "us-west-2")
        self.assertEqual(status, 0)
        self.assertIn(f"PIN      image (build-image): source_version={COMMIT}", out)
        self.assertTrue(out.rstrip().endswith("OK"))


if __name__ == "__main__":
    unittest.main()
