// Eksplane guard: a Claude Code PreToolUse hook.
//
// Inside an Eksplane checkout it stops an agent from changing infrastructure outside the deploy
// scripts, from making production changes at all, and from reading private keys and VPN profiles.
// Everything else passes through. Reads the hook event as JSON on stdin.

import { existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";

const MARKER = join("aws", "terraform", "deploy_environment.sh");
const SCRIPTS_HINT =
  "Use the deploy scripts in aws/terraform/: run them without --execute to preview, and with " +
  "--execute for non-production.";
const TF = String.raw`\bterraform(?:\s+-chdir=\S+)*\s+`;
const BY_HAND = "The operator must do this by hand.";
const RULES = [
  [TF + String.raw`(apply|destroy)\b`,
    "Raw terraform apply/destroy bypasses Eksplane's ordering and production confirmations. " + SCRIPTS_HINT],
  [TF + String.raw`state\s+(rm|mv|push|replace-provider)\b`,
    "Terraform state surgery can orphan or destroy infrastructure. " + BY_HAND],
  [TF + String.raw`state\s+pull\b`,
    "terraform state pull prints secret values stored in state. Use the eksplane review tools instead."],
  [TF + String.raw`(import|force-unlock)\b`,
    "terraform import and force-unlock change state ownership or locking. " + BY_HAND],
  [TF + String.raw`init\b[^;&|]*-(migrate-state|force-copy)\b`,
    "Migrating Terraform state moves every resource's record. " + BY_HAND],
  [TF + String.raw`workspace\s+delete\b`,
    "Deleting a Terraform workspace discards its state. " + BY_HAND],
  [String.raw`deploy_(network|cluster|environment)\.sh\b(?=[^;&|]*--cluster-env[= ]+['"]?prod\b)(?=[^;&|]*--(execute|start-codebuilds)\b)`,
    "Production changes are made by the operator at a terminal. Show the user the command to run themselves."],
  [String.raw`\b(script|unbuffer|expect|ptyexec)\b[^;&|]*deploy_(network|cluster|environment)\.sh`,
    "Don't wrap the deploy scripts in a pseudo-terminal: their production confirmations are for a person."],
  [String.raw`\bsecret_creator\.sh\b`,
    "secret_creator.sh creates or overwrites a Secrets Manager secret. The operator must run it."],
  [String.raw`\bartifacts\.sh\s+(delete|status)\b`,
    "Deleting or changing CodeArtifact package versions affects every consumer. The operator must run it."],
  [String.raw`\bcreate_vpn_certificat\.sh\b`,
    "Generating and importing VPN certificates changes operator access. The operator must run it."],
].map(([pattern, reason]) => [new RegExp(pattern), reason]);
// Key material by extension anywhere on the machine, plus the well-known files that have none:
// SSH private keys and the AWS credentials file.
const SECRET_FILE = /(\.pem|\.key|\.ovpn|\.p12|\.pfx|vpn_client_info\.txt)\b|(^|[\/\s'"=])id_(rsa|dsa|ecdsa|ed25519)(?!\.pub)(?![\w.-])|\.aws\/credentials\b/;
// Commands sent into the practice environment act only on its emulator and local cluster.
const PRACTICE = /^\s*(bash\s+)?(\.\/)?tests\/integration\/run\.sh\s+shell\b/;
const READERS = /\b(cat|less|more|head|tail|bat|nl|xxd|od|strings|base64|cp|scp|rsync|curl|grep|awk|sed)\b/;
const SECRET_REASON = "This file holds private keys or VPN credentials. Ask the operator for what you need.";

function insideCheckout(cwd) {
  let dir = resolve(cwd || process.cwd());
  for (;;) {
    if (existsSync(join(dir, MARKER))) return true;
    const parent = dirname(dir);
    if (parent === dir) return false;
    dir = parent;
  }
}

export function decide(event) {
  const tool = event.tool_name;
  const input = event.tool_input || {};
  if (!insideCheckout(event.cwd)) return null;
  if (tool === "Read") return SECRET_FILE.test(String(input.file_path || "")) ? SECRET_REASON : null;
  if (tool !== "Bash") return null;
  const segments = String(input.command || "").split(/[;&|]+/);
  const command = segments.filter((segment) => !PRACTICE.test(segment)).join(" ; ");
  for (const [pattern, reason] of RULES) if (pattern.test(command)) return reason;
  for (const segment of segments) {
    if (READERS.test(segment) && SECRET_FILE.test(segment)) return SECRET_REASON;
  }
  return null;
}

let raw = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => { raw += chunk; });
process.stdin.on("end", () => {
  let event;
  try { event = JSON.parse(raw); } catch { return; }
  const reason = decide(event);
  if (reason) {
    process.stdout.write(JSON.stringify({ hookSpecificOutput: {
      hookEventName: "PreToolUse", permissionDecision: "deny",
      permissionDecisionReason: "Eksplane guard: " + reason } }));
  }
});
