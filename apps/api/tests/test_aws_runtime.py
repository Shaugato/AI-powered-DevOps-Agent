import asyncio
import unittest
from unittest.mock import patch

from botocore.exceptions import ClientError

from app.config import Settings
from app.domain.models import AwsConnectionRequest
from app.runtime.aws import test_aws_connection


class FakeAwsClient:
    def __init__(self, service: str, region: str | None = None, partial: bool = False) -> None:
        self.service = service
        self.region = region
        self.partial = partial

    def assume_role(self, **_: object) -> dict[str, object]:
        return {
            "Credentials": {
                "AccessKeyId": "AKIAFAKE",
                "SecretAccessKey": "secret",
                "SessionToken": "token",
            }
        }

    def get_caller_identity(self) -> dict[str, str]:
        return {"Account": "123456789012", "Arn": "arn:aws:sts::123456789012:assumed-role/ReadOnlyAutocloud/autocloud-advisory-session"}

    def describe_regions(self, **_: object) -> dict[str, object]:
        return {"Regions": [{"RegionName": "us-east-1"}, {"RegionName": "eu-central-1"}]}

    def list_buckets(self) -> dict[str, object]:
        return {"Buckets": [{"Name": "platform-a"}, {"Name": "platform-b"}]}

    def list_distributions(self) -> dict[str, object]:
        return {"DistributionList": {"Quantity": 1}}

    def get_cost_and_usage(self, **_: object) -> dict[str, object]:
        return {"ResultsByTime": []}

    def describe_vpcs(self) -> dict[str, object]:
        return {"Vpcs": [{"VpcId": "vpc-1"}]}

    def list_clusters(self, **_: object) -> dict[str, object]:
        return {"clusterArns": ["arn:aws:ecs:cluster/demo"]}

    def describe_db_instances(self) -> dict[str, object]:
        return {"DBInstances": [{"DBInstanceIdentifier": "db-demo"}]}

    def describe_cache_clusters(self, **_: object) -> dict[str, object]:
        return {"CacheClusters": [{"CacheClusterId": "cache-demo"}]}

    def list_functions(self, **_: object) -> dict[str, object]:
        if self.partial:
            raise ClientError(
                {
                    "Error": {
                        "Code": "AccessDeniedException",
                        "Message": "User is not authorized to perform lambda:ListFunctions",
                    }
                },
                "ListFunctions",
            )
        return {"Functions": [{"FunctionName": "handler"}]}


class FakeAwsSession:
    def __init__(self, delegated: bool = False, partial: bool = False) -> None:
        self.delegated = delegated
        self.partial = partial

    def client(self, service: str, region_name: str | None = None):
        return FakeAwsClient(service, region_name, partial=self.partial and self.delegated)


class AwsRuntimeTests(unittest.TestCase):
    def test_unconfigured_role_returns_placeholder_context(self) -> None:
        context = asyncio.run(test_aws_connection(AwsConnectionRequest(label="demo", regions=["us-east-1"]), Settings()))
        self.assertEqual(context.status, "unconfigured")
        self.assertTrue(context.notes)

    def test_connected_context_collects_inventory(self) -> None:
        source_session = FakeAwsSession(delegated=False)
        delegated_session = FakeAwsSession(delegated=True)
        with patch("app.runtime.aws.boto3.Session", side_effect=[source_session, delegated_session]):
            context = asyncio.run(
                test_aws_connection(
                    AwsConnectionRequest(
                        label="demo",
                        role_arn="arn:aws:iam::123456789012:role/ReadOnlyAutocloud",
                        regions=["us-east-1", "eu-central-1"],
                    ),
                    Settings(aws_profile_name="personal-admin"),
                )
            )
        self.assertEqual(context.status, "connected")
        self.assertEqual(context.account_id, "123456789012")
        self.assertEqual(context.inventory_summary["base_profile"], "personal-admin")
        self.assertEqual(context.inventory_summary["s3_buckets"], "2")
        self.assertEqual(context.inventory_summary["ecs_clusters.us-east-1"], "1")
        self.assertIn("sts:GetCallerIdentity succeeded", context.checks)

    def test_partial_permissions_are_reported_without_failing_context(self) -> None:
        source_session = FakeAwsSession(delegated=False)
        delegated_session = FakeAwsSession(delegated=True, partial=True)
        with patch("app.runtime.aws.boto3.Session", side_effect=[source_session, delegated_session]):
            context = asyncio.run(
                test_aws_connection(
                    AwsConnectionRequest(
                        label="demo",
                        role_arn="arn:aws:iam::123456789012:role/ReadOnlyAutocloud",
                        regions=["us-east-1"],
                    ),
                    Settings(),
                )
            )
        self.assertEqual(context.status, "connected-partial")
        self.assertTrue(any("lambda:ListFunctions" in note for note in context.notes))
        self.assertEqual(context.inventory_summary["rds_instances.us-east-1"], "1")


if __name__ == "__main__":
    unittest.main()