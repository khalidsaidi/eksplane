# Controller IAM policies

The `prod` and `non-prod` policy files use the upstream policy for AWS Load Balancer Controller **v3.7.1**, matching chart **3.7.1** in `load_balancer_controller.tf`.

Source: https://github.com/kubernetes-sigs/aws-load-balancer-controller/blob/v3.7.1/docs/install/iam_policy.json

The policy covers the controller's AWS integrations, including ACM certificate discovery and optional ALB authentication. These are controller capabilities, not bundled application services. Keep the policy aligned when changing the controller version. The upstream Apache 2.0 license is included in `LICENSE.aws-load-balancer-controller`.

The EBS driver uses chart **2.69.0** / driver **v1.69.0** with AWS's [AmazonEBSCSIDriverPolicyV2](https://docs.aws.amazon.com/aws-managed-policy/latest/reference/AmazonEBSCSIDriverPolicyV2.html). The managed-policy ARN is `arn:aws:iam::aws:policy/AmazonEBSCSIDriverPolicyV2` (there is no `service-role/` path). Dynamic volumes receive the driver's ownership tags automatically. Externally created EBS volumes and snapshots need the permitted ownership tags, normally `ebs.csi.aws.com/cluster=true`; customer-managed KMS keys require corresponding key permissions. See the [driver's permission contract](https://github.com/kubernetes-sigs/aws-ebs-csi-driver/blob/v1.69.0/docs/install.md#set-up-driver-permissions).

## Upgrading an existing cluster to controller v3

Helm installs the controller's CRDs only on first install. On a cluster that already runs an older controller, apply the current CRDs before the chart upgrade:

```
kubectl apply -k "github.com/aws/eks-charts/stable/aws-load-balancer-controller/crds?ref=master"
```

New clusters need nothing extra.
