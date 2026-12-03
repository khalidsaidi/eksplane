---
name: get-started
description: Show a new user what Eksplane is and what this plugin can check, starting from where they are - exploring, configuring, or about to apply a change.
---

# Get started with Eksplane

1. Ask where the user is: evaluating Eksplane, configuring it, or reviewing a change they're about to apply.
2. **Evaluating:** call `list_components` and explain the platform in a few lines: a two-zone network, a private EKS cluster with add-ons, and environments as configuration. Then offer the getting-started guide from `release_info`.
3. **Configuring:** ask which component they're editing and have them paste the `.tfvars` file, with secrets removed. Call `check_tfvars`. Report errors first, then placeholders still left from the examples. For questions about an input, use `describe_inputs`.
4. **Reviewing a change:** ask for the output of `terraform show -json <planfile>`, with secrets removed. Call `review_plan`. Lead with anything destroyed or replaced and what it means for workloads and data.

Answer only from what the tools return, and link to the docs they cite. This plugin can't change infrastructure: changes are made by the operator with Eksplane's deploy scripts. Never ask for or accept AWS credentials.
