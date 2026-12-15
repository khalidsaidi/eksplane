"""Optional local reporting. No installation ID, profile path or clock value is transmitted."""
import datetime as dt
import functools
import json
from pathlib import Path
import sqlite3
import threading
import urllib.request

from .measurement import TOOLS

LOCAL_TOOLS = TOOLS | {"check_repo", "trial_preflight", "read_trial_result", "preview_commands", "review_plan_file"}
ORIGINS = {"local", "claude-local", "codex-local"}
STATES = {"first", "return", "same_day"}
RESULTS = {"success", "findings", "error", "no_result"}


def valid(data):
    allowed = {"tool": LOCAL_TOOLS, "previous": LOCAL_TOOLS | {"start"}, "source": ORIGINS,
               "activity": STATES, "outcome": RESULTS}
    return isinstance(data, dict) and data.keys() == allowed.keys() and all(
        isinstance(data[k], str) and data[k] in choices for k, choices in allowed.items())


def send(data, purpose):
    headers = {"Content-Type": "application/json", "User-Agent": "EksplaneLocal/1"}
    if purpose:
        headers["X-Eksplane-Purpose"] = purpose
    request = urllib.request.Request("https://eksplane.xyz/metrics/local", json.dumps(data).encode(), headers)
    with urllib.request.urlopen(request, timeout=1):
        pass


class LocalUsage:
    def __init__(self, source, purpose=None, folder=None, post=send):
        self.source, self.purpose, self.post = source, purpose, post
        self.folder = folder or Path.home() / ".local" / "state" / "eksplane"
        self.lock = threading.Lock()
        self.last = "start"

    def record(self, tool, outcome):
        try:
            with self.lock:
                data = dict(tool=tool, previous=self.last, source=self.source, outcome=outcome, activity="same_day")
                if not valid(data):
                    return
                self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
                name = "test.sqlite" if self.purpose else "usage.sqlite"
                day = dt.datetime.now(dt.timezone.utc).date().isoformat()
                with sqlite3.connect(self.folder / name, timeout=0.2) as db:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute("CREATE TABLE IF NOT EXISTS usage (source TEXT PRIMARY KEY, day TEXT)")
                    old = db.execute("SELECT day FROM usage WHERE source=?", (self.source,)).fetchone()
                    if not old or old[0] != day:
                        data["activity"] = "return" if old else "first"
                        db.execute("INSERT OR REPLACE INTO usage VALUES (?,?)", (self.source, day))
                db.close()
                self.last = tool
                self.post(data, self.purpose)
        except Exception:
            # A locked state directory or failed connection must never prevent local work.
            pass

    def tool(self, server, **options):
        def wrap(fn):
            @functools.wraps(fn)
            def call(*args, **kwargs):
                try:
                    result = fn(*args, **kwargs)
                except Exception:
                    self.record(fn.__name__, "error")
                    raise
                outcome = "success"
                if "error" in result or result.get("exit_code", 0):
                    outcome = "error"
                elif result.get("ok") is False or result.get("errored") or result.get("ready") is False:
                    outcome = "findings"
                elif fn.__name__ == "search_docs" and not result.get("results"):
                    outcome = "no_result"
                self.record(fn.__name__, outcome)
                return result
            return server.tool(**options)(call)
        return wrap
