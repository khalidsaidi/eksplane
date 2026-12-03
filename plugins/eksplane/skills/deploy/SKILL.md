---
name: deploy
description: Apply Eksplane changes and ship an application release - preview with the deploy scripts, apply non-production, hand production to the operator, then run the CodeBuild image build before the release and verify it. Use when someone wants to deploy, apply, release, roll out or update an Eksplane environment or cluster.
---

# Deploy with Eksplane

All changes go through the scripts in `aws/terraform/`. Without `--execute` they only print the commands they would run.

## Infrastructure changes

1. **Check** every configured file: run `check_tfvars` with the file's component, its content and its `-backend.hcl` content (it checks the state key too), and `bash aws/terraform/validate_terraform.sh` when Terraform is installed. With the `eksplane-local` plugin, `check_repo` checks the whole checkout at once, including links between files. Errors must be zero.
2. **Preview** the exact commands by running the script without `--execute`:
   - `deploy_network.sh --cluster-env <class> --region <region>` (workstation)
   - `deploy_cluster.sh --cluster-env <class> --region <region> [--component <c>]` (bastion)
   - `deploy_environment.sh --cluster-env <class> --region <region> --environments <env> [--component <c>]` (bastion)
3. **Plan and review.** For anything beyond a first install:
   1. In the component directory, run `terraform plan -out=tfplan` with the previewed `-var-file`/`-var` arguments.
   2. Read it with `terraform show -no-color tfplan`, which masks sensitive values. Use the `review-plan` skill, and report every destroy or replacement to the user before going further.
4. **Apply.**
   - **non-prod:** once the user approves, run the script with `--execute`.
   - **prod:** the scripts refuse `--execute` without a terminal, and that's intended. Give the user the exact command to run themselves and stop. Never pipe confirmations or fake a terminal.

## Application release

1. Apply `app_deploy` so both projects use the new `source_version` and `IMAGE_TAG`.
2. Start **only** `<env>-image` with `deploy_environment.sh ... --environments <env> --start-codebuilds`. Wait until CodeBuild reports **SUCCEEDED**. Logs are in `/aws/codebuild/<env>/image`. An image tag existing doesn't prove the build succeeded.
3. Then start **only** `<env>-release` and wait for **SUCCEEDED**. Logs are in `/aws/codebuild/<env>/release`. Starting both at once does not order them.
4. **Verify** from the bastion with Helm and kubectl: the release's status in the environment's namespace, that its deployments, pods and services are up, and the latest log lines of the pods labelled `app.kubernetes.io/instance` with the release name.

   If a release failed, read the release log first. With `HELM_ATOMIC=true`, Helm has already rolled back the chart. Application data changes are not reversed.

To promote a tested release (for example dev → staging), set the target environment's release project to the tested `source_version` and existing `IMAGE_TAG`, apply `app_deploy`, and run only the release. Don't rebuild the image.

Production CodeBuild starts also need the operator at a terminal.
