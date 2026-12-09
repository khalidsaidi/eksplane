#!/usr/bin/env python3
"""Set the Eksplane release version everywhere it is pinned, then rebuild the bundled data.

    hosting/set_version.py 0.4.0          # write
    hosting/set_version.py --check        # fail if any pin disagrees with mcp-server/pyproject.toml

The MCP server's version is the source of truth. Every other place that names a
release (plugin manifests, the registry entry, the guide's clone command, the
Codex server pin) must say the same thing, or users are sent to a release that
does not match what they are reading.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JSON_PINS = ["server.json", "integrations/chatgpt/plugin.json",
             "plugins/eksplane/.claude-plugin/plugin.json", "plugins/eksplane/.codex-plugin/plugin.json",
             "plugins/eksplane-local/.claude-plugin/plugin.json", "plugins/eksplane-local/.codex-plugin/plugin.json"]
TOML_PINS = ["mcp-server/pyproject.toml", "plugins/eksplane-local/pyproject.toml"]
# (file, pattern with one group around the version)
TEXT_PINS = [("docs/getting-started.md", r"git clone --branch v(\d+\.\d+\.\d+) "),
             ("docs/getting-started.md", r"clone the same `v(\d+\.\d+\.\d+)` checkout"),
             ("plugins/eksplane-local/codex.mcp.json", r"eksplane@v(\d+\.\d+\.\d+)#subdirectory=mcp-server"),
             ("plugins/eksplane-local/uv.lock", r'name = "eksplane-local"\nversion = "(\d+\.\d+\.\d+)"')]


def pins():
    """Every pinned version as (where, value)."""
    found = []
    for path in JSON_PINS:
        found.append((path, json.loads((ROOT / path).read_text())["version"]))
    for path in TOML_PINS:
        found.append((path, re.search(r'^version = "([^"]+)"', (ROOT / path).read_text(), re.M)[1]))
    for path, pattern in TEXT_PINS:
        matches = re.findall(pattern, (ROOT / path).read_text())
        if not matches:
            raise SystemExit(f"{path}: expected a version pin matching {pattern!r}")
        found += [(f"{path} ({pattern})", value) for value in matches]
    return found


def check():
    version = re.search(r'^version = "([^"]+)"', (ROOT / "mcp-server/pyproject.toml").read_text(), re.M)[1]
    stale = [f"{where}: {value}" for where, value in pins() if value != version]
    if stale:
        raise SystemExit(f"These pins disagree with release {version}:\n  " + "\n  ".join(stale))
    return version


def write(version):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit("Use a version such as 0.4.0")
    for path in JSON_PINS:
        file = ROOT / path
        text, count = re.subn(r'("version":\s*")[^"]+(")', rf"\g<1>{version}\g<2>", file.read_text(), count=1)
        assert count == 1, path
        file.write_text(text)
    for path in TOML_PINS:
        file = ROOT / path
        text, count = re.subn(r'(?m)^(version = ")[^"]+(")', rf"\g<1>{version}\g<2>", file.read_text(), count=1)
        assert count == 1, path
        file.write_text(text)
    for path, pattern in TEXT_PINS:
        file = ROOT / path
        text = file.read_text()
        for match in reversed(list(re.finditer(pattern, text))):
            text = text[:match.start(1)] + version + text[match.end(1):]
        file.write_text(text)
    subprocess.run([sys.executable, str(ROOT / "mcp-server/scripts/build_data.py")], check=True)
    print(f"Set {len(pins())} pins to {check()} and rebuilt the bundled data.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(f"All {len(pins())} pins agree on {check()}.") if sys.argv[1] == "--check" else write(sys.argv[1])
