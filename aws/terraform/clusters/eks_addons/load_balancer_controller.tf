resource "helm_release" "aws_load_balancer_controller" {
  name       = "aws-load-balancer-controller"
  namespace  = "kube-system"
  repository = "https://aws.github.io/eks-charts"
  chart      = "aws-load-balancer-controller"
  version    = "3.7.1"

  set = [
    { name = "clusterName", value = data.terraform_remote_state.eks.outputs.eks_cluster_id },
    { name = "region", value = var.aws_region },
    { name = "serviceAccount.create", value = "true" },
    { name = "serviceAccount.name", value = "aws-load-balancer-controller" },
    { name = "vpcId", value = data.terraform_remote_state.network.outputs.vpc_id },
    { name = "serviceAccount.annotations.eks\\.amazonaws\\.com/role-arn", value = aws_iam_role.aws_load_balancer_controller_role.arn },
    { name = "webhookNamespaceSelectors", value = "" },
    { name = "enableServiceMutatorWebhook", value = "true" },
    { name = "enableEndpointSlices", value = "true" },
    { name = "livenessProbe.initialDelaySeconds", value = "60" },
    { name = "readinessProbe.initialDelaySeconds", value = "30" },
  ]

  depends_on = [aws_iam_role_policy_attachment.load_balancer_controller_policy_attachment]
}
