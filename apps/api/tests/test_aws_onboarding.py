import asyncio
import unittest
from unittest.mock import patch

from app.config import Settings
from app.domain.models import AwsOnboardingRequest
from app.runtime.aws_onboarding import build_aws_onboarding_plan


class FakeStsClient:
    def get_caller_identity(self) -> dict[str, str]:
        return {
            "Account": "123456789012",
            "Arn": "arn:aws:iam::123456789012:user/autocloud-admin",
        }


class FakeSession:
    def client(self, service: str):
        if service != "sts":
            raise AssertionError(f"Unexpected service requested: {service}")
        return FakeStsClient()


class AwsOnboardingTests(unittest.TestCase):
    def test_builds_ready_plan_from_configured_profile(self) -> None:
        with patch("app.runtime.aws_onboarding.boto3.Session", return_value=FakeSession()):
            plan = asyncio.run(
                build_aws_onboarding_plan(
                    AwsOnboardingRequest(role_name="ReadOnlyAutocloud", regions=["us-east-1", "eu-central-1"]),
                    Settings(aws_profile_name="autocloud-admin"),
                )
            )

        self.assertEqual(plan.status, "ready")
        self.assertEqual(plan.base_account_id, "123456789012")
        self.assertIn('"sts:AssumeRole"', plan.trust_policy_json)
        self.assertIn("ce:GetCostAndUsage", plan.permission_policy_json)
        self.assertIn("autocloud-admin", " ".join(plan.notes))
        self.assertTrue(plan.role_arn.endswith(":role/ReadOnlyAutocloud"))

    def test_falls_back_to_template_when_profile_is_unavailable(self) -> None:
        with patch("app.runtime.aws_onboarding.boto3.Session", side_effect=RuntimeError("profile missing")):
            plan = asyncio.run(
                build_aws_onboarding_plan(
                    AwsOnboardingRequest(role_name="ReadOnlyAutocloud"),
                    Settings(aws_profile_name="autocloud-admin"),
                )
            )

        self.assertEqual(plan.status, "profile-unavailable")
        self.assertIn("<source-account-id>", plan.trust_policy_json)
        self.assertIn("<account-id>", plan.role_arn)
        self.assertTrue(plan.notes)


if __name__ == "__main__":
    unittest.main()