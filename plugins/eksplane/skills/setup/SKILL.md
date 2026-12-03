---
name: setup
description: Install the Eksplane AWS/EKS platform from a fresh checkout - account prerequisites, cluster configuration, network, bastion and private cluster. Use when someone wants to set up, install or bootstrap Eksplane, or is stuck partway through docs/getting-started.md.
---

# Set up Eksplane

Eksplane is installed by an operator signed in to their AWS account, following `docs/getting-started.md` (sections 1–3). Your job is to prepare and check everything, preview each step, and tell the operator exactly what to run. Read that guide before starting; use the `eksplane` MCP tools (`search_docs`, `list_components`, `describe_inputs`, `check_tfvars`) to answer questions and check files.

## Order

1. **Prerequisites** (section 1). Confirm `terraform` ≥ 1.7, `aws`, `kubectl`, `jq` and `helm` ≥ 3.12 are installed, and ask the operator to confirm they are signed in to the intended AWS account. The operator creates the S3 state bucket, the DynamoDB lock table (key `LockID`), the bastion instance profile and key pair, and picks a Route 53 zone and VPN hostname. These are outside Eksplane's state.
2. **Cluster configuration** (section 2). Copy the five cluster `.example` pairs for the chosen class and region with `cp -n` (never overwrite configured files). Then fill in:
   - the same `state_bucket`, `state_region`, `state_key_prefix` (`<region>/`) and `project_name` in every `.tfvars`;
   - the bucket and lock table in every backend `.hcl`, keeping each file's own `key`;
   - the same `efs_creation_token` in network and storage;
   - exactly two availability zones, and a real admin CIDR instead of `192.0.2.10/32`.
3. **Check** every configured file: run `check_tfvars` with the file's component, its content and its `-backend.hcl` content (it checks the state key too), and `bash aws/terraform/validate_terraform.sh` when Terraform is installed. With the `eksplane-local` plugin, `check_repo` checks the whole checkout at once, including links between files. Fix every error, and every placeholder warning in the files you'll apply. Network and storage must use the same `efs_creation_token`.
4. **Network**, from the workstation. Preview with `bash aws/terraform/deploy_network.sh --cluster-env <class> --region <region>`. The operator adds `--execute`. The network is billable: NAT gateways and Client VPN.
5. **Bastion** (section 3). The operator connects through the VPN, installs the tools, clones the same release tag and copies the git-ignored `.tfvars`/`.hcl` files securely. Never print or paste their contents into chat.
6. **Cluster**, from the bastion. Preview, then the operator runs `deploy_cluster.sh ... --execute`. Verify with `kubectl get nodes`, `kubectl get pods -A`, `kubectl get storageclass efs-sc`.

## Rules

- Never run `--execute` for `prod`, and never wrap a deploy script to fake a terminal: production confirmations are for a person. Give the operator the command instead.
- Don't run `terraform apply`/`destroy` directly. The scripts order components and wire state.
- For `--destroy`, environments come off before cluster components, in reverse order. Confirm intent with the user first.
