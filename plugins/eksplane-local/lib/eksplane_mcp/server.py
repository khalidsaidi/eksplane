"""Eksplane MCP server.

    eksplane-mcp                 local stdio server (adds tools that read an Eksplane checkout)
    eksplane-mcp --http [PORT]   hosted streamable-HTTP server at /mcp (no local file access)

Every tool is read-only. Nothing here runs terraform apply, changes AWS or reads Terraform state.
"""

import argparse
import os
import subprocess
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from . import core
from .core import InputError

def read_only(title):
    return ToolAnnotations(title=title, read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                           open_world_hint=False)
INSTRUCTIONS = """Eksplane is an opinionated AWS/EKS platform delivered as Terraform roots, deploy scripts and
CodeBuild/Helm delivery recipes (https://github.com/khalidsaidi/eksplane). These tools explain it and check
configuration and plans. They are read-only: they never apply changes, call AWS or read Terraform state.

- Answer questions with search_docs, list_components and describe_inputs; cite the returned URLs.
- Check tfvars with check_tfvars, Helm values with check_chart_values, and plans with review_plan
  (input: terraform show -json <planfile>).
- Changes are made by the operator with the repository's deploy scripts. Production --execute runs require
  the operator at a terminal; tell the user to run them, never try to work around that."""
HOSTED_NOTE = (" Pasted content is checked in memory and not stored. Ask the user to remove secrets before "
               "pasting; tfvars and plans can contain account IDs and secret values.")
LOCAL_INSTRUCTIONS = """
Local tools read the Eksplane checkout: check_repo checks every real config file and the links between them,
preview_commands shows what a deploy script would run, and review_plan_file reads a saved plan JSON file."""


