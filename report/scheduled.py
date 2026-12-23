"""Private report delivery from the public repository's trusted main workflow."""

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
from zoneinfo import ZoneInfo

from . import config
from .__main__ import main as render_report, send


def due(archive, now, requested="", preview=False):
    today = min(now.astimezone(ZoneInfo(zone)).date() for zone in {config.TIMEZONE, "America/Vancouver"})
    latest = today - dt.timedelta(days=1)
    day = dt.date.fromisoformat(requested) if requested else latest
    if day > latest:
        raise ValueError("Select a completed reporting day")
    if preview:
        return day
    candidates = [day]
    # Recover a missed day on a later check. A stale pending message must
    # never block a newer report or override an explicit manual date.
    start = archive / "email-start"
    if not requested and start.exists() and day > dt.date.fromisoformat(start.read_text().strip()):
        candidates.append(day - dt.timedelta(days=1))
    for candidate in candidates:
        path = archive / "snapshots" / f"{candidate}.json"
        if not path.exists() or not json.loads(path.read_text()).get("sent"):
            return candidate
    return None


def persist(archive, day):
    # Only the private data checkout has write access. Never commit an output
    # directory, environment file, provider credential or execution log.
    path = f"snapshots/{day}.json"
    pending = f"pending/{day}.json"
    for args in (["add", "-A", "--", path, pending],
                 ["-c", "user.name=eksplane-report", "-c", "user.email=eksplane-report@users.noreply.github.com",
                  "commit", "-q", "-m", f"Report delivery {day}", "--", path, pending],
                 ["pull", "-q", "--rebase", "origin", "main"],
                 ["push", "-q", "origin", "HEAD:main"]):
        subprocess.run(["git", *args], cwd=archive, check=True, capture_output=True)


def run(archive, out, day, preview=False):
    snapshot = archive / "snapshots" / f"{day}.json"
    pending = archive / "pending" / f"{day}.json"
    if not preview and not os.environ.get("RESEND_API_KEY"):
        raise RuntimeError("Email credentials unavailable")
    if not preview and snapshot.exists() and json.loads(snapshot.read_text()).get("sent"):
        return
    if preview or not pending.exists():
        render_report(["--date", str(day), "--dry-run", "--data", str(archive), "--out", str(out)])
        model = json.loads((out / "report.json").read_text())
        if model["date"] != str(day) or not any(model["sources"].get(name, {}).get("ok") and
                not model["sources"][name].get("skipped") for name in ("logs", "posthog")):
            raise RuntimeError("No usable source for MCP activity")
        if preview:
            return
        # The provider rejects a different payload under the same key. Freeze
        # the exact email before sending, so failed receipt writes can retry.
        pending.parent.mkdir(exist_ok=True)
        pending.write_text(json.dumps({"subject": model["subject"], "date": str(day),
                                       "html": (out / "report.html").read_text(),
                                       "text": (out / "report.txt").read_text(),
                                       "prepared_at": dt.datetime.now(dt.timezone.utc).isoformat()}))
        persist(archive, day)
    payload = json.loads(pending.read_text())
    now = dt.datetime.now(dt.timezone.utc)
    if payload["date"] != str(day) or now - dt.datetime.fromisoformat(payload["prepared_at"]) >= dt.timedelta(hours=24):
        raise RuntimeError("Check the private pending delivery against the provider before retrying")
    message_id = send(payload, payload["html"], payload["text"], idempotency_key=f"eksplane-daily/{day}")
    if not message_id:
        raise RuntimeError("Email provider returned no receipt")
    data = json.loads(snapshot.read_text())
    data["sent"] = {"id": message_id, "channel": "resend", "at": now.isoformat(timespec="seconds")}
    snapshot.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    pending.unlink()
    persist(archive, day)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("check", "deliver"))
    args = parser.parse_args()
    archive = Path(os.environ["REPORT_ARCHIVE"]).resolve()
    if archive == Path.cwd().resolve() or not (archive / ".git").exists():
        raise RuntimeError("Separate private checkout required")
    preview = os.environ.get("PREVIEW") == "true"
    if args.mode == "check":
        day = due(archive, dt.datetime.now(dt.timezone.utc), os.environ.get("REPORT_DATE"), preview)
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            print(f"date={day or ''}", file=f)
        return
    run(archive, Path(os.environ["RUNNER_TEMP"]) / "digest", dt.date.fromisoformat(os.environ["SELECTED_DAY"]), preview)


if __name__ == "__main__":
    main()
