# Workload chart or own chart

## What the workload chart renders

Read from `deployment/charts/workload/templates/` at Eksplane v0.5.1:

| Template | Renders | Controlled by |
|---|---|---|
| `deployment.yaml` | one Deployment or StatefulSet with one application container named `workload` and one port named `http` | `kind`, `replicaCount`, `containerPort`, `image.*`, `env`, `envFrom`, probes, `resources`, `volumes`, `volumeMounts`, `initContainers`, `extraContainers`, `lifecycle`, scheduling values |
| `service.yaml` | one Service, one port, target `http` | `service.enabled`, `service.type`, `service.port` |
| `headless-service.yaml` | a headless Service named `<release>-peers`, only for `kind: StatefulSet` | `statefulSet.publishNotReadyAddresses` |
| `ingress.yaml` | one Ingress, one path for every host, backend the Service port | `ingress.*`; class `alb` with IP targets by default; internal unless the annotation `alb.ingress.kubernetes.io/scheme: internet-facing` is supplied |
| `migration.yaml` | one Job as a `pre-install,pre-upgrade` hook | `migration.*`; a failed Job fails the release and is kept for inspection |
| `serviceaccount.yaml` | one ServiceAccount | `serviceAccount.*` |

It renders no rollout `strategy`, so a Deployment uses the Kubernetes default (25% unavailable, rounded down: zero for fewer than four replicas). It renders no HorizontalPodAutoscaler, PodDisruptionBudget, CronJob, DaemonSet, NetworkPolicy or second Service.

Resource names come from the release name, cut to 53 characters.

## Use the workload chart when

All of these hold: one image; one port that takes traffic; a Deployment or a StatefulSet; nothing from the "renders no" list is needed today. Copy it without changes so that a later platform version can replace it:

```bash
mkdir -p charts
cp -R /path/to/eksplane/deployment/charts/workload charts/workload
```

The project's `HELM_CHART` is then `charts/workload` and `HELM_VALUES_FILE` is `deploy.values.yaml`, the values in Eksplane's paired-project example.

## Use the application's own chart when

Any criterion in step 2 of the skill holds. The `deploy-helm` recipe then imposes exactly one requirement, stated in `deployment/README.md`: the chart must consume `image.repository` and `image.tag`, because the recipe passes the built image with `--set-literal "image.repository=..."` and `--set-literal "image.tag=..."` and nothing else.

Check it with values the chart cannot contain by accident:

```bash
rendered=$(mktemp)
helm template --namespace=dev --values=deploy.values.yaml \
  --set-literal "image.repository=probe.invalid/app" --set-literal "image.tag=probe-1" \
  -- probe path/to/chart > "$rendered"
python3 scripts/check_render.py "$rendered" --image probe.invalid/app:probe-1
```

`scripts/check_render.py` is in this skill's directory. If it reports `no container uses image probe.invalid/app:probe-1`, find where the chart builds the image string (`git grep -n 'image:' path/to/chart/templates`) and choose with the developer:

1. Change the template to `"{{ .Values.image.repository }}:{{ .Values.image.tag }}"` and move the old default into the chart's `values.yaml` under `image.repository` and `image.tag`. Other users of the chart keep working because the defaults are unchanged.
2. Keep the chart's interface and give the release project its own `buildspec` in the application repository instead of `buildspec_template = "deploy-helm"`. Eksplane allows this; the application then owns that file.

A chart with several workloads must use the release image in the workload being released and may pin the others itself.

With an own chart also check, because the workload chart no longer does it for you:

- the rollout cannot leave zero ready pods (`check_render.py` reports it);
- every Deployment has a `readinessProbe`;
- the chart creates no Namespace; the platform has already created the environment's namespace, and the recipe installs into it with `--namespace`.
