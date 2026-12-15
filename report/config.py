"""Static settings for the Eksplane report. Secrets come only from the environment."""

import os

REPO = "khalidsaidi/eksplane"
SITE = "https://eksplane.xyz"
DOMAIN = "eksplane.xyz"
GCP_PROJECT = "eksplane-prod-fb7c7f"
TIMEZONE = "America/Edmonton"
POSTHOG_HOST = "https://us.posthog.com"
POSTHOG_PROJECT = "795804"
REGISTRY_NAME = "xyz.eksplane/eksplane"
REGISTRY_SEARCH = "https://registry.modelcontextprotocol.io/v0/servers?search=xyz.eksplane"
EKS_CALENDAR = "https://docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.md"
DOMAIN_EXPIRES_FALLBACK = "2027-12-03"  # from RDAP on 2026-12-07; update when the domain is renewed
RDAP = "https://rdap.centralnic.com/xyz/domain/eksplane.xyz"
KEY_BACKUP_SECRET = "mcp-registry-signing-key"
UPTIME_CHECKS = {
    "eksplane-mcp-tool-call-IjXZGUoMG4A": "MCP tool call",
    "eksplane-health-vr7zkpAYn6A": "/health",
}
# Cloud Run list prices (us-central1, request-based billing), used for the spend estimate.
VCPU_SECOND, GIB_SECOND, CPU, MEMORY_GIB = 0.000024, 0.0000025, 1, 0.5
BUDGET_NOTE = "GCP budget 14 CAD/month with alerts at 50, 90, 100% and forecast"
# The EKS version the examples, docs and contract tests use (offline checks only). Keep in step with
# aws/terraform/clusters/eks/tests/contracts.tftest.hcl and docs/getting-started.md.
TESTED_EKS_VERSION = os.environ.get("EKSPLANE_TESTED_EKS_VERSION") or "1.37"
OWNER_LOGIN = "khalidsaidi"
RECIPIENT = os.environ.get("REPORT_TO", "khalidsaidi66@gmail.com")
SENDER = os.environ.get("REPORT_FROM", "Eksplane <report@send.eksplane.xyz>")
LINKS = {
    "plugin": "https://claude.ai/directory/manage/plugins/4e392b87-cc89-41b0-8d57-998cd5a66ac9?tab=usage",
    "connector": "https://claude.ai/directory/manage/eksplane?tab=usage",
    "posthog": f"{POSTHOG_HOST}/project/{POSTHOG_PROJECT}",
    "sentry": "https://sentry.io/issues/",
    "uptime": f"https://console.cloud.google.com/monitoring/uptime?project={GCP_PROJECT}",
    "billing": "https://console.cloud.google.com/billing",
    "repo": f"https://github.com/{REPO}",
}
