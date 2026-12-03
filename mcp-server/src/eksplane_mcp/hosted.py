"""Hosted mode: stateless streamable HTTP at /mcp, plus a health check."""

from starlette.responses import JSONResponse

from . import core


def app(server):
    @server.custom_route("/health", methods=["GET"])
    async def health(request):
        return JSONResponse({"ok": True, "version": core.contracts()["version"]})

    return server.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0",
                                      max_request_body_size=core.MAX_INPUT_BYTES + 512 * 1024)


def serve(server, port):
    import uvicorn

    uvicorn.run(app(server), host="0.0.0.0", port=port, proxy_headers=True, forwarded_allow_ips="*")
