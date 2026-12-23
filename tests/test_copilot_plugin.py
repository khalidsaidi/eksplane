"""Copilot plugin checks: the manifest is valid, the skills are well formed, and what they copy still matches the repository.

Run: python3 -m unittest discover -s tests -v
"""

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/eksplane-copilot"
SKILLS = ["gate-plan", "pin-release", "prepare-app-for-eksplane", "triage-failed-release"]
ALLOWED_FIELDS = {"$schema", "name", "version", "description", "author", "homepage", "repository", "license",
                  "keywords", "extensions"}
FORBIDDEN = ["CLAUDE_PLUGIN_ROOT", "eksplane-local", "eksplane.xyz/mcp"]
CORE = ROOT / "mcp-server/src/eksplane_mcp/core.py"
HELM = os.environ.get("HELM_BIN") or shutil.which("helm")


def script(path, *args, stdin=None):
    return subprocess.run([sys.executable, str(PLUGIN / "skills" / path), *map(str, args)], input=stdin,
                          capture_output=True, text=True, timeout=60)


def text_files():
    return [p for p in PLUGIN.rglob("*") if p.is_file() and "__pycache__" not in p.parts]


def core_literal(name):
    """A top-level literal assigned in core.py, read without importing its dependencies."""
    for node in ast.parse(CORE.read_text()).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == name:
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} is not assigned in {CORE}")


class Manifest(unittest.TestCase):
    def test_agent_plugins_manifest(self):
        manifest = json.loads((PLUGIN / "plugin.json").read_text())
        self.assertEqual(set(manifest) - ALLOWED_FIELDS, set(), "fields outside the Agent Plugins schema")
        self.assertEqual(manifest["$schema"], "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json")
        self.assertEqual(manifest["name"], "eksplane")
        self.assertRegex(manifest["version"], r"^\d+\.\d+\.\d+$")
        self.assertEqual(set(manifest["author"]) - {"name", "email", "url"}, set())
        self.assertEqual(manifest["homepage"], "https://eksplane.xyz")
        self.assertEqual(manifest["repository"], "https://github.com/khalidsaidi/eksplane")
        self.assertEqual(manifest["license"], "Apache-2.0")
        self.assertIn("Apache License", (ROOT / "LICENSE").read_text()[:200])
        keywords = manifest["keywords"]
        self.assertTrue(0 < len(keywords) <= 10 and all(re.fullmatch(r"[a-z0-9-]{1,30}", k) for k in keywords))

    def test_only_copilot_material(self):
        for name in ("mcp.json", ".mcp.json", ".claude-plugin", ".codex-plugin", "hooks", "server.py"):
            self.assertFalse((PLUGIN / name).exists(), f"{name} does not belong in the Copilot plugin")
        self.assertEqual(sorted(p.name for p in PLUGIN.iterdir() if p.name != "__pycache__"),
                         ["README.md", "plugin.json", "skills", "tests"])

    def test_versioned_on_its_own(self):
        self.assertNotIn("eksplane-copilot", (ROOT / "hosting/set_version.py").read_text())
        self.assertIn("hosting/set_version.py", (PLUGIN / "README.md").read_text())

    def test_no_dependency_on_other_plugins_or_the_hosted_server(self):
        for path in text_files():
            content = path.read_text(errors="replace")
            for word in FORBIDDEN:
                self.assertNotIn(word, content, f"{path.relative_to(ROOT)} mentions {word}")
        for name in SKILLS:
            for path in (PLUGIN / "skills" / name).rglob("*.md"):
                self.assertNotRegex(path.read_text(), r"\b(Claude|Codex|ChatGPT)\b", path)


