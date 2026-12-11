"""Eksplane MCP server checks. Run: python -m unittest discover -s mcp-server/tests"""

import asyncio
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from eksplane_mcp import core, server

ROOT = Path(__file__).resolve().parents[2]
TERRAFORM = ROOT / "aws/terraform"
NETWORK = TERRAFORM / "clusters/network/config/non-prod/us-east-1/non-prod-us-east-1.tfvars.example"
APP = TERRAFORM / "environments/app_deploy/config/non-prod/dev/us-east-1/non-prod-dev-us-east-1.tfvars.example"
BUILD_PROJECTS = (ROOT / "deployment/examples/build-project.tfvars.example").read_text()


def issues(result, kind="errors"):
    return " | ".join(f"{i.get('input')}: {i['issue']}" for i in result[kind])


class BundledData(unittest.TestCase):
    def test_bundled_data_matches_the_repository(self):
        run = subprocess.run([sys.executable, str(ROOT / "mcp-server/scripts/build_data.py"), "--check"],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_every_terraform_validation_is_ported(self):
        for key, spec in core.contracts()["components"].items():
            for name, variable in spec["variables"].items():
                for rule in variable["validations"]:
                    self.assertIn(rule["condition"], core.VALIDATIONS, f"{key}.{name}: port this validation")

    def test_every_version_pin_names_the_same_release(self):
        run = subprocess.run([sys.executable, str(ROOT / "hosting/set_version.py"), "--check"],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn(f"--branch v{core.contracts()['version']} ", (ROOT / "docs/getting-started.md").read_text())

    def test_relative_links_in_user_facing_pages_exist(self):
        pages = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md")), *sorted(ROOT.glob("plugins/*/README.md")),
                 ROOT / "mcp-server/README.md", ROOT / "tests/integration/README.md", ROOT / "aws/terraform/README.md",
                 ROOT / "deployment/README.md", ROOT / "hosting/README.md", *sorted(ROOT.glob("plugins/*/skills/*/SKILL.md"))]
        for page in pages:
            for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", page.read_text()):
                if re.match(r"[a-z]+:", target):
                    continue
                with self.subTest(page=str(page.relative_to(ROOT)), link=target):
                    self.assertTrue((page.parent / target).exists(), "broken relative link")


class TfvarsChecks(unittest.TestCase):
    def test_every_example_passes(self):
        for key in core.contracts()["components"]:
            for example in (TERRAFORM / key / "config").glob("**/*.tfvars.example"):
                with self.subTest(file=str(example.relative_to(ROOT))):
                    target = core.parse_target_from_path(str(example))
                    backend = example.with_name(example.name.replace(".tfvars.example", "-backend.hcl.example"))
                    result = core.check_tfvars(key, example.read_text(), target.get("cluster_class"),
                                               target.get("environment"), target.get("region"), backend.read_text())
                    self.assertEqual(result["errors"], [], issues(result))

    def test_examples_report_their_placeholders(self):
        result = core.check_tfvars("clusters/network", NETWORK.read_text())
        self.assertIn("bastion_key_name", issues(result, "warnings"))
        self.assertIn("example AMI ID", issues(result, "warnings"))

    def test_contract_errors(self):
        text = NETWORK.read_text()
        cases = {
            "assigned more than once": text + '\nvpc_cidr = "10.30.0.0/16"\n',
            "declares no input": text + '\nvpc_size = 3\n',
            "required input is missing": text.replace('vpc_cidr = "10.20.0.0/16"\n', ""),
            "exactly two distinct availability zones":
                text.replace('"us-east-1b"', '"us-east-1a"'),
            "expected a string": text.replace('vpc_cidr = "10.20.0.0/16"', "vpc_cidr = 10"),
            "Not valid HCL": "vpc_cidr = ",
        }
        for expected, content in cases.items():
            with self.subTest(expected=expected):
                result = core.check_tfvars("clusters/network", content)
                self.assertFalse(result["ok"])
                self.assertIn(expected, issues(result))

    def test_cluster_inputs_reject_values_aws_would_refuse(self):
        text = (TERRAFORM / "clusters/eks/config/non-prod/us-east-1/non-prod-us-east-1.tfvars.example").read_text()
        cases = {
            ('eks_version = "1.37"', 'eks_version = "banana"'): "Kubernetes minor version",
            ('eks_version = "1.37"', 'eks_version = "1.37.2"'): "Kubernetes minor version",
            ('node_instance_type = "m5.2xlarge"', 'node_instance_type = "large"'): "EC2 instance type",
            ("node_group_desired_capacity = 3", "node_group_desired_capacity = 99"): "minimum <= desired <= maximum",
            ("node_group_min_capacity = 2", "node_group_min_capacity = 1.5"): "whole number",
            ('eks_version = "1.37"', 'eks_version = "1.37"\nnode_version = "1.38"'): "must not be newer",
            ('eks_version = "1.37"', 'eks_version = "1.37"\nnode_version = "1.33"'): "three minor versions",
            ('eks_version = "1.37"', 'eks_version = "1.37"\nnode_disk_size = 8'): "20 or more",
        }
        for (before, after), expected in cases.items():
            with self.subTest(change=after):
                self.assertIn(before, text)
                result = core.check_tfvars("clusters/eks", text.replace(before, after))
                self.assertIn(expected, issues(result))
        staged = core.check_tfvars("clusters/eks", text.replace('eks_version = "1.37"',
                                                                 'eks_version = "1.37"\nnode_version = "1.36"'))
        self.assertNotIn("node_version", issues(staged))

    def test_target_mismatch_and_script_supplied_inputs(self):
        result = core.check_tfvars("clusters/network", NETWORK.read_text(), "non-prod", region="us-west-2")
        self.assertIn("the target is 'us-west-2'", issues(result))
        minimal = "\n".join(line for line in NETWORK.read_text().splitlines()
                            if not line.startswith(("aws_region", "cluster_environment")))
        result = core.check_tfvars("clusters/network", minimal)
        self.assertNotIn("aws_region", issues(result))
        self.assertIn("deploy scripts pass it", issues(result, "notes"))

    def test_codebuild_projects(self):
        app = APP.read_text().replace("codebuild_projects = {}", "")
        good = core.check_tfvars("environments/app_deploy", app + BUILD_PROJECTS, region="us-east-1")
        self.assertEqual(good["errors"], [], issues(good))
        cases = {
            "different IMAGE_TAG": BUILD_PROJECTS.replace('value = "release-001" },\n      { name = "HELM_ATOMIC"',
                                                          'value = "release-002" },\n      { name = "HELM_ATOMIC"'),
            "RELEASE_NAME = AUTO": BUILD_PROJECTS.replace('value = "example" }', 'value = "AUTO" }'),
            "buildspec_template must be": BUILD_PROJECTS.replace('"deploy-helm"', '"deploy"'),
            "privileged_mode": BUILD_PROJECTS.replace("privileged_mode           = true", ""),
            "private ECR URI": BUILD_PROJECTS.replace("111122223333.dkr.ecr.us-east-1.amazonaws.com/example",
                                                      "docker.io/example"),
        }
        for expected, projects in cases.items():
            with self.subTest(expected=expected):
                result = core.check_tfvars("environments/app_deploy", app + projects, region="us-east-1")
                self.assertIn(expected, issues(result))
        elsewhere = core.check_tfvars("environments/app_deploy", app + BUILD_PROJECTS, region="us-west-2")
        self.assertIn("is in us-east-1 but this environment is in us-west-2", issues(elsewhere, "warnings"))

    def test_backend_key(self):
        backend = APP.with_name(APP.name.replace(".tfvars.example", "-backend.hcl.example")).read_text()
        wrong = backend.replace("app_deploy/non-prod/dev", "app_deploy/non-prod/staging")
        result = core.check_tfvars("environments/app_deploy", APP.read_text(), "non-prod", "dev", "us-east-1", wrong)
        self.assertIn("key should be 'us-east-1/environments/app_deploy/non-prod/dev/terraform.tfstate'", issues(result))

    def test_unknown_component(self):
        with self.assertRaises(core.InputError) as raised:
            core.check_tfvars("storage", "")
        self.assertIn("both cluster and environment scope", str(raised.exception))
        self.assertEqual(core.describe_inputs("app_deploy")["component"], "environments/app_deploy")


class OtherChecks(unittest.TestCase):
    def test_chart_values(self):
        self.assertTrue(core.check_chart_values((ROOT / "deployment/charts/workload/values.yaml").read_text())["ok"])
        bad = core.check_chart_values("replicaCount: many\n")
        self.assertEqual(bad["errors"][0]["path"], "replicaCount")
        self.assertIn("Not valid YAML", core.check_chart_values("a: [")["errors"][0]["issue"])

    def test_plan_review_flags_replacements_and_returns_no_values(self):
        secret = "s3cr3t-value-never-returned"
        plan = {"format_version": "1.2", "resource_changes": [
            {"address": "aws_eks_node_group.main", "type": "aws_eks_node_group",
             "change": {"actions": ["delete", "create"], "before": {"disk_size": 20}, "after": {"disk_size": 50},
                        "replace_paths": [["disk_size"]]}},
            {"address": "kubernetes_secret.app", "type": "kubernetes_secret",
             "change": {"actions": ["update"], "before": {"data": {"k": secret}}, "after": {"data": {"k": secret + "2"}}}},
            {"address": "aws_security_group_rule.x", "type": "aws_security_group_rule", "change": {"actions": ["delete"]}},
            {"address": "aws_iam_role.y", "type": "aws_iam_role", "change": {"actions": ["no-op"]}},
        ]}
        result = core.review_plan(json.dumps(plan))
        self.assertNotIn(secret, json.dumps(result))
        self.assertEqual(result["counts"]["replace"], 1)
        self.assertEqual(result["counts"]["no-op"], 1)
        self.assertEqual([r["address"] for r in result["risky"]], ["aws_eks_node_group.main", "aws_security_group_rule.x"])
        self.assertEqual(result["risky"][0]["forces_replacement"], ["disk_size"])
        self.assertIn("destroys or replaces", result["verdict"])
        self.assertEqual(core.review_plan({"format_version": "1.2", "resource_changes": []})["verdict"], "no changes")
        for bad in ("not json", "[]", '{"a": 1}'):
            with self.assertRaises(core.InputError):
                core.review_plan(bad)

    def test_components_are_listed_in_apply_order(self):
        self.assertEqual(list(core.list_components()["components"])[:3],
                         ["clusters/network", "clusters/security", "clusters/eks"])
        self.assertEqual(list(core.list_components()["components"])[5], "environments/app_deploy")

    def test_docs_search_ranks_the_answering_section_first(self):
        cases = {
            "How do I get kubectl access to my Eksplane cluster from the bastion?": "3. Provision the private cluster",
            "how do I add a staging environment": "Add another environment",
            "how do I expose my app with an ingress and DNS": "6. Build, release and reach the application",
        }
        for query, heading in cases.items():
            with self.subTest(query=query):
                self.assertEqual(core.search_docs(query, 1)["results"][0]["heading"], heading)
        with self.assertRaises(core.InputError):
            core.search_docs("how do I")

    def test_docs_search_links_resolve(self):
        result = core.search_docs("bastion kubeconfig")
        self.assertTrue(result["results"])
        prefix = "https://github.com/khalidsaidi/eksplane/blob/main/"
        for section in core.docs():
            with self.subTest(file=section["file"], heading=section["heading"]):
                url = prefix + section["file"]
                self.assertTrue((ROOT / section["file"]).is_file(), url + " does not exist")
        self.assertTrue(all(r["url"].startswith(prefix) for r in result["results"]))


class TryingAndProof(unittest.TestCase):
    def test_any_way_of_asking_to_try_it_finds_the_trial(self):
        questions = ["can I try Eksplane without an AWS account", "demo evaluate before installing",
                     "is there a sandbox or playground", "run it locally on my laptop", "is there a free trial",
                     "how do I test drive this", "poc before we commit", "can I try it first",
                     "evaluating Eksplane, where do I start", "use the emulator instead of AWS"]
        for question in questions:
            with self.subTest(question=question):
                self.assertEqual(core.search_docs(question, 1)["results"][0]["file"], "docs/try-it.md")

    def test_the_server_tells_assistants_the_trial_needs_no_aws_account(self):
        self.assertIn("never answer that an AWS account is required to try it", server.INSTRUCTIONS)
        answer = core.try_eksplane()
        self.assertIn("No AWS account", answer["costs"])
        self.assertEqual([r["route"] for r in answer["recommended"]], ["practice", "everything", "check"])
        for route in answer["recommended"]:
            self.assertTrue(route["command"].startswith("bash tests/integration/run.sh "))

    def test_a_machine_that_is_too_small_is_sent_to_a_codespace(self):
        answer = core.try_eksplane("macOS", memory_gb=8, free_disk_gb=40, cpus=8, has_docker=True)
        self.assertFalse(answer["this_machine"]["suitable_for_the_full_platform"])
        self.assertEqual(len(answer["this_machine"]["shortfalls"]), 3)
        self.assertEqual(answer["recommended"][0]["route"], "codespace")

    def test_what_is_tested_names_versions_and_every_proven_behaviour(self):
        answer = core.what_is_tested()
        catalogue = json.loads((ROOT / "tests/integration/proven.json").read_text())["behaviours"]
        self.assertEqual(sum(len(v) for v in answer["proven"].values()), len(catalogue))
        tested = answer["tested_versions"]
        self.assertRegex(tested["kubernetes"], r"^1\.\d+\.\d+$")
        self.assertEqual(set(tested["terraform_providers"]), {"aws", "helm", "kubernetes"})
        self.assertEqual(len(tested["add_on_charts"]), 5)
        self.assertIn("emulator", answer["not_proven_locally"])

    def test_proven_catalogue_patterns_are_valid_and_unambiguous(self):
        seen = {}
        for item in json.loads((ROOT / "tests/integration/proven.json").read_text())["behaviours"]:
            for pattern in item["checks"]:
                re.compile(pattern)
                self.assertNotIn(pattern, seen, "two behaviours claim the same checks")
                seen[pattern] = item["proves"]

    def test_explaining_a_result(self):
        passed = {"suite": "all", "complete": True, "stages": [{"name": "contracts", "status": "passed", "seconds": 300}],
                  "assertions": [{"name": "a", "passed": True, "observed": {}}]}
        self.assertEqual(core.explain_trial_result(json.dumps(passed))["verdict"], "Everything selected passed.")
        stopped = {"suite": "practice", "complete": False, "assertions": [],
                   "stages": [{"name": "platform", "status": "failed",
                               "error": "four native routes did not become ready (ConnectionError)"}]}
        answer = core.explain_trial_result(json.dumps(stopped))
        self.assertIn("platform stage", answer["verdict"])
        self.assertIn("failure-pods.log", answer["fix"])
        full = dict(stopped, stages=[{"name": "application", "status": "failed", "error": "write /x: No space left on device"}])
        self.assertIn("disk filled up", core.explain_trial_result(json.dumps(full))["likely_cause"])
        with self.assertRaises(core.InputError):
            core.explain_trial_result("not a result")

    def test_upgrade_notes(self):
        notes = core.upgrade_notes("0.3.0")
        self.assertTrue(any("load balancer controller" in s["text"].lower() for s in notes["sections"]))
        self.assertTrue(core.upgrade_notes(core.contracts()["version"])["nothing_to_do"])
        with self.assertRaises(core.InputError):
            core.upgrade_notes("latest")

    def test_every_component_example_is_offered_and_passes_its_check(self):
        available = core.get_example()["available"]
        for key in core.contracts()["components"]:
            with self.subTest(example=key):
                self.assertIn(key, available)
                example = core.get_example(key)
                result = core.check_tfvars(key, example["content"], backend_content=example["backend_content"])
                self.assertEqual(result["errors"], [], issues(result))
        values = core.get_example("workload chart values")["content"]
        self.assertTrue(core.check_chart_values(values)["ok"])
        self.assertEqual(core.get_example("eks")["name"], "clusters/eks")
        with self.assertRaises(core.InputError):
            core.get_example("nope")

    def test_prompts_are_offered(self):
        prompts = asyncio.run(server.build_server(False).list_prompts())
        self.assertEqual({p.name for p in prompts}, {"try_it", "is_it_for_me", "write_config", "upgrade"})

    def test_local_preflight_and_latest_result(self):
        report = server.preflight(str(ROOT))
        self.assertEqual(report["checkout"], str(ROOT))
        self.assertGreaterEqual(len(report["checks"]), 12)
        self.assertTrue(all({"check", "ok", "found"} <= set(c) for c in report["checks"]))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "aws/terraform").mkdir(parents=True)
            (root / "aws/terraform/deploy_environment.sh").write_text("")
            with self.assertRaises(core.InputError):
                server.latest_result(folder)
            for name, complete in (("eksplane-test-20260101000000-1", False), ("eksplane-test-20260102000000-2", True)):
                run = root / ".eksplane/lab" / name
                run.mkdir(parents=True)
                (run / "result.json").write_text(json.dumps({"suite": "all", "complete": complete, "stages": [], "assertions": []}))
            latest = server.latest_result(folder)
            self.assertEqual(latest["run"], "eksplane-test-20260102000000-2")
            self.assertTrue(latest["complete"])


class Checkout(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        shutil.copytree(ROOT / "aws", self.root / "aws", ignore=shutil.ignore_patterns(".terraform", "__pycache__"))

    def configure(self, component, relative):
        for suffix in (".tfvars", "-backend.hcl"):
            example = TERRAFORM / component / "config" / (relative + suffix + ".example")
            target = self.root / "aws/terraform" / component / "config" / (relative + suffix)
            shutil.copy(example, target)
        return self.root / "aws/terraform" / component / "config" / (relative + ".tfvars")

    def test_checkout_links(self):
        self.assertIn("No configured", server.check_checkout(str(self.root))["note"])
        self.configure("clusters/network", "non-prod/us-east-1/non-prod-us-east-1")
        storage = self.configure("clusters/storage", "non-prod/us-east-1/non-prod-us-east-1")
        result = server.check_checkout(str(self.root / "aws"))
        self.assertEqual(result["files_checked"], 2)
        self.assertEqual(result["links"], [])
        storage.write_text(storage.read_text().replace("efs_creation_token", "efs_creation_token = \"other\"\n#", 1))
        result = server.check_checkout(str(self.root))
        self.assertIn("efs_creation_token differs", json.dumps(result["links"]))
        backend = storage.with_name(storage.name.replace(".tfvars", "-backend.hcl"))
        backend.write_text(backend.read_text().replace("/storage/", "/network/"))
        self.assertIn("share one Terraform state", json.dumps(server.check_checkout(str(self.root))["links"]))

    def test_preview_never_executes(self):
        result = server.preview("environment", "non-prod", "us-east-1", ["dev"], "app_deploy", path=str(ROOT))
        self.assertEqual(result["exit_code"], 0, result["errors"])
        self.assertNotIn("--execute", result["command"])
        self.assertIn("terraform plan", result["output"])
        with self.assertRaises(core.InputError):
            server.find_checkout(tempfile.gettempdir())


class Protocol(unittest.TestCase):
    def test_tool_sets_are_read_only(self):
        async def tools(local):
            return await server.build_server(local).list_tools()
        local = asyncio.run(tools(True))
        hosted = asyncio.run(tools(False))
        self.assertEqual({t.name for t in local} - {t.name for t in hosted},
                         {"check_repo", "preview_commands", "review_plan_file", "trial_preflight", "read_trial_result"})
        self.assertEqual(len(hosted), 12)
        for tool in local:
            with self.subTest(tool=tool.name):
                self.assertTrue(tool.title)
                self.assertEqual(tool.annotations.title, tool.title)
                self.assertTrue(tool.annotations.read_only_hint)
                self.assertFalse(tool.annotations.destructive_hint)
                self.assertFalse(tool.annotations.open_world_hint)

    def test_hosted_http_endpoint(self):
        from starlette.testclient import TestClient
        from eksplane_mcp import hosted

        headers = {"accept": "application/json, text/event-stream", "content-type": "application/json"}
        with TestClient(hosted.app(server.build_server(False))) as client:
            self.assertEqual(client.get("/health").json()["ok"], True)
        calls = []

        async def run():
            calls.append(1)
            return {"url": "https://github.com/khalidsaidi/eksplane/actions/runs/1", "finished": "2026-12-08T21:34:22Z", "commit": "c48c89e"}

        async def unreachable():
            raise OSError("no network")

        with TestClient(hosted.app(server.build_server(False), fetch_run=run)) as client:
            first, second = client.get("/status").json(), client.get("/status").json()
            self.assertEqual(first["latest_passing_run"]["commit"], "c48c89e")
            self.assertEqual(first["tested_versions"], core.proof()["tested"])
            self.assertEqual((first, len(calls)), (second, 1), "the run is fetched once and cached")
        with TestClient(hosted.app(server.build_server(False), fetch_run=unreachable)) as client:
            self.assertEqual(client.get("/status").json()["latest_passing_run"], {"available": False})
        with TestClient(hosted.app(server.build_server(False))) as client:
            init = client.post("/mcp", headers=headers, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                           "clientInfo": {"name": "test", "version": "1"}}})
            self.assertEqual(init.status_code, 200, init.text)
            listed = client.post("/mcp", headers=headers,
                                 json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            self.assertEqual(listed.status_code, 200, listed.text)
            names = {t["name"] for t in listed.json()["result"]["tools"]}
            self.assertNotIn("check_repo", names)
            called = client.post("/mcp", headers=headers, json={
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "check_tfvars", "arguments": {"component": "clusters/network",
                                                                 "content": NETWORK.read_text()}}})
            self.assertEqual(called.status_code, 200, called.text)
            self.assertIn("bastion_key_name", called.text)

    def test_hosted_usage_counts_carry_no_inputs(self):
        import io
        from starlette.testclient import TestClient
        from eksplane_mcp import hosted

        stream = io.StringIO()
        headers = {"accept": "application/json, text/event-stream", "content-type": "application/json",
                   "user-agent": "claude-code/2.1 (cli)", "x-forwarded-for": "198.51.100.7"}
        with TestClient(hosted.app(server.build_server(False), usage_stream=stream)) as client:
            client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            called = client.post("/mcp", headers=headers, json={
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "check_tfvars", "arguments": {"component": "clusters/network",
                                                                 "content": "secret_marker = 1"}}})
            self.assertEqual(called.status_code, 200, called.text)
        lines = [json.loads(line) for line in stream.getvalue().splitlines()]
        self.assertEqual([l for l in lines if l["message"] == "mcp_usage"],
                         [{"severity": "INFO", "message": "mcp_usage", "method": "tools/call",
                           "tool": "check_tfvars", "client": "claude-code"}])
        names = [l for l in lines if l["message"] == "mcp_header_names"]
        self.assertTrue(names and "user-agent" in names[0]["names"])
        self.assertNotIn("claude-code/2.1", stream.getvalue())  # header names only, never values
        outcome = [l for l in lines if l["message"] == "mcp_outcome"]
        self.assertEqual(len(outcome), 1)
        self.assertEqual((outcome[0]["tool"], outcome[0]["class"], outcome[0]["ok"]), ("check_tfvars", "assistant", False))
        self.assertNotIn("secret_marker", stream.getvalue())
        self.assertNotIn("198.51.100.7", stream.getvalue())
        self.assertEqual(hosted.client_name(""), "unknown")

    def test_hosted_posthog_events_carry_no_inputs(self):
        import asyncio
        import io
        from starlette.testclient import TestClient
        from eksplane_mcp import analytics, hosted

        sent = []

        async def post(url, payload):
            sent.append((url, payload))

        posthog = analytics.PostHog("phc_test", host="https://ph.example", post=post)
        headers = {"accept": "application/json, text/event-stream", "content-type": "application/json",
                   "user-agent": "openai-mcp/1.0", "x-forwarded-for": "198.51.100.9",
                   "mcp-protocol-version": "2025-06-18"}
        with TestClient(hosted.app(server.build_server(False), usage_stream=io.StringIO(), posthog=posthog)) as client:
            client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            tfvars = client.post("/mcp", headers=headers, json={
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "check_tfvars", "arguments": {
                    "component": "clusters/network", "content": 'secret_marker_var = "secret_marker_value"'}}})
            self.assertEqual(tfvars.status_code, 200, tfvars.text)
            self.assertIn("secret_marker", tfvars.text)  # the caller still gets its full result
            client.post("/mcp", headers=headers, json={
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "search_docs", "arguments": {"query": "zqxmarker"}}})
        events = [payload for _, payload in sent]
        self.assertEqual([e["event"] for e in events], ["mcp_request", "mcp_tool_call", "mcp_tool_call"])
        everything = json.dumps(sent)
        self.assertNotIn("secret_marker", everything)
        self.assertNotIn("zqxmarker", everything)
        self.assertNotIn("198.51.100.9", everything)
        for event in events:
            self.assertEqual(event["distinct_id"], "anon")
            self.assertFalse(event["properties"]["$process_person_profile"])
            self.assertEqual(event["properties"]["client"], "openai-mcp")
            self.assertEqual(event["properties"]["class"], "assistant")
        check = events[1]["properties"]
        self.assertEqual((check["tool"], check["ok"], check["component"]), ("check_tfvars", False, "clusters/network"))
        self.assertGreaterEqual(check["errors"], 1)
        self.assertEqual(events[2]["properties"]["hit"], "none")
        self.assertEqual(analytics.traffic_class("GoogleStackdriverMonitoring-UptimeChecks"), "crawler")
        self.assertEqual(analytics.traffic_class("python-httpx"), "script")
        self.assertEqual(analytics.traffic_class("Claude-User"), "assistant")

    def test_hosted_sentry_reports_carry_no_inputs(self):
        import io
        from unittest import mock
        import sentry_sdk
        from sentry_sdk.transport import Transport
        from starlette.testclient import TestClient
        from eksplane_mcp import analytics, core, hosted

        envelopes = []

        class Capture(Transport):
            def capture_envelope(self, envelope):
                envelopes.append(envelope.serialize())

        def boom(query, limit=5):
            secret_marker_local = query
            raise RuntimeError("failed on " + secret_marker_local)

        # Built at run time so the test's own source lines, which Sentry quotes as code context, don't contain them.
        marker, address = "zq" + "xsecret" + "query", ".".join(["198", "51", "100", "77"])
        self.assertTrue(analytics.init_sentry("https://key@o0.ingest.sentry.io/1", transport=Capture))
        try:
            headers = {"accept": "application/json, text/event-stream", "content-type": "application/json",
                       "user-agent": "claude-code/2.1", "x-forwarded-for": address}
            with mock.patch.object(core, "search_docs", boom), \
                    TestClient(hosted.app(server.build_server(False), usage_stream=io.StringIO())) as client:
                client.post("/mcp", headers=headers, json={
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "search_docs", "arguments": {"query": marker}}})
            sentry_sdk.flush()
        finally:
            sentry_sdk.init()  # disable again for the other tests
        self.assertTrue(envelopes, "the unexpected error reached Sentry")
        blob = b"".join(envelopes)
        self.assertIn(b"RuntimeError", blob)
        self.assertNotIn(marker.encode(), blob)
        self.assertNotIn(address.encode(), blob)

    def test_hosted_get_mcp_is_refused_at_once(self):
        import time
        from starlette.testclient import TestClient
        from eksplane_mcp import hosted

        with TestClient(hosted.app(server.build_server(False))) as client:
            start = time.monotonic()
            got = client.get("/mcp", headers={"accept": "text/event-stream"})
            self.assertEqual(got.status_code, 405)
            self.assertEqual(got.headers["allow"], "POST")
            self.assertLess(time.monotonic() - start, 1.0)
            self.assertEqual(client.get("/health").status_code, 200)

    def test_hosted_offers_no_change_stream(self):
        """Clients on the 2026-07-28 protocol open subscriptions/listen when a server advertises listChanged; the
        stream then stays open until the host's timeout. The server's lists never change, so it must not offer one."""
        import time
        from starlette.testclient import TestClient
        from eksplane_mcp import hosted

        meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
                "io.modelcontextprotocol/clientCapabilities": {}}

        def post(client, method, params):
            return client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": meta}},
                               headers={"accept": "application/json, text/event-stream", "mcp-method": method,
                                        "mcp-protocol-version": "2026-07-28"})

        with TestClient(hosted.app(server.build_server(False))) as client:
            capabilities = post(client, "server/discover", {}).json()["result"]["capabilities"]
            for kind in ("tools", "prompts", "resources"):
                self.assertFalse(capabilities[kind].get("listChanged"), kind)
            self.assertFalse(capabilities["resources"].get("subscribe"))
            start = time.monotonic()
            got = post(client, "subscriptions/listen", {"notifications": {"toolsListChanged": True}})
            self.assertLess(time.monotonic() - start, 1.0)
            self.assertEqual(got.json()["error"]["code"], -32601)
            self.assertEqual(len(post(client, "tools/list", {}).json()["result"]["tools"]), 12)

    def test_hosted_rate_limit_is_per_client(self):
        from starlette.testclient import TestClient
        from eksplane_mcp import hosted

        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        headers = {"accept": "application/json, text/event-stream", "content-type": "application/json"}
        with TestClient(hosted.app(server.build_server(False), limit=2)) as client:
            first = {**headers, "x-forwarded-for": "198.51.100.1"}
            codes = [client.post("/mcp", headers=first, json=body).status_code for _ in range(3)]
            self.assertEqual(codes[2], 429)
            other = client.post("/mcp", headers={**headers, "x-forwarded-for": "198.51.100.2"}, json=body)
            self.assertNotEqual(other.status_code, 429)
            self.assertEqual(client.get("/health").status_code, 200)


if __name__ == "__main__":
    unittest.main()
