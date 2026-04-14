import unittest

from app.domain.delivery import plan_delivery_and_operations
from app.domain.models import ArchitectureBlueprint, RequirementSpec


class DeliveryPlanningTests(unittest.TestCase):
    def test_generates_canary_and_observability_plan_for_high_traffic_api(self) -> None:
        requirements = RequirementSpec(
            workload_name="checkout-platform",
            raw_text="Need a high-traffic PCI-DSS web API.",
            expected_rps=10000,
            bursty_traffic=True,
            latency_slo_ms=50,
            compliances=["PCI-DSS"],
            regions=["us-east-1", "eu-central-1"],
            cache_required=True,
        )
        blueprint = ArchitectureBlueprint(
            provider="aws",
            topology_name="checkout-platform-advisory-blueprint",
            compute_service="aws_ecs_fargate",
            database_service="aws_rds_postgresql",
            cache_service="aws_elasticache_redis",
            delivery_services=["aws_route53", "aws_cloudfront", "aws_alb", "aws_global_accelerator"],
            security_services=["aws_kms", "aws_iam", "aws_waf"],
            observability_services=["aws_cloudwatch", "aws_xray"],
            regions=["us-east-1", "eu-central-1"],
            network_profile="multi-region-active-passive",
            decision_log=[],
            weighted_scores={"aws_ecs_fargate": 0.9},
            components=[],
        )
        deployment_plan, observability_plan, control_loop_plan = plan_delivery_and_operations(requirements, None, None, blueprint)

        self.assertEqual(deployment_plan.deployment_strategy, "canary")
        self.assertIn("terraform", deployment_plan.workflow_yaml.lower())
        self.assertTrue(observability_plan.alerts)
        self.assertTrue(observability_plan.self_healing_actions)
        self.assertTrue(control_loop_plan.safety_guards)


if __name__ == "__main__":
    unittest.main()
