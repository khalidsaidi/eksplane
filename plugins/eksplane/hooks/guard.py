#!/usr/bin/env python3
"""Eksplane guard: a Claude Code PreToolUse hook.

Inside an Eksplane checkout it stops an agent from changing infrastructure outside the deploy
scripts, from making production changes at all, and from reading private keys and VPN profiles.
Everything else passes through. Reads the hook event as JSON on stdin.
"""

import json
import os
import re
import sys
from pathlib import Path

MARKER = Path("aws/terraform/deploy_environment.sh")
SCRIPTS_HINT = ("Use the deploy scripts in aws/terraform/: run them without --execute to preview, and with "
                "--execute for non-production.")
TF = r"\bterraform(?:\s+-chdir=\S+)*\s+"
RULES = [
    (TF + r"(apply|destroy)\b",
     "Raw terraform apply/destroy bypasses Eksplane's ordering and production confirmations. " + SCRIPTS_HINT),
    (TF + r"state\s+(rm|mv|push|replace-provider)\b",
     "Terraform state surgery can orphan or destroy infrastructure. The operator must do this by hand."),
    (TF + r"state\s+pull\b",
     "terraform state pull prints secret values stored in state. Use the eksplane review tools instead."),
    (TF + r"(import|force-unlock)\b",
     "terraform import and force-unlock change state ownership or locking. The operator must do this by hand."),
    (TF + r"init\b[^;&|]*-(migrate-state|force-copy)\b",
     "Migrating Terraform state moves every resource's record. The operator must do this by hand."),
    (TF + r"workspace\s+delete\b",
     "Deleting a Terraform workspace discards its state. The operator must do this by hand."),
    (r"deploy_(network|cluster|environment)\.sh\b(?=[^;&|]*--cluster-env[= ]+['\"]?prod\b)"
     r"(?=[^;&|]*--(execute|start-codebuilds)\b)",
     "Production changes are made by the operator at a terminal. Show the user the command to run themselves."),
    (r"\b(script|unbuffer|expect|socat|ptyexec)\b[^;&|]*deploy_(network|cluster|environment)\.sh",
     "Don't wrap the deploy scripts in a pseudo-terminal: their production confirmations are for a person."),
    (r"\bsecret_creator\.sh\b",
     "secret_creator.sh creates or overwrites a Secrets Manager secret. The operator must run it."),
    (r"\bartifacts\.sh\s+(delete|status)\b",
     "Deleting or changing CodeArtifact package versions affects every consumer. The operator must run it."),
    (r"\bcreate_vpn_certificat\.sh\b",
     "Generating and importing VPN certificates changes operator access. The operator must run it."),
]
SECRET_FILE = re.compile(r"(\.pem|\.key|\.ovpn|\.p12|\.pfx|vpn_client_info\.txt)\b")
READERS = re.compile(r"\b(cat|less|more|head|tail|bat|nl|xxd|od|strings|base64|cp|scp|rsync|curl|grep|awk|sed)\b")


def checkout(cwd):
    start = Path(cwd or os.getcwd())
    return next((p for p in [start, *start.parents] if (p / MARKER).is_file()), None)


def decide(event):
    tool, data = event.get("tool_name"), event.get("tool_input") or {}
    if checkout(event.get("cwd")) is None:
        return None
    if tool == "Read":
        path = str(data.get("file_path", ""))
        if SECRET_FILE.search(path):
            return "This file holds private keys or VPN credentials. Ask the operator for what you need."
        return None
    if tool != "Bash":
        return None
    command = str(data.get("command", ""))
    for pattern, reason in RULES:
        if re.search(pattern, command):
            return reason
    for segment in re.split(r"[;&|]+", command):
        if READERS.search(segment) and SECRET_FILE.search(segment):
            return "This file holds private keys or VPN credentials. Ask the operator for what you need."
    return None


def main():
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    reason = decide(event)
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": "Eksplane guard: " + reason}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
