"""Daily aggregate measurements. Request-scoped keys live only during collection."""
from collections import Counter, defaultdict
import datetime as dt
import json

from . import config

FIRST_FULL_DAY = "2026-12-07"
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


def attach(sources, directory, day):
    path = directory / "publisher/claude.json"
    if path.is_file():
        try:
            publisher = json.loads(path.read_text())
            dt.date.fromisoformat(publisher["through"])
            for section, metric in (("plugin", "installers"), ("connector", "calling_30d")):
                if not isinstance(publisher[section][metric], int):
                    raise ValueError("invalid count")
            sources["claude"] = dict(ok=True, data=publisher, as_of=publisher["observed_at"], error=None)
        except (ValueError, KeyError, TypeError):
            sources["claude"] = dict(ok=False, data=None, as_of="", error="Malformed Claude publisher snapshot")
    series = {}
    past_active, past_installs = {}, {}
    for offset in range(59, -1, -1):
        date = day - dt.timedelta(days=offset)
        snap = directory / "snapshots" / (date.isoformat()+".json")
        if offset and not snap.is_file():
            continue
        past = json.loads(snap.read_text())["sources"] if offset else sources
        previous = (past.get("claude") or {}).get("data") or {}
        previous = previous.get("plugin", {})
        past_active.update(previous.get("active_by_day", {}))
        past_installs.update(previous.get("claude_ai_installs", {}))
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
    if "claude" in sources and sources["claude"].get("ok"):
        current = sources["claude"]["data"]["plugin"]
        # Keep at most the two comparison periods. Do not infer missing dates.
        current["active_by_day"] = {d:past_active[d] for d in sorted(past_active)[-60:]}
        current["claude_ai_installs"] = {d:past_installs[d] for d in sorted(past_installs)[-60:]}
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


def publisher(builder):
    data = builder.data("claude")
    if not data:
        builder.insights.append("Claude publisher figures unavailable. Installers and returning accounts are unknown.")
        return
    p, c = data["plugin"], data["connector"]
    through = dt.date.fromisoformat(data["through"])
    lag = (builder.day-through).days
    builder.publisher_summary = (f"Claude reports {p['installers']} lifetime installer accounts, "
                                 f"{p['active_7d']} active in 7 days and {p['active_28d']} in 28 days "
                                 f"through {through} UTC.")
    builder.insights.append(f"Claude plugin · {p['installs']} lifetime installs. In the selected 30-day window "
                            f"there were {p['new_30d']} new active accounts, {p['uses_30d']} uses and "
                            f"{p['uninstalls_30d']} uninstalls. Owner activity can be included.")
    if p["installers"] > 1:
        builder.insights.append("Multiple accounts installed it. The provider does not identify which accounts belong to the team.")
    if "sessions" in p:
        builder.insights.append(f"Claude reported {p['sessions']:,} sessions. Loading the plugin alone does not demonstrate use.")
    if "page_installs" in p:
        builder.insights.append(f"Claude.ai plugin page · {p['page_installs']} installs in 30 days. "
                                + (f"Sync reached {p['synced']} Claude Code accounts on {through}. " if "synced" in p else "")
                                + "Paths may overlap. Small breakdowns are suppressed.")
    active = p.get("active_by_day", {})
    if p.get("claude_ai_installs"):
        builder.insights.append("Claude.ai installs · " + " · ".join(
            f"{n}d {trend(p['claude_ai_installs'], through, n)}" for n in [1,7,30]))
    if active:
        builder.insights.append("Claude plugin active account-days · " + " · ".join(
            f"{n}d {trend(active, through, n)}" for n in [1,7,30]) + ". A returning account counts once on each active day.")
        totals = [active.get((through-dt.timedelta(days=i)).isoformat()) for i in range(28)]
        if None not in totals and sum(totals) == p["active_28d"] and sum(totals):
            builder.insights.append("No repeat active days detected across those 28 days. The daily account counts "
                                    "sum to the 28-day distinct count. Within-day repeats are possible.")
        elif None not in totals and sum(totals) > p["active_28d"]:
            extra = sum(totals) - p["active_28d"]
            builder.insights.append(f"{extra} extra active account-day{'s' if extra != 1 else ''} beyond first use in 28 days. "
                                    "The distinct returning count is unavailable.")
        else:
            builder.insights.append("Insufficient comparable daily data to establish return activity.")
    builder.insights.append(f"Claude connector · {c['attempted_30d']} accounts attempted, {c['connected_30d']} connected, "
                            f"{c['calling_30d']} used a tool in 30 days. Direct Claude Code calls can bypass the proxy. "
                            "These accounts cannot be joined to plugin installs or server requests.")
    if "calls_30d" in c:
        daily = c.get("callers_by_day", {})
        active_days = sum(n > 0 for n in daily.values())
        note = f"Claude reports {c['calls_30d']} connector calls in 30 days."
        if daily:
            note += (f" Tool activity appears on {active_days} UTC days through {max(daily)}. "
                     "The daily chart lags the account totals.")
        if c["calling_30d"] == 1 and active_days > 1:
            note += " Consistent with one returning account, possibly our own."
        builder.insights.append(note)
    if c["connected_30d"] and c["calling_30d"] < c["connected_30d"]:
        builder.stuck.append(f"At least {c['connected_30d']-c['calling_30d']} connected Claude accounts had no recorded tool use in 30 days. "
                             "Automatic setup is possible. The reason is unknown.")
    if p["installers"] >= 10 and p["installers"] >= 10 * p["active_28d"]:
        builder.act("Watch", "Check the first use after installation",
                    f"{p['installers']} lifetime installers and {p['active_28d']} active accounts over 28 days.",
                    "The gap suggests an activation problem. These windows are different and do not give a conversion rate.",
                    "Check the first-run trial prompt and inspect tool failures before changing distribution.",
                    config.LINKS["plugin"], "30 min", "You", "hygiene", "week", "activation")
    if lag > 2:
        builder.act("Watch", "Claude metrics are stale", f"Latest data through {through} UTC.",
                    "The summary may miss recent changes.", "Check the publisher refresh task and Chrome sign-in.",
                    config.LINKS["plugin"], "5 min", "You", "hygiene", "today", "publisher-stale")


