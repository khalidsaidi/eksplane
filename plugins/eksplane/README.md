# Eksplane plugin

Eksplane is an open-source, opinionated AWS/EKS application platform: Terraform roots, deploy scripts and CodeBuild/Helm delivery recipes that operators run in their own AWS accounts. This plugin helps an agent work with it.

## What it adds

- **Skills:** `setup` (install the platform), `add-environment`, `onboard-app` (Dockerfile, chart values, ECR and CodeBuild projects), `deploy` (preview, apply non-production, release) and `review-plan` (explain destroys and replacements before an apply).
- **The Eksplane MCP server** at `https://eksplane.xyz/mcp`: read-only tools that search the docs, describe component inputs, check tfvars and Helm values against Eksplane's contract, and review Terraform plans. It never applies changes, calls AWS or reads Terraform state, and pasted content is not stored.

## Use

Install it, open your Eksplane checkout, and ask things like "add a staging environment" or "is this plan safe to apply?". No account or sign-in is needed. Production changes stay with the operator at a terminal: the deploy scripts refuse production `--execute` runs from an agent.

For tools that read your checkout directly and a guard hook, install the optional `eksplane-local` plugin from the same marketplace.

## Links

- Website and docs: https://eksplane.xyz
- Source: https://github.com/khalidsaidi/eksplane
- Support: https://github.com/khalidsaidi/eksplane/issues
- Privacy policy: https://eksplane.xyz/privacy/
- License: Apache-2.0
