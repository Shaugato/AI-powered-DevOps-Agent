from __future__ import annotations

from app.config import Settings
from app.domain.models import AwsConnectionRequest, AwsProvisioningRequest, AwsProvisioningResult
from app.runtime.aws import test_aws_connection
from app.runtime.aws_onboarding import _source_session, build_aws_onboarding_plan

try:
    from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound
except ImportError:  # pragma: no cover
    BotoCoreError = Exception
    ClientError = Exception
    NoCredentialsError = Exception
    ProfileNotFound = Exception

INLINE_POLICY_NAME = "AutoCloudReadOnlyPolicy"
ROLE_DESCRIPTION = "Read-only role for the AutoCloud advisory platform"


def _client_error_code(error: Exception) -> str:
    if isinstance(error, ClientError):
        return str(error.response.get("Error", {}).get("Code", ""))
    return ""


async def provision_aws_role(request: AwsProvisioningRequest, settings: Settings) -> AwsProvisioningResult:
    plan = await build_aws_onboarding_plan(request, settings)
    warnings: list[str] = []
    notes = list(plan.notes)

    if not settings.allow_cloud_mutation:
        notes.append("Cloud mutation is disabled. Enable ALLOW_CLOUD_MUTATION=true to let the platform create or update this IAM role for you.")
        return AwsProvisioningResult(
            status="mutation-disabled",
            mode="template",
            role_name=plan.role_name,
            role_arn=plan.role_arn,
            target_account_id=plan.target_account_id,
            inline_policy_name=INLINE_POLICY_NAME,
            validation_status="not-run",
            notes=notes,
            warnings=warnings,
            cli_commands=plan.cli_commands,
        )

    if plan.status not in {"ready", "template"}:
        warnings.append("The platform could not resolve a usable base AWS profile, so automatic provisioning could not start.")
        return AwsProvisioningResult(
            status=plan.status,
            mode="template",
            role_name=plan.role_name,
            role_arn=plan.role_arn,
            target_account_id=plan.target_account_id,
            inline_policy_name=INLINE_POLICY_NAME,
            validation_status="not-run",
            notes=notes,
            warnings=warnings,
            cli_commands=plan.cli_commands,
        )

    if plan.base_account_id and plan.target_account_id and plan.base_account_id != plan.target_account_id:
        warnings.append(
            "Automatic role creation currently assumes your configured AWS profile is already authenticated into the target account. Cross-account bootstrap still needs a pre-existing admin path in that target account."
        )
        return AwsProvisioningResult(
            status="cross-account-bootstrap-required",
            mode="template",
            role_name=plan.role_name,
            role_arn=plan.role_arn,
            target_account_id=plan.target_account_id,
            inline_policy_name=INLINE_POLICY_NAME,
            validation_status="not-run",
            notes=notes,
            warnings=warnings,
            cli_commands=plan.cli_commands,
        )

    session = _source_session(settings)
    if session is None:
        warnings.append("The platform could not initialize boto3 from the configured AWS profile.")
        return AwsProvisioningResult(
            status="profile-unavailable",
            mode="template",
            role_name=plan.role_name,
            role_arn=plan.role_arn,
            target_account_id=plan.target_account_id,
            inline_policy_name=INLINE_POLICY_NAME,
            validation_status="not-run",
            notes=notes,
            warnings=warnings,
            cli_commands=plan.cli_commands,
        )

    iam = session.client("iam")
    created = False
    trust_policy_updated = False
    permission_policy_updated = False
    validation_status = "not-run"
    aws_context = None

    try:
        try:
            iam.get_role(RoleName=plan.role_name)
            notes.append("The IAM role already existed, so the platform updated it in place.")
        except ClientError as exc:
            code = _client_error_code(exc)
            if code not in {"NoSuchEntity", "NoSuchEntityException"}:
                raise
            iam.create_role(
                RoleName=plan.role_name,
                AssumeRolePolicyDocument=plan.trust_policy_json,
                Description=ROLE_DESCRIPTION,
                MaxSessionDuration=max(3600, settings.aws_assume_role_duration_seconds),
            )
            created = True
            notes.append("The IAM role did not exist, so the platform created it for you.")

        iam.update_assume_role_policy(RoleName=plan.role_name, PolicyDocument=plan.trust_policy_json)
        trust_policy_updated = True
        iam.put_role_policy(
            RoleName=plan.role_name,
            PolicyName=INLINE_POLICY_NAME,
            PolicyDocument=plan.permission_policy_json,
        )
        permission_policy_updated = True

        if request.auto_validate:
            aws_context = await test_aws_connection(
                AwsConnectionRequest(
                    label=f"{plan.role_name}-provisioned",
                    role_arn=plan.role_arn,
                    external_id=request.external_id,
                    regions=request.regions,
                ),
                settings,
            )
            validation_status = aws_context.status
            if aws_context.status == "connected-partial":
                warnings.extend(aws_context.notes)
            else:
                notes.append("The platform assumed the role successfully after provisioning.")

        status = "provisioned"
        if validation_status == "connected":
            status = "validated"
        elif validation_status == "connected-partial":
            status = "validated-partial"

        return AwsProvisioningResult(
            status=status,
            mode="apply",
            role_name=plan.role_name,
            role_arn=plan.role_arn,
            target_account_id=plan.target_account_id,
            inline_policy_name=INLINE_POLICY_NAME,
            created=created,
            trust_policy_updated=trust_policy_updated,
            permission_policy_updated=permission_policy_updated,
            validation_status=validation_status,
            notes=notes,
            warnings=warnings,
            cli_commands=plan.cli_commands,
            aws_context=aws_context,
        )
    except (ProfileNotFound, ClientError, BotoCoreError, NoCredentialsError) as exc:
        warnings.append(f"AWS provisioning failed: {exc}")
        return AwsProvisioningResult(
            status="failed",
            mode="apply",
            role_name=plan.role_name,
            role_arn=plan.role_arn,
            target_account_id=plan.target_account_id,
            inline_policy_name=INLINE_POLICY_NAME,
            created=created,
            trust_policy_updated=trust_policy_updated,
            permission_policy_updated=permission_policy_updated,
            validation_status=validation_status,
            notes=notes,
            warnings=warnings,
            cli_commands=plan.cli_commands,
        )

