"""One function per source. Each returns {"ok", "as_of", "data", "error"}; a failure is reported, never a zero."""

import datetime as dt
import json
import os
import re
import socket
import ssl
import time

from . import adoption, claude_org, config

UTC = dt.timezone.utc


class Skip(Exception):
    """A source that isn't configured (its key isn't set): reported once in the footer, not as a failure."""


def _need(*names):
    missing = [n for n in names if not os.environ.get(n)]
    if missing:
        raise Skip(f"not configured ({', '.join(missing)} not set)")


def _result(fn, *args):
    started = dt.datetime.now(UTC).isoformat(timespec="seconds")
    try:
        return {"ok": True, "as_of": started, "data": fn(*args), "error": None}
    except Skip as exc:
        return {"ok": True, "as_of": started, "data": None, "error": None, "skipped": str(exc)}
    except Exception as exc:  # one broken source must not stop the report
        return {"ok": False, "as_of": started, "data": None, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


class Http:
    def __init__(self, client=None):
        if client is None:
            import httpx

            client = httpx.Client(timeout=30, headers={"user-agent": "eksplane-report/1"}, follow_redirects=True)
        self.client = client

    def get(self, url, **kw):
        r = self.client.get(url, **kw)
        r.raise_for_status()
        return r

    def post(self, url, **kw):
        r = self.client.post(url, **kw)
        r.raise_for_status()
        return r


# --- PostHog -----------------------------------------------------------------------------------------------------

def _hogql(http, sql):
    key = os.environ["POSTHOG_API_KEY"]
    r = http.client.post(f"{config.POSTHOG_HOST}/api/projects/{config.POSTHOG_PROJECT}/query/",
                         headers={"authorization": f"Bearer {key}"},
                         json={"query": {"kind": "HogQLQuery", "query": sql}, "name": "eksplane-report",
                               "refresh": "force_blocking"})
    if r.status_code >= 400:  # PostHog explains bad queries in the body; it never contains the key
        raise RuntimeError(f"PostHog {r.status_code}: {r.text[:300]}")
    body = r.json()
    return [dict(zip(body["columns"], row)) for row in body["results"]]


def posthog(http, day):
    """Usage, outcomes, stuck points and site traffic for `day` and the 7 days before it (Edmonton dates)."""
    _need("POSTHOG_API_KEY")
    tz = config.TIMEZONE
    start = (day - dt.timedelta(days=7)).isoformat()
    end = day.isoformat()
    d = f"toDate(toTimeZone(timestamp, '{tz}'))"
    window = f"{d} >= toDate('{start}') AND {d} <= toDate('{end}')"
    # Match the same per-event keys across systems. Never group users by the shared PostHog anonymous ID.
    sql = f"""SELECT toUnixTimestamp64Micro(timestamp) AS micros, toString(uuid) AS event_uuid,
           toString({d}) AS day, event, properties.method AS method,
           properties.class AS kind, properties.client AS client, properties.channel AS channel,
           properties.tool AS tool, properties.outcome AS outcome, properties.event_id AS event_id, properties.purpose AS purpose,
           properties.page AS page, properties.action AS action, properties.referrer AS referrer,
           properties.previous AS previous, properties.source AS source, properties.activity AS activity, properties.hit AS hit, toString(properties.ok) AS ok,
           properties.error_class AS error_class
           FROM events WHERE {window} AND (event IN ('mcp_tool_call','site_usage','local_usage')
           OR (event='mcp_request' AND properties.method='initialize' AND properties.class IN ('assistant','internal','review')))
           AND coalesce(properties.class,'') != 'monitor'
           AND coalesce(properties.client,'') != 'GoogleStackdriverMonitoring-UptimeChecks'
           """
    records = []
    while True:
        cursor = ""
        if records:
            from uuid import UUID
            last = records[-1]
            micros, event_uuid = int(last["micros"]), UUID(last["event_uuid"])
            cursor = f" AND (toUnixTimestamp64Micro(timestamp), toString(uuid)) > ({micros}, '{event_uuid}')"
        page = _hogql(http, sql + cursor + " ORDER BY timestamp, toString(uuid) LIMIT 5000")
        for r in page:
            r["micros"] = int(r["micros"])
            r["class"] = r["kind"]
            if r["event"] == "local_usage":
                r["method"] = "local"
            if r["event"] == "site_usage":
                r["method"] = "site"
            if not r["outcome"]:
                r["outcome"] = ("error" if r["error_class"] else "no_result" if r["hit"] == "none"
                                else "success" if r["ok"] == "true" else "findings" if r["ok"] == "false" else "unknown")
            records.append(r)
        if len(page) < 5000:
            break
    data = adoption.summarize(records)
    # Discovery dominates request volume. Aggregate it at the provider and keep
    # tool calls separate so the digest does not export every listing request.
    lists = _hogql(http, f"""SELECT toString({d}) AS day, properties.client AS client,
           properties.channel AS channel, properties.class AS kind, properties.method AS method,
           properties.purpose AS purpose, count() AS n FROM events
           WHERE {window} AND event='mcp_request' AND properties.method IN ('tools/list','prompts/get')
           AND properties.class IN ('assistant','internal','review')
           GROUP BY day, client, channel, kind, method, purpose LIMIT 1000""")
    for row in lists:
        kind = row.pop("kind")
        row["channel"] = adoption.allowed(row["channel"], adoption.CHANNELS)
        if kind == "assistant" and row["client"] in adoption.CLIENTS:
            row.pop("purpose")
            data["channels"].append(row)
        elif kind in {"internal", "review"}:
            row.pop("client")
            data["marked"].append(row)

    # The pre-upgrade website used a browser SDK. Keep its counts separate from new first-party measurements.
    data["site"] = _hogql(http, f"""SELECT toString({d}) AS day, countIf(event = '$pageview') AS views,
           countIf(event LIKE 'copy_config%') AS copies, countIf(event LIKE 'open_%') AS opens
           FROM events WHERE {window} AND properties.$lib = 'web' GROUP BY day""")
    # Only count unexpected metadata. Never retrieve the values themselves.
    audit = _hogql(http, f"""SELECT count() AS checked,
           countIf(isNotNull(properties.arguments) OR isNotNull(properties.plan_json)
             OR isNotNull(properties.content) OR isNotNull(properties.query)
             OR isNotNull(properties.prompt) OR isNotNull(properties.config)
             OR isNotNull(properties.user_id) OR isNotNull(properties.session_id)
             OR isNotNull(properties.install_id) OR isNotNull(properties.email)
             OR distinct_id != 'anon') AS unexpected
           FROM events WHERE {window} AND toString(properties.schema) = '2'
             AND event IN ('site_usage','local_usage','mcp_tool_call','mcp_request')""")
    data["privacy"] = audit[0]
    return data


# --- Sentry --------------------------------------------------------------------------------------------------------

def sentry(http, day):
    _need("SENTRY_TOKEN", "SENTRY_ORG")
    org = os.environ["SENTRY_ORG"]
    headers = {"authorization": f"Bearer {os.environ['SENTRY_TOKEN']}"}
    r = None
    for base in (f"https://{org}.sentry.io", "https://us.sentry.io", "https://sentry.io"):  # region-aware hosts first
        r = http.client.get(f"{base}/api/0/organizations/{org}/issues/", headers=headers,
                            params={"query": "is:unresolved", "statsPeriod": "24h", "limit": 25})
        if r.status_code not in (401, 403, 404):
            break
    r.raise_for_status()
    issues = r.json()
    since = dt.datetime.now(UTC) - dt.timedelta(hours=24)
    def parse(s):
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return {"unresolved": len(issues),
            "new": [{"title": i.get("title", "")[:120], "count": int(i.get("count") or 0), "link": i.get("permalink")}
                    for i in issues if i.get("firstSeen") and parse(i["firstSeen"]) >= since]}


# --- Google Cloud Monitoring: uptime and spend ------------------------------------------------------------------

def _gcp_token():
    import google.auth
    import google.auth.transport.requests

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform",
                                            "https://www.googleapis.com/auth/webmasters.readonly"])
    creds.refresh(google.auth.transport.requests.Request())
    return creds.token


