---
name: pin-release
description: Pins an Eksplane release to one commit and one image tag, or promotes a tested release to another environment, and checks the pins locally before anything is applied. Use when someone asks to cut, ship, release, roll out or promote an application version on Eksplane, to update source_version or IMAGE_TAG in codebuild_projects, or when a build and a release disagree about which image to deploy.
---

# Pin or promote a release

An Eksplane release is two CodeBuild projects in the environment's `app_deploy` tfvars: one with `buildspec_template = "build-image"` that builds and pushes an image, one with `buildspec_template = "deploy-helm"` that deploys it. Nothing links them at run time. They agree only if both name the same `source_version`, `IMAGE_REPOSITORY` and `IMAGE_TAG`. This skill derives those three values from the application repository, writes them, and checks them with a bundled script before the operator applies anything.

Do not use it to prepare an application that has never been released (`prepare-app-for-eksplane` first), to review the Terraform plan (`gate-plan`), or to diagnose a release that already failed (`triage-failed-release`).

## Inputs to read

- The application repository: `HEAD`, its remotes, its tags.
- The environment's tfvars in the Eksplane checkout: `aws/terraform/environments/app_deploy/config/<class>/<environment>/<region>/<class>-<environment>-<region>.tfvars`. It is Git-ignored and can hold account IDs. If the developer does not have it, the operator does; produce the block for them instead (step 4).
- For a promotion: the tfvars of the environment where the release was tested.

## Procedure

1. **New release or promotion?**
   - Promotion: the exact commit was already built, released and checked in another environment, and nothing in the repository changed since. Only the destination's release project changes. Go to step 6.
   - Anything else is a new release, including a change to `deploy.values.yaml` alone: the release project reads the chart and values from `source_version`, and both projects must name the same commit.

2. **Read the commit, in the application repository.** Each check has a stop condition.

   ```bash
   git status --porcelain
   git rev-parse HEAD
   git branch -r --contains HEAD
   git cat-file -e HEAD:Dockerfile && git cat-file -e HEAD:deploy.values.yaml
   git tag --points-at HEAD
   ```

   - `git status --porcelain` prints anything: stop. CodeBuild clones the commit; uncommitted work is not in it. Ask the developer to commit or stash.
   - `git branch -r --contains HEAD` prints nothing: the commit is not on the remote. Stop and ask the developer to push. A build of a commit the remote does not have fails before any build step, with no image and no release.
   - `git cat-file -e` fails: the file exists in the working tree but not in the commit (or lives elsewhere; then the project needs `DOCKERFILE`, `BUILD_CONTEXT` or `HELM_VALUES_FILE`). Check the chart path the same way, for example `HEAD:charts/workload/Chart.yaml`.
   - Use the full 40-character SHA from `git rev-parse HEAD`. Never a branch name or a short SHA: the two projects fetch at different times, and a branch can move between them.

3. **Choose the image tag.** It must be new for this commit and identical in both projects.
   - If the current `IMAGE_TAG` in the tfvars follows a scheme the team keeps (a counter such as `release-001`, a version), continue that scheme and confirm the next value with the developer.
   - Otherwise derive it from the commit: `release-` plus the first 12 characters of the SHA. A tag derived from the commit cannot collide with another commit's tag and tells the operator what is running.
   - If `git tag --points-at HEAD` printed a release tag, prefer it.
   - Never reuse the tag currently pinned in any environment file you can read. A reused tag makes it impossible to tell which build an environment is running.

4. **Write the pins.**
   - With the tfvars at hand: change `source_version` and `IMAGE_TAG` in both projects. If `codebuild_projects = {}` is still there, **replace** that line with the block in [release-block.md](references/release-block.md); never add a second `codebuild_projects` assignment.
   - Without the tfvars: fill the block in [release-block.md](references/release-block.md), save it to a temporary file outside both repositories, check it in step 5, and hand it to the operator.
   - `IMAGE_REPOSITORY` must be the ECR URI in the environment's region. Leave `AUTO` only where the block has it.

