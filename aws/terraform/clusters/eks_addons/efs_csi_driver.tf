# In efs_csi_driver.tf

resource "helm_release" "aws_efs_csi_driver" {
  name       = "aws-efs-csi-driver"
  namespace  = "kube-system"
  repository = "https://kubernetes-sigs.github.io/aws-efs-csi-driver"
  chart      = "aws-efs-csi-driver"
  version    = "5.0.0"

  set = [
    { name = "controller.serviceAccount.create", value = "true" },
    { name = "controller.serviceAccount.name", value = "efs-csi-controller-sa" },
    { name = "node.serviceAccount.create", value = "true" },
    { name = "node.serviceAccount.name", value = "efs-csi-node-sa" },
    { name = "controller.serviceAccount.annotations.eks\\.amazonaws\\.com/role-arn", value = aws_iam_role.efs_csi_driver_role.arn },
  ]

  depends_on = [aws_iam_role_policy_attachment.amazon_efs_csi_driver_policy]

}