def _auth(token):
    headers = {"authorization": f"Bearer {token}"}
    if os.environ.get("REPORT_QUOTA_PROJECT"):  # local runs with user credentials
        headers["x-goog-user-project"] = os.environ["REPORT_QUOTA_PROJECT"]
    return headers


def _series(http, token, metric_filter, start, end, aligner="ALIGN_NEXT_OLDER", period="300s"):
    url = f"https://monitoring.googleapis.com/v3/projects/{config.GCP_PROJECT}/timeSeries"
    params = {"filter": metric_filter, "interval.startTime": start, "interval.endTime": end,
              "aggregation.alignmentPeriod": period, "aggregation.perSeriesAligner": aligner}
    out, page = [], None
    while True:
        if page:
            params["pageToken"] = page
        body = http.get(url, headers=_auth(token), params=params).json()
        out += body.get("timeSeries", [])
        page = body.get("nextPageToken")
        if not page:
            return out


def _day_bounds(day):
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(config.TIMEZONE)
    start = dt.datetime.combine(day, dt.time(), tz).astimezone(UTC)
    end = start + dt.timedelta(days=1)
    return start.isoformat().replace("+00:00", "Z"), min(end, dt.datetime.now(UTC)).isoformat().replace("+00:00", "Z")


def gcp(http, day):
    token = _gcp_token()
    start, end = _day_bounds(day)
    checks = {}
    for check_id, label in config.UPTIME_CHECKS.items():
        series = _series(http, token, f'metric.type="monitoring.googleapis.com/uptime_check/check_passed" AND '
                                      f'metric.label.check_id="{check_id}"', start, end)
        points = [p["value"].get("boolValue", False) for s in series for p in s.get("points", [])]
        checks[label] = {"passed": sum(points), "total": len(points)}
    latency = _series(http, token, 'metric.type="monitoring.googleapis.com/uptime_check/request_latency" AND '
                                   f'metric.label.check_id="{next(iter(config.UPTIME_CHECKS))}"', start, end,
                      aligner="ALIGN_MEAN")
    lat = [p["value"].get("doubleValue", 0) for s in latency for p in s.get("points", [])]
    billable = _series(http, token, 'metric.type="run.googleapis.com/container/billable_instance_time" AND '
                                    'resource.label.service_name="eksplane-mcp"', start, end,
                       aligner="ALIGN_DELTA", period="86400s")
    seconds = sum(p["value"].get("doubleValue", 0) for s in billable for p in s.get("points", []))
    cost = seconds * (config.CPU * config.VCPU_SECOND + config.MEMORY_GIB * config.GIB_SECOND)
    return {"checks": checks, "latency_ms": round(sorted(lat)[len(lat) // 2]) if lat else None,
            "billable_seconds": round(seconds), "cost_usd": round(cost, 3)}


ASSISTANTS = re.compile(r"^(claude-user|claude-code|claude|openai-mcp|chatgpt|codex|codex-mcp-client|cursor|vscode|"
                        r"visual-studio-code|windsurf|gemini|mcp-remote)", re.I)
CRAWLERS = re.compile(r"bot|probe|crawler|liveness|monitor|index|scanner|spider|uptime|stackdriver|beat", re.I)
SCRIPTS = re.compile(r"^(python|node|curl|undici|axios|bun|go-http|wget|okhttp|java|unknown$)", re.I)


def traffic_class(client):
    """Same classes as the server's analytics.traffic_class."""
    if CRAWLERS.search(client or ""):
        return "crawler"
    if ASSISTANTS.match(client or ""):
        return "assistant"
    if SCRIPTS.match(client or "unknown"):
        return "script"
    return "other"


def logs(http, day):
    """Tool calls and connections per day and client from the server's mcp_usage log lines (no inputs, no IPs)."""
    from zoneinfo import ZoneInfo

    token = _gcp_token()
    tz = ZoneInfo(config.TIMEZONE)
    start = dt.datetime.combine(day - dt.timedelta(days=7), dt.time(), tz).astimezone(UTC)
    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(), tz).astimezone(UTC)
    body = {"resourceNames": [f"projects/{config.GCP_PROJECT}"], "pageSize": 1000, "orderBy": "timestamp asc",
            "filter": 'resource.type="cloud_run_revision" AND resource.labels.service_name="eksplane-mcp" '
                      'AND jsonPayload.message=("mcp_usage" OR "mcp_outcome" OR "site_usage" OR "local_usage") '
                      'AND NOT jsonPayload.client:"Stackdriver" AND NOT jsonPayload.class="monitor" '
                      f'AND timestamp>="{start.isoformat()}" AND timestamp<"{end.isoformat()}"'}
    records, outcomes, seen = [], {}, set()
    legacy = {}
    while True:
        page = http.post("https://logging.googleapis.com/v2/entries:list", json=body, headers=_auth(token)).json()
        for e in page.get("entries", []):
            identity = (e.get("logName"), e["timestamp"], e.get("insertId"))
            if e.get("insertId") and identity in seen:
                continue
            seen.add(identity)
            p = e.get("jsonPayload") or {}
            when = dt.datetime.fromisoformat(e["timestamp"].replace("Z", "+00:00")).astimezone(tz).date().isoformat()
            client = str(p.get("client") or "unknown")[:40]
            p.update(day=when, micros=int(dt.datetime.fromisoformat(e["timestamp"].replace("Z", "+00:00")).timestamp()*1e6))
            p["class"] = p.get("class") or traffic_class(client)
            if client.startswith("eksplane-"):
                p["class"] = "internal"
            if p.get("message") == "local_usage":
                p["method"] = "local"
            if p.get("message") == "site_usage":
                p["method"] = "site"
            if p.get("message") == "mcp_outcome":
                if p.get("event_id"):
                    outcomes[p["event_id"]] = p
                else:
                    # Old requests have no join key. Reconcile aggregates only, never invent sessions.
                    kind = ("error" if p.get("error_class") else "no_result" if p.get("hit") == "none"
                            else "success" if p.get("ok") else "findings")
                    legacy.setdefault((when, client, p.get("tool")), []).append(dict(p,outcome=kind))
                continue
            records.append(p)
        if not page.get("nextPageToken"):
            break
        body["pageToken"] = page["nextPageToken"]
    for r in records:
        if r.get("method") != "tools/call":
            continue
        if r.get("event_id"):
            result = outcomes.get(r["event_id"], {})
        else:
            bucket = legacy.get((r["day"], r.get("client"), r.get("tool")))
            result = bucket.pop(0) if bucket else {}
        r["outcome"] = result.get("outcome")
        r["failing_inputs"] = result.get("failing_inputs")
        r["verdict"] = result.get("verdict")
    data = adoption.summarize(records)
    return data


def search(http, day):
    """Google Search Console clicks and impressions for the latest 8 days that have data (about 2 days behind)."""
    token = _gcp_token()
    url = ("https://searchconsole.googleapis.com/webmasters/v3/sites/"
           f"{'sc-domain%3A' + config.DOMAIN}/searchAnalytics/query")
    start, end = day - dt.timedelta(days=9), day
    rows = http.post(url, headers=_auth(token),
                     json={"startDate": start.isoformat(), "endDate": end.isoformat(), "dimensions": ["date"]}
                     ).json().get("rows", [])
    queries = http.post(url, headers=_auth(token),
                        json={"startDate": start.isoformat(), "endDate": end.isoformat(), "dimensions": ["query"],
                              "rowLimit": 5}).json().get("rows", [])
    return {"days": {r["keys"][0]: {"clicks": int(r["clicks"]), "impressions": int(r["impressions"])} for r in rows},
            "queries": [{"query": r["keys"][0][:60], "impressions": int(r["impressions"]), "clicks": int(r["clicks"])}
                        for r in queries]}


def key_backup(http, day):
    token = _gcp_token()
    url = (f"https://secretmanager.googleapis.com/v1/projects/{config.GCP_PROJECT}/secrets/"
           f"{config.KEY_BACKUP_SECRET}/versions")
    r = http.client.get(url, headers=_auth(token))
    if r.status_code == 404:
        return {"exists": False}
    r.raise_for_status()
    versions = [v for v in r.json().get("versions", []) if v.get("state") == "ENABLED"]
    return {"exists": bool(versions)}


# --- GitHub ------------------------------------------------------------------------------------------------------

def _gh(http, path, **params):
    token = os.environ.get("GH_READ_TOKEN") or os.environ.get("GITHUB_TOKEN_PUBLIC_READ")
    headers = {"accept": "application/vnd.github+json", "x-github-api-version": "2022-11-28"}
    if token:
        headers["authorization"] = f"Bearer {token}"
    return http.get(f"https://api.github.com{path}", headers=headers, params=params).json()


def _pull_checks(http):
    """Include both Actions checks and commit statuses such as renovate/artifacts."""
    token = os.environ.get("GITHUB_TOKEN_PUBLIC_READ") or os.environ.get("GH_READ_TOKEN")
    if not token:
        return {}
    query = """
    query($owner:String!, $repo:String!) {
      repository(owner:$owner, name:$repo) {
        pullRequests(states:OPEN, first:100, orderBy:{field:CREATED_AT,direction:DESC}) {
          nodes { headRefOid mergeable commits(last:1) { nodes { commit {
            statusCheckRollup { state contexts(first:25) { nodes {
              ... on CheckRun { name conclusion }
              ... on StatusContext { context state }
            } } }
          } } } }
        }
      }
    }"""
    owner, repo = config.REPO.split("/")
    result = http.post("https://api.github.com/graphql", headers={"authorization": f"Bearer {token}"},
                       json={"query": query, "variables": {"owner": owner, "repo": repo}}).json()
    if result.get("errors"):
        return {}
    checks = {}
    for pr in result["data"]["repository"]["pullRequests"]["nodes"]:
        commits = pr["commits"]["nodes"]
        rollup = (commits[-1]["commit"]["statusCheckRollup"] if commits else None) or {}
        failures = [c.get("name") or c["context"] for c in rollup.get("contexts", {}).get("nodes", [])
                    if (c.get("conclusion") or c.get("state")) in {"FAILURE", "ERROR", "TIMED_OUT", "ACTION_REQUIRED"}]
        checks[pr["headRefOid"]] = {"checks": rollup.get("state"), "failed": failures,
                                   "conflict": pr["mergeable"] == "CONFLICTING"}
    return checks


def _open_prs(http, repo):
    pulls = _gh(http, f"{repo}/pulls", state="open", per_page=100)
    checks = {}
    if any(p["user"]["login"] == "renovate[bot]" for p in pulls):
        try:
            checks = _pull_checks(http)
        except Exception:
            # A missing check read must not discard traffic or security data.
            pass
    rows = []
    for p in pulls:
        row = {"number": p["number"], "title": p["title"][:90], "author": p["user"]["login"], "url": p["html_url"]}
        if row["author"] == "renovate[bot]":
            row.update(checks.get(p["head"]["sha"], {}))
            mode = re.search(r"^🚦 \*\*Automerge\*\*: (Enabled|Disabled)\b", p.get("body") or "", re.M)
            row["automerge"] = mode.group(1) == "Enabled" if mode else None
            row["draft"] = p["draft"]
        rows.append(row)
    return rows


def github(http, day):
    repo = f"/repos/{config.REPO}"
    info = _gh(http, repo)
    out = {"stars": info["stargazers_count"], "forks": info["forks_count"], "watchers": info["subscribers_count"]}
    pat = bool(os.environ.get("GH_READ_TOKEN"))
    out["authenticated"] = pat
    try:
        if not pat:
            raise Skip("GitHub traffic needs GH_READ_TOKEN")
        views, clones = _gh(http, f"{repo}/traffic/views"), _gh(http, f"{repo}/traffic/clones")
        out["views"] = {v["timestamp"][:10]: [v["count"], v["uniques"]] for v in views.get("views", [])}
        out["clones"] = {v["timestamp"][:10]: [v["count"], v["uniques"]] for v in clones.get("clones", [])}
        out["referrers"] = [{"source": r["referrer"], "count": r["count"], "uniques": r["uniques"]}
                            for r in _gh(http, f"{repo}/traffic/popular/referrers")][:5]
    except Skip as exc:
        out["traffic_skipped"] = str(exc)
    except Exception as exc:
        out["traffic_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
    runs = _gh(http, f"{repo}/actions/runs", branch="main", per_page=5, event="push").get("workflow_runs", [])
    done = [r for r in runs if r["status"] == "completed"]
    out["ci"] = {"conclusion": done[0]["conclusion"], "url": done[0]["html_url"]} if done else None
    out["open_prs"] = _open_prs(http, repo)
    if pat:
        try:
            out["dependabot_alerts"] = len(_gh(http, f"{repo}/dependabot/alerts", state="open", per_page=100))
            out["secret_alerts"] = len(_gh(http, f"{repo}/secret-scanning/alerts", state="open", per_page=100))
        except Exception as exc:
            out["security_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
    else:
        out["security_skipped"] = "security alerts need GH_READ_TOKEN; GitHub emails them to you directly"
    rel = _gh(http, f"{repo}/releases/latest")
    out["latest_release"] = (rel.get("tag_name") or "").lstrip("v")
    try:
        search = _gh(http, "/search/code", q=f'"{config.DOMAIN}" -repo:{config.REPO}')
        out["mentions"] = search.get("total_count", 0)
    except Exception:
        out["mentions"] = None
    return out


# --- Public endpoints ---------------------------------------------------------------------------------------------

def registry(http, day):
    servers = http.get(config.REGISTRY_SEARCH).json().get("servers", [])
    mine = [s for s in servers if (s.get("server") or s).get("name") == config.REGISTRY_NAME]
    latest = [s for s in mine if ((s.get("_meta") or {}).get("io.modelcontextprotocol.registry/official") or {}).get("isLatest")]
    pick = (latest or mine or [None])[0]
    if not pick:
        return {"listed": False}
    server = pick.get("server") or pick
    meta = (pick.get("_meta") or {}).get("io.modelcontextprotocol.registry/official") or {}
    return {"listed": True, "version": server.get("version"), "status": meta.get("status", "active")}


def server(http, day):
    health = http.get(f"{config.SITE}/health").json()
    started = time.monotonic()
    r = http.client.get(f"{config.SITE}/mcp")
    return {"version": health.get("version"), "get_mcp_status": r.status_code,
            "get_mcp_seconds": round(time.monotonic() - started, 2)}


def expiry(http, day):
    ctx = ssl.create_default_context()
    with socket.create_connection((config.DOMAIN, 443), timeout=10) as sock:
        with ctx.wrap_socket(sock, server_hostname=config.DOMAIN) as tls:
            not_after = tls.getpeercert()["notAfter"]
    tls_end = dt.datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=UTC)
    try:
        rdap = http.get(config.RDAP).json()
        domain_end = next(dt.datetime.fromisoformat(e["eventDate"].replace("Z", "+00:00"))
                          for e in rdap.get("events", []) if e.get("eventAction") == "expiration")
    except Exception:  # the registry's RDAP blocks some cloud runners; fall back to the date it last returned
        domain_end = dt.datetime.fromisoformat(config.DOMAIN_EXPIRES_FALLBACK).replace(tzinfo=UTC)
    now = dt.datetime.now(UTC)
    return {"tls_days": (tls_end - now).days, "domain_days": (domain_end - now).days,
            "domain_expires": domain_end.date().isoformat()}


def eks(http, day):
    text = http.get(config.EKS_CALENDAR).text
    rows = []
    for line in text.splitlines():
        cells = [c.strip().strip("`") for c in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and re.fullmatch(r"1\.\d+", cells[0]):
            try:
                eks_release = dt.datetime.strptime(cells[2], "%B %d, %Y").date()
                standard_end = dt.datetime.strptime(cells[3], "%B %d, %Y").date()
            except ValueError:
                continue
            rows.append({"version": cells[0], "released": eks_release.isoformat(), "standard_end": standard_end.isoformat()})
    if not rows:
        raise ValueError("no version rows found in the EKS calendar")
    seen, unique = set(), []
    for r in rows:
        if r["version"] not in seen:
            seen.add(r["version"])
            unique.append(r)
    available = [r for r in unique if r["released"] <= day.isoformat()]
    newest = max(available, key=lambda r: tuple(map(int, r["version"].split("."))))
    tested = next((r for r in unique if r["version"] == config.TESTED_EKS_VERSION), None)
    return {"newest": newest, "tested": tested, "tested_version": config.TESTED_EKS_VERSION}


COLLECTORS = {"logs": logs, "posthog": posthog, "sentry": sentry, "gcp": gcp, "search": search, "key": key_backup,
              "github": github, "registry": registry, "server": server, "expiry": expiry, "eks": eks}


def collect(day, http=None, only=None):
    http = http or Http()
    sources = {name: _result(fn, http, day) for name, fn in COLLECTORS.items() if not only or name in only}
    if os.environ.get("ANTHROPIC_ANALYTICS_KEY") and (not only or "claude_org" in only):
        sources["claude_org"] = _result(claude_org.collect, http.client, day)
    adoption.reconcile(sources)
    return sources


def load_fixture(path):
    with open(path) as f:
        return json.load(f)
