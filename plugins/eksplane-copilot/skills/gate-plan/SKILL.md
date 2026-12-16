---
name: gate-plan
description: Classifies an Eksplane Terraform plan as safe, needs review or blocked before anyone applies it, without exposing plan values. Use when anyone is about to run terraform apply or a deploy script with --execute on an Eksplane checkout, when someone asks whether a plan or a tfvars change is safe, when a plan shows destroy, replace or "forces replacement", or when terraform plan fails with "Instance cannot be destroyed".
---

# Gate a Terraform plan

Eksplane's deploy scripts run `terraform apply` on a fresh plan, and `deploy_environment.sh` adds `-auto-approve` for the `prod` cluster class once the operator has typed `apply-prod`. The saved plan you classify here is therefore the last complete look at what will change. This skill produces that plan, classifies it locally with a bundled script that reads only addresses and actions, and turns the verdict into a decision.

Do not use it to apply anything, to edit state, or to review application releases (`pin-release` and `triage-failed-release`).

## Inputs to read

- The component and target: `network`, `security`, `eks`, `storage`, `eks_addons` under `aws/terraform/clusters/`, or `app_deploy`, `aws_deploy`, `eventbridge`, `storage` under `aws/terraform/environments/`; the cluster class, region and, for environment components, the environment.
- The diff of the tfvars that prompted the change, if there is one: input names only.
- Tools: `terraform`, `python3`, and a shell that can read the state backend. Planning reads remote state and AWS, so it needs the operator's identity. If the shell is not authenticated, the operator runs steps 1 to 3 and sends you the script's output, never the plan file.

## Procedure

1. **Get the exact arguments from the deploy script.** Without `--execute` it only prints the commands:

   ```bash
   bash aws/terraform/deploy_environment.sh --cluster-env <class> --region <region> \
     --environments <environment> --component <component>
   ```

   (`deploy_cluster.sh` and `deploy_network.sh` for cluster components.) Copy the printed `cd`, `terraform init ...` and `terraform plan ...` lines. Do not compose `-var-file` and `-var` arguments yourself; the script adds target variables that the tfvars do not contain.

2. **Plan to a file, then export it.** In the printed directory, run the printed `init`, then the printed `plan` with `-out=tfplan` added:

   ```bash
   terraform plan -input=false -out=tfplan <the printed -var-file and -var arguments>
   terraform show -json tfplan > tfplan.json
   ```

   Both file names are Git-ignored in an Eksplane checkout. Do not open, print, `cat`, `jq` or attach `tfplan.json`: it contains every resource attribute, including secrets mirrored into state. If `terraform plan` fails, go to the failures table; there is no plan to classify.

3. **Classify.** `scripts/classify_plan.py` is in this skill's directory.

   ```bash
   python3 scripts/classify_plan.py tfplan.json; echo "exit status: $?"
   ```

   It prints one line per finding (level, action, address, impact, and the attribute names that force a replacement) and a count line. It reads `address`, `type`, `change.actions`, `change.replace_paths`, `action_reason` and `errored`, and nothing else; attribute values never leave the file.

4. **Act on the exit status.**

   | Status | Verdict | What you do |
   |---|---|---|
   | 0 | safe: only creates and in-place updates outside the stateful table, or no changes | Report the counts. The apply may go ahead through the deploy script: non-production after the developer says so, production by the operator. |
   | 1 | needs review: something is destroyed, replaced or dropped from state, or a stateful resource is updated in place | Explain every line in plain words. Proceed only after the developer or operator confirms each address by name. |
   | 2 | blocked: a resource in the stateful table is destroyed or replaced, or the plan is errored | Do not proceed. Do step 5 for every blocked line. |
   | 3 | not a plan | The file is not `terraform show -json` output. Produce it again. |

5. **For each blocked or reviewed line, find the input that caused it and decide.**
   - Take the attribute names after `forced by:` and look them up in [stateful-resources.md](references/stateful-resources.md), which maps them to tfvars inputs for the resources Eksplane defines. For others, search the component's `.tf` files for the attribute.
   - Compare with the tfvars diff. *The change was not intended* (a default changed, an example value was pasted, the wrong environment's file was edited): revert the input, plan again from step 2, and repeat until the line is gone. *The change is intended:* state the impact from the table, and hand the decision to the operator as a maintenance action. You do not apply it.
   - Three cases have a fixed answer; see the reference for each: a `kubernetes_namespace` delete (the environment's workloads and claims go with it), an `aws_eks_node_group` replace (every pod is evicted; with create-before-destroy absent, capacity drops to zero first), and anything touching Redis.

6. **Close out.** Report the verdict, each finding with its cause and decision, and the counts so the operator can compare them with the `Plan: N to add, N to change, N to destroy` line the apply prints: add = create + replace, change = update, destroy = delete + replace. If they differ, the state moved since the plan and the gate must be repeated. Then delete both files: `rm tfplan tfplan.json`.

## Done means

The classifier ran on a plan made from the script's own arguments; its exit status is reported; every finding has a named cause and a decision; a blocked plan was either changed until it is no longer blocked or handed to the operator as blocked; and `tfplan` and `tfplan.json` are deleted. You applied nothing.

## Failures

| Symptom | Cause | Fix |
|---|---|---|
| `terraform plan` fails with `Instance cannot be destroyed` naming `aws_ssm_parameter.redis_endpoint_master` or `redis_endpoint_replica` | A key was removed from `redis_clusters` in the `aws_deploy` tfvars, or the map was emptied. Both endpoint parameters carry `lifecycle { prevent_destroy = true }` (`aws/terraform/environments/aws_deploy/redis.tf`). | Treat as blocked. Restore the key. Never remove the `lifecycle` line, and never use `terraform state rm` to get past it; retiring a cache is an operator procedure. |
| `blocked  replace  aws_elasticache_replication_group.redis["<key>"]` | An immutable cache setting changed. The cache itself has no `prevent_destroy`; Terraform would delete it and its data and create a new one. | Revert the setting, or the operator plans a cutover. |
| `blocked  replace  aws_eks_node_group.default  ... forced by: disk_size` (or `instance_types`, `remote_access`) | `node_disk_size`, `node_instance_type` or `ssh_key_name` changed in the `eks` tfvars. | Revert if unintended. If intended, it is a maintenance window: all pods are rescheduled. |
| `blocked  delete  kubernetes_namespace.namespace` | The plan is a destroy of `app_deploy`, or the `environment` value or backend key points at another environment's state. | Check the target printed by the script against the backend file. Never proceed on a namespace delete that nobody asked for. |
| Exit status 3, `Not JSON` | `terraform show` was run without `-json`, or the redirect captured an error. | Repeat step 2. |
| `verdict: blocked` with `Terraform marked this plan as errored` | The plan file is partial. | Fix the planning error first; an errored plan is never applied. |
| Plan asks for input or fails on a missing variable | The arguments were typed by hand. | Use the lines the deploy script prints. |

## Never

- Never run `terraform apply`, `terraform destroy`, or a deploy script with `--execute` as part of this skill, and never for the `prod` cluster class at all.
- Never print, paste or upload `tfplan.json` or any state (`terraform state pull`, `terraform state show`).
- Never edit state, remove `prevent_destroy`, or add `-target` or `-replace` to make a plan look smaller.
- Never call a plan safe from its text summary alone; the verdict comes from the script's exit status.
