"""Read-only Eksplane checks shared by the local and hosted MCP servers.

Nothing here touches AWS, Terraform state or the network.
"""

import json
import math
import re
from functools import lru_cache
from importlib import resources

import hcl2
import jsonschema
import yaml
from hcl2.utils import SerializationOptions

HCL_OPTIONS = SerializationOptions(with_comments=False, strip_string_quotes=True)
MAX_INPUT_BYTES = 5 * 1024 * 1024
PLACEHOLDERS = [
    (re.compile(r"REPLACE_WITH_[A-Z0-9_]+"), "placeholder left from the example"),
    (re.compile(r"\b111122223333\b"), "example AWS account ID"),
    (re.compile(r"\b192\.0\.2\.\d+(/\d+)?\b"), "documentation-only IP address"),
    (re.compile(r"\bami-0{17}\b"), "example AMI ID"),
    (re.compile(r"(^|[.@/])example\.(com|org)\b"), "example domain"),
]
ECR_HOST = re.compile(r"^(\d{12})\.dkr\.ecr\.([a-z0-9-]+)\.amazonaws\.com(\.cn)?/")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@lru_cache(maxsize=None)
def contracts():
    return json.loads(resources.files("eksplane_mcp").joinpath("data/contracts.json").read_text())


@lru_cache(maxsize=None)
def docs():
    return json.loads(resources.files("eksplane_mcp").joinpath("data/docs.json").read_text())


@lru_cache(maxsize=None)
def proof():
    return json.loads(resources.files("eksplane_mcp").joinpath("data/proof.json").read_text())


@lru_cache(maxsize=None)
def examples():
    return json.loads(resources.files("eksplane_mcp").joinpath("data/examples.json").read_text())


class InputError(ValueError):
    """The caller supplied something that cannot be checked."""


def _component(name):
    components = contracts()["components"]
    key = name.strip().strip("/")
    if key.startswith("aws/terraform/"):
        key = key[len("aws/terraform/"):]
    if key not in components:
        matches = [k for k in components if k.endswith("/" + key)]
        if len(matches) != 1:
            raise InputError(f"Unknown component {name!r}. Use one of: {', '.join(components)}"
                             + (" (storage exists at both cluster and environment scope)" if len(matches) > 1 else ""))
        key = matches[0]
    return key, components[key]


def _limit(text, label):
    if len(text.encode()) > MAX_INPUT_BYTES:
        raise InputError(f"{label} is larger than {MAX_INPUT_BYTES // (1024 * 1024)} MiB.")


# --- docs ---------------------------------------------------------------------------------------

STOPWORDS = set("""a an and are as at be by can do does for from get how i in into is it its me my of on or
should the this to use using what when where which who why will with you your eksplane""".split())


TRY_WORDS = {"try", "trial", "demo", "evaluate", "evaluating", "evaluation", "sandbox", "playground", "locally",
             "local", "laptop", "free", "test-drive", "preview", "poc", "prototype", "experiment", "practice", "emulator"}


def _terms(text):
    return [w for w in re.findall(r"[a-z0-9_.-]+", text.lower()) if len(w) > 1 and w not in STOPWORDS]


@lru_cache(maxsize=None)
def _doc_index():
    sections = docs()
    counted = [(_terms(s["heading"]), _terms(s["text"])) for s in sections]
    frequency = {}
    for heading, text in counted:
        for term in set(heading + text):
            frequency[term] = frequency.get(term, 0) + 1
    return sections, counted, frequency


def search_docs(query, limit=5):
    words = list(dict.fromkeys(_terms(query)))
    lowered = query.lower()
    trying = (any(word in TRY_WORDS for word in words) or "test drive" in lowered or "try it" in lowered
              or "without" in lowered and "account" in words)
    if trying:
        # Someone asking how to see it work before committing; the pages say "try" and "practice".
        words = list(dict.fromkeys(words + ["try", "practice"]))
    if not words:
        raise InputError("Give a few words to search for.")
    sections, counted, frequency = _doc_index()
    total = len(sections)
    average = sum(len(h) + len(t) for h, t in counted) / max(total, 1)
    scored = []
    for section, (heading, text) in zip(sections, counted):
        length = len(heading) + len(text)
        score = 0.0
        for word in words:
            idf = math.log(1 + (total - frequency.get(word, 0) + 0.5) / (frequency.get(word, 0) + 0.5))
            tf = text.count(word) + 3 * heading.count(word)
            if not tf:  # simple stems: "nodes" ~ "node", "configure" ~ "configuration"
                tf = 0.5 * sum(1 for t in heading + text if len(word) >= 5 and t.startswith(word[:5]))
            score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length / average)) if tf else 0
            if word in heading:  # a section named for the thing asked about outranks one that mentions it
                score += 0.5 * idf
        if score and trying and section["file"] == "docs/try-it.md":
            score *= 2  # the guide written for exactly this question
        if score:
            scored.append((score, section))
    scored.sort(key=lambda item: -item[0])
    # The bundled text is built from the main branch, which can be ahead of the last tag;
    # a tag link would then show different text, or 404 for a page added since.
    base = contracts()["repository"] + "/blob/main/"
    return {"query": query, "results": [
        {"file": s["file"], "heading": s["heading"], "url": base + s["file"],
         "text": s["text"] if len(s["text"]) <= 2500 else s["text"][:2500] + " …"}
        for _, s in scored[:max(1, min(limit, 10))]]}


