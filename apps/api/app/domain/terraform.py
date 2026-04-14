from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from .models import ArchitectureBlueprint, RequirementSpec, TerraformDraft, TerraformFile


def _root_main_tf(requirements: RequirementSpec, blueprint: ArchitectureBlueprint) -> str:
    compute_vars = (
        """
  private_subnet_ids = module.network.private_subnet_ids
  vpc_id             = module.network.vpc_id
  desired_count      = 4
""".rstrip()
        if blueprint.compute_service in {"aws_ecs_fargate", "aws_ec2", "aws_eks"}
        else ""
    )
    cache_module = (
        """
module "cache" {
  source      = "./modules/cache"
  name_prefix = var.name_prefix
  subnet_ids  = module.network.private_subnet_ids
}
""".strip()
        if blueprint.cache_service
        else ""
    )
    return f"""
terraform {{
  required_version = ">= 1.6.0"
  required_providers {{
    aws = {{
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }}
  }}
}}

provider "aws" {{
  region = var.primary_region
}}

module "network" {{
  source          = "./modules/network"
  name_prefix     = var.name_prefix
  primary_region  = var.primary_region
  network_profile = "{blueprint.network_profile}"
}}

module "compute" {{
  source      = "./modules/compute"
  name_prefix = var.name_prefix
  compute_mode = "{blueprint.compute_service}"
{compute_vars}
}}

module "data" {{
  source             = "./modules/data"
  name_prefix        = var.name_prefix
  database_mode      = "{blueprint.database_service}"
  private_subnet_ids = module.network.private_subnet_ids
  kms_key_arn        = module.network.kms_key_arn
}}

{cache_module}
""".strip()


def _variables_tf(requirements: RequirementSpec) -> str:
    return f"""
variable "name_prefix" {{
  type    = string
  default = "{requirements.workload_name}"
}}

variable "primary_region" {{
  type    = string
  default = "{requirements.regions[0]}"
}}
""".strip()


def _outputs_tf() -> str:
    return """
output "vpc_id" {
  value = module.network.vpc_id
}

output "service_name" {
  value = module.compute.service_name
}
""".strip()


def _network_module() -> str:
    return """
resource "aws_kms_key" "platform" {
  description             = "Platform baseline CMK"
  deletion_window_in_days = 7
  enable_key_rotation     = true
}

resource "aws_vpc" "main" {
  cidr_block           = "10.20.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true
}

resource "aws_subnet" "private_a" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.20.10.0/24"
  availability_zone       = "${var.primary_region}a"
  map_public_ip_on_launch = false
}

resource "aws_subnet" "private_b" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.20.11.0/24"
  availability_zone       = "${var.primary_region}b"
  map_public_ip_on_launch = false
}

resource "aws_subnet" "public_a" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.20.1.0/24"
  availability_zone       = "${var.primary_region}a"
  map_public_ip_on_launch = true
}

output "private_subnet_ids" {
  value = [aws_subnet.private_a.id, aws_subnet.private_b.id]
}

output "vpc_id" {
  value = aws_vpc.main.id
}

output "kms_key_arn" {
  value = aws_kms_key.platform.arn
}
""".strip()


def _network_variables() -> str:
    return """
variable "name_prefix" {
  type = string
}

variable "primary_region" {
  type = string
}

variable "network_profile" {
  type = string
}
""".strip()


def _compute_module() -> str:
    return """
variable "name_prefix" {
  type = string
}

variable "compute_mode" {
  type = string
}

variable "private_subnet_ids" {
  type    = list(string)
  default = []
}

variable "subnet_ids" {
  type    = list(string)
  default = []
}

variable "vpc_id" {
  type    = string
  default = ""
}

variable "desired_count" {
  type    = number
  default = 2
}

resource "aws_ecs_cluster" "this" {
  count = var.compute_mode == "aws_ecs_fargate" ? 1 : 0
  name  = "${var.name_prefix}-cluster"
}

resource "aws_security_group" "service" {
  count       = contains(["aws_ecs_fargate", "aws_ec2", "aws_eks"], var.compute_mode) ? 1 : 0
  name        = "${var.name_prefix}-svc"
  description = "HTTPS ingress only"
  vpc_id      = var.vpc_id

  ingress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_iam_role" "lambda" {
  count = var.compute_mode == "aws_lambda" ? 1 : 0
  name  = "${var.name_prefix}-lambda-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17",
    Statement = [{
      Effect = "Allow",
      Principal = { Service = "lambda.amazonaws.com" },
      Action = "sts:AssumeRole"
    }]
  })
}

resource "aws_lambda_function" "this" {
  count            = var.compute_mode == "aws_lambda" ? 1 : 0
  function_name    = "${var.name_prefix}-function"
  role             = aws_iam_role.lambda[0].arn
  runtime          = "python3.12"
  handler          = "lambda_function.handler"
  filename         = "placeholder.zip"
  source_code_hash = filebase64sha256("placeholder.zip")
}

resource "aws_s3_bucket" "static_site" {
  count  = var.compute_mode == "aws_s3_static_site" ? 1 : 0
  bucket = "${var.name_prefix}-site"
}

resource "aws_s3_bucket_website_configuration" "static_site" {
  count  = var.compute_mode == "aws_s3_static_site" ? 1 : 0
  bucket = aws_s3_bucket.static_site[0].id

  index_document {
    suffix = "index.html"
  }
}

output "service_name" {
  value = var.compute_mode == "aws_lambda" ? aws_lambda_function.this[0].function_name : var.compute_mode == "aws_s3_static_site" ? aws_s3_bucket.static_site[0].bucket : "${var.name_prefix}-service"
}
""".strip()


