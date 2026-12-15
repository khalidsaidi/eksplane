# Changelog

What changed for people who run Eksplane. Upgrade steps are in [docs/upgrading.md](docs/upgrading.md). Releases before v0.4.0 are described on the [releases page](https://github.com/khalidsaidi/eksplane/releases).

## v0.5.1

- Hosted plugin and setup URLs identify the distribution channel. Existing unlabelled connections continue to work.
- Website measurements use fixed categories without a browser fingerprint. Local usage reporting is off by default and requires an explicit command-line option. See [privacy](https://eksplane.xyz/privacy/).

## v0.5.0

**A practice installation you can use**

- `bash tests/integration/run.sh practice` installs the platform and the sample shop and keeps them running. The shops answer on `localhost`; `run.sh shell` opens a shell inside with the AWS CLI, kubectl, Helm and the deploy scripts pointed at it; `run.sh stop` ends it.
- Inside, `eksplane-lab build PROJECT` runs a build or a release, and `eksplane-lab onboard NAME` takes an application of your own from a folder with a Dockerfile to a served page, through the same build and release projects you would configure on AWS.
- It runs in a GitHub Codespace: the repository's Codespace configuration prepares the kernel modules, disk and permissions the run needs.
- New guide: [Try Eksplane without an AWS account](docs/try-it.md). The machine requirements are now the measured ones: 4 CPUs, 16 GiB of memory, 70 GiB of free disk.

**What is proven, in plain words**

- [What is proven](docs/what-is-proven.md) states what every check establishes, with the versions under test, the six delivery failures, rollout numbers and the permission checks. The run fails if a check is not described there.
- Onboarding an application the platform has not seen is now part of the run.
- Each run records how long every stage took, and attaches screenshots of a completed purchase in each environment.
- Upgrades are rehearsed: a second run installs the previous release with the sample shop, applies the new code over it with the documented steps, reviews every component's plan for destroyed or replaced resources, and checks that the shop, its orders and its storage come through.

**MCP server and plugins**

- New read-only tools: `try_eksplane`, `what_is_tested`, `explain_trial_result`, `upgrade_notes`, `get_example`; and four prompts. Asking how to try Eksplane, in any wording, now gets the no-AWS route instead of the AWS install.
- `eksplane-local`: `trial_preflight` checks this machine, `read_trial_result` explains the last run. The guard also protects SSH private keys and AWS credential files anywhere on the machine.
- New `try-it` skill for Claude Code and Codex: an agent can run the practice installation, practise a deploy in it and release your application.

**Upgrading from v0.4.0:** nothing to do for an installation on AWS; this release changes how you try and check Eksplane, not the platform's resources.

## v0.4.0

**Try the whole platform without an AWS account**

- One command, `bash tests/integration/run.sh all`, installs the platform on your machine against emulated AWS and real Kubernetes, builds a five-service sample shop from source, releases it to `dev` and `staging`, and completes a purchase in a browser. See [the guide to running it](tests/integration/README.md).
- The same run happens on every change to the platform before it merges.

**Current versions, checked together**

- Examples use Kubernetes 1.37.
- AWS provider 6, Helm provider 3, Kubernetes provider 3.
- Load balancer controller 3.7.1, EBS CSI driver 2.69.0, EFS CSI driver 5.0.0, metrics-server 3.14.0, Fluent Bit 0.2.1.
- Dependency updates are proposed automatically and merge only after the full run passes.

**Configuration mistakes are caught before a plan**

- The `eks` component validates every input: version format, instance type format, whole-number node capacities in order, minimum disk size, and node/control-plane version skew.
- `check_tfvars` in the MCP server applies the same rules.

**Agent plugins**

- The `eksplane-local` plugin's server starts again in Claude Code, and finds your checkout by default.
- Documentation links from the MCP server always point at pages that exist.

**Upgrading from v0.3.0:** apply the load balancer controller's resource definitions before the add-ons upgrade, and check your `eks` settings against the new rules. Details in [docs/upgrading.md](docs/upgrading.md).
