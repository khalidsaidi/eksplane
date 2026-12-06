#!/usr/bin/env bash
# Summarizes hosted tool use from the server's mcp_usage log lines (no IPs or inputs are logged).
#   hosting/usage.sh [days, default 7]
set -euo pipefail
days=${1:-7}
gcloud logging read "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"eksplane-mcp\" AND jsonPayload.message=\"mcp_usage\" AND timestamp>=\"$(date -u -d "-$days days" +%FT%TZ)\"" \
  --project eksplane-prod-fb7c7f --limit 200000 \
  --format='value(timestamp.date("%Y-%m-%d"),jsonPayload.method,jsonPayload.tool,jsonPayload.client)' |
python3 -c '
import collections, sys
rows = [line.rstrip("\n").split("\t") for line in sys.stdin if line.strip()]
calls = [r for r in rows if r[1] == "tools/call"]
print(f"{len(rows) - len(calls)} connections, {len(calls)} tool calls")
for title, key in (("Tool calls by day", lambda r: r[0]), ("Tool calls by tool", lambda r: r[2]),
                   ("Tool calls by client", lambda r: r[3]),
                   ("Connections by client", None)):
    data = [r for r in rows if r[1] == "initialize"] if key is None else calls
    counts = collections.Counter(r[3] if key is None else key(r) for r in data)
    print(f"\n{title}:"); [print(f"  {n:6}  {k}") for k, n in sorted(counts.items())]
'
