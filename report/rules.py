"""Turn collected sources into the report model: headline, chips, ranked actions, funnel, stuck points, wins."""

import datetime as dt
from urllib.parse import quote

from . import adoption, config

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
    def __init__(self, day, sources, previous=None, history=None):
        self.history = history or {}
        self.insights, self.publisher_summary = [], ""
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
        adoption.usage(self)

    def github(self):
        gh = self.data("github")
        if gh is None:
            return
        views = gh.get("views") or {}
        if "traffic_skipped" in gh:
            self.funnel.append(("Evaluated · GitHub", "not measured yet", "", "", "GitHub traffic needs GH_READ_TOKEN"))
        elif "traffic_error" in gh:
            self.funnel.append(("Evaluated · GitHub", "not readable", "", "", gh["traffic_error"]))
        else:
            for name, series, index in [("GitHub visitors", views, 1), ("GitHub clones", gh.get("clones") or {}, 0)]:
                dates = sorted(d for d in series if d <= self.days[-1])
                if not dates:
                    self.funnel.append((name, "not reported", "", "", "GitHub traffic"))
                    continue
                latest = dates[-1]
                values = [series[d][index] for d in dates[-8:]]
                label = _fmt(values[-1]) if latest == self.days[-1] else "pending"
                note = f"UTC {latest}" + (f" · {_fmt(values[-1])}" if label == "pending" else "")
                if index == 0:
                    note += ", includes automation"
                self.funnel.append((name, label, compare(values[-1], values[:-1]) if label != "pending" else "",
                                    spark(values), note))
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
                             f"({pct:.1f}%).", "A synthetic check failed. User impact is unconfirmed.",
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
                         "The server recorded an exception. Check its source.", "Open the issue, fix and redeploy.",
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
        if self.week_calls is None:
            fact = "usage not readable"
        else:
            fact = f"{self.headline_calls} tool call{'s' if self.headline_calls != 1 else ''} yesterday"
        if self.data("claude"):
            plugin = self.data("claude")["plugin"]
            fact = f"{plugin['installers']} installers · {plugin['active_7d']} active in 7d · {fact}"
        n = len(self.actions)
        subject = f"Eksplane · {n} action{'s' if n != 1 else ''} · {fact} · {health}"
        top = self.actions[0] if self.actions else None
        if self.week_calls is None:
            use = "Usage couldn't be read yesterday."
        elif self.headline_calls:
            use = f"{self.headline_calls} assistant-labelled tool calls (" + ", ".join(
                f"{c} {k}" for c, k in self.headline_clients.items()) + ")."
        else:
            use = f"No qualifying assistant tool calls on the report day ({self.week_calls} over 7 days)."
        headline = (self.publisher_summary + " " + use).strip() + (f" Most important: {top['title'][0].lower() + top['title'][1:]}." if top else " Nothing needs you today.")
        return {"insights": self.insights, "date": self.day.isoformat(), "subject": subject, "headline": headline, "chips": self.chips[:4],
                "actions": self.actions, "funnel": self.funnel, "stuck": self.stuck, "wins": self.wins[:3],
                "clear": self.clear, "sources": {k: {"ok": v["ok"], "as_of": v["as_of"], "error": v.get("error"), "skipped": v.get("skipped")}
                                                 for k, v in self.sources.items()}}


def build(day, sources, previous=None, history=None):
    return Builder(day, sources, previous, history).build()