def list_components():
    data = contracts()
    return {
        "version": data["version"],
        "apply_order": "Cluster components in apply_position order (network on a workstation, the rest on the "
                       "bastion), then environment components. Destroy in reverse, environments first.",
        "identifiers": data["identifiers"],
        "components": {key: {k: v for k, v in value.items() if k not in ("variables", "examples")}
                       | {"inputs": len(value["variables"])}
                       for key, value in sorted(data["components"].items(),
                                                key=lambda item: (item[1]["scope"] != "cluster",
                                                                  item[1]["apply_position"]))},
    }


def describe_inputs(component, names=None):
    key, spec = _component(component)
    variables = spec["variables"]
    if names:
        unknown = [n for n in names if n not in variables]
        if unknown:
            raise InputError(f"{key} has no input named {', '.join(unknown)}.")
        variables = {n: variables[n] for n in names}
    return {"component": key, "config_path": spec["config_path"], "backend_path": spec["backend_path"],
            "state_key": spec["state_key"], "inputs": variables}


# --- validation rules ported from the Terraform variable blocks ---------------------------------

def _str_list_len(n):
    return lambda v: isinstance(v, list) and len(v) == n


def _whole(minimum):
    return lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v >= minimum and v == int(v)


def _minor(v):
    return isinstance(v, str) and re.fullmatch(r"1\.[0-9]{2}", v) is not None


