---
name: review-plan
description: Review an Eksplane Terraform plan before it is applied - what it destroys or replaces, why, and what that does to workloads and data. Use when someone shares a terraform plan, asks whether a change is safe, or before any apply to production.
---

# Review a Terraform plan

1. **Get the plan without exposing values.** In the component directory:

   ```bash
   terraform plan -out=tfplan <previewed -var-file and -var arguments>
   terraform show -no-color tfplan
   ```

   The text output marks every resource to be destroyed or replaced (`-/+`, `forces replacement`) and masks sensitive values. With the `eksplane-local` plugin, run `terraform show -json tfplan > tfplan.json` and use `review_plan_file` for a structured summary that never returns values. If the user pastes plan JSON, use `review_plan`, after asking them to remove secrets.
2. **Lead with the verdict and the risky changes.**
   - Explain each destroy or replace in plain words: what is removed, what stops working, and what data is lost.
   - Say which input forced each replacement (`forces replacement` in the text, `forces_replacement` from the tools). Find where it is set with `describe_inputs`, and say whether the user meant to change it.
   - Eksplane resources to watch:
     - `aws_eks_node_group`: changing `node_disk_size`, `node_instance_type` or `node_version` replaces the nodes, which evicts every pod.
     - `aws_efs_file_system`, `aws_elasticache_replication_group`: data loss. Redis is protected by `prevent_destroy`.
     - `aws_vpc`, `aws_subnet`, `aws_nat_gateway`, `aws_ec2_client_vpn_endpoint`: network-wide outage or loss of operator access.
     - `kubernetes_namespace` in `app_deploy`: deletes everything in the environment.
3. **Recommend one of:**
   - apply as is;
   - change the configuration so the destroy goes away (show the change);
   - plan a maintenance window.

   For production, the operator applies at a terminal. Give them the command; don't run it.

Never apply a plan yourself to "see what happens", and never print `terraform state pull` or unredacted plan output to the screen.
