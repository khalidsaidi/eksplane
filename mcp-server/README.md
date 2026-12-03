# Eksplane MCP server

Read-only tools for [Eksplane](https://github.com/khalidsaidi/eksplane), the opinionated AWS/EKS platform: docs, component inputs, configuration checks and Terraform plan review. It never applies changes, calls AWS or reads Terraform state.

## Use it

Local (adds tools that read your Eksplane checkout; the `eksplane-local` plugin bundles this):

```bash
uvx eksplane-mcp
claude mcp add eksplane -- uvx eksplane-mcp
```

Hosted (no local file access):

```bash
claude mcp add --transport http eksplane https://eksplane.xyz/mcp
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
| `check_repo` | ✓ | | Every configured tfvars/backend file in a checkout and the links between them |
| `preview_commands` | ✓ | | What a deploy script would run, without `--execute` |
| `review_plan_file` | ✓ | | `review_plan` for a saved plan JSON file |

Changes are made by the operator with the repository's deploy scripts. Production `--execute` runs require a terminal.

## Develop

```bash
python mcp-server/scripts/build_data.py         # refresh bundled contracts and docs from the repository
python -m unittest discover -s mcp-server/tests
eksplane-mcp --http 8080                         # hosted mode at http://localhost:8080/mcp
```

Licensed under Apache-2.0.
