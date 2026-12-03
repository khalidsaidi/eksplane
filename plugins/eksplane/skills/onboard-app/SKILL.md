---
name: onboard-app
description: Prepare an application to run on Eksplane - Dockerfile, the workload Helm chart and values, ECR repository, and the paired CodeBuild image/release projects in app_deploy. Use when someone wants to deploy, onboard or containerize an app for Eksplane, or edit codebuild_projects, application_secrets or config_maps.
---

# Onboard an application

Eksplane supplies the cluster and delivery; the application supplies its image, chart and runtime needs. Read `docs/application-boundary.md` and `docs/configuration-contracts.md` (or `search_docs`) before changing anything.

## In the application repository

1. A `Dockerfile` that builds the service.
2. A chart. Copy `deployment/charts/workload` from the Eksplane checkout into `charts/workload`, unless the app has its own chart that reads `image.repository` and `image.tag`.
3. `deploy.values.yaml`: the service port, probes, resources and, if needed, ingress (internal ALB by default; public needs `alb.ingress.kubernetes.io/scheme: internet-facing`). Check it with `check_chart_values`, and render with `helm template` when Helm is available.
4. Commit and push. Record the **full commit SHA** and pick a **unique image tag** for it.

## In the Eksplane configuration

1. The operator creates the ECR repository with `bash aws/terraform/scripts/create_ecr.sh <name>` and authorizes CodeBuild's GitHub access in the account and region. Eksplane doesn't create source credentials.
2. In the environment's `app_deploy` `.tfvars`, **replace** `codebuild_projects = {}` with the map from `deployment/examples/build-project.tfvars.example`. Replace it; don't add a second assignment. Then set:
   - both `repository_url` and both `source_version` to the same repo and full commit;
   - both `IMAGE_REPOSITORY` to the ECR URI **in this environment's region** (the example says `us-east-1`);
   - both `IMAGE_TAG` to the same tag;
   - the runner `image`s (Docker + AWS CLI for the build, AWS CLI + Helm ≥ 3.12 for the release);
   - `RELEASE_NAME`.

   Leave `AUTO` only on the bindings that resolve it: `EKS_CLUSTER_NAME`, `EKS_KUBECTL_ROLE_ARN`, `CLUSTER_REGION`, `ARTIFACT_REGION`, `ECR_REGISTRY`, `NAMESPACE`, `ENVIRONMENT`.
3. Add `application_secrets` (secret name → Secrets Manager id and key map) and `config_maps` if the app needs them. Secret values live in Secrets Manager; never write them into tfvars.
4. Run `check_tfvars` (component `environments/app_deploy`, with the backend content). It catches mismatched commit, tag or repository between the two projects, misplaced `AUTO`, wrong-region ECR URIs and missing `privileged_mode`.

Then apply `app_deploy` and run the build and release with the `deploy` skill.