VALIDATIONS = {
    'can(regex("^1\\\\.[0-9]{2}$", var.eks_version))': _minor,
    'var.node_version == null ? true : can(regex("^1\\\\.[0-9]{2}$", var.node_version))': lambda v: v is None or _minor(v),
    'var.node_disk_size == null ? true : var.node_disk_size >= 20 && floor(var.node_disk_size) == var.node_disk_size':
        lambda v: v is None or _whole(20)(v),
    'var.node_group_desired_capacity >= 0 && floor(var.node_group_desired_capacity) == var.node_group_desired_capacity': _whole(0),
    'var.node_group_max_capacity >= 1 && floor(var.node_group_max_capacity) == var.node_group_max_capacity': _whole(1),
    'var.node_group_min_capacity >= 0 && floor(var.node_group_min_capacity) == var.node_group_min_capacity': _whole(0),
    'can(regex("^[a-z][a-z0-9-]*\\\\.[a-z0-9-]+$", var.node_instance_type))':
        lambda v: isinstance(v, str) and re.search(r"^[a-z][a-z0-9-]*\.[a-z0-9-]+$", v) is not None,
    'trimspace(var.ssh_key_name) != ""': lambda v: isinstance(v, str) and v.strip() != "",
    'contains(["On", "Off"], var.fluentbit_http_server)': lambda v: v in ("On", "Off"),
    'contains(["On", "Off"], var.fluentbit_read_from_head)': lambda v: v in ("On", "Off"),
    'var.fluentbit_persistence == null ? true : can(regex("^/[^[:space:]]+$", var.fluentbit_persistence.mount_path))':
        lambda v: v is None or (isinstance(v, dict) and isinstance(v.get("mount_path"), str)
                                and re.fullmatch(r"/\S+", v["mount_path"]) is not None),
    'length(var.availability_zones) == 2 && length(distinct(var.availability_zones)) == 2':
        lambda v: isinstance(v, list) and len(v) == 2 and len(set(map(str, v))) == 2,
    'can(regex("^[a-z][a-z0-9-]*[0-9]$", var.aws_region))':
        lambda v: isinstance(v, str) and re.search(r"^[a-z][a-z0-9-]*[0-9]$", v) is not None,
    'can(regex("^[A-Za-z0-9][A-Za-z0-9_-]*$", var.cluster_environment))':
        lambda v: isinstance(v, str) and re.search(r"^[A-Za-z0-9][A-Za-z0-9_-]*$", v) is not None,
    'can(regex("^(\\\\*\\\\.)?[A-Za-z0-9_][A-Za-z0-9_.-]*$", var.domain_name))':
        lambda v: isinstance(v, str) and re.search(r"^(\*\.)?[A-Za-z0-9_][A-Za-z0-9_.-]*$", v) is not None,
    'length(var.efs_creation_token) > 0 && length(var.efs_creation_token) <= 64 && !can(regex("[[:cntrl:]]", var.efs_creation_token))':
        lambda v: isinstance(v, str) and 0 < len(v) <= 64 and not CONTROL.search(v),
    'length(var.private_subnet_cidrs) == 2': _str_list_len(2),
    'length(var.public_subnet_cidrs) == 2': _str_list_len(2),
    'alltrue([for name in keys(var.vpn_users) : name != "" && !strcontains(name, "/") && !strcontains(name, "\\\\") && !can(regex("[[:cntrl:]]", name))])':
        lambda v: isinstance(v, dict) and all(n and "/" not in n and "\\" not in n and not CONTROL.search(n) for n in v),
    'alltrue([for project in var.codebuild_projects : project.buildspec_template == null ? true : contains(["build-image", "deploy-helm"], project.buildspec_template)])':
        lambda v: isinstance(v, dict) and all(
            not isinstance(p, dict) or p.get("buildspec_template") in (None, "build-image", "deploy-helm") for p in v.values()),
    'alltrue([for project in var.codebuild_projects : contains(["NO_ARTIFACTS", "S3"], project.artifacts.type) && (project.artifacts.type != "S3" || try(trimspace(project.artifacts.location) != "", false))])':
        lambda v: isinstance(v, dict) and all(_artifacts_ok(p) for p in v.values()),
    'alltrue([for route in var.log_targets : can(keys(jsondecode(route.event_pattern)))])':
        lambda v: _all_items(v, lambda r: isinstance(_json(r.get("event_pattern")), dict)),
    'alltrue([for rule in var.rules : rule.input == null || rule.input_transformer == null])':
        lambda v: _all_items(v, lambda r: r.get("input") is None or r.get("input_transformer") is None),
    'alltrue([for rule in var.rules : can(jsondecode(rule.event_pattern))])':
        lambda v: _all_items(v, lambda r: _json(r.get("event_pattern")) is not _INVALID),
    'alltrue([for volume in var.volumes : volume.pv_name == null || volume.volume_handle != null])':
        lambda v: _all_items(v, lambda r: r.get("pv_name") is None or r.get("volume_handle") is not None),
}
_INVALID = object()


def _json(value):
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return _INVALID


def _all_items(value, test):
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
    return all(test(item) for item in items if isinstance(item, dict))


def _artifacts_ok(project):
    if not isinstance(project, dict):
        return True
    artifacts = project.get("artifacts") or {}
    kind = artifacts.get("type", "NO_ARTIFACTS")
    if kind not in ("NO_ARTIFACTS", "S3"):
        return False
    return kind != "S3" or bool(str(artifacts.get("location") or "").strip())


# --- tfvars and backend checks ------------------------------------------------------------------

def _type_problem(type_expr, value):
    if value is None:  # null is valid for any Terraform type; required/nullable rules are Terraform's
        return None
    t = type_expr.replace(" ", "")
    if t == "string" and not isinstance(value, str):
        return "expected a string"
    if t == "number" and (isinstance(value, bool) or not isinstance(value, (int, float))):
        return "expected a number"
    if t == "bool" and not isinstance(value, bool):
        return "expected true or false"
    if re.match(r"^(list|set|tuple)\(", t) and not isinstance(value, list):
        return "expected a list"
    if re.match(r"^(map|object)\(", t) and not isinstance(value, dict):
        return "expected a map/object"
    return None


def _placeholders(value, path, found):
    if isinstance(value, dict):
        for k, v in value.items():
            _placeholders(v, f"{path}.{k}", found)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _placeholders(v, f"{path}[{i}]", found)
    elif isinstance(value, str):
        for pattern, label in PLACEHOLDERS:
            if pattern.search(value):
                found.append({"input": path, "issue": f"{label}: {value}"})
                break


