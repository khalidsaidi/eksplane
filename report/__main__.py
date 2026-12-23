"""python -m report [--dry-run] [--date YYYY-MM-DD] [--resend] [--data DIR] [--fixture FILE] [--out DIR]

Collects every source for the given day (default: yesterday in America/Edmonton), renders the email, sends it with
Resend unless --dry-run, and writes the snapshot to DIR/snapshots/<date>.json. A day whose snapshot says it was sent
is not sent again without --resend.
"""

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from . import adoption, collectors, config, render, rules


def yesterday():
    return dt.datetime.now(ZoneInfo(config.TIMEZONE)).date() - dt.timedelta(days=1)


def send(model, html_body, text_body, post=None, *, idempotency_key=None):
    payload = {"from": config.SENDER, "to": [config.RECIPIENT], "subject": model["subject"], "html": html_body,
               "text": text_body, "headers": {"X-Entity-Ref-ID": f"eksplane-report-{model['date']}"}}
    if post:
        return post(payload)
    import httpx

    headers = {"authorization": f"Bearer {os.environ['RESEND_API_KEY']}"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    r = httpx.post("https://api.resend.com/emails", json=payload, timeout=30, headers=headers)
    r.raise_for_status()
    return r.json().get("id")


def deliver_github(model, body, post=None):
    """Open one issue per day in the private report repo. GitHub emails it to the owner (watching + @mention)."""
    repo, token = os.environ["REPORT_REPO"], os.environ["REPORT_REPO_TOKEN"]
    payload = {"title": model["subject"], "body": body, "labels": ["daily-report"]}
    if post:
        return post(repo, payload)
    import httpx

    r = httpx.post(f"https://api.github.com/repos/{repo}/issues", json=payload, timeout=30,
                   headers={"authorization": f"Bearer {token}", "accept": "application/vnd.github+json"})
    r.raise_for_status()
    return r.json()["html_url"]


def deliver(model, html_body, text_body):
    """Resend when its key is set; otherwise a GitHub issue in REPORT_REPO."""
    if os.environ.get("RESEND_API_KEY"):
        return send(model, html_body, text_body)
    return deliver_github(model, render.markdown_report(model, mention=config.OWNER_LOGIN))


def main(argv=None):
    p = argparse.ArgumentParser(prog="report")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--resend", action="store_true")
    p.add_argument("--date")
    p.add_argument("--data", default="report-data")
    p.add_argument("--fixture")
    p.add_argument("--out", default="out")
    args = p.parse_args(argv)
    day = dt.date.fromisoformat(args.date) if args.date else yesterday()
    snapshots = Path(args.data) / "snapshots"
    snapshots.mkdir(parents=True, exist_ok=True)
    path = snapshots / f"{day.isoformat()}.json"
    prev_path = snapshots / f"{(day - dt.timedelta(days=1)).isoformat()}.json"
    previous = json.loads(prev_path.read_text())["sources"] if prev_path.exists() else {}
    existing = json.loads(path.read_text()) if path.exists() else None

    sources = collectors.load_fixture(args.fixture) if args.fixture else collectors.collect(day)
    history = {} if args.fixture else adoption.attach(sources, Path(args.data), day)
    model = rules.build(day, sources, previous, history)
    if day > yesterday() and not args.fixture:
        model["headline"] = "Partial day. " + model["headline"]
        model["subject"] = model["subject"].replace("yesterday", "so far")
    html_body, text_body = render.html_report(model), render.text_report(model)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.html").write_text(html_body)
    (out / "report.txt").write_text(text_body)
    (out / "report.md").write_text(render.markdown_report(model, mention=config.OWNER_LOGIN))
    (out / "report.json").write_text(json.dumps(model, indent=2))
    print(model["subject"])

    sent = existing.get("sent") if existing else None
    if args.dry_run:
        print("dry run: not sent")
    elif sent and not args.resend:
        print(f"already sent for {day} ({sent}); pass --resend to send again")
    else:
        sent = {"id": deliver(model, html_body, text_body), "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
        print(f"sent: {sent['id']}")
    if not args.fixture:
        path.write_text(json.dumps({"date": day.isoformat(), "sources": sources, "sent": sent}, indent=1, sort_keys=True))
    failed = [k for k, v in sources.items() if not v["ok"]]
    if failed:
        print("sources that failed: " + ", ".join(failed), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
