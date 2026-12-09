"""Build the Eksplane contract data bundled with the MCP server.

Reads the repository's Terraform roots, chart schema and docs and writes
src/eksplane_mcp/data/{contracts,docs}.json, then copies the package into the plugin
(plugins/eksplane-local/lib). Run from anywhere:

    python mcp-server/scripts/build_data.py [--check]

--check exits non-zero when the bundled data is out of date.
"""

import json
import re
import sys
from pathlib import Path

import hcl2
from hcl2.utils import SerializationOptions

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "mcp-server/src/eksplane_mcp/data"
OPTIONS = SerializationOptions(with_comments=False, strip_string_quotes=True)

CLUSTER_ORDER = ["network", "security", "eks", "storage", "eks_addons"]
ENVIRONMENT_ORDER = ["app_deploy", "aws_deploy", "eventbridge", "storage"]
SUMMARIES = {
    "clusters/network": "VPC across two zones with private and public subnets, NAT gateways, Client VPN with its certificates, the bastion host and its DNS record, and optional VPC peering.",
    "clusters/security": "IAM roles, policies and instance profile for the cluster and bastion, the bastion key pair and cluster security groups.",
    "clusters/eks": "EKS control plane, managed node group in the private subnets and the cluster OIDC provider.",
    "clusters/storage": "Shared EFS file system, its mount targets and the efs-sc storage class.",
    "clusters/eks_addons": "Helm-installed cluster controllers, including the AWS Load Balancer Controller and Fluent Bit logging to CloudWatch, with their IAM roles.",
    "environments/app_deploy": "Environment namespace, application ConfigMaps and Secrets, and paired CodeBuild image/release projects.",
    "environments/aws_deploy": "Optional ElastiCache Redis replication groups and their SSM endpoint parameters.",
    "environments/eventbridge": "Optional EventBridge bus, rules, log targets and schema discovery.",
    "environments/storage": "Optional persistent volumes and claims on the shared EFS storage.",
}
DOCS = ["README.md", "docs/getting-started.md", "docs/application-boundary.md",
        "docs/configuration-contracts.md", "docs/platform-capabilities.md",
        "aws/terraform/README.md", "deployment/README.md", "deployment/charts/workload/README.md",
        "tests/integration/README.md", "docs/upgrading.md", "docs/try-it.md", "docs/what-is-proven.md"]


def strip_interpolation(value):
    if isinstance(value, str) and value.startswith("${") and value.endswith("}"):
        return value[2:-1]
    return value


def clean(value):
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items() if k != "__is_block__"}
    if isinstance(value, list):
        return [clean(v) for v in value]
    return strip_interpolation(value)


def load_variables(root):
    variables = {}
    for path in sorted(root.glob("*.tf")):
        for block in hcl2.loads(path.read_text(), serialization_options=OPTIONS).get("variable", []):
            for name, body in block.items():
                body = clean(body)
                variables[name] = {
                    "description": body.get("description", ""),
                    "type": body.get("type", "any"),
                    "required": "default" not in body,
                    **({"default": body["default"]} if "default" in body else {}),
                    **({"sensitive": True} if body.get("sensitive") else {}),
                    "validations": [{"condition": v.get("condition", ""), "error_message": v.get("error_message", "")}
                                    for v in body.get("validation", [])],
                }
    return dict(sorted(variables.items()))


def components():
    result = {}
    for scope, order in (("clusters", CLUSTER_ORDER), ("environments", ENVIRONMENT_ORDER)):
        for position, name in enumerate(order, 1):
            key = f"{scope}/{name}"
            root = ROOT / "aws/terraform" / key
            if scope == "clusters":
                config = f"aws/terraform/{key}/config/<class>/<region>/<class>-<region>.tfvars"
                state_key = f"<state_key_prefix>clusters/<class>/{name}/terraform.tfstate"
            else:
                config = f"aws/terraform/{key}/config/<class>/<environment>/<region>/<class>-<environment>-<region>.tfvars"
                state_key = f"<state_key_prefix>environments/{name}/<class>/<environment>/terraform.tfstate"
            examples = sorted(str(p.relative_to(ROOT)) for p in root.glob("config/**/*.tfvars.example"))
            result[key] = {
                "scope": "cluster" if scope == "clusters" else "environment",
                "apply_position": position,
                "summary": SUMMARIES[key],
                "config_path": config,
                "backend_path": config.replace(".tfvars", "-backend.hcl"),
                "state_key": state_key,
                "examples": examples,
                "variables": load_variables(root),
            }
    return result


