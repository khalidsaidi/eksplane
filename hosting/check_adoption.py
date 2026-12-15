"""Send explicitly excluded, non-sensitive release probes through distribution URLs."""
import json
from pathlib import Path
import re
from urllib.parse import urlparse, parse_qs

import httpx

ROOT = Path(__file__).resolve().parents[1]


def urls():
    for name, path in (("claude-plugin", "plugins/eksplane/.mcp.json"),
                       ("codex-plugin", "plugins/eksplane/codex.mcp.json"),
                       ("openai-plugin", "integrations/chatgpt/mcp.json")):
        yield name, json.loads((ROOT / path).read_text())["mcpServers"]["eksplane"]["url"]
    metadata = httpx.get("https://registry.modelcontextprotocol.io/v0/servers?search=xyz.eksplane",
                         timeout=20).raise_for_status().json()
    entry, = [row["server"] for row in metadata["servers"]
              if row["server"]["name"] == "xyz.eksplane/eksplane"
              and row["_meta"]["io.modelcontextprotocol.registry/official"]["isLatest"]]
    yield "registry", entry["remotes"][0]["url"]
    for name, content in (("site", httpx.get("https://eksplane.xyz/", timeout=20).raise_for_status().text),
                          ("guide", (ROOT / "mcp-server/README.md").read_text())):
        yield name, re.search(r"https://eksplane\.xyz/mcp\?via=[a-z-]+", content)[0]
    yield "direct", "https://eksplane.xyz/mcp?via=direct"
    yield "unknown", "https://eksplane.xyz/mcp"


def main():
    expected = json.loads((ROOT / "server.json").read_text())["version"]
    headers = {"X-Eksplane-Purpose": "test", "Accept": "application/json, text/event-stream",
               "User-Agent": "eksplane-channel-test/1"}
    with httpx.Client(timeout=25, headers=headers) as client:
        for channel, url in urls():
            parsed = urlparse(url)
            if (parsed.scheme, parsed.netloc, parsed.path) != ("https", "eksplane.xyz", "/mcp"):
                raise ValueError("Unexpected destination")
            if parse_qs(parsed.query).get("via", ["unknown"]) != [channel]:
                raise ValueError("Unexpected source for " + channel)
            def rpc(method, params, index):
                reply = client.post(url, json={"jsonrpc":"2.0", "method":method, "params":params, "id":index})
                return reply.raise_for_status().json()["result"]
            init = rpc("initialize", {"protocolVersion":"2025-06-18", "capabilities":{},
                                      "clientInfo":{"name":"eksplane-channel-test","version":"1"}}, 1)
            listed = rpc("tools/list", {}, 2)
            called = rpc("tools/call", {"name":"release_info","arguments":{}}, 3)
            if init["serverInfo"]["version"] != expected or called.get("isError") or not any(
                    tool["name"] == "release_info" for tool in listed["tools"]):
                raise RuntimeError(channel + " failed")
            print(channel, expected, len(listed["tools"]), "tools", flush=True)
    print("Verify marked test rows in both private report sources after ingestion.")


if __name__ == "__main__":
    main()
