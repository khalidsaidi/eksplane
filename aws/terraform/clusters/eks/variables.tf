variable "aws_region" {
  description = "AWS region for security policies"
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]*[0-9]$", var.aws_region))
    error_message = "Use an AWS region identifier."
  }
}

variable "cluster_environment" {
  description = "Cluster environment name (e.g., non-prod, prod)"
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9][A-Za-z0-9_-]*$", var.cluster_environment))
    error_message = "Use a cluster-class identifier without spaces or path/shell characters."
  }
}


variable "node_group_desired_capacity" {
  description = "Desired capacity for EKS node group"
  type        = number

  validation {
    condition     = var.node_group_desired_capacity >= 0 && floor(var.node_group_desired_capacity) == var.node_group_desired_capacity
    error_message = "Use a whole number of nodes, zero or more."
  }
}

variable "node_group_max_capacity" {
  description = "Maximum capacity for EKS node group"
  type        = number

  validation {
    condition     = var.node_group_max_capacity >= 1 && floor(var.node_group_max_capacity) == var.node_group_max_capacity
    error_message = "Use a whole number of nodes, one or more."
  }
}

variable "node_group_min_capacity" {
  description = "Minimum capacity for EKS node group"
  type        = number

  validation {
    condition     = var.node_group_min_capacity >= 0 && floor(var.node_group_min_capacity) == var.node_group_min_capacity
    error_message = "Use a whole number of nodes, zero or more."
  }
}

variable "node_instance_type" {
  description = "Instance type for EKS nodes"
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]*\\.[a-z0-9-]+$", var.node_instance_type))
    error_message = "Use an EC2 instance type such as m5.2xlarge."
  }
}

variable "node_disk_size" {
  description = "Optional node root-disk size in GiB. Omit to retain the AWS default; changing it can replace the node group."
  type        = number
  default     = null

  validation {
    condition     = var.node_disk_size == null ? true : var.node_disk_size >= 20 && floor(var.node_disk_size) == var.node_disk_size
    error_message = "Use a whole number of GiB, 20 or more, or omit it."
  }
}

variable "eks_version" {
  description = "An EKS Kubernetes version currently offered in the target region. Check support status before creating or upgrading a cluster."
  type        = string

  validation {
    condition     = can(regex("^1\\.[0-9]{2}$", var.eks_version))
    error_message = "Use a Kubernetes minor version such as 1.37, without a patch number."
  }
}

variable "ssh_key_name" {
  description = "SSH key name for connecting to the EKS nodes"
  type        = string

  validation {
    condition     = trimspace(var.ssh_key_name) != ""
    error_message = "Name the EC2 key pair for the nodes."
  }
}

variable "node_version" {
  description = "Optional staged-upgrade override. By default managed nodes follow the configured control-plane version."
  type        = string
  default     = null

  validation {
    condition     = var.node_version == null ? true : can(regex("^1\\.[0-9]{2}$", var.node_version))
    error_message = "Use a Kubernetes minor version such as 1.36, without a patch number, or omit it."
  }
}
