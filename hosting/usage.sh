#!/usr/bin/env bash
# Summarizes hosted tool use from the server's mcp_usage log lines (no IPs or inputs are logged).
#   hosting/usage.sh [days, default 7]
set -euo pipefail
days=${1:-7}
gcloud logging read "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"eksplane-mcp\" AND jsonPayload.message=\"mcp_usage\" AND timestamp>=\"$(date -u -d "-$days days" +%FT%TZ)\"" \
  --quiet --project eksplane-prod-fb7c7f --limit 200000 \
  --format='value(timestamp.date("%Y-%m-%d"),jsonPayload.method,jsonPayload.tool,jsonPayload.client,jsonPayload.class,jsonPayload.channel)' |
python3 -c '
import collections, sys
rows = [line.rstrip("\n").split("\t") for line in sys.stdin if line.strip()]
rows = [r + [""] * (6 - len(r)) for r in rows]
for r in rows:
    if not r[4] and r[3] in ("Claude-User","claude-code","openai-mcp","codex","Cursor","ChatGPT","codex-mcp-client"):
        r[4] = "assistant"
calls = [r for r in rows if r[1] == "tools/call" and r[4] == "assistant"]
print("Excluded or unclassified calls:", sum(r[1] == "tools/call" for r in rows) - len(calls))
rows = [r for r in rows if r[4] == "assistant" and r[1] in ("tools/call","initialize")]
print(f"{len(rows) - len(calls)} connections, {len(calls)} tool calls")
for title, key in (("Tool calls by day", lambda r: r[0]), ("Tool calls by distribution", lambda r: r[5] or "unknown"),
                   ("Tool calls by tool", lambda r: r[2]),
                   ("Tool calls by client", lambda r: r[3]),
                   ("Connections by client", None)):
    data = [r for r in rows if r[1] == "initialize"] if key is None else calls
    counts = collections.Counter(r[3] if key is None else key(r) for r in data)
    print(f"\n{title}:"); [print(f"  {n:6}  {k}") for k, n in sorted(counts.items())]
'
