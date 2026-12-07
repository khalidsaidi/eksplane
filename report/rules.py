"""Turn collected sources into the report model: headline, chips, ranked actions, funnel, stuck points, wins."""

import datetime as dt
from collections import defaultdict
from urllib.parse import quote

from . import config

IMPACT = {"blocks": 3, "costs": 2, "hygiene": 1}
URGENCY = {"today": 3, "week": 2, "later": 1}
EFFORT_ORDER = {"5 min": 0, "30 min": 1, "1 h": 2, "½ day": 3, "1 day": 4}


def plural(n, word, many=None):
    return f"{n} {word if n == 1 else (many or word + 's')}"


def _fmt(n):
    return f"{n:,}" if isinstance(n, int) else str(n)


def compare(today, history):
    """'3 vs 1.4/day' below 20, a percentage only when both sides are >= 20 and the change >= 25%."""
    avg = sum(history) / len(history) if history else 0
    if today < 20 or avg < 20:
        return f"vs {avg:.1f}/day" if history else "no history yet"
    change = (today - avg) / avg * 100
    return f"{change:+.0f}%" if abs(change) >= 25 else "flat"


SPARK = "▁▂▃▄▅▆▇█"


def spark(values):
    if not values or max(values) == 0:
        return "▁" * len(values)
    top = max(values)
    return "".join(SPARK[min(len(SPARK) - 1, int(v / top * (len(SPARK) - 1)))] for v in values)


