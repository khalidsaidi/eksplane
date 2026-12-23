"""Daily aggregate measurements. Request-scoped keys live only during collection."""
from collections import Counter, defaultdict
import csv
import datetime as dt
import json

from . import claude_org, config

FIRST_FULL_DAY = "2026-12-07"
FIRST_CHANNEL_DAY = "2026-12-15"  # Source labels and Cloud Run tools/list started partway through Dec 14.
TOOLS = {"try_eksplane", "what_is_tested", "release_info", "search_docs", "list_components",
         "describe_inputs", "check_tfvars", "check_chart_values", "review_plan", "get_example",
         "upgrade_notes", "explain_trial_result"}
CLIENTS = {"Claude-User", "claude-code", "Claude", "openai-mcp", "ChatGPT", "codex", "codex-mcp-client",
           "Cursor", "vscode", "visual-studio-code", "windsurf", "gemini", "mcp-remote"}
CHANNELS = {"claude-plugin", "codex-plugin", "openai-plugin", "site", "guide", "direct", "registry"}
EXCLUDED = {"internal", "monitor", "review", "script", "crawler"}
OUTCOMES = {"success", "findings", "error", "plan_error", "no_result", "parse_error", "unknown"}


def allowed(value, choices):
    return value if value in choices else "unknown"


