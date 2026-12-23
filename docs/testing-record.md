# Eksplane testing record

This records the reproducible suite verification on 7 December 2026 and the earlier November development campaigns.

For the runnable Eksplane setup, prerequisites, dependencies, adapters, fixtures and commands, see the [integration lab](../tests/integration/README.md). Its executions produce new measurements for the checkout being tested; they do not reuse the private results described below.

## Reproducible suite verification: 7 December 2026

An independent Git clone in a temporary directory ran:

```bash
bash tests/integration/run.sh all
```

The tested checkout was `df7bbeadd66f994bd11cf58125da6bb269615420`. The run
`eksplane-test-20261207132750-26542` completed with exit status `0`,
`complete: true`, all **12 stages passed**, and **230 recorded assertions passed**.
It used newly generated configuration and credentials, empty AWS inventory and
Kubernetes application namespaces, and an initially empty application builder.
The operator-image Docker build reused its host build cache; application runtime
state and images were created within the new isolated lab.

The run included the existing Python, Terraform, shell, chart, plugin and report
checks and plans for **all 74 supplied environment/region configurations**.
It applied all five cluster roots and all four environment roots for dev and
staging, built AWS Retail Store's five services, made purchases, checked data and
secret isolation, updated real source, promoted the exact image digest, replaced
database pods, and read logs from CloudWatch emulation and the persistent archive.
The delivery record contains **29 attempts: 22 successful and seven deliberately
injected failures**, whose rejection and preservation behavior were asserted.

The same uninterrupted run passed native EFS/EBS driver operations, signed
Kubernetes authentication, webhook injection and projected-token credential
exchange, policy conditions, native ALB reconciliation, DNS and browser traffic,
optional cache behavior, and configuration-only environment teardown/recreation.
Recreation retained data and left dev/staging pod identities unchanged. Shutdown
completed successfully and detached the lab's loop device.

