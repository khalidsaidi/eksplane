# Run the Eksplane integration lab

The lab runs Eksplane against AWS Emulator and real local Kubernetes. It builds
AWS Retail Store's five services, deploys dev and staging, and checks application
behavior together with the platform's storage, identity, delivery, traffic,
cache and environment-lifecycle contracts.

The same `all` suite includes the real AWS CSI drivers, IAM Authenticator,
Pod Identity Webhook, projected-token credential exchange and native AWS Load
Balancer Controller. A missing or failing subsystem fails the suite.

## Machine prerequisites

- A Linux x86-64 machine with a rootful Docker Engine and permission to run Docker.
  WSL2 with a Linux Docker Engine is supported by the runner's cgroup setup.
- 4 CPUs, 16 GiB of memory and 70 GiB of free disk. The complete suite has passed on those sizes: a 16 GiB
  WSL2 machine, GitHub's 4-CPU hosted runner and a 4-core GitHub Codespace, in 65 to 70 minutes, using about
  60 GiB of disk. More memory reduces contention during the Java builds.
- Git and Bash on the host, and outbound access to GitHub, AWS downloads/public
  ECR, Docker Hub, Kubernetes/Helm downloads, the Terraform Registry and application
  package repositories. A first run downloads and compiles dependencies.
- Linux kernel support for cgroup v2, loop block devices and NFS clients. Native
  CSI tests need real mount operations, so the lab container runs privileged.
  On Linux/WSL, load the required modules before running:
  `sudo modprobe -a ipt_REJECT ip6t_REJECT nf_reject_ipv4 nf_reject_ipv6 xt_statistic xt_recent nfs nfsv4 loop`.
  The runner checks netfilter REJECT support in a disposable network namespace;
  missing support prevents Kubernetes Service routing even when nodes report Ready.
- Working Docker bridge networking. On a local Linux Docker host, check
  `sysctl net.ipv4.ip_forward`. If it is `0`, enable it with
  `sudo sysctl -w net.ipv4.ip_forward=1`; otherwise containers cannot download
  dependencies. The runner diagnoses this condition before starting.
- Enough host inotify capacity for the three nodes and their collectors:
  `sudo sysctl -w fs.inotify.max_user_instances=8192 fs.inotify.max_user_watches=1048576`.
  Keep larger existing limits. The runner checks these values before setup;
  otherwise Fluent Bit can fail with `Too many open files` despite available RAM.
- No host AppArmor profile attached to `/usr/sbin/mysqld`. Ubuntu installs one
  with MySQL, and it also confines the application's MySQL inside the lab's
  pods: no socket, unreadable files and pods that cannot be stopped. Unload it
  first: `sudo apparmor_parser -R /etc/apparmor.d/usr.sbin.mysqld`.

No AWS account, production AWS credentials, existing Kubernetes cluster,
preinstalled Terraform/Helm/kubectl, or files from another developer's home
directory are required. The host Docker socket, host AWS configuration and host
kubeconfig are not mounted into the lab.

The `contracts` target needs Docker, Git, Bash and working download access. It
does not start Kubernetes, require privileged mode or need the native-storage
kernel prerequisites.

## Start from a fresh clone

```bash
git clone https://github.com/khalidsaidi/eksplane.git
cd eksplane
bash tests/integration/run.sh all
```

The runner builds its operator image, creates a uniquely named container and
Docker data volume, and copies the repository's tracked source into a disposable
workspace. Ignored caller inputs and state are excluded. It generates fresh
credentials, keys, backend/input files and application settings for that run.

To use the installation instead of only checking it, start the practice environment. It installs the platform
and the sample shop, then stays up: the shops answer on `localhost`, `run.sh shell` opens a shell inside, and
`eksplane-lab` runs builds and releases and onboards an application of your own. [Try Eksplane without an AWS
account](../../docs/try-it.md) walks through it.

```bash
bash tests/integration/run.sh practice [APPLICATION_FOLDER ...]
bash tests/integration/run.sh shell [-- COMMAND ...]
bash tests/integration/run.sh stop
```

