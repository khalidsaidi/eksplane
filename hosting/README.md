# eksplane.xyz hosting

The site in `public/` is served by Firebase Hosting (project `eksplane-prod-fb7c7f`). `/mcp` and `/health` are rewritten to the Cloud Run service `eksplane-mcp` in `us-central1`, built from `mcp-server/`.

Deploy from the repository root:

```bash
gcloud run deploy eksplane-mcp --source mcp-server --project eksplane-prod-fb7c7f --region us-central1 \
  --allow-unauthenticated --max-instances 3 --concurrency 40 --cpu 1 --memory 512Mi --timeout 60
(cd hosting && firebase deploy --only hosting)
```

Redeploy the server after each release so its bundled docs and contracts match the tagged version.

DNS (registrar: GoDaddy): `eksplane.xyz` A `199.36.158.100` and TXT `hosting-site=eksplane-prod-fb7c7f`; `www` CNAME `eksplane-prod-fb7c7f.web.app` (redirects to the apex).

Tool use: `hosting/usage.sh [days]` counts connections and tool calls by day, tool and client from the server's `mcp_usage` log lines, which hold no IPs or inputs.

`GET /mcp` returns 405 at once (the server is stateless and JSON-only, so it offers no SSE stream). Before this, a GET was held open until the 60 s timeout and billed the whole minute.
