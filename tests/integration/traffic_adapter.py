"""Local HTTP data plane driven by the actual AWS controller's ELB resources."""
import hashlib
import os
import json
from pathlib import Path
import re
import subprocess
import time
import boto3
from botocore.exceptions import BotoCoreError, ClientError

BASE = Path(os.environ["EKSPLANE_LAB_WORK"])
TRAFFIC = BASE / "traffic"
ELB = boto3.client("elbv2", endpoint_url=os.environ["EKSPLANE_ELB_ENDPOINT"])


def reconcile():
    groups = {g["TargetGroupArn"]: g for g in ELB.describe_target_groups()["TargetGroups"]}
    routes = []
    for lb in ELB.describe_load_balancers()["LoadBalancers"]:
        tags = {t["Key"]: t["Value"] for t in ELB.describe_tags(ResourceArns=[lb["LoadBalancerArn"]])["TagDescriptions"][0]["Tags"]}
        if tags.get("elbv2.k8s.aws/cluster") != os.environ["EKSPLANE_CLUSTER_NAME"]:
            continue
        namespace, ingress = tags["ingress.k8s.aws/stack"].split("/", 1)
        for listener in ELB.describe_listeners(LoadBalancerArn=lb["LoadBalancerArn"])["Listeners"]:
            assert listener["Protocol"] == "HTTP" and listener["Port"] == 80
            assert listener["DefaultActions"][0]["FixedResponseConfig"]["StatusCode"] == "404"
            for rule in ELB.describe_rules(ListenerArn=listener["ListenerArn"])["Rules"]:
                if rule["IsDefault"]:
                    continue
                assert len(rule["Actions"]) == 1 and rule["Actions"][0]["Type"] == "forward"
                forward = rule["Actions"][0]
                weighted = forward.get("ForwardConfig", {}).get("TargetGroups", [])
                assert len(weighted) <= 1
                group_arn = forward.get("TargetGroupArn") or weighted[0]["TargetGroupArn"]
                group = groups[group_arn]
                conditions = {c["Field"]: c for c in rule["Conditions"]}
                assert set(conditions) == {"host-header", "path-pattern"}
                hosts = conditions["host-header"]["HostHeaderConfig"]["Values"]
                patterns = conditions["path-pattern"]["PathPatternConfig"]["Values"]
                registered = ELB.describe_target_health(TargetGroupArn=group_arn)["TargetHealthDescriptions"]
                # The AWS emulator does not probe external IP targets. Real HTTP
                # health checks run in HAProxy. Draining registrations are excluded.
                targets = [{"ip": t["Target"]["Id"], "port": t["Target"].get("Port", group["Port"])}
                           for t in registered if t["TargetHealth"]["State"] not in ("draining", "unused")]
                for host in hosts:
                    routes.append({"namespace": namespace, "ingress": ingress, "service": ingress,
                                   "host": host, "patterns": patterns, "priority": int(rule["Priority"]),
                                   "rule_arn": rule["RuleArn"], "target_group_arn": group_arn,
                                   "load_balancer_arn": lb["LoadBalancerArn"], "hostname": lb["DNSName"],
                                   "health_path": group["HealthCheckPath"],
                                   "health_interval": group.get("HealthCheckIntervalSeconds", 30),
                                   "health_timeout": group.get("HealthCheckTimeoutSeconds", 5),
                                   "healthy_threshold": group.get("HealthyThresholdCount", 5),
                                   "unhealthy_threshold": group.get("UnhealthyThresholdCount", 2),
                                   "health_matcher": group.get("Matcher", {}).get("HttpCode", "200"),
                                   "targets": sorted(targets, key=lambda x: x["ip"])})
    routes.sort(key=lambda x: (x["host"], x["priority"]))
    if len({(r["host"], tuple(r["patterns"])) for r in routes}) != len(routes):
        raise ValueError("Ambiguous generated ALB routes")
    # The proxy starts with -W; HAProxy 3.5 removed the master-worker keyword.
    lines = ["global", "  log stdout format raw local0",
             "  stats socket /config/admin.sock mode 600 level admin expose-fd listeners",
             "defaults", "  mode http", "  log global", "  option httplog",
             "  option redispatch 1", "  retries 2",
             "  timeout connect 1s", "  timeout client 30s", "  timeout server 30s",
             "frontend applications", "  bind :80"]
    backends = []
    for i, route in enumerate(routes):
        assert re.fullmatch(r"[a-z0-9.-]+", route["host"])
        assert re.fullmatch(r"/[A-Za-z0-9/_-]*", route["health_path"])
        lines.append(f"  acl host_{i} hdr(host),field(1,:) -i {route['host']}")
        for pattern in route["patterns"]:
            assert re.fullmatch(r"/[A-Za-z0-9/_*?.-]*", pattern)
            expression = "^" + re.escape(pattern).replace(r"\*", ".*").replace(r"\?", ".") + "$"
            lines.append(f"  acl path_{i} path_reg {expression}")
        lines.append(f"  use_backend route_{i} if host_{i} path_{i}")
        assert re.fullmatch(r"[0-9,-]+", route["health_matcher"])
        backends += [f"backend route_{i}", "  balance roundrobin", "  option allbackups",
                     f"  option httpchk GET {route['health_path']}",
                     f"  http-check expect status {route['health_matcher']}",
                     f"  timeout check {int(route['health_timeout'])}s"]
        for target in route["targets"]:
            assert re.fullmatch(r"[0-9.]+", target["ip"])
            name = "pod_" + target["ip"].replace(".", "_")
            backends.append(f"  server {name} {target['ip']}:{int(target['port'])} check inter {int(route['health_interval'])}s fall {int(route['unhealthy_threshold'])} rise {int(route['healthy_threshold'])}")
            # ALB fails open when every registered target fails its health check.
            # Unchecked backups preserve that behavior; an empty group remains 503.
            backends.append(f"  server failopen_{name} {target['ip']}:{int(target['port'])} backup")
    lines += ["  default_backend no_route", "backend no_route",
              '  http-request return status 404 content-type text/plain string "No matching route"'] + backends
    config = "\n".join(lines) + "\n"
    destination = TRAFFIC / "haproxy.cfg"
    if destination.read_text() != config:
        temporary = TRAFFIC / "haproxy.next"
        temporary.write_text(config)
        temporary.replace(destination)
        subprocess.run(["docker", "exec", "eksplane-lab-proxy", "haproxy", "-c", "-f", "/config/haproxy.cfg"],
                       check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["docker", "kill", "--signal=USR2", "eksplane-lab-proxy"],
                       check=True, stdout=subprocess.DEVNULL)
        with (TRAFFIC / "reloads.jsonl").open("a") as out:
            out.write(json.dumps({"time": time.time(), "config_sha256": hashlib.sha256(config.encode()).hexdigest(),
                                  "routes": routes}) + "\n")
    (TRAFFIC / "routes.json").write_text(json.dumps(routes, indent=2) + "\n")


if __name__ == "__main__":
    while True:
        try:
            reconcile()
        except (subprocess.CalledProcessError, BotoCoreError, ClientError):
            # Keep the last valid routing table during an API-server restart.
            # A later successful read reconciles endpoints normally.
            print("ELB API read failed; retaining current routes and retrying", flush=True)
        time.sleep(2)
