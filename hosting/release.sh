#!/usr/bin/env bash
# One repeatable release.
#
#   hosting/release.sh prepare 0.5.0   # on a branch: set every pin, rebuild bundled data, run the checks
#   hosting/release.sh publish         # on main, after that branch merged with CI green:
#                                      # tag, GitHub release, deploy server and site, registry, verify live
#
# "prepare" expects CHANGELOG.md to already have a "## v<version>" section; "publish" uses it as the release notes.
set -euo pipefail
cd "$(dirname "$0")/.."
project=eksplane-prod-fb7c7f

notes() { awk -v h="## v$1" '$0==h{on=1;next} /^## v/{on=0} on' CHANGELOG.md; }

case "${1:-}" in
prepare)
  version=${2:?Give the version, for example 0.5.0}
  [ -n "$(notes "$version")" ] || { echo "Add a '## v$version' section to CHANGELOG.md first." >&2; exit 2; }
  python3 hosting/set_version.py "$version"
  python3 -m unittest discover -s mcp-server/tests
  echo "Prepared v$version. Commit, open a pull request, and run 'hosting/release.sh publish' on main once it merges."
  ;;
publish)
  version=$(python3 hosting/set_version.py --check | sed -E 's/.* on ([0-9.]+)\.$/\1/')
  [ "$(git rev-parse --abbrev-ref HEAD)" = main ] && [ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "Publish from a clean main." >&2; exit 2; }
  git fetch -q origin && [ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || { echo "main is not at origin/main." >&2; exit 2; }
  state=$(gh api "repos/khalidsaidi/eksplane/commits/$(git rev-parse HEAD)/check-runs" --jq '[.check_runs[] | select(.name=="test") | .conclusion] | first')
  [ "$state" = success ] || { echo "The test check on this commit is '$state', not success." >&2; exit 2; }
  if ! git rev-parse -q --verify "refs/tags/v$version" >/dev/null; then
    git tag -a "v$version" -m "Eksplane v$version" && git push -q origin "v$version"
  fi
  gh release view "v$version" >/dev/null 2>&1 || notes "$version" | gh release create "v$version" --title "Eksplane v$version" --notes-file -
  gcloud run deploy eksplane-mcp --source mcp-server --project "$project" --region us-central1 \
    --allow-unauthenticated --max-instances 3 --concurrency 40 --cpu 1 --memory 512Mi --timeout 60 --quiet
  (cd hosting && firebase deploy --only hosting --project "$project")
  bash hosting/publish_registry.sh
  echo "--- live checks"
  live=$(curl -sf https://eksplane.xyz/mcp -H 'X-Eksplane-Purpose: deployment' -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"release-check","version":"1"}}}' |
    sed -n 's/^data: //p;/^{/p' | python3 -c 'import json,sys; print(json.loads(sys.stdin.read().strip().splitlines()[-1])["result"]["serverInfo"]["version"])')
  [ "$live" = "$version" ] || { echo "The hosted server reports $live, expected $version." >&2; exit 1; }
  curl -sf "https://registry.modelcontextprotocol.io/v0/servers?search=xyz.eksplane" | grep -q "\"version\":\"$version\"" ||
    { echo "The MCP Registry does not list $version yet." >&2; exit 1; }
  echo "Released v$version: tag, GitHub release, hosted server, site and registry all report it."
  ;;
*) sed -n '2,9p' "$0" >&2; exit 2 ;;
esac
