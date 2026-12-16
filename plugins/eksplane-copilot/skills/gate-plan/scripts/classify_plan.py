#!/usr/bin/env python3
"""Classify a Terraform plan before anyone applies it. Standard library only, no network.

    terraform show -json tfplan > tfplan.json
    classify_plan.py tfplan.json            # or: terraform show -json tfplan | classify_plan.py -
    classify_plan.py tfplan.json --json

Exit status:
    0  safe          creates and in-place updates of resources outside the table below, or no changes
    1  needs review  a resource is destroyed, replaced or removed from state, or a resource in the table
                     is updated in place
    2  blocked       a resource in the table is destroyed or replaced, or Terraform marked the plan as errored
    3  not a plan    the input is not Terraform plan JSON; nothing was classified

The table is the one Eksplane's own plan review uses (STATEFUL in mcp-server/src/eksplane_mcp/core.py).

What is read: for each entry of resource_changes, its address, type, change.actions, change.replace_paths and
action_reason; and the top-level errored flag. Nothing else. The before/after values, variables, prior_state
and planned_values sections, where secrets and state live, are never read, printed or written anywhere.
"""
import json
import sys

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
VERDICTS = {0: "safe", 1: "needs review", 2: "blocked"}
QUIET = ("no-op", "read")


class NotAPlan(ValueError):
    pass


def kind_of(actions):
    if "delete" in actions and "create" in actions:
        return "replace"
    return actions[0] if actions else "no-op"


def classify(plan):
    if not isinstance(plan, dict) or ("resource_changes" not in plan and "format_version" not in plan):
        raise NotAPlan("This is not Terraform plan JSON. Produce it with terraform show -json <planfile>.")
    counts = {"create": 0, "update": 0, "delete": 0, "replace": 0, "forget": 0, "no-op": 0, "read": 0}
    findings = []
    for entry in plan.get("resource_changes") or []:
        if not isinstance(entry, dict):
            continue
        change = entry.get("change") if isinstance(entry.get("change"), dict) else {}
        actions = [a for a in change.get("actions") or [] if isinstance(a, str)]
        kind = kind_of(actions)
        counts[kind] = counts.get(kind, 0) + 1
        if kind in QUIET:
            continue
        rtype = str(entry.get("type") or "")
        stateful = rtype in STATEFUL
        if kind in ("delete", "replace"):
            level = 2 if stateful else 1
            impact = STATEFUL.get(rtype, "resource is removed" if kind == "delete"
                                  else "resource is destroyed and created again")
        elif kind == "forget":
            level, impact = 1, "leaves Terraform state without being destroyed; nothing manages it afterwards"
        elif kind == "update" and stateful:
            level, impact = 1, "in-place change to: " + STATEFUL[rtype].split(":")[0]
        else:
            continue
        finding = {"level": VERDICTS[level], "action": kind, "address": str(entry.get("address") or ""),
                   "type": rtype, "impact": impact}
        paths = change.get("replace_paths")
        if isinstance(paths, list) and paths:
            finding["forced_by"] = [".".join(map(str, p)) if isinstance(p, list) else str(p) for p in paths]
        if isinstance(entry.get("action_reason"), str):
            finding["reason"] = entry["action_reason"]
        findings.append(finding)
    errored = bool(plan.get("errored"))
    code = max([2 if errored else 0] + [2 if f["level"] == "blocked" else 1 for f in findings])
    findings.sort(key=lambda f: (f["level"] != "blocked", f["address"]))
    return {"verdict": VERDICTS[code], "exit_status": code, "errored": errored, "counts": counts,
            "findings": findings,
            "note": "Only addresses, types, actions and the names of attributes that force replacement are "
                    "reported; values from the plan are never read."}


def render(result):
    lines = [f"verdict: {result['verdict']}"]
    if result["errored"]:
        lines.append("blocked       Terraform marked this plan as errored; it is incomplete and must not be applied")
    for f in result["findings"]:
        line = f"{f['level']:<13} {f['action']:<8} {f['address']}  ({f['impact']})"
        if f.get("forced_by"):
            line += "  forced by: " + ", ".join(f["forced_by"])
        if f.get("reason"):
            line += "  reason: " + f["reason"]
        lines.append(line)
    lines.append("counts: " + " ".join(f"{name}={count}" for name, count in result["counts"].items()
                                       if count and name not in QUIET))
    if lines[-1] == "counts: ":
        lines[-1] = "counts: no changes"
    return "\n".join(lines)


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in args
    paths = [a for a in args if a != "--json"]
    if len(paths) > 1 or any(a.startswith("--") for a in paths):
        print(__doc__.strip(), file=sys.stderr)
        return 3
    source = paths[0] if paths else "-"
    try:
        if source == "-":
            plan = json.load(sys.stdin)
        else:
            with open(source, encoding="utf-8") as handle:
                plan = json.load(handle)
        result = classify(plan)
    except OSError as exc:
        print(f"Cannot read {source}: {exc.strerror}", file=sys.stderr)
        return 3
    except ValueError as exc:
        # json reports a position, never the content, so nothing from the plan is echoed here.
        message = str(exc) if isinstance(exc, NotAPlan) else (
            f"Not JSON ({type(exc).__name__}). Produce it with terraform show -json <planfile>.")
        print(message, file=sys.stderr)
        return 3
    print(json.dumps(result, indent=2) if as_json else render(result))
    return result["exit_status"]


if __name__ == "__main__":
    sys.exit(main())