def usage(builder):
    from .rules import compare, spark
    publisher(builder)
    logs, ph = builder.data("logs"), builder.data("posthog")
    chosen = logs or ph
    if not chosen:
        builder.funnel.append(("Activated", "not readable today", "", "", "PostHog and server logs"))
        return
    source = "Cloud Run" if logs else "PostHog"
    days = builder.days
    end = days[-1]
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
    builder.week_calls = sum(counts[d] for d in days[1:])
    history = dict(builder.history)
    history.update({d: counts[d] for d in days if d >= FIRST_FULL_DAY})
    builder.insights.append("Assistant-labelled calls, including possible owner activity and unmarked evaluations. "
                            + " · ".join(f"{n}d {trend(history, builder.day, n)}" for n in [1,7,30])
                            + ". Each comparison uses the immediately preceding period.")
    if builder.week_calls == 0 and days[1] >= FIRST_FULL_DAY:
        builder.act("Act", "No assistant tool calls in the last 7 days",
                    f"0 calls from {days[1]} through {end}, {connections[end]} handshakes on {end}.",
                    "Connections can be automatic.", "Verify the trial prompt and plugin setup with a tagged test.",
                    config.SITE, "30 min", "You", "blocks", "today", "get-users")

    def row(label, series, src, detail=""):
        builder.funnel.append((label, f"{series[end]}{detail}", compare(series[end], [series[d] for d in days[:-1]]),
                               spark([series[d] for d in days]), src))

    row("MCP handshakes", connections, source + ", assistant clients")
    row("MCP tool calls", counts, source, " (" + ", ".join(f"{k} {v}" for k,v in sorted(clients.items())) + ")" if clients else "")
    by_channel, totals, by_outcome = Counter(), Counter(), Counter()
    by_tool = defaultdict(Counter)
    for r in chosen.get("channels", []):
        if r["day"] in days[1:]:
            by_channel[r["channel"], r["method"]] += r["n"]
            totals[r["client"], r["method"]] += r["n"]
    for field, group in [("Distribution",by_channel),("Clients",totals)]:
        if group:
            builder.insights.append(field + " over 7 days · handshakes / tool lists / calls · " +
                                    ", ".join(f"{c} {group[c,'initialize']}/{group[c,'tools/list']}/{group[c,'tools/call']}"
                                              for c in sorted({c for c,_ in group})))
    for r in chosen.get("outcomes", []):
        if r["day"] in days[1:]:
            by_tool[r["tool"]][r["outcome"]] += r["n"]
            by_outcome[r["outcome"]] += r["n"]
    if by_tool:
        builder.insights.append("Capabilities over 7 days · " + " · ".join(
            f"{tool} " + ", ".join(f"{n} {key.replace('_',' ')}" for key,n in sorted(results.items()))
            for tool,results in sorted(by_tool.items())))
        if by_outcome["findings"]:
            builder.stuck.append(f"{by_outcome['findings']} checks returned validation findings. The checks ran successfully.")
        for kind,label in [("error","tool or protocol errors"),("no_result","empty searches"),("plan_error","errored plans"),
                           ("parse_error","unreadable inputs"),("unknown","calls missing an outcome")]:
            if by_outcome[kind]:
                builder.stuck.append(f"{by_outcome[kind]} {label} over 7 days.")
    for key,field,label in [("validation","field","Frequent validation findings"),("plan_results","verdict","Plan verdicts")]:
        values = Counter()
        for r in chosen.get(key, []):
            if r["day"] in days[1:]:
                values[r[field]] += r["n"]
        if values:
            builder.insights.append(label + " · " + ", ".join(f"{k} ({n})" for k,n in values.most_common(5)))
    if days[1] < "2026-12-15" and chosen.get("channels"):
        builder.insights.append("Source labels and Cloud Run tool-list measurements began on 14 December. Earlier values are incomplete.")
    if connections[end] and not counts[end]:
        builder.stuck.append("Handshakes but no qualifying assistant tool calls on the report day. Individual drop-off is unknown.")
    excluded = Counter()
    for r in chosen.get("excluded", []):
        if r["day"] in days[1:] and r["method"] == "tools/call":
            excluded[r["class"]] += r["n"]
    possible = sum(r["n"] for r in chosen.get("marked", []) if r["purpose"] == "possible_review" and r["day"] in days[1:])
    if possible:
        builder.insights.append(f"{possible} OpenAI calls followed the submission test sequence within 90 seconds. "
                                "Shown separately as possible evaluation traffic. The caller is unverified.")
    if excluded:
        builder.insights.append("Excluded tool calls over 7 days · " + ", ".join(f"{k} {v}" for k,v in sorted(excluded.items()))
                                + ". Uptime probes are filtered before counting.")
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
        builder.insights.append(note)
        if l != h or (comparison and (comparison["logs_only"] or comparison["posthog_only"])):
            builder.act("Watch", "Usage sources disagree", note,
                        "Older records may predate analytics. A missing result or delivery delay can also explain a difference.",
                        "Check the event delivery and the time window before interpreting changes.", config.LINKS["posthog"],
                        "5 min","You","hygiene","today","usage-difference")
    else:
        builder.insights.append(f"Only {source} available. Cross-provider reconciliation unavailable.")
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
        if d in days[1:]:
            if action == "view":
                action = (r["previous"] if r["referrer"] == "site" else r["referrer"]) + " → " + r["page"]
            web[action] += r["n"]
    if ph or chosen.get("web_events"):
        row("Site page views", views, "page loads, including possible automation")
        row("Setup and trial copies", copies, "intent only")
    if web:
        builder.insights.append("Site paths and actions over 7 days · " + ", ".join(f"{k} {v}" for k,v in web.most_common(12)))
    local = [r for r in chosen.get("local",[]) if r["day"] in days[1:]]
    if local:
        states, paths, results = Counter(), Counter(), Counter()
        for r in local:
            states[r["activity"]] += r["n"]
            paths[r["source"],r["previous"],r["tool"]] += r["n"]
            results[r["outcome"]] += r["n"]
        builder.insights.append(f"Opt-in local activity over 7 days · {states['first']} first uses by local profile, "
                                f"{states['return']} returning profile-days, {sum(n for (_,prev,_),n in paths.items() if prev=='start')} "
                                "processes with calls. Profiles can be shared or reset.")
        builder.insights.append("Local transitions · " + ", ".join(f"{src} {prev} → {tool} ({n})" for (src,prev,tool),n in paths.most_common(10))
                                + ". Outcomes · " + ", ".join(f"{k} {v}" for k,v in results.items()))
    if builder.week_calls and not any(channel != "unknown" and method == "tools/call" for channel,method in by_channel):
        builder.insights.append("No distribution source was recorded for this week's assistant calls. Direct and legacy traffic may overlap.")
    builder.insights.append("No verified link from a visit to an install, a particular person or a deployment. "
                            "Local activity without explicit opt-in is unmeasured.")
