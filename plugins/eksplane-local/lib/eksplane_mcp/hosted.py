"""Hosted mode: stateless streamable HTTP at /mcp, a health check and a per-client rate limit."""

import json
import os
import re
import sys
import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from . import analytics, core

RATE_LIMIT = int(os.environ.get("EKSPLANE_RATE_LIMIT", "120"))  # requests per client per minute
WINDOW = 60.0


class RateLimit(BaseHTTPMiddleware):
    def __init__(self, app, limit=RATE_LIMIT):
        super().__init__(app)
        self.limit, self.hits = limit, defaultdict(deque)

    async def dispatch(self, request, call_next):
        if request.url.path.startswith("/mcp") and self.limit > 0:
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


def usage_events(body):
    """(method, tool) for each JSON-RPC initialize or tools/call in a request body; arguments are never read."""
    out = []
    for message in rpc_messages(body):
        if message.get("method") not in ("initialize", "tools/call"):
            continue
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        tool = params.get("name") if message["method"] == "tools/call" else None
        out.append((message["method"], tool if isinstance(tool, str) and len(tool) <= 64 else None))
    return out


def _tool_name(message):
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    tool = params.get("name")
    return tool if isinstance(tool, str) and re.fullmatch(r"[a-z_]{1,64}", tool) else None


HEADER_NAMES_UNTIL = os.environ.get("EKSPLANE_HEADER_NAMES_UNTIL", "2026-12-14")


class Usage:
    """Per request: one stdout line per initialize or tool call (method, tool, client product), one mcp_outcome line
    per tool call with a coarse outcome computed from the result, and, when PostHog is configured, one event per
    JSON-RPC message. No IP, no inputs."""

    def __init__(self, app, stream=None, posthog=None, today=None):
        self.app, self.stream, self.posthog = app, stream, posthog
        self.today = today or (lambda: time.strftime("%Y-%m-%d", time.gmtime()))

    def _print(self, record):
        print(json.dumps({"severity": "INFO", **record}), file=self.stream or sys.stdout, flush=True)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "POST" or not scope["path"].startswith("/mcp"):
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
        for method, tool in usage_events(body):
            self._print({"message": "mcp_usage", "method": method, "tool": tool, "client": client})
        # Every message's method name at arrival, so a request that never completes can still be identified.
        # Names only, and only well-formed ones; never parameters.
        arrived = [m.get("method") if isinstance(m.get("method"), str) else "(response)" for m in rpc_messages(body)]
        self._print({"message": "mcp_arrived", "client": client,
                     "methods": [m if re.fullmatch(r"[A-Za-z0-9_/.-]{1,64}", m) or m == "(response)" else "(other)" for m in arrived][:20]})
        kind = analytics.traffic_class(client)
        if kind == "assistant" and self.today() <= HEADER_NAMES_UNTIL:  # temporary: header names, never values
            self._print({"message": "mcp_header_names", "client": client,
                         "names": sorted({k.decode("latin-1").lower() for k in headers})})

        async def replay():
            return messages.pop(0) if messages else await receive()

        requests = rpc_messages(body)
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
                await self._send_events(requests, response, client, kind, headers)
                while held:
                    await send(held.pop(0))
                return
            await send(message)

        try:
            await self.app(scope, replay, capture)
        finally:
            while held:  # never swallow a response if anything above failed
                await send(held.pop(0))

    async def _send_events(self, requests, response, client, kind, headers):
        """One mcp_outcome log line per tool call (same coarse, input-free outcome) and, if configured, PostHog."""
        replies = {m.get("id"): m for m in rpc_messages(response) if "id" in m}
        proto = headers.get(b"mcp-protocol-version", b"").decode("latin-1")[:20] or None
        for request in requests:
            method = request.get("method")
            if not isinstance(method, str) or len(method) > 64:
                continue
            props = {"method": method, "client": client, "class": kind, "proto": proto}
            event = "mcp_request"
            if method == "tools/call":
                event, tool = "mcp_tool_call", _tool_name(request)
                props["tool"] = tool
                props.update(analytics.outcome(tool, replies.get(request.get("id"))))
                self._print({"message": "mcp_outcome", **{k: v for k, v in props.items() if k != "proto"}})
            if self.posthog:
                await self.posthog.capture(event, props)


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
