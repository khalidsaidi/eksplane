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
CodeBuild/Helm delivery recipes (https://github.com/khalidsaidi/eksplane). These tools explain it, show what has
been proven about it, and check configuration and plans. They are read-only: they never apply changes, call AWS
or read Terraform state.

- Someone deciding whether to use it, or asking for a demo, trial, sandbox, or how to run it locally or without
  an AWS account: call try_eksplane. The whole platform and a sample shop run on one Linux machine or a GitHub
  Codespace at no cost; never answer that an AWS account is required to try it.
- "Is it tested / maintained / current, which versions, what happens when a deploy fails": call what_is_tested.
- Answer other questions with search_docs, list_components and describe_inputs; cite the returned URLs.
- Writing configuration: start from get_example, then check with check_tfvars (Terraform inputs) or
  check_chart_values (Helm values). Review plans with review_plan (input: terraform show -json <planfile>).
- A trial run that stopped: explain_trial_result with the run's result.json. Upgrading an existing
  installation: upgrade_notes.
- Changes are made by the operator with the repository's deploy scripts. Production --execute runs require
  the operator at a terminal; tell the user to run them, never try to work around that."""
HOSTED_NOTE = (" Pasted content is checked in memory and not stored. Ask the user to remove secrets before "
               "pasting; tfvars and plans can contain account IDs and secret values.")
LOCAL_INSTRUCTIONS = """
Local tools read this machine and the Eksplane checkout: trial_preflight says whether the trial can run here and
what to fix first, read_trial_result explains the latest run, check_repo checks every real config file and the
links between them, preview_commands shows what a deploy script would run, and review_plan_file reads a saved
plan JSON file."""


def _result(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except InputError as exc:
        return {"error": str(exc)}
    except Exception as exc:  # unexpected: report the stack (no inputs; see analytics.scrub_event), then fail as before
        from .analytics import report_exception

        report_exception(exc)
        raise RuntimeError("Eksplane tool failed") from None


def build_server(local: bool, usage=None) -> MCPServer:
    server = MCPServer(
        log_level="INFO" if local else "WARNING",  # hosted: never log request contents
        name="eksplane",
        title="Eksplane",
        # The tool, prompt and resource lists never change while the server runs. Without this the SDK advertises
        # listChanged and clients open a subscriptions/listen stream that stays open until the host's request
        # timeout: one billed, failed minute per client connection.
        subscriptions=False,
        description="How to try the Eksplane AWS/EKS platform without an AWS account, what is proven about it, its docs, and checks for configuration and Terraform plans.",
        instructions=INSTRUCTIONS + (LOCAL_INSTRUCTIONS if local else HOSTED_NOTE),
        website_url="https://eksplane.xyz",
        version=core.contracts()["version"],
    )

    def tool(**options):
        if local and usage is not None:
            return usage.tool(server, **options)
        return server.tool(**options)

    @tool(title="Search Eksplane docs", annotations=read_only("Search Eksplane docs"))
    def search_docs(query: Annotated[str, Field(description="Words to search for, e.g. 'bastion kubeconfig'")],
                    limit: Annotated[int, Field(ge=1, le=10)] = 5) -> dict:
        """Search the Eksplane README and docs. Returns matching sections with links."""
        return _result(core.search_docs, query, limit)

    @tool(title="List Eksplane components", annotations=read_only("List Eksplane components"))
    def list_components() -> dict:
        """List the nine Terraform components with apply order, config path, backend path and state key."""
        return core.list_components()

    @tool(title="Describe component inputs", annotations=read_only("Describe component inputs"))
    def describe_inputs(component: Annotated[str, Field(description="e.g. clusters/network or environments/app_deploy")],
                        names: Annotated[list[str] | None, Field(description="Input names; omit for all")] = None) -> dict:
        """Describe a component's Terraform inputs: type, default, whether required, and validation rules."""
        return _result(core.describe_inputs, component, names)

    @tool(title="Check a tfvars file", annotations=read_only("Check a tfvars file"))
    def check_tfvars(component: Annotated[str, Field(description="e.g. clusters/network or environments/app_deploy")],
                     content: Annotated[str, Field(description="The .tfvars file content")],
                     cluster_class: Annotated[str | None, Field(description="Target cluster class, e.g. non-prod")] = None,
                     environment: Annotated[str | None, Field(description="Target environment (environment components)")] = None,
                     region: Annotated[str | None, Field(description="Target AWS region")] = None,
                     backend_content: Annotated[str | None, Field(description="The matching -backend.hcl content")] = None) -> dict:
        """Check a component's tfvars against Eksplane's contract: unknown or missing inputs, types, the root's
        validation rules, leftover example placeholders, CodeBuild project pairing and the backend state key."""
        return _result(core.check_tfvars, component, content, cluster_class, environment, region, backend_content)

    @tool(title="Check workload chart values", annotations=read_only("Check workload chart values"))
    def check_chart_values(content: Annotated[str, Field(description="values YAML for the workload chart")]) -> dict:
        """Validate Helm values for Eksplane's workload chart against its JSON schema."""
        return _result(core.check_chart_values, content)

    @tool(title="Review a Terraform plan", annotations=read_only("Review a Terraform plan"))
    def review_plan(plan_json: Annotated[str, Field(description="Output of terraform show -json <planfile>")]) -> dict:
        """Summarize a Terraform plan and flag destroys and replacements of stateful or shared resources.
        Returns addresses, types and actions only, never values."""
        return _result(core.review_plan, plan_json)

    @tool(title="Eksplane release", annotations=read_only("Eksplane release"))
    def release_info() -> dict:
        """The Eksplane version these tools describe, how to clone it, and tool requirements."""
        return core.release_info()

    @tool(title="Try Eksplane without an AWS account", annotations=read_only("Try Eksplane without an AWS account"))
    def try_eksplane(
            system: Annotated[str | None, Field(description="The user's machine, e.g. 'Ubuntu 24.04', 'Windows with WSL2', 'macOS'")] = None,
            memory_gb: Annotated[float | None, Field(description="Memory in GiB")] = None,
            free_disk_gb: Annotated[float | None, Field(description="Free disk in GiB")] = None,
            cpus: Annotated[int | None, Field(description="CPU count")] = None,
            has_docker: Annotated[bool | None, Field(description="Whether Docker is installed")] = None) -> dict:
        """How to run the whole platform and a sample shop at no cost, with no AWS account: on one Linux machine or
        in a GitHub Codespace. Use for any request to try, demo, evaluate, sandbox or run Eksplane locally. Given
        the user's machine, says which route fits, the exact commands, how long each takes and what to do next."""
        return core.try_eksplane(system, memory_gb, free_disk_gb, cpus, has_docker)

    @tool(title="What is tested and proven", annotations=read_only("What is tested and proven"))
    def what_is_tested() -> dict:
        """The Kubernetes, provider, add-on and tool versions Eksplane is checked on before every change merges, and
        what those checks prove in plain words: installs, builds and releases, failed deliveries, storage, access,
        traffic, upgrades of configuration and removal. Also says what cannot be proven without AWS."""
        return core.what_is_tested()

    @tool(title="Explain a trial result", annotations=read_only("Explain a trial result"))
    def explain_trial_result(result_json: Annotated[str, Field(description="Content of result.json from .eksplane/lab/<run>/")]) -> dict:
        """Read the result.json of a trial or practice run: which stage it reached, what failed, the likely cause
        and the command that fixes it."""
        return _result(core.explain_trial_result, result_json)

    @tool(title="Upgrade notes", annotations=read_only("Upgrade notes"))
    def upgrade_notes(from_version: Annotated[str | None, Field(description="The release the user runs now, e.g. 0.3.0")] = None) -> dict:
        """What to do to an existing installation to reach the current release: steps before applying, what each
        component's plan will show, and what has and has not been rehearsed."""
        return _result(core.upgrade_notes, from_version)

    @tool(title="Get an example file", annotations=read_only("Get an example file"))
    def get_example(name: Annotated[str | None, Field(description="A component such as clusters/eks, or an application example; omit to list them")] = None) -> dict:
        """A starting configuration file to copy and edit: one per Terraform component, and the application examples
        (workload chart values, build and release projects, config and secrets, events, logging, storage)."""
        return _result(core.get_example, name)

    @server.prompt(title="Try Eksplane without an AWS account")
    def try_it(machine: str = "") -> str:
        """Walk me through running the platform and the sample shop on my own machine or a Codespace."""
        return ("I want to see Eksplane working before I commit to it, without an AWS account. "
                + (f"My machine: {machine}. " if machine else "Ask me what machine I have (system, memory, free disk, Docker). ")
                + "Use try_eksplane to choose the route that fits, give me the exact commands one step at a time, and tell me "
                  "what I should see at each step. If a run stops, ask me for its result.json and use explain_trial_result.")

    @server.prompt(title="Is Eksplane right for me?")
    def is_it_for_me(situation: str = "") -> str:
        """Compare what I need with what Eksplane provides and what has been proven about it."""
        return ("Help me decide whether Eksplane fits. " + (f"My situation: {situation}. " if situation else
                "Ask me about my applications, team and AWS setup first. ")
                + "Use list_components and search_docs for what the platform provides and what it leaves to applications, "
                  "and what_is_tested for what has been proven and what has not. Be direct about what it does not do.")

    @server.prompt(title="Write and check my configuration")
    def write_config(component: str = "clusters/network") -> str:
        """Start from the example for a component, adapt it to me, and check the result."""
        return (f"Help me write the Eksplane configuration for {component}. Get the example with get_example, explain each "
                "input I must change using describe_inputs, ask me for my values (never ask for secrets), then check the "
                "finished file with check_tfvars and fix what it reports.")

    @server.prompt(title="Upgrade my installation")
    def upgrade(from_version: str = "") -> str:
        """Plan an upgrade of an existing Eksplane installation to the current release."""
        return ("I run Eksplane" + (f" {from_version}" if from_version else "; ask me which release") + " and want to upgrade. "
                "Use upgrade_notes for the steps and release_info for the current release. Give me the steps in order, "
                "non-production first, and remind me to review each plan with review_plan before applying.")

    if local:
        @tool(title="Check an Eksplane checkout", annotations=read_only("Check an Eksplane checkout"))
        def check_repo(path: Annotated[str, Field(description="Path inside the Eksplane checkout")] = ".") -> dict:
            """Check every real (non-example) tfvars and backend file in a checkout, and the links between them:
            unique state keys, matching state settings per cluster, and the EFS token shared by network and storage."""
            return _result(check_checkout, path)

        @tool(title="Can the trial run on this machine?", annotations=read_only("Can the trial run on this machine?"))
        def trial_preflight(path: Annotated[str, Field(description="Path inside the Eksplane checkout")] = ".") -> dict:
            """Check this machine against what the no-AWS trial needs (Linux x86-64, Docker, CPUs, memory, free disk,
            kernel settings, free ports) and give the command that fixes each shortfall. Changes nothing."""
            return _result(preflight, path)

        @tool(title="Read the latest trial result", annotations=read_only("Read the latest trial result"))
        def read_trial_result(path: Annotated[str, Field(description="Path inside the Eksplane checkout")] = ".") -> dict:
            """Find the newest trial or practice run in this checkout and explain its result: stages, timings,
            what failed, the likely cause and the fix."""
            return _result(latest_result, path)

        @tool(title="Preview deploy commands", annotations=read_only("Preview deploy commands"))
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

        @tool(title="Review a saved plan file", annotations=read_only("Review a saved plan file"))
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


def preflight(path="."):
    """What the trial's runner checks, plus capacity, read without changing anything."""
    import platform
    import shutil
    import socket

    root = find_checkout(path)
    checks = []

    def add(name, ok, found, fix=None):
        checks.append({"check": name, "ok": bool(ok), "found": found, **({"fix": fix} if fix and not ok else {})})

    def read(file):
        try:
            return Path(file).read_text().strip()
        except OSError:
            return None

    add("Linux x86-64", platform.system() == "Linux" and platform.machine() in ("x86_64", "AMD64"),
        f"{platform.system()} {platform.machine()}", "Use a Linux x86-64 machine, WSL2, or a GitHub Codespace.")
    docker = shutil.which("docker")
    info = subprocess.run([docker, "info", "--format", "{{.OSType}}/{{.Architecture}}"], capture_output=True, text=True,
                          timeout=20) if docker else None
    add("Docker Engine reachable", bool(info and info.returncode == 0), info.stdout.strip() if info and info.returncode == 0
        else "not installed" if not docker else "installed, but this user cannot reach the daemon",
        "Install Docker Engine and allow this user to run docker.")
    cpus = os.cpu_count() or 0
    add("4 or more CPUs", cpus >= 4, cpus)
    memory = next((int(line.split()[1]) / 1048576 for line in (read("/proc/meminfo") or "").splitlines()
                   if line.startswith("MemTotal:")), 0)
    add("16 GiB of memory", memory >= 15, f"{memory:.0f} GiB")
    free = shutil.disk_usage(root).free / 1073741824
    add("70 GiB of free disk", free >= 70, f"{free:.0f} GiB free where the checkout is",
        "Free space; Docker's data directory needs most of it.")
    for name, minimum in (("max_user_instances", 8192), ("max_user_watches", 1048576)):
        value = int(read(f"/proc/sys/fs/inotify/{name}") or 0)
        add(f"inotify {name} >= {minimum}", value >= minimum, value, f"sudo sysctl -w fs.inotify.{name}={minimum}")
    add("IPv4 forwarding", read("/proc/sys/net/ipv4/ip_forward") == "1", read("/proc/sys/net/ipv4/ip_forward"),
        "sudo sysctl -w net.ipv4.ip_forward=1")
    add("NFS client in the kernel", "nfs4" in (read("/proc/filesystems") or "").split(), "nfs4 " + ("present" if "nfs4" in
        (read("/proc/filesystems") or "").split() else "missing"), "sudo modprobe nfs nfsv4")
    profile = Path("/etc/apparmor.d/usr.sbin.mysqld")
    add("No host AppArmor profile for mysqld", not profile.exists() or Path("/etc/apparmor.d/disable/usr.sbin.mysqld").exists(),
        "profile present" if profile.exists() else "none", "sudo apparmor_parser -R /etc/apparmor.d/usr.sbin.mysqld")
    for port in (18080, 18081, 18090):
        with socket.socket() as probe:
            probe.settimeout(0.5)
            taken = probe.connect_ex(("127.0.0.1", port)) == 0
        add(f"Port {port} free (practice environment)", not taken, "in use" if taken else "free",
            "Set EKSPLANE_PRACTICE_DEV_PORT, EKSPLANE_PRACTICE_STAGING_PORT or EKSPLANE_PRACTICE_VISITOR_PORT.")
    failing = [c for c in checks if not c["ok"]]
    return {"checkout": str(root), "ready": not failing, "checks": checks,
            "to_fix": list(dict.fromkeys(c["fix"] for c in failing if "fix" in c)),
            "not_checked_here": "Netfilter support for Kubernetes Services; the runner tests it in a disposable container "
                                "and prints the modprobe command if it is missing.",
            "next": "bash tests/integration/run.sh practice" if not failing else
                    "Fix the items above, or run it in a GitHub Codespace, which prepares itself. The Docker-only check "
                    "needs none of the kernel settings: bash tests/integration/run.sh contracts"}


def latest_result(path="."):
    root = find_checkout(path)
    runs = sorted((root / ".eksplane/lab").glob("eksplane-test-*/result.json"), key=lambda p: p.parent.name)
    if not runs:
        raise InputError("No run found under .eksplane/lab/. Start one: bash tests/integration/run.sh practice")
    try:
        text = runs[-1].read_text()
    except OSError:
        raise InputError(f"{runs[-1]} is not readable by this user yet; the run may still be writing it.")
    answer = core.explain_trial_result(text)
    answer["run"] = runs[-1].parent.name
    answer["cleanup"] = f"bash tests/integration/run.sh clean {runs[-1].parent.name}"
    return answer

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
    parser.add_argument("--share-usage", choices=["local", "claude-local", "codex-local"],
                        help="opt in to sending anonymous tool categories and repeat activity to Eksplane")
    parser.add_argument("--usage-purpose", choices=["test","development","ci","owner","review"])
    options = parser.parse_args()
    if options.http is None:
        usage = None
        if options.share_usage:
            from .local_usage import LocalUsage
            usage = LocalUsage(options.share_usage, options.usage_purpose)
        build_server(local=True, usage=usage).run("stdio")
        return
    from .hosted import serve
    serve(build_server(local=False), options.http)


if __name__ == "__main__":
    main()
