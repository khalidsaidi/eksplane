"""Exercise the private archive and the send/receipt failure boundary."""
import datetime as dt
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from report import scheduled
from report.tests.test_report import fixture


class ScheduledDelivery(unittest.TestCase):
    def test_retry_reuses_message_and_provider_key_then_skips(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            remote, archive, out = root / "remote", root / "data", root / "out"
            def git(*args, cwd=root):
                subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)
            git("init", "--bare", "-b", "main", remote)
            git("clone", remote, archive)
            git("-c", "user.email=test@example.org", "-c", "user.name=Test",
                "commit", "--allow-empty", "-m", "Initialize", cwd=archive)
            git("push", "origin", "HEAD:main", cwd=archive)
            now = dt.datetime(2026, 12, 15, 10, 56, tzinfo=dt.timezone.utc)
            day = scheduled.due(archive, now)
            self.assertEqual(day, dt.date(2026, 12, 14))
            with patch.dict("os.environ", {"RESEND_API_KEY": "example"}), \
                    patch("report.__main__.collectors.collect", return_value=fixture()) as collect, \
                    patch.object(scheduled, "send", side_effect=[TimeoutError, "receipt"]) as send:
                scheduled.run(archive, out, day, preview=True)
                send.assert_not_called()
                self.assertFalse((archive/"pending").exists())
                with self.assertRaises(TimeoutError):
                    scheduled.run(archive, out, day)
                retry = root / "retry"
                git("clone", remote, retry)
                self.assertEqual(scheduled.due(retry, now), day)
                scheduled.run(retry, out, day)
                self.assertEqual(collect.call_count, 2)
                self.assertEqual(send.call_args_list[0], send.call_args_list[1])
                self.assertEqual(send.call_args.kwargs["idempotency_key"], "eksplane-daily/2026-12-14")
                fresh = root / "fresh"
                git("clone", remote, fresh)
                self.assertIsNone(scheduled.due(fresh, now))
                scheduled.run(fresh, out, day)
                self.assertEqual(send.call_count, 2)
                self.assertFalse((fresh/"pending"/f"{day}.json").exists())
                saved = json.loads((fresh/"snapshots"/f"{day}.json").read_text())
                self.assertEqual(saved["sent"]["id"], "receipt")

    def test_missing_mail_key_cannot_fall_back_to_public_issue(self):
        with patch.dict("os.environ", {}, clear=True), tempfile.TemporaryDirectory() as work:
            with self.assertRaisesRegex(RuntimeError, "credentials unavailable"):
                scheduled.run(Path(work), Path(work), dt.date(2026,12,14))
