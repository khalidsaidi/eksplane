# Adoption measurements

The daily report compares the last completed day with the previous day using
Cloud Logging, PostHog, GitHub traffic and Search Console. The [Daily report workflow](../../.github/workflows/daily-report.yml)
runs on the public repository's main branch. Resend sends one private email
to the owner. A separate private repository stores snapshots, pending messages,
delivery receipts and optional publisher exports. Credentials come from the
main-only `daily-report` environment and Google Workload Identity Federation.

Checks start at 08:17 UTC and repeat throughout the day to cover missed runs.
Each check considers the two most recent days completed in both Edmonton and
Vancouver, newest first. A saved receipt skips that date. A retry uses the same
email and provider key for up to 24 hours. After that the operator must check
the provider's delivery history before retrying the affected date.

In **Actions → Daily report → Run workflow**, leave **dry_run** selected to
check collection and rendering without sending or saving anything. No public
artifacts contain report data. For a private local preview, use a temporary
directory and configure the desired source credentials in your shell.

```sh
work=$(mktemp -d)
REPORT_QUOTA_PROJECT=eksplane-prod-fb7c7f python -m report --dry-run --data "$work" --out "$work/out"
```

## Which figures answer which questions?

- **Claude.ai installs and active plugin accounts** come from the daily rows
  of the optional [Claude publisher CSV exports](https://claude.com/docs/connectors/building/after-publishing.md#track-published-plugin-usage).
  The private report reads only dated counts in `publisher/plugin.csv` and
  `publisher/connector.csv`. Empty cells and days past the export cutoff remain unknown. The scheduled workflow has no interactive login
  and does not require a desktop or browser. Missing figures stay unavailable.
  The hosted server observes calls and handshakes independently of the export.
  It cannot count installations or identify people.
- **Our organization** is optional. The [Claude analytics API](https://platform.claude.com/docs/en/api/organization/analytics/plugins/list)
  uses a scoped `ANTHROPIC_ANALYTICS_KEY` for aggregate daily installer and
  invocation counts. These figures cover only that organization. A single
  account can use both plugins. No per-member data is requested, and no
  organization count is subtracted from marketplace figures or MCP requests.
- **Discovery and intent** include search impressions and clicks, GitHub visits
  and clones, site views, referral categories, movement between pages and copies
  of setup or trial instructions. Automated clients can contribute to these
  numbers. No browser fingerprint is used. A copy does not confirm installation.
- **Tool activity** counts one incoming call even if it fails. Discovery,
  initialization and a returned outcome each have separate meanings.
  Validation findings, malformed input, an empty search, a risky plan, a tool
  error and an unobserved response require different follow-up.
- **Local activity** is off by default. The optional
  [local reporting flag](../../mcp-server/README.md#optional-local-usage-reporting)
  sends only categories. The first observed call per client category on a device
  marks a first use. The first call on another UTC day marks a return. The first
  call per process has previous tool `start`. A reset, shared machine or
  multiple profiles can affect these counts. No local file contents leave the
  machine. Previewing commands cannot establish that a deployment ran.

## Reading the results

Each row compares the report date with the preceding calendar date. The day-by-day
table shows each client's calls for the last seven dates. Tool outcomes, errors,
website paths and local activity describe the report day alone. The report uses
Edmonton dates for MCP and website activity and UTC dates for Claude and GitHub.
The JSON artifact retains longer comparisons separately under `trends`.

Each connection source has its own daily handshakes, tool-list requests and
tool calls. The hosted service counts these independently of publisher data.
Clients can list tools automatically. An unlabelled Claude request does not
establish whether the caller installed the plugin or configured MCP directly.

The URL parameter `via` distinguishes `claude-plugin`, `codex-plugin`,
`openai-plugin`, `registry`, `site`, `guide` and explicitly marked `direct`.
These are distribution labels supplied by clients. Shared URLs can travel
between products. Old or stripped labels remain unknown. The OpenAI package
label measures use only after a client receives that package.

Use the `X-Eksplane-Purpose` header or `purpose` URL parameter with
`owner`, `test`, `development`, `ci`, `deployment`, `monitor` or `review`.
Use `--usage-purpose test` with local opt-in probes. Marked activity,
recognized probes, monitors, scripts, unknown clients and evaluations are
excluded from assistant totals. Owner sessions and vendor evaluations without
a marker can still be present. Provider account aggregates cannot be filtered.

Cloud Run arrivals are authoritative for call counts. The matching outcome and
PostHog copy use a fresh UUID for that single event. The collector counts each
key once per source and compares sets for site events, local events and tool
calls, excluding monitoring. It retains aggregate matches and differences,
never the keys. Legacy events can only be compared as counts. Delays, missing
responses, outages and different instrumentation dates can cause discrepancies.
The report falls back to PostHog when logs fail. It never adds both counts.

The report separates a documented launch check and flags the OpenAI submission
sequence as possible evaluation traffic. A rapid trial, proof lookup, configuration
check, plan review and one or two searches within 90 seconds can also be a real
evaluation by a prospective user. The report preserves the flagged count separately.

For a controlled check, run `python hosting/check_adoption.py` with the server's
HTTP dependencies installed. This sends tagged initialize, tools/list and
tools/call requests to each distributed hosted URL. Inspect the local dry-run snapshot. The `marked` rows
should increase and the assistant counts should exclude the checks. Test the
website at `/?purpose=test` and check the opt-in and default local paths
separately. Local output includes HTML, text, Markdown and JSON.
