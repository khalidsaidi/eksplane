#!/usr/bin/env python3
"""Check what `helm template` rendered for an Eksplane release. Standard library only, no network.

    helm template ... --set-literal image.repository=REPO --set-literal image.tag=TAG -- NAME CHART \
      | check_render.py --image REPO:TAG [--port N] [--strict]

Checks, on the Deployment and StatefulSet documents of the rendered output:

 1 error    no container uses REPO:TAG. The chart ignores image.repository and image.tag, so the release
            job would keep deploying whatever image the chart names.
 2 error    a Deployment whose replicas minus maxUnavailable is zero or less. Helm's --wait accepts such
            a rollout with no ready pod.
 3 error    --port N is given and no container declares containerPort N.
 4 warning  a workload without a readinessProbe. Its pods count as ready when the container starts,
            so --wait does not show that the application answers.
 5 error    nothing rendered a Deployment or StatefulSet.

Exit status: 0 nothing to fix, 1 errors (or warnings with --strict), 2 no input.
The reader is line-based and expects Helm's own output (one YAML document per resource, block style).
"""
import argparse
import re
import sys

WORKLOADS = ("Deployment", "StatefulSet")


def documents(text):
    current = []
    for line in text.splitlines():
        if line.strip() == "---":
            if current:
                yield current
            current = []
        else:
            current.append(line)
    if current:
        yield current


def first(pattern, lines):
    for line in lines:
        match = re.match(pattern, line)
        if match:
            return match[1]
    return None


def every(pattern, lines):
    return [m[1] for m in (re.match(pattern, line) for line in lines) if m]


def unavailable(value, replicas):
    """Kubernetes rounds a percentage down for maxUnavailable; the default is 25%."""
    value = value or "25%"
    count = replicas * int(value[:-1]) // 100 if value.endswith("%") else int(value)
    return min(count, replicas)


def inspect(text, image=None, port=None):
    errors, warnings, workloads = [], [], []
    for lines in documents(text):
        kind = first(r"^kind:\s*\"?([A-Za-z]+)\"?\s*$", lines)
        if kind not in WORKLOADS:
            continue
        name = first(r"^  name:\s*\"?([^\"\s]+)\"?\s*$", lines) or "(unnamed)"
        replicas = int(first(r"^\s+replicas:\s*(\d+)\s*$", lines) or 1)
        item = {"kind": kind, "name": name, "replicas": replicas,
                "images": every(r"^\s+(?:-\s+)?image:\s*\"?([^\"\s]+)\"?\s*$", lines),
                "ports": [int(p) for p in every(r"^\s+(?:-\s+)?containerPort:\s*(\d+)\s*$", lines)],
                "readiness_probe": any(re.match(r"^\s+readinessProbe:\s*$", line) for line in lines)}
        workloads.append(item)
        where = f"{kind}/{name}"
        if kind == "Deployment" and replicas > 0 and not any(re.match(r"^\s+type:\s*\"?Recreate", l) for l in lines):
            allowed = unavailable(first(r"^\s+maxUnavailable:\s*\"?(\d+%?)\"?\s*$", lines), replicas)
            item["ready_required_by_wait"] = replicas - allowed
            if replicas - allowed <= 0:
                errors.append(f"{where}: replicas {replicas} with maxUnavailable {allowed} permits zero ready "
                              "replicas; helm --wait would pass with no pod serving. Raise replicaCount or set "
                              "maxUnavailable to 0")
        if not item["readiness_probe"]:
            warnings.append(f"{where}: no readinessProbe; pods count as ready when the container starts, so "
                            "--wait does not show that the application answers")
    if not workloads:
        errors.append("no Deployment or StatefulSet was rendered")
        return errors, warnings, workloads
    if image and not any(image in item["images"] for item in workloads):
        errors.append(f"no container uses image {image}: the chart does not read image.repository and "
                      "image.tag, so the release job would not deploy the image that was built")
    if port and not any(port in item["ports"] for item in workloads):
        declared = sorted({p for item in workloads for p in item["ports"]})
        errors.append(f"no container declares containerPort {port} (declared: {declared or 'none'})")
    return errors, warnings, workloads


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check helm template output for an Eksplane release.")
    parser.add_argument("file", nargs="?", default="-", help="rendered manifests; default: standard input")
    parser.add_argument("--image", help="REPO:TAG passed to helm with --set-literal")
    parser.add_argument("--port", type=int, help="the port the application listens on")
    parser.add_argument("--strict", action="store_true", help="fail on warnings too")
    args = parser.parse_args(argv)
    try:
        text = sys.stdin.read() if args.file == "-" else open(args.file, encoding="utf-8").read()
    except OSError as exc:
        print(f"Cannot read {args.file}: {exc.strerror}", file=sys.stderr)
        return 2
    if not text.strip():
        print("No rendered manifests on input; helm template failed or printed nothing.", file=sys.stderr)
        return 2
    errors, warnings, workloads = inspect(text, args.image, args.port)
    for item in workloads:
        ready = item.get("ready_required_by_wait")
        print(f"FOUND    {item['kind']}/{item['name']}: replicas={item['replicas']} images={','.join(item['images'])} "
              f"ports={','.join(map(str, item['ports'])) or 'none'}"
              + (f" ready-required-by-wait={ready}" if ready is not None else ""))
    for level, items in (("ERROR", errors), ("WARNING", warnings)):
        for issue in items:
            print(f"{level:<8} {issue}")
    failed = bool(errors) or (args.strict and bool(warnings))
    print("FAILED" if failed else "OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
