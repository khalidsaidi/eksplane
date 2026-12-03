"""Hosted mode: stateless streamable HTTP at /mcp, a health check and a per-client rate limit."""

import os
import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from . import core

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


def app(server, limit=RATE_LIMIT):
    @server.custom_route("/health", methods=["GET"])
    async def health(request):
        return JSONResponse({"ok": True, "version": core.contracts()["version"]})

    application = server.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0",
                                             max_request_body_size=core.MAX_INPUT_BYTES + 512 * 1024)
    application.add_middleware(RateLimit, limit=limit)
    return application


def serve(server, port):
    import uvicorn

    uvicorn.run(app(server), host="0.0.0.0", port=port, proxy_headers=True, forwarded_allow_ips="*",
                log_level="warning", access_log=False)  # Cloud Run keeps its own request logs
