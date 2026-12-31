# What is proven

Before any change to Eksplane merges, the platform is installed from nothing with two environments and a five-service sample shop, and every statement on this page is checked. Dependency updates go through the same run, so "current" and "working" are the same claim. You can [run it yourself](try-it.md) without an AWS account.

**What is real and what is stood in for.** Kubernetes, the controllers, the builds, the Helm releases and the application are real. AWS's own services are answered by an emulator and local adapters, so AWS-side limits, quotas, managed load balancers and IAM enforcement by AWS itself are not exercised. The [adapters and their limits](../tests/integration/README.md#local-adapters-and-their-limits) are listed in full.

## Versions it runs on

<!-- generated:versions:start -->
| What | Version |
| --- | --- |
| Kubernetes | 1.37.0 (examples set `eks_version = "1.37"`) |
| Terraform providers | aws 6.75.0, helm 3.3.0, kubernetes 3.6.0 |
| Add-on charts | aws-ebs-csi-driver 2.70.0, aws-efs-csi-driver 5.0.1, aws-for-fluent-bit 0.2.1, aws-load-balancer-controller 3.8.0, metrics-server 3.14.0 |
| Tools | aws cli 2.44.11, aws emulator 1.0.1371, helm 4.3.3, kind 0.33.0, kubectl 1.38.0, terraform 1.17.3 |
<!-- generated:versions:end -->

Passing runs on `main`: [the Integration lab workflow](https://github.com/khalidsaidi/eksplane/actions/workflows/lab.yml?query=branch%3Amain+is%3Asuccess). Each run's summary lists every stage with its time, and attaches the result and a screenshot of a completed purchase in each environment.

## What the checks prove

<!-- generated:proven:start -->
**Install**

- Every example configuration in the repository produces a valid Terraform plan.
- The platform installs from nothing: an empty account becomes a network, a cluster with its own node identities, shared storage and add-ons, each component with its own state.

**Build and release**

- Five services are built from source and released to two environments, and what runs is exactly what was built.
- Each environment has its own secrets and its own data.
- A customer can buy something, and the order is stored.
- A code change reaches dev without touching staging, and promotion reuses the tested image instead of rebuilding it.
- Orders survive releases, promotions and database restarts.

**When things fail**

- When delivery breaks at any of six points (source, build, registry, artifact upload, artifact download, deploy), the failure is reported at that point, nothing false is published, no release is triggered, and the running shop and its data are untouched.

**Logs**

- Container logs from both environments reach CloudWatch and the file archive.

**Operator tools**

- The artifact tools list, fetch, copy, change and delete package versions exactly, and an image can be built from a fetched artifact.

**Events**

- An event can start a build and then a release, carrying the right source and image; an event meant for another environment starts nothing.

**Storage**

- Shared file storage is really shared: two nodes read and write the same bytes, and data survives remounts and interruptions.
- Block storage follows a pod to another node with its data, and refuses to be shared.

**Access**

- People get into the cluster only with a valid AWS identity that is mapped to it; unmapped, wrong-cluster and tampered identities are refused.
- Workloads get AWS permissions without stored keys, and forged or misdirected tokens are refused.
- The permissions Eksplane generates allow what each role needs and nothing else.

**Traffic**

- Requests reach the right environment by host name and path, DNS points at the load balancer, and unknown hosts are refused.
- A purchase works end to end in a real browser, through DNS and the load balancer's rules.
- Releasing one environment does not interrupt the other, and both serve afterwards. Brief errors in the environment being released are recorded, not hidden.

**Cache**

- The optional cache is encrypted, has a writable primary and a read-only replica, keeps its data through a failover, and cannot be deleted by accident.

**Changing and removing**

- Configuration and secret changes take effect on a release, not before; a failed migration fails the release, and data already written is kept.
- An environment can be removed completely and recreated with its data, without touching its neighbours.

**Your own application**

- An application the platform has never seen goes from a folder to a served page through the same build and release projects, without disturbing what is running.

**Upgrading**

- An installation of the previous release is upgraded in place to this one: every component's plan is reviewed and destroys or replaces nothing, the documented steps are enough, and the shop, its orders and its storage come through.
<!-- generated:proven:end -->

## Upgrading in place

A second run starts from the previous release: it installs that release's platform with the sample shop and takes orders, then applies this code over it the way an operator would, following [the upgrade guide](upgrading.md). Every component is planned first and the plan is reviewed; the run fails if any plan destroys or replaces a resource. Afterwards the orders placed before the upgrade must still be there, the storage volumes must be the same ones, the add-ons must be on the versions this release pins, and a new order must go through in both environments.

## When delivery fails

The run breaks delivery on purpose at six points and checks the same three things each time: the failure is reported at the step where it happened, nothing is published or triggered beyond that step, and both environments keep serving the same images with the same orders.

| Broken on purpose | Where it stops | What does not happen |
| --- | --- | --- |
| The source revision does not exist | Before any build step | No image, no release |
| The image build fails | Build step | No image is published |
| The registry refuses the push | Publish step, after a successful build | The image tag never appears |
| The artifact store is missing | Artifact upload | No receipt is stored, no release is triggered |
| The artifact cannot be read back | Artifact download | The delivery is not reported as successful |
| The release names an image that does not exist | Release step | Helm rolls back; the running release is unchanged |

## During a release

The run sends requests to both environments while `dev` is being replaced. In the run recorded on 8 December 2026, 228 requests were sent during the rollout: all 114 to `staging` succeeded, and 113 of 114 to `dev` succeeded with one brief 503. All 100 requests after the rollout succeeded. Brief errors in the environment being released are recorded, not hidden: applications own their startup and draining behaviour, so this is not a claim of zero downtime.

## Permissions

The roles Eksplane generates are evaluated one decision at a time, both ways: what must be allowed, and what must be refused. For example:

- The logging role can create its log group and write to it, and cannot delete log groups or read an unrelated secret.
- The load balancer controller can describe, create and delete load balancers it manages, and cannot create IAM users.
- An environment's event role can start that environment's configured build projects, and cannot start a project that is not configured or delete any project.
- A person reaches the cluster only with an AWS identity mapped to it; unmapped identities, tokens for another cluster and tampered signatures are refused.
- A workload receives AWS permissions without stored keys; tokens with the wrong subject, audience, issuer or signature are refused.
