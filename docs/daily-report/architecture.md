# Eksplane daily report design notes

For the deployed measurements and operating procedure, see [Adoption measurements](measurement.md).
The original design below predates the publisher feed and changes to event collection.

Status: proposal, revised 2026-12-06. Built from [audit.md](audit.md). Nothing here is deployed.

**Purpose:** every morning, tell the owner what to do today to win real users for Eksplane, and whether anything is broken. A line that doesn't change what the owner does today is cut.

**Approach: buy the standard parts and build only what's specific to Eksplane.** The first version of this plan built a whole pipeline: log sinks to BigQuery, a Cloud Run job, Cloud Scheduler, a beacon endpoint and a rotating salt. This version gives each standard job to a free off-the-shelf tool. The only custom code is a small digest script for the email and the Eksplane-specific checks.

| Job | Tool | Why this one |
|---|---|---|
| Tool-call and site analytics, funnels, retention | **PostHog Cloud** (free tier) | One place for server events and site page views. Funnels and retention are built in. Dashboard subscriptions by email are on the free plan (up to 5). |
| Errors | **Sentry** (free Developer plan) | Standard. Stack traces with no request data (§2.2). |
| Uptime | **Cloud Monitoring uptime check** | Already in the project and free at this volume. Supports a `POST` with a body, so it makes a real `tools/call`. |
| Spend | **GCP budget alert** | The only reliable spend signal. It catches a repeat of the `GET /mcp` cost leak. |
| Dependency freshness | **Renovate** (GitHub app) | Opens PRs for Terraform providers, `helm_release` chart versions and Actions. Freshness becomes a PR to review instead of a report line. |
| Security | **Dependabot alerts, secret scanning, push protection** | Built into GitHub, and currently off (audit). |
| Search | **Google Search Console** | The only source for impressions and queries. |
| Instant alerts | Each tool's own email alert | Outages, error spikes and budget breaches alert within minutes, never left for the morning mail. |
| **The morning email** | **Custom digest** (§4), GitHub Actions cron, Resend | Pulls numbers from those tools' APIs and adds what no tool covers: listing status, EKS support dates, domain and TLS expiry, pins vs releases, GitHub traffic. |

**Headline metric:** weekly tool calls from real assistants (Claude, ChatGPT, Codex, Cursor…) that return a result. Every other number explains a change in this one.

**Cadence:** alerts are instant; the morning email is a 2-minute read; a 30-minute weekly review in PostHog looks at funnels and trends. At zero users, most of the owner's time goes to getting users, and measurement only needs to be good enough to spot the first real one.

## As built (2026-12-07)

What runs today, and where it differs from the plan below. Each difference is the closest safe option to what was planned.

