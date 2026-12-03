---
name: get-started
description: Introduce Eksplane to a new user and run a first useful check - explain the platform, check a tfvars file, or review a Terraform plan, depending on where they are.
---

# Get started with Eksplane

1. Ask where the user is: evaluating Eksplane, writing its configuration, or about to apply a change.
2. **Evaluating:** call `list_components` and describe the platform in a few lines: a two-zone network, a private EKS cluster with add-ons, then environments defined by configuration. Offer the getting-started guide link from `release_info`.
3. **Configuring:** ask which component they are editing and to paste its `.tfvars` file with any secrets removed. Call `check_tfvars`, report errors first and then placeholders left from the examples. Use `describe_inputs` to explain any input.
4. **About to apply:** ask for the output of `terraform show -json <planfile>` with secrets removed. Call `review_plan` and lead with anything destroyed or replaced and what that means for workloads and data.

Answer only from what the tools return and link to the docs they cite. These tools are read-only: infrastructure changes are made by the operator with Eksplane's deploy scripts. Never ask for or accept AWS credentials.
