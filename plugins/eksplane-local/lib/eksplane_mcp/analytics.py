"""Hosted-mode product analytics and error reporting.

Only metadata leaves the server: the JSON-RPC method, the tool name, the assistant's product name, a traffic class
and a coarse outcome computed from the tool's *result*. Tool inputs, IP addresses and identifiers for people are
never sent. Nothing here runs unless POSTHOG_TOKEN or SENTRY_DSN is set.
"""

import json
import os
import re

from . import core

POSTHOG_HOST = os.environ.get("POSTHOG_HOST", "https://us.i.posthog.com")

ASSISTANTS = re.compile(r"^(claude-user|claude-code|claude|openai-mcp|chatgpt|codex|codex-mcp-client|cursor|vscode|"
                        r"visual-studio-code|windsurf|gemini|mcp-remote)", re.I)
CRAWLERS = re.compile(r"bot|probe|crawler|liveness|monitor|index|scanner|spider|uptime|stackdriver", re.I)
SCRIPTS = re.compile(r"^(python|node|curl|undici|axios|bun|go-http|wget|okhttp|java|unknown$)", re.I)


def traffic_class(client):
    """assistant, crawler, script or other, from the user agent's product name."""
    if CRAWLERS.search(client or ""):
        return "crawler"
    if ASSISTANTS.match(client or ""):
        return "assistant"
    if SCRIPTS.match(client or "unknown"):
        return "script"
    return "other"


def _known_inputs(component):
    try:
        return set(core._component(component)[1]["variables"])
    except Exception:  # unknown component: report no names at all
        return set()


def _result_payload(message):
    """The tool's result dict from a JSON-RPC response, or None."""
    result = message.get("result") if isinstance(message, dict) else None
    if not isinstance(result, dict):
        return None, False
    if isinstance(result.get("structuredContent"), dict):
        return result["structuredContent"], bool(result.get("isError"))
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            try:
                parsed = json.loads(item.get("text") or "")
            except ValueError:
                return None, bool(result.get("isError"))
            return (parsed if isinstance(parsed, dict) else None), bool(result.get("isError"))
    return None, bool(result.get("isError"))


def outcome(tool, response):
    """Coarse, input-free facts about one tools/call result."""
    if isinstance(response, dict) and "error" in response:
        return {"ok": False, "error_class": "jsonrpc_error"}
    data, is_error = _result_payload(response)
    if is_error or data is None:
        return {"ok": False, "error_class": "tool_error" if is_error else "unreadable_result"}
    if "error" in data:
        return {"ok": False, "error_class": "input_error"}
    out = {}
    if tool == "check_tfvars":
        errors, warnings = data.get("errors") or [], data.get("warnings") or []
        known = _known_inputs(data.get("component"))
        out = {"ok": bool(data.get("ok")), "errors": len(errors), "warnings": len(warnings),
               "component": data.get("component") if known else None,
               "parse_error": any(e.get("input") is None and "Not valid HCL" in str(e.get("issue")) for e in errors),
               "failing_inputs": sorted({e["input"] for e in errors if e.get("input") in known})[:10]}
    elif tool == "check_chart_values":
        out = {"ok": bool(data.get("ok")), "errors": len(data.get("errors") or []),
               "parse_error": any(e.get("path") is None for e in data.get("errors") or [])}
    elif tool == "review_plan":
        counts = data.get("counts") or {}
        out = {"ok": True, "verdict": data.get("verdict"), "errored": bool(data.get("errored")),
               **{f"plan_{k.replace('-', '_')}": int(v) for k, v in counts.items() if k in {"create", "update", "delete", "replace", "no-op", "read"} and isinstance(v, int)}}
    elif tool == "search_docs":
        results = data.get("results") or []
        out = {"ok": True, "hit": "none" if not results else "hit", "results": len(results)}
    elif tool in ("describe_inputs",):
        out = {"ok": True, "component": data.get("component")}
    else:
        out = {"ok": True}
    return out


class PostHog:
    """Sends events to PostHog's capture endpoint. Failures are swallowed: analytics never breaks a tool call."""

    def __init__(self, token, host=POSTHOG_HOST, post=None):
        self.token, self.url, self._post = token, host.rstrip("/") + "/i/v0/e/", post

    async def capture(self, event, properties):
        payload = {"api_key": self.token, "event": event, "distinct_id": "anon",
                   "properties": {**properties, "$process_person_profile": False, "$geoip_disable": True,
                                  "$lib": "eksplane-mcp"}}
        try:
            if self._post:
                await self._post(self.url, payload)
            else:
                import httpx

                async with httpx.AsyncClient(timeout=1.5) as client:
                    await client.post(self.url, json=payload)
        except Exception:
            pass


def posthog_from_env():
    token = os.environ.get("POSTHOG_TOKEN")
    return PostHog(token) if token else None


def scrub_event(event, hint=None):
    """Sentry before_send: keep the stack trace, drop anything that could carry user input or identity."""
    request = event.get("request")
    if isinstance(request, dict):
        for key in ("data", "cookies", "query_string", "env", "url"):
            request.pop(key, None)
        request["headers"] = {k: v for k, v in (request.get("headers") or {}).items()
                              if k.lower() == "content-type" and v == "application/json"}
    event.pop("user", None)
    event.pop("extra", None)
    for exc in (event.get("exception") or {}).get("values") or []:
        if "value" in exc:
            exc["value"] = "[scrubbed]"
        for frame in (exc.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    event.pop("breadcrumbs", None)
    if "logentry" in event:
        event["logentry"] = {"message": "[scrubbed]"}
    return event


def init_sentry(dsn=None, transport=None):
    dsn = dsn or os.environ.get("SENTRY_DSN")
    if not dsn:
        return False
    import sentry_sdk

    disabled = []
    try:  # its spans can carry tool arguments; errors are reported from server._result instead
        from sentry_sdk.integrations.mcp import MCPIntegration

        disabled.append(MCPIntegration())
    except Exception:
        pass
    off = {"mode": "off"}
    # SDK 3 collects by category and most categories default to on, so each one is switched off here.
    collect = {"user_info": False, "cookies": off, "url_query_params": off, "http_bodies": [],
               "http_headers": {"request": {"mode": "allowlist",
                                            "terms": ["user-agent", "content-type", "mcp-protocol-version"]}},
               "graphql": {"document": False, "variables": False}, "gen_ai": {"inputs": False, "outputs": False},
               "mcp": {"inputs": False, "outputs": False}, "database_query_data": False, "queues": False,
               "stack_frame_variables": False}
    options = dict(dsn=dsn, disabled_integrations=disabled, data_collection=collect, max_request_body_size="never",
                   max_breadcrumbs=0, before_send=scrub_event, traces_sample_rate=0.0,
                   release=f"eksplane-mcp@{core.contracts()['version']}", environment="production")
    if transport is not None:
        options["transport"] = transport
    sentry_sdk.init(**options)
    return True


def report_exception(exc):
    try:
        import sentry_sdk

        sentry_sdk.capture_exception(exc)
    except Exception:
        pass
