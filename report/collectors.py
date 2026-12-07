"""One function per source. Each returns {"ok", "as_of", "data", "error"}; a failure is reported, never a zero."""

import datetime as dt
import json
import os
import re
import socket
import ssl
import time

from . import config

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
                         json={"query": {"kind": "HogQLQuery", "query": sql}, "name": "eksplane-report"})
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
    yday = f"{d} = toDate('{end}')"
    q = {
        "calls": f"""SELECT toString({d}) AS day, properties.class AS class, properties.client AS client,
                    count() AS calls, countIf(toString(properties.ok) = 'true') AS ok
                    FROM events WHERE event = 'mcp_tool_call' AND {window} GROUP BY day, class, client""",
        "connects": f"""SELECT toString({d}) AS day, properties.class AS class, count() AS n FROM events
                    WHERE event = 'mcp_request' AND properties.method = 'initialize' AND {window}
                    GROUP BY day, class""",
        "tools": f"""SELECT properties.tool AS tool, count() AS calls, countIf(toString(properties.ok) = 'true') AS ok,
                    countIf(properties.hit = 'none') AS no_hit,
                    countIf(isNotNull(properties.error_class) AND toString(properties.error_class) != '') AS errors
                    FROM events WHERE event = 'mcp_tool_call' AND properties.class = 'assistant' AND {yday}
                    GROUP BY tool ORDER BY calls DESC""",
        "failing": f"""SELECT arrayJoin(JSONExtractArrayRaw(toString(properties.failing_inputs))) AS input,
                    count() AS n FROM events WHERE event = 'mcp_tool_call' AND properties.class = 'assistant'
                    AND {window} GROUP BY input ORDER BY n DESC LIMIT 5""",
        "verdicts": f"""SELECT properties.verdict AS verdict, count() AS n FROM events WHERE event = 'mcp_tool_call'
                    AND properties.tool = 'review_plan' AND properties.class = 'assistant' AND {window}
                    GROUP BY verdict""",
        "active_days": f"""SELECT properties.client AS client, count(DISTINCT {d}) AS days FROM events
                    WHERE event = 'mcp_tool_call' AND properties.class = 'assistant'
                    AND {d} > toDate('{(day - dt.timedelta(days=7)).isoformat()}') AND {d} <= toDate('{end}')
                    GROUP BY client""",
        "site": f"""SELECT toString({d}) AS day, countIf(event = '$pageview') AS views,
                    count(DISTINCT if(event = '$pageview', distinct_id, NULL)) AS visitors,
                    countIf(event LIKE 'copy_config%') AS copies, countIf(event LIKE 'open_%') AS opens
                    FROM events WHERE {window} AND properties.$lib = 'web' GROUP BY day""",
        "referrers": f"""SELECT properties.$referring_domain AS domain, count() AS n FROM events
                    WHERE event = '$pageview' AND {window} AND properties.$referring_domain NOT IN ('$direct', '{config.DOMAIN}')
                    GROUP BY domain ORDER BY n DESC LIMIT 5""",
        "first_seen": f"""SELECT properties.client AS client, toString(min({d})) AS first FROM events
                    WHERE event = 'mcp_tool_call' AND properties.class = 'assistant' GROUP BY client""",
    }
    out, errors = {}, {}
    for name, sql in q.items():
        try:
            out[name] = _hogql(http, sql)
        except Exception as exc:
            out[name], errors[name] = [], str(exc)[:300]
    if len(errors) == len(q):
        raise RuntimeError("; ".join(f"{k}: {v}" for k, v in list(errors.items())[:2]))
    for r in out.get("failing", []):
        r["input"] = str(r.get("input", "")).strip('"')
    out["query_errors"] = errors
    return out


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
            "filter": f'jsonPayload.message=("mcp_usage" OR "mcp_outcome") AND NOT jsonPayload.client:"Stackdriver" '
                      f'AND timestamp>="{start.isoformat().replace("+00:00", "Z")}" '
                      f'AND timestamp<"{end.isoformat().replace("+00:00", "Z")}"'}
    calls, connects, first, oks = {}, {}, {}, {}
    tools, failing, verdicts = {}, {}, {}
    while True:
        page = http.post("https://logging.googleapis.com/v2/entries:list", json=body, headers=_auth(token)).json()
        for e in page.get("entries", []):
            p = e.get("jsonPayload") or {}
            when = dt.datetime.fromisoformat(e["timestamp"].replace("Z", "+00:00")).astimezone(tz).date().isoformat()
            client = str(p.get("client") or "unknown")[:40]
            kind = traffic_class(client)
            if p.get("message") == "mcp_outcome":
                if p.get("ok"):
                    oks[(when, kind, client)] = oks.get((when, kind, client), 0) + 1
                if kind == "assistant":
                    if when == day.isoformat():
                        t = tools.setdefault(str(p.get("tool")), {"tool": str(p.get("tool")), "calls": 0, "ok": 0,
                                                                   "no_hit": 0, "errors": 0})
                        t["calls"] += 1
                        t["ok"] += 1 if p.get("ok") else 0
                        t["no_hit"] += 1 if p.get("hit") == "none" else 0
                        t["errors"] += 1 if p.get("error_class") else 0
                    for name in p.get("failing_inputs") or []:
                        failing[name] = failing.get(name, 0) + 1
                    if p.get("verdict"):
                        verdicts[p["verdict"]] = verdicts.get(p["verdict"], 0) + 1
                continue
            if p.get("method") == "tools/call":
                key = (when, kind, client)
                calls[key] = calls.get(key, 0) + 1
                if kind == "assistant":
                    first[client] = min(first.get(client, when), when)
            elif p.get("method") == "initialize":
                connects[(when, kind)] = connects.get((when, kind), 0) + 1
        if not page.get("nextPageToken"):
            break
        body["pageToken"] = page["nextPageToken"]
    return {"calls": [{"day": d, "class": k, "client": c, "calls": n, "ok": oks.get((d, k, c), 0)}
                      for (d, k, c), n in sorted(calls.items())],
            "tools": sorted(tools.values(), key=lambda t: -t["calls"]),
            "failing": [{"input": k, "n": v} for k, v in sorted(failing.items(), key=lambda kv: -kv[1])[:5]],
            "verdicts": [{"verdict": k, "n": v} for k, v in verdicts.items()],
            "connects": [{"day": d, "class": k, "n": n} for (d, k), n in sorted(connects.items())],
            "first_seen_in_window": first}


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
    pulls = _gh(http, f"{repo}/pulls", state="open", per_page=50)
    out["open_prs"] = [{"number": p["number"], "title": p["title"][:90], "author": p["user"]["login"],
                        "url": p["html_url"]} for p in pulls]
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
    return {name: _result(fn, http, day) for name, fn in COLLECTORS.items() if not only or name in only}


def load_fixture(path):
    with open(path) as f:
        return json.load(f)
