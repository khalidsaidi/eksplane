---
name: add-environment
description: Add an Eksplane environment (dev, staging, demo, test, sandbox, prod or <name>-recovery) to an existing cluster - copy and fill its configuration, give it its own state keys, check and preview it. Use when someone wants a new environment, namespace or region for Eksplane.
---

# Add an Eksplane environment

An environment is configuration, not code: a namespace plus resources in an existing regional cluster of the same class (`non-prod` or `prod`). See "Add another environment" in `docs/getting-started.md` and the environment hierarchy in `README.md`.

1. **Pick the target.** The cluster class must already be provisioned in the region. The environment name becomes a Kubernetes namespace: lowercase letters, digits and hyphens, at most 63 characters. Use the standard names (`sandbox`, `dev`, `test`, `staging`, `prod`, `demo`, `<environment>-recovery`) unless the user has a reason not to.
2. **Pick the components.** `app_deploy` is the one every environment needs. Add `aws_deploy` (Redis), `eventbridge` and `storage` (volume claims) only if the application uses them.
3. **Copy the configuration.** For each component, create `aws/terraform/environments/<component>/config/<class>/<env>/<region>/` and add `<class>-<env>-<region>.tfvars` and `<class>-<env>-<region>-backend.hcl`. Base them on an existing environment's `.example` pair in that class and region.
4. **Fill in the values.**
   - Set `environment = "<env>"`.
   - Use the same `state_bucket`, `state_region`, `state_key_prefix` and `project_name` as the cluster.
   - Give each backend its own key: `<state_key_prefix>environments/<component>/<class>/<env>/terraform.tfstate`. A copied key that still names another environment would share and overwrite that environment's state. `check_tfvars` with the backend content catches this.
5. **Check** every configured file: run `check_tfvars` with the file's component, its content and its `-backend.hcl` content (it checks the state key too), and `bash aws/terraform/validate_terraform.sh` when Terraform is installed. With the `eksplane-local` plugin, `check_repo` checks the whole checkout at once, including links between files. Errors must be zero. Then dry-run:

   ```bash
   bash aws/terraform/deploy_environment.sh --cluster-env <class> --region <region> --environments <env> --dry-run
   ```

6. **Apply.**
   - Non-production: preview first (without `--execute`). You may run `--execute` once the user approves the plan.
   - Production: give the operator the command to run themselves at a terminal.

For the application's build and release projects, use the `onboard-app` skill.
