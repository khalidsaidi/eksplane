# Eksplane daily report: architecture

Status: proposal, 2026-12-06. Built from [audit.md](audit.md). Nothing here is deployed.

**Purpose:** every morning, tell the owner what to do today to win real users for Eksplane, and whether anything is broken. A line that doesn't change what the owner does today is cut.

## 1. Content spec

The email has these blocks; empty blocks are dropped. **Send order:** subject, headline, since-yesterday, **Actions**, funnel, where people get stuck, wins, all-clear, footer. Actions come straight after the headline because they are the reason to open the mail; the numbering below is by definition, not position.

1. **Subject: the verdict.** `Eksplane · <n> action(s) · <headline fact> · <health word>`. The headline fact is the most important change, picked in this order: first-ever event (first ChatGPT call, first star) › a funnel stage moving ±50% with a base of at least 20 › tool calls yesterday. The health word is `all healthy`, `1 issue` or `down`. Example: `Eksplane · 2 actions · first tool call from ChatGPT · all healthy`.
2. **Headline:** one sentence of at most 30 words giving yesterday's real use and the single most important thing to do.
3. **Since yesterday:** at most 4 chips for things that happened in the last 24 h, such as a new listing state, a release, a new crawler family, a first-time client or an incident. Omitted when nothing happened.
4. **Funnel table:** one row per stage (Seen, Evaluated, Installed, Activated, Got value, Came back, Spread). Columns: yesterday, 7-day average, change, 7-day spark (Unicode ▁▂▃▅▇), source. A stage that isn't measured says "not measured yet", once, linked to the phase that adds it.
5. **Where people get stuck:** shown only with data. Top failing rules, docs searches with no good hit, plan verdicts, connections without a call, by assistant.
6. **Actions:** each problem appears once, ranked by impact × urgency (§2.4). Each row has:
   - title, the problem as a fact;
   - evidence, the numbers and their source;
   - why it matters, in one line;
   - the step to take, one concrete action;
   - a link to exactly where to act (a console page, PR or file line);
   - effort (`5 min`, `1 h`, `half day`);
   - who does it: **you**, or **Claude, reply go**.

   Health issues, freshness issues and gaps are not listed separately: each becomes one action or stays quiet.
7. **Wins:** at most 3 lines, such as a first user, a new listing approved or a new star.
8. **All clear:** one line naming the checked areas with no issue, for example "All clear: uptime 100%, 0 errors, TLS 87 d, domain 362 d, CI green, spend $0.03/day".
9. **Sources and gaps footer:** every source with its freshness, what it misses, the run time and report version, and a link to the dry-run JSON.

## 2. Statistics rules

1. **One window.** "Yesterday" is the last full day in America/Edmonton time, compared with the mean of the 7 days before it. Late sources (Search Console, about 2 days behind) show their own date in the row, never mixed into yesterday.
2. **Small numbers.** Below 20 on either side, show raw values ("3 vs 1.4/day"), never a percentage. Show a percentage only when both sides are at least 20 and the change is at least 25%. Anything smaller counts as "flat".
3. **Bots are separate everywhere.** Classes, checked in order:
   - **assistant:** `Claude-User`, `claude-code*`, `openai-mcp`, `codex-mcp-client`, `cursor*`, `vscode*`, `windsurf*` and `gemini*`;
   - **known crawler:** a maintained list (117 names today) plus a regex for bot|probe|crawler|liveness|monitor|index|scanner;
   - **behavioral bot:** an `initialize` from the same daily id every ≤ 15 min with no tool call;
   - **script:** `python-*`, `node`, `curl`, `undici`, `axios`, `Bun` or an empty user agent;
   - **browser:** `Mozilla*` on GET.

   Only assistant traffic counts as use. Script traffic is shown separately as "unattributed", because real users with SDKs land there too.
