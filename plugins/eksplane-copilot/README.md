# Eksplane for GitHub Copilot

Four skills for teams that deliver applications on [Eksplane](https://eksplane.xyz), an AWS/EKS platform made of Terraform roots, deploy scripts and CodeBuild/Helm delivery recipes. They work in VS Code agent mode and in Copilot CLI.

Each skill drives one job in your own repository: it reads your files, makes its decisions by stated criteria, writes the result, and proves it with a check that runs on your machine. The checks are small Python scripts in this plugin and the tools you already have. There is no hosted service and no MCP server.

## Skills

| Skill | Use it when | What it leaves behind |
|---|---|---|
| `prepare-app-for-eksplane` | An application has to be containerized and released on Eksplane | A `deploy.values.yaml` (and the workload chart, if chosen) that built, linted, rendered and answered on its port locally, with the same Helm flags the release job uses |
| `pin-release` | A version has to be released, or a tested one promoted | Both CodeBuild projects pinned to one pushed commit and one new image tag, checked by `check_release_pins.py`; the ordered commands for the operator |
| `triage-failed-release` | A build or release failed, or succeeded without serving | The phase and the exact guard message that stopped it, what exists afterwards, and one next action with its owner |
| `gate-plan` | Before any `terraform apply` | A verdict of safe, needs review or blocked from `classify_plan.py`, the input behind every destroy or replacement, and a decision |

## Bundled scripts

All four are Python 3 with the standard library only. They read the file you give them and print to the terminal. None opens a network connection.

| Script | Reads | Exit status |
|---|---|---|
| `skills/prepare-app-for-eksplane/scripts/check_render.py` | `helm template` output | 0 ok, 1 errors, 2 no input |
| `skills/pin-release/scripts/check_release_pins.py` | an `app_deploy` tfvars file | 0 ok, 1 errors, 2 unreadable |
| `skills/triage-failed-release/scripts/match_log.py` | a saved build or script log | 0 known message found, 1 none, 2 unreadable |
| `skills/gate-plan/scripts/classify_plan.py` | `terraform show -json` output | 0 safe, 1 needs review, 2 blocked, 3 not a plan |

`classify_plan.py` reads resource addresses, types and actions and never the attribute values, so plan secrets are not printed. `match_log.py` prints the matched message and its line number, not the rest of the log.

## What you need installed

| For | Tools |
|---|---|
| Every skill | `git`, Python 3 (the scripts are tested with 3.10) |
| `prepare-app-for-eksplane` | Docker, Helm 3.12 or newer; `curl` for the local probe |
| `gate-plan` | Terraform 1.7 or newer and a shell the operator has authenticated for the state backend |
| `triage-failed-release`, cluster inspection | `kubectl` and Helm on a machine that reaches the cluster, normally the bastion |
| Optional rehearsal | An Eksplane checkout and the machine its `docs/try-it.md` describes |

## What it never does

- It never runs `terraform apply`, `terraform destroy`, or a deploy script with `--execute`. It prepares and checks; the operator applies.
- It never starts, retries or works around anything for the `prod` cluster class. Eksplane's scripts refuse production changes without an operator at a terminal, and the skills hand over the command instead.
- It never writes a secret value into a values file, chart, Dockerfile or tfvars file, and never reads `.env` files, key files or cloud credentials.
- It never edits Terraform state or removes a `prevent_destroy`.
- It never commits, pushes or tags in your repositories unless you ask.

## What leaves your machine

Nothing, from this plugin. It has no MCP server, no hooks, no telemetry and no update check, and its scripts make no network calls.

The tools a skill asks you to run do what they always do: `docker build` pulls your base images, `git` talks to your remote if you push, and `terraform plan` reads your state backend and AWS with your own credentials. Copilot itself sends the conversation, including file contents the assistant reads, to your Copilot model provider under your Copilot terms; the skills keep plan JSON, state, logs beyond the matched line, and tfvars contents out of that conversation.

## Install

From a clone of the Eksplane repository, Copilot CLI can install a copy of the directory or load it for one session:

```bash
copilot plugin install /path/to/eksplane/plugins/eksplane-copilot
copilot --plugin-dir /path/to/eksplane/plugins/eksplane-copilot
```

The install reports `Installed 4 skills`, and `copilot plugin list` then shows `eksplane`. Copilot CLI marks installs from a directory as deprecated in favour of marketplace installs; `--plugin-dir` is its way to try a plugin without installing it.

## Relation to Eksplane's other plugins

The repository holds separate plugins for other assistants, which explain the platform. This plugin does not depend on them and does not repeat the documentation. For how the platform works, read [the getting-started guide](https://github.com/khalidsaidi/eksplane/blob/main/docs/getting-started.md) and [what is proven](https://github.com/khalidsaidi/eksplane/blob/main/docs/what-is-proven.md).

## Maintainer notes

- **Version.** This plugin is versioned on its own in `plugin.json`. It is deliberately not in `hosting/set_version.py`, which keeps the platform's release number identical everywhere it is pinned; a change to a skill here should not force a platform release, and the reverse.
- **Staying true to the repository.** The quoted guard messages, the stateful-resource table, the `AUTO` bindings and the chart schema facts are copies. `tests/test_copilot_plugin.py` at the repository root fails when a copy no longer matches its source file, and compares `check_release_pins.py` with the original checker on the fixtures.
- **Tests.** `python3 -m unittest discover -s plugins/eksplane-copilot/tests` runs the scripts on the synthetic fixtures in `tests/fixtures/`. No cloud access, Docker or Helm is needed.

## License and support

[Apache-2.0](https://github.com/khalidsaidi/eksplane/blob/main/LICENSE). Questions and problems: [the issue tracker](https://github.com/khalidsaidi/eksplane/issues).