class Skills(unittest.TestCase):
    def test_frontmatter_and_length(self):
        self.assertEqual(sorted(p.parent.name for p in (PLUGIN / "skills").glob("*/SKILL.md")), SKILLS)
        for name in SKILLS:
            text = (PLUGIN / "skills" / name / "SKILL.md").read_text()
            self.assertRegex(text, rf"^---\nname: {name}\ndescription: .+\n---\n")
            description = re.search(r"^description: (.+)$", text, re.M)[1]
            self.assertIn("Use when", description, f"{name}: the description states when to use the skill")
            self.assertLessEqual(len(description), 1024)
            self.assertLessEqual(len(text.splitlines()), 150, f"{name}: move detail into references/")
            for heading in ("## Procedure", "## Done means", "## Never"):
                self.assertIn(heading, text, f"{name} lacks {heading}")
            self.assertRegex(text, r"\| Symptom \| Cause \| Fix \|", f"{name} lacks a failures table")
            self.assertIn("Do not use it", text, f"{name} says when not to use it")

    def test_links_stay_inside_the_skill(self):
        for name in SKILLS:
            skill = PLUGIN / "skills" / name
            for path in skill.rglob("*.md"):
                for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", path.read_text()):
                    if re.match(r"https?://", target):
                        continue
                    resolved = (path.parent / target).resolve()
                    self.assertTrue(resolved.is_file(), f"{path.relative_to(ROOT)} links to missing {target}")
                    self.assertIn(skill.resolve(), resolved.parents, f"{target} leaves the skill directory")

    def test_repository_paths_named_in_the_skills_exist(self):
        prefixes = ("deployment/", "aws/terraform/", "docs/", "tests/integration/", "mcp-server/", "hosting/")
        for path in [p for p in text_files() if p.suffix in (".md", ".json", ".py") and "tests" not in
                     p.relative_to(PLUGIN).parts[:1]]:
            for cited in re.findall(r"[`\"(]((?:%s)[A-Za-z0-9_./-]+)" % "|".join(map(re.escape, prefixes)), path.read_text()):
                if "<" in cited or "/config/" in cited:
                    continue
                self.assertTrue((ROOT / cited.rstrip("./")).exists(), f"{path.relative_to(ROOT)} cites missing {cited}")

    def test_commands_are_the_ones_the_repository_uses(self):
        prepare = (PLUGIN / "skills/prepare-app-for-eksplane/SKILL.md").read_text()
        recipe = (ROOT / "deployment/buildspecs/deploy-helm.yml").read_text()
        for flag in ('--set-literal "image.repository=$', '--set-literal "image.tag=$', "--namespace=", "--values="):
            self.assertIn(flag, recipe)
            self.assertIn(flag.replace("$", ""), prepare.replace("$", ""), flag)
        self.assertIn('docker build --file "${DOCKERFILE:-Dockerfile}" --tag "$IMAGE_REPOSITORY:$IMAGE_TAG" '
                      '"${BUILD_CONTEXT:-.}"', (ROOT / "deployment/buildspecs/build-image.yml").read_text())
        self.assertIn("docker build --file Dockerfile --tag", prepare)
        try_it = (ROOT / "docs/try-it.md").read_text()
        for command in ("bash tests/integration/run.sh practice", "eksplane-lab onboard", "eksplane-lab open dev service/",
                        "bash tests/integration/run.sh stop"):
            self.assertIn(command, try_it)
            self.assertIn(command, prepare)
        guide = (ROOT / "docs/getting-started.md").read_text()
        triage = (PLUGIN / "skills/triage-failed-release/SKILL.md").read_text()
        for guide_line, skill_line in (
                ("helm status example --namespace dev", "helm status <release> --namespace <environment>"),
                ("kubectl -n dev get deployments,pods,services", "kubectl -n <environment> get deployments,pods,services"),
                ("kubectl -n dev logs -l app.kubernetes.io/instance=example --tail=100",
                 "kubectl -n <environment> logs -l app.kubernetes.io/instance=<release> --tail=100"),
                ("kubectl -n dev port-forward service/example 8080:80",
                 "kubectl -n <environment> port-forward service/<release> 8080:80")):
            self.assertIn(guide_line, guide)
            self.assertIn(skill_line, triage)
        script_text = (ROOT / "aws/terraform/deploy_environment.sh").read_text()
        refusal = ("Production changes require an operator at a terminal. Run this command yourself in an "
                   "interactive shell.")
        self.assertIn(refusal, script_text.splitlines()[447], "the refusal is cited as line 448")
        self.assertIn(refusal, triage)
        self.assertIn("(line 448)", triage)
        for option in ("--start-codebuilds", "--execute", "--component", "--environments", "--cluster-env", "--region"):
            self.assertIn(option, script_text)
        self.assertIn('cmd="$cmd -auto-approve"', script_text)
        self.assertIn("apply-prod", script_text)
        redis = (ROOT / "aws/terraform/environments/aws_deploy/redis.tf").read_text()
        self.assertEqual(redis.count("lifecycle { prevent_destroy = true }"), 2)
        self.assertNotIn("create_before_destroy", (ROOT / "aws/terraform/clusters/eks/main.tf").read_text())
        for ignored in ("tfplan", "tfplan.json"):
            self.assertIn(ignored, (ROOT / ".gitignore").read_text().splitlines())