def parse_target_from_path(path):
    """Infer cluster class, environment and region from a config file name."""
    parts = path.replace("\\", "/").split("/")
    if "config" not in parts:
        return {}
    rest = parts[parts.index("config") + 1:]
    if len(rest) == 3:
        return {"cluster_class": rest[0], "region": rest[1]}
    if len(rest) == 4:
        return {"cluster_class": rest[0], "environment": rest[1], "region": rest[2]}
    return {}


def check_tfvars(component, content, cluster_class=None, environment=None, region=None, backend_content=None):
    key, spec = _component(component)
    _limit(content, "The tfvars content")
    data = contracts()
    errors, warnings, notes = [], [], []

    try:
        values = hcl2.loads(content, serialization_options=HCL_OPTIONS)
    except Exception as exc:  # hcl2 raises several parser exception types
        return {"component": key, "ok": False, "errors": [{"input": None, "issue": f"Not valid HCL: {exc}"}],
                "warnings": [], "notes": []}
    values = {k: _clean(v) for k, v in values.items()}

    seen = {}
    for line_no, line in enumerate(content.splitlines(), 1):
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*=", line)
        if match:
            seen.setdefault(match[1], []).append(line_no)
    for name, lines in seen.items():
        if len(lines) > 1:
            errors.append({"input": name, "issue": f"assigned more than once (lines {', '.join(map(str, lines))}); "
                                                   "merge the values into one assignment"})

    variables = spec["variables"]
    supplied_by_script = set(data["script_supplied_inputs"][spec["scope"]])
    for name in sorted(values.keys() - variables.keys()):
        errors.append({"input": name, "issue": f"{key} declares no input with this name"})
    for name, var in variables.items():
        if var["required"] and name not in values:
            if name in supplied_by_script:
                notes.append({"input": name, "issue": "not set here; the deploy scripts pass it with -var"})
            else:
                errors.append({"input": name, "issue": "required input is missing"})

    for name, value in values.items():
        var = variables.get(name)
        if not var:
            continue
        problem = _type_problem(var["type"], value)
        if problem:
            errors.append({"input": name, "issue": f"{problem} (type {var['type']})"})
            continue
        for rule in var["validations"]:
            check = VALIDATIONS.get(rule["condition"])
            if check is None:
                notes.append({"input": name, "issue": "has a validation this checker cannot evaluate; "
                                                      "run terraform validate"})
            elif not check(value):
                errors.append({"input": name, "issue": rule["error_message"]})

    found = []
    for name, value in values.items():
        _placeholders(value, name, found)
    warnings.extend(found)

    expected = {"aws_region": region, "cluster_environment": cluster_class, "environment": environment}
    for name, want in expected.items():
        if want and name in values and values[name] != want:
            errors.append({"input": name, "issue": f"is {values[name]!r} but the target is {want!r}; the deploy "
                                                   "scripts override it with the selected target"})
    ids = data["identifiers"]
    for name, pattern_key in (("environment", "environment"),):
        if isinstance(values.get(name), str) and not re.search(ids[pattern_key], values[name]):
            errors.append({"input": name, "issue": "use lowercase letters, digits and hyphens (a Kubernetes namespace)"})
    if isinstance(values.get("environment"), str) and len(values["environment"]) > 63:
        errors.append({"input": "environment", "issue": "at most 63 characters (a Kubernetes namespace)"})

    if key == "clusters/eks":
        _check_nodes(values, errors)

    target_region = region or values.get("aws_region")
    if key == "environments/app_deploy":
        _check_codebuild(values.get("codebuild_projects"), target_region, data, errors, warnings)

    if backend_content is not None:
        _check_backend(key, spec, values, backend_content, cluster_class or values.get("cluster_environment"),
                       environment or values.get("environment"), errors)

    return {"component": key, "ok": not errors, "errors": errors, "warnings": warnings, "notes": notes,
            "checked": "Inputs, types, the root's validation rules, placeholders, identifiers"
                       + (", CodeBuild projects" if key == "environments/app_deploy" else "")
                       + (", backend" if backend_content is not None else "")
                       + ". Not checked: provider-side rules and AWS resources; run terraform plan for those."}


def _check_nodes(values, errors):
    """The node group's ordering rules, which Terraform checks as preconditions at plan time."""
    low, want, high = (values.get("node_group_" + n + "_capacity") for n in ("min", "desired", "max"))
    if all(_whole(0)(v) for v in (low, want, high)) and not low <= want <= high:
        errors.append({"input": "node_group_desired_capacity",
                       "issue": "Node capacities must satisfy minimum <= desired <= maximum."})
    cluster, nodes = values.get("eks_version"), values.get("node_version")
    if _minor(cluster) and _minor(nodes):
        gap = int(cluster.split(".")[1]) - int(nodes.split(".")[1])
        if gap < 0 or gap > 3:
            errors.append({"input": "node_version", "issue": "node_version must not be newer than eks_version, "
                                                             "and at most three minor versions older."})


