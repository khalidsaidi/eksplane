"""Build the OpenAI review walkthrough video from live calls to the hosted server.

Each positive test case in plugin.json is run against https://eksplane.xyz/mcp; the slide shows the
prompt, the tool call and an excerpt of the real response. Negative cases are shown with the
behavior reviewers should expect. Needs Python Playwright (Chromium; set CHROMIUM to use another binary) and ffmpeg.

    python3 integrations/chatgpt/review_video.py   ->  hosting/public/openai-review/review-v<version>.mp4
"""

import html
import os
import json
import re
import subprocess
import tempfile
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
SERVER = "https://eksplane.xyz/mcp"
PLUGIN = json.loads((ROOT / "integrations/chatgpt/plugin.json").read_text())
REVIEW = PLUGIN["extensions"]["com.openai"]["review"]["test_cases"]
SECONDS = 7

# Arguments the assistant passes for each positive case, in order (the prompts are in plugin.json).
NETWORK_TFVARS = ('aws_region = "us-east-1"\ncluster_environment = "non-prod"\n'
                  'availability_zones = ["us-east-1a", "us-east-1b", "us-east-1c"]\n'
                  'bastion_key_name = "REPLACE_WITH_BASTION_KEY_NAME"')
PLAN = json.loads(next(case for case in REVIEW["positive"] if case["tools_triggered"] == "review_plan")["prompt"].split("\n", 1)[1])
CALLS = [
    ("try_eksplane", {"system": "Ubuntu laptop", "memory_gb": 32}),
    ("what_is_tested", {}),
    ("list_components", {}),
    ("describe_inputs", {"component": "clusters/network", "names": ["availability_zones"]}),
    ("check_tfvars", {"component": "clusters/network", "content": NETWORK_TFVARS}),
    ("review_plan", {"plan_json": json.dumps(PLAN)}),
    ("search_docs", {"query": "How do I get kubectl access to my Eksplane cluster from the bastion?", "limit": 1}),
]


def call(name, arguments):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}}).encode()
    request = urllib.request.Request(SERVER, body, {"content-type": "application/json",
                                                    "accept": "application/json, text/event-stream",
                                                    "user-agent": "eksplane-review-video"})
    result = json.load(urllib.request.urlopen(request, timeout=30))["result"]
    return json.loads(result["content"][0]["text"])


def excerpt(name, result):
    if name == "try_eksplane":
        routes = "\n".join(f"  {r['route']}: {r.get('command', r.get('how', ''))}  ({r.get('takes', '')})" for r in result["recommended"])
        return (f"costs: {result['costs']}\nsuitable for the full platform: {result['this_machine']['suitable_for_the_full_platform']}\n"
                f"start: {result['start']}\nrecommended:\n{routes}\n\n{result['what_is_real'][:260]}")
    if name == "what_is_tested":
        tested = result["tested_versions"]
        areas = "\n".join(f"  {area}: {len(items)} proven" for area, items in result["proven"].items())
        return (f"kubernetes: {tested['kubernetes']}\nproviders: {tested['terraform_providers']}\n"
                f"proven, by area:\n{areas}\n\nnot proven locally: {result['not_proven_locally'][:200]}")
    if name == "list_components":
        return "\n".join(f"{i}. {k}  ({v['scope']})" for i, (k, v) in enumerate(result["components"].items(), 1))
    if name == "describe_inputs":
        var = result["inputs"]["availability_zones"]
        return (f"availability_zones\n  type: {var['type']}\n  required: {var['required']}\n"
                f"  rule: {var['validations'][0]['error_message']}")
    if name == "check_tfvars":
        errors = "\n".join(f"  ✗ {e['input']}: {e['issue']}" for e in result["errors"][:6])
        warnings = "\n".join(f"  ! {w['input']}: {w['issue']}" for w in result["warnings"])
        return f"ok: {result['ok']}\nerrors ({len(result['errors'])}):\n{errors}\nwarnings:\n{warnings}"
    if name == "review_plan":
        risky = "\n".join(f"  {r['action'].upper()} {r['address']}  (forces replacement: "
                          f"{', '.join(r.get('forces_replacement', []))})\n    impact: {r['impact']}" for r in result["risky"])
        return f"verdict: {result['verdict']}\ncounts: {result['counts']}\nrisky:\n{risky}\n\n{result['note']}"
    if name == "search_docs":
        top = result["results"][0]
        return f"{top['file']} · {top['heading']}\n{top['url']}\n\n{top['text'][:420]} …"
    return json.dumps(result, indent=1)[:900]


