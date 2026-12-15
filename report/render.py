"""HTML (600 px, tables, inline CSS, no images) and plain-text renderings of one report model."""

import datetime as dt
import html

from . import config

# Mid-tone colours with a text label, so Gmail's forced dark mode keeps them readable.
COL = {"Act": ("#9b1c1c", "#fdecec"), "Watch": ("#8a5a00", "#fff4d6"), "OK": ("#17663a", "#e6f4ea")}
FONT = "15px/1.5 -apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"


def esc(s):
    return html.escape(str(s), quote=True)


def _date_label(iso):
    d = dt.date.fromisoformat(iso)
    return d.strftime("%A, %B ") + str(d.day)


CHANNELS = ["Connection source", "Date", "Handshakes", "Tool lists", "Tool calls"]
CHANNEL_NOTE = ("Clients may connect and list tools automatically. Only labelled requests identify the plugin. "
                "Older plugins and direct connections can look identical.")
DAILY = ["Date", "Claude calls", "OpenAI calls", "Other calls", "Claude.ai installs", "Active plugin accounts"]
DAILY_NOTE = "Calls exclude tagged tests, probes and suspected reviews. Calls use Edmonton dates and Claude exports use UTC. A dash means unavailable."


def day_columns(m):
    date = dt.date.fromisoformat(m["date"])
    return ["Activity", date.strftime("%b %d"), (date - dt.timedelta(days=1)).strftime("%b %d"), "Change", "Source"]


def _status(v):
    if v.get("skipped"):
        return esc(v["skipped"])
    return ("read " + esc(v["as_of"][11:16]) + " UTC") if v["ok"] else "failed: " + esc(v["error"])


