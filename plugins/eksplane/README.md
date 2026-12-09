# Eksplane plugin

Eksplane is an open-source, opinionated AWS/EKS application platform: Terraform roots, deploy scripts and CodeBuild/Helm delivery recipes that operators run in their own AWS accounts. This plugin helps an agent work with it.

## What it adds

- **Skills:** `try-it` (run the whole platform and a sample shop without an AWS account, then practise on it and release your own application), `setup` (install the platform on AWS), `add-environment`, `onboard-app` (Dockerfile, chart values, ECR and CodeBuild projects), `deploy` (preview, apply non-production, release) and `review-plan` (explain destroys and replacements before you apply).
- **The hosted Eksplane MCP server** (eksplane.xyz): read-only tools that say how to try Eksplane on your machine and what is tested and proven, search the docs, describe component inputs, give example configuration, check tfvars and Helm values against Eksplane's contract, review Terraform plans, explain a trial run's result and give upgrade notes. It never applies changes, calls AWS or reads state.

## Use

Install it, clone Eksplane, and ask things like "can I try this without an AWS account?", "add a staging environment" or "is this plan safe to apply?". No account or sign-in is needed.

On the practice installation nothing is real, so the agent can run every step itself. On your AWS accounts, production changes stay with the operator at a terminal: the deploy scripts refuse production `--execute` without one.

For tools that read your machine and checkout and a guard hook, install the optional `eksplane-local` plugin from the same marketplace.

## Links

- Documentation: https://github.com/khalidsaidi/eksplane/blob/main/docs/getting-started.md
- Website: https://eksplane.xyz
- Source: https://github.com/khalidsaidi/eksplane
- Support: https://github.com/khalidsaidi/eksplane/issues
- Privacy policy: https://eksplane.xyz/privacy/
- Terms of service: https://eksplane.xyz/terms/
- License: Apache-2.0
