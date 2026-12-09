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
            "getting_started": f"{data['repository']}/blob/v{data['version']}/docs/getting-started.md"}