class Copies(unittest.TestCase):
    """Facts the plugin repeats from the repository must still be what the repository says."""

    def test_stateful_table(self):
        source = core_literal("STATEFUL")
        bundled = PLUGIN / "skills/gate-plan/scripts/classify_plan.py"
        tree = next(n for n in ast.parse(bundled.read_text()).body
                    if isinstance(n, ast.Assign) and n.targets[0].id == "STATEFUL")
        self.assertEqual(ast.literal_eval(tree.value), source)
        reference = (PLUGIN / "skills/gate-plan/references/stateful-resources.md").read_text()
        for rtype, impact in source.items():
            self.assertIn(f"`{rtype}`", reference)
            self.assertIn(impact, reference)

    def test_auto_bindings_and_messages(self):
        contracts = json.loads((ROOT / "mcp-server/src/eksplane_mcp/data/contracts.json").read_text())
        checker = (PLUGIN / "skills/pin-release/scripts/check_release_pins.py").read_text()
        tree = next(n for n in ast.parse(checker).body
                    if isinstance(n, ast.Assign) and n.targets[0].id == "AUTO_BINDINGS")
        self.assertEqual(ast.literal_eval(tree.value), contracts["auto_bindings"])
        core = CORE.read_text()
        for fragment in ('assigned more than once (lines {', "merge the values into one assignment",
                         "= AUTO is not resolved; AUTO ", "IMAGE_REPOSITORY must be a private ECR URI ",
                         "(<account>.dkr.ecr.<region>.amazonaws.com/<name>)",
                         "but this environment is in {region}", "build-image needs privileged_mode = true to run Docker",
                         "use different {label}; the release deploys the ", "image the build pushed, so they must match",
                         r'ECR_HOST = re.compile(r"^(\d{12})\.dkr\.ecr\.([a-z0-9-]+)\.amazonaws\.com(\.cn)?/")'):
            self.assertIn(fragment, core)
            self.assertIn(fragment, checker)
        example = (ROOT / "deployment/examples/build-project.tfvars.example").read_text()
        block = (PLUGIN / "skills/pin-release/references/release-block.md").read_text()
        for name in re.findall(r'name = "([A-Z_]+)"', example):
            self.assertIn(f'name = "{name}"', block)
        for line in ('buildspec_template        = "build-image"', 'buildspec_template        = "deploy-helm"',
                     "privileged_mode           = true"):
            self.assertIn(line, example)
            self.assertIn(line, block)

    @unittest.skipUnless(all(__import__("importlib").util.find_spec(m) for m in ("hcl2", "jsonschema", "yaml")),
                         "the original checker needs python-hcl2, jsonschema and pyyaml")
    def test_release_pin_checker_agrees_with_the_original(self):
        sys.path.insert(0, str(ROOT / "mcp-server/src"))
        try:
            from eksplane_mcp import core
        finally:
            sys.path.pop(0)

        def relevant(items):
            return sorted((i["input"], i["issue"]) for i in items
                          if (str(i["input"]).startswith("codebuild_projects") or "assigned more than once" in i["issue"])
                          and "is not a full 40-character" not in i["issue"])

        fixtures = sorted((PLUGIN / "tests/fixtures/pins").glob("*.tfvars.example"))
        fixtures.append(ROOT / "deployment/examples/build-project.tfvars.example")
        compared = 0
        for path in fixtures:
            if path.name == "not-literal.tfvars.example":
                continue
            with self.subTest(fixture=path.name):
                original = core.check_tfvars("environments/app_deploy", path.read_text(), region="us-west-2")
                mine = json.loads(script("pin-release/scripts/check_release_pins.py", path, "--region", "us-west-2",
                                         "--json").stdout)
                self.assertEqual(relevant(mine["errors"]), relevant(original["errors"]))
                self.assertEqual(relevant(mine["warnings"]), relevant(original["warnings"]))
                compared += 1
        self.assertGreaterEqual(compared, 10)

    def test_failure_messages_are_quoted_from_their_files(self):
        table = json.loads((PLUGIN / "skills/triage-failed-release/scripts/signatures.json").read_text())
        reference = (PLUGIN / "skills/triage-failed-release/references/decision-table.md").read_text()
        self.assertGreaterEqual(len(table["signatures"]), 25)
        for item in table["signatures"]:
            with self.subTest(signature=item["id"]):
                source = (ROOT / item["source"]).read_text()
                self.assertIn(item["quote"], source, f"{item['source']} no longer prints this")
                self.assertIn(item["quote"].rstrip(".:"), reference)
                example = re.sub(r"\\(.)", r"\1", item["match"].split("|")[0])
                example = example.replace("[A-Z_]+", "ARTIFACT_DOMAIN").replace(r"S+", "dev-image")
                self.assertRegex(example, item["match"])
        for source in ("deployment/buildspecs/build-image.yml", "deployment/buildspecs/deploy-helm.yml"):
            guards = re.findall(r':\?([^}"]+)\}|echo "([^"]+)" >&2', (ROOT / source).read_text())
            for message in (a or b for a, b in guards):
                literal = re.split(r"\$\{?[A-Za-z_!]+\}?", message)[-1].strip() or message.split("$")[0].strip()
                self.assertTrue(any(literal in item["quote"] or item["quote"] in message for item in table["signatures"]
                                    if item["source"] == source), f"{source}: no signature for {message!r}")

    def test_chart_facts(self):
        schema = json.loads((ROOT / "deployment/charts/workload/values.schema.json").read_text())
        reference = (PLUGIN / "skills/prepare-app-for-eksplane/references/workload-values.md").read_text()
        booleans = []

        def walk(node, prefix):
            for key, spec in (node.get("properties") or {}).items():
                path = f"{prefix}{key}"
                if spec.get("type") == "object":
                    walk(spec, path + ".")
                    continue
                self.assertIn(f"`{path}`", reference, f"{path} is typed by the schema and missing from the reference")
                if spec.get("type") == "boolean":
                    booleans.append(path)
                for choice in spec.get("enum") or []:
                    self.assertIn(f"`{choice}`", reference)
        walk(schema, "")
        switches = re.search(r"## The seven boolean switches\n\n(.+)\n", reference)[1]
        self.assertEqual(sorted(re.findall(r"`([^`]+)`", switches)), sorted(booleans))
        self.assertEqual(len(booleans), 7)
        templates = "".join(p.read_text() for p in (ROOT / "deployment/charts/workload/templates").iterdir())
        for message in re.findall(r'(?:fail|required) "([^"]+)"', templates):
            self.assertIn(message, reference)
        self.assertNotIn("strategy:", templates.replace("updateStrategy:", ""))
        self.assertIn("Enable/create switches require YAML booleans",
                      (ROOT / "deployment/charts/workload/README.md").read_text())
        readme = (ROOT / "deployment/README.md").read_text()
        self.assertIn("must consume `image.repository` and `image.tag`", readme)
        self.assertIn("one replica and `maxUnavailable: 1` permits zero ready replicas", readme)