def _data_module() -> str:
    return """
variable "name_prefix" {
  type = string
}

variable "database_mode" {
  type = string
}

variable "private_subnet_ids" {
  type = list(string)
}

variable "kms_key_arn" {
  type = string
}

resource "aws_db_subnet_group" "this" {
  name       = "${var.name_prefix}-db"
  subnet_ids = var.private_subnet_ids
}

resource "aws_db_instance" "postgres" {
  count                       = var.database_mode == "aws_rds_postgresql" ? 1 : 0
  identifier                  = "${var.name_prefix}-postgres"
  engine                      = "postgres"
  instance_class              = "db.t4g.medium"
  allocated_storage           = 100
  username                    = "platform_admin"
  manage_master_user_password = true
  db_subnet_group_name        = aws_db_subnet_group.this.name
  storage_encrypted           = true
  kms_key_id                  = var.kms_key_arn
  publicly_accessible         = false
  skip_final_snapshot         = false
  backup_retention_period     = 7
}

resource "aws_rds_cluster" "aurora" {
  count                           = var.database_mode == "aws_aurora_postgresql" ? 1 : 0
  cluster_identifier              = "${var.name_prefix}-aurora"
  engine                          = "aurora-postgresql"
  manage_master_user_password     = true
  storage_encrypted               = true
  kms_key_id                      = var.kms_key_arn
  db_subnet_group_name            = aws_db_subnet_group.this.name
  backup_retention_period         = 7
  skip_final_snapshot             = false
}
""".strip()


def _cache_module() -> str:
    return """
variable "name_prefix" {
  type = string
}

variable "subnet_ids" {
  type = list(string)
}

resource "aws_elasticache_subnet_group" "this" {
  name       = "${var.name_prefix}-cache"
  subnet_ids = var.subnet_ids
}

resource "aws_elasticache_replication_group" "this" {
  replication_group_id       = "${var.name_prefix}-cache"
  description                = "Advisory cache layer"
  node_type                  = "cache.t4g.small"
  num_cache_clusters         = 2
  automatic_failover_enabled = true
  subnet_group_name          = aws_elasticache_subnet_group.this.name
  at_rest_encryption_enabled = true
  transit_encryption_enabled = true
}
""".strip()


def _static_checks(files: list[TerraformFile]) -> list[str]:
    notes = []
    for terraform_file in files:
        content = terraform_file.content
        if 'from_port   = 22' in content and 'cidr_blocks = ["0.0.0.0/0"]' in content:
            notes.append(f"{terraform_file.path}: SSH is open to the world.")
        if "storage_encrypted           = true" not in content and "aws_db_instance" in content:
            notes.append(f"{terraform_file.path}: database encryption flag missing.")
        if "publicly_accessible         = false" not in content and "aws_db_instance" in content:
            notes.append(f"{terraform_file.path}: database is not explicitly private.")
    if not notes:
        notes.append("Static checks passed for public ingress, encryption, and private database defaults.")
    return notes


def _terraform_cli_validate(files: list[TerraformFile]) -> list[str]:
    terraform = shutil.which("terraform")
    if not terraform:
        return ["Terraform CLI not found; using built-in static validation only."]

    with tempfile.TemporaryDirectory(prefix="autocloud-tf-") as temp_dir:
        base = Path(temp_dir)
        placeholder = base / "placeholder.zip"
        placeholder.parent.mkdir(parents=True, exist_ok=True)
        placeholder.write_bytes(b"placeholder")
        for terraform_file in files:
            target = base / terraform_file.path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(terraform_file.content, encoding="utf-8")
        init = subprocess.run([terraform, "init", "-backend=false"], cwd=base, capture_output=True, text=True)
        if init.returncode != 0:
            return [f"terraform init failed: {init.stderr.strip()}"]
        validate = subprocess.run([terraform, "validate"], cwd=base, capture_output=True, text=True)
        if validate.returncode != 0:
            return [f"terraform validate failed: {validate.stderr.strip()}"]
        return ["terraform validate succeeded."]


def render_terraform(requirements: RequirementSpec, blueprint: ArchitectureBlueprint) -> TerraformDraft:
    files = [
        TerraformFile("main.tf", _root_main_tf(requirements, blueprint)),
        TerraformFile("variables.tf", _variables_tf(requirements)),
        TerraformFile("outputs.tf", _outputs_tf()),
        TerraformFile("modules/network/main.tf", _network_module()),
        TerraformFile("modules/network/variables.tf", _network_variables()),
        TerraformFile("modules/compute/main.tf", _compute_module()),
        TerraformFile("modules/data/main.tf", _data_module()),
    ]
    if blueprint.cache_service:
        files.append(TerraformFile("modules/cache/main.tf", _cache_module()))

    validation_notes = _static_checks(files) + _terraform_cli_validate(files)
    validation_status = "passed" if not any("failed" in note.lower() for note in validation_notes) else "warning"
    return TerraformDraft(
        summary="Advisory Terraform bundle aligned to the currently selected compute and database services.",
        validation_status=validation_status,
        validation_notes=validation_notes,
        files=files,
    )