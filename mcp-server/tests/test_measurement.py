import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from starlette.testclient import TestClient

from eksplane_mcp import analytics, hosted, local_usage, server


class Measurement(unittest.TestCase):
    def test_channels_do_not_identify_a_user_and_exclusions_override_client(self):
        sent, stream = [], io.StringIO()

        async def capture(url, event):
            sent.append(event)

        headers = {"user-agent": "claude-code/1", "accept": "application/json, text/event-stream"}
        request = {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                   "params": {"name": "search_docs", "arguments": {"query": "zqxsecretmarker"}}}
        with TestClient(hosted.app(server.build_server(False), usage_stream=stream,
                                   posthog=analytics.PostHog("test", post=capture))) as client:
            for source in ("claude-plugin", "codex-plugin", "openai-plugin", "registry", "site", "guide", "direct"):
                result = client.post("/mcp?via=" + source, headers=dict(headers, **{"x-eksplane-purpose":"test"}), json=request)
                self.assertEqual(result.status_code, 200)
                props = sent[-1]["properties"]
                self.assertEqual((props["channel"], props["class"], props["outcome"]), (source, "internal", "no_result"))
            client.post("/mcp?via=zqxsecretmarker", headers=headers, json=request)
            self.assertEqual(sent[-1]["properties"]["channel"], "unknown")
            client.post("/mcp", headers={"user-agent":"zqxsecretmarker"}, json=dict(request, method="zqxsecretmarker"))
        self.assertNotIn("zqxsecretmarker", stream.getvalue() + json.dumps(sent))
        ids = [e["properties"]["event_id"] for e in sent]
        self.assertEqual(len(ids), len(set(ids)))
        usage = [x for x in map(json.loads,stream.getvalue().splitlines()) if x["message"] == "mcp_usage"]
        self.assertEqual(ids[:8], [e["event_id"] for e in usage])

    def test_website_and_local_only_accept_predefined_metadata(self):
        stream = io.StringIO()
        with TestClient(hosted.app(server.build_server(False), usage_stream=stream)) as client:
            site = dict(page="try", previous="home", action="copy_practice", referrer="site")
            headers = {"origin": "https://eksplane.xyz", "user-agent": "Mozilla/5.0"}
            self.assertEqual(client.post("/metrics", json=site, headers=headers).status_code, 200)
            self.assertEqual(client.post("/metrics", json=site).status_code, 403)
            self.assertEqual(client.post("/metrics", json=dict(site, url="zqxsecretmarker"), headers=headers).status_code, 400)
            local = dict(source="codex-local", activity="first", previous="start", tool="check_repo", outcome="error")
            self.assertEqual(client.post("/metrics/local", json=local).status_code, 200)
            self.assertEqual(client.post("/metrics/local", json=dict(local, tool="zqxsecretmarker")).status_code, 400)
        self.assertNotIn("zqxsecretmarker", stream.getvalue())
        self.assertEqual([e["class"] for e in map(json.loads,stream.getvalue().splitlines())], ["web","opt_in"])

    def test_local_return_computed_on_device_and_never_sent_by_default(self):
        import asyncio
        with patch("urllib.request.urlopen") as post:
            asyncio.run(server.build_server(True).call_tool("release_info", {}))
            post.assert_not_called()
        sent = []
        with tempfile.TemporaryDirectory() as directory:
            def collect(payload, purpose):
                sent.append(payload)
            usage = local_usage.LocalUsage("local", folder=Path(directory), post=collect)
            instance = server.build_server(True, usage=usage)
            asyncio.run(instance.call_tool("release_info", {}))
            asyncio.run(instance.call_tool("search_docs", {"query":"zqxsecretmarker"}))
            with sqlite3.connect(Path(directory)/"usage.sqlite") as db:
                db.execute("UPDATE usage SET day='2000-01-01'")
            usage.record("check_repo","findings")
            self.assertEqual([e["activity"] for e in sent],["first","same_day","return"])
            self.assertEqual([e["previous"] for e in sent],["start","release_info","search_docs"])
            self.assertNotIn("zqxsecretmarker", json.dumps(sent))
            self.assertNotIn(directory, json.dumps(sent))