5. **Check the pins.** `scripts/check_release_pins.py` is in this skill's directory; it needs only Python 3 and reads nothing but the file.

   ```bash
   python3 scripts/check_release_pins.py <tfvars> --region <region> \
     --expect-commit <full-sha> --expect-tag <tag> --strict
   ```

   When the map holds more than one application, add `--projects <build-key>,<release-key>`; without it the pair is not compared. Exit status 0 and a last line `OK` are required. Fix every `ERROR` and every `WARNING`; the meaning of each is in [release-block.md](references/release-block.md). Go to step 7.

6. **Promotion.** In the destination tfvars set the release project's `source_version`, `IMAGE_REPOSITORY` and `IMAGE_TAG` to the tested environment's values. Do not change or start the destination's image project. Then:

   ```bash
   python3 scripts/check_release_pins.py <destination-tfvars> --region <region> \
     --promote-from <tested-tfvars> --strict
   ```

   If the destination is in another account or region than the registry, `--strict` fails on the region warning. That is a decision for the operator (the destination's nodes must be able to pull from that registry); report it and rerun without `--strict` only when they confirm.

7. **Hand over.** Give the operator, in this order, and do not run the production ones:
   1. Preview, then apply `app_deploy` for the environment: `bash aws/terraform/deploy_environment.sh --cluster-env <class> --region <region> --environments <environment> --component app_deploy`, then the same with `--execute`. Applying only updates the project definitions; it starts nothing.
   2. New release: `bash aws/terraform/deploy_environment.sh --cluster-env <class> --region <region> --environments <environment> --start-codebuilds`, selecting **only** the image project. Wait for CodeBuild to report SUCCEEDED. Then the same command selecting **only** the release project. Selecting both does not order them.
   3. Promotion: the same command, selecting only the release project.

   Report the commit, the tag, the file changed and the script's output.

## Done means

The script exited 0 with `OK` under `--strict` (or the operator accepted a named warning); the commit is on the remote and contains the Dockerfile, chart and values; the tag is new; and the developer has the ordered commands. You have not applied, started or pushed anything.

## Failures

| Symptom | Cause | Fix |
|---|---|---|
| `assigned more than once (lines N, M); merge the values into one assignment` | The block was appended under the original `codebuild_projects = {}`. Terraform rejects the file. | Delete the empty assignment so one remains. |
| `<a> and <b> use different source_version` / `IMAGE_REPOSITORY` / `IMAGE_TAG` `; the release deploys the image the build pushed, so they must match` | Only one of the two projects was edited. The release would deploy an older image, or fail to pull one that was never built. | Set the same value in both; rerun the script. |
| `<VAR> = AUTO is not resolved; AUTO works only for ...` | `AUTO` was written on a variable the platform does not fill, such as `IMAGE_TAG` or `RELEASE_NAME`. The job would receive the literal text `AUTO`. | Write the real value. |
| `IMAGE_REPOSITORY must be a private ECR URI (...)` | A Docker Hub or other registry name, or a URI without the repository path. The image recipe refuses it before logging in. | Use `<account>.dkr.ecr.<region>.amazonaws.com/<name>`. |
| `IMAGE_REPOSITORY is in <x> but this environment is in <y>` | The example's `us-east-1` URI was kept, or the registry really is elsewhere. | Use the repository created in the environment's region, or have the operator confirm the cross-region pull. |
| `source_version is '...' but the commit to release is '...'` | The file still pins the previous release. | Step 4 was not saved, or the wrong environment file was edited. |
| `placeholder left from the example: REPLACE_WITH_...` | A value from the example block was not filled in. | Fill it; runner images come from the operator. |
| `Not valid HCL: line N: ...` and exit status 2 | A syntax error, or the file uses functions or heredocs, which this script does not read. | Fix the syntax; for expression-based files ask the operator to run `terraform validate` instead and compare the pins by eye. |

## Never

- Never rebuild for a promotion, and never start the destination's image project.
- Never run `--execute` or `--start-codebuilds` against the `prod` cluster class. The script refuses without a terminal; give the operator the command.
- Never push, tag or commit in the application repository unless the developer asks.
- Never print the tfvars file. Quote only the three pins and the lines the script names.