In a GitHub Codespace, `tests/integration/codespace.sh` runs on start and prepares the three things that differ
there: kernel modules matching the Codespace's kernel build, Docker's data on the large disk, and that disk's
default permissions.

The first run takes longer than a check of preinstalled tools: it creates a
three-node Kubernetes cluster, initializes Terraform providers, compiles native
tools and builds all five application images without application build caching.
The runner prints each stage as it starts. Actual timings depend on the machine
and download speeds; the historical comparison was not a human setup-time
benchmark.

The retail fixture uses two UI replicas. Its upstream chart permits one
unavailable replica; two replicas make Helm's availability check meaningful for
the failed-release/rollback and traffic tests. Application values select this
setting, and the platform implementation stays shared.

## What is installed, and why

The exact versions are the pins in the operator [Dockerfile](Dockerfile), `requirements.txt`, `sources.json` and the Kind node image in `lab.py`. Renovate proposes updates to them, and the lab runs on each proposal before it merges.

| Dependency | Installation and role |
| --- | --- |
| AWS Emulator | The operator Dockerfile downloads AWS's versioned Debian package. It supplies AWS APIs without an AWS account. Telemetry is disabled. |
| Terraform | Runs the existing roots/operators. Provider selections come from the repository's lock files. |
| Kind, Kubernetes | Supply actual Kubernetes scheduling, storage operations, controllers and workloads in a separate Docker daemon. |
| kubectl, Helm, AWS CLI | Perform the actual Kubernetes, chart and recipe operations. |
| Official CodeBuild local agent | Executes the Terraform-created projects' original buildspecs. The launcher source is pinned in `sources.json`. |
| Separate Docker build daemon and OCI registry | Build, publish and pull real application images; logical ECR names are translated to the local registry. |
| AWS Retail Store | Pinned source with UI, catalog, carts, checkout and orders, plus its databases and queues. Only generated fixture configuration and the explicit source-update test are added to its local checkout. |
| Native EBS/EFS and ALB controllers | Versions come from the Eksplane configuration being tested. The test overrides provide local endpoints and credentials, not replacement controller implementations. |
| EC2 Metadata Mock, IAM Authenticator, Pod Identity Webhook, AWS JWT Verify | Pinned upstream sources for real metadata, authentication, admission and cryptographic verification. Go tools are compiled in the lab. |
| LocalEmu | A separate community backend for the web-identity credential exchange and policy tests. Its pinned source and three local STS corrections are provided; it is not an AWS product. |
| IAM policy simulator | `@actsecurity/iam-simulate` `0.1.207`, with a lock file, checks generated identity policies and tag conditions independently. Its runtime dependency license is documented under [policy](policy/README.md). |
| NFS, loop-backed block devices, DNS and HTTP proxy | Supply the local storage and network transports described below. |

