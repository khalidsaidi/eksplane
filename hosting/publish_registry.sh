#!/usr/bin/env bash
# Publishes server.json to the official MCP Registry as xyz.eksplane/eksplane.
# Proves control of eksplane.xyz with the ed25519 key whose public half is served at
# https://eksplane.xyz/.well-known/mcp-registry-auth. The private key stays outside the repo.
#
#   hosting/publish_registry.sh [path/to/private-key.pem]
set -euo pipefail
cd "$(dirname "$0")/.."
key=${1:-$HOME/.config/eksplane/mcp-registry-ed25519.pem}
registry=${MCP_REGISTRY_URL:-https://registry.modelcontextprotocol.io}
[ -r "$key" ] || { echo "No private key at $key" >&2; exit 2; }

timestamp=$(date -u +%Y-%m-%dT%H:%M:%SZ)
message=$(mktemp); trap 'rm -f "$message"' EXIT
printf '%s' "$timestamp" > "$message"
signature=$(openssl pkeyutl -sign -inkey "$key" -rawin -in "$message" | xxd -p -c 256)
token=$(curl -sf -X POST "$registry/v0/auth/http" -H 'content-type: application/json' \
  -d "{\"domain\":\"eksplane.xyz\",\"timestamp\":\"$timestamp\",\"signed_timestamp\":\"$signature\"}" |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["registry_token"])')

curl -sS -X POST "$registry/v0/publish" -H "authorization: Bearer $token" -H 'content-type: application/json' \
  --data-binary @server.json
echo
