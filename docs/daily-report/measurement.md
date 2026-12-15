# Adoption measurements

The daily report reads the private Claude publisher snapshot, Cloud Logging,
PostHog, GitHub traffic and Search Console. It runs in the private
`khalidsaidi/eksplane-reports` workflow. Use **Run workflow** with **dry run**
selected to inspect the report artifact without delivering an issue.

## Which figures answer which questions?

- **Installed and active accounts** come from the two Claude publisher Usage
  pages. The plugin counts installs, distinct installer accounts, active accounts,
  new accounts and invocations. The connector counts accounts attempting to
  connect, connected accounts and accounts calling tools. The two sets can
  overlap. Loads, sessions, sync reach, installs and uses have different units.
  Anthropic suppresses small breakdowns. An absent breakdown is unknown.
- **Repeat activity** can be established when daily active account totals exceed
  the distinct count in exactly the same window. The difference measures extra
  active days. It cannot determine a distinct returning count by itself.
  Active days in the hosted request logs alone cannot establish retention.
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

The report uses Edmonton days for MCP and site counters. Claude and GitHub
use their own dated UTC observations. Compare consecutive 1, 7 and 30 day
windows only with complete coverage. Daily snapshots fill out the history.
Gaps remain unknown. The current publisher snapshot carries its own date even
when re-rendering a historical report. Data over two reporting days behind
raises a warning. The private collector uses the publisher's signed-in Chrome
profile and reads only the dedicated usage pages. It keeps no cookies or tokens.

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
tools/call requests to each distributed hosted URL. Inspect the private dry-run snapshot. The `marked` rows
should increase and the assistant counts should exclude the checks. Test the
website at `/?purpose=test` and check the opt-in and default local paths
separately. The private workflow's artifact includes HTML, text, Markdown and JSON.
