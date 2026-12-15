"""Hosted mode: stateless streamable HTTP at /mcp, a health check and a per-client rate limit."""

import json
import os
import re
import sys
import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from . import analytics, core, local_usage, measurement

RATE_LIMIT = int(os.environ.get("EKSPLANE_RATE_LIMIT", "120"))  # requests per client per minute
WINDOW = 60.0


class RateLimit(BaseHTTPMiddleware):
    def __init__(self, app, limit=RATE_LIMIT):
        super().__init__(app)
        self.limit, self.hits = limit, defaultdict(deque)

    async def dispatch(self, request, call_next):
        if request.url.path.startswith(("/mcp", "/metrics")) and self.limit > 0:
            forwarded = request.headers.get("x-forwarded-for", "")
            client = forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")
            now, hits = time.monotonic(), self.hits[client]
            while hits and now - hits[0] > WINDOW:
                hits.popleft()
            if len(hits) >= self.limit:
                return JSONResponse({"error": "Too many requests; try again in a minute."}, status_code=429,
                                    headers={"retry-after": "60"})
            hits.append(now)
            if len(self.hits) > 10000:
                self.hits = defaultdict(deque, {k: v for k, v in self.hits.items() if v and now - v[-1] <= WINDOW})
        return await call_next(request)


def client_name(user_agent):
    """The product part of a user agent ("claude-code", "Claude-User", "openai-mcp"), nothing that identifies a person."""
    match = re.match(r"[A-Za-z][A-Za-z0-9._-]{0,39}", user_agent or "")
    return match.group(0) if match else "unknown"


def rpc_messages(body):
    """The JSON-RPC message dicts in a request or response body (single or batch)."""
    try:
        parsed = json.loads(body)
    except ValueError:
        return []
    return [m for m in (parsed if isinstance(parsed, list) else [parsed]) if isinstance(m, dict)]


class Usage:
    """One usage line per handshake, list, prompt retrieval or tool call, one mcp_outcome line
    per tool call with a coarse outcome computed from the result, and, when PostHog is configured, one event per
    JSON-RPC message. No IP, no inputs."""

    def __init__(self, app, stream=None, posthog=None):
        self.app, self.stream, self.posthog = app, stream, posthog

    def _print(self, record):
        print(json.dumps({"severity": "INFO", **record}), file=self.stream or sys.stdout, flush=True)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "POST" or scope["path"].rstrip("/") != "/mcp":
            return await self.app(scope, receive, send)
        messages, body = [], b""
        while True:
            message = await receive()
            messages.append(message)
            if message["type"] != "http.request":
                break
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        headers = dict(scope.get("headers") or [])
        user_agent = headers.get(b"user-agent", b"").decode("latin-1")
        client = client_name(user_agent)
        common = measurement.context(scope, headers, client, analytics.traffic_class(client))
        requests = rpc_messages(body)
        events = [measurement.event(request, common) for request in requests]
        for props in events:
            if props["method"] in {"initialize", "tools/call", "tools/list", "prompts/get"}:
                self._print({"message": "mcp_usage", **props})
        self._print({"message": "mcp_arrived", **common, "methods": [p["method"] for p in events[:20]]})

        async def replay():
            return messages.pop(0) if messages else await receive()

        if not any(r.get("method") == "tools/call" for r in requests) and not self.posthog:
            return await self.app(scope, replay, send)
        held, response = [], b""

        async def capture(message):
            nonlocal response
            if message["type"] == "http.response.start":
                held.append(message)
                return
            if message["type"] == "http.response.body":
                held.append(message)
                response += message.get("body", b"")
                if message.get("more_body"):
                    return
                await self._send_events(requests, response, events)
                while held:
                    await send(held.pop(0))
                return
            await send(message)

        try:
            await self.app(scope, replay, capture)
        finally:
            while held:  # never swallow a response if anything above failed
                await send(held.pop(0))

    async def _send_events(self, requests, response, events):
        replies = {m["id"]: m for m in rpc_messages(response) if isinstance(m.get("id"), (int, str))}
        for request, props in zip(requests, events):
            name = "mcp_request"
            if props["method"] == "tools/call":
                name = "mcp_tool_call"
                key = request.get("id")
                reply = replies.get(key) if isinstance(key, (str, int)) else None
                props.update(analytics.outcome(props["tool"], reply))
                props["outcome"] = measurement.outcome_kind(props)
                self._print({"message": "mcp_outcome", **props})
            if self.posthog:
                await self.posthog.capture(name, props)


