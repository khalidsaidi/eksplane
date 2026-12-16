---
name: triage-failed-release
description: Finds where an Eksplane build or release stopped, why, and what to do next, from the CodeBuild phase and log or the deploy script's output. Use when an Eksplane image build, Helm release or CodeBuild project failed or timed out, when deploy_environment.sh refuses or cannot start a build, or when a release reported success but the application does not answer.
---

# Triage a failed build or release

Eksplane delivery has three places that can stop: the operator's `deploy_environment.sh`, the image project (`build-image` recipe) and the release project (`deploy-helm` recipe). Each guard in them prints a fixed message. This skill maps the failed phase and the first such message to the cause, says what exists afterwards (an image, a release, neither), and names the one next action.

Do not use it for Terraform plan or apply errors on the platform itself (`gate-plan` covers plans), or before anything has been run.

## Inputs to get

1. **What failed:** the deploy script, the image project, or the release project.
2. **The phase statuses** CodeBuild shows for that build (`PRE_BUILD`, `BUILD`, `POST_BUILD`, artifact upload).
3. **The log**, saved to a file outside the repository. On AWS the log group is `/aws/codebuild/<environment>/<project-key>`, for example `/aws/codebuild/dev/image`; the developer or operator copies it from CodeBuild. In the practice installation it is the output of `eksplane-lab build <project>`.

Ask the developer to remove secrets before saving a log. Do not ask for credentials, and do not fetch logs with their cloud identity unless they ask you to.

## Procedure

1. **Match the log.** `scripts/match_log.py` is in this skill's directory and needs only Python 3.

   ```bash
   python3 scripts/match_log.py /path/to/saved.log
   ```

   - Exit status 0: the line marked `FIRST` is the earliest guard that fired. Its cause and fix are printed; the full table is [decision-table.md](references/decision-table.md#messages). Go to step 4.
   - Exit status 1: no Eksplane guard fired. Continue with step 2.

2. **Place the failure by phase,** using [the phase table](references/decision-table.md#phases). The questions, in order:
   - Deploy script printed the error and no build exists: it is a script row.
   - Image project, no buildspec phase ran: the source could not be fetched.
   - Image project, `PRE_BUILD` failed: registry login or artifact input.
   - Image project, `BUILD` failed: `docker build`. Reproduce it locally with the recipe's own command: `docker build --file Dockerfile --tag local/app:triage .` in the application repository at the pinned commit (`git checkout <source_version>` in a clean worktree). The same error locally means the fix is in the repository.
   - Image project, `POST_BUILD` failed: the push was refused.
   - Image project, every phase succeeded and the build is still failed: artifact upload.
   - Release project, `PRE_BUILD` failed: runner image or cluster access.
   - Release project, `BUILD` failed: Helm. Go to step 3.
   - Release project succeeded and the application does not answer: go to step 3, then check the rollout rule in the last row of the phase table.

3. **Inspect the release.** These read the cluster and change nothing. They need a shell that can reach the private cluster endpoint (normally the bastion). Run them yourself only in a non-production shell that is already connected and when the developer asks; otherwise give them to the operator and read the output together.

   ```bash
   helm status <release> --namespace <environment>
   kubectl -n <environment> get deployments,pods,services
   kubectl -n <environment> logs -l app.kubernetes.io/instance=<release> --tail=100
   ```

   What each result means is in [decision-table.md](references/decision-table.md#reading-the-cluster). With `HELM_ATOMIC = "true"` Helm has already rolled the chart back, so the failing pods are gone: the cluster shows the previous release, and the evidence is the release log. To see the failing pods, watch the second command while the operator runs the release again in a non-production environment.

   When the pods are ready, confirm through the Service, as the operator would after any release:

   ```bash
   kubectl -n <environment> port-forward service/<release> 8080:80
   curl --fail http://127.0.0.1:8080<health-path>
   ```

4. **Decide the next action. Exactly one of:**
   - *The repository is wrong* (Dockerfile, chart, values): fix it there, prove it with `prepare-app-for-eksplane` step 5, commit, and pin a **new** commit and tag with `pin-release`. Do not reuse the failed tag.
   - *The pins or project variables are wrong:* correct the tfvars, check them with `pin-release` step 5, and have `app_deploy` applied before any project is started again.
   - *The platform or account is wrong* (runner image, registry permission, cluster access, missing Secret): it is the operator's. Give them the message, the phase and the row of the table.
   - *Nothing is wrong with the inputs* (a timeout on a slow start): raise `HELM_TIMEOUT` on the release project or add a `startupProbe`; then start only the release project again.

   After an image failure start only the image project again. Start the release project only after the image build reports SUCCEEDED; an image tag existing in the registry does not show that, because the artifact upload row fails after the push.

5. **Report:** the project and phase, the quoted message and its source file, what exists now, the single next action and who performs it.

## Done means

You named the phase; quoted the message exactly or stated that no known message was found; said whether an image and a release exist; and gave one next action with its owner. If a fix was made in the repository, its local proof passed.

## Failures in the triage itself

| Symptom | Cause | Fix |
|---|---|---|
| `match_log.py` exits 1 on a log that clearly failed | The failure is not an Eksplane guard: `docker build`, `docker push`, AWS CLI or Helm printed it. | Use the phase table; quote the tool's own last error line. |
| Several messages match | Later guards fired in a retry, or the file holds several builds. | Use the line marked `FIRST`; ask for one build's log if they conflict. |
| The developer has only "it failed" | No phase and no log. | Ask for the project, the phase statuses and the log. Do not guess from the symptom. |
| `Production changes require an operator at a terminal. Run this command yourself in an interactive shell.` | `deploy_environment.sh` (line 448) refuses `--execute` and `--start-codebuilds` for the `prod` cluster class when standard input is not a terminal. `deploy_cluster.sh` and `deploy_network.sh` print the same. | Not a fault. Give the operator the command. |
| `helm status` reports no release | With atomic rollback a failed first install is removed. | Read the release log; there is nothing in the cluster to inspect. |

## Never

- Never start, retry or stop a production build or apply, and never work around the terminal check with piped input or a pseudo-terminal.
- Never start the release project to "see if it works" while the image build is failed or unknown.
- Never suggest editing Terraform state, deleting the namespace, or deleting pods to make a release pass.
- Never repeat log lines other than the matched message; logs can hold tokens.
