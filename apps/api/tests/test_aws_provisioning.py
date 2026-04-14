import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from botocore.exceptions import ClientError

from app.config import Settings
from app.domain.models import AwsProvisioningRequest, AwsReadOnlyContext
from app.runtime.aws_provisioning import provision_aws_role


class FakeIamClient:
    def __init__(self, existing: bool = False) -> None:
        self.existing = existing
        self.created_roles: list[str] = []
        self.updated_roles: list[str] = []
        self.policy_roles: list[str] = []

    def get_role(self, RoleName: str):
        if not self.existing:
            raise ClientError({"Error": {"Code": "NoSuchEntity", "Message": "missing"}}, "GetRole")
        return {"Role": {"RoleName": RoleName}}

    def create_role(self, RoleName: str, **_: object):
        self.created_roles.append(RoleName)
        self.existing = True
        return {"Role": {"RoleName": RoleName}}

    def update_assume_role_policy(self, RoleName: str, **_: object):
        self.updated_roles.append(RoleName)

    def put_role_policy(self, RoleName: str, **_: object):
        self.policy_roles.append(RoleName)


class FakeBootstrapSession:
    def __init__(self, existing: bool = False) -> None:
        self.iam = FakeIamClient(existing=existing)

    def client(self, service: str):
        if service != "iam":
            raise AssertionError(f"unexpected service {service}")
        return self.iam


class AwsProvisioningTests(unittest.TestCase):
    def test_returns_template_when_mutation_disabled(self) -> None:
        plan = type('Plan', (), {
            'status': 'ready',
            'role_name': 'ReadOnlyAutocloud',
            'role_arn': 'arn:aws:iam::123456789012:role/ReadOnlyAutocloud',
            'target_account_id': '123456789012',
            'base_account_id': '123456789012',
            'cli_commands': ['aws iam create-role ...'],
            'notes': ['ready note'],
        })()
        with patch('app.runtime.aws_provisioning.build_aws_onboarding_plan', new=AsyncMock(return_value=plan)):
            result = asyncio.run(provision_aws_role(AwsProvisioningRequest(), Settings(allow_cloud_mutation=False)))
        self.assertEqual(result.status, 'mutation-disabled')
        self.assertEqual(result.mode, 'template')
        self.assertTrue(result.cli_commands)

    def test_creates_and_validates_role(self) -> None:
        plan = type('Plan', (), {
            'status': 'ready',
            'role_name': 'ReadOnlyAutocloud',
            'role_arn': 'arn:aws:iam::123456789012:role/ReadOnlyAutocloud',
            'target_account_id': '123456789012',
            'base_account_id': '123456789012',
            'cli_commands': ['aws iam create-role ...'],
            'notes': ['ready note'],
            'trust_policy_json': '{}',
            'permission_policy_json': '{}',
        })()
        session = FakeBootstrapSession(existing=False)
        aws_context = AwsReadOnlyContext(
            id='ctx-1',
            label='role',
            status='connected',
            account_id='123456789012',
            role_arn=plan.role_arn,
            regions=['us-east-1'],
            checks=['sts:GetCallerIdentity succeeded'],
            inventory_summary={'base_profile': 'autocloud-admin'},
            notes=['validated'],
        )
        with patch('app.runtime.aws_provisioning.build_aws_onboarding_plan', new=AsyncMock(return_value=plan)), \
             patch('app.runtime.aws_provisioning._source_session', return_value=session), \
             patch('app.runtime.aws_provisioning.test_aws_connection', new=AsyncMock(return_value=aws_context)):
            result = asyncio.run(provision_aws_role(AwsProvisioningRequest(), Settings(allow_cloud_mutation=True)))
        self.assertEqual(result.status, 'validated')
        self.assertTrue(result.created)
        self.assertTrue(result.trust_policy_updated)
        self.assertTrue(result.permission_policy_updated)
        self.assertEqual(result.aws_context.status, 'connected')


if __name__ == '__main__':
    unittest.main()