def _clean(value):
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if k != "__is_block__"}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def _check_codebuild(projects, region, data, errors, warnings):
    if not isinstance(projects, dict):
        return
    tags = {}
    for name, project in projects.items():
        if not isinstance(project, dict):
            continue
        env = {item.get("name"): item.get("value") for item in project.get("environment_variables") or []
               if isinstance(item, dict)}
        for var, value in env.items():
            if value == "AUTO" and var not in data["auto_bindings"]:
                errors.append({"input": f"codebuild_projects.{name}", "issue": f"{var} = AUTO is not resolved; AUTO "
                               f"works only for {', '.join(data['auto_bindings'])}"})
        repo = env.get("IMAGE_REPOSITORY")
        if isinstance(repo, str):
            match = ECR_HOST.match(repo)
            if not match:
                errors.append({"input": f"codebuild_projects.{name}",
                               "issue": "IMAGE_REPOSITORY must be a private ECR URI "
                                        "(<account>.dkr.ecr.<region>.amazonaws.com/<name>)"})
            elif region and match[2] != region:
                warnings.append({"input": f"codebuild_projects.{name}",
                                 "issue": f"IMAGE_REPOSITORY is in {match[2]} but this environment is in {region}"})
        if project.get("buildspec_template") in ("build-image", "deploy-helm"):
            tags[name] = (project.get("source_version"), repo, env.get("IMAGE_TAG"), project["buildspec_template"])
        if project.get("buildspec_template") == "build-image" and not project.get("privileged_mode"):
            errors.append({"input": f"codebuild_projects.{name}",
                           "issue": "build-image needs privileged_mode = true to run Docker"})
    builds = {n: t for n, t in tags.items() if t[3] == "build-image"}
    releases = {n: t for n, t in tags.items() if t[3] == "deploy-helm"}
    if len(builds) == 1 and len(releases) == 1:
        (b_name, b), (r_name, r) = next(iter(builds.items())), next(iter(releases.items()))
        for index, label in ((0, "source_version"), (1, "IMAGE_REPOSITORY"), (2, "IMAGE_TAG")):
            if b[index] != r[index]:
                errors.append({"input": "codebuild_projects",
                               "issue": f"{b_name} and {r_name} use different {label}; the release deploys the "
                                        "image the build pushed, so they must match"})


def _check_backend(key, spec, values, backend_content, cluster_class, environment, errors):
    _limit(backend_content, "The backend content")
    try:
        backend = _clean(hcl2.loads(backend_content, serialization_options=HCL_OPTIONS))
    except Exception as exc:
        errors.append({"input": "backend", "issue": f"Not valid HCL: {exc}"})
        return
    for setting, name in (("bucket", "state_bucket"), ("region", "state_region")):
        if name in values and backend.get(setting) != values[name]:
            errors.append({"input": "backend", "issue": f"{setting} {backend.get(setting)!r} does not match "
                                                         f"{name} {values[name]!r}"})
    for setting in ("bucket", "key", "region", "dynamodb_table"):
        if setting not in backend:
            errors.append({"input": "backend", "issue": f"missing {setting}"})
    prefix = values.get("state_key_prefix")
    if prefix is not None and cluster_class and (spec["scope"] == "cluster" or environment):
        expected = (spec["state_key"].replace("<state_key_prefix>", prefix).replace("<class>", cluster_class)
                    .replace("<environment>", environment or ""))
        if backend.get("key") != expected:
            errors.append({"input": "backend", "issue": f"key should be {expected!r} so other components can read "
                                                       f"this state; found {backend.get('key')!r}"})


# --- chart values -------------------------------------------------------------------------------

def check_chart_values(content):
    _limit(content, "The values content")
    try:
        values = yaml.safe_load(content) or {}
    except yaml.YAMLError as exc:
        return {"ok": False, "errors": [{"path": None, "issue": f"Not valid YAML: {exc}"}]}
    validator = jsonschema.Draft7Validator(contracts()["chart_values_schema"])
    errors = [{"path": "/".join(map(str, e.absolute_path)) or "(root)", "issue": e.message}
              for e in sorted(validator.iter_errors(values), key=lambda e: list(map(str, e.absolute_path)))]
    return {"ok": not errors, "errors": errors[:50],
            "checked": "deployment/charts/workload/values.schema.json. Render with helm template to check the rest."}


