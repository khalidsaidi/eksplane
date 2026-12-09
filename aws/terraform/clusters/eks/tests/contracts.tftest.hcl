mock_provider "aws" {}
mock_provider "aws" { alias = "default" }
mock_provider "tls" {}
override_data {
  target = data.terraform_remote_state.network
  values = { outputs = { private_subnet_ids = ["subnet-12345678", "subnet-87654321"], bastion_sg_id = "sg-12345678" } }
}
override_data {
  target = data.terraform_remote_state.security
  values = { outputs = {
    eks_cluster_role_arn    = "arn:aws:iam::111122223333:role/cluster"
    eks_node_group_role_arn = "arn:aws:iam::111122223333:role/nodes"
    eks_nodes_sg_id         = "sg-87654321"
  } }
}
variables {
  aws_region                  = "us-east-1"
  cluster_environment         = "non-prod"
  eks_version                 = "1.37"
  node_instance_type          = "t3.medium"
  node_group_desired_capacity = 2
  node_group_min_capacity     = 1
  node_group_max_capacity     = 3
  ssh_key_name                = "fixture"
}
run "nodes_follow_cluster" {
  command = plan
  assert {
    condition     = aws_eks_node_group.default.version == aws_eks_cluster.this.version
    error_message = "A control-plane upgrade must also target the managed node version by default."
  }
}
run "staged_node_upgrade_and_explicit_disk" {
  command = plan
  variables {
    node_version   = "1.36"
    node_disk_size = 60
  }
  assert {
    condition     = aws_eks_node_group.default.version == "1.36" && aws_eks_node_group.default.disk_size == 60
    error_message = "Explicit staging and disk choices must reach the managed node group."
  }
}
run "rejects_a_version_that_is_not_a_kubernetes_minor" {
  command = plan
  variables {
    eks_version = "banana"
  }
  expect_failures = [var.eks_version]
}
run "rejects_a_patch_level_version" {
  command = plan
  variables {
    eks_version = "1.37.2"
  }
  expect_failures = [var.eks_version]
}
run "rejects_an_instance_type_that_is_not_one" {
  command = plan
  variables {
    node_instance_type = "large"
  }
  expect_failures = [var.node_instance_type]
}
run "rejects_fractional_or_negative_capacity" {
  command = plan
  variables {
    node_group_min_capacity     = -1
    node_group_desired_capacity = 1.5
  }
  expect_failures = [var.node_group_min_capacity, var.node_group_desired_capacity]
}
run "rejects_desired_capacity_above_the_maximum" {
  command = plan
  variables {
    node_group_desired_capacity = 99
  }
  expect_failures = [aws_eks_node_group.default]
}
run "rejects_nodes_newer_than_the_control_plane" {
  command = plan
  variables {
    node_version = "1.38"
  }
  expect_failures = [aws_eks_node_group.default]
}
run "rejects_nodes_more_than_three_minors_behind" {
  command = plan
  variables {
    node_version = "1.33"
  }
  expect_failures = [aws_eks_node_group.default]
}
run "rejects_a_disk_smaller_than_the_node_image" {
  command = plan
  variables {
    node_disk_size = 8
  }
  expect_failures = [var.node_disk_size]
}