class Builder:
    def __init__(self, day, sources, previous=None):
        self.day, self.sources, self.previous = day, sources, previous or {}
        self.actions, self.chips, self.wins, self.clear, self.funnel, self.stuck = [], [], [], [], [], []
        self.days = [(day - dt.timedelta(days=i)).isoformat() for i in range(7, -1, -1)]  # 8 days, oldest first

    def data(self, name):
        src = self.sources.get(name) or {}
        return src.get("data") if src.get("ok") else None

    def act(self, kind, title, evidence, why, do, link, effort, who, impact, urgency, key):
        go = None
        if who == "Claude":
            body = quote(f"Action {key} from the {self.day.isoformat()} report.\n\nEvidence: {evidence}\n\nDo: {do}")
            go = (f"https://github.com/{config.REPO}/issues/new?labels=claude-go&title="
                  f"{quote('claude-go: ' + key)}&body={body}")
        self.actions.append({"kind": kind, "title": title, "evidence": evidence, "why": why, "do": do, "link": link,
                             "effort": effort, "who": "Claude, reply go" if who == "Claude" else "You", "go": go,
                             "score": IMPACT[impact] * URGENCY[urgency], "key": key})

    # --- rules ------------------------------------------------------------------------------------------------

    def source_failures(self):
        for name, src in self.sources.items():
            if not src.get("ok"):
                self.act("Watch", f"{name} could not be read", src.get("error") or "unknown error",
                         "Its numbers are missing from this report, not zero.", f"Check the {name} credentials or API.",
                         f"https://github.com/{config.REPO}/actions/workflows/daily-report.yml", "30 min", "Claude",
                         "hygiene", "today", f"source-{name}")

    def usage(self):
        ph, lg = self.data("posthog"), self.data("logs")
        if ph is None and lg is None:
            self.funnel.append(("Activated", "not readable today", "", "", "PostHog and server logs"))
            return
        if ph is None:  # PostHog not configured or failing: counts from the server's own log lines, no outcomes
            ph = {"calls": [dict(r, ok=None) for r in lg["calls"]], "connects": lg["connects"], "tools": [],
                  "failing": [], "verdicts": [], "active_days": [], "site": None, "referrers": [],
                  "first_seen": [{"client": c, "first": f} for c, f in lg.get("first_seen_in_window", {}).items()]}
            per_client = {}
            for r in ph["calls"]:
                if r["class"] == "assistant" and r["day"] in self.days[1:]:
                    per_client.setdefault(r["client"], set()).add(r["day"])
            ph["active_days"] = [{"client": c, "days": len(d)} for c, d in per_client.items()]
            self.usage_source = "server logs"
        else:
            self.usage_source = "PostHog"
        by_day, ok_by_day, clients_y = defaultdict(int), defaultdict(int), defaultdict(int)
        scripts_y = crawlers_y = 0
        for r in ph["calls"]:
            if r["class"] == "assistant":
                by_day[r["day"]] += r["calls"]
                ok_by_day[r["day"]] += r["ok"] or 0
                if r["day"] == self.days[-1]:
                    clients_y[r["client"]] += r["calls"]
            elif r["day"] == self.days[-1]:
                if r["class"] == "script":
                    scripts_y += r["calls"]
                else:
                    crawlers_y += r["calls"]
        connects = defaultdict(int)
        for r in ph["connects"]:
            if r["class"] == "assistant":
                connects[r["day"]] += r["n"]
        y, hist = by_day[self.days[-1]], [by_day[d] for d in self.days[:-1]]
        oky, okh = ok_by_day[self.days[-1]], [ok_by_day[d] for d in self.days[:-1]]
        self.headline_calls, self.headline_clients = y, dict(clients_y)
        week = sum(by_day[d] for d in self.days[1:])
        self.week_calls = week
        clients = ", ".join(f"{c} {n}" for c, n in sorted(clients_y.items(), key=lambda kv: -kv[1])) or "none"
        self.funnel += [
            ("Installed · connections", _fmt(connects[self.days[-1]]), compare(connects[self.days[-1]], [connects[d] for d in self.days[:-1]]),
             spark([connects[d] for d in self.days]), "MCP initialize from assistants"),
            ("Activated · tool calls", f"{_fmt(y)} ({clients})", compare(y, hist), spark([by_day[d] for d in self.days]),
             f"assistant tool calls ({self.usage_source})"),
        ]
        if self.usage_source == "PostHog":
            self.funnel.append(("Got value · passed", _fmt(oky), compare(oky, okh), spark([ok_by_day[d] for d in self.days]),
                                "calls whose result was usable"))
        else:
            self.funnel.append(("Got value", "not measured yet", "", "", "outcomes need the PostHog key"))
        active = {r["client"]: r["days"] for r in ph["active_days"]}
        self.funnel.append(("Came back · active days", ", ".join(f"{c} {d}/7" for c, d in sorted(active.items())) or "0",
                            "", "", "days in the last 7 with a real tool call, by assistant"))
        if scripts_y or crawlers_y:
            self.clear.append(f"unattributed: {scripts_y} script and {crawlers_y} crawler calls")
        firsts = {r["client"]: r["first"] for r in ph["first_seen"]}
        for client, first in firsts.items():
            if first == self.days[-1]:
                self.chips.append(f"First tool call from {client}")
                self.wins.append(f"First real tool call from {client}.")
        if week == 0:
            self.act("Act", "No real tool calls in the last 7 days",
                     f"0 assistant tool calls {self.days[1]}–{self.days[-1]}; {connects[self.days[-1]]} connections yesterday.",
                     "Nothing else in this report matters until someone uses Eksplane.",
                     "Get one person to try it today: post the 2-line install in one place where EKS users are, "
                     "or ask one person you know who runs EKS.",
                     config.SITE, "30 min", "You", "blocks", "today", "get-users")
        # where people get stuck
        for t in ph["tools"]:
            if t["no_hit"]:
                self.stuck.append(f"search_docs: {plural(t['no_hit'], 'search', 'searches')} found nothing")
            if t["errors"]:
                self.stuck.append(f"{t['tool']}: {plural(t['errors'], 'call')} failed")
            if t["tool"] in ("check_tfvars", "check_chart_values") and t["calls"] - t["ok"]:
                self.stuck.append(f"{t['tool']}: {t['calls'] - t['ok']} of {t['calls']} checks found problems")
        if ph["failing"]:
            self.stuck.append("Most failing inputs (7 d): " + ", ".join(f"{r['input']} {r['n']}" for r in ph["failing"]))
        if ph["verdicts"]:
            self.stuck.append("Plan verdicts (7 d): " + ", ".join(f"{r['verdict']} {r['n']}" for r in ph["verdicts"]))
        if connects[self.days[-1]] and not y:
            self.stuck.append(f"{connects[self.days[-1]]} assistant connections made no tool call")
        # site
        if ph["site"] is None:
            self.funnel.insert(0, ("Evaluated · site visitors", "not measured yet", "", "", "needs the PostHog key"))
            return
        site = {r["day"]: r for r in ph["site"]}
        views = [site.get(d, {}).get("visitors", 0) for d in self.days]
        copies = [site.get(d, {}).get("copies", 0) for d in self.days]
        self.funnel.insert(0, ("Evaluated · site visitors", _fmt(views[-1]), compare(views[-1], views[:-1]), spark(views),
                               "PostHog, cookieless daily uniques"))
        self.funnel.insert(1, ("Installed · copied install", _fmt(copies[-1]), compare(copies[-1], copies[:-1]), spark(copies),
                               "copy events on eksplane.xyz"))
        if ph["referrers"]:
            self.funnel.insert(0, ("Seen · referrers (7 d)", ", ".join(f"{r['domain']} {r['n']}" for r in ph["referrers"]),
                                   "", "", "site page views by referring domain"))

    def github(self):
        gh = self.data("github")
        if gh is None:
            return
        views = gh.get("views") or {}
        y = views.get(self.days[-1], [0, 0])
        hist = [views.get(d, [0, 0])[1] for d in self.days[:-1]]
        if "traffic_skipped" in gh:
            self.funnel.append(("Evaluated · GitHub", "not measured yet", "", "", "GitHub traffic needs GH_READ_TOKEN"))
        elif "traffic_error" in gh:
            self.funnel.append(("Evaluated · GitHub", "not readable", "", "", gh["traffic_error"]))
        else:
            self.funnel.append(("Evaluated · GitHub visitors", _fmt(y[1]), compare(y[1], hist),
                                spark([views.get(d, [0, 0])[1] for d in self.days]), "GitHub traffic, ~1 day lag"))
        prev = (self.previous.get("github") or {}).get("data") or {}
        stars = gh["stars"]
        self.funnel.append(("Spread", f"{plural(stars, 'star')} · {plural(gh['forks'], 'fork')} · "
                            + (plural(gh['mentions'], 'mention') if gh.get('mentions') is not None else "mentions n/a"),
                            f"{stars - prev['stars']:+d} stars" if prev.get("stars") is not None else "", "",
                            "GitHub; mentions = code search for the domain"))
        if prev.get("stars") is not None and stars > prev["stars"]:
            self.wins.append(f"{plural(stars - prev['stars'], 'new star')} on GitHub ({stars} total).")
        ci = gh.get("ci")
        if ci and ci["conclusion"] != "success":
            self.act("Act", "CI on main is failing", f"Latest push run on main: {ci['conclusion']}.",
                     "A broken main blocks every fix and release.", "Fix the failing step on main.", ci["url"],
                     "1 h", "Claude", "blocks", "today", "ci-main")
        elif ci:
            self.clear.append("CI green")
        if gh.get("security_skipped"):
            pass
        elif gh.get("security_error"):
            self.act("Watch", "Security alerts could not be read", gh["security_error"],
                     "A vulnerable dependency or leaked key would go unnoticed.",
                     "Give the report token read access to security events.",
                     f"https://github.com/{config.REPO}/settings/security_analysis", "5 min", "You", "hygiene", "week",
                     "security-read")
        else:
            if gh.get("secret_alerts"):
                self.act("Act", f"{plural(gh['secret_alerts'], 'secret-scanning alert')} open", "GitHub secret scanning.",
                         "A leaked credential can be abused right now.", "Revoke the secret, then close the alert.",
                         f"https://github.com/{config.REPO}/security/secret-scanning", "30 min", "You", "blocks",
                         "today", "secret-alert")
            if gh.get("dependabot_alerts"):
                self.act("Watch", f"{plural(gh['dependabot_alerts'], 'Dependabot alert')} open", "GitHub Dependabot alerts.",
                         "Known-vulnerable dependency versions.", "Merge the fix PRs or bump the versions.",
                         f"https://github.com/{config.REPO}/security/dependabot", "1 h", "Claude", "costs", "week",
                         "dependabot")
            if not gh.get("secret_alerts") and not gh.get("dependabot_alerts"):
                self.clear.append("0 security alerts")
        renovate = [p for p in gh.get("open_prs", []) if "renovate" in p["author"]]
        if renovate:
            self.act("Watch", f"{plural(len(renovate), 'dependency update PR')} waiting",
                     "; ".join(f"#{p['number']} {p['title']}" for p in renovate[:4]),
                     "Pins drift further behind upstream each week.",
                     "Review and merge the green ones; test the major bumps.",
                     f"https://github.com/{config.REPO}/pulls?q=is%3Apr+is%3Aopen+author%3Aapp%2Frenovate",
                     "1 h", "Claude", "hygiene", "week", "renovate")
        prev_prs = {p["number"] for p in prev.get("open_prs", [])} if prev else set()
        new = [p for p in renovate if p["number"] not in prev_prs] if prev else []
        if new:
            self.chips.append(plural(len(new), "new dependency PR"))
        self.latest_release = gh.get("latest_release")

    def server(self):
        s, reg = self.data("server"), self.data("registry")
        if s:
            if s["get_mcp_status"] != 405 or s["get_mcp_seconds"] > 2:
                self.act("Act", "GET /mcp is slow again", f"GET returned {s['get_mcp_status']} in {s['get_mcp_seconds']} s.",
                         "A held GET bills a whole minute of instance time.", "Restore the 405 in hosted.py and redeploy.",
                         f"https://github.com/{config.REPO}/blob/main/mcp-server/src/eksplane_mcp/hosted.py", "30 min",
                         "Claude", "costs", "today", "get-mcp")
            latest = getattr(self, "latest_release", None)
            if latest and s["version"] != latest:
                self.act("Watch", "Server is behind the latest release", f"Server {s['version']}, release {latest}.",
                         "Assistants check against stale docs and contracts.", "Redeploy eksplane-mcp from the release tag.",
                         f"https://github.com/{config.REPO}/blob/main/hosting/README.md", "30 min", "You", "costs",
                         "week", "server-version")
            elif latest:
                self.clear.append(f"server {s['version']} = latest release")
        if reg:
            if not reg.get("listed") or reg.get("status") not in (None, "active"):
                self.act("Act", "MCP Registry listing is missing or inactive", str(reg),
                         "Aggregators and clients discover the server through the registry.",
                         "Republish with hosting/publish_registry.sh.", "https://registry.modelcontextprotocol.io",
                         "30 min", "You", "costs", "week", "registry")
            else:
                self.clear.append(f"MCP Registry {reg.get('version')} active")

    def reliability(self):
        g = self.data("gcp")
        if g:
            parts = []
            for label, c in g["checks"].items():
                if not c["total"]:
                    parts.append(f"{label}: no checks that day")
                    continue
                pct = 100 * c["passed"] / c["total"]
                parts.append(f"{label} {pct:.1f}%")
                if pct < 99:
                    self.act("Act", f"Uptime check '{label}' failed", f"{c['passed']} of {c['total']} checks passed "
                             f"({pct:.1f}%).", "Assistants got errors instead of answers.",
                             "Read the Cloud Run logs for the failures; roll back if a deploy caused them.",
                             config.LINKS["uptime"], "30 min", "Claude", "blocks", "today", f"uptime-{label}")
            if all(c["total"] and c["passed"] == c["total"] for c in g["checks"].values()):
                self.clear.append("uptime 100%" + (f" ({g['latency_ms']} ms)" if g.get("latency_ms") else ""))
            elif parts:
                self.chips.append("Uptime: " + ", ".join(parts))
            cost = g["cost_usd"]
            self.spend = cost
            if cost > 0.30:
                self.act("Watch", "Server spend is above normal", f"${cost:.2f} yesterday "
                         f"({g['billable_seconds']:,} billable instance-seconds).",
                         "Normal is a few cents a day; something is holding instances open.",
                         "Check request latency and GET /mcp in Cloud Run.", config.LINKS["billing"], "30 min",
                         "Claude", "costs", "week", "spend")
            else:
                self.clear.append(f"spend ~${cost:.2f}/day")
        s = self.data("sentry")
        if s:
            if s["new"]:
                self.act("Act", f"{plural(len(s['new']), 'new server error')}",
                         "; ".join(f"{i['title']} ×{i['count']}" for i in s["new"][:3]),
                         "Someone's tool call failed.", "Open the issue, fix and redeploy.",
                         s["new"][0]["link"] or config.LINKS["sentry"], "1 h", "Claude", "blocks", "today", "sentry")
            else:
                self.clear.append(f"0 new errors ({s['unresolved']} unresolved)")
        e = self.data("expiry")
        if e:
            if e["tls_days"] < 21:
                self.act("Act", "TLS certificate expires soon", f"{e['tls_days']} days left.",
                         "The site and server stop working for every client.",
                         "Check Firebase Hosting's certificate status for eksplane.xyz.",
                         f"https://console.firebase.google.com/project/{config.GCP_PROJECT}/hosting", "30 min", "You",
                         "blocks", "today", "tls")
            if e["domain_days"] < 45:
                self.act("Act", "Domain renewal is close", f"eksplane.xyz expires {e['domain_expires']} "
                         f"({e['domain_days']} days).", "If it lapses, everything is gone.",
                         "Renew at GoDaddy or turn on auto-renew.", "https://dcc.godaddy.com/control/portfolio",
                         "5 min", "You", "blocks", "week" if e["domain_days"] > 14 else "today", "domain")
            if e["tls_days"] >= 21 and e["domain_days"] >= 45:
                self.clear.append(f"TLS {e['tls_days']} d, domain {e['domain_days']} d")
        k = self.data("key")
        if k is not None and not k["exists"]:
            self.act("Watch", "Registry signing key has no backup",
                     f"Secret {config.KEY_BACKUP_SECRET} not found in {config.GCP_PROJECT}.",
                     "Losing the laptop means re-proving the domain before the next registry publish.",
                     f"Store it: gcloud secrets create {config.KEY_BACKUP_SECRET} --data-file=~/.config/eksplane/"
                     "mcp-registry-ed25519.pem (you run it; never paste the key anywhere).",
                     f"https://console.cloud.google.com/security/secret-manager?project={config.GCP_PROJECT}",
                     "5 min", "You", "hygiene", "later", "key-backup")

    def search(self):
        sc = self.data("search")
        if sc is None:
            return
        days = sorted(sc["days"])
        if not days:
            self.funnel.insert(0, ("Seen · Google", "no data yet", "", "", "Search Console, ~2 days behind"))
            return
        last = days[-1]
        imp = [sc["days"][d]["impressions"] for d in days]
        self.funnel.insert(0, ("Seen · Google", f"{_fmt(imp[-1])} impressions · {sc['days'][last]['clicks']} clicks",
                               compare(imp[-1], imp[:-1][-7:]), spark(imp[-8:]), f"Search Console, {last}"))
        if sc["queries"]:
            self.stuck.append("Top searches (Google): " + ", ".join(f"{q['query']} {q['impressions']}" for q in sc["queries"][:3]))

    def platform(self):
        k = self.data("eks")
        if not k:
            return
        newest = k["newest"]
        if not k["tested_version"]:
            self.act("Watch", "Eksplane names no tested EKS version",
                     f"Examples say REPLACE_WITH_SUPPORTED_EKS_VERSION; newest on EKS is {newest['version']} "
                     f"(standard support to {newest['standard_end']}).",
                     "A new user has to guess, and may pick an untested or soon-unsupported version.",
                     f"Test the stack on {newest['version']}, then name it in the docs and examples.",
                     config.EKS_CALENDAR.replace(".md", ".html"), "½ day", "Claude", "costs", "later", "eks-version")
        else:
            tested = k["tested"]
            days = (dt.date.fromisoformat(tested["standard_end"]) - self.day).days if tested else -1
            if days < 90:
                self.act("Watch", f"Tested EKS {k['tested_version']} leaves standard support soon",
                         f"Standard support ends {tested['standard_end'] if tested else 'unknown'} ({days} days); "
                         f"newest is {newest['version']}.", "Users on it start paying extended-support fees.",
                         f"Test and recommend {newest['version']}.", config.EKS_CALENDAR.replace(".md", ".html"),
                         "½ day", "Claude", "costs", "week" if days < 30 else "later", "eks-upgrade")
            else:
                self.clear.append(f"EKS {k['tested_version']} supported {days} d")
        prev = (self.previous.get("eks") or {}).get("data") or {}
        if prev.get("newest") and prev["newest"]["version"] != newest["version"]:
            self.chips.append(f"EKS {newest['version']} released")

    # --- assembly -----------------------------------------------------------------------------------------

    def build(self):
        self.headline_calls, self.headline_clients, self.week_calls, self.spend = 0, {}, None, None
        self.usage_source = None
        for step in (self.source_failures, self.usage, self.search, self.github, self.server, self.reliability, self.platform):
            step()
        self.actions.sort(key=lambda a: (-a["score"], EFFORT_ORDER.get(a["effort"], 9)))
        down = any(a["key"].startswith("uptime-") for a in self.actions)
        issues = sum(1 for a in self.actions if a["kind"] == "Act")
        health = "down" if down else ("all healthy" if not any(a["key"] in ("sentry", "ci-main", "tls", "domain", "secret-alert")
                                                                   for a in self.actions) else "1 issue" if issues == 1 else f"{issues} issues")
        first = next((c for c in self.chips if c.startswith("First")), None)
        if first:
            fact = first.lower()
        elif self.week_calls is None:
            fact = "usage not readable"
        else:
            fact = f"{self.headline_calls} tool call{'s' if self.headline_calls != 1 else ''} yesterday"
        n = len(self.actions)
        subject = f"Eksplane · {n} action{'s' if n != 1 else ''} · {fact} · {health}"
        top = self.actions[0] if self.actions else None
        if self.week_calls is None:
            use = "Usage couldn't be read yesterday."
        elif self.headline_calls:
            use = f"Yesterday assistants made {self.headline_calls} real tool calls (" + ", ".join(
                f"{c} {k}" for c, k in self.headline_clients.items()) + ")."
        else:
            use = f"No real tool calls yesterday ({self.week_calls} in the 7 days before)."
        headline = use + (f" Most important: {top['title'][0].lower() + top['title'][1:]}." if top else " Nothing needs you today.")
        return {"date": self.day.isoformat(), "subject": subject, "headline": headline, "chips": self.chips[:4],
                "actions": self.actions, "funnel": self.funnel, "stuck": self.stuck, "wins": self.wins[:3],
                "clear": self.clear, "sources": {k: {"ok": v["ok"], "as_of": v["as_of"], "error": v.get("error"), "skipped": v.get("skipped")}
                                                 for k, v in self.sources.items()}}


def build(day, sources, previous=None):
    return Builder(day, sources, previous).build()
