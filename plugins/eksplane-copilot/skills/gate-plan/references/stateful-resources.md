# The stateful table and where Eksplane defines each resource

`scripts/classify_plan.py` blocks a destroy or replace of the types below and asks for review when one is updated in place. The table and the impact wording are Eksplane's own (`STATEFUL` in `mcp-server/src/eksplane_mcp/core.py`, v0.5.1).

| Resource type | Impact of a destroy or replace |
|---|---|
| `aws_efs_file_system` | shared EFS file system: application data is lost |
| `aws_elasticache_replication_group` | Redis cache: cached data and endpoint are lost |
| `aws_eks_cluster` | EKS control plane: every workload in the cluster stops |
| `aws_eks_node_group` | worker nodes: pods are evicted and rescheduled |
| `aws_vpc` | VPC: everything in the network is removed |
| `aws_subnet` | subnet: nodes, endpoints and load balancers in it are removed |
| `aws_nat_gateway` | NAT gateway: private workloads lose outbound internet access |
| `aws_ec2_client_vpn_endpoint` | Client VPN: operators lose private access |
| `aws_instance` | bastion host: operator access and its local files are lost |
| `aws_s3_bucket` | S3 bucket: stored objects |
| `aws_secretsmanager_secret` | secret: applications lose credentials |
| `aws_kms_key` | KMS key: data encrypted with it becomes unreadable |
| `aws_iam_openid_connect_provider` | cluster OIDC provider: service account roles stop working |
| `kubernetes_namespace` | namespace: everything in the environment is deleted |
| `kubernetes_namespace_v1` | namespace: everything in it is deleted |
| `kubernetes_persistent_volume_claim`, `kubernetes_persistent_volume_claim_v1` | volume claim: application storage is released |
| `kubernetes_persistent_volume` | persistent volume |
| `aws_ssm_parameter` | parameter: consumers lose the stored endpoint |
| `aws_codebuild_project` | CodeBuild project: build and release history and webhooks |

## How the script's levels differ from a plain plan summary

| Plan entry | Level | Exit status |
|---|---|---|
| delete or replace of a type in the table | blocked | 2 |
| plan marked `errored` by Terraform | blocked | 2 |
| delete of any other type | needs review | 1 |
| replace of any other type | needs review | 1 |
| `forget` (a resource leaves state and is not destroyed) | needs review | 1 |
| in-place update of a type in the table | needs review | 1 |
| create, or in-place update of any other type; no-op; data source read | safe | 0 |

A replace is any entry whose actions contain both `delete` and `create`, in either order.

## Three cases with a fixed answer

### Node group: `aws_eks_node_group.default` in `aws/terraform/clusters/eks/main.tf`

| Attribute in `forced by:` | tfvars input (`eks` component) |
|---|---|
| `disk_size` | `node_disk_size` |
| `instance_types` | `node_instance_type` |
| `remote_access` | `ssh_key_name` |

The resource has no `create_before_destroy`, so a replace removes the group before its successor exists: every application pod in the cluster class is evicted and waits for new nodes. Answer: never as a side effect of another change. If the input change is wanted, it is the operator's maintenance window. The scaling inputs (`node_group_min_capacity`, `node_group_desired_capacity`, `node_group_max_capacity`) and the node version (`node_version`, or `eks_version` when it is unset) appear as an in-place update, which the script lists for review: a lower desired or maximum size removes nodes, and a version change replaces them one after another.

### Namespace: `kubernetes_namespace.namespace` in `aws/terraform/environments/app_deploy/namespace.tf`

Its name is the `environment` input. A delete removes every workload, Secret, ConfigMap and claim in the environment. It is expected in exactly one situation: a deliberate teardown of the whole environment, where Eksplane removes the namespace first so that workloads release their claims. In any other plan it means the wrong target: compare the `-var=environment=` value and the backend key the script printed with the file you meant to change.

### Redis: `aws/terraform/environments/aws_deploy/redis.tf`

- `aws_ssm_parameter.redis_endpoint_master[...]` and `aws_ssm_parameter.redis_endpoint_replica[...]` have `lifecycle { prevent_destroy = true }`. A plan that would destroy either one does not produce a plan file: `terraform plan` stops with Terraform's `Instance cannot be destroyed` error. This happens when a cache key is removed from `redis_clusters`.
- `aws_elasticache_replication_group.redis[...]` has no such protection. A changed immutable setting appears in the plan as a replace, which the script blocks. The parameters then show an in-place update, because the endpoint changes.
- The replication group ignores changes to `auth_token` and `auth_token_update_strategy`; token rotation is managed outside Terraform and never shows in a plan.

Answer: a Redis destroy or replace is never applied on the assistant's judgment. Revert the input, or hand the operator the finding.

## What the script never reads

`change.before`, `change.after`, `change.before_sensitive`, `change.after_sensitive`, `variables`, `planned_values`, `prior_state`, `configuration`, `resource_drift` and `output_changes`. It prints resource addresses, which include `for_each` keys such as a cache or project name, and attribute names from `replace_paths`. If those names are themselves confidential, share only the verdict line.