Exact source revisions are in [sources.json](sources.json). Tool versions and
download locations are in [Dockerfile](Dockerfile); Python dependencies are in
[requirements.txt](requirements.txt). AWS documents the package installation and
versioned package URLs in its [Linux installation guide](https://docs.aws.amazon.com/emulator/latest/userguide/getting-started-linux.html)
and [versioning guide](https://docs.aws.amazon.com/emulator/latest/userguide/versioning.html).
The prebuilt package avoids requiring a full Rust build of AWS Emulator.

## Isolation and configuration

```text
Host Docker Engine
  └─ one Eksplane lab container, with its own Docker data volume
       ├─ AWS Emulator: newly generated credentials and empty API state
       ├─ original Terraform roots and operator scripts
       ├─ Kind control plane + two workers
       ├─ registry + separate, initially empty application builder
       ├─ official CodeBuild local agent
       ├─ local NFS / owned loop-backed block devices
       └─ dev + staging application workloads and subsystem probes
```

The selected region is `us-west-2`, cluster class `non-prod`, project name
`eksplane-lab`, and the application environments are `dev` and `staging`.
All API endpoints and credentials are generated for the local backend.

The platform keeps its independent states. The full installation applies the
five cluster roots and all four environment roots for both environments. The
runner uses the supplied operator scripts and materializes the same input/backend
layout used by ordinary installations. Transport overrides live only in the
disposable source copy; they do not edit the checkout's production Terraform.

Kind nodes receive their mapped EC2 identities during creation. This avoids
changing Kubernetes' immutable provider IDs after startup. The real metadata mock
serves each node's corresponding instance identity with IMDSv2 required.

## Required checks

| Area | Assertions made by the suite |
| --- | --- |
| Existing checks | Configuration and input contracts, Python regressions, shell syntax, Terraform validation/contract tests, chart rendering, plugin data and reporting checks. |
| Cold installation | Empty AWS inventory, separate runtime resources, generated caller inputs, independent Terraform states and both configured EFS mount targets. |
| Builds and delivery | Five source builds, official local-agent phases, actual registry publication, receipt/artifact content and S3 round trips, Helm releases and running image identity. |
| Operator tools | ECR creation/rerun, secret creation, state-owned build selection, CodeArtifact version/get/copy/status/delete operations and a real image built from a published artifact. |
| Application behavior | Products, carts, checkout and persisted purchases; distinct environment secrets/data; ready services and bound claims. |
| Update and promotion | An actual UI source change appears in dev; staging stays unchanged until promotion; the exact tested digest is promoted without rebuilding; prior purchases remain. |
| Failure handling | Failed builds and delivery boundaries do not advance the running releases or publish false success receipts. |
| Events | Original event patterns and input transformations feed the official local-agent executor; successful publication triggers release, and wrong-environment events reach logs without starting jobs. |
| Shared storage | Native EFS driver reads/writes on two nodes, byte checksums after native unmount/remount, and access-point provisioning through the real controller. |
| Block storage | Native EBS provisioning, format/mount, cross-node movement retaining filesystem/data identity, and rejection of unsupported shared access. |
| Authentication | AWS CLI signed tokens pass through the actual IAM Authenticator and Kubernetes API; namespace permissions, unmapped identities and wrong-cluster tokens are checked. |
| Web identity | Native webhook injection, projected-token signatures, complete SDK credential exchange, an allowed write, a denied deletion and invalid token/role cases. |
| Traffic | Native ALB reconciliation, listener/target-based routing, host/path boundaries, health behavior, fail-open, empty groups and rollout traffic. |
| Optional cache | Original operator configuration, endpoint publication, TLS client traffic from a Lambda in the emulated cache VPC, replica write rejection, emulated failover and retention preflight. |
| Environment lifecycle | Configuration/secret changes, workload/namespace/claim removal, independent state cleanup, recreation with retained data, and unaffected neighboring environments. |
| Your own application | An application the platform has not seen is given image and release projects in `dev`'s configuration, built, released with the workload chart and served, with the running shop untouched. |

Targeted runs use the same setup and required dependencies:

```bash
bash tests/integration/run.sh contracts
bash tests/integration/run.sh platform
bash tests/integration/run.sh application
bash tests/integration/run.sh tools
bash tests/integration/run.sh events
bash tests/integration/run.sh failures
bash tests/integration/run.sh storage
bash tests/integration/run.sh identity
bash tests/integration/run.sh traffic
bash tests/integration/run.sh cache
bash tests/integration/run.sh lifecycle
bash tests/integration/run.sh onboarding
```

A targeted result identifies that selected suite. Use `all` for the complete
product test run.

## Local adapters and their limits

These substitutions are part of the reproducible test setup and are visible in
the code and results:

- AWS API transport corrects the pinned emulator's all-protocol security-group
  port handling, EC2 placement, EFS mount-target group readback, default ALB-rule
  tag lookup, load-balancer hostname format and CodeBuild ARN deletion. It also
  keeps role attachments of AWS managed policies that the emulator's catalog
  omits, such as `AmazonEKSVPCResourceController`, and reports the cluster's
  OIDC issuer, and the IAM OIDC provider created from it, on the regional EKS
  hostname instead of the emulator's own address.
- EKS's managed control plane/compute is replaced by Kind. The initial Terraform
  providers use a generated lab credential; the signed-token tests separately
  exercise the real authentication integration.
- Native EBS uses loop devices created exclusively for the lab. The adapter
  exposes devices; the actual CSI driver formats, mounts and unmounts them.
  The emulator rejects the driver's first [valid HVM device name](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/device_naming.html),
  `/dev/xvdaa`. The gateway uses `/dev/xvdba` for that attachment in the emulator
  and restores the requested name in the driver's EC2 responses and on the node.
  Pre-existing block-device nodes are removed from Kind's private `/dev` before
  the drivers start; the test adapter adds only its allocated devices.
- Native EFS mounts a local NFS target. Static mount tests disable transport
  encryption. Managed EFS TLS/access-point data-plane enforcement is outside this
  local qualification, even when access-point API provisioning succeeds.
  Dynamic NFS fixture directories use mode `0777` so application images can
  change their Unix user during initialization; this substitutes for EFS
  access-point identity mapping. Eksplane's native access-point mode `700` is
  checked separately through the actual EFS controller and API readback.
- The stock ALB controller writes actual ELB API rules and registrations. The
  local HTTP traffic adapter consumes those objects; it does not constitute a
  managed AWS ALB or proof of VPC/security-group enforcement.
  Rollout checks require staging to stay available during a dev replacement,
  both targets to recover, successful requests after convergence and browser
  purchases in both environments. Transient dev responses are recorded rather
  than treated as proof of zero downtime: application charts own startup and
  draining behavior, and the local adapter polls registrations every two seconds.
  Kind has no VPC-CNI ENIs, so the fixture uses the controller's
  [caller-managed security groups](https://kubernetes-sigs.github.io/aws-load-balancer-controller/latest/guide/ingress/annotations/#security-groups)
  with explicit frontend/backend rules. ENI discovery and automatic backend-rule
  management are outside this local network transport.
- CodeBuild runs through AWS's local agent with local pinned source checkouts.
  An image build that is meant to pass is tried up to three times, because its downloads from
  public package mirrors fail intermittently; the number of attempts is recorded with the build.
  Hosted GitHub/CodeBuild orchestration and managed ECR transport are not exercised.
- LocalEmu's STS corrections are in [patches/localemu-sts.patch](patches/localemu-sts.patch).
  The tested role/trust policies remain those generated by Eksplane. The patch
  modifies LocalEmu, whose source is Apache-2.0 licensed by its contributors.
- VPN is excluded from this local campaign. The network root's unsupported VPN
  association/authorization operations are explicitly disabled in the test copy.

These boundaries distinguish application/controller behavior that really executes
from AWS-managed infrastructure behavior that the local environment cannot prove.

## Results, diagnosis and cleanup

Each invocation prints its run name and writes results under
`.eksplane/lab/<run-name>/`:

- `result.json`: selected suite, each stage's status and duration, and every assertion with the stage it
  belongs to. `complete` becomes true only after every required selected stage succeeds; a failure exits
  nonzero. A complete `all` run also lists what was proven in plain words (`proven`), from
  [proven.json](proven.json); the run fails if a check is not described there.
- `source.json`: hashes identifying the tested source snapshot.
- `logs/`: command output and focused delivery/transport records. When a stage
  fails, `failure-*.log` holds the node, pod and event state and the logs of
  containers that were not ready.
- `container-name`: the exact owned container name for inspection or cleanup.

Raw output is private test material and stays Git-ignored. Do not publish a raw
run directory: it can contain generated lab configuration or credentials. Share
the bounded assertion results after reviewing their contents.

On failure, inspect `result.json` and the command log named by its error. A
dependency download failure is a setup failure, not a passing product test. A
controller failure must be diagnosed from its actual Kubernetes/API behavior;
do not substitute a saved successful result or silently skip the subsystem.

The container and its Docker data volume are retained for inspection. Remove
only that run with the command printed at exit:

```bash
bash tests/integration/run.sh clean eksplane-test-YYYYMMDDHHMMSS-NUMBER
```

Use the actual run name. Cleanup checks ownership labels before removing the
container/volume, leaves result files in place and does not prune unrelated
Docker resources. Removing the lab is distinct from verifying Terraform teardown;
the lifecycle stage explicitly checks the latter for its test environment.

For the detailed account of the original development campaigns, see
[the testing record](../../docs/testing-record.md). Those historical counts are
not substituted for a new run's measurements.