# --- plan review --------------------------------------------------------------------------------

STATEFUL = {
    "aws_efs_file_system": "shared EFS file system: application data is lost",
    "aws_elasticache_replication_group": "Redis cache: cached data and endpoint are lost",
    "aws_eks_cluster": "EKS control plane: every workload in the cluster stops",
    "aws_eks_node_group": "worker nodes: pods are evicted and rescheduled",
    "aws_vpc": "VPC: everything in the network is removed",
    "aws_subnet": "subnet: nodes, endpoints and load balancers in it are removed",
    "aws_nat_gateway": "NAT gateway: private workloads lose outbound internet access",
    "aws_ec2_client_vpn_endpoint": "Client VPN: operators lose private access",
    "aws_instance": "bastion host: operator access and its local files are lost",
    "aws_s3_bucket": "S3 bucket: stored objects",
    "aws_secretsmanager_secret": "secret: applications lose credentials",
    "aws_kms_key": "KMS key: data encrypted with it becomes unreadable",
    "aws_iam_openid_connect_provider": "cluster OIDC provider: service account roles stop working",
    "kubernetes_namespace": "namespace: everything in the environment is deleted",
    "kubernetes_namespace_v1": "namespace: everything in it is deleted",
    "kubernetes_persistent_volume_claim": "volume claim: application storage is released",
    "kubernetes_persistent_volume_claim_v1": "volume claim: application storage is released",
    "kubernetes_persistent_volume": "persistent volume",
    "aws_ssm_parameter": "parameter: consumers lose the stored endpoint",
    "aws_codebuild_project": "CodeBuild project: build and release history and webhooks",
}


def review_plan(plan_json):
    if isinstance(plan_json, str):
        _limit(plan_json, "The plan")
        try:
            plan = json.loads(plan_json)
        except ValueError as exc:
            raise InputError(f"Not JSON: {exc}. Produce it with terraform show -json <planfile>.")
    else:
        plan = plan_json
    if not isinstance(plan, dict) or "resource_changes" not in plan and "format_version" not in plan:
        raise InputError("This is not Terraform plan JSON. Produce it with terraform show -json <planfile>.")

    counts = {"create": 0, "update": 0, "delete": 0, "replace": 0, "no-op": 0, "read": 0}
    risky, changes = [], []
    for change in plan.get("resource_changes") or []:
        actions = (change.get("change") or {}).get("actions") or []
        if "delete" in actions and "create" in actions:
            kind = "replace"
        elif actions in (["no-op"], ["read"]):
            kind = actions[0]
        else:
            kind = actions[0] if actions else "no-op"
        counts[kind] = counts.get(kind, 0) + 1
        if kind in ("no-op", "read"):
            continue
        rtype = change.get("type", "")
        item = {"address": change.get("address"), "type": rtype, "action": kind}
        replace_paths = (change.get("change") or {}).get("replace_paths")
        if replace_paths:
            item["forces_replacement"] = [".".join(map(str, p)) if isinstance(p, list) else str(p)
                                          for p in replace_paths]
        if change.get("action_reason"):
            item["reason"] = change["action_reason"]
        changes.append(item)
        if kind in ("delete", "replace") and (rtype in STATEFUL or kind == "delete"):
            risky.append(item | {"impact": STATEFUL.get(rtype, "resource is removed")})

    verdict = ("no changes" if not changes else
               "review before applying: destroys or replaces resources" if risky else
               "adds or updates resources only")
    return {"verdict": verdict, "counts": counts, "risky": risky, "changes": changes[:200],
            "truncated": len(changes) > 200, "errored": bool(plan.get("errored")),
            "note": "Only addresses, types and actions are reported; values from the plan are never returned."}


def release_info():
    data = contracts()
    return {"version": data["version"], "repository": data["repository"],
            "releases": data["repository"] + "/releases",
            "clone": f"git clone --branch v{data['version']} --depth 1 {data['repository']}.git",
            "requirements": data["requirements"],
            "getting_started": f"{data['repository']}/blob/v{data['version']}/docs/getting-started.md",
            "try_without_aws": f"{data['repository']}/blob/v{data['version']}/docs/try-it.md",
            "upgrading": f"{data['repository']}/blob/v{data['version']}/docs/upgrading.md",
            "changes": f"{data['repository']}/blob/v{data['version']}/CHANGELOG.md"}


# --- trying it, what is proven, upgrading ---------------------------------------------------------

