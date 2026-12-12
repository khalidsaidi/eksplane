resource "helm_release" "aws_ebs_csi_driver" {
  name       = "aws-ebs-csi-driver"
  namespace  = "kube-system"
  repository = "https://kubernetes-sigs.github.io/aws-ebs-csi-driver"
  chart      = "aws-ebs-csi-driver"
  version    = "2.70.0"

  set = [
    { name = "controller.region", value = data.terraform_remote_state.eks.outputs.aws_region },
    { name = "controller.serviceAccount.create", value = "true" },
    { name = "controller.serviceAccount.name", value = "ebs-csi-controller-sa" },
    { name = "node.serviceAccount.create", value = "true" },
    { name = "node.serviceAccount.name", value = "ebs-csi-node-sa" },
    { name = "controller.serviceAccount.annotations.eks\\.amazonaws\\.com/role-arn", value = aws_iam_role.ebs_csi_driver_role.arn },
  ]

  depends_on = [aws_iam_role_policy_attachment.amazon_ebs_csi_driver_policy]

}
