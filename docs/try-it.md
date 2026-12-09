# Try Eksplane without an AWS account

You can install the whole platform on one Linux machine, or in a GitHub Codespace, and use it: a private cluster with its add-ons, two environments, build and release pipelines, and a five-service sample shop taking orders. Nothing is created in AWS and nothing is billed.

What is real and what is stood in for: Kubernetes, the controllers, the builds, the Helm releases and the application are real. AWS's own services are answered by an emulator, and a few AWS-managed behaviours cannot be shown locally; the [limits are listed here](../tests/integration/README.md#local-adapters-and-their-limits).

## Pick a way in

| You want to | Run | Takes | Needs |
| --- | --- | --- | --- |
| Check the configuration, Terraform and charts | `bash tests/integration/run.sh contracts` | about 10 minutes | Docker |
| Use the platform yourself: open the shop, run the deploy scripts, release your own application | `bash tests/integration/run.sh practice` | about 45 minutes to start, then stays up | the machine below |
| See every check pass, start to finish | `bash tests/integration/run.sh all` | about 70 minutes | the machine below |

**The machine.** Linux x86-64 (WSL2 works) with Docker, 4 CPUs, 16 GiB of memory and 70 GiB of free disk. Those are the sizes the full run has passed on; a first run also downloads and compiles a good deal. The kernel settings it needs are checked before anything starts, each with the command that fixes it; they are listed in [the full instructions](../tests/integration/README.md#machine-prerequisites).

**No suitable machine?** Open the repository in a GitHub Codespace (Code → Codespaces → Create codespace on main, 4-core machine). It prepares itself on start; then run the same commands in its terminal. The shop's addresses appear under the Ports tab.

```bash
git clone https://github.com/khalidsaidi/eksplane.git
cd eksplane
bash tests/integration/run.sh practice
```

## The practice environment

When it reports that it is ready:

- **Open the shop.** `http://localhost:18080` is `dev` and `http://localhost:18081` is `staging`. Add something to the cart and check out; the order is stored in that environment's database.
- **Step in as the operator.** `bash tests/integration/run.sh shell` opens a shell in the installation's checkout with the AWS CLI, kubectl, Helm and the deploy scripts already pointed at it. Try `kubectl get pods -A`, `aws eks list-clusters`, or `helm list -n dev`.
- **Make a change the way you would on AWS.** Edit an environment's configuration and apply it with the deploy script. The file is `aws/terraform/environments/app_deploy/config/non-prod/dev/us-west-2/non-prod-dev-us-west-2.tfvars`; preview with `bash aws/terraform/deploy_environment.sh --cluster-env non-prod --region us-west-2 --environments dev --component app_deploy`, then add `--execute`.
- **Run a build or a release.** `eksplane-lab build dev-ui-image` runs that CodeBuild project with AWS's own local build agent, and `eksplane-lab build dev-ui-release` releases it. On AWS the deploy script's `--start-codebuilds` does this; the emulator cannot run builds itself, so the practice environment runs them for you.
- **Stop.** `bash tests/integration/run.sh stop`, then the `clean` command it prints.

Everything inside uses credentials generated for that run. They work only against the emulator in that container and are kept in its memory, not in the results folder.

## Release your own application

Start the practice environment with your application's folder, which must be a Git repository with a `Dockerfile`:

```bash
bash tests/integration/run.sh practice ~/code/myapp
bash tests/integration/run.sh shell -- eksplane-lab onboard myapp --port 8080
bash tests/integration/run.sh shell -- eksplane-lab open dev service/myapp
```

`onboard` does what the [getting-started guide](getting-started.md#4-prepare-your-application) describes for AWS: it creates the image repository, adds an image project and a release project for your application to `dev`'s configuration, applies it with the deploy script, builds the image and releases it. It prints the configuration it added, which is what you would use on AWS with your Git URL in place of the local folder. `open` then shows your application at `http://localhost:18090`.

If your repository has no Helm chart, the platform's [workload chart](../deployment/charts/workload/README.md) and a minimal values file are supplied for the run; on AWS you copy that chart into your repository. Use `--chart` and `--values` for your own.

## On GitHub's runners

The full run also works as a GitHub Actions job with no secrets: it is the `Integration lab` workflow, which runs on every change to the platform. To run it on your own copy, fork the repository, enable Actions on the fork, and start the workflow from the Actions tab. Keep the fork public: GitHub gives private repositories a smaller runner (2 CPUs, 7 GB) on which the run does not fit. The job summary lists each stage and the result file is attached to the run, together with screenshots of a purchase in each environment.
