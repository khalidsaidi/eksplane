---
name: prepare-app-for-eksplane
description: Prepares an application repository for delivery on Eksplane and proves the result locally. Use when someone asks to containerize, onboard or deploy their app on Eksplane or on an Eksplane EKS cluster, to write or fix deploy.values.yaml, to choose between Eksplane's workload chart and their own Helm chart, or when a local helm template or helm lint of that chart fails.
---

# Prepare an application for Eksplane

Run this in the developer's **application repository**. Eksplane's release job builds the repository's `Dockerfile`, then runs `helm upgrade --install` on a chart inside the same repository with `deploy.values.yaml`, overriding `image.repository` and `image.tag`. This skill finds what the application really listens on, writes those files, and proves them with the same flags the release job uses.

Do not use it to change the platform (Terraform inputs, clusters, environments) or to pin and start a release; `pin-release` does the second.

## Inputs to read first

- `Dockerfile` (or the path the developer names): `EXPOSE`, `ENV`, `USER`, `CMD`, `ENTRYPOINT`.
- The server's entry point and configuration files, found with the rules in [detect-port-and-health.md](references/detect-port-and-health.md).
- Any existing `Chart.yaml`, `charts/`, `deploy.values.yaml`, and how the application reads configuration and secrets (environment variable names only; never open `.env` files that hold values).
- Tools: `docker`, `helm` 3.12 or newer (the release recipe uses `--set-literal`), `git`, `python3`. Say what is missing before starting.

## Procedure

1. **Find the port and the health route.** Apply [detect-port-and-health.md](references/detect-port-and-health.md). Record the evidence as file and line. Stop and ask the developer when the rules there say the result is ambiguous; do not guess a port and do not write `/health` because examples use it.

2. **Choose the chart.** Use Eksplane's workload chart unless one of these is true, in which case use the application's own chart:
   - the repository already has a chart that is deployed elsewhere and must stay the source of truth;
   - the application needs more than one container port or Service port (the workload chart renders exactly one, named `http`);
   - it needs a resource the workload chart has no template for (the chart renders a Deployment or StatefulSet, a Service, a headless Service, an Ingress, a migration Job and a ServiceAccount, nothing else);
   - it needs a rollout `strategy`; the workload chart does not render one.

   Details for both paths: [chart-choice.md](references/chart-choice.md). Tell the developer which chart you chose and which criterion decided it.

3. **Put the chart in the repository.**
   - Workload chart: copy `deployment/charts/workload` from an Eksplane checkout at the platform's version to `charts/workload`. Ask for the checkout path; if there is none, clone the release tag the operator uses into a temporary directory outside this repository and copy from there. Do not edit the copied chart.
   - Own chart: leave it where it is and note its path for `HELM_CHART`.

4. **Write `deploy.values.yaml`** at the repository root, starting from [assets/deploy.values.yaml](assets/deploy.values.yaml) and the typed keys in [workload-values.md](references/workload-values.md).
   - `containerPort`: the detected port. Probes: the detected route, or `tcpSocket` when there is none.
   - Never set `image.repository` or `image.tag` here; the release job supplies them.
   - Configuration: non-secret values under `env`. Secrets only as references (`envFrom.secretRef` or `env[].valueFrom.secretKeyRef`) to a Kubernetes Secret the platform creates from the operator's `application_secrets` input. List the Secret names and keys the application needs so the developer can hand them to the operator.
   - Booleans unquoted. `replicaCount` 2 or more when the application must stay reachable during a release.

5. **Prove it locally.** Every command must succeed before you report success. `REPO` and `TAG` are throwaway local names; `CHART` is `charts/workload` or the own chart's path; `NAME` is the release name; `ENV` is the target namespace, for example `dev`.

   ```bash
   docker build --file Dockerfile --tag "$REPO:$TAG" .
   helm lint "$CHART" --values=deploy.values.yaml \
     --set-literal "image.repository=$REPO" --set-literal "image.tag=$TAG"
   rendered=$(mktemp)
   helm template --namespace="$ENV" --values=deploy.values.yaml \
     --set-literal "image.repository=$REPO" --set-literal "image.tag=$TAG" \
     -- "$NAME" "$CHART" > "$rendered"
   python3 scripts/check_render.py "$rendered" --image "$REPO:$TAG" --port "$PORT"
   ```

   The `docker build` line is the release recipe's build command with its defaults (`DOCKERFILE=Dockerfile`, `BUILD_CONTEXT=.`); if the project will set those variables, use the same values here. The `helm template` flags are the ones `helm upgrade --install` receives in the release recipe, minus `--wait`, `--timeout` and `--atomic`, which need a cluster. `scripts/check_render.py` is in this skill's directory; it reads the rendered manifests and reports the failures in the table below.

   Then run the image and request the probe path, which proves the port and the route rather than assuming them:

   ```bash
   docker run --rm -d --name eksplane-probe -p "127.0.0.1:$PORT:$PORT" "$REPO:$TAG"
   curl --fail "http://127.0.0.1:$PORT$HEALTH_PATH"
   docker rm -f eksplane-probe
   ```

   If the container needs configuration to start, pass non-secret placeholders with `-e`; if it cannot start without real dependencies, say that this step was not run and why.