def html_report(m):
    td = "padding:8px 10px 8px 0;border-bottom:1px solid #e3e3e3;vertical-align:top"
    h2 = "margin:26px 0 8px;font-size:14px;letter-spacing:.04em;text-transform:uppercase;color:#555"
    chips = "".join(f"<span style='display:inline-block;margin:0 6px 6px 0;padding:3px 9px;border:1px solid #d6d6d6;"
                    f"border-radius:12px;font-size:12px;color:#444'>{esc(c)}</span>" for c in m["chips"])
    insights = "".join(f"<p>{esc(line)}</p>" for line in m["insights"])
    acts = ""
    for i, a in enumerate(m["actions"], 1):
        fg, bg = COL[a["kind"]]
        go = (f" · <a href='{esc(a['go'])}' style='color:#1a5fb4'>Claude: go</a>" if a.get("go") else "")
        acts += (f"<table role='presentation' width='100%' style='border-collapse:collapse;margin:0 0 10px;"
                 f"border:1px solid #e3e3e3'><tr><td style='padding:10px 12px'>"
                 f"<div><span style='display:inline-block;font-size:11px;font-weight:700;color:{fg};background:{bg};"
                 f"border-radius:9px;padding:1px 8px'>{a['kind']}</span> <strong>{i}. {esc(a['title'])}</strong></div>"
                 f"<div style='margin-top:6px;font-size:13px;color:#444'><strong>Evidence:</strong> {esc(a['evidence'])}</div>"
                 f"<div style='font-size:13px;color:#444'><strong>Why:</strong> {esc(a['why'])}</div>"
                 f"<div style='margin-top:4px'><strong>Do:</strong> {esc(a['do'])}</div>"
                 f"<div style='margin-top:6px;font-size:13px'><a href='{esc(a['link'])}' style='color:#1a5fb4'>Open</a>"
                 f" · {esc(a['effort'])} · <strong>{esc(a['who'])}</strong>{go}</div></td></tr></table>")
    if not acts:
        acts = "<p style='margin:0'>Nothing needs you today.</p>"
    header = "".join(f"<th style='{td};text-align:left'>{esc(label)}</th>" for label in day_columns(m))
    rows = "".join(
        f"<tr><td style='{td};font-weight:600'>{esc(s)}</td><td style='{td}'>{esc(y)}</td>"
        f"<td style='{td};color:#555'>{esc(c)}</td><td style='{td};font-family:monospace;letter-spacing:1px'>{esc(t)}</td>"
        f"<td style='{td};color:#777;font-size:12px'>{esc(src)}</td></tr>" for s, y, c, t, src in m["funnel"])
    channels = ""
    if m["channels"]:
        channel_rows = "".join("<tr>" + "".join(f"<td style='{td}'>{esc(v)}</td>" for v in row)
                               + "</tr>" for row in [CHANNELS, *m["channels"]])
        channels = (f"<div style='{h2}'>Hosted MCP activity</div><table style='border-collapse:collapse;font-size:13px'>"
                    f"{channel_rows}</table><p>{CHANNEL_NOTE}</p>")
    daily = ""
    if len(m["daily"]) > 1:
        daily_rows = "".join("<tr>" + "".join(f"<td style='{td}'>{esc(v)}</td>" for v in row)
                             + "</tr>" for row in [DAILY, *m["daily"]])
        daily = (f"<div style='{h2}'>Day by day</div><table style='border-collapse:collapse;font-size:13px'>"
                 f"{daily_rows}</table><p>{DAILY_NOTE}</p>")
    stuck = ("<div style='" + h2 + "'>Findings and gaps</div><ul style='margin:0;padding-left:18px'>"
             + "".join(f"<li>{esc(s)}</li>" for s in m["stuck"]) + "</ul>") if m["stuck"] else ""
    wins = ("<div style='" + h2 + "'>Wins</div><ul style='margin:0;padding-left:18px'>"
            + "".join(f"<li>{esc(w)}</li>" for w in m["wins"]) + "</ul>") if m["wins"] else ""
    clear = (f"<div style='margin-top:18px;padding:10px 12px;background:{COL['OK'][1]};color:{COL['OK'][0]};"
             f"font-size:14px'><strong>OK</strong> · All clear: {esc(', '.join(m['clear']))}</div>") if m["clear"] else ""
    foot = "".join(
        f"<tr><td style='padding:3px 10px 3px 0;vertical-align:top;white-space:nowrap'><strong>{esc(k)}</strong></td>"
        f"<td style='padding:3px 0'>{_status(v)}</td></tr>"
        for k, v in m["sources"].items())
    links = " · ".join(f"<a href='{esc(u)}' style='color:#1a5fb4'>{esc(k)}</a>" for k, u in config.LINKS.items())
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="color-scheme" content="light dark"><meta name="supported-color-schemes" content="light dark"><title>{esc(m['subject'])}</title></head>
<body style="margin:0;background:#f2f2f0"><table role="presentation" width="100%" style="border-collapse:collapse"><tr><td align="center">
<table role="presentation" width="600" style="max-width:600px;width:100%;border-collapse:collapse;background:#fafaf8"><tr><td style="padding:24px 22px;font:{FONT};color:#1f1f1f">
<div style="font-size:12px;color:#777">Eksplane daily report · covers {esc(_date_label(m['date']))} ({esc(config.TIMEZONE)})</div>
<div style="margin:8px 0 12px;font-size:18px;font-weight:600;line-height:1.35">{esc(m['headline'])}</div>
<div>{chips}</div>
<table width="100%" style="border-collapse:collapse;font-size:14px"><tr>{header}</tr>{rows}</table>
{insights}{channels}{stuck}{daily}
<div style="{h2}">Actions</div>{acts}
{wins}{clear}
<div style="{h2}">Sources</div>
<table role="presentation" width="100%" style="border-collapse:collapse;font-size:12px;color:#666">{foot}</table>
<div style="margin-top:12px;font-size:12px">{links}</div>
<div style="margin-top:14px;font-size:11px;color:#999">Sent by the daily-report workflow in {esc(config.REPO)}. Alerts for outages, errors and spend arrive separately as they happen.</div>
</td></tr></table></td></tr></table></body></html>
"""


def text_report(m):
    out = [m["subject"], "", m["headline"], ""]
    if m["chips"]:
        out += ["Since yesterday: " + " · ".join(m["chips"]), ""]
    activity = [day_columns(m), *m["funnel"]]
    widths = [max(len(row[i]) for row in activity) for i in range(5)]
    out += ["  ".join(value.ljust(widths[i]) for i,value in enumerate(row)).rstrip() for row in activity]
    out += ["", *m["insights"], ""]
    if m["channels"]:
        out += ["HOSTED MCP ACTIVITY", " | ".join(CHANNELS)] + [" | ".join(row) for row in m["channels"]] + [CHANNEL_NOTE, ""]
    if len(m["daily"]) > 1:
        out += ["DAY BY DAY", " | ".join(DAILY)] + [" | ".join(row) for row in m["daily"]] + [DAILY_NOTE, ""]
    out.append("ACTIONS")
    if not m["actions"]:
        out.append("  Nothing needs you today.")
    for i, a in enumerate(m["actions"], 1):
        out += [f"{i}. [{a['kind'].upper()}] {a['title']}", f"   Evidence: {a['evidence']}", f"   Why: {a['why']}",
                f"   Do: {a['do']}", f"   {a['link']}", f"   {a['effort']} · {a['who']}"]
        if a.get("go"):
            out.append(f"   Claude: go → {a['go']}")
        out.append("")
    if m["stuck"]:
        out += ["", "FINDINGS AND GAPS"] + [f"  - {s}" for s in m["stuck"]]
    if m["wins"]:
        out += ["", "WINS"] + [f"  - {x}" for x in m["wins"]]
    if m["clear"]:
        out += ["", "OK · All clear: " + ", ".join(m["clear"])]
    out += ["", "SOURCES"] + [f"  {k}: " + html.unescape(_status(v)) for k, v in m["sources"].items()]
    out += ["", " · ".join(f"{k}: {u}" for k, u in config.LINKS.items())]
    return "\n".join(out) + "\n"


def _md(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


def markdown_report(m, mention=None):
    """GitHub-flavoured Markdown for the issue that GitHub emails to the owner."""
    out = []
    if mention:
        out.append(f"@{mention} · Eksplane daily report · covers {_date_label(m['date'])} ({config.TIMEZONE})")
        out.append("")
    out += [f"### {m['headline']}", ""]
    if m["chips"]:
        out += ["**Since yesterday:** " + " · ".join(m["chips"]), ""]
    out += ["| " + " | ".join(day_columns(m)) + " |", "|---|---:|---:|---:|---|"]
    out += ["| " + " | ".join(_md(v) for v in row) + " |" for row in m["funnel"]]
    out += [""] + [f"- {line}" for line in m["insights"]] + [""]
    if m["channels"]:
        out += ["## Hosted MCP activity", "", "| " + " | ".join(CHANNELS) + " |", "|---|---|---:|---:|---:|"]
        out += ["| " + " | ".join(row) + " |" for row in m["channels"]]
        out += ["", CHANNEL_NOTE, ""]
    if len(m["daily"]) > 1:
        out += ["## Day by day", "", "| " + " | ".join(DAILY) + " |", "|---|---:|---:|---:|---:|---:|"]
        out += ["| " + " | ".join(row) + " |" for row in m["daily"]]
        out += ["", DAILY_NOTE, ""]
    out.append("## Actions")
    if not m["actions"]:
        out.append("Nothing needs you today.")
    badge = {"Act": "🔴 **Act**", "Watch": "🟠 **Watch**", "OK": "🟢 **OK**"}
    for i, a in enumerate(m["actions"], 1):
        go = f" · [Claude: go]({a['go']})" if a.get("go") else ""
        out += [f"{i}. {badge[a['kind']]} — **{a['title']}**",
                f"- **Evidence:** {a['evidence']}",
                f"- **Why:** {a['why']}",
                f"- **Do:** {a['do']}",
                f"- [Open]({a['link']}) · {a['effort']} · **{a['who']}**{go}", ""]
    if m["stuck"]:
        out += ["", "## Findings and gaps"] + [f"- {s}" for s in m["stuck"]]
    if m["wins"]:
        out += ["", "## Wins"] + [f"- {w}" for w in m["wins"]]
    if m["clear"]:
        out += ["", "> 🟢 **All clear:** " + ", ".join(m["clear"])]
    out += ["", "<details><summary>Sources</summary>", ""]
    out += [f"- **{k}:** {html.unescape(_status(v))}" for k, v in m["sources"].items()]
    out += ["", " · ".join(f"[{k}]({u})" for k, u in config.LINKS.items()), "", "</details>"]
    return "\n".join(out) + "\n"