REPO = "https://github.com/khalidsaidi/eksplane"
ROUTES = {
    "check": {"what": "Check the configuration, Terraform and charts. Does not start the platform.",
              "command": "bash tests/integration/run.sh contracts", "takes": "about 10 minutes", "needs": "Docker"},
    "practice": {"what": "Install the platform and a five-service sample shop, then keep it running to use: open the "
                         "shop, step in as the operator, run builds and releases, release your own application.",
                 "command": "bash tests/integration/run.sh practice", "takes": "about 45 minutes to start",
                 "then": ["Open http://localhost:18080 (dev) and http://localhost:18081 (staging).",
                          "bash tests/integration/run.sh shell   # AWS CLI, kubectl, Helm and the deploy scripts, pointed at it",
                          "bash tests/integration/run.sh shell -- eksplane-lab onboard <your-app-folder-name>   "
                          "# after starting with: run.sh practice /path/to/your/app",
                          "bash tests/integration/run.sh stop"]},
    "everything": {"what": "Run every check from an empty machine to a completed purchase and back.",
                   "command": "bash tests/integration/run.sh all", "takes": "about 70 minutes"},
    "codespace": {"what": "No suitable machine: a GitHub Codespace on the repository prepares itself, then the same "
                          "commands work in its terminal.",
                  "how": "On " + REPO + " choose Code, Codespaces, Create codespace on main, with a 4-core machine."},
}
MACHINE = {"os": "Linux x86-64 (WSL2 works)", "cpus": 4, "memory_gb": 16, "free_disk_gb": 70,
           "also": "Docker Engine. Kernel settings are checked before anything starts, each with the command that fixes it."}


def try_eksplane(system=None, memory_gb=None, free_disk_gb=None, cpus=None, has_docker=None):
    """How this person can run Eksplane without an AWS account, given what they have."""
    short = []
    system_text = (system or "").lower()
    if system and not any(word in system_text for word in ("linux", "wsl", "ubuntu", "debian", "fedora", "codespace")):
        short.append(f"{system}: the run has only passed on Linux Docker hosts (WSL2 on Windows included); other systems are untested.")
    if "arm" in system_text or "aarch64" in system_text or "apple silicon" in system_text:
        short.append("The run requires an x86-64 Docker engine; ARM machines are refused.")
    for label, have, need in (("memory", memory_gb, MACHINE["memory_gb"]), ("free disk", free_disk_gb, MACHINE["free_disk_gb"]),
                              ("CPUs", cpus, MACHINE["cpus"])):
        if have is not None and have < need:
            short.append(f"{label}: {have} is below the {need} the full run has passed on.")
    if has_docker is False:
        short.append("Docker is not installed.")
    fits = not short
    recommended = (["practice", "everything", "check"] if fits else
                   (["codespace", "check"] if has_docker is not False else ["codespace"]))
    return {
        "costs": "Nothing. No AWS account is used and nothing is created in AWS.",
        "start": f"git clone {REPO}.git && cd eksplane",
        "this_machine": {"suitable_for_the_full_platform": fits, "shortfalls": short, "needed": MACHINE},
        "recommended": [dict(ROUTES[name], route=name) for name in recommended],
        "other_routes": [dict(ROUTES[name], route=name) for name in ROUTES if name not in recommended],
        "what_is_real": proof()["stood_in"],
        "guide": REPO + "/blob/main/docs/try-it.md",
        "if_it_stops": "Paste the run's result.json into explain_trial_result.",
    }


def what_is_tested():
    """The versions the full run exercises and what it proves, in plain words."""
    data = proof()
    areas = {}
    for item in data["behaviours"]:
        areas.setdefault(item["area"], []).append(item["proves"])
    return {
        "how": "Before any change to the platform merges, it is installed from nothing on these versions with two "
               "environments and a five-service sample shop, and every statement below is checked. Dependency "
               "updates go through the same run.",
        "tested_versions": data["tested"],
        "proven": areas,
        "not_proven_locally": data["stood_in"],
        "latest_runs": REPO + "/actions/workflows/lab.yml?query=branch%3Amain+is%3Asuccess",
        "see_it_yourself": "try_eksplane explains how to run the same thing on your machine, without an AWS account.",
        "record": REPO + "/blob/main/docs/testing-record.md",
    }