class Scripts(unittest.TestCase):
    def test_bundled_tests_pass_on_their_fixtures(self):
        run = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(PLUGIN / "tests")],
                             capture_output=True, text=True, timeout=300, cwd=ROOT)
        self.assertEqual(run.returncode, 0, run.stderr[-3000:])
        self.assertRegex(run.stderr, r"Ran \d\d+ tests")

    def test_scripts_use_only_the_standard_library(self):
        allowed = set(sys.stdlib_module_names) if hasattr(sys, "stdlib_module_names") else None
        for path in sorted((PLUGIN / "skills").glob("*/scripts/*.py")):
            source = path.read_text()
            imported = {(n.module or "").split(".")[0] if isinstance(n, ast.ImportFrom) else a.name.split(".")[0]
                        for n in ast.walk(ast.parse(source)) if isinstance(n, (ast.Import, ast.ImportFrom))
                        for a in (n.names if isinstance(n, ast.Import) else [n])}
            if allowed is not None:
                self.assertEqual(imported - allowed, set(), path.name)
            for network in ("socket", "urllib", "http", "requests", "subprocess"):
                self.assertNotIn(network, imported, f"{path.name} must not reach outside the file it is given")

    def test_each_script_on_one_fixture(self):
        fixtures = PLUGIN / "tests/fixtures"
        cases = [
            ("gate-plan/scripts/classify_plan.py", [fixtures / "plans/blocked-namespace.json"], 2, "verdict: blocked"),
            ("gate-plan/scripts/classify_plan.py", [fixtures / "plans/safe.json"], 0, "verdict: safe"),
            ("pin-release/scripts/check_release_pins.py", [fixtures / "pins/mismatch.tfvars.example"], 1, "FAILED"),
            ("pin-release/scripts/check_release_pins.py",
             [ROOT / "deployment/examples/build-project.tfvars.example", "--region", "us-east-1"], 0, "OK"),
            ("triage-failed-release/scripts/match_log.py", [fixtures / "logs/production-refused.log"], 0, "FIRST"),
            ("prepare-app-for-eksplane/scripts/check_render.py",
             [fixtures / "render/own-chart-zero-ready.yaml", "--image", "probe.invalid/app:probe-1"], 1, "FAILED"),
        ]
        for path, args, status, expected in cases:
            with self.subTest(script=path, args=[str(a) for a in args][-1]):
                run = script(path, *args)
                self.assertEqual(run.returncode, status, run.stdout + run.stderr)
                self.assertIn(expected, run.stdout)

    @unittest.skipUnless(HELM, "Helm is required to render the chart")
    def test_values_template_renders_with_the_release_flags(self):
        chart = ROOT / "deployment/charts/workload"
        template = (PLUGIN / "skills/prepare-app-for-eksplane/assets/deploy.values.yaml").read_text()
        flags = ["--set-literal", "image.repository=probe.invalid/app", "--set-literal", "image.tag=probe-1"]
        with tempfile.TemporaryDirectory() as work:
            values = Path(work) / "deploy.values.yaml"
            values.write_text(template.replace("REPLACE_WITH_PORT", "8080").replace("REPLACE_WITH_HEALTH_PATH", "/healthz"))
            lint = subprocess.run([HELM, "lint", str(chart), f"--values={values}", *flags], capture_output=True, text=True)
            self.assertEqual(lint.returncode, 0, lint.stdout + lint.stderr)
            render = subprocess.run([HELM, "template", "--namespace=dev", f"--values={values}", *flags, "--", "shop",
                                     str(chart)], capture_output=True, text=True)
            self.assertEqual(render.returncode, 0, render.stderr)
            check = script("prepare-app-for-eksplane/scripts/check_render.py", "-", "--image", "probe.invalid/app:probe-1",
                           "--port", "8080", "--strict", stdin=render.stdout)
            self.assertEqual(check.returncode, 0, check.stdout)
            values.write_text('containerPort: 8080\nservice:\n  enabled: "true"\n')
            quoted = subprocess.run([HELM, "template", "--namespace=dev", f"--values={values}", *flags, "--", "shop",
                                     str(chart)], capture_output=True, text=True)
            self.assertNotEqual(quoted.returncode, 0)
            # Helm reports the schema path in dotted or JSON Pointer notation.
            self.assertRegex(quoted.stderr, r"service(?:\.|/)enabled\b")
            unfilled = subprocess.run([HELM, "lint", str(chart),
                                       f"--values={PLUGIN / 'skills/prepare-app-for-eksplane/assets/deploy.values.yaml'}",
                                       *flags], capture_output=True, text=True)
            self.assertNotEqual(unfilled.returncode, 0, "the template must not pass before its placeholders are filled")


class Listing(unittest.TestCase):
    def test_root_readme_lists_the_plugin(self):
        readme = (ROOT / "README.md").read_text()
        self.assertIn("plugins/eksplane-copilot", readme)
        for name in SKILLS:
            self.assertIn(f"`{name}`", readme)


if __name__ == "__main__":
    unittest.main()
