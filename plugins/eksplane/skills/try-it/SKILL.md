---
name: try-it
description: Run Eksplane without an AWS account - the whole platform and a sample shop on one Linux machine or a GitHub Codespace - then practise on it. Use when someone wants to try, demo, evaluate, sandbox or test-drive Eksplane, see it working before installing, rehearse a deploy or a configuration change safely, or build and release their own application before touching AWS.
---

# Try Eksplane, and practise on it

The repository can install the whole platform on one machine: a private cluster with its add-ons, a `dev` and a `staging` environment, build and release pipelines, and a five-service sample shop. Kubernetes, the builds, the releases and the application are real; AWS's own services are answered by an emulator. Nothing is created in AWS and nothing is billed, so here you may run every step yourself, including the ones that need the operator on a real installation. Read `docs/try-it.md` first.

## 1. Check the machine

Ask the hosted `try_eksplane` tool which route fits, giving it the user's system, memory, free disk, CPU count and whether Docker is installed. With the `eksplane-local` plugin, `trial_preflight` reads this machine and returns the command that fixes each shortfall; the user runs any `sudo` command themselves.

If the machine is not suitable, the route is a GitHub Codespace on the repository (it prepares itself), or the Docker-only check: `bash tests/integration/run.sh contracts` (about 10 minutes).

## 2. Start it

```bash
bash tests/integration/run.sh practice                 # the platform and the sample shop
bash tests/integration/run.sh practice /path/to/app    # the same, with the user's application available to release
```

It takes about 45 minutes to be ready. Run it in the background, tell the user how long it will take, and follow progress from the stage names it prints or with `read_trial_result`. Do not start a second one while the first is running. If it stops, `read_trial_result` (or `explain_trial_result` with the run's `result.json`) names the stage, the likely cause and the fix.

## 3. Show it working

- The shop: `http://localhost:18080` is `dev`, `http://localhost:18081` is `staging`. Suggest the user adds something to the cart and checks out.
- One command inside: `bash tests/integration/run.sh shell -- <command>`. It runs in the installation's checkout with the cloud and cluster command-line tools and the deploy scripts already pointed at the practice installation. Use it to list the cluster's nodes, the workloads in `dev`, and the releases.
- What the checks prove, in plain words: the `what_is_tested` tool.

## 4. Practise a change

Follow the `deploy` skill exactly as on a real installation, but run each command through `bash tests/integration/run.sh shell -- ...`:

1. Edit `dev`'s configuration under `aws/terraform/environments/app_deploy/config/non-prod/dev/us-west-2/` (inside the practice environment; your own checkout is not changed).
2. Preview with the deploy script, then run it with `--execute --auto-approve`.
3. Builds and releases: `eksplane-lab build dev-ui-image`, then `eksplane-lab build dev-ui-release`. On AWS the deploy script's `--start-codebuilds` does this.
4. Verify in the cluster, and show the user the result in the shop.

Break something on purpose if the user wants to see a failure: a release with a tag that does not exist fails and leaves the running shop untouched.

## 5. Release the user's own application

The application folder must be a Git repository with a `Dockerfile`, and the practice environment must have been started with it (step 2).

```bash
bash tests/integration/run.sh shell -- eksplane-lab onboard <folder-name> --port <port the container listens on>
bash tests/integration/run.sh shell -- eksplane-lab open dev service/<folder-name>
```

`onboard` creates the image repository, adds an image project and a release project to `dev`'s configuration, applies it, builds and releases. Show the user the configuration it prints: that is what they will add on AWS, with their Git URL as `repository_url`. Then the application is at `http://localhost:18090`. Options: `--dockerfile`, `--context`, `--chart`, `--values`. Without a chart of its own the application gets the platform's workload chart; on AWS the user copies that chart into their repository (see the `onboard-app` skill).

## 6. Stop

`bash tests/integration/run.sh stop`, then the `clean` command it prints. Tell the user what was proven here and what was not: the emulator stands in for AWS, so limits, quotas, IAM enforcement by AWS itself and managed load balancers are not exercised. The next step on a real account is the `setup` skill.

## Rules

- Everything above acts only on the practice installation. The rules of the other skills still hold for the user's real configuration and accounts: never run `--execute` against `prod`, and never apply to a real account without the user's approval.
- Never present a practice result as proof about the user's AWS account.