CAUSES = [
    (r"inotify", "The machine's file-watch limit is too low.",
     "sudo sysctl -w fs.inotify.max_user_instances=8192 fs.inotify.max_user_watches=1048576"),
    (r"nfs|NFSv4", "The kernel's NFS client is not loaded.", "sudo modprobe nfs nfsv4"),
    (r"ip_forward|IPv4 forwarding", "Docker cannot route traffic for containers.", "sudo sysctl -w net.ipv4.ip_forward=1"),
    (r"netfilter|REJECT", "The kernel's netfilter modules for Kubernetes Services are missing.",
     "sudo modprobe -a ipt_REJECT ip6t_REJECT nf_reject_ipv4 nf_reject_ipv6 xt_statistic xt_recent"),
    (r"No space left|no space", "The disk filled up. The full run uses about 60 GB.", "Free disk space, or point Docker at a larger disk."),
    (r"port is already allocated|address already in use|already in use", "A port the practice environment publishes is taken.",
     "Set EKSPLANE_PRACTICE_DEV_PORT, EKSPLANE_PRACTICE_STAGING_PORT and EKSPLANE_PRACTICE_VISITOR_PORT to free ports."),
    (r"did not become ready|timed out|TimeoutError", "Something did not start in time, most often on a machine with too little "
     "memory or while downloads were slow.", "Look at failure-pods.log and failure-events.log in the run's logs folder, then run again."),
    (r"exited \d+; see", "A command failed.", "Open the log file named in the error, in the run's logs folder."),
]


def explain_trial_result(result_json):
    """Read a run's result.json and say what happened and what to do next."""
    _limit(result_json, "The result")
    try:
        result = json.loads(result_json)
        stages, assertions = result["stages"], result["assertions"]
    except (ValueError, KeyError, TypeError):
        raise InputError("Paste the content of result.json from the run's folder under .eksplane/lab/.")
    failed_checks = [a.get("name", "") for a in assertions if not a.get("passed")]
    failed_stage = next((s for s in stages if s.get("status") == "failed"), None)
    running = next((s for s in stages if s.get("status") == "running"), None)
    answer = {
        "suite": result.get("suite"), "complete": bool(result.get("complete")),
        "stages": [{k: s.get(k) for k in ("name", "status", "seconds") if k in s} for s in stages],
        "checks": {"ran": len(assertions), "failed": len(failed_checks)},
    }
    if result.get("complete"):
        answer["verdict"] = "Everything selected passed."
    elif failed_stage:
        error = str(failed_stage.get("error", ""))
        cause = next(((why, fix) for pattern, why, fix in CAUSES if re.search(pattern, error, re.I)), None)
        answer["verdict"] = f"The run stopped in the {failed_stage['name']} stage."
        answer["error"] = error[:400]
        if failed_checks:
            answer["failed_checks"] = failed_checks[:10]
            answer["meaning"] = ("A check on the platform's behaviour failed. On an unchanged checkout that is a defect worth "
                                 "reporting at " + REPO + "/issues, with this result file.")
        if cause:
            answer["likely_cause"], answer["fix"] = cause
        answer["next"] = ("Fix the cause and run the same command again. The earlier run's container can be removed with the "
                          "clean command printed at its end.")
    elif running:
        answer["verdict"] = f"The run was still in the {running['name']} stage when this file was written: it is in progress or was interrupted."
    else:
        answer["verdict"] = "The run did not record a stage."
    return answer


def upgrade_notes(from_version=None):
    """What to do to an existing installation, from the upgrade guide."""
    current = contracts()["version"]
    if from_version:
        match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", from_version.strip())
        if not match:
            raise InputError("Give the version you run now, for example 0.3.0.")
        if tuple(map(int, match.groups())) >= tuple(map(int, current.split("."))):
            return {"current_release": current, "from": from_version, "nothing_to_do": True,
                    "note": "That is the current release or newer."}
    sections = [s for s in docs() if s["file"] == "docs/upgrading.md"]
    return {"current_release": current, "from": from_version,
            "guide": REPO + "/blob/main/docs/upgrading.md", "changelog": REPO + "/blob/main/CHANGELOG.md",
            "sections": [{"heading": s["heading"], "text": s["text"]} for s in sections],
            "before_applying": "Preview each component and review its plan with review_plan before any --execute."}


def get_example(name=None):
    """A starting file to copy: one per component, plus the application examples."""
    data = examples()
    if not name:
        return {"available": sorted(data), "use": "Call again with one of these names. Check your edited copy with "
                                                  "check_tfvars or check_chart_values."}
    key = name if name in data else next((k for k in data if k.endswith("/" + name) or k == name.lower()), None)
    if key is None:
        raise InputError(f"No example named {name!r}. Available: {', '.join(sorted(data))}.")
    return dict(data[key], name=key, note="Example values. Replace placeholders, account IDs, names and network ranges with your own.")
