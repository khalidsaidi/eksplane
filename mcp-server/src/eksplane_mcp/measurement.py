"""Bounded product measurements. Event IDs join two copies of one event only."""
from urllib.parse import parse_qs
from uuid import uuid4

CHANNELS = {"claude-plugin", "codex-plugin", "openai-plugin", "registry", "direct", "site", "guide"}
PURPOSES = {"owner", "test", "ci", "deployment", "review", "monitor", "development"}
CLIENTS = ("claude-code", "Claude-User", "Claude", "openai-mcp", "ChatGPT", "codex",
           "codex-mcp-client", "Cursor", "vscode", "visual-studio-code", "windsurf", "gemini", "mcp-remote")
TOOLS = {"try_eksplane", "list_components", "describe_inputs", "check_tfvars", "check_chart_values",
         "review_plan", "search_docs", "release_info", "get_example", "upgrade_notes", "explain_trial_result",
         "what_is_tested"}
METHODS = {"initialize", "notifications/initialized", "tools/list", "tools/call", "prompts/list", "prompts/get",
           "resources/list", "resources/templates/list", "resources/read", "ping", "notifications/cancelled"}
PAGES = {"home", "support", "try", "proof", "privacy", "terms", "other"}
REFERRERS = {"github", "claude", "openai", "search", "other", "unknown", "site"}
ACTIONS = {"view", "copy_claude_plugin", "copy_codex_plugin", "copy_local_plugin", "copy_direct",
           "copy_practice", "copy_example", "open_repo", "open_docs", "open_releases", "open_setup",
           "open_trial", "open_proof", "open_support", "copy_onboarding"}


def context(scope, headers, product, category):
    query = parse_qs(scope.get("query_string", b"").decode("latin1"))
    markers = query.get("via", [])
    channel = markers[0] if len(markers) == 1 and markers[0] in CHANNELS else "unknown"
    tags = query.get("purpose", []) + [headers.get(b"x-eksplane-purpose", b"").decode("latin1")]
    purpose = next((tag for tag in tags if tag in PURPOSES), None)
    name = product.lower()
    if name.startswith("eksplane-"):
        purpose = purpose or ("review" if "review" in name else "test")
    if name.startswith("googlestackdrivermonitoring"):
        purpose = "monitor"
    if any(word in name for word in ("harness", "kitscout", "grid-station", "audit", "census", "eval")):
        purpose = purpose or "review"
    client = next((c for c in CLIENTS if c.lower() == name), "unknown")
    if category == "assistant" and client == "unknown":
        category = "other"
    if purpose:
        category = "internal" if purpose not in {"monitor", "review"} else purpose
    return {"client": client, "class": category, "channel": channel,
            "purpose": purpose or "unmarked", "schema": 2}


def event(message, common):
    method = message.get("method")
    props = dict(common, event_id=str(uuid4()), method=method if isinstance(method, str) and method in METHODS else "other")
    if method == "tools/call":
        params = message.get("params")
        tool = params.get("name") if isinstance(params, dict) else None
        props["tool"] = tool if isinstance(tool, str) and tool in TOOLS else "unknown"
    return props


def outcome_kind(props):
    if props.get("parse_error"):
        return "parse_error"
    if props.get("error_class"):
        return "error"
    if props.get("hit") == "none":
        return "no_result"
    if props.get("errored"):
        return "plan_error"
    if props.get("ok") is False:
        return "findings"
    if props.get("ok") is True:
        return "success"
    return "unknown"