def label_checks(records):
    """Mark documented owner traffic and isolate possible evaluation sequences without identifying callers."""
    candidates = []
    review = ["try_eksplane", "what_is_tested", "check_tfvars", "review_plan", "search_docs"]
    for r in records:
        if r.get("class") != "assistant" or r.get("method") != "tools/call":
            continue
        instant = r.get("micros")
        if instant is None:
            continue
        if (r["client"] == "Claude-User" and r["tool"] == "release_info" and
                dt.datetime.fromtimestamp(instant / 1e6, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") == "2026-12-06T22:44:31"):
            # The launch audit records this single owner check in docs/daily-report/audit.md.
            r.update({"class": "internal", "purpose": "owner"})
        if r["client"] != "openai-mcp":
            continue
        candidates.append(r)
        candidates = candidates[-6:]
        for size in (5, 6):
            recent = candidates[-size:]
            if ([e["tool"] for e in recent] == review + ["search_docs"] * (size - 5)
                    and instant - recent[0]["micros"] < 90_000_000):
                for event in recent:
                    event.update({"class": "review", "purpose": "possible_review"})


def summarize(records):
    """Use one record per RPC, with completion data when present. Never infer a person from a client."""
    label_checks(records)
    calls, connects, outcomes, routes, excluded, website = (Counter() for _ in range(6))
    local, marked, failing, verdicts = (Counter() for _ in range(4))
    seen, ids = set(), set()
    duplicates = 0
    for r in records:
        day, kind, client = r["day"], r["class"], allowed(r.get("client"), CLIENTS)
        channel = allowed(r.get("channel"), CHANNELS)
        method, key = r["method"], r.get("event_id")
        if key:
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)
            if method in ("tools/call", "site", "local") and kind != "monitor":
                ids.add(key)
        if method == "local" and kind == "opt_in":
            local[day, r["source"], r["activity"], r["previous"], r["tool"], r["outcome"]] += 1
            continue
        if method == "site" and kind == "web":
            website[day, r["action"], r["page"], r["referrer"], r["previous"]] += 1
            continue
        if kind != "assistant" or client == "unknown":
            excluded[day, allowed(kind, EXCLUDED), method] += 1
            if kind in {"internal", "review"}:
                marked[day, channel, method, r.get("purpose") or kind] += 1
            continue
        if method == "initialize":
            connects[day, client] += 1
        elif method == "tools/call":
            tool = allowed(r.get("tool"), TOOLS)
            calls[day, client] += 1
            for field in r.get("failing_inputs") or []:
                failing[day,field] += 1
            if r.get("verdict"):
                verdicts[day,r["verdict"]] += 1
            outcomes[day, tool, allowed(r.get("outcome"), OUTCOMES)] += 1
        routes[day, channel, client, method] += 1

    def rows(counter, names):
        return [dict(zip(names.split(), key), n=n) for key,n in sorted(counter.items())]
    return {
        "calls": [{"class":"assistant", "day":d, "client":c, "calls":n} for (d,c),n in sorted(calls.items())],
        "connects": [{"class":"assistant", "day":d, "client":c, "n":n} for (d,c),n in sorted(connects.items())],
        "channels": rows(routes, "day channel client method"),
        "outcomes": rows(outcomes, "day tool outcome"),
        "marked": rows(marked, "day channel method purpose"),
        "excluded": rows(excluded, "day class method"),
        "validation": rows(failing, "day field"),
        "plan_results": rows(verdicts, "day verdict"),
        "local": rows(local, "day source activity previous tool outcome"),
        "web_events": rows(website, "day action page referrer previous"),
        "duplicates": duplicates, "_event_ids": ids,
    }


def reconcile(sources):
    logs, hog = [(sources.get(name) or {}).get("data") or {} for name in ("logs", "posthog")]
    a, b = logs.pop("_event_ids", None), hog.pop("_event_ids", None)
    if a is not None and b is not None:
        logs["comparison"] = {"matched": len(a & b), "logs_only": len(a - b), "posthog_only": len(b - a)}


def publisher_export(directory, day):
    """Only dated rows from Anthropic's Usage exports. Never infer installs from connections."""
    series = {
        "plugin": {("surface", "claude_ai", "installs"): "claude_ai_installs",
                   ("active_accounts", "", "active_accounts"): "active_by_day"},
        "connector": {("history", "", "users"): "callers_by_day", ("history", "", "calls"): "calls_by_day"},
    }
    daily = {"plugin": {}, "connector": {}}
    computed = []
    for product, fields in series.items():
        path = directory / (product + ".csv")
        if not path.exists():
            continue
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        metadata = {r["metric"]: r["value"] for r in rows if not r["date"] and
                    r["section"] == ("range" if product == "plugin" else "history")}
        computed.append(dt.datetime.fromisoformat(metadata["computed_at"].replace("Z", "+00:00")))
        through = dt.date.fromisoformat(metadata["data_through"]) if product == "plugin" else day
        for row in rows:
            name = fields.get((row["section"], row["key"], row["metric"]))
            if not name or not row["date"] or not row["value"]:
                continue
            date = dt.date.fromisoformat(row["date"])
            if not day - dt.timedelta(days=6) <= date <= min(day, through):
                continue
            values = daily[product].setdefault(name, {})
            if not row["value"].isdecimal() or date.isoformat() in values:
                raise ValueError("Invalid or repeated daily count")
            values[date.isoformat()] = int(row["value"])
    if computed and any(daily.values()):
        return dict(ok=True, data=daily, as_of=min(computed).astimezone(dt.timezone.utc).isoformat(), error=None)


def attach(sources, directory, day):
    try:
        snapshot = publisher_export(directory / "publisher", day)
        if snapshot:
            sources["claude"] = snapshot
    except (ValueError, KeyError, TypeError, AttributeError, OSError, csv.Error):
        sources["claude"] = dict(ok=False, data=None, as_of="", error="Invalid Claude publisher export")
    series = {}
    for offset in range(59, -1, -1):
        date = day - dt.timedelta(days=offset)
        snap = directory / "snapshots" / (date.isoformat()+".json")
        if offset and not snap.is_file():
            continue
        past = json.loads(snap.read_text())["sources"] if offset else sources
        # A later snapshot also covers missing dates in the previous seven days.
        for name in ("logs", "posthog"):
            src = past.get(name) or {}
            data = src.get("data") or {}
            if not src.get("ok") or "calls" not in data or "calls" in data.get("query_errors", {}):
                continue
            for i in range(8):
                d = (date - dt.timedelta(days=i)).isoformat()
                if d >= FIRST_FULL_DAY and d <= day.isoformat() and not (d == day.isoformat() and offset):
                    series[d] = sum(r["calls"] for r in data["calls"] if r["day"] == d and r["class"] == "assistant")
            break
    return series


def trend(series, end, size):
    def count(offset):
        days = [(end - dt.timedelta(days=i+offset)).isoformat() for i in range(size)]
        return sum(series[d] for d in days) if all(d in series for d in days) else None
    current, prior = count(0), count(size)
    if current is None:
        return "insufficient history"
    if prior is None:
        return f"{current} (prior period incomplete)"
    return f"{current} vs {prior} ({current-prior:+d})"


def daily_row(builder, label, current, prior, source):
    """Only compare exact calendar days. A missing observation is never a zero."""
    change = "—"
    if isinstance(current, int) and isinstance(prior, int):
        change = f"{current - prior:+,}" if current != prior else "0"
    def display(n):
        return f"{n:,}" if isinstance(n, int) else "unavailable"
    builder.funnel.append((label, display(current), display(prior), change, source))


def publisher(builder):
    """Use dated observations only. The scheduled job needs no publisher login."""
    data = builder.data("claude") or {}
    prior, end = builder.days[-2:]
    plugin = data.get("plugin") or {}
    connector = data.get("connector") or {}
    for label, values in (
        ("Claude.ai plugin installs", plugin.get("claude_ai_installs", {})),
        ("Active plugin accounts", plugin.get("active_by_day", {})),
        ("Claude connector accounts calling tools", connector.get("callers_by_day", {})),
    ):
        if end in values or prior in values:
            daily_row(builder, label, values.get(end), values.get(prior), "Claude export, UTC")
    if end not in plugin.get("active_by_day", {}) or end not in plugin.get("claude_ai_installs", {}):
        builder.insights.append("Claude marketplace figures are unavailable for this date.")
    else:
        installs = plugin["claude_ai_installs"][end]
        active = plugin["active_by_day"][end]
        builder.insights.append(f"Claude.ai recorded {installs} plugin installs. Claude reported {active} active plugin "
                                "account" + ("" if active == 1 else "s") + " across surfaces (UTC).")


def organization(builder):
    """Organization figures are never added to or subtracted from publisher or hosted totals."""
    data = builder.data("claude_org")
    if not data:
        return
    prior, end = builder.days[-2:]
    for name in claude_org.PLUGINS:
        current = data[end]["plugins"].get(name, {})
        previous = data[prior]["plugins"].get(name, {})
        if current or previous:
            for metric, label in (("install_count", "installers"), ("invocation_count", "invocations")):
                daily_row(builder, f"{name} {label}", current.get(metric), previous.get(metric), "Our Claude organization, UTC")
    if data[end]["status"] != "reported":
        builder.insights.append(f"Our Claude organization · {data[end]['status']}. Marketplace counts are separate.")


def client_family(client):
    name = client.lower()
    if name.startswith("claude"):
        return "Claude"
    if name.startswith(("openai", "codex", "chatgpt")):
        return "OpenAI"
    return "Other"


def channel_activity(builder, logs, ph):
    """Show what reached the hosted service, even if a client only discovered tools."""
    prior, end = builder.days[-2:]
    events = Counter()
    for day in (prior, end):
        # The old server reported tools/list only to PostHog. Never add two
        # providers' copies of the same request or extrapolate a partial day.
        discovery = ph if day < FIRST_CHANNEL_DAY else logs or ph
        for method, data in (("initialize", logs or ph), ("tools/list", discovery), ("tools/call", logs or ph)):
            for row in (data or {}).get("channels", []):
                if row["day"] != day or row["method"] != method:
                    continue
                channel = row["channel"]
                if channel == "unknown":
                    channel = f"{client_family(row['client'])} · source unknown"
                events[day, channel, method] += row["n"]

    channels = {channel for _, channel, _ in events}
    if end >= FIRST_CHANNEL_DAY:
        channels.add("claude-plugin")
    names = {"claude-plugin": "Claude plugin", "codex-plugin": "Codex plugin", "openai-plugin": "OpenAI plugin",
             "registry": "MCP Registry", "site": "Website", "guide": "Guide", "direct": "Direct MCP"}
    for channel in sorted(channels, key=lambda c: (c != "claude-plugin", c)):
        for day in (end, prior):
            if day < FIRST_FULL_DAY:
                continue
            present = any(d == day and c == channel for d, c, _ in events)
            if not present and day < FIRST_CHANNEL_DAY and channel in names:
                continue
            values = [str(events[day, channel, method]) for method in ("initialize", "tools/list", "tools/call")]
            if day < FIRST_CHANNEL_DAY and not ph:
                values[1] = "—"
            label = names.get(channel, channel)
            if day < FIRST_CHANNEL_DAY and channel in names:
                label += " (partial)"
            builder.channels.append([label, day, *values])


def usage(builder):
    organization(builder)
    logs, ph = builder.data("logs"), builder.data("posthog")
    chosen = logs or ph
    prior, end = builder.days[-2:]
    if not chosen:
        builder.funnel.append(("MCP tool calls", "unavailable", "unavailable", "—", "PostHog and Cloud Run"))
        publisher(builder)
        return
    source = "Cloud Run" if logs else "PostHog"
    builder.usage_source = source
    counts, connections, clients = Counter(), Counter(), Counter()
    for row in chosen["calls"]:
        if row["class"] == "assistant":
            counts[row["day"]] += row["calls"]
            if row["day"] == end:
                clients[row["client"]] += row["calls"]
    for row in chosen["connects"]:
        if row["class"] == "assistant":
            connections[row["day"]] += row["n"]
    builder.headline_calls, builder.headline_clients = counts[end], dict(clients)
    builder.previous_calls = counts[prior] if prior >= FIRST_FULL_DAY else None
    builder.week_calls = sum(counts[d] for d in builder.days[1:])
    plugin = (builder.data("claude") or {}).get("plugin", {})
    installs = plugin.get("claude_ai_installs", {})
    active = plugin.get("active_by_day", {})
    daily = Counter()
    for record in chosen["calls"]:
        if record["class"] == "assistant":
            daily[record["day"], client_family(record["client"])] += record["calls"]
    for d in reversed(builder.days[1:]):
        if d >= FIRST_FULL_DAY:
            builder.daily.append([d, *(str(daily[d, group]) for group in ("Claude", "OpenAI", "Other")),
                                  str(installs.get(d, "—")), str(active.get(d, "—"))])
    history = dict(builder.history)
    history.update({d: counts[d] for d in builder.days if d >= FIRST_FULL_DAY})
    builder.trends = {str(n): trend(history, builder.day, n) for n in (7, 30)}
    daily_row(builder, "MCP tool calls", counts[end], builder.previous_calls, source)
    daily_row(builder, "MCP handshakes", connections[end], connections[prior] if prior >= FIRST_FULL_DAY else None, source)
    if connections[end] and not counts[end]:
        builder.insights.append(f"{connections[end]} assistant handshakes. Connections can be automatic.")
    if builder.week_calls == 0 and builder.days[1] >= FIRST_FULL_DAY:
        builder.act("Act", "No assistant tool calls in the last 7 days",
                    f"0 calls from {builder.days[1]} through {end}.",
                    "Connections can be automatic.", "Verify the trial prompt and plugin setup with a tagged test.",
                    config.SITE, "30 min", "You", "blocks", "today", "get-users")

    channel_activity(builder, logs, ph)
    by_tool = defaultdict(Counter)
    for r in chosen.get("outcomes", []):
        if r["day"] == end:
            by_tool[r["tool"]][r["outcome"]] += r["n"]
    for tool, outcomes in sorted(by_tool.items()):
        names = {"success":"successful", "findings":"with validation findings", "no_result":"with no results",
                 "error":"failed", "parse_error":"with unreadable input", "plan_error":"with a plan error",
                 "unknown":"without a recorded result"}
        builder.insights.append(tool + " · " + ", ".join(f"{n} {names[k]}" for k,n in sorted(outcomes.items())))
    for key,field,label in [("validation","field","Validation findings"),("plan_results","verdict","Plan verdicts")]:
        values = Counter()
        for r in chosen.get(key, []):
            if r["day"] == end:
                values[r[field]] += r["n"]
        if values:
            builder.stuck.append(label + " · " + ", ".join(f"{k} ({n})" for k,n in values.most_common(5)))

    possible = sum(r["n"] for r in chosen.get("marked", []) if r["purpose"] == "possible_review" and r["day"] == end)
    if possible:
        builder.insights.append(f"{possible} OpenAI calls matched the submission test sequence. "
                                "Excluded as possible evaluation traffic. The caller is unverified.")
    if builder.previous_calls == 0:
        prior_reviews = sum(r["n"] for r in chosen.get("marked", []) if r["purpose"] == "possible_review" and r["day"] == prior)
        if prior_reviews:
            builder.insights.append(f"The prior day excludes {prior_reviews} possible OpenAI review calls.")
    publisher(builder)

    views, copies, web = Counter(), Counter(), Counter()
    for r in (ph or {}).get("site", []):
        views[r["day"]] += r.get("views",0)
        copies[r["day"]] += r.get("copies",0)
    for r in chosen.get("web_events", []):
        d, action = r["day"], r["action"]
        if action == "view":
            views[d] += r["n"]
        if action.startswith("copy_") and action != "copy_example":
            copies[d] += r["n"]
        if d == end:
            if action == "view":
                action = (r["previous"] if r["referrer"] == "site" else r["referrer"]) + " → " + r["page"]
            web[action] += r["n"]
    if ph or chosen.get("web_events"):
        for name, series in (("Site page views",views), ("Setup and trial copies",copies)):
            def measured(d):
                return series[d] if ph or d >= "2026-12-15" else None
            daily_row(builder, name, measured(end), measured(prior), "Website")
    if web:
        builder.insights.append("Site activity · " + ", ".join(f"{k.replace('_',' ')} ({v})" for k,v in web.most_common(8)))
    states, paths, results = Counter(), Counter(), Counter()
    for r in chosen.get("local", []):
        if r["day"] in (prior, end):
            states[r["day"],r["activity"]] += r["n"]
            if r["day"] == end:
                paths[r["source"],r["previous"],r["tool"]] += r["n"]
                results[r["outcome"]] += r["n"]
    if states:
        for state, label in [("first","First local uses"),("return","Returning local profiles")]:
            daily_row(builder, label, states[end,state], states[prior,state] if prior >= "2026-12-15" else None, "Opt-in only")
    if paths:
        builder.insights.append("Local activity · " + ", ".join(f"{src} {prev} → {tool} ({n})" for (src,prev,tool),n in paths.most_common(10))
                                + ". Outcomes · " + ", ".join(f"{k} {v}" for k,v in results.items()))
    audit = (ph or {}).get("privacy")
    if audit and audit["unexpected"]:
        builder.act("Act", "Check analytics privacy", f"{audit['unexpected']} events have unexpected fields or identity.",
                    "The measurement contract permits only anonymous metadata.",
                    "Inspect the sending code and stop unexpected collection.",config.LINKS["posthog"],
                    "5 min","You","blocks","today","privacy")
    elif audit and audit["checked"]:
        builder.clear.append(f"no flagged input or identity fields in {audit['checked']} analytics events")
    if logs and ph:
        l, h = [sum(r["calls"] for r in s["calls"] if r["class"] == "assistant") for s in (logs, ph)]
        comparison = logs.get("comparison")
        note = f"8-day reconciliation · Cloud Run {l} assistant calls, PostHog {h}. Counts use Cloud Run once."
        if comparison is not None:
            note += (f" Across labelled events, {comparison['matched']} matched, {comparison['logs_only']} logs only, "
                     f"{comparison['posthog_only']} PostHog only. Duplicates removed "
                     f"{logs.get('duplicates',0)} / {ph.get('duplicates',0)}.")
        builder.trends["reconciliation"] = note
        if l != h or (comparison and (comparison["logs_only"] or comparison["posthog_only"])):
            builder.act("Watch", "Usage sources disagree", note,
                        "Older records may predate analytics. A missing result or delivery delay can also explain a difference.",
                        "Check the event delivery and the time window before interpreting changes.", config.LINKS["posthog"],
                        "5 min","You","hygiene","today","usage-difference")
    else:
        builder.stuck.append(f"Only {source} available. Cross-provider reconciliation unavailable.")
