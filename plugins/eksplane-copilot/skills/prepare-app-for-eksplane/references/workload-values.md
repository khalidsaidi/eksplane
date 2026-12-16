# Values the workload chart accepts

Taken from `deployment/charts/workload/values.schema.json` and `values.yaml` at Eksplane **v0.5.1**. If the chart copied into the repository is from another version, read its own two files; they win.

Helm validates the values against the schema before rendering anything, on `helm lint`, `helm template`, `helm install` and `helm upgrade`. The schema types the keys below and leaves every other key untyped.

## Typed keys

| Key | Type and limits | Default |
|---|---|---|
| `kind` | `Deployment` or `StatefulSet` | `Deployment` |
| `replicaCount` | integer, 0 or more | `1` |
| `containerPort` | integer, 1 to 65535 | `8080` |
| `image.repository`, `image.tag` | string | empty; supplied by the release job |
| `image.pullPolicy` | `Always`, `IfNotPresent` or `Never` | `IfNotPresent` |
| `nameOverride`, `fullnameOverride` | string | empty |
| `service.enabled` | boolean | `true` |
| `service.type` | string | `ClusterIP` |
| `service.port` | integer, 1 to 65535 | `80` |
| `ingress.enabled` | boolean | `false` |
| `ingress.className` | string | `alb` |
| `ingress.path` | string | `/` |
| `ingress.pathType` | `Exact`, `Prefix` or `ImplementationSpecific` | `Prefix` |
| `ingress.hosts` | list of strings | empty |
| `serviceAccount.create` | boolean | `true` |
| `serviceAccount.automountServiceAccountToken` | boolean | `false` |
| `serviceAccount.name` | string | empty |
| `migration.enabled` | boolean | `false` |
| `migration.automountServiceAccountToken` | boolean | `false` |
| `migration.serviceAccountName` | string | `default` |
| `migration.hooks` | string | `pre-install,pre-upgrade` |
| `migration.image` | string | empty |
| `migration.backoffLimit` | integer, 0 or more | `0` |
| `migration.activeDeadlineSeconds` | integer, 1 or more | `300` |
| `statefulSet.publishNotReadyAddresses` | boolean | `true` |
| `statefulSet.podManagementPolicy` | `OrderedReady` or `Parallel` | `OrderedReady` |

## The seven boolean switches

`service.enabled`, `ingress.enabled`, `serviceAccount.create`, `serviceAccount.automountServiceAccountToken`, `migration.enabled`, `migration.automountServiceAccountToken`, `statefulSet.publishNotReadyAddresses`.

Each must be a YAML boolean. `enabled: "true"` is a string and is rejected. With Helm 3.16 the rejection reads:

```text
Error: values don't meet the specifications of the schema(s) in the following chart(s):
workload:
- service.enabled: Invalid type. Expected: boolean, given: string
```

Other Helm versions word it differently; the key path and the two types are always there. The same applies to integers: `containerPort: "8080"` and `replicaCount: "2"` are rejected.

Values passed on the command line follow the same rule. `--set` converts `true` and numbers to their types; `--set-string` and `--set-literal` always produce strings, so never use them for these keys.

## Untyped keys, passed through as native Kubernetes

`command`, `args`, `env`, `envFrom`, `volumes`, `volumeMounts`, `resources`, `readinessProbe`, `livenessProbe`, `startupProbe`, `lifecycle`, `initContainers`, `extraContainers`, `podAnnotations`, `podSecurityContext`, `securityContext`, `nodeSelector`, `tolerations`, `affinity`, `imagePullSecrets`, `volumeClaimTemplates`, `statefulSet.updateStrategy`, `serviceAccount.annotations`, `ingress.annotations`, `ingress.tls`, and under `migration`: `command`, `args`, `env`, `envFrom`, `volumes`, `volumeMounts`, `resources`.

The schema does not check these, and `helm template` renders whatever is written. A misspelt key under `readinessProbe` renders and is refused only by the cluster during the release. Read the rendered Deployment after `helm template` and compare each of these blocks with what you meant.

Secrets, ConfigMaps and claims named in these blocks must already exist in the namespace. Platform-created ones come from the operator's `application_secrets`, `config_maps` and storage inputs; the Kubernetes name is the map key the operator chose.

## Messages the templates raise themselves

| Message | Raised when |
|---|---|
| `image.repository is required` / `image.tag is required` | either is empty at render time |
| `kind must be Deployment or StatefulSet` | `kind` is anything else |
| `volumeClaimTemplates requires kind: StatefulSet` | claims supplied with `kind: Deployment` |
| `ingress requires service.enabled` | ingress on, Service off |
| `ingress.hosts must be supplied` | ingress on, no hosts |
| `migration.image is required when migrations are enabled` | migrations on, no image |

## Configuration changes without a new image

A ConfigMap read through environment variables is not re-read by a running process. To roll pods for a configuration-only change, change a value under `podAnnotations` (the chart README's example is `configuration-revision: "config-002"`), which changes the pod template.
