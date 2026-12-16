# From a failed phase or a log line to the cause

Messages are quoted from the files named, as they are at Eksplane v0.5.1. `scripts/signatures.json` holds the same list in machine-readable form, and `scripts/match_log.py` searches a log for them.

## Phases

The phase names are CodeBuild's; the commands are the recipes'. "Exists now" is what the failure leaves behind, which decides whether a release may follow.

| Project | Phase statuses | What stopped | Exists now | Next action |
|---|---|---|---|---|
| image | no buildspec phase ran | CodeBuild could not fetch `source_version`: the commit is not on the remote, the SHA is mistyped, or CodeBuild's GitHub access is not authorized in this account and region | no image, no release | Push the commit or correct both `source_version` pins; the operator authorizes source access. Eksplane does not create source credentials. |
| image | `PRE_BUILD` failed, a message from the table below | a guard in the recipe | no image | The fix in the message's row |
| image | `PRE_BUILD` failed, no known message | `aws ecr get-login-password ... \| docker login`, or `aws codeartifact get-package-version-asset` when `ARTIFACT_ASSET` is set | no image | Operator: the build role's registry or CodeArtifact permission, and whether the repository named in `IMAGE_REPOSITORY` exists in that region |
| image | `PRE_BUILD` succeeded, `BUILD` failed | `docker build --file "${DOCKERFILE:-Dockerfile}" --tag "$IMAGE_REPOSITORY:$IMAGE_TAG" "${BUILD_CONTEXT:-.}"` | no image: `post_build` begins with `test "${CODEBUILD_BUILD_SUCCEEDING:-0}" = "1"` and stops before `docker push` | Reproduce locally at the pinned commit; fix the repository; pin a new commit and tag |
| image | `BUILD` succeeded, `POST_BUILD` failed | `docker push "$IMAGE_REPOSITORY:$IMAGE_TAG"` was refused | the tag never appears in the registry | Operator: the repository exists in that region and the build role may push to it |
| image | phases succeeded, artifact upload failed | the project has `artifacts.type = "S3"` and the bucket in `artifacts.location` is missing or not writable | **the image tag exists**, but the build is failed and no `image.json` receipt is stored | Do not release on the tag's existence. Operator fixes the bucket; start the image project again |
| release | `PRE_BUILD` failed, a message from the table below | a guard in the recipe | nothing changed in the cluster | The fix in the message's row |
| release | `PRE_BUILD` failed right after the guards | `command -v helm`: the runner image has no Helm | nothing changed | Operator supplies a runner image with AWS CLI and Helm 3.12 or newer |
| release | `PRE_BUILD` failed at the end | `aws eks update-kubeconfig --name=... --region=...`: the cluster name, region or `EKS_KUBECTL_ROLE_ARN` is wrong or not permitted | nothing changed | Leave those three variables as `AUTO`; operator checks the role mapping |
| release | `PRE_BUILD` succeeded, `BUILD` failed | `helm upgrade --install --namespace="$NAMESPACE" --wait --timeout="${HELM_TIMEOUT:-10m}" ...` failed or timed out | with `HELM_ATOMIC = "true"`: Helm rolled back and the running release is unchanged. Without it: a failed revision is left in place | Read the Helm error; inspect the cluster as in the next section |
| release | succeeded, application not serving | `--wait` was satisfied without a serving pod: one replica with `maxUnavailable: 1`, or no readiness probe | the new release is live | Run `prepare-app-for-eksplane` step 5 on the repository; its render check reports both conditions |

Eksplane breaks delivery on purpose at six points before every merge (source, build, registry, artifact upload, artifact download, deploy) and checks that the failure is reported at that point, nothing is published or triggered past it, and what was running keeps running. A failed build or release therefore does not by itself call for a rollback.

## Messages

### Image project (`deployment/buildspecs/build-image.yml`, phase `pre_build`)

