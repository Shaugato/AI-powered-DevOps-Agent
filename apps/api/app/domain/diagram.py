from __future__ import annotations

from .models import ArchitectureBlueprint


def render_mermaid(blueprint: ArchitectureBlueprint) -> str:
    lines = [
        "flowchart TD",
        '    users["Users"] --> dns["Route 53"]',
        '    dns --> edge["CloudFront"]',
    ]

    if blueprint.compute_service == "aws_s3_static_site":
        lines.append('    edge --> site["S3 Static Site"]')
    elif blueprint.compute_service == "aws_lambda":
        lines.append('    edge --> api["API Gateway"]')
        lines.append('    api --> compute["AWS Lambda"]')
    else:
        compute_label = {
            "aws_ecs_fargate": "ECS Fargate Service",
            "aws_ec2": "EC2 Service",
            "aws_eks": "Amazon EKS",
        }.get(blueprint.compute_service, blueprint.compute_service.replace("aws_", "").replace("_", " ").title())
        lines.append('    edge --> alb["Application Load Balancer"]')
        lines.append(f'    alb --> compute["{compute_label}"]')

    if blueprint.database_service != "none":
        database_label = {
            "aws_aurora_postgresql": "Aurora PostgreSQL",
            "aws_rds_postgresql": "RDS PostgreSQL",
            "aws_dynamodb": "DynamoDB",
        }.get(blueprint.database_service, blueprint.database_service.replace("aws_", "").replace("_", " ").title())
        if blueprint.compute_service == "aws_s3_static_site":
            lines.append(f'    site -. optional dynamic path .-> db["{database_label}"]')
        else:
            lines.append(f'    compute --> db["{database_label}"]')

    if blueprint.compute_service == "aws_lambda" and "aws_api_gateway" in blueprint.delivery_services and blueprint.database_service != "none":
        lines.append('    compute --> logs["CloudWatch / X-Ray"]')
    elif blueprint.compute_service != "aws_s3_static_site":
        lines.append('    compute --> logs["CloudWatch / X-Ray"]')
    else:
        lines.append('    site --> logs["CloudWatch / Access Logs"]')

    if blueprint.cache_service:
        lines.append('    compute --> cache["ElastiCache Redis"]')
    if "aws_waf" in blueprint.security_services:
        lines.append('    edge -. protected by .-> waf["AWS WAF"]')
    if len(blueprint.regions) > 1:
        lines.append('    dns --> failover["Secondary Region Standby"]')

    return "\n".join(lines)
