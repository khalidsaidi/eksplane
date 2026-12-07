# Eksplane measurement audit

Audited 2026-12-06 (22:40–23:10 UTC) by reading production directly. Counts below are what the reads returned. Window: the server went live 2026-12-03 ~16:00 UTC, so "the 7 days before" is only partly populated.

Status key: **Measured** (usable today), **Partly** (exists but can't answer the question alone), **Not measured**.

## Summary

- We **cannot yet say whether anyone uses Eksplane**. The server saw 27,966 log entries since launch (about 20,300 requests to `/mcp`), but tool-call counting only started 2026-12-06 22:17 UTC, and since then the only tool calls came from the owner's own checks.
- Half of all requests come from Claude apps, which use Anthropic's proxy. They send many requests but almost no `initialize` or `tools/call`; the rest are probably tool listings, which are not logged yet.
- **117 different crawlers and directories** found the server in 4 days (via the MCP Registry). That is reach, not use.
- **`GET /mcp` hangs for 60 s** on every call (4,056 so far). It drives roughly 11.6 billable instance-hours a day, and so most of the server's cost.
- Platform freshness is behind: AWS provider capped `< 6.0` (latest 6.75.0); Helm and Kubernetes providers capped `< 3.0` (latest 3.3.0 / 3.6.0); AWS Load Balancer Controller chart 1.8.1 (latest 3.7.1); EKS 1.34 standard support ended 2026-12-02.
- Nothing measures site visitors, search, install clicks, uptime or spend today. GitHub traffic is measured but kept for only 14 days.

## 1. Funnel

| Stage | Signal | Status | Source | Freshness | What it misses | Bots | Cost to measure |
|---|---|---|---|---|---|---|---|
| Seen | Google impressions, queries | Not measured | none; no Search Console property (no verification tag or DNS record found) | — | everything | n/a | Free: verify the domain (DNS TXT), service account with read access |
| Seen | AI-assistant referrals to the site | Not measured | Firebase Hosting writes no logs to Cloud Logging (`resource.type="firebase_domain"` returned 0 entries) | — | everything | — | Enable Hosting's Cloud Logging integration (~$0.50/GiB ingested; trivial at this volume) |
| Seen | Directory and aggregator crawlers | Measured | Cloud Run request logs, user agent | ~1 min | crawlers with generic user agents | they *are* the bots | Free (already logged) |
| Evaluated | eksplane.xyz visitors, pages | Not measured | none (no analytics tag; `/sitemap.xml` is 404) | — | everything | — | Hosting logs, above |
| Evaluated | GitHub views, referrers, paths | Measured, 14-day window | `gh api repos/khalidsaidi/eksplane/traffic/*` | daily, ~1 day lag | anything older than 14 days; views hide individual visits | GitHub filters some | Free; needs a daily snapshot to keep history |
| Installed | install or copy-config clicks | Not measured | none | — | — | — | PostHog click events on the site (architecture §2.3) |
| Installed | plugin installs (Claude, Codex, ChatGPT) | Not measured, no API | — | — | — | — | Not available; use first connections instead |
| Installed | repo clones | Partly | GitHub traffic clones | daily | who; bots and CI dominate (310 clones from 103 cloners on Dec 3 = directory scans) | no | Free |
| Installed | first connection per assistant | Partly | `mcp_usage` `initialize` lines (since 2026-12-06 22:17) | ~1–2 min (ingestion lag) | Claude's proxy rarely sends `initialize`; listings not logged | by client name | Free |
| Activated | first real tool call | Partly | `mcp_usage` `tools/call` lines | ~1–2 min | distinct people (no identifier) | by client name | Free |
| Got value | tool call returned a useful result | Not measured | — | — | — | — | Log outcome per call (section 2) |
| Came back | same client on later days | Not measured | — | — | — | — | Only possible with an identifier that survives a day (see architecture §4) |
| Spread | stars, forks, watchers | Measured | GitHub repo API | live | — | — | Free |
| Spread | mentions, inbound links | Partly | GitHub code search | live | Reddit, HN, X, blogs | — | Free for GitHub; others need search APIs |

What the reads returned:

- **Requests by client class** (UTC days; request log entries with an HTTP status):

  | Day | Claude Code/Desktop | claude.ai | ChatGPT | Codex | Scripts/unknown | Bots | Browsers | Other |
  |---|---|---|---|---|---|---|---|---|
  | Dec 3 (from 16:00) | 792 | 30 | 4 | 16 | 1,115 | 279 | 24 | 188 |
  | Dec 4 | 4,285 | 273 | 0 | 0 | 4,130 | 1,362 | 63 | 320 |
  | Dec 5 | 2,763 | 316 | 0 | 0 | 2,792 | 1,540 | 97 | 254 |
  | Dec 6 (to 22:44) | 2,250 | 303 | 12 | 0 | 2,756 | 1,463 | 249 | 290 |

- **Usage lines since counting began** (2026-12-06 22:17–22:46, owner's test calls removed): 11 `initialize` lines, all crawlers (Talaria 4, SentinelOracle 2, mcpbeat, HostedMCPBot, alalanet-prober, agent-index, AgentValCon-collector, mcp-feedback-survey); 1 `tools/call` (`release_info`, client `Claude-User`), which was this audit's own check through the Claude connector.
- **Claude clients without `initialize`**: in the same window Claude apps sent 75 `claude-code` and 40 `Claude-User` POSTs but only that one call was logged. The other requests are methods we don't log, most likely `tools/list` and notifications (202s), from Anthropic's proxy re-listing tools for sessions that have the connector enabled. We cannot tell how many people those sessions belong to.
- **Crawlers**: 117 distinct names. First seen Dec 3–5; top: ado-p5-health 1,069, SentinelOracle 1,008, mcpbeat 561, HostedMCPBot 184, ainet-probe 174.
- **GitHub (14-day window)**: views Dec 3 13/10 unique, Dec 4 2/2, Dec 5 4/4; only referrer eksplane.xyz (4/4); top path `docs/getting-started.md` 4/4. Clones Dec 3 310/103, Dec 4 53/28, Dec 5 42/26. 0 stars, 0 forks, 0 watchers.
- **Mentions**: GitHub code search for `eksplane.xyz` finds 1 file: `yunusarda-sudo/mcp-benchmark/registry/servers/xyz-eksplane-eksplane.json` (a registry mirror). `papog/eksplane` is an unrelated 2013 Django prototype with the same name.

## 2. What users fail at

None of this is measured. The server logs no outcomes and never logs inputs. All of it can be derived from the result the server already computes, without logging content:

| Signal | Where it comes from in `core.py` | Safe field to log |
|---|---|---|
| Failing validation rules | `check_tfvars` errors carry `input` (a variable name from the contracts) and free-text `issue` | `component`, variable name if it exists in the contracts, a rule id (to add); never `issue` text, which can echo values |
| Unparseable input | `Not valid HCL` / `Not valid YAML` errors | `parse_error: true` |
| Docs searches with no good hit | `search_docs` scores but drops the score | top score bucket (`none`, `weak`, `good`), result count; never the query |
| Plan-review verdicts | `review_plan` `verdict` and `counts` | verdict, counts of create/update/replace/delete |
| Errors per tool | `InputError` and exceptions | tool, error class |
| Connections with no call | `initialize` without `tools/call` | needs a per-client id (architecture §4) |

## 3. Listings

| Listing | Status (verified how) | API? |
|---|---|---|
| MCP Registry `xyz.eksplane/eksplane` | **Active, 0.3.0, isLatest**, published 2026-12-03 16:43 UTC (`GET /v0/servers?search=xyz.eksplane`) | Yes, public |
| Claude directory connector | Published (owner's portal screenshot, 2026-12-06) | No. Fallback: portal check, emails from Anthropic |
| Claude directory plugin | Published, live v0.3.0 (same screenshot); listing icon shown | No; same fallback |
| ChatGPT plugin | **In review since 2026-12-03 19:13 UTC**: "Submission Received [C-FPfWzEbjAo3T] … Eksplane (v0.3.0)"; no decision email yet (Gmail search) | No. Fallback: Gmail search for `from:tm.openai.com` mentioning Eksplane |
| Codex marketplace | Shipped through the repo's `.agents/plugins/marketplace.json`; no public directory entry found | No |
| Third-party aggregators | 117 crawlers seen (section 1); one public mirror file found | Partly: our own logs |

## 4. Reliability

| Signal | Status | Read |
|---|---|---|
| Uptime from a real call | Not measured | No Cloud Monitoring uptime checks and no alert policies exist (`gcloud monitoring uptime list-configs` and `policies list` both empty) |
| Latency | Partly (request logs) | POST `/mcp` p50 5 ms; p95 61 s, skewed by the hanging GET streams; ChatGPT p95 5.1 s |
| `GET /mcp` | **Defect** | 4,056 GETs, p50 61.0 s: every one held until the 60 s timeout. `curl -m 8 -H 'accept: text/event-stream' https://eksplane.xyz/mcp` timed out at 8 s with no response. Cloud Run also logs "Truncated response body" warnings |
| 5xx | Measured | 0 since launch |
| 429 (rate limit) | Measured | 0 since launch |
| Other 4xx | Measured | 59 (400 ×17, 405 ×12, 406 ×10, 404 ×19), mostly probes of paths like `/mcp/server-card` and `/.well-known/*` |
| Cold starts | Measured | 3 "Starting new instance" entries on Dec 6; max instances per day 2–10 |
| Version drift | Measured | `/health` reports 0.3.0, the latest GitHub release is v0.3.0: in sync |
| TLS | Measured | Google Trust Services WR3, expires 2027-03-03 (auto-renewed by Firebase) |
| Domain | Measured | eksplane.xyz at GoDaddy, registered 2026-12-03, **expires 2027-12-03** (RDAP) |
| Registry key | Measured | `~/.config/eksplane/mcp-registry-ed25519.pem`, mode 600; its public key matches `/.well-known/mcp-registry-auth`. It exists only on this machine, with no backup |

## 5. Platform freshness

| Item | Pin in repo | Latest (read 2026-12-06) | Status |
|---|---|---|---|
| EKS version | none: `eks_version = "REPLACE_WITH_SUPPORTED_EKS_VERSION"` in every example | 1.37 (EKS calendar) | Calendar: 1.34 standard support ended **2026-12-02**; 1.35 ends 2027-03-27; 1.36 2027-08-02; 1.37 2027-12-01. The docs should name a recommended version |
| AWS provider | `>= 3.40, < 6.0` (network root: `>= 5.0, < 6.0`) | 6.75.0 | **A major version behind**; the floor of 3.40 is untested |
| Helm provider | `>= 2.0.0, < 3.0` | 3.3.0 | major behind |
| Kubernetes provider | `>= 2.0.0, < 3.0` | 3.6.0 | major behind |
| TLS provider | `>= 4.0` | 4.4.2 | ok |
| Terraform | `>= 1.3` (some roots `>= 1.7`) | 1.17.3 | inconsistent floors |
| aws-load-balancer-controller chart | 1.8.1 | 3.7.1 | far behind |
| aws-ebs-csi-driver chart | 2.67.2 | 2.69.0 | minor |
| aws-efs-csi-driver chart | 2.5.0 | 5.0.0 | far behind |
| metrics-server chart | 3.10.0 | 3.14.0 | behind |
| aws-for-fluent-bit chart | 0.1.34 | 0.2.1 | behind |
| CI on main | last 5 runs green (latest 2026-12-06 22:25) | — | ok |
| Open PRs / issues | 0 / 0 | — | ok |
| Dependabot alerts | **disabled** on the repo | — | not measured |
| Code scanning | no analysis configured | — | not measured |
| Secret scanning and push protection | **disabled** | — | not measured |

## 6. Cost and abuse

- **Spend**: not readable. The budgets API is disabled on the CLI's quota project and the billing account isn't readable from this account; no billing export to BigQuery exists.
- **Estimate from Cloud Monitoring** (`run.googleapis.com/container/billable_instance_time`): Dec 4 44,349 s, Dec 5 41,712 s, Dec 6 41,919 s. At 1 vCPU and 512 MiB (us-central1 list prices: $0.000024 per vCPU-second, $0.0000025 per GiB-second) that is about **$1.05 a day, ~$27 a month**, after the monthly free tier: about $26 for CPU, $0.70 for memory, requests free. The free tier belongs to the billing account and is shared with the owner's other projects, so the real figure could be up to ~$31. Nearly all of it is the hanging `GET /mcp`; POSTs take ~5 ms.
- **Abuse**: none seen. 0 rate-limit hits. Largest request 3.7 KB (cap 5 MB). Peak minute 2026-12-04 05:58 UTC: 102 requests, all `python-requests/2.33.0`, under the 120/min limit.

## 7. Gaps that decide the architecture

1. Tool calls are counted only since 2026-12-06 22:17, and listings and notifications aren't counted at all.
2. There is no identifier, so distinct people, returning users and connections without a call can't be counted. Behind Anthropic's proxy, IP addresses identify Anthropic, not users.
3. Nothing records the site, search, install clicks, uptime or spend.
4. GitHub traffic and Cloud Logging (30-day default) both expire, so history must be snapshotted daily.
5. Listing status for Claude and OpenAI exists only in the portals and the owner's Gmail.
