# Changelog

What changed for people who run Eksplane. Upgrade steps are in [docs/upgrading.md](docs/upgrading.md). Releases before v0.4.0 are described on the [releases page](https://github.com/khalidsaidi/eksplane/releases).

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
