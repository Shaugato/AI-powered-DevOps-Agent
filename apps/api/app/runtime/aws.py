from __future__ import annotations

import uuid
from typing import Any, Callable

from app.config import Settings
from app.domain.models import AwsConnectionRequest, AwsReadOnlyContext

try:
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound
except ImportError:  # pragma: no cover - dependency is installed in normal runtime
    boto3 = None
    BotoCoreError = Exception
    ClientError = Exception
    NoCredentialsError = Exception
    ProfileNotFound = Exception


def _client_error_details(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, ClientError):
        error = exc.response.get("Error", {})
        return str(error.get("Code", "ClientError")), str(error.get("Message", str(exc)))
    return exc.__class__.__name__, str(exc)


def _summarize_distribution_count(response: dict[str, Any]) -> int:
    distribution_list = response.get("DistributionList") or {}
    return int(distribution_list.get("Quantity", 0) or 0)


def _record_call(
    checks: list[str],
    notes: list[str],
    label: str,
    callback: Callable[[], Any],
    on_success: Callable[[Any], None] | None = None,
) -> bool:
    try:
        result = callback()
        checks.append(f"{label} succeeded")
        if on_success:
            on_success(result)
        return True
    except (ClientError, BotoCoreError, NoCredentialsError) as exc:
        code, message = _client_error_details(exc)
        notes.append(f"{label} failed: {code} - {message}")
        return False
    except Exception as exc:  # pragma: no cover - defensive boundary
        notes.append(f"{label} failed: {exc}")
        return False


def _source_session(settings: Settings):
    if boto3 is None:
        return None
    kwargs: dict[str, Any] = {}
    if settings.aws_profile_name:
        kwargs["profile_name"] = settings.aws_profile_name
    if settings.aws_default_region:
        kwargs["region_name"] = settings.aws_default_region
    return boto3.Session(**kwargs)