def _result(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except InputError as exc:
        return {"error": str(exc)}
    except Exception as exc:  # unexpected: report the stack (no inputs; see analytics.scrub_event), then fail as before
        from .analytics import report_exception

        report_exception(exc)
        raise


def build_server(local: bool) -> MCPServer:
    server = MCPServer(
        log_level="INFO" if local else "WARNING",  # hosted: never log request contents
        name="eksplane",
        title="Eksplane",
        description="Docs, configuration checks and plan review for the Eksplane AWS/EKS platform.",
        instructions=INSTRUCTIONS + (LOCAL_INSTRUCTIONS if local else HOSTED_NOTE),
        website_url="https://eksplane.xyz",
        version=core.contracts()["version"],
    )

    @server.tool(title="Search Eksplane docs", annotations=read_only("Search Eksplane docs"))
    def search_docs(query: Annotated[str, Field(description="Words to search for, e.g. 'bastion kubeconfig'")],
                    limit: Annotated[int, Field(ge=1, le=10)] = 5) -> dict:
        """Search the Eksplane README and docs. Returns matching sections with links."""
        return _result(core.search_docs, query, limit)

    @server.tool(title="List Eksplane components", annotations=read_only("List Eksplane components"))
    def list_components() -> dict:
        """List the nine Terraform components with apply order, config path, backend path and state key."""
        return core.list_components()

    @server.tool(title="Describe component inputs", annotations=read_only("Describe component inputs"))
    def describe_inputs(component: Annotated[str, Field(description="e.g. clusters/network or environments/app_deploy")],
                        names: Annotated[list[str] | None, Field(description="Input names; omit for all")] = None) -> dict:
        """Describe a component's Terraform inputs: type, default, whether required, and validation rules."""
        return _result(core.describe_inputs, component, names)

    @server.tool(title="Check a tfvars file", annotations=read_only("Check a tfvars file"))
    def check_tfvars(component: Annotated[str, Field(description="e.g. clusters/network or environments/app_deploy")],
                     content: Annotated[str, Field(description="The .tfvars file content")],
                     cluster_class: Annotated[str | None, Field(description="Target cluster class, e.g. non-prod")] = None,
                     environment: Annotated[str | None, Field(description="Target environment (environment components)")] = None,
                     region: Annotated[str | None, Field(description="Target AWS region")] = None,
                     backend_content: Annotated[str | None, Field(description="The matching -backend.hcl content")] = None) -> dict:
        """Check a component's tfvars against Eksplane's contract: unknown or missing inputs, types, the root's
        validation rules, leftover example placeholders, CodeBuild project pairing and the backend state key."""
        return _result(core.check_tfvars, component, content, cluster_class, environment, region, backend_content)

    @server.tool(title="Check workload chart values", annotations=read_only("Check workload chart values"))
    def check_chart_values(content: Annotated[str, Field(description="values YAML for the workload chart")]) -> dict:
        """Validate Helm values for Eksplane's workload chart against its JSON schema."""
        return _result(core.check_chart_values, content)

    @server.tool(title="Review a Terraform plan", annotations=read_only("Review a Terraform plan"))
    def review_plan(plan_json: Annotated[str, Field(description="Output of terraform show -json <planfile>")]) -> dict:
        """Summarize a Terraform plan and flag destroys and replacements of stateful or shared resources.
        Returns addresses, types and actions only, never values."""
        return _result(core.review_plan, plan_json)

    @server.tool(title="Eksplane release", annotations=read_only("Eksplane release"))
    def release_info() -> dict:
        """The Eksplane version these tools describe, how to clone it, and tool requirements."""
        return core.release_info()

    if local:
        @server.tool(title="Check an Eksplane checkout", annotations=read_only("Check an Eksplane checkout"))
        def check_repo(path: Annotated[str, Field(description="Path inside the Eksplane checkout")] = ".") -> dict:
            """Check every real (non-example) tfvars and backend file in a checkout, and the links between them:
            unique state keys, matching state settings per cluster, and the EFS token shared by network and storage."""
            return _result(check_checkout, path)

        @server.tool(title="Preview deploy commands", annotations=read_only("Preview deploy commands"))
        def preview_commands(
                script: Literal["network", "cluster", "environment"],
                cluster_class: Annotated[str, Field(description="e.g. non-prod or prod")],
                region: Annotated[str, Field(description="AWS region")],
                environments: Annotated[list[str] | None, Field(description="Environment names (environment script)")] = None,
                component: Annotated[str | None, Field(description="Limit to one component")] = None,
                destroy: bool = False,
                path: Annotated[str, Field(description="Path inside the Eksplane checkout")] = ".") -> dict:
            """Show the commands a deploy script would run, without running them (no --execute)."""
            return _result(preview, script, cluster_class, region, environments, component, destroy, path)

        @server.tool(title="Review a saved plan file", annotations=read_only("Review a saved plan file"))
        def review_plan_file(path: Annotated[str, Field(description="A JSON file from terraform show -json <planfile>")]) -> dict:
            """Read a saved plan JSON file and review it like review_plan."""
            def read():
                file = Path(path).expanduser()
                if not file.is_file():
                    raise InputError(f"No file at {file}.")
                return core.review_plan(file.read_text())
            return _result(read)

    return server


# --- local helpers ------------------------------------------------------------------------------

def find_checkout(path):
    start = Path(path).expanduser().resolve()
    for candidate in [start, *start.parents]:
        if (candidate / "aws/terraform/deploy_environment.sh").is_file():
            return candidate
    raise InputError(f"{start} is not inside an Eksplane checkout (no aws/terraform/deploy_environment.sh found).")


def check_checkout(path="."):
    root = find_checkout(path)
    results, destinations, cluster_settings, tokens = [], {}, {}, {}
    for key in core.contracts()["components"]:
        base = root / "aws/terraform" / key / "config"
        for tfvars in sorted(base.glob("**/*.tfvars")):
            relative = str(tfvars.relative_to(root))
            target = core.parse_target_from_path(relative)
            backend = tfvars.with_name(tfvars.name[:-len(".tfvars")] + "-backend.hcl")
            result = core.check_tfvars(key, tfvars.read_text(), target.get("cluster_class"), target.get("environment"),
                                       target.get("region"), backend.read_text() if backend.is_file() else None)
            if not backend.is_file():
                result["errors"].append({"input": "backend", "issue": f"missing {backend.relative_to(root)}"})
                result["ok"] = False
            results.append({"file": relative, **result})
            values = _values(tfvars)
            if backend.is_file():
                settings = _values(backend)
                destination = (settings.get("bucket"), settings.get("region"), settings.get("key"))
                destinations.setdefault(destination, []).append(relative)
            group = (target.get("cluster_class"), target.get("region"))
            shared = tuple(values.get(k) for k in ("state_bucket", "state_region", "state_key_prefix", "project_name"))
            cluster_settings.setdefault(group, {}).setdefault(shared, []).append(relative)
            if key in ("clusters/network", "clusters/storage") and "efs_creation_token" in values:
                tokens.setdefault(group, {})[key] = values["efs_creation_token"]

    links = []
    for destination, files in destinations.items():
        if len(files) > 1:
            links.append({"issue": "these files share one Terraform state; give each a distinct backend key",
                          "files": files})
    for (cls, region), variants in cluster_settings.items():
        if len(variants) > 1:
            links.append({"issue": f"state_bucket, state_region, state_key_prefix and project_name differ across "
                                   f"{cls}/{region}; components read each other's state through them",
                          "files": [f for files in variants.values() for f in files]})
    for (cls, region), pair in tokens.items():
        if len(pair) == 2 and len(set(pair.values())) == 2:
            links.append({"issue": f"efs_creation_token differs between network and storage for {cls}/{region}; "
                                   "they must name the same file system"})
    configured = len(results)
    return {"checkout": str(root), "files_checked": configured,
            "ok": configured > 0 and not links and all(r["ok"] for r in results),
            "links": links, "files": results,
            **({"note": "No configured .tfvars found; copy the .example files you need first "
                        "(docs/getting-started.md)."} if not configured else {})}


def _values(path):
    try:
        return core._clean(core.hcl2.loads(path.read_text(), serialization_options=core.HCL_OPTIONS))
    except Exception:
        return {}


def preview(script, cluster_class, region, environments=None, component=None, destroy=False, path="."):
    root = find_checkout(path)
    args = ["bash", str(root / f"aws/terraform/deploy_{script}.sh"), "--cluster-env", cluster_class, "--region", region]
    if script == "environment":
        if not environments:
            raise InputError("The environment script needs environments, e.g. ['dev'].")
        args += ["--environments", ",".join(environments)]
    elif environments:
        raise InputError("Only the environment script takes environments.")
    if component:
        if script == "network":
            raise InputError("The network script has no components.")
        args += ["--component", component]
    if destroy:
        args.append("--destroy")
    # Only what the preview needs: no cloud credentials or other secrets reach the script.
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TERM", "EKSPLANE_REGIONS", "EKSPLANE_ENVIRONMENTS")
           if k in os.environ} | {"DEBUG": "false"}
    try:
        run = subprocess.run(args, cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                             timeout=60)
    except subprocess.TimeoutExpired:
        raise InputError("The preview did not finish within 60 seconds.")
    return {"command": " ".join(args[1:]), "exit_code": run.returncode, "output": run.stdout[-20000:],
            "errors": run.stderr[-5000:],
            "note": "Preview only. To make these changes the operator runs the script with --execute; production "
                    "runs require a terminal."}


def main():
    parser = argparse.ArgumentParser(prog="eksplane-mcp", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--http", nargs="?", const=int(os.environ.get("PORT", "8080")), type=int, metavar="PORT",
                        help="serve streamable HTTP at /mcp without local file tools")
    parser.add_argument("--version", action="version", version=core.contracts()["version"])
    options = parser.parse_args()
    if options.http is None:
        build_server(local=True).run("stdio")
        return
    from .hosted import serve
    serve(build_server(local=False), options.http)


if __name__ == "__main__":
    main()