| Piece | Live | Difference from the plan |
|---|---|---|
| `GET /mcp` | 405 in ~0.2 s (was a 60 s hold) | none |
| Security | Dependabot alerts, secret scanning, push protection on | none |
| Budget | 14 CAD/month on eksplane-prod-fb7c7f, alerts at 50/90/100% actual and 100% forecast | the billing account is in CAD, so 14 CAD ≈ US$10 |
| Renovate | Mend Renovate app on khalidsaidi/eksplane only; `renovate.json` weekly | none |
| PostHog | US project 795804 "Eksplane": autocapture off, replay off, cookieless server hash on, client IPs discarded, America/Edmonton; server events and site page views live | the public `phc_` token is a plain Cloud Run env var, not a Secret Manager secret (it is public by design) |
| Sentry | Separate org **eksplane** (Developer plan), project eksplane-mcp; data scrubber, default scrubbers and "prevent storing IPs" on; DSN in Cloud Run env | Sentry's MCP integration is disabled because its spans can carry tool arguments; Sentry SDK pinned to 2.x |
| Uptime | Cloud Monitoring checks "eksplane mcp tool call" (POST `release_info`, matcher `"isError":false`) and "eksplane health", 5 min, 3 regions; policy "eksplane.xyz down" emails the owner | the matcher is `"isError":false`, because the tool's JSON is escaped inside the MCP response |
| Search Console | Domain property eksplane.xyz verified by TXT at GoDaddy; sitemap submitted; digest service account has Restricted access | none |
| Digest identity | Service account `eksplane-digest@` (Monitoring Viewer, Logging Viewer, Secret Manager Viewer) through Workload Identity Federation pool `github`, limited to `khalidsaidi/eksplane` and `khalidsaidi/eksplane-reports` on `main` | adds Logging Viewer (below) |
| **Delivery** | Workflow `daily-report` in the **private** repo [khalidsaidi/eksplane-reports](https://github.com/khalidsaidi/eksplane-reports) opens one issue per day, titled with the verdict and @mentioning the owner; GitHub emails it (sent by github.com, so SPF, DKIM and DMARC pass). Snapshots are committed to that repo | Resend's free plan on the owner's existing Resend team is at its domain limit, and a second team is a paid feature, so there is no `report@send.eksplane.xyz` sender and no Resend DNS records. The report is private because it carries security-alert counts. The Resend path stays in the code and is used if `RESEND_API_KEY` is set |
| Usage numbers | Read from the server's own `mcp_usage` log lines through Cloud Logging, with no key | PostHog becomes optional: with `POSTHOG_API_KEY` set in eksplane-reports, the report adds site visitors, install clicks, outcomes and stuck points |
| Optional keys | `POSTHOG_API_KEY`, `SENTRY_TOKEN` (internal integration "eksplane-report", read-only, eksplane org only), `GH_READ_TOKEN` (fine-grained, read-only, this repo only) | a missing key shows as "not configured" in the footer, not as a daily Watch action. GitHub and Sentry already email security alerts and new errors directly |
| Reply go | "Claude: go" links open a `claude-go` issue in this repo. A Claude cloud scheduled task, "eksplane claude-go handler" (https://claude.ai/code/routines/trig_01QUT8zfaZGVKhnXjhM8VAtJ), starts at once on `issues.opened` by `khalidsaidi` with that label, and also runs daily at 14:00 UTC. It opens a PR and comments; it never merges, deploys or touches DNS, IAM, billing, secrets, email, registries or keys | a Claude cloud task instead of a Claude Code GitHub Action, so no API key is stored in GitHub |
| DMARC | unchanged (`p=quarantine`, GoDaddy's `rua`) | the rule "add records only, never change one" rules out pointing `rua` at the owner |

## 1. Content spec (the email)

Empty blocks are dropped. **Send order:** subject, headline, since yesterday, **Actions**, funnel, where people get stuck, wins, all clear, footer.

1. **Subject: the verdict.** `Eksplane · <n> action(s) · <headline fact> · <health word>`.
   - The headline fact, by priority: a first-ever event (first ChatGPT call, first star) › a funnel stage moving ±50% from a base of at least 20 › tool calls yesterday.
   - The health word: `all healthy`, `1 issue` or `down`.
2. **Headline:** one sentence of at most 30 words: yesterday's real use and the most important thing to do.
3. **Since yesterday:** at most 4 chips for what happened in 24 h: a new listing state, a release, a first-time client, an incident or an opened Renovate PR.
4. **Actions:** each problem appears once, ranked (§3). Each action gives the fact, evidence with its source, why it matters, one step, a link to exactly where to act, effort, and who does it: **you**, or **Claude, reply go** (§6).
5. **Funnel:** one row per stage. Columns: yesterday, the 7-day average, change, a 7-day spark and the source. A stage that isn't measured shows "not measured yet" once.

   | Stage | Measured by |
   |---|---|
   | Seen | Search Console impressions; site referrers from AI assistants |
   | Evaluated | PostHog site page views; GitHub views and clones |
   | Installed | PostHog `copy_config_*` and `open_repo` click events; `initialize` calls by client |
   | Activated | `mcp_tool_call` events with outcome `ok` |
   | Got value | calls with a passing check, a docs hit or a plan verdict |
   | Came back | active days per week by client (§2.3) |
   | Spread | stars, forks, GitHub code-search mentions |
6. **Where people get stuck:** shown only when there is data: failing rule ids, docs searches with no good hit, plan verdicts, error classes, and `initialize` with no tool call, each by client. All of it comes from PostHog properties, never from inputs.
7. **Wins:** at most 3 lines.
8. **All clear:** one line naming every area checked with no issue, for example "All clear: uptime 100%, 0 Sentry issues, TLS 87 d, domain 362 d, CI green, budget 4%".
9. **Footer:** each source with its as-of time, what it misses, and links to the PostHog dashboard, Sentry, the uptime check and the run log.

## 2. Instrumentation

### 2.1 PostHog events from the MCP server

In `hosted.py`, next to the existing `mcp_usage` stdout line, which stays as a fallback and for `hosting/usage.sh`:

- Use the `posthog` Python SDK with `disable_geoip=True`, sending in the background so a PostHog outage never slows or fails a tool call. The key is in Secret Manager and mounted as an environment variable.
- Event `mcp_request` for every JSON-RPC method, and `mcp_tool_call` for `tools/call`. Properties:
  - `method`, `tool`, `client` (the user-agent product, as today), `proto` (protocol version header);
  - `outcome`, computed from the **result**, never the input:
    - `check_tfvars`: ok, error and warning counts, failing variable names from the public `contracts.json` only, `rule_id`;
    - `check_chart_values`: ok, error count, schema paths without values;
    - `review_plan`: the verdict and its four counts;
    - `search_docs`: `good`, `weak` or `none`, and the result count, never the query;
    - any tool: `error_class`;
  - `$process_person_profile: false`, with a fixed `distinct_id` of `anon`. No per-person id in v1: behind Anthropic's and OpenAI's proxies, the IP is the proxy's, so an IP-based id would be noise (audit). A real session id is investigated first (§2.4, owner question 1).
- A unit test, extending `test_hosted_usage_counts_carry_no_inputs`, asserts that the captured PostHog payload contains no input marker and no IP.

### 2.2 Sentry

`sentry_sdk.init` with:
- `send_default_pii=False`;
- `max_request_body_size="never"`;
- `include_local_variables=False`, because local variables can hold pasted tfvars and plans;
- a `before_send` that drops `request.data` and `request.cookies`.

A test raises an error inside a tool call that carries a marker input, and asserts that the marker is absent from the event.

### 2.3 Site

- posthog-js on every page of eksplane.xyz with `cookieless_mode: 'always'`, plus the project's "cookieless server hash mode" setting, which the SDK requires. There are no cookies and no banner.
- Named click events: `copy_config_claude`, `copy_config_chatgpt`, `copy_config_codex`, `open_repo`, `open_docs`.
- Add `/sitemap.xml`. Verify the domain in Search Console with a DNS TXT record at GoDaddy.

Cookieless mode hashes visitors with a daily salt, so PostHog counts unique visitors per day. "Came back" on the site and in MCP use is therefore **active days per week**, not people.

### 2.4 Header-name discovery (temporary, 7 days)

Log the sorted request header **names**, never values, from assistant clients, to learn whether Claude or ChatGPT sends a stable session id. If one exists, a hash of it would count real returning users with no IP.

### 2.5 Uptime and alerts

- A Cloud Monitoring uptime check every 5 minutes from 3 regions: `POST https://eksplane.xyz/mcp` running `tools/call release_info`, which must return `"version"` within 10 s.
- A second uptime check on `/health`.
- An alert policy that emails the owner after 2 consecutive failures.
- Sentry's default alert for a new issue.
- A GCP budget of $10/month, alerting at 50%, 90% and 100% of actual spend and at 100% of forecast.

## 3. Statistics rules

1. **One window:** the last full day in America/Edmonton time, compared with the mean of the 7 days before it. Search Console (about 2 days behind) shows its own date.
2. **Small numbers:** below 20 on either side, show raw values ("3 vs 1.4/day"), never a percentage. Show a percentage only when both sides are at least 20 and the change is at least 25%.
3. **Bots are separate.** Classes, in order:
   - **assistant:** `Claude-User`, `claude-code*`, `openai-mcp`, `codex-mcp-client`, `cursor*`, `vscode*`, `windsurf*`, `gemini*`;
   - **known crawler:** a maintained list, plus the regex bot|probe|crawler|liveness|monitor|index|scanner;
   - **script:** `python-*`, `node`, `curl`, `undici`, `axios`, `Bun`, or an empty user agent.

   Only assistant traffic counts as use; script traffic is shown as "unattributed". The uptime check's own calls are excluded by their user agent. The class is a PostHog property set by the server, so every insight can filter on it.
4. **Ranking:** score = impact (3 when it blocks users or loses data, 2 when it costs money or users, 1 for hygiene) × urgency (3 when due today, 2 within 7 days, 1 later). Ties go to the smallest effort.

## 4. The digest (the only custom code)

A `report/` Python package in this repo, run by `.github/workflows/daily-report.yml`.

**Schedule:** `cron: '30 13 * * *'` UTC, which is 06:30 in winter and 07:30 in summer in Edmonton. GitHub may start scheduled runs late, by minutes to an hour. Plus `workflow_dispatch` for manual runs.

**Collectors.** Each returns `{ok, as_of, data, gaps}`. **A failing collector becomes a Watch action, never a zero.**

| Collector | Source | Auth (GitHub Actions secret) |
|---|---|---|
| usage, site, stuck | PostHog query API (HogQL), events from §2 | PostHog personal API key, read-only query scope |
| errors | Sentry issues API, new or regressed issues in the last 24 h | Sentry token, read-only |
| uptime | Cloud Monitoring uptime results and open incidents | GCP Workload Identity Federation, Monitoring Viewer only |
| budget | Budget threshold state, from a Pub/Sub budget notification written to a small object, or "not readable" until wired | the same WIF identity |
| github | traffic, stars, CI on `main`, open PRs (Renovate's included), Dependabot and secret-scanning alerts | fine-grained PAT, read-only (traffic needs it; `GITHUB_TOKEN` can't read traffic) |
| mentions | GitHub code search for `eksplane.xyz` and `khalidsaidi/eksplane` | the same PAT |
| search | Search Console `searchanalytics.query` | the WIF identity added to the property |
| listings | MCP Registry `v0/servers?search=xyz.eksplane`; the Claude and OpenAI listing pages | none. Status that's only in email (OpenAI review) stays manual until owner question 3 is answered |
| eks | the AWS EKS version calendar vs the version Eksplane recommends | none |
| expiry | TLS handshake; RDAP for the domain | none |
| key | whether the registry signing key's backup exists (Secret Manager metadata, never the value) | WIF identity, metadata only |

Renovate covers provider, chart and Terraform pins; the digest only counts its open PRs.

**Storage:** each run commits `snapshots/YYYY-MM-DD.json` (normalized collector output, a few kB, no personal data) to an orphan branch `report-data`. This keeps GitHub traffic beyond its 14-day window and lets "since yesterday" survive a source outage. Long-range usage history stays in PostHog, within its plan's retention.

**Behaviour:**
- **Dry run:** `python -m report --dry-run` renders to `out/report.{html,txt,json}` and sends nothing. CI runs it against recorded fixtures and compares it with a golden output.
- **Idempotency:** a send for a date that already has a snapshot is skipped unless the run passes `--resend`.
- **Failure:** GitHub emails the owner when a scheduled run fails. GitHub also disables scheduled workflows after 60 days with no repository activity, so the snapshot commit keeps it active.

**Rendering:**
- a 600 px single column with tables and inline CSS only, system fonts and no images; sparks are Unicode characters;
- mid-tone status colours, each with a text label ("Act", "Watch", "OK"), that survive Gmail's forced dark mode;
- a plain-text twin sent as `multipart/alternative`, in the same order;
- [sample.html](sample.html) and [sample.txt](sample.txt) are the target.

## 5. Delivery

- `Eksplane <report@eksplane.xyz>` through Resend, sending from `send.eksplane.xyz`.
- At GoDaddy: Resend's SPF and DKIM records. DMARC already exists (`p=quarantine`), so DKIM must pass before the first send. Point DMARC's `rua` to the owner.
- The owner adds one Gmail filter, `from:report@eksplane.xyz` → Never send to spam, Categorize as Primary. That's the only reliable way to land in Primary.
- No tracking pixel, no `List-Unsubscribe` header and a single recipient.
- **Before the digest exists:** a PostHog dashboard "Eksplane daily" with a daily email subscription at 06:30 gives real numbers from the day PostHog is wired, with no custom code.

## 6. The "reply go" loop

- Each action Claude can do has a **"Claude: go"** link that opens a GitHub issue labelled `claude-go`, titled with the action id and filled with the evidence. Opening it is the approval: GitHub authenticates the owner and keeps the record.
- A Claude Code GitHub Action handles `claude-go` issues opened by the owner's account only. It works on a branch and opens a PR that references the issue.
- **Claude may:** change code, docs and config in this repo, run tests, open PRs and comment.
- **Claude may not, without a separate approval in the thread:** merge, deploy, run `--execute`, change DNS, IAM, billing, secrets or schedules, send email, publish to registries or directories, or touch the signing key.
- Action ids are single-use and expire after 7 days.

## 7. Monthly cost

| Item | $/month |
|---|---|
| PostHog Cloud: free up to 1M events and 5 subscriptions | 0 |
| Sentry Developer: free up to 5k errors | 0 |
| Cloud Monitoring: 2 uptime checks and alerting | 0 |
| GCP budget alert | 0 |
| Renovate, Dependabot, secret scanning (public repo) | 0 |
| GitHub Actions on a public repo | 0 |
| Resend free tier | 0 |
| Secret Manager (PostHog and Sentry keys on Cloud Run) | ~0.15 |
| **Report and monitoring total** | **< $1** |
| MCP server today, for comparison | ~$27; about $0 once `GET /mcp` returns 405 |

## 8. Privacy-page changes

Ship these in the same PR as the code they describe, before it is deployed. In `hosting/public/privacy/index.html`:

1. **Site:** pages set no cookies. Page views and a few named clicks are sent to PostHog (US), which counts visitors with a hash of IP and browser that is reset daily. No cookies, no cross-day tracking.
2. **MCP server:** for each request the server sends PostHog the method, the tool name, the assistant's product name and a coarse outcome (for example "passed", "3 errors", "no good search result", a plan verdict, or failing setting names from Eksplane's public schema). It never sends what you submitted, your IP address or any identifier for you.
3. **Errors:** crash reports go to Sentry with no request content and no IP address.
4. **Unchanged:** Google Cloud request logs (time, path, status, IP and user agent) are kept about 30 days, and rate limiting counts requests per IP in memory for one minute.
5. List PostHog and Sentry as processors.

## 9. Build plan

Smallest useful version first. Each phase's tests pass before the next phase starts. Claude drives every step, including the vendor setup in §10. Steps marked **owner click** pause for the owner (§10.1).

**Phase 0: fixes and free guards** (1 h)
- `GET /mcp` returns 405 immediately.
  - Test: `curl -m 5 https://eksplane.xyz/mcp` returns 405 in under 1 s.
  - Test: billable instance time drops at least 80% within 48 h.
- Turn on Dependabot alerts, secret scanning and push protection (§10.7). Test: the security APIs return lists, not "disabled".
- Create the $10 budget alert (§10.5). Test: it appears under Billing › Budgets with 3 thresholds.
- Add `renovate.json` and install the Renovate app (§10.6). Test: Renovate opens its onboarding PR, then PRs for the outdated providers and charts the audit found.

**Phase 1: real numbers, morning email via PostHog** (½ day)
- Set up PostHog and Sentry (§10.2, §10.3).
- §2.1, §2.2, §2.3 and §2.4, with the privacy page in the same PR.
- Build the "Eksplane daily" dashboard with six insights: assistant tool calls by client, calls by outcome, the funnel from page view to copy-config to `initialize` to `tool_call`, stuck points, site referrers, and active days per week. Subscribe the owner daily.
- Tests:
  - unit tests prove no input or IP reaches PostHog or Sentry;
  - a call each from Claude, ChatGPT and curl appears in PostHog within 2 minutes with the right class and outcome;
  - a forced error appears in Sentry without its input;
  - the subscription email arrives.

**Phase 2: uptime** (1 h)
- §2.5 uptime checks and alert policy.
- Test: pointing a copy of the check at a wrong path alerts within 10 minutes; the real check stays green.

**Phase 3: the formatted digest** (1 day)
- The §4 collectors for usage, site, stuck, errors, uptime, github, eks and expiry, the renderer, the workflow, Resend and the DNS records.
- Tests:
  - the dry run against fixtures matches the golden HTML and text;
  - a broken collector produces a Watch action;
  - the first live mail passes SPF, DKIM and DMARC (Gmail "Show original");
  - a second run the same day doesn't send.
- The PostHog subscription then moves to weekly, for the review.

**Phase 4: the rest** (½ day)
- Search Console, listings, mentions, the budget and key collectors, and reply-go.
- Tests:
  - an issue opened by another account is ignored;
  - Claude opens a PR and never merges or deploys.

**Later: more products.** Each product gets its own PostHog project and a config entry in `report/`; the email gets one section per product and a combined actions list.

## 10. Setup runbook (Claude drives)

Claude does the setup end to end: in the owner's Chrome through Claude in Chrome, and from the terminal with `gcloud` and `gh`. The owner only acts at the pauses in §10.1. Every step ends with a check, and the run stops at the first one that fails.

### 10.1 Where Claude pauses for the owner

These pauses are fixed. They hold even when the owner has said "do it all".

| Pause | Why | What the owner does |
|---|---|---|
| Creating an account, accepting terms, granting OAuth to an app | It's a legal agreement made in the owner's name | Confirms in chat, or clicks the button |
| Passwords, 2FA, email verification codes, CAPTCHAs | Claude never handles them | Types them |
| Secret values: PostHog personal key, Sentry auth token, Resend key, GitHub PAT | Claude never types a secret into a field or reads one back | Creates the key in the vendor page Claude has opened, then pastes it straight into the target, using the command Claude gives |
| Anything on the billing account (budget) | Billing change | Says "go" for that step |
| Production changes: deploy, DNS at GoDaddy, IAM, uptime checks and alert policies | Production | Says "go" per phase. One go covers the listed steps of that phase only |

Public identifiers are not secrets, so Claude handles them directly: the PostHog project token (`phc_…`, shipped in the site's JavaScript) and the Sentry DSN (sent by every client).

**Secret paths.** The owner runs each of these and pastes the value at the prompt:
- **Cloud Run:** `! gcloud secrets create <name> --data-file=-`;
- **GitHub Actions:** `! gh secret set <NAME> -R khalidsaidi/eksplane`.

Claude then sets access with `gcloud secrets add-iam-policy-binding` and checks that the secret exists by its metadata, never its value.

### 10.2 PostHog (Phase 1)

1. Sign up at us.posthog.com. **Owner click:** create the account and accept the terms.
   - Organization: the owner's name, as an umbrella for all their products.
   - First project: **Eksplane**, on the free plan. No card, no trial.
2. Project settings:
   - session replay **off**;
   - autocapture **off** (only named events);
   - **Web analytics → Cookieless server hash mode on**;
   - IP data capture **off** ("Discard client IP data");
   - timezone America/Edmonton.
3. Copy the `phc_` project token into `hosting/public` (posthog-js init) and into the Cloud Run env as `POSTHOG_TOKEN`. It's public, so no secret is needed.
4. Personal API key for the digest: scope `query:read` on the Eksplane project only. **Owner:** pastes it with `gh secret set POSTHOG_API_KEY`.
5. Check: Claude sends one test event from a local run, sees it in PostHog's activity view, then deletes it.
6. After instrumentation is deployed, build the "Eksplane daily" dashboard (§9 Phase 1) and create a daily 06:30 subscription to the owner's address.

### 10.3 Sentry (Phase 1)

1. Sign up at sentry.io. **Owner click:** create the account and accept the terms. Developer (free) plan; the organization is the owner's umbrella name.
2. Create the project `eksplane-mcp` (platform: Python, ASGI).
3. Org settings: **Require data scrubber on**, **Prevent storing of IP addresses on**.
4. The DSN goes into the Cloud Run env as `SENTRY_DSN`; it's not a secret.
5. Alerts: a new issue emails the owner. That's the default; Claude checks it's present.
6. Auth token for the digest: org-level, `event:read` only. **Owner:** `gh secret set SENTRY_TOKEN`.
7. Check: a forced test error from a local run arrives without its marker input; then resolve it.

### 10.4 Uptime and alerts (Phase 2, needs go)

From the terminal, in eksplane-prod-fb7c7f:
- `gcloud monitoring uptime create` for both checks (§2.5): a `POST` with a JSON body, a content matcher on `"version"`, and user agent `eksplane-uptime`, which the usage counts exclude;
- an email notification channel for the owner's address;
- an alert policy that fires after 2 failures.

Check: Claude temporarily points a third, disposable check at `/does-not-exist`, sees the alert email arrive, then deletes that check.

### 10.5 Budget (Phase 0, needs go)

In the console, at Billing → Budgets & alerts (the CLI's quota project can't reach the budgets API; see the audit):
- a budget of $10/month on project eksplane-prod-fb7c7f;
- thresholds at 50%, 90% and 100% of actual spend and 100% of forecast;
- email to billing admins.

Check: the budget is listed with 4 thresholds.

### 10.6 Renovate (Phase 0)

1. Add `renovate.json` on a branch:
   - `config:recommended`;
   - the `terraform` and `helmv3` managers on;
   - weekly schedule;
   - a group for AWS providers;
   - `dependencyDashboard: true`.
2. Install the Mend Renovate GitHub app on **khalidsaidi/eksplane only**. **Owner click:** the GitHub app permission grant.
3. Check: the onboarding PR appears, then the dashboard issue lists the outdated providers and charts found in the audit.

### 10.7 GitHub security (Phase 0, needs go)

```
gh api -X PATCH repos/khalidsaidi/eksplane -f 'security_and_analysis[secret_scanning][status]=enabled' -f 'security_and_analysis[secret_scanning_push_protection][status]=enabled'
gh api -X PUT repos/khalidsaidi/eksplane/vulnerability-alerts
```

Check: both alert APIs return lists, and `gh api repos/khalidsaidi/eksplane --jq .security_and_analysis` shows secret scanning and push protection `enabled`.

### 10.8 Search Console (Phase 4, needs go)

1. Add the domain property `eksplane.xyz` in Search Console under the owner's Google account.
2. Add the TXT record at GoDaddy DNS, then verify.
3. Submit `https://eksplane.xyz/sitemap.xml`.
4. Grant the digest's WIF service account Restricted (read) access.

Check: the property shows "Ownership verified" and the sitemap shows "Success". Data starts after about 2 days.

### 10.9 Resend and mail DNS (Phase 3, needs go)

1. Sign up at resend.com. **Owner click:** create the account and accept the terms.
2. Add the domain `send.eksplane.xyz`, region us-east-1.
3. At GoDaddy, add Resend's records exactly as shown: the SPF TXT and MX on `send`, and the DKIM TXT. Point DMARC's `rua` to the owner.
4. API key, send-only, limited to that domain. **Owner:** `gh secret set RESEND_API_KEY`.
5. Check: Resend shows the domain as Verified. A dry-run send to the owner passes SPF, DKIM and DMARC in Gmail's "Show original". The owner adds the Primary filter (§5), or Claude adds it in Gmail on the owner's go.

### 10.10 Digest identity (Phase 3, needs go)

1. Create a service account `eksplane-digest@` with:
   - Monitoring Viewer;
   - Secret Manager Viewer, for metadata only;
   - read access to the budget object.
2. Add a Workload Identity Federation pool and provider for GitHub, limited to `repo:khalidsaidi/eksplane:ref:refs/heads/main`, so there are no keys to store.
3. Fine-grained PAT, read-only (Administration, Contents, Metadata, Security events) on the one repo. **Owner:** creates it at the page Claude opens, then runs `gh secret set GH_READ_TOKEN`.

Check: a `workflow_dispatch` dry run reads every source, or names exactly which one it couldn't read.

## 11. Open questions for the owner

Each has a recommended answer; reply with a number to change it.

1. **Returning users:** v1 counts active days, not people. **Recommend:** wait for the header-name discovery (§2.4). If assistants send a stable session id, count returning users by its hash; otherwise accept active days.
2. **PostHog vs Plausible for the site:** **Recommend PostHog,** for one tool, free, with site and tool-call funnels in one place. Plausible ($9/month) is simpler if PostHog feels heavy.
3. **Listing status that is only in email** (the OpenAI review): **Recommend manual for now.** Check it when an email arrives. Reading Gmail from CI isn't worth a long-lived OAuth token for one signal.
4. **Send time:** **Recommend 13:30 UTC** (06:30 MST, 07:30 MDT). GitHub cron has no time zones.
5. **Sender:** **Recommend Resend** on `send.eksplane.xyz`.
6. **Count script traffic as use?** **Recommend no;** show it separately as "unattributed".
7. **Do Phase 0 now?** **Recommend yes.** It saves about $27/month, closes the security gap and costs an hour.
8. **Publish a recommended EKS version** (1.36 today, with standard support to 2027-08-02) and let Renovate raise the pins? **Recommend yes,** with each bump as its own tested PR.
9. **Back up the registry signing key** to Secret Manager? **Recommend yes.** It exists on one laptop only.
