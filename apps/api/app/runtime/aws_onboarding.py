from __future__ import annotations

import json
from typing import Any

from app.config import Settings
from app.domain.models import AwsOnboardingPlan, AwsOnboardingRequest

try:
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound
except ImportError:  # pragma: no cover - dependency is installed in normal runtime
    boto3 = None
    BotoCoreError = Exception
    ClientError = Exception
    NoCredentialsError = Exception
    ProfileNotFound = Exception


READ_ONLY_ACTIONS = [
    "sts:GetCallerIdentity",
    "ce:GetCostAndUsage",
    "ec2:DescribeRegions",
    "ec2:DescribeVpcs",
    "ecs:ListClusters",
    "rds:DescribeDBInstances",
    "elasticache:DescribeCacheClusters",
    "lambda:ListFunctions",
    "s3:ListAllMyBuckets",
    "cloudfront:ListDistributions",
]


def _source_session(settings: Settings):
    if boto3 is None:
        return None
    kwargs: dict[str, Any] = {}
    if settings.aws_profile_name:
        kwargs["profile_name"] = settings.aws_profile_name
    if settings.aws_default_region:
        kwargs["region_name"] = settings.aws_default_region
    return boto3.Session(**kwargs)


def _pretty_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, indent=2)


async def build_aws_onboarding_plan(request: AwsOnboardingRequest, settings: Settings) -> AwsOnboardingPlan:
    base_profile_name = settings.aws_profile_name or "default-credential-chain"
    base_account_id: str | None = None
    base_principal_arn: str | None = None
    status = "template"
    notes: list[str] = []

    if boto3 is None:
        status = "sdk-unavailable"
        notes.append("boto3 is unavailable, so this onboarding plan is rendered as a static template.")
    else:
        try:
            session = _source_session(settings)
            if session is None:
                raise RuntimeError("Unable to initialize a boto3 session.")
            caller = session.client("sts").get_caller_identity()
            base_account_id = str(caller.get("Account"))
            base_principal_arn = str(caller.get("Arn"))
            status = "ready"
            notes.append("Base AWS credentials are valid and can be used to create or validate the advisory role.")
        except (ProfileNotFound, ClientError, BotoCoreError, NoCredentialsError, RuntimeError) as exc:
            status = "profile-unavailable"
            notes.append(f"Base AWS credentials could not be resolved for onboarding: {exc}")

    target_account_id = request.target_account_id or base_account_id or "<account-id>"
    principal_account = base_account_id or "<source-account-id>"
    role_name = request.role_name or "ReadOnlyAutocloud"
    role_arn = f"arn:aws:iam::{target_account_id}:role/{role_name}"
    principal_arn = f"arn:aws:iam::{principal_account}:root"

    trust_policy: dict[str, Any] = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"AWS": principal_arn},
                "Action": "sts:AssumeRole",
            }
        ],
    }
    if request.external_id:
        trust_policy["Statement"][0]["Condition"] = {"StringEquals": {"sts:ExternalId": request.external_id}}
        notes.append("An external ID is configured, so the trust policy includes a StringEquals guard on sts:ExternalId.")
    else:
        notes.append("External ID is empty; this onboarding plan assumes same-account or directly trusted usage.")

    permission_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": READ_ONLY_ACTIONS,
                "Resource": "*",
            }
        ],
    }

    profile_suffix = f" --profile {settings.aws_profile_name}" if settings.aws_profile_name else ""
    cli_commands = [
        f"aws iam create-role --role-name {role_name} --assume-role-policy-document file://trust-policy.json --description \"Read-only role for the AutoCloud advisory platform\"{profile_suffix}",
        f"aws iam put-role-policy --role-name {role_name} --policy-name AutoCloudReadOnlyPolicy --policy-document file://permission-policy.json{profile_suffix}",
        f"aws iam get-role --role-name {role_name}{profile_suffix} --query \"Role.Arn\" --output text",
    ]

    console_steps = [
        "Open IAM and create or inspect the ReadOnlyAutocloud role.",
        "Apply the trust policy shown below so the platform's base account can assume the role.",
        "Attach the custom read-only permissions policy shown below, or use the broader AWS managed ReadOnlyAccess policy.",
        "Enable Cost Explorer in the billing console if ce:GetCostAndUsage is still denied.",
        "Paste the resulting role ARN into the platform UI and test the AWS connection.",
    ]

    if target_account_id.startswith("<"):
        notes.append("Target account ID could not be discovered automatically. Replace the placeholder account ID before using the CLI commands.")
    if base_profile_name == "default-credential-chain":
        notes.append("No explicit AWS profile is configured. The backend will use the default AWS SDK credential chain.")
    else:
        notes.append(f"The backend is configured to use the local AWS profile '{base_profile_name}' as the source principal.")

    return AwsOnboardingPlan(
        status=status,
        base_profile_name=base_profile_name,
        base_account_id=base_account_id,
        base_principal_arn=base_principal_arn,
        target_account_id=target_account_id if not target_account_id.startswith("<") else None,
        role_name=role_name,
        role_arn=role_arn,
        external_id=request.external_id,
        recommended_regions=request.regions,
        required_actions=READ_ONLY_ACTIONS,
        trust_policy_json=_pretty_json(trust_policy),
        permission_policy_json=_pretty_json(permission_policy),
        cli_commands=cli_commands,
        console_steps=console_steps,
        notes=notes,
    )