async def test_aws_connection(request: AwsConnectionRequest, settings: Settings) -> AwsReadOnlyContext:
    if boto3 is None:
        return AwsReadOnlyContext(
            id=uuid.uuid4().hex,
            label=request.label,
            status="sdk-unavailable",
            role_arn=request.role_arn,
            regions=request.regions,
            checks=[],
            inventory_summary={},
            notes=["boto3 is not installed in the runtime environment."],
        )

    if not request.role_arn:
        return AwsReadOnlyContext(
            id=uuid.uuid4().hex,
            label=request.label,
            status="unconfigured",
            role_arn=request.role_arn,
            regions=request.regions,
            checks=[],
            inventory_summary={},
            notes=["No role ARN supplied; returning a placeholder read-only context."],
        )

    notes: list[str] = []
    checks: list[str] = []
    inventory_summary: dict[str, str] = {
        "regions_requested": str(len(request.regions)),
    }
    if settings.aws_profile_name:
        inventory_summary["base_profile"] = settings.aws_profile_name
        notes.append(f"Base credentials were sourced from AWS profile '{settings.aws_profile_name}'.")
    else:
        notes.append("Base credentials were sourced from the default AWS credential chain.")

    try:
        source_session = _source_session(settings)
        if source_session is None:
            raise RuntimeError("boto3 session creation failed.")
        sts = source_session.client("sts")
        assume_kwargs: dict[str, Any] = {
            "RoleArn": request.role_arn,
            "RoleSessionName": "autocloud-advisory-session",
            "DurationSeconds": settings.aws_assume_role_duration_seconds,
        }
        if request.external_id:
            assume_kwargs["ExternalId"] = request.external_id
        assumed = sts.assume_role(**assume_kwargs)
        credentials = assumed["Credentials"]
        delegated = boto3.Session(
            aws_access_key_id=credentials["AccessKeyId"],
            aws_secret_access_key=credentials["SecretAccessKey"],
            aws_session_token=credentials["SessionToken"],
            region_name=settings.aws_default_region,
        )
        caller = delegated.client("sts").get_caller_identity()
        checks.append("sts:GetCallerIdentity succeeded")
        inventory_summary["assumed_account"] = str(caller.get("Account", "unknown"))
        inventory_summary["assumed_arn"] = str(caller.get("Arn", "unknown"))

        _record_call(
            checks,
            notes,
            "ec2:DescribeRegions",
            lambda: delegated.client("ec2", region_name=settings.aws_default_region).describe_regions(AllRegions=False),
            lambda result: inventory_summary.__setitem__("available_regions", str(len(result.get("Regions", [])))),
        )
        _record_call(
            checks,
            notes,
            "s3:ListBuckets",
            lambda: delegated.client("s3").list_buckets(),
            lambda result: inventory_summary.__setitem__("s3_buckets", str(len(result.get("Buckets", [])))),
        )
        _record_call(
            checks,
            notes,
            "cloudfront:ListDistributions",
            lambda: delegated.client("cloudfront").list_distributions(),
            lambda result: inventory_summary.__setitem__("cloudfront_distributions", str(_summarize_distribution_count(result))),
        )
        _record_call(
            checks,
            notes,
            "ce:GetCostAndUsage",
            lambda: delegated.client("ce", region_name="us-east-1").get_cost_and_usage(
                TimePeriod={"Start": "2025-01-01", "End": "2025-01-02"},
                Granularity="DAILY",
                Metrics=["UnblendedCost"],
            ),
            lambda _result: inventory_summary.__setitem__("cost_explorer", "available"),
        )

        for region in request.regions:
            region_key = region.strip()
            if not region_key:
                continue
            _record_call(
                checks,
                notes,
                f"ec2:DescribeVpcs ({region_key})",
                lambda region_name=region_key: delegated.client("ec2", region_name=region_name).describe_vpcs(),
                lambda result, region_name=region_key: inventory_summary.__setitem__(
                    f"vpcs.{region_name}", str(len(result.get("Vpcs", [])))
                ),
            )
            _record_call(
                checks,
                notes,
                f"ecs:ListClusters ({region_key})",
                lambda region_name=region_key: delegated.client("ecs", region_name=region_name).list_clusters(maxResults=100),
                lambda result, region_name=region_key: inventory_summary.__setitem__(
                    f"ecs_clusters.{region_name}", str(len(result.get("clusterArns", [])))
                ),
            )
            _record_call(
                checks,
                notes,
                f"rds:DescribeDBInstances ({region_key})",
                lambda region_name=region_key: delegated.client("rds", region_name=region_name).describe_db_instances(),
                lambda result, region_name=region_key: inventory_summary.__setitem__(
                    f"rds_instances.{region_name}", str(len(result.get("DBInstances", [])))
                ),
            )
            _record_call(
                checks,
                notes,
                f"elasticache:DescribeCacheClusters ({region_key})",
                lambda region_name=region_key: delegated.client("elasticache", region_name=region_name).describe_cache_clusters(ShowCacheNodeInfo=False),
                lambda result, region_name=region_key: inventory_summary.__setitem__(
                    f"cache_clusters.{region_name}", str(len(result.get("CacheClusters", [])))
                ),
            )
            _record_call(
                checks,
                notes,
                f"lambda:ListFunctions ({region_key})",
                lambda region_name=region_key: delegated.client("lambda", region_name=region_name).list_functions(MaxItems=50),
                lambda result, region_name=region_key: inventory_summary.__setitem__(
                    f"lambda_functions.{region_name}", str(len(result.get("Functions", [])))
                ),
            )

        status = "connected" if all("failed:" not in note for note in notes) else "connected-partial"
        if status == "connected":
            notes.append("Read-only AWS context created successfully.")
        else:
            notes.append("Read-only AWS context created with partial visibility; one or more inventory calls were denied or unavailable.")

        return AwsReadOnlyContext(
            id=uuid.uuid4().hex,
            label=request.label,
            status=status,
            account_id=caller.get("Account"),
            role_arn=request.role_arn,
            regions=request.regions,
            checks=checks,
            inventory_summary=inventory_summary,
            notes=notes,
        )
    except (ProfileNotFound, ClientError, BotoCoreError, NoCredentialsError) as exc:
        code, message = _client_error_details(exc)
        return AwsReadOnlyContext(
            id=uuid.uuid4().hex,
            label=request.label,
            status="error",
            role_arn=request.role_arn,
            regions=request.regions,
            checks=checks,
            inventory_summary=inventory_summary,
            notes=[*notes, f"AWS validation failed: {code} - {message}"],
        )
    except Exception as exc:  # pragma: no cover - defensive boundary
        return AwsReadOnlyContext(
            id=uuid.uuid4().hex,
            label=request.label,
            status="error",
            role_arn=request.role_arn,
            regions=request.regions,
            checks=checks,
            inventory_summary=inventory_summary,
            notes=[*notes, f"AWS validation failed: {exc}"],
        )