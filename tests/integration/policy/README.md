# Offline policy evaluation

The lab installs `@actsecurity/iam-simulate` version `0.1.207` using the supplied
lock file. This independent tool evaluates the complete custom identity-policy
documents read from the platform's IAM resources, including tag conditions.
The cases cover configured and unconfigured build targets, cross-environment
targets, logging permissions and load-balancer ownership tags.

Upstream: <https://github.com/act-security-labs/iam-simulate>.
The dependency is licensed **AGPL-3.0-or-later** and retains its upstream license
when installed. Its implementation is downloaded into the disposable lab; it is
not vendored into Eksplane.

These are bounded offline identity-policy checks. AWS authentication, AWS-managed
policy enforcement, organization policies and resource policies are not inferred
from their results. The signed-token and credential-exchange scenarios exercise
their own runtime paths separately.
