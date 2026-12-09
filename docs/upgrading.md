# Upgrading Eksplane

Each release is installed from scratch and checked end to end before it is published: the whole platform, two environments and a sample application, on the Kubernetes version the examples use. From v0.5.0 on, the upgrade itself is rehearsed on every change: the previous release is installed with the sample shop, the new code is applied over it with the steps on this page, every component's plan is reviewed for destroyed or replaced resources, and the shop, its orders and its storage must come through. This page covers what to do to an installation that already exists.

Upgrade one cluster class at a time, non-production first. Take the cluster components in their apply order (`network`, `security`, `eks`, `storage`, `eks_addons`), then the environment components. For every component, preview and read the plan before you apply it; the [deploy scripts](../aws/terraform/README.md) print the exact commands without `--execute`.

## From v0.4.0 to v0.5.0

Nothing to do for an installation on AWS. v0.5.0 adds the practice installation, the proof pages and new assistant tools; it does not change the platform's resources, providers or add-on versions.

## From v0.3.0 to v0.4.0

**What you gain.** Current providers and add-ons, examples set to a Kubernetes version in standard support (1.37), and configuration checks that refuse cluster settings AWS would reject.

**Check out the release.** On your workstation and on the bastion:

```bash
git fetch --tags
git checkout v0.4.0
```

Your configured `.tfvars` and backend `.hcl` files are Git-ignored and stay in place.

### Before you apply anything

1. *Load balancer controller definitions.* The controller moves from chart 1.8.1 to 3.7.1. Helm installs its resource definitions only on a first install, so apply the current ones to each existing cluster first:

   ```bash
   kubectl apply -k "github.com/aws/eks-charts/stable/aws-load-balancer-controller/crds?ref=master"
   ```

2. *Cluster settings.* The `eks` component now validates its inputs. Check your file with `check_tfvars` (through the Eksplane plugin or MCP server) or run a plan. The rules: `eks_version` and `node_version` are minor versions such as `1.37`, without a patch number; node capacities are whole numbers with minimum <= desired <= maximum; `node_disk_size`, when set, is at least 20; `node_version` is not newer than `eks_version` and at most three minor versions older.

3. *Kubernetes version.* The release does not change your `eks_version`; only the examples changed. Upgrade Kubernetes separately, one minor version at a time, as AWS requires.

### What the plans will show

| Component | Expected change |
| --- | --- |
| every component | Terraform installs AWS provider 6. `eks_addons`, `storage`, `app_deploy` and the environment `storage` component also move to Helm provider 3 and Kubernetes provider 3. The lock files in the repository select the versions; the deploy scripts run `terraform init` for you. |
| `eks_addons` | Helm upgrades in place: load balancer controller 1.8.1 → 3.7.1 with its matching IAM policy, EBS CSI driver 2.67.2 → 2.69.0, EFS CSI driver 2.5.0 → 5.0.0, metrics-server 3.10.0 → 3.14.0, Fluent Bit 0.1.34 → 0.2.1. |
| `eks` | No change, unless your settings break one of the new rules; then the plan stops with the rule's message. |

A plan that proposes to destroy or replace the cluster, the node group, the EFS file system or a persistent volume is not expected from this upgrade. Stop and investigate before applying it; the plugin's `review-plan` skill and the server's `review_plan` tool point these out.

### What has been checked

This upgrade has been rehearsed end to end on 9 December 2026, locally and on GitHub's runners ([run 48320707793](https://github.com/khalidsaidi/eksplane/actions/runs/48320707793)): v0.3.0 was installed with the sample shop and orders were placed; the load balancer controller's resource definitions were applied; then v0.4.0's code was applied over it component by component. No plan destroyed or replaced a resource. The add-ons upgraded in place to the versions above, the orders placed before the upgrade were still there, the storage volumes were the same ones, and new orders went through in both environments. AWS's services were emulated in that rehearsal, as described in [What is proven](what-is-proven.md); apply to non-production first.