4. **Ranking actions:** score = impact (3 when it blocks users or loses data, 2 when it costs money or users, 1 for hygiene) × urgency (3 when due today, 2 within 7 days, 1 later). Ties are broken by effort, smallest first.
5. **Returning users.** With the daily-rotating id (§3.2) a person cannot be followed across days, so "Came back" counts **active days per week by assistant**, not people. A real returning-user count needs a 7-day salt, which is owner question 1.

## 3. Instrumentation to add

Every item lists its fields, where it lives and its privacy effect.

1. **Every MCP method, not just two.** Extend the `mcp_usage` line in `hosted.py` to cover `tools/list`, `resources/list`, `prompts/list`, notifications and errors. Fields: `method`, `tool`, `client`, `proto` (protocol version header), `outcome`. Privacy: no change, since these are already metadata.
2. **Daily anonymous id.** `cid = HMAC-SHA256(daily_salt, ip + "|" + user_agent)[:16]`.
   - The salt is generated at the first request of each UTC day, kept only in memory and in Secret Manager version `usage-salt-YYYYMMDD`, and that version is destroyed after 48 h.
   - Raw IPs are never written.
   - Behind Anthropic's or OpenAI's proxy the id identifies the proxy egress, so those clients are counted by sessions, not people (gap stated in the footer).

   Privacy: new, so the policy needs updating (§10).
3. **Outcome per call**, computed from the result and never from the input:
   - `check_tfvars`: `ok`, number of errors and warnings, failing variable names (only those present in contracts.json), `rule_id` (to add to VALIDATIONS), `parse_error`;
   - `check_chart_values`: `ok`, error count, schema paths with values stripped;
   - `review_plan`: verdict and the four counts;
   - `search_docs`: `hit` = `good` (score ≥ 4), `weak` or `none`, and the result count, never the query;
   - `describe_inputs` and `list_components`: the component;
   - any tool: `error_class`.

   Privacy: no content is logged; variable names are public schema.
4. **Header-name discovery (temporary, 7 days).** Log the sorted list of request header *names*, never values, from assistant clients. This shows whether Anthropic or OpenAI send a session id that could count sessions.
5. **Site traffic and install events.**
   - Turn on Firebase Hosting's Cloud Logging integration to get server-side page views with no cookies and no banner.
   - Add `POST /e` on Cloud Run accepting only `{"n": "<event>"}` from an allowlist (`copy_config_claude`, `copy_config_chatgpt`, `copy_config_codex`, `open_repo`, `open_docs`), sent with `navigator.sendBeacon`. It logs the event, the referrer's host only, and the daily id.
   - Add `/sitemap.xml`.
6. **Search Console.** Verify eksplane.xyz with a DNS TXT record and grant the report's service account read access.
7. **External probe.**
   - A Cloud Monitoring uptime check every 5 minutes from 3 regions: `POST https://eksplane.xyz/mcp` running `tools/call release_info`, expecting `"version"` in the body, with a 10 s timeout.
   - A second check on `/health`.
   - An alert policy that emails the owner after 2 consecutive failures. This is separate from the daily mail; outages alert immediately.

## 4. Collectors

One module per source. Each returns `{ok, as_of, data, gaps}`. **A collector that fails produces a Watch action ("GitHub traffic could not be read: 403"), never a zero.**

