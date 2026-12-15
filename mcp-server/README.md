# Eksplane MCP server

Read-only tools for [Eksplane](https://github.com/khalidsaidi/eksplane), the opinionated AWS/EKS platform: how to try it without an AWS account, what is proven, docs, component inputs, example configuration, configuration checks and Terraform plan review. It never applies changes, calls AWS or reads Terraform state.

## Use it

Local (adds tools that read your Eksplane checkout; the `eksplane-local` plugin bundles this):

```bash
uvx eksplane-mcp
claude mcp add eksplane -- uvx eksplane-mcp
```

Hosted (no local file access):

```bash
claude mcp add --transport http eksplane https://eksplane.xyz/mcp?via=guide
```

## Tools

| Tool | Local | Hosted | What it does |
|---|---|---|---|
| `search_docs` | ✓ | ✓ | Search the README and docs; returns sections with links |
| `list_components` | ✓ | ✓ | The nine Terraform components, apply order, config paths and state keys |
| `describe_inputs` | ✓ | ✓ | A component's inputs: type, default, required, validation rules |
| `check_tfvars` | ✓ | ✓ | Unknown/missing inputs, types, the root's validation rules, example placeholders, CodeBuild pairing, backend key |
| `check_chart_values` | ✓ | ✓ | Workload chart values against `values.schema.json` |
| `review_plan` | ✓ | ✓ | Flags destroys and replacements in `terraform show -json` output; returns no values |
| `release_info` | ✓ | ✓ | Version, clone command, tool requirements |
| `try_eksplane` | ✓ | ✓ | How to run the whole platform without an AWS account on the user's machine or a Codespace |
| `what_is_tested` | ✓ | ✓ | Versions under test and what the checks prove, in plain words |
| `explain_trial_result` | ✓ | ✓ | Reads a trial run's `result.json`: where it stopped, likely cause, fix |
| `upgrade_notes` | ✓ | ✓ | What to do to an existing installation to reach the current release |
| `get_example` | ✓ | ✓ | A starting configuration file per component, and the application examples |
| `trial_preflight` | ✓ | | Whether the practice installation can run on this machine, and the fix for each shortfall |
| `read_trial_result` | ✓ | | Explains the newest run in this checkout |
| `check_repo` | ✓ | | Every configured tfvars/backend file in a checkout and the links between them |
| `preview_commands` | ✓ | | What a deploy script would run, without `--execute` |
| `review_plan_file` | ✓ | | `review_plan` for a saved plan JSON file |

Prompts: `try_it`, `is_it_for_me`, `write_config`, `upgrade`. The hosted server also answers `GET /status` with the release, the versions under test and the latest passing run, for the site's proof page.

Changes are made by the operator with the repository's deploy scripts. Production `--execute` runs require a terminal.

## Optional local usage reporting

Local tools work offline and send no usage events by default. To opt in, add
<code>--share-usage local</code> to the local server arguments. For a manually
configured Claude or Codex local server use <code>claude-local</code> or
<code>codex-local</code> in place of <code>local</code>. Remove the option to stop.
Only tool names, the previous tool in this process, result category, selected
client category and first/return activity are sent. See [privacy](https://eksplane.xyz/privacy/).
The hosted server records tool categories and connection sources without linking people.

## Develop

```bash
python mcp-server/scripts/build_data.py         # refresh bundled contracts and docs from the repository
python -m unittest discover -s mcp-server/tests
eksplane-mcp --http 8080                         # hosted mode at http://localhost:8080/mcp
```

Licensed under Apache-2.0.
