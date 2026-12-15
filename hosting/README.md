# eksplane.xyz hosting

The site in `public/` is served by Firebase Hosting (project `eksplane-prod-fb7c7f`). `/mcp`, `/metrics`, `/metrics/local`, `/status` and `/health` are rewritten to the Cloud Run service `eksplane-mcp` in `us-central1`, built from `mcp-server/`.

Deploy from the repository root:

```bash
gcloud run deploy eksplane-mcp --source mcp-server --project eksplane-prod-fb7c7f --region us-central1 \
  --allow-unauthenticated --max-instances 3 --concurrency 40 --cpu 1 --memory 512Mi --timeout 60
(cd hosting && firebase deploy --only hosting)
```

Redeploy the server after each release so its bundled docs and contracts match the tagged version.

## Releasing

A release is one script, in two halves:

```bash
hosting/release.sh prepare 0.5.1   # on a branch: sets every version pin, rebuilds bundled data, runs the checks
hosting/release.sh publish         # on main after that branch merged: tag, GitHub release, server, site, registry, live checks
```

Write the `## v0.5.1` section of `CHANGELOG.md` first; it becomes the release notes. `hosting/set_version.py --check` lists every place a version is pinned and fails when they disagree; the test suite runs it, so a stale pin cannot merge.

DNS (registrar: GoDaddy): `eksplane.xyz` A `199.36.158.100` and TXT `hosting-site=eksplane-prod-fb7c7f`; `www` CNAME `eksplane-prod-fb7c7f.web.app` (redirects to the apex).

Tool use: `hosting/usage.sh [days]` counts connections and tool calls by day, tool and client from the server's `mcp_usage` log lines, which hold no IPs or inputs.

`GET /mcp` returns 405 at once (the server is stateless and JSON-only, so it offers no SSE stream). Before this, a GET was held open until the 60 s timeout and billed the whole minute.

## Monitoring and the daily report

- **Errors:** Sentry org `eksplane`, project `eksplane-mcp` (DSN in the `SENTRY_DSN` env var). **Usage:** PostHog project 795804 (`POSTHOG_TOKEN` env var, public). Both are no-ops when unset. Keep both env vars on every `gcloud run deploy` (they persist across `--source` deploys).
- **Uptime:** Cloud Monitoring checks "eksplane mcp tool call" and "eksplane health"; alert policy "eksplane.xyz down" emails the owner.
- **Budget:** 14 CAD/month on the billing account, scoped to this project.
- **Daily report:** code in `report/`; it runs from the private repo `khalidsaidi/eksplane-reports` (workflow `daily-report`, 13:30 UTC), which opens a daily issue that GitHub emails to the owner. Dry run locally: `python -m report --dry-run --data /tmp/rd` (with `REPORT_QUOTA_PROJECT=eksplane-prod-fb7c7f` when using your own gcloud credentials).

## Measuring adoption

See [the reporting guide](../docs/daily-report/measurement.md) for the
daily comparisons, source labels, exclusions, interpretation and verification.
Mark every test against production with the header `X-Eksplane-Purpose: test`.
For manual owner sessions, use `https://eksplane.xyz/mcp?purpose=owner` and
`https://eksplane.xyz/?purpose=owner`. Unmarked traffic cannot establish who
made a call. Do not use the public endpoint for automated tests without a tag.