| Message | Cause | Fix |
|---|---|---|
| `IMAGE_REPOSITORY: Set the complete ECR repository URI` | The image project has no IMAGE_REPOSITORY environment variable, or it is empty. | Set IMAGE_REPOSITORY to the full ECR URI on both projects. Fix the value in the environment's app_deploy tfvars, apply app_deploy, then start the project again. |
| `IMAGE_TAG: Set the release tag` | The image project has no IMAGE_TAG environment variable, or it is empty. | Set the same IMAGE_TAG on both projects. Fix the value in the environment's app_deploy tfvars, apply app_deploy, then start the project again. |
| `Set a private ECR repository URI, including its repository path.` | IMAGE_REPOSITORY is a registry host with no repository name after the slash. | Append the repository name: <account>.dkr.ecr.<region>.amazonaws.com/<name>. Fix the value in the environment's app_deploy tfvars, apply app_deploy, then start the project again. |
| `IMAGE_REPOSITORY must target a private ECR registry.` | The host part of IMAGE_REPOSITORY is not a private ECR registry host, so the recipe refuses to send a registry credential to it. | Use the ECR URI of the repository created for the application. Fix the value in the environment's app_deploy tfvars, apply app_deploy, then start the project again. |
| `Set <SETTING> for artifact input.` | ARTIFACT_ASSET is set, which turns on CodeArtifact input, but the setting named in the message is missing. | Supply every artifact setting (ARTIFACT_DOMAIN, ARTIFACT_REPOSITORY, ARTIFACT_FORMAT, APP_PACKAGE, ARTIFACT_VERSION, ARTIFACT_OUTPUT), or remove ARTIFACT_ASSET if the Dockerfile needs no published artifact. Fix the value in the environment's app_deploy tfvars, apply app_deploy, then start the project again. |
| `Set ARTIFACT_NAMESPACE for <format> input.` | ARTIFACT_FORMAT is maven, swift or generic, and those formats need ARTIFACT_NAMESPACE. | Add ARTIFACT_NAMESPACE to the image project. Fix the value in the environment's app_deploy tfvars, apply app_deploy, then start the project again. |

### Release project (`deployment/buildspecs/deploy-helm.yml`, phase `pre_build`)

| Message | Cause | Fix |
|---|---|---|
| `EKS_CLUSTER_NAME: Set EKS_CLUSTER_NAME` | The release project has no EKS_CLUSTER_NAME environment variable. | Add { name = "EKS_CLUSTER_NAME", value = "AUTO" } as in deployment/examples/build-project.tfvars.example. Fix the value in the environment's app_deploy tfvars, apply app_deploy, then start the project again. |
| `CLUSTER_REGION: Set CLUSTER_REGION` | The release project has no CLUSTER_REGION environment variable. | Add { name = "CLUSTER_REGION", value = "AUTO" }. Fix the value in the environment's app_deploy tfvars, apply app_deploy, then start the project again. |
| `NAMESPACE: Set NAMESPACE` | The release project has no NAMESPACE environment variable. | Add { name = "NAMESPACE", value = "AUTO" }. Fix the value in the environment's app_deploy tfvars, apply app_deploy, then start the project again. |
| `RELEASE_NAME: Set RELEASE_NAME` | The release project has no RELEASE_NAME environment variable. | Set RELEASE_NAME to the application's release name. Fix the value in the environment's app_deploy tfvars, apply app_deploy, then start the project again. |
| `HELM_CHART: Set an application chart path or OCI reference` | The release project has no HELM_CHART environment variable. | Set HELM_CHART to the chart path inside the application repository (charts/workload in the example) or an OCI reference. Fix the value in the environment's app_deploy tfvars, apply app_deploy, then start the project again. |
| `IMAGE_REPOSITORY: Set IMAGE_REPOSITORY` | The release project has no IMAGE_REPOSITORY environment variable. | Set the same IMAGE_REPOSITORY as the image project. Fix the value in the environment's app_deploy tfvars, apply app_deploy, then start the project again. |
| `IMAGE_TAG: Set IMAGE_TAG` | The release project has no IMAGE_TAG environment variable. | Set the same IMAGE_TAG as the image project. Fix the value in the environment's app_deploy tfvars, apply app_deploy, then start the project again. |

### Workload chart (`deployment/charts/workload/templates/`), printed by Helm in the release project's `build` phase or by a local render

| Message | Cause | Fix |
|---|---|---|
| `kind must be Deployment or StatefulSet` | deploy.values.yaml sets kind to something else. | Set kind to Deployment or StatefulSet in the application repository, commit, and pin a new release. |
| `volumeClaimTemplates requires kind: StatefulSet` | deploy.values.yaml supplies volumeClaimTemplates while kind is Deployment. | Set kind: StatefulSet, or remove volumeClaimTemplates and mount an existing claim through volumes. |
| `image.repository is required` | The chart was rendered without image.repository. The release recipe always passes it, so this appears in local renders. | Pass --set-literal image.repository=<repository> when rendering locally. |
| `image.tag is required` | The chart was rendered without image.tag. | Pass --set-literal image.tag=<tag> when rendering locally. |
| `ingress requires service.enabled` | ingress.enabled is true while service.enabled is false. | Enable the Service, or disable ingress. |
| `ingress.hosts must be supplied` | ingress.enabled is true and ingress.hosts is empty. | List the host names under ingress.hosts. |
| `migration.image is required when migrations are enabled` | migration.enabled is true and migration.image is empty. | Set migration.image, or disable migrations. |