During the dev rolling replacement, **238 requests** included **one transient dev
503**; staging had no request failures. After target convergence, all **100**
verification requests succeeded, followed by successful browser purchases in both
environments. This verifies environment isolation and recovery, not zero downtime
for an arbitrary application chart or a managed AWS ALB. The lab's
[transport boundaries](../tests/integration/README.md#local-adapters-and-their-limits)
apply to these results. No paid AWS resources were provisioned.

Raw results, source hashes, delivery records and command logs remain private under
`.eksplane/lab/eksplane-test-20261207132750-26542/`. A new clone produces its own run
records and does not require this archive.

### Kubernetes 1.37 run

The examples set `eks_version = "1.37"`, so the lab's pins moved from Kind 0.27.0
and Kubernetes 1.32.2 to Kind 0.33.0 and Kubernetes 1.37.0 and the same command
ran again later on 7 December 2026, this time from the working checkout rather
than an independent clone.

The tested checkout was `64debf59bdcd04f6f8e940f37d2440b7689a6970`. The run
`eksplane-test-20261207224822-104` completed with `complete: true`, all
**12 stages passed**, and **230 recorded assertions passed**. Every node reported
kubelet `v1.37.0`. This run also covers AWS provider 6, Helm provider 3,
Kubernetes provider 3 and the current add-on charts, including AWS Load Balancer
Controller chart 3.7.1.

During the dev rolling replacement, **232 requests** had no transient errors, and
all **100** verification requests succeeded after convergence. The host was WSL2
with 15 GiB of memory, below the lab's 24 GiB guideline; the run completed
without memory failures. No paid AWS resources were provisioned.

### Current tools, current emulator and CI: 8 December 2026

The lab's own tools were then brought current: Terraform 1.17.3, Helm 4.3.3,
kubectl 1.37.3, AWS CLI 2.43.4 and AWS Emulator 1.0.1111 (from Terraform 1.9.8,
Helm 3.17.3 and AWS Emulator 1.0.345). The same command ran in three places,
and each run completed with `complete: true`, all **12 stages passed** and
**230 recorded assertions passed**:

| Run | Where | Checkout | Emulator |
| --- | --- | --- | --- |
| `eksplane-test-20261208004911-8915` | WSL2, 15 GiB | `53a9d3546e12ac8a6271eb73f11c415e67f0239d` | 1.0.345 |
| `eksplane-test-20261208061431-24791` | WSL2, 15 GiB | `b5d27430101619bfcffd5ddf4ccd6d1b6a205d09` | 1.0.1111 |
| GitHub Actions run `48017794446` | `ubuntu-latest`, 4 CPUs, Linux 7.0 | `f9e0b92302680c5f09e3bfc4007503f1b462ed49` | 1.0.345 |
| GitHub Actions run `48017843458` | `ubuntu-latest`, 4 CPUs, Linux 7.0 | `0b1c188963b98b74ac4ca65d6341894e73032788` | 1.0.1111 |

The second local run recorded **242 requests** during the dev rolling replacement
with **one transient dev 503**, and all **100** verification requests succeeded
after convergence. No paid AWS resources were provisioned.

The emulator upgrade needed three changes in the lab, none in the platform:

- Current emulator releases validate `AttachRolePolicy` against a catalog that
  omits `AmazonEKSVPCResourceController`. The transport keeps such attachments
  and returns them on readback.
- They derive the cluster's OIDC issuer from the request address. The transport
  reports it on the regional EKS hostname, as before.
- They answer caller-identity requests in JSON when asked and name TLS caches
  under `.localhost`. The identity and cache adapters accept both forms.

Running on GitHub's runner exposed four host differences, also fixed in the lab
or its workflow rather than the platform:

- NFS-Ganesha 4.3 and 6.5 fail NFS 4.1 attribute reads from Linux 7.0 clients
  with a remote I/O error, so database volumes never mounted. The lab's NFS
  server image now uses a current Ganesha.
- The runner image carries a host AppArmor profile for `/usr/sbin/mysqld` that
  also confined MySQL inside the lab's pods. The workflow unloads it first.
- Terraform could reach the DynamoDB lock table before the emulator finished
  creating it. The lab now waits for the table.
- The catalog price readback could run before MySQL accepted connections. It
  now retries and uses TCP.

The `Integration lab` workflow repeats this run on every pull request that
changes `aws/terraform/**` or `tests/integration/**`, including dependency
updates to the lab's pins.

### Ubuntu 26.04 lab image: 8 December 2026

CI run `48112852160` passed all **12** stages and **230** assertions with the
lab and runner images on Ubuntu 26.04 (commit `526d4db` after merge).

- The first attempts on Ubuntu 26.04 failed twice in the identity stage. Ubuntu
  26.04 ships Python 3.14, where LocalEmu 1.4.0 cannot install: it requires
  `aws-sam-translator` 1.105 or later while `moto-ext[all]` caps it at 1.103.
  The lab now installs LocalEmu on its own pinned Python 3.13.
- The NFS server image moved from Debian unstable to Debian testing
  (NFS-Ganesha 15.7), because unstable's package index was not installable
  that day.
- The runner image moved to AWS CLI 2.43.4 and Helm 4.3.3. Renovate now tracks
  those pins and the other container images the lab starts.

### Current lab images: 8 December 2026

CI run `48154424857` on `main` (commit `c48c89e`) passed all **12** stages and
**230** assertions with Docker 29.10.1, registry 3.1.3, HAProxy 3.5.0,
Redis 8.12.1, CoreDNS 1.15.0 and BusyBox 1.38.0. Three of these needed a change
in the lab, none in the platform:

- Docker 29 pushes an image index. The lab's registry lookups did not accept
  that media type and received 404. They now share one lookup that accepts both
  index and single-manifest types.
- Registry 3 reads `/etc/distribution/config.yml`. The read-only registry used
  for the injected push failure had its configuration at the registry 2 path,
  so it accepted pushes.
- HAProxy 3.5 removed the `master-worker` configuration keyword and refused to
  start. The lab already starts the proxy with `-W`.

### Practice installation, Codespaces and upgrade rehearsals: 9 December 2026

- CI run on `main` after the practice-installation change passed **13** stages and **235** assertions, including the new onboarding stage (an application the platform had not seen, built and released through configured projects).
- The practice installation was used end to end on this machine and in a 4-core GitHub Codespace prepared only by the repository's Codespace configuration: both shops answered on localhost, an application of our own was onboarded and served, a release with a missing image failed while the shop kept serving.
- Upgrade rehearsals with the `upgrade` suite: from v0.4.0 (in CI and locally) and from v0.3.0 (locally, `EKSPLANE_UPGRADE_FROM=v0.3.0`). In both, every component's plan was reviewed and none destroyed or replaced a resource; orders and storage volumes were unchanged; the add-ons ended on the pinned versions; new orders went through. From v0.3.0 this covered AWS provider 5 to 6, Helm and Kubernetes providers 2 to 3, and the load balancer controller chart 1.8.1 to 3.7.1 after applying its resource definitions.
- The first rehearsal found that the emulator returns an IAM OIDC provider under its own address, which made every later plan propose to replace it. The lab's adapter now returns the URL the provider was created with (reported as aws/aws-emulator#756).
- The upgrade from v0.3.0 was repeated on GitHub's runner with the workflow's `upgrade_from` input (run `48320707793`): 5 stages, 69 assertions, upgrade stage 8 minutes.
- A second fresh Codespace, created from `main`, prepared itself and ran the practice installation: ready in 44 minutes, both shops answering, a release passed.
- Image builds of the sample application failed twice that day on downloads from public mirrors. Builds that are meant to pass are now tried up to three times, and the lab's own images retry package downloads.
- A copy of the repository in a private GitHub repository could not complete the run: private repositories get a 2-CPU, 7 GB hosted runner whose disk filled. Public repositories and forks of them get the 4-CPU runner the run needs.

## November 2026 development campaigns

This records the local testing performed during development in November 2026, reconstructed from the retained results on 6 December 2026. It covers the earlier component and application checks, the connected rehearsal, the follow-up tests using upstream AWS components, the isolated cold installation, and the final four-platform comparison. The comparison was only the last part of the work.

The product is **Eksplane**. Recorded version numbers and source revisions identify the implementations tested. The local evidence archive is retained under `.eksplane/`; raw records preserve the identifiers emitted by their original runs.

The November reconstruction ends with the `v0.1.0` publication. The current upstream branch has subsequent changes, including the rename, agent/MCP integration, reporting tools and provider/add-on upgrades. The November results must not be treated as execution evidence for those later implementations; their own checks are outside this reconstruction.

The central result was an exercised application system: the original Terraform roots and operator scripts configured infrastructure APIs and environments; real build jobs produced images; real Kubernetes ran the application; browser purchases reached databases; updates and promotion preserved data. AWS-managed infrastructure was replaced by explicitly identified local services. No paid AWS infrastructure was provisioned in these campaigns.

The sections below are the historical execution record. They do not assert that every possible behavior passed or that the retained runtimes are currently running. Counts below belong to their named runs and must not be added together as independent coverage totals.

## 1. What was real, and what was substituted

```text
Eksplane configuration + original Terraform roots/operator scripts
    |
    +--> AWS API emulator: resources, state, projects, events, logs
    |
    +--> Real Kubernetes: namespaces, configuration, secrets, workloads
                                ^
Pinned application source       |
    |                           |
Configured event transformation |
    |                           |
Local event executor            |
    |                           |
Official AWS CodeBuild local agent
    |                           |
Real Docker build --> local OCI registry
    |                           |
Artifact export + emulated S3 round trip
    |                           |
Original Helm release recipe ---+

Real browser --> local DNS --> HTTP proxy --> application Services/pods
                                               |
                                real databases, Redis and RabbitMQ
                                emulated DynamoDB
                                real filesystem I/O on local storage
                                               |
                                Fluent Bit --> emulated CloudWatch
                                           +-> shared file archive
```

Different runs progressively exercised more of the infrastructure integration. In particular, the initial local storage and authentication substitutions were followed by separate tests of the actual AWS CSI drivers, IAM Authenticator, Pod Identity Webhook and JWT verifier. The final comparison did not repeat every stronger follow-up.

| Layer | Actual execution | Local substitute or qualification |
| --- | --- | --- |
| Infrastructure orchestration | Terraform, the original shell operators, separate backends and remote-state dependencies | AWS API endpoints, credentials and managed compute were local/emulated. Some unsupported operations needed adapters or exclusions. |
| Application runtime | Kubernetes API, scheduling, pods, Services, Deployments/StatefulSets, Helm, hooks and readiness | Kind replaced managed EKS. This does not establish AWS VPC networking. |
| Builds | Official AWS CodeBuild local agent, real Docker builds, artifact export and Helm commands | Local Git checkouts/executor replaced hosted GitHub checkout and hosted CodeBuild orchestration. |
| Image publication | OCI upload, manifest/config digests, container-runtime pulls and running-image checks | A local registry replaced ECR's image data plane; registry names were translated. |
| Events | Configured EventBridge patterns and input transformations, event logging and delivery requests | SQS copies of transformed requests fed a local executor because native emulator event-to-build execution was incomplete. |
| Traffic | Real HTTP requests, health probes and purchases; later, the stock AWS Load Balancer Controller reconciled ELB API objects | HAProxy implemented local traffic using those objects. No managed ALB or real AWS security-group data plane. |
| DNS | Eksplane's helper generated alias commands; API readback drove a real authoritative CoreDNS zone | Local zone resolution and endpoint mapping replaced public Route 53 propagation. |
| Shared storage | Real NFS reads/writes, remounts and rescheduling; later the actual EFS CSI driver and mount helper | Local NFS replaced managed EFS. TLS and managed access-point data-plane enforcement were not established. |
| Block storage | Real format/mount/unmount and cross-node movement through the actual EBS CSI driver in the follow-up | Local loop-backed devices replaced EC2 hypervisor volume attachment. |
| Identity | Real signed Kubernetes tokens, authentication webhook, RBAC, projected tokens and JWT signature verification | Local STS/issuer transports; a separate corrected LocalEmu backend completed web-identity exchange. |
| Observability | Real Fluent Bit collection and readback of request markers and service logs | CloudWatch was emulated; optional archive writes used local shared storage. |

## 2. Tools and retained upstream sources

The test approach used upstream implementations where practical, instead of treating a missing emulator feature as a reason to stop all application testing.

| Tool/source | Role in testing |
| --- | --- |
| `aws/aws-emulator` | Main AWS API backend. The initial recorded run used version `1.0.345`, source commit `1874aeac0df92f7d39610275fcce9d7b94c79655`. Later reports describe additional corrections and adapters; this is not a claim that every run used that exact unchanged backend. |
| `aws/aws-codebuild-docker-images` | Official `local_builds/codebuild_build.sh` launcher and CodeBuild local agent. One recorded agent digest was `sha256:ccb19bdd7af94e4dc761e4c58c267e9455c28ec68d938086b4dc1cf8fe6b0940`. |
| `aws-containers/retail-store-sample-app` | Real multi-service application, release `v1.6.3`, upstream snapshot `d7a380b843e0759e58754f74188ea18252a51415`; its shopping scenario was also exercised. |
| `aws/amazon-ec2-metadata-mock` | IMDSv2 endpoints and node identity discovery for the real EBS driver. |
| `kubernetes-sigs/aws-ebs-csi-driver` | Actual EBS controller/node driver, version `1.67.2`, chart `2.67.2`. |
| `kubernetes-sigs/aws-efs-csi-driver` | Actual EFS controller/node driver, version `1.7.0`, chart `2.5.0`. |
| `kubernetes-sigs/aws-iam-authenticator` | Actual signed-token authentication webhook connected to Kubernetes and `aws-auth`. |
| `aws/amazon-eks-pod-identity-webhook` | Actual admission injection of role settings and projected service-account tokens. |
| `awslabs/aws-jwt-verify` | Verification of real projected-token signatures, issuer and audience. |
| `kubernetes-sigs/aws-load-balancer-controller` | Stock reconciliation of Ingress, listener rules and target registration against the emulated ELB API. |
| `localemu/localemu` | Separate community project, **not AWS-owned**. Version `1.4.0`, base commit `01a9287887a4703056591475d48764d1bda6e7e3`, plus recorded local STS fixes, for the complete web-identity exchange test. |
| Kind, Docker, Helm, CoreDNS, HAProxy and local OCI/NFS services | Real local execution and the explicit infrastructure transports. Early runtime records identify Kubernetes `1.32.2`. |
| `aws/eks-anywhere` | Cloned and retained for investigation; **not installed or used as the tested cluster**. |

These source checkouts were retained under the user's home directory. Exact driver/authentication source commits are recorded in `.eksplane/rehearsal/upstream-tests/retained-repositories.json`; comparison source versions are recorded in `.eksplane/comparison/2026-11-15/experiment.json`. The table describes the recorded runs, not current upstream versions.

## 3. Configuration and contract checks

The recorded acceptance snapshot included:

- Validation of all **nine Terraform roots**.
- **31 mock-provider contract scenarios**.
- **74 configuration resource plans** and **80 variable/input-type plans**.
- **42 Python regressions** covering generic, deployment, chart and lifecycle contracts.
- **118 resolved remote-state dependencies**.
- An inventory of **70 backend/input pairs**, with no recorded mismatches or key collisions.
- Terraform formatting, shell syntax and chart rendering checks. Add-on manifests were checked against Kubernetes 1.34 built-in schemas and supplied CRD schemas; this schema check was separate from the local runtime's version.

These exercised environment selection, component/state boundaries, empty and populated application maps, secret mappings, ConfigMaps, optional caches, event definitions, storage bindings and chart options. More specific checks covered:

- CLI-selected region/cluster identity overriding conflicting values in input files.
- Build selection based on project ARNs in the selected state, rather than guessing ownership from a name prefix.
- `AUTO` substitution restricted to the intended plaintext fields.
- Strict chart booleans; ordinary caller Kubernetes manifest semantics; literal image values and operator identifiers.
- Registry credential-recipient validation, isolated build receipts and failure cleanup.
- CodeArtifact batch operations returning failure for partial failures while preserving the per-version results.
- DNS hosted-zone selection and record ownership.
- Matching bastion/storage EFS creation tokens, node-key names and controller IAM policies.
- Single ownership of network rules, selected-state Kubernetes access and retention of existing access mappings.

These were static, mocked or local contract checks. They were not counted as real AWS installations. Sources: `.eksplane/review/generic-acceptance.json`, `current-terraform-checks.json`, `backend-pairs.json`, and the focused result files beneath that review directory.

## 4. Early runtime and emulator checks

### Generic application and workload behavior

Small caller applications first exercised the platform's generic workload interfaces on real local Kubernetes. Terraform created configuration and secrets, and the generated build/deploy recipes consumed them. Real images were built and Services returned expected output.

The recorded cases included installation, image upgrades, retry after failure, failed migration hooks and Helm rollback, StatefulSet identity/DNS and persistence, and namespace removal with running workloads. A successful migration's data changes were **not** reversed by Helm rollback; the tests explicitly distinguished release rollback from database rollback.

Configuration changes were also tested: updating a ConfigMap does not refresh environment variables in an existing container. An explicit rollout loaded the new configuration while preserving the image and persistent data. Invalid secret mappings were rejected. Dev changes, failures and removal left staging's HTTP responses and data intact.

Teardown preflight was checked by making a later component invalid and confirming that earlier components were not destroyed. Selected-state access was exercised with an invalid current kubeconfig, and existing cluster access was retained when platform-managed mappings were removed.

The first integrated fixture mocked AWS API calls and registry publication. The subsequent core-flow fixture used AWS Emulator with real Kind, but seeded its platform dependencies. Neither was presented as an installation of the entire platform from empty state.

Evidence: `.eksplane/review/integrated-flow/result.json`, `.eksplane/review/aws-emulator/core-flow/result.json`, and `.eksplane/review/generic-acceptance.json`.

### Initial AWS Emulator limits and independent checks

The initial whole-install attempt was blocked by unsupported Client VPN authorization APIs, security-group default-egress handling and EC2 placement handling. EKS/OIDC and the emulator's Kubernetes API also lacked behavior required by the providers. Independent component checks continued with explicit fixtures; those fixtures did not turn the blocked installation into a successful one.

Those independent checks verified project/environment separation, configuration readback, the secret helper, event-to-log delivery, ECR repository creation and idempotent rerun, and DNS command generation. CodeArtifact version listing, retrieval with matching bytes, copying, status and deletion ran against the emulator. When a version is missing, [CodeArtifact skips the entire copy](https://docs.aws.amazon.com/codeartifact/latest/ug/copy-package.html). The check verifies the failure codes and the unchanged destination before copying the valid version separately.

The manual build selector submitted only the selected environment's project. The placeholder-source build failed, so this was evidence of selection/submission, not successful build execution. Native EventBridge-to-CodeBuild execution and ARN-based CodeBuild deletion were also incomplete at this stage; later tests addressed them through documented local execution/transport paths.

Evidence: `.eksplane/review/aws-emulator/result.json` and its referenced artifact/readback files.

## 5. The real application

The representative application was AWS Retail Store, comprising **UI, catalog, carts, checkout and orders**, with MariaDB/MySQL, PostgreSQL, Redis, RabbitMQ and DynamoDB backing behavior. The exact backing-service deployment differed by campaign; DynamoDB used either the configured emulator endpoint or the local backing service recorded for that fixture.

The first retail run checked product selection, catalog pricing, cart/receipt consistency and actual persisted orders. All 13 recorded order subtotals matched the selected catalog price. Concurrent orders persisted; replacing the database pods preserved them. Pending carts and checkouts were observed in DynamoDB and Redis. RabbitMQ received 13 order messages, but the sample had no consumer: **queue publication was tested, queue processing was not claimed**.

The UI was scaled to two ready replicas with two ready Service endpoints. Logs included application and database records, with 400 archived records and 156 catalog HTTP requests in that snapshot.

Build identity was checked across the built image's config digest, published OCI manifest digest and running pod image ID. These are different identifiers with a verified relationship; the test did not assume that a config digest must equal a manifest digest.

A failed Docker build was required to publish no failed tag or receipt and to preserve an application-owned `image.json`. Through the official CodeBuild local agent, a deliberately failing build exited with code 17, its post-build path rejected success, the stale reserved receipt was removed, and no artifact was exported. A successful run exported `image.json`, released the built image and completed another purchase.

This work also found and corrected a logging compatibility problem: the earlier Fluent Bit version rejected a valid lowercase request-ID header. After the collector image change, a unique request marker appeared once in emulated CloudWatch and in the archive, with no collector restart or request-ID error in the recorded check.

The first retail report still had an ALB reconciliation blocker and no working event-triggered build execution. Those limitations describe that run; they are not the final outcome of the later follow-ups.

Evidence: `.eksplane/review/retail/result.json`, `.eksplane/review/codebuild-local/result.json`.

## 6. Connected two-environment rehearsal

### Installation and state

The connected rehearsal started with empty state and used the original operators to apply:

1. Five cluster components: network, security, EKS, shared storage and add-ons.
2. Four environment components for **each** of dev and staging: `app_deploy`, `aws_deploy`, `eventbridge` and storage.

That produced **13 independent state objects**. The recorded 277-file base snapshot remained unchanged; overlays and transport adapters supplied the local endpoints and runtime substitutions. Terraform normalized a lock file without changing the selected provider versions.

This was broader than the later comparison, which selected only `app_deploy` for its two application environments. Applying a component with empty optional maps alone did not establish that all its optional resources worked; caches were exercised separately as described below.

Initial adapters covered AWS endpoint/credential setup, unsupported EC2 request details, VPN exclusions, EKS endpoint/CA/authentication, local OIDC transport, NFS/local block storage, and controller/collector endpoint settings. Actual native-driver and authentication follow-ups subsequently strengthened specific parts of this evidence.

### Connected delivery, traffic and purchases

The connected path used a pinned local source fork, actual configured EventBridge transformations, an SQS copy of the transformed request, a local executor and the official CodeBuild agent. It built Docker images, published them to the registry, exported artifact ZIPs, transferred them through emulated S3 and started the configured Helm release path. The original build/deploy recipes were exercised.

At the first completed rehearsal snapshot:

- Both environments had nine ready application/backing workloads, 11 ready pods and five bound claims: **18 workloads, 22 pods and 10 claims total**.
- Dev served changed catalog source `v3`; staging still served `v1`.
- Browser purchases succeeded before the update and after storage recovery.
- PostgreSQL contained two dev orders and a separate staging order, each with subtotal 190. RabbitMQ contained the corresponding messages, with no consumer-processing claim.
- A unique HTTP marker reached emulated CloudWatch and the archive; the three collectors recorded zero restarts.

DNS used the actual Eksplane helper's generated alias changes. Readback populated a local authoritative zone, and the browser used that resolver. Checks included A answers, authoritative responses and NXDOMAIN. Host/path routing rejected wrong hosts and invalid prefix boundaries.

An initial proxy rollout produced two timeouts. After correcting local ready-target selection and redispatch, another source rollout served **1,060 requests without errors**. This was a correction to the local proxy, not a platform implementation repair or a managed-ALB performance claim.

### Delivery failures and isolation

Six failure boundaries were deliberately exercised: source retrieval, Docker build, registry push, artifact upload, artifact download and deployment. Each preserved the previous dev/staging releases. Failures before publication left no new image tag. Failures after a successful push could leave a tag behind, but did not advance the deployment. This is why a tag's existence was not used as proof of successful delivery.

For artifact-transfer faults, the local agent could report successful build/export phases before the surrounding S3 transfer failed; the connected executor's result and absence of the follow-up publication event established that delivery had stopped.

A wrong-environment event reached event logging without queuing a build. Generated event-role policies allowed configured builds and rejected other environments/unconfigured projects in local policy evaluation. Kubernetes checks denied cross-environment secret and PVC reads for the tested identities; this was not a claim that namespaces alone establish isolation.

### Storage and recovery

The initial shared-storage test moved the catalog database to another worker and retained its claim and all 12 product rows. Shared markers stayed environment-specific, and a competing claim could not take staging's volume.

The initial block-storage fixture was node-bound. With its node cordoned, replacement Redis waited instead of mounting another node's data. Uncordoning recovered its persisted AOF data. This test did **not** demonstrate cross-node EBS attachment; that came in a separate native-driver test.

Pausing NFS blocked a synchronous database write for eight seconds. It completed after NFS resumed, with both environments' orders preserved.

Evidence: `.eksplane/rehearsal/REPORT.md`, `installation-results.json`, `result.json`, `baseline-delivery-results.json`, `failure-results.json`, `event-isolation-results.json`, `dns-and-routing-results.json`, `storage-rescheduling-results.json`, `storage-interruption-results.json`, `claim-isolation-results.json`, and `observability-results.json`.

## 7. Follow-ups using actual AWS components

### EBS and EC2 metadata

EC2 Metadata Mock supplied IMDSv2-only endpoints for the local nodes. Tokenless requests were rejected, and the real EBS driver discovered and registered the expected EC2 identities.

The EBS driver was installed through the original add-on operator. Its controller provisioned and attached a gp3 API volume, while its node driver formatted and mounted the exposed local block device. A Redis workload deployed through the original release recipe moved between workers. The volume ID, filesystem UUID and **1 MiB payload checksum** were preserved, with native unmount before reattachment. The driver rejected unsupported shared-filesystem access. The recorded upstream CSI sanity and metadata test packages also passed.

The substitute was the block device's exposure/attachment underneath the actual driver. AWS hypervisor attachment, durability and availability-zone failure behavior remained outside this test.

### EFS

The actual EFS driver and mount helper mounted a static EFS handle on two workers. Both wrote/read the same data; producer, consumer and server hashes agreed. A native unmount/remount preserved it.

Separately, the controller dynamically provisioned an access point using Eksplane's `efs-ap` mode, filesystem ID and directory permission `700`. The claim bound, and API readback confirmed POSIX ownership and the cluster tag.

The static-mount data plane used local NFS with transport encryption disabled in that fixture. Dynamic access-point provisioning did not establish managed access-point mount enforcement or EFS TLS behavior.

### Signed-token Kubernetes authentication

The real IAM Authenticator webhook connected AWS CLI signed tokens to the actual Kubernetes API and the actual `aws-auth` ConfigMap. An operator mapping allowed dev pod reads and denied staging reads. Unmapped roles and wrong-cluster signatures were rejected. Removing/restoring the mapping changed authorization live, and the original Eksplane operator preserved the retained mapping.

The local STS transport retained signature verification and adapted the emulator's XML response to the JSON response expected by the authenticator. This exercised the authentication integration, not managed EKS itself.

### Projected tokens and complete credential exchange

The real Pod Identity Webhook injected role and regional STS settings plus a projected token from the annotated service account. AWS JWT Verify checked the actual token against Kubernetes' published keys. Wrong issuer, wrong audience and tampered signatures were rejected.

The main emulator initially could not retrieve external issuer keys and returned `InvalidIdentityToken`. A separate **LocalEmu** backend then exercised the complete path:

```text
Eksplane Fluent Bit service-account identity
  --> actual Pod Identity Webhook
  --> actual Kubernetes projected token
  --> AWS SDK web-identity provider
  --> local STS role credentials
  --> allowed CloudWatch write + denied deletion
```

The workload had no static access keys; shared-credential loading and instance-metadata fallback were disabled. The issuer, provider, role, trust and identity-policy documents matched the generated configuration. Independent readback confirmed the log message, and the forbidden deletion left the log group intact.

Valid signed tokens worked. Wrong subject, wrong audience, tampered signature, unknown issuer and nonexistent role cases were rejected after three reproduced **backend** defects were corrected locally: one-element audience-array matching, unknown-issuer fallback, and credentials issued for nonexistent roles. The patch was retained locally. This is evidence for the tested credential/policy path, not certification of all LocalEmu or AWS IAM behavior.

The earlier offline-policy checks remain distinct: an attempt to use AWS's hosted policy simulator returned `InvalidClientTokenId`, so those checks used an independent local engine. Later signed-token and credential-exchange results strengthened the evidence without turning that failed hosted attempt into a success.

### Native ALB controller and traffic rules

Two local ELB transport corrections resolved default-rule tag lookup and invalid loopback hostname behavior. The stock controller then populated **four Ingress addresses** and registered **eight ready pod targets**.

The traffic adapter was changed to consume the controller-created ELB listener rules and target registrations; it no longer obtained targets directly from Kubernetes Endpoints. HAProxy performed real HTTP health probes using target-group settings.

The final native-controller checks showed:

- Correct host/path boundaries.
- **20 successful requests in fail-open** with all registered targets failing health checks.
- **503 for an empty target group**, while staging remained available.
- New target registration and recovery after restoring dev replicas.
- **614 requests without errors** during a rolling replacement.
- A browser purchase persisted subtotal 190 and displayed total 205.

This superseded the initial reconciliation blocker and the generic proxy's earlier all-unhealthy 503 behavior. Actual AWS ALB traffic, VPC-CNI/security-group enforcement, HTTPS listeners and connection draining remained unverified by these local checks.

Evidence: `.eksplane/rehearsal/upstream-tests/REPORT.md`, `result.json`, `native-ebs-results.json`, `native-efs-results.json`, `native-efs-provisioning.json`, `auth/kubernetes-token-results.json`, `auth/webhook-results.json`, `irsa-wiring-results.json`, `native-alb-final.json`; and `.eksplane/rehearsal/irsa-exchange/REPORT.md`, `result.json`, `exchange-cases.json`, `localemu-fixes.patch`.

## 8. Optional cache and environment lifecycle

An optional cache was created through its original operator. The test verified two configured members, a TLS client connection using the emulator CA, primary writes, replica reads and rejection of replica writes. Endpoint publication to SSM was checked. The emulator's `TestFailover` changed the primary and preserved the tested value.

Existing retention policy correctly blocked destruction and retained the two protected parameters; the policy was not disabled to force a passing teardown. At-rest encryption was checked only as configured metadata. Physical replication, managed failover and at-rest encryption were not proved. The emulator assigned different listener ports from the requested port, so this was not evidence of a clean managed-cache repeat plan.

A separate configuration-only environment exercised all four environment components. Configuration and secrets were rotated; projected configuration refreshed, while environment-variable changes required an explicit release. Teardown removed the running workload, namespace, PV and event bus, and all four state objects were empty. Recreation produced new namespace/claim identities, reused the explicit retained volume handle and recovered the stored marker. Dev and staging pod identities stayed unchanged.

CodeBuild deletion required a separate follow-up: the emulator accepted a name but silently retained a project when Terraform sent its ARN. A local account/region-scoped ARN-to-name correction allowed the original operator to remove the project, confirmed by both API and state readback. This was an emulator transport correction, not a change to the product's deletion contract.

Evidence: `.eksplane/rehearsal/cache-check/result.json`, `publication.json`, `data-plane.json`, `failover.json`, `retention.json`; `.eksplane/rehearsal/lifecycle-check/result.json`, `project-removal-before.json`, `project-removed.json`.

## 9. Full source builds and promotion

The broader rehearsal went beyond updating one catalog container. All five application services were built from source through the unchanged AWS application Dockerfiles and Eksplane recipes: the catalog build was already recorded, followed by carts, checkout, orders and UI. Configuration defined the build projects and event routes.

The recorded source revision for that campaign was `72865a5f041a307059a9222f5964af3a069d8e37`. The existing tested catalog image was first promoted to staging through its configured release event/project; dev and staging backing services were unchanged and the earlier staging order remained present.

The full application follow-up exercised the upstream shopping scenario five times before the source-built update, five times in source-built dev and five times in source-built staging, with **zero HTTP failures**. Another staging browser purchase succeeded. At that snapshot dev had 13 persisted orders and staging had eight, with 11 ready application/backing pods in each environment.

Final promotion pinned the exact image digests tested in dev. A setup replay had emitted extra build events for three services, so selecting mutable tags would not have established identity; the digest-pinned releases explicitly resolved that ambiguity. Backing-service pods were preserved.

Evidence: `.eksplane/rehearsal/promotion/result.json`, `.eksplane/rehearsal/full-application/result.json`, `images.json`, `pinned-deliveries.json`, and the shopping-result files in that directory.

## 10. Isolated cold installation

The cold run completed on **15 November 2026 at 08:10 UTC**, in a fresh temporary directory, with:

- A new platform source directory and application checkout.
- Initially zero emulator buckets, clusters and projects.
- A separate Kubernetes cluster, container network, registry and initially empty build daemon.
- Application build caching disabled.
- No reuse of the previous rehearsal's application, state or configuration.

Installed tools, retained upstream sources and generic local transport code were shared. Endpoint, credential and workload configuration was regenerated. The platform source was a **297-file working-tree snapshot including uncommitted development changes**, not a fresh clone of an already published Git tag. The later release clone check was a separate operation.

The original operators created all five cluster states and all four dev environment states: **nine state objects**. Both EFS mount-target resources stayed enabled. The missing emulator `DescribeMountTargetSecurityGroups` behavior was handled by a local read adapter using the groups supplied to actual create calls.

This run exposed a real startup-order defect: Service-creating add-ons could run after the ALB admission webhook registered but before its controller was ready. The failure was reproduced after correcting local setup inputs. Dependencies in `fluent-bit.tf` and `metrics_server.tf` were corrected, then a clean add-on apply confirmed that the controller became ready before those charts. The two implementation changes matched the working source; initialization normalized a lock file without changing provider versions.

The application commit was `a4657a6118f10e37d19f7e7a71ec2ab823d05908`. **Five image builds and five release jobs** built and deployed catalog, carts, checkout, orders and UI. All ten application/backing pods were ready, all three data claims bound, and the running images matched the fresh builds.

A first browser purchase changed the persisted order count from zero to one, with subtotal 190 and displayed total 205. Application log streams reached emulated CloudWatch. Terraform validation/formatting and seven existing lifecycle regressions passed after the correction.

The cold run still used explicit transports for EKS authentication, hosted build execution, registry addressing, load-balancer traffic, DNS and EFS. Local Docker mounts, container-runtime registry settings and service endpoints needed correction. TLS certificate verification was disabled only in the CloudWatch test overlay. VPN was excluded. This was a cold local installation test with real workloads, not a live AWS installation.

Evidence: `.eksplane/cold-start/evidence/result.json`, `source-fixes.json`, `startup-order-result.json`, `tested-source.json`, `first-purchase.json`, and the before/after add-on logs in that directory.

## 11. Final comparison with other platforms

The final comparison on **15 November 2026** exercised the same application journey in Eksplane, Kubefirst, AWS EKS Blueprints and Atmos. Each reached the defined finish line: five application services plus backing services in dev/staging, ten ready pods and three bound data claims per environment, separate credentials/data, working routes, retained orders and successful purchases after promotion.

Each built the same UI source revision, `89f662046366c54a64950ea65df334997f71eb0d`, and promoted its exact dev-tested image digest to staging without rebuilding. The shared application source was kept unchanged. Eksplane's fixture used a declared wrapper to write application values before the unchanged stock deployment commands.

Eksplane's lane recorded:

- Five cluster states and two `app_deploy` environment states: **seven states**.
- **13 successful local CodeBuild jobs**. Two earlier attempts failed on local Docker networking before compilation and passed after transport correction.
- The same UI manifest digest in dev and staging: `sha256:afec529c2acff7fa57f17fcff890c0957743f56a9583ed79de549ae0484f20ae`.
- Prior orders retained, disjoint environment order sets and verified secret values.
- Fluent Bit records from all five current application services in both environments, read back through the emulated CloudWatch API.
- No product implementation repair during that particular trial, after the earlier development and cold-install fixes.

The comparison used NFS CSI/server storage and Kind authentication transports. It did not repeat the stronger native EBS/EFS/authentication follow-ups described above. VPN, optional cache/event-routing tests, upgrades and teardown/recovery campaigns were outside **that comparison**, not absent from all earlier work.

Kubefirst exercised a configured GitLab/Argo/Kaniko/ChartMuseum/GitOps path with a manual staging gate. EKS Blueprints supplied an AWS foundation with separately assembled application GitOps/build steps. Atmos exercised configuration inheritance and native Helm/Kubernetes operations. These were different product boundaries, not four interchangeable installers.

The work was interleaved and agent-operated, with prior familiarity and debugging favoring Eksplane. Its roughly five-hour aggregate control-time record was not a human setup-time measurement. The comparison supported specific workflow distinctions, not a universal winner or a production-readiness ranking.

Evidence: `.eksplane/comparison/2026-11-15/report.md`, `comparison-results.json`, `eksplane/runtime-result.json`, `operator-actions.json`, `application-contract.json`, and `experiment.json`.

## 12. Release and documentation verification

The release work added Apache-2.0 licensing and the installation-to-first-application guide. The guide's 13 Bash snippets were syntax-checked, local documentation targets checked, five cluster input/backend pairs plus one application pair materialized and parsed in a temporary directory, paired build-project inputs merged and parsed, and the documented application values rendered through Helm. These checks did not execute the guide's real AWS provisioning commands.

The public `v0.1.0` tag at commit `838a88bfd154cdca9ae76f46ef2736deae506e67` was freshly cloned, with matching README, license and guide. This established release accessibility and contents, not another cold infrastructure installation.

## 13. What this evidence establishes, and what remains outside it

The recorded work establishes substantial local functional evidence for configuration-driven installation, application builds and delivery, actual application use, environment separation, persistent data, logs, failure handling, promotion and selected lifecycle operations. It also exercises real upstream AWS components against local backends, including paths that the earliest emulator reports could not complete.

The following remain outside that evidence or are deliberately narrower:

- A complete installation on real AWS, its account quotas and managed service provisioning behavior.
- Physical VPC/subnet/security-group isolation, managed EKS networking and availability-zone failure behavior.
- Hosted GitHub/CodeBuild authentication, scheduling, IAM and network behavior.
- Managed ECR image transport; actual registry publication was local.
- Managed ALB traffic, TLS listeners and connection-draining semantics.
- Managed EFS TLS/access-point data-plane enforcement and EBS cloud durability/hypervisor attachment.
- Universal IAM/STS correctness; local signed-token and policy tests covered the recorded identities/actions and negative cases.
- Managed cache replication/failover and encryption at rest; API metadata and local protocol behavior are different evidence.
- Public Route 53 propagation.
- VPN end-to-end operation, intentionally excluded from the main functional campaign.
- A full managed control-plane/node-version upgrade, whole-AWS-stack disaster recovery or complete paid-resource teardown campaign. Application upgrades and specific environment teardown/recreation were tested.
- RabbitMQ consumer processing, because the sample had no consumer.
- Every possible application, configuration combination, load level or long-duration reliability scenario.

Earlier blockers must be read with their follow-ups: ALB reconciliation, native CSI execution, signed Kubernetes authentication, web-identity exchange and CodeBuild deletion all received additional tests. Conversely, passing those targeted follow-ups does not remove their documented transport boundaries.

## 14. Evidence locations and preservation

The primary evidence resides in four local, Git-ignored collections:

| Collection | Contents |
| --- | --- |
| `.eksplane/review/` | Configuration checks, generic workloads, initial emulator attempts, retail tests and official local-agent results. |
| `.eksplane/rehearsal/` | Connected two-environment installation, delivery, failure injection, traffic, storage, native-component follow-ups, token exchange, lifecycle, caches and source-build promotion. |
| `.eksplane/cold-start/` | Fresh-install isolation, nine states, source correction, ten jobs and first-purchase evidence. |
| `.eksplane/comparison/2026-11-15/` | Four-platform protocol, source inventory, per-platform results and comparative assessment. |

Paths in this document identify retained local evidence; they are not promises that a public clone includes those files. Temporary workspaces from the original executions are not required to understand this account and are not assumed to still exist.

Raw collections contain test credentials, kubeconfigs, Terraform state, generated inputs, source copies and large execution logs. They remain ignored. This document preserves the detailed test account without publishing those private runtime artifacts. No test credentials, private signing keys or source-authentication tokens are included.