def sections(path):
    text = (ROOT / path).read_text()
    found, heading, lines = [], path, []
    for line in text.splitlines():
        match = re.match(r"^(#{1,4})\s+(.*)", line)
        if match:
            if "".join(lines).strip():
                found.append({"file": path, "heading": heading, "text": "\n".join(lines).strip()})
            heading, lines = match[2].strip(), []
        else:
            lines.append(line)
    if "".join(lines).strip():
        found.append({"file": path, "heading": heading, "text": "\n".join(lines).strip()})
    return found


def build():
    version = re.search(r'^version = "([^"]+)"', (ROOT / "mcp-server/pyproject.toml").read_text(), re.M)[1]
    contracts = {
        "version": version,
        "repository": "https://github.com/khalidsaidi/eksplane",
        "requirements": {"terraform": ">= 1.7", "helm": ">= 3.12", "tools": ["aws", "kubectl", "jq"]},
        "identifiers": {
            "region": r"^[a-z][a-z0-9-]*[0-9]$",
            "cluster_class": r"^[A-Za-z0-9][A-Za-z0-9_-]*$",
            "environment": r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$",
        },
        "script_supplied_inputs": {"cluster": ["aws_region", "cluster_environment"],
                                   "environment": ["aws_region", "cluster_environment", "environment"]},
        "auto_bindings": ["EKS_CLUSTER_NAME", "EKS_KUBECTL_ROLE_ARN", "CLUSTER_REGION", "ARTIFACT_REGION",
                          "ECR_REGISTRY", "NAMESPACE", "ENVIRONMENT"],
        "components": components(),
        "chart_values_schema": json.loads((ROOT / "deployment/charts/workload/values.schema.json").read_text()),
    }
    docs = [section for path in DOCS for section in sections(path)]
    return {"contracts.json": contracts, "docs.json": docs, "proof.json": proof(), "examples.json": examples()}


def tested():
    """The versions the full run installs and exercises, read from the files that pin them."""
    def found(path, pattern):
        return re.search(pattern, (ROOT / path).read_text(), re.M)[1]

    lock = (ROOT / "aws/terraform/clusters/eks_addons/.terraform.lock.hcl").read_text()
    addons = {}
    for path in sorted((ROOT / "aws/terraform/clusters/eks_addons").glob("*.tf")):
        for block in re.split(r'(?m)^resource "helm_release"', path.read_text())[1:]:
            chart, version = re.search(r'(?m)^\s*chart\s*=\s*"([^"]+)"', block), re.search(r'(?m)^\s*version\s*=\s*"([^"]+)"', block)
            if chart and version:
                addons[chart[1]] = version[1]
    dockerfile = "tests/integration/Dockerfile"
    return {
        "kubernetes": found("tests/integration/lab.py", r"kindest/node:v([0-9.]+)@"),
        "eks_version_in_examples": found("aws/terraform/clusters/eks/tests/contracts.tftest.hcl", r'eks_version\s*=\s*"([^"]+)"'),
        "terraform_providers": {name: re.search(rf'hashicorp/{name}" {{\n\s*version\s*=\s*"([^"]+)"', lock)[1]
                                for name in ("aws", "helm", "kubernetes")},
        "add_on_charts": addons,
        "tools": {name: found(dockerfile, rf"^ARG {arg}_VERSION=(\S+)") for name, arg in
                  (("terraform", "TERRAFORM"), ("helm", "HELM"), ("kubectl", "KUBECTL"), ("aws_cli", "AWSCLI"),
                   ("kind", "KIND"), ("aws_emulator", "EMULATOR"))},
    }


def proof():
    catalogue = json.loads((ROOT / "tests/integration/proven.json").read_text())
    return {
        "tested": tested(),
        "stood_in": catalogue["stood_in"],
        "behaviours": [{"area": item["area"], "proves": item["proves"]} for item in catalogue["behaviours"]],
    }


EXAMPLES = {
    "workload chart values": "deployment/examples/workload.values.yaml.example",
    "stateful workload values": "deployment/examples/stateful.values.yaml.example",
    "build and release projects": "deployment/examples/build-project.tfvars.example",
    "application config and secrets": "deployment/examples/application-config.tfvars.example",
    "event rule": "deployment/examples/event-rule.tfvars.example",
    "event observability": "deployment/examples/event-observability.tfvars.example",
    "logging": "deployment/examples/logging.tfvars.example",
    "storage volumes": "deployment/examples/storage.tfvars.example",
}