6. **Optional rehearsal on the practice installation.** When the developer has the machine described in Eksplane's `docs/try-it.md` (Linux x86-64, Docker, 4 CPUs, 16 GiB of memory, 70 GiB of free disk), release the application there before any AWS account is involved. The practice installation builds the repository's `HEAD` commit, so the developer commits the new files first (on a branch is fine). From the Eksplane checkout:

   ```bash
   bash tests/integration/run.sh practice /absolute/path/to/app
   bash tests/integration/run.sh shell -- eksplane-lab onboard <name> --port <port>
   bash tests/integration/run.sh shell -- eksplane-lab open dev service/<name>
   ```

   `<name>` is the application folder's name. It uses `charts/workload` and `deploy.values.yaml` from the commit when they exist and supplies its own when they do not; pass `--chart` and `--values` for other paths. `open` serves the application at `http://localhost:18090`. Starting takes about 45 minutes; ask before starting. Stop with `bash tests/integration/run.sh stop`.

7. **Report.** Files written, the port and route with their evidence, the chart decision and its criterion, each command run with its result, the Secret names and keys the operator must provide, and anything not verified.

## Done means

`docker build` succeeded; `helm lint` reports `0 chart(s) failed`; `helm template` printed manifests; `check_render.py` ended with `OK` and no warning you have not explained to the developer; and the `curl` against the running container returned success, or you stated why it could not run. Nothing is committed or pushed unless the developer asks.

## Failures

| Symptom | Cause | Fix |
|---|---|---|
| `helm lint` or `helm template` stops with a schema error naming a key such as `service.enabled` and the types boolean and string | A switch is written as a quoted string. The chart's schema requires YAML booleans for every enable/create switch. | Remove the quotes: `enabled: true`. The switches are listed in [workload-values.md](references/workload-values.md). |
| `check_render.py`: `no container uses image ...` | The application's own chart does not read `image.repository` and `image.tag`. The release would report success and keep running the chart's own image. | Make the chart's container image `{{ .Values.image.repository }}:{{ .Values.image.tag }}`, or keep the chart's interface and use an application-owned buildspec instead of the `deploy-helm` recipe. See [chart-choice.md](references/chart-choice.md). |
| `check_render.py`: `permits zero ready replicas` | One replica with `maxUnavailable: 1`. Helm's `--wait` accepts that rollout with no ready pod, so a green release would not mean the application serves. | Raise the replica count or set `maxUnavailable: 0`, then render again. |
| `check_render.py`: `no readinessProbe` | Pods count as ready as soon as the container starts. | Add the detected route as `readinessProbe`, or `tcpSocket` on port `http` when the application has no route. |
| `curl` fails with connection refused while the container log says it is listening | The process binds `127.0.0.1` inside the container. The same binding fails the probe in the cluster. | Bind `0.0.0.0` (see the stack table in [detect-port-and-health.md](references/detect-port-and-health.md)), rebuild, repeat step 5. |
| `helm template` fails with `image.repository is required` or `image.tag is required` | The two `--set-literal` flags are missing. | Use the commands in step 5 as written. |
| `helm template` fails with `ingress.hosts must be supplied`, `ingress requires service.enabled`, `migration.image is required when migrations are enabled`, `kind must be Deployment or StatefulSet` or `volumeClaimTemplates requires kind: StatefulSet` | The values enable a feature without what it needs. | Supply the named value or turn the feature off. |

## Never

- Never write a secret value into `deploy.values.yaml`, a chart, a Dockerfile, or a tfvars file. References only.
- Never read, print or copy `.env` files, key files or cloud credentials.
- Never edit the copied workload chart to make a check pass; change the values or choose the own-chart path.
- Never push an image, call AWS, or start a build from this skill.