class NoStream:
    """Answers GET /mcp with 405 at once. The server is stateless and JSON-only, so it never offers the optional SSE
    stream; without this, the SDK holds a GET open until Cloud Run's timeout and bills the whole minute."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("method") == "GET" and scope["path"].rstrip("/") == "/mcp":
            response = JSONResponse({"error": "Method not allowed; use POST."}, status_code=405,
                                    headers={"allow": "POST"})
            return await response(scope, receive, send)
        return await self.app(scope, receive, send)


RUNS = "https://api.github.com/repos/khalidsaidi/eksplane/actions/workflows/lab.yml/runs?branch=main&status=success&per_page=1"


async def latest_passing_run():
    """The newest full run that passed on main, from GitHub's public API. No user data is involved."""
    import httpx

    async with httpx.AsyncClient(timeout=6) as client:
        response = await client.get(RUNS, headers={"accept": "application/vnd.github+json", "user-agent": "eksplane-status"})
    response.raise_for_status()
    run = response.json()["workflow_runs"][0]
    return {"url": run["html_url"], "finished": run["updated_at"], "commit": run["head_sha"][:7]}


def app(server, limit=RATE_LIMIT, usage_stream=None, posthog=None, fetch_run=latest_passing_run):
    @server.custom_route("/metrics/local", methods=["POST"])
    @server.custom_route("/metrics", methods=["POST"])
    async def website(request):
        # No arbitrary properties, URLs, selections, browser headers or IDs.
        local = request.url.path == "/metrics/local"
        if not local and request.headers.get("origin") != "https://eksplane.xyz":
            return JSONResponse({}, status_code=403)
        allowed = {"page": measurement.PAGES, "previous": measurement.PAGES,
                   "referrer": measurement.REFERRERS, "action": measurement.ACTIONS}
        try:
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw) + len(chunk) > 512:
                    return JSONResponse({}, status_code=413)
                raw.extend(chunk)
            data = json.loads(raw)
            if local:
                if not local_usage.valid(data):
                    raise ValueError
            elif not isinstance(data, dict) or data.keys() != allowed.keys() or any(
                    not isinstance(data[k], str) or data[k] not in values for k, values in allowed.items()):
                raise ValueError
        except (TypeError, ValueError):
            return JSONResponse({}, status_code=400)
        product = client_name(request.headers.get("user-agent", ""))
        kind = analytics.traffic_class(product)
        common = measurement.context(request.scope, dict(request.scope["headers"]), product,
                                     "web" if kind == "other" else kind)
        if local and common["class"] == "web":
            common["class"] = "opt_in"
        name = "local_usage" if local else "site_usage"
        props = dict(common, **data, event_id=str(measurement.uuid4()))
        print(json.dumps({"message": name, **props}), file=usage_stream or sys.stdout, flush=True)
        if posthog:
            await posthog.capture(name, props)
        return JSONResponse({"ok": True})

    @server.custom_route("/health", methods=["GET"])
    async def health(request):
        return JSONResponse({"ok": True, "version": core.contracts()["version"]})

    cached = {"at": 0.0, "run": None}

    @server.custom_route("/status", methods=["GET"])
    async def status(request):
        """What the site's proof page shows: the release, the versions under test, and the last passing run."""
        if time.monotonic() - cached["at"] > 600 or cached["run"] is None:
            try:
                cached["run"] = dict(await fetch_run(), available=True)
            except Exception:  # GitHub unreachable or rate-limited: the page links to the runs instead
                cached["run"] = cached["run"] or {"available": False}
            cached["at"] = time.monotonic()
        return JSONResponse({"release": core.contracts()["version"], "tested_versions": core.proof()["tested"],
                             "latest_passing_run": cached["run"],
                             "all_runs": core.REPO + "/actions/workflows/lab.yml?query=branch%3Amain+is%3Asuccess"},
                            headers={"cache-control": "public, max-age=300"})

    application = server.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0",
                                             max_request_body_size=core.MAX_INPUT_BYTES + 512 * 1024)
    application.add_middleware(RateLimit, limit=limit)
    application.add_middleware(Usage, stream=usage_stream, posthog=posthog)
    application.add_middleware(NoStream)
    return application


def serve(server, port):
    import uvicorn

    analytics.init_sentry()
    uvicorn.run(app(server, posthog=analytics.posthog_from_env()), host="0.0.0.0", port=port, proxy_headers=True, forwarded_allow_ips="*",
                log_level="warning", access_log=False)  # Cloud Run keeps its own request logs
