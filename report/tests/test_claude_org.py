import datetime as dt
import json
import os
import unittest
from unittest.mock import patch

import httpx

from report import collectors, rules


class ClaudeOrganization(unittest.TestCase):
    day = dt.date(2026, 12, 14)

    def collect(self, handler):
        with patch.dict(os.environ, ANTHROPIC_ANALYTICS_KEY="example"):
            with httpx.Client(transport=httpx.MockTransport(handler)) as client:
                return collectors.collect(self.day, collectors.Http(client), only={"claude_org"})

    def test_paginated_aggregates_remain_separate_from_marketplace_and_calls(self):
        def respond(request):
            self.assertEqual(request.url.host, "api.anthropic.com")
            self.assertEqual(request.headers["authorization"], "Bearer example")
            self.assertNotIn("group_by[]", request.url.params)
            self.assertEqual(request.url.params.get_list("filter[]"), ["plugin_name:eksplane", "plugin_name:eksplane-local"])
            if request.url.params["date"] == "2026-12-14":
                return httpx.Response(400)
            second = "page" in request.url.params
            row = dict(plugin_name="eksplane-local" if second else "eksplane", install_count=None if second else 2,
                       invocation_count=5, distinct_user_count=3, plugin_id="private-id")
            return httpx.Response(200, json={"data":[row], "next_page":None if second else "next"})

        sources = self.collect(respond)
        self.assertNotIn("private-id", json.dumps(sources))
        model = rules.build(self.day, sources)
        rows = {row[0]:row[1:3] for row in model["funnel"]}
        self.assertEqual(rows["eksplane installers"], ("unavailable", "2"))
        self.assertEqual(rows["eksplane-local installers"], ("unavailable", "unavailable"))
        self.assertNotIn("Claude.ai plugin installs", rows)
        self.assertIn("usage not readable", model["subject"])

    def test_auth_failure_never_looks_like_zero_or_exposes_credentials(self):
        sources = self.collect(lambda request: httpx.Response(403, text="example"))
        self.assertFalse(sources["claude_org"]["ok"])
        self.assertNotIn("example", json.dumps(sources))
        self.assertIn("HTTP 403", sources["claude_org"]["error"])