### Deploy script (`aws/terraform/deploy_environment.sh`)

| Message | Cause | Fix |
|---|---|---|
| `Production changes require an operator at a terminal. Run this command yourself in an interactive shell.` | The cluster class is prod, the command has --execute or --start-codebuilds, and standard input is not a terminal. The script exits with status 2 by design. | Stop. Give the operator the exact command to run in their own interactive shell. Do not pipe input or emulate a terminal. |
| `Unable to read CodeBuild projects from the selected environment state.` | terraform output -json codebuild_project_arns failed for environments/app_deploy with that environment's backend file: app_deploy has not been applied for this environment and region, or the backend file points at another state. | Apply app_deploy for the environment first, and check the bucket and key in its -backend.hcl file. |
| `No CodeBuild projects are managed by the selected environment state.` | The applied state has an empty project map: codebuild_projects is still {} in the applied tfvars. | Replace codebuild_projects = {} with the paired projects, apply app_deploy, then start the image project. |
| `Project state does not match the selected region and current AWS account` | The project ARNs in the state name another region or account than --region and the current AWS identity. | Select the AWS profile of the account that owns the environment and pass the environment's own --region. |
| `Invalid CodeBuild project ARN` | The codebuild_project_arns output of the state is not a map of project ARNs. | Apply app_deploy again from this checkout so the output is rewritten. If the message stays, report it to the platform maintainer; do not edit state. |
| `✗ Failed to start build for <project>` | aws codebuild start-build failed for that project. The script discards the AWS error text. | The operator checks that their identity may start that project and that the project still exists, then selects it again. |
| `--start-codebuilds cannot be combined with --dry-run or --destroy.` | --start-codebuilds was passed together with --dry-run or --destroy. | Run --start-codebuilds on its own. |
| `Unconfigured target: <component>/<class>/<environment>/<region> (...)` | The component has no config/<class>/<environment>/<region>/ directory for the selected target. | Copy that target's .example pair, fill it in, and run the script again. |
Bash prints the first group of each recipe as `<script>: line N: <VARIABLE>: <message>`; match on the part from the variable name onward.

## Reading the cluster

`helm status <release> --namespace <environment>`

| Result | Meaning | Next |
|---|---|---|
| status `deployed`, revision unchanged from before the release | The release failed and Helm rolled back (atomic), or the release never reached Helm | The cause is in the release log, not in the cluster |
| status `deployed`, new revision | Helm considers the release done | If the application does not answer, look at the pods and the rollout rule |
| status `failed` | The release failed and `HELM_ATOMIC` was not `true`; the failed revision is in place | Look at the pods now, before anyone retries; the operator decides whether to release the previous pins again |
| status starting with `pending` | A release is still running, or its job was stopped mid-way | Wait for the CodeBuild build to finish; if none is running, it is the operator's to resolve |
| no release found | Never installed, or a failed first install was removed by atomic rollback | Read the release log |

`kubectl -n <environment> get deployments,pods,services`

| Pod state | Meaning | Whose fix |
|---|---|---|
| `ImagePullBackOff` or `ErrImagePull` | No image has the pinned `IMAGE_REPOSITORY:IMAGE_TAG`: the image build failed or was not run, or the two projects name different pins | `pin-release` step 5; then image project before release project |
| `CrashLoopBackOff` | The process starts and exits | Read the pod log; usually missing configuration. Fix in the repository or in the operator's `application_secrets` and `config_maps` |
| `CreateContainerConfigError` | A Secret or ConfigMap named in the values does not exist in the namespace | Operator adds it to `application_secrets` or `config_maps` and applies `app_deploy`; or correct the name in `deploy.values.yaml` |
| `Running` but not ready until the timeout | The readiness probe fails: wrong port or path, or the process binds `127.0.0.1` | `prepare-app-for-eksplane` steps 1 and 5 |
| `Pending` | No node can take the pod, or a volume claim is unbound | Operator: capacity or the storage inputs |
| a `<release>-migration` pod in `Error` | The migration Job failed, which fails the release. Failed jobs are kept; successful ones are deleted | Read that pod's log. Data the migration already changed is not rolled back |
| Deployment ready, Service present | The rollout is complete | Confirm with the port-forward and `curl --fail` |

`kubectl -n <environment> logs -l app.kubernetes.io/instance=<release> --tail=100` selects pods by the label the workload chart sets. An own chart may label differently; read the label from the Deployment's selector.
