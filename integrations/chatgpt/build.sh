#!/usr/bin/env bash
# Builds the ChatGPT plugin ZIP for the OpenAI plugin submission portal.
# Output: integrations/chatgpt/dist/eksplane-chatgpt-<version>.zip
set -euo pipefail
cd "$(dirname "$0")"
version=$(python3 -c "import json;print(json.load(open('plugin.json'))['version'])")
rm -rf dist build && mkdir -p dist build/assets
cp plugin.json mcp.json build/
cp -r skills build/
cp -r ../../plugins/eksplane/skills/. build/skills/
cp ../../plugins/eksplane/.claude-plugin/icon.png build/assets/icon.png
cp ../../plugins/eksplane/.claude-plugin/icon.png build/assets/logo.png
python3 -c "import json;[json.load(open(f)) for f in ['build/plugin.json','build/mcp.json']];print('json ok')"
(cd build && zip -qr "../dist/eksplane-chatgpt-${version}.zip" .)
rm -rf build
unzip -l "dist/eksplane-chatgpt-${version}.zip"
