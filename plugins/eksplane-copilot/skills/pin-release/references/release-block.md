# The paired projects and the rules the script applies

## The block

Adapted from `deployment/examples/build-project.tfvars.example` at Eksplane v0.5.1. The map keys (`image`, `release`) are the caller's choice; the platform names the CodeBuild projects `<environment>-<key>`. Angle brackets mark what you fill in; everything else stays as written.

```hcl
codebuild_projects = {
  image = {
    create                    = true
    repository_url            = "<https URL of the application repository>"
    source_version            = "<full 40-character commit SHA>"
    buildspec_template        = "build-image"
    privileged_mode           = true
    compute_type              = "BUILD_GENERAL1_SMALL"
    image                     = "<runner image with Docker and AWS CLI, from the operator>"
    timeout_in_minutes        = 30
    queued_timeout_in_minutes = 60
    environment_variables = [
      { name = "ARTIFACT_REGION", value = "AUTO" },
      { name = "IMAGE_REPOSITORY", value = "<account>.dkr.ecr.<region>.amazonaws.com/<name>" },
      { name = "IMAGE_TAG", value = "<release tag>" }
    ]
  }
  release = {
    create                    = true
    repository_url            = "<same URL>"
    source_version            = "<same SHA>"
    buildspec_template        = "deploy-helm"
    compute_type              = "BUILD_GENERAL1_SMALL"
    image                     = "<runner image with Helm 3.12+ and AWS CLI, from the operator>"
    timeout_in_minutes        = 30
    queued_timeout_in_minutes = 60
    environment_variables = [
      { name = "EKS_CLUSTER_NAME", value = "AUTO" },
      { name = "EKS_KUBECTL_ROLE_ARN", value = "AUTO" },
      { name = "CLUSTER_REGION", value = "AUTO" },
      { name = "NAMESPACE", value = "AUTO" },
      { name = "RELEASE_NAME", value = "<release name>" },
      { name = "HELM_CHART", value = "charts/workload" },
      { name = "HELM_VALUES_FILE", value = "deploy.values.yaml" },
      { name = "IMAGE_REPOSITORY", value = "<same URI>" },
      { name = "IMAGE_TAG", value = "<same tag>" },
      { name = "HELM_ATOMIC", value = "true" }
    ]
  }
}
```

For a promotion target that never builds, keep only the `release` project.

Optional variables the recipes read: `DOCKERFILE` and `BUILD_CONTEXT` on the image project (defaults `Dockerfile` and `.`), `HELM_TIMEOUT` on the release project (default `10m`). `HELM_ATOMIC = "true"` makes Helm roll the chart back when the release fails; it does not undo changes the application made to its data.

## What each pin does

| Pin | Read by | If the two projects differ |
|---|---|---|
| `source_version` | CodeBuild, to fetch the repository. The image project builds the Dockerfile from it; the release project reads the chart and `deploy.values.yaml` from it. | The image is built from one commit and deployed with another commit's chart and values. |
| `IMAGE_REPOSITORY` | The image project pushes to it; the release project passes it to Helm as `image.repository`. | The release names a repository the build never pushed to. |
| `IMAGE_TAG` | Pushed by the image project; passed to Helm as `image.tag`. | The release deploys an older image that has that tag, or fails because no image has it. |

`AUTO` is resolved by the platform only for `EKS_CLUSTER_NAME`, `EKS_KUBECTL_ROLE_ARN`, `CLUSTER_REGION`, `ARTIFACT_REGION`, `ECR_REGISTRY`, `NAMESPACE` and `ENVIRONMENT`.

## Rules in `scripts/check_release_pins.py`

Rules 1 to 6 and the placeholder warnings use the wording of Eksplane's own checker (`mcp-server/src/eksplane_mcp/core.py`), so a message means the same thing wherever it is seen. Rules 7 to 9 exist only in this script.

| # | Level | Message | Checked on |
|---|---|---|---|
| 1 | error | `assigned more than once (lines ...); merge the values into one assignment` | every top-level name in the file |
| 2 | error | `<VAR> = AUTO is not resolved; AUTO works only for ...` | every environment variable of every project |
| 3 | error | `IMAGE_REPOSITORY must be a private ECR URI (<account>.dkr.ecr.<region>.amazonaws.com/<name>)` | every project that sets it |
| 4 | warning | `IMAGE_REPOSITORY is in <region> but this environment is in <region>` | when the region is known: `--region`, else `aws_region` in the file, else the `config/<class>/<environment>/<region>/` directory |
| 5 | error | `build-image needs privileged_mode = true to run Docker` | every `build-image` project |
| 6 | error | `<build> and <release> use different <pin>; the release deploys the image the build pushed, so they must match` | the map's only `build-image` and only `deploy-helm` project, or the pair named with `--projects` |
| | warning | `placeholder left from the example: ...`, `example AWS account ID: ...`, `example domain: ...` | every string under `codebuild_projects` |
| 7 | warning | `source_version '...' is not a full 40-character commit SHA; ...` | build and release projects |
| 8 | error | `source_version is '...' but the commit to release is '...'`, `IMAGE_TAG is '...' but the release tag is '...'` | with `--expect-commit`, `--expect-tag` |
| 9 | error | `<pin> is '...' but <file> released '...'; promotion deploys the image that was tested, without rebuilding it` | with `--promote-from` |

Rule 6 is skipped, here and in the original, when the map holds two or more builds or releases. With several applications in one map always pass `--projects`.

`--strict` turns warnings into a failing exit status. Exit status: 0 nothing to fix, 1 errors (or warnings with `--strict`), 2 the file cannot be read or parsed. `--json` prints the same result as JSON.

The script reads literal tfvars: strings, numbers, booleans, lists and maps, with `#`, `//` and `/* */` comments. It does not evaluate functions or heredocs and says so with exit status 2. It never contacts AWS, so it cannot tell whether the commit, the repository or the tag exist; step 2 of the skill covers the commit, and the operator covers the registry.
