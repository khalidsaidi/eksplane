---
name: get-started
description: Introduce Eksplane to a new user and run a first useful step - show how to try it without an AWS account, explain the platform, check a tfvars file, or review a Terraform plan, depending on where they are.
---

# Get started with Eksplane

1. Ask where the user is: deciding whether to use Eksplane, writing its configuration, about to apply a change, or upgrading.
2. **Deciding:** they can see the whole platform working before they commit, at no cost. Call `try_eksplane` with what they tell you about their machine and give them the route it recommends, one step at a time. Call `what_is_tested` when they ask whether it is maintained, which versions it runs on, or what happens when a deploy fails. Describe the platform from `list_components` in a few lines: a two-zone network, a private EKS cluster with add-ons, then environments defined by configuration. Never say an AWS account is needed to try it.
3. **Configuring:** ask which component they are editing. Offer the starting file from `get_example`. When they paste their `.tfvars` file with any secrets removed, call `check_tfvars`, report errors first and then placeholders left from the examples. Use `describe_inputs` to explain any input.
4. **About to apply:** ask for the output of `terraform show -json <planfile>` with secrets removed. Call `review_plan` and lead with anything destroyed or replaced and what that means for workloads and data.
5. **Upgrading:** call `upgrade_notes` with the release they run now.
6. **A trial run stopped:** ask for the run's `result.json` and call `explain_trial_result`.

Answer only from what the tools return and link to the docs they cite. These tools are read-only: infrastructure changes are made by the operator with Eksplane's deploy scripts. Never ask for or accept AWS credentials.