| Collector | Inputs | Auth | Quota | Fails as |
|---|---|---|---|---|
| usage | BigQuery `usage.mcp_usage` (log sink) | runner service account, BigQuery Data Viewer | trivial | Watch |
| requests | BigQuery `usage.requests` (Cloud Run request log sink) | same | trivial | Watch |
| site | BigQuery `usage.hosting` (Hosting log sink) | same | trivial | Watch |
| github | `/repos/…`, `/traffic/{views,clones,popular/*}`, `/stargazers`, runs on main, security APIs | fine-grained PAT, read-only on the repo, in Secret Manager | 5,000/h | Watch |
| mentions | GitHub code search `eksplane.xyz` and `khalidsaidi/eksplane` | same PAT | 10/min | quiet; retried the next day |
| registry | `registry.modelcontextprotocol.io/v0/servers?search=xyz.eksplane` | none | — | Watch |
| search | Search Console `searchanalytics.query` | service account added to the property | 1,200/min | Watch, with its date shown |
| listings | Gmail `from:(tm.openai.com OR anthropic.com) Eksplane newer_than:2d` | owner OAuth, `gmail.readonly`, refresh token in Secret Manager (owner question 3) | — | the last known state, labelled "as of" |
| probe | Cloud Monitoring uptime results and alert incidents | runner service account, Monitoring Viewer | — | Watch |
| freshness | EKS calendar (`docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.md`), `registry.terraform.io/v1/providers/hashicorp/*`, Helm `index.yaml` for the 5 charts, Terraform checkpoint API; pins parsed from `main` | none | — | Watch |
| cost | Monitoring `billable_instance_time` × list price; billing export when enabled | Monitoring Viewer | — | estimate, labelled as such |
| tls-domain | TLS handshake to eksplane.xyz; RDAP `rdap.centralnic.com/xyz/domain/eksplane.xyz` | none | — | Watch |

## 5. Storage

- **Log sinks to BigQuery** (dataset `usage`, us-central1, tables partitioned by day, 400-day partition expiry):
  - `mcp_usage`: `jsonPayload.message="mcp_usage"`;
  - `requests`: Cloud Run request logs with these fields only: time, method, status, latency, client class, user-agent product, size;
  - `hosting`: page views.

  Cloud Logging's 30-day default is too short for trends, and GitHub's 14 days even shorter.
- **Daily snapshot:** `gs://eksplane-reports/snapshots/YYYY-MM-DD.json`, the normalized output of every collector. Trends and "since yesterday" are computed from snapshots, so a source outage doesn't erase history.
- **Rendered output:** `gs://eksplane-reports/sent/YYYY-MM-DD.{html,txt,json}`.
- **Retention:** raw tables 400 days, snapshots and renders kept indefinitely (kilobytes each).
- **Cost:** under $0.10/month at today's volume (BigQuery storage is pennies; the first 10 GiB is free).

## 6. Runtime

