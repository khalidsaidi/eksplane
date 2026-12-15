"""Agent plugin checks: manifests agree, and the guard hook blocks what it should.

Run: python3 -m unittest discover -s tests -v
"""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/eksplane"
LOCAL = ROOT / "plugins/eksplane-local"
GUARD = LOCAL / "hooks/guard.mjs"


def guard(tool, value, cwd=ROOT):
    field = "command" if tool == "Bash" else "file_path"
    event = {"tool_name": tool, "tool_input": {field: value}, "cwd": str(cwd)}
    run = subprocess.run(["node", str(GUARD)], input=json.dumps(event), capture_output=True, text=True, timeout=10)
    if run.returncode != 0:
        raise AssertionError(run.stderr)
    if not run.stdout.strip():
        return None
    output = json.loads(run.stdout)["hookSpecificOutput"]
    assert output["permissionDecision"] == "deny"
    return output["permissionDecisionReason"]


class Manifests(unittest.TestCase):
    def test_versions_and_servers(self):
        version = re.search(r'^version = "([^"]+)"', (ROOT / "mcp-server/pyproject.toml").read_text(), re.M)[1]
        for plugin in (PLUGIN, LOCAL):
            for manifest in (plugin / ".claude-plugin/plugin.json", plugin / ".codex-plugin/plugin.json"):
                self.assertEqual(json.loads(manifest.read_text())["version"], version, manifest)
            self.assertTrue((plugin / ".claude-plugin/icon.png").is_file())
        hosted = json.loads((PLUGIN / ".mcp.json").read_text())["mcpServers"]["eksplane"]
        self.assertEqual(hosted, {"type": "http", "url": "https://eksplane.xyz/mcp?via=claude-plugin"})
        manifest = json.loads((PLUGIN / ".codex-plugin/plugin.json").read_text())
        codex_hosted = json.loads((PLUGIN / manifest["mcpServers"]).read_text())["mcpServers"]["eksplane"]
        self.assertEqual(codex_hosted["url"], "https://eksplane.xyz/mcp?via=codex-plugin")
        self.assertFalse(any((PLUGIN / name).exists() for name in ("hooks", "lib", "server.py", "uv.lock")),
                         "the directory plugin ships no local code")
        local = json.loads((LOCAL / ".mcp.json").read_text())["mcpServers"]["eksplane-local"]
        self.assertEqual(local["command"], "uv")
        self.assertIn("--frozen", local["args"])
        self.assertEqual(local["args"][-1], "${CLAUDE_PLUGIN_ROOT}/server.py")
        self.assertTrue((LOCAL / "uv.lock").is_file())
        codex = json.loads((LOCAL / "codex.mcp.json").read_text())["mcpServers"]["eksplane-local"]["args"]
        self.assertIn(f"git+https://github.com/khalidsaidi/eksplane@v{version}#subdirectory=mcp-server", codex)
        self.assertIn(f"--branch v{version} ", (ROOT / "docs/getting-started.md").read_text())
        self.assertEqual(json.loads((ROOT / "server.json").read_text())["version"], version)

    def test_bundled_server_matches_the_source(self):
        source = ROOT / "mcp-server/src/eksplane_mcp"
        bundled = LOCAL / "lib/eksplane_mcp"
        files = sorted(p.relative_to(source) for p in source.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
        self.assertEqual(files, sorted(p.relative_to(bundled) for p in bundled.rglob("*")
                                       if p.is_file() and "__pycache__" not in p.parts))
        for name in files:
            self.assertEqual((source / name).read_bytes(), (bundled / name).read_bytes(),
                             f"{name}: run python mcp-server/scripts/build_data.py to sync the plugin copy")

    def test_skills_have_frontmatter(self):
        skills = sorted(p.parent.name for p in (PLUGIN / "skills").glob("*/SKILL.md"))
        self.assertEqual(skills, ["add-environment", "deploy", "onboard-app", "review-plan", "setup", "try-it"])
        for name in skills:
            text = (PLUGIN / "skills" / name / "SKILL.md").read_text()
            self.assertRegex(text, rf"^---\nname: {name}\ndescription: .+\n---\n")

    def test_marketplaces_point_at_the_plugin(self):
        claude = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
        codex = json.loads((ROOT / ".agents/plugins/marketplace.json").read_text())
        self.assertEqual([p["source"] for p in claude["plugins"]], ["./plugins/eksplane", "./plugins/eksplane-local"])
        self.assertEqual([p["source"]["path"] for p in codex["plugins"]], ["./plugins/eksplane", "./plugins/eksplane-local"])


class Guard(unittest.TestCase):
    blocked = [
        "terraform apply -var-file=config/non-prod/us-east-1/non-prod-us-east-1.tfvars",
        "cd aws/terraform/clusters/eks && terraform apply -auto-approve",
        "terraform -chdir=aws/terraform/clusters/eks destroy",
        "terraform state rm aws_eks_cluster.main",
        "terraform state pull",
        "terraform import aws_vpc.main vpc-123",
        "terraform force-unlock 1234",
        "terraform init -migrate-state -backend-config=x.hcl",
        "terraform workspace delete old",
        "bash aws/terraform/deploy_cluster.sh --cluster-env prod --region us-east-1 --execute",
        "bash aws/terraform/deploy_environment.sh --cluster-env=prod --region us-east-1 --environments prod --start-codebuilds",
        "script -qc 'bash aws/terraform/deploy_network.sh --cluster-env non-prod --region us-east-1' /dev/null",
        "bash aws/terraform/scripts/secret_creator.sh name value",
        "deployment/tools/artifacts.sh delete 1.2.3",
        "cat aws/terraform/clusters/network/vpn_client_info.txt",
        "head -5 ~/.ssh/operator.pem",
        "cat ~/.ssh/id_rsa",
        "cp /home/someone/.ssh/id_ed25519 /tmp/k",
        "cat ~/.aws/credentials",
        "bash tests/integration/run.sh shell -- true; terraform apply",
    ]
    allowed = [
        "terraform plan -out=apply.plan -var-file=config/prod/us-east-1/prod-us-east-1.tfvars",
        "terraform show -json tfplan > tfplan.json",
        "terraform validate && terraform fmt -check",
        "bash aws/terraform/deploy_cluster.sh --cluster-env prod --region us-east-1",
        "bash aws/terraform/deploy_environment.sh --cluster-env non-prod --region us-east-1 --environments dev --execute",
        "bash aws/terraform/validate_terraform.sh",
        "git status",
        "ls aws/terraform/clusters/network",
        "cat ~/.ssh/id_rsa.pub",
        "bash tests/integration/run.sh practice ~/code/myapp",
        "bash tests/integration/run.sh shell -- bash aws/terraform/scripts/secret_creator.sh name file",
        "bash tests/integration/run.sh shell -- bash aws/terraform/deploy_environment.sh --cluster-env non-prod --region us-west-2 --environments dev --execute --auto-approve",
    ]

    def test_blocks_infrastructure_changes_outside_the_scripts(self):
        for command in self.blocked:
            with self.subTest(command=command):
                self.assertIsNotNone(guard("Bash", command), command)

    def test_allows_previews_plans_and_nonproduction_runs(self):
        for command in self.allowed:
            with self.subTest(command=command):
                self.assertIsNone(guard("Bash", command))

    def test_reading_keys_is_blocked(self):
        self.assertIsNotNone(guard("Read", str(ROOT / "aws/terraform/clusters/network/client.ovpn")))
        self.assertIsNotNone(guard("Read", "/home/someone/.ssh/id_ed25519"))
        self.assertIsNotNone(guard("Read", "/home/someone/.aws/credentials"))
        self.assertIsNone(guard("Read", "/home/someone/.ssh/id_ed25519.pub"))
        self.assertIsNone(guard("Read", str(ROOT / "README.md")))

    def test_only_active_inside_an_eksplane_checkout(self):
        with tempfile.TemporaryDirectory() as other:
            self.assertIsNone(guard("Bash", "terraform apply", cwd=other))
        self.assertIsNotNone(guard("Bash", "terraform apply", cwd=ROOT / "aws/terraform/clusters/eks"))

    def test_bad_input_is_ignored(self):
        run = subprocess.run(["node", str(GUARD)], input="not json", capture_output=True, text=True)
        self.assertEqual((run.returncode, run.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