def examples():
    """Starting files a user can copy: one per component (non-prod, us-west-2, dev) and the application examples."""
    result = {}
    for scope, order in (("clusters", CLUSTER_ORDER), ("environments", ENVIRONMENT_ORDER)):
        for name in order:
            folder = "non-prod/us-west-2" if scope == "clusters" else "non-prod/dev/us-west-2"
            stem = "non-prod-us-west-2" if scope == "clusters" else "non-prod-dev-us-west-2"
            base = f"aws/terraform/{scope}/{name}/config/{folder}/{stem}"
            result[f"{scope}/{name}"] = {"file": base + ".tfvars.example", "content": (ROOT / (base + ".tfvars.example")).read_text(),
                                         "backend_file": base + "-backend.hcl.example",
                                         "backend_content": (ROOT / (base + "-backend.hcl.example")).read_text()}
    for name, path in EXAMPLES.items():
        result[name] = {"file": path, "content": (ROOT / path).read_text()}
    return result


def generated_pages(data):
    """Pages whose marked blocks are written from the same data the server bundles."""
    tested = data["tested"]
    versions = "\n".join([
        "| What | Version |", "| --- | --- |",
        f"| Kubernetes | {tested['kubernetes']} (examples set `eks_version = \"{tested['eks_version_in_examples']}\"`) |",
        "| Terraform providers | " + ", ".join(f"{name} {version}" for name, version in sorted(tested["terraform_providers"].items())) + " |",
        "| Add-on charts | " + ", ".join(f"{name} {version}" for name, version in sorted(tested["add_on_charts"].items())) + " |",
        "| Tools | " + ", ".join(f"{name.replace('_', ' ')} {version}" for name, version in sorted(tested["tools"].items())) + " |"])
    lines, area = [], None
    for item in data["behaviours"]:
        if item["area"] != area:
            area = item["area"]
            lines += ["", f"**{area}**", ""]
        lines.append(f"- {item['proves']}")
    import html
    cards, area = [], None
    for item in data["behaviours"]:
        if item["area"] != area:
            if area is not None:
                cards.append("    </ul>")
            area = item["area"]
            cards += [f"    <h3>{html.escape(area)}</h3>", "    <ul>"]
        cards.append(f"      <li>{html.escape(item['proves'])}</li>")
    cards.append("    </ul>")
    blocks = {"versions": versions, "proven": "\n".join(lines).strip(), "proven-html": "\n".join(cards)}
    pages = {}
    for path, names in (("docs/what-is-proven.md", ("versions", "proven")), ("hosting/public/proof/index.html", ("proven-html",))):
        text = (ROOT / path).read_text()
        for name in names:
            body = blocks[name]
            text, count = re.subn(rf"(<!-- generated:{name}:start -->\n).*?(<!-- generated:{name}:end -->)",
                                  lambda m: m[1] + body + "\n" + m[2], text, flags=re.S)
            if count != 1:
                sys.exit(f"{path}: expected one generated:{name} block")
        pages[path] = text
    return pages


def main():
    check = "--check" in sys.argv
    stale = []
    proven = proof()
    if check and (DATA / "proof.json").is_file():
        # Tested versions follow the pins that dependency updates move. Those updates must not fail
        # this check; the refresh-data workflow rewrites the versions on main after they merge.
        proven["tested"] = json.loads((DATA / "proof.json").read_text())["tested"]
    for path, text in generated_pages(proven).items():
        if (ROOT / path).read_text() != text:
            if check:
                stale.append(path)
            else:
                (ROOT / path).write_text(text)
    built = build()  # after the pages: the bundled docs include them
    built["proof.json"] = proven
    for name, value in built.items():
        text = json.dumps(value, indent=1, sort_keys=True) + "\n"
        path = DATA / name
        if check:
            if not path.is_file() or path.read_text() != text:
                stale.append(name)
        else:
            path.write_text(text)
    if not check:
        import shutil
        bundled = ROOT / "plugins/eksplane-local/lib/eksplane_mcp"
        shutil.rmtree(bundled, ignore_errors=True)
        shutil.copytree(DATA.parent, bundled, ignore=shutil.ignore_patterns("__pycache__"))
    if stale:
        sys.exit(f"Bundled data is out of date: {', '.join(stale)}. Run python mcp-server/scripts/build_data.py")


if __name__ == "__main__":
    main()