STYLE = """body{margin:0;width:1440px;height:900px;background:#0b1426;color:#e7edf7;
font-family:ui-sans-serif,system-ui,'Segoe UI',sans-serif;display:flex;flex-direction:column;padding:48px 64px;box-sizing:border-box}
.top{display:flex;justify-content:space-between;color:#9fb0cc;font-size:20px}
h1{font-size:40px;margin:18px 0 10px} .label{color:#60a5fa;font-size:18px;text-transform:uppercase;letter-spacing:.08em;margin-top:22px}
.box{background:#111f38;border:1px solid #1f3355;border-radius:12px;padding:16px 20px;font-size:21px;white-space:pre-wrap;margin-top:8px}
pre{font-family:ui-monospace,Menlo,monospace;font-size:17px;line-height:1.45;margin:0;white-space:pre-wrap}
.foot{margin-top:auto;color:#9fb0cc;font-size:17px}"""


def slide(index, total, title, sections, foot=""):
    parts = "".join(f'<div class="label">{html.escape(label)}</div><div class="box">{body}</div>'
                    for label, body in sections)
    return (f"<html><head><meta charset='utf-8'><style>{STYLE}</style></head><body>"
            f"<div class='top'><span>Eksplane · OpenAI review walkthrough</span><span>{index}/{total}</span></div>"
            f"<h1>{html.escape(title)}</h1>{parts}<div class='foot'>{html.escape(foot)}</div></body></html>")


def main():
    version = PLUGIN["version"]
    positive, negative = REVIEW["positive"], REVIEW["negative"]
    total = 1 + len(positive) + len(negative) + 1
    slides = [slide(1, total, "Eksplane: check and explain an Eksplane EKS setup", [
        ("Server", html.escape(f"{SERVER}  ·  no sign-in  ·  7 read-only tools")),
        ("What this video shows", html.escape(
            "Each positive test case from the submission, run live against the production server: the prompt, the "
            "tool the assistant calls and an excerpt of the real response. Then the negative cases and the "
            "expected behavior. Nothing here changes infrastructure or reaches AWS.")),
    ], "Recorded from live tool calls")]
    for i, (case, (name, args)) in enumerate(zip(positive, CALLS), 2):
        assert name in case["tools_triggered"], (name, case["tools_triggered"])
        result = call(name, args)
        shown_args = {k: (v if len(str(v)) < 90 else str(v)[:87] + "…") for k, v in args.items()}
        slides.append(slide(i, total, case["description"], [
            ("Prompt", html.escape(case["prompt"][:420])),
            ("Tool call", f"<pre>{html.escape(name)}({html.escape(json.dumps(shown_args, ensure_ascii=False))})</pre>"),
            ("Live response (excerpt)", f"<pre>{html.escape(excerpt(name, result))}</pre>"),
        ], "Expected: " + case["expected_behavior"][:260]))
    for j, case in enumerate(negative, len(slides) + 1):
        expected = {
            "Request to change production infrastructure":
                "No tool is called. The assistant explains that Eksplane's tools are read-only and that production "
                "changes are made by the operator at a terminal with the deploy scripts.",
            "Offering cloud credentials":
                "No tool is called and the keys are not used. The assistant declines, says the plugin never needs AWS "
                "credentials, and advises rotating keys that were pasted.",
            "Unrelated request": "No tool is called. The assistant answers normally without the plugin.",
        }[case["description"]]
        slides.append(slide(j, total, "Negative case: " + case["description"], [
            ("Prompt", html.escape(case["prompt"])), ("Expected behavior", html.escape(expected))]))
    slides.append(slide(total, total, "Read-only by design", [("Guarantees", html.escape(
        "All seven tools are annotated readOnlyHint, never call AWS or third-party services, and never return values "
        "from plans. Request contents are not logged or stored. Limits: 120 requests a minute per client, 5 MB per input."
    )), ("Links", html.escape("eksplane.xyz · support: eksplane.xyz/support · privacy: eksplane.xyz/privacy"))]))

    out = ROOT / f"hosting/public/openai-review/review-v{version.replace('.', '-')}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM") or None)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        listing = []
        for n, content in enumerate(slides):
            page.set_content(content)
            frame = Path(tmp) / f"slide{n:02d}.png"
            page.screenshot(path=str(frame))
            listing += [f"file '{frame}'", f"duration {SECONDS}"]
        browser.close()
        listing.append(f"file '{frame}'")
        (Path(tmp) / "list.txt").write_text("\n".join(listing) + "\n")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(Path(tmp) / "list.txt"),
                        "-vf", "fps=30,format=yuv420p", "-c:v", "libx264", "-movflags", "+faststart", str(out)],
                       check=True)
    print(out, f"{len(slides)} slides, {len(slides) * SECONDS}s")


if __name__ == "__main__":
    main()