- **Runner:** a Cloud Run **Job** `eksplane-report` in `eksplane-prod-fb7c7f`, from a `report/` package in this repo (Python, sharing the MCP server's classification code).
- **Scheduler:** Cloud Scheduler at 06:30 America/Edmonton daily, calling the job with OIDC.
- **Secrets:** Secret Manager only: GitHub PAT, Gmail refresh token, sender API key and the daily salt. No secrets in env files, the repo or logs.
- **Idempotency:** the job takes a lock object `gs://…/locks/YYYY-MM-DD` with `ifGenerationMatch=0`. A second run that day renders but doesn't send unless `--resend` is passed.
- **Dry run:** `--dry-run` collects and renders, writes `out/report.{html,txt,json}` and sends nothing. CI runs it against recorded fixtures.
- **Backfill:** `--date YYYY-MM-DD` rebuilds a snapshot from BigQuery and the stored sources. GitHub traffic can be backfilled for 14 days only; older gaps are marked.
- **Service account** `eksplane-report@` with least privilege: BigQuery Data Viewer and Job User, Monitoring Viewer, Storage Object Admin on the reports bucket, and Secret Accessor on its own secrets.

## 7. Delivery

- **Sender:** `Eksplane <report@eksplane.xyz>` through Resend (or any provider with DKIM on a custom domain).
- **DNS at GoDaddy:**
  - SPF `include:` the provider on the sending subdomain (for example `send.eksplane.xyz`);
  - the provider's DKIM CNAMEs;
  - DMARC: a record already exists (`p=quarantine; rua=mailto:dmarc_rua@onsecureserver.net`, GoDaddy's default). Keep `quarantine` and point `rua` to the owner.

  Mail that fails DKIM today would be quarantined, so the DKIM records must exist before the first send.
- **Gmail Primary:** a sender can't guarantee the Primary tab. To maximise the chance:
  - personal tone, one recipient, no marketing headers or tracking pixels, and few images (none needed);
  - a stable From;
  - the owner adds one Gmail filter (`from:report@eksplane.xyz` → Never send to spam, Categorize as Primary). This is the only reliable method.
- **HTML:** a 600 px single column with table-based layout and inline CSS only; system fonts; no images, with sparks as Unicode; colours checked against both light and dark mode (no pure white or black backgrounds; Gmail's forced dark mode is handled by mid-tone status colours, each with a text label: "Act", "Watch", "OK").
- **Rendering checks:** Gmail web, the Gmail iOS and Android apps, and Apple Mail, using a screenshot test in CI.
- **Plain-text twin:** the same content, same order, aligned columns, always sent as `multipart/alternative`.
- **No unsubscribe link,** since the single recipient is the owner. `List-Unsubscribe` is omitted on purpose, to avoid a bulk-mail signal.
- **Failure alerting:** if the job fails or no mail has gone out by 08:00, a Cloud Monitoring alert on the job's failure metric emails the owner through the default notification channel, independently of the report's own sender.

## 8. The "reply go" loop

v1 doesn't parse email.
- Each Claude-doable action has a **"Claude: go"** link to `github.com/khalidsaidi/eksplane/issues/new?labels=claude-go&title=<action-id>&body=<evidence>`.
- Opening the issue is the approval. GitHub authenticates the owner, and the issue records the decision.
- A Claude Code GitHub Action (or a scheduled Claude task) picks up `claude-go` issues opened by the owner's account only, then works on a branch and opens a PR that references the issue.

**Claude may:** change code, docs and config in this repo; run tests; open PRs; comment on the issue.

**Claude may not, without a separate approval in the issue thread:**
- merge;
- deploy;
- run `deploy_*.sh --execute`;
- change DNS, IAM, billing, secrets or the scheduler;
- send email;
- publish to registries or directories;
- touch the registry signing key.

Every action id is single-use and expires after 7 days.

v2 (optional): email replies through inbound mail on `reply.eksplane.xyz`, accepted only when DMARC passes for the owner's Gmail address, the message contains `go <action-id>`, and the id is unexpired. Each reply is turned into the same issue.

## 9. Monthly cost (estimate)

| Item | $/month |
|---|---|
| Cloud Run Job, 1 run/day × ~60 s | ~0 (free tier) |
| Cloud Scheduler, 1 job | 0 (3 free per account) |
| BigQuery storage and queries | < 0.10 |
| Cloud Logging, extra ingestion (hosting and usage) | < 0.50 |
| Uptime checks, 2 × every 5 min | 0 (within the free allotment) |
| Secret Manager, ~5 secrets | ~0.30 |
| GCS snapshots | < 0.01 |
| Email (Resend free tier, 3,000 a month) | 0 |
| **Report total** | **< $1** |
| MCP server today, for comparison | ~$27; drops to about $0 once `GET /mcp` returns 405 immediately (action 1 in the sample) |

## 10. Privacy-page changes

In `hosting/public/privacy/index.html`, change "They set no cookies and run no analytics." to say pages set no cookies and page views and named clicks are logged server-side (item 4), and replace the request-log paragraph under "The MCP server" with text that states:
1. Request logs (time, path, response code, IP address and user agent) are kept by Google Cloud for about 30 days. A reduced copy **without IP addresses** (time, method, status, latency, client type) is kept for up to 400 days for usage statistics.
2. For each MCP request the server records the method, the tool name, the assistant's product name and a coarse outcome (for example "passed", "3 errors", "no good search result", a plan verdict, and the names of failing settings from Eksplane's public schema). It never records what you sent.
3. To count visitors without cookies, the server derives a pseudonymous id from the IP address and user agent with a key that changes every day and is deleted within 48 hours. Ids from different days can't be linked.
4. eksplane.xyz page views are logged server-side by Firebase Hosting, plus a few named click events (such as "copied the Claude config") with no cookies.
5. Rate limiting still counts requests per IP address in memory for one minute.

## 11. Build plan

Smallest useful version first. Each phase has acceptance tests that must pass before the next one starts.

**Phase 0: fix what the audit found** (small; it changes behaviour, not the report)
- `GET /mcp` returns 405 immediately.
  - Test: `curl -m 5 -X GET https://eksplane.xyz/mcp` returns 405 in under 1 s.
  - Test: billable instance time per day drops by at least 80% within 48 h.
- Enable Dependabot alerts and secret scanning with push protection.
  - Test: the security APIs return lists, not "disabled".

**Phase 1: real usage numbers** (½ day)
- Instrumentation §3.1–3.3, the BigQuery sinks and the privacy text.
  - Test: unit tests prove no input text or IP reaches the log line, extending the existing test.
  - Test: a call through Claude, ChatGPT and curl each produces one line with the right class and outcome within 3 minutes.
  - Test: the privacy page is updated before the instrumentation is deployed.

**Phase 2: the smallest useful email** (1 day)
- Collectors: usage, requests, github, registry, tls-domain and cost.
- Content: subject, headline, funnel (Seen, Activated, Got value, Spread), actions, all-clear line and footer.
- Runner, scheduler, dry run, sender, DNS and failure alert.
  - Test: the dry run against fixtures matches the golden HTML and text.
  - Test: a broken collector produces a Watch action.
  - Test: the first live mail arrives in Gmail with SPF, DKIM and DMARC passing (checked with "Show original").
  - Test: a second run the same day doesn't send.

**Phase 3: complete funnel** (1 day)
- Hosting logs, the `/e` beacon, sitemap, Search Console, the probe and alerting, the "where people get stuck" block, and the header-name discovery.
  - Test: each funnel stage shows a number or "not measured yet" with a reason.
  - Test: stopping the server makes the probe alert within 10 minutes.

**Phase 4: freshness, listings and reply-go** (1 day)
- Freshness collectors, Gmail listings, and `claude-go` issues with a Claude GitHub Action.
  - Test: an artificially old pin raises one action.
  - Test: an issue from another account is ignored.
  - Test: Claude opens a PR and never merges or deploys.

**Phase 5 (later): multi-product.** The collector interface and content spec are product-agnostic. Another product plugs in by supplying a config (domain, service, repo, listings), and the email gets one section per product plus a combined actions list.

## 12. Open questions for the owner

Each has a recommended answer; reply with a number to change it.

1. **Returning users:** daily salt only (no cross-day linking), or a 7-day salt so returning users can be counted? **Recommend: 7-day salt.** It answers "came back", the privacy cost is small, and the policy can say so.
2. **Send time and zone:** **Recommend: 06:30 America/Edmonton.** The data is complete by then and it's before the workday.
3. **Gmail access for listing status:** **Recommend yes,** `gmail.readonly` limited by the query in §4. Otherwise listing state is only what the public registry shows.
4. **Sender:** **Recommend Resend** on `send.eksplane.xyz`, free tier, with DKIM in GoDaddy.
5. **Reply-go:** **Recommend v1 GitHub-issue links,** not email parsing, for authenticated, auditable approval.
6. **Count script traffic as use?** **Recommend no,** shown separately as "unattributed". Real users with SDKs land there, but so do most bots.
7. **Fix `GET /mcp` and enable Dependabot and secret scanning now,** before building the report? **Recommend yes.** It saves about $27/month and closes the security gap.
8. **Publish a recommended EKS version in the docs** (1.36 today, with standard support to 2027-08-02), and raise the provider and chart pins? **Recommend yes,** as its own tested PR; the report then tracks it.
9. **Back up the registry signing key** to Secret Manager. **Recommend yes.** It exists on one laptop only.
