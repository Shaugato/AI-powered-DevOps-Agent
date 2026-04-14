import unittest

from app.domain.architecture import plan_architecture
from app.domain.costing import estimate_costs
from app.domain.models import AwsReadOnlyContext, KnowledgeCitation, RepoContext
from app.domain.normalizer import normalize_requirements


class ArchitectureEngineTests(unittest.TestCase):
    def test_prefers_ecs_for_dockerized_bursty_workload(self) -> None:
        requirements = normalize_requirements(
            "orders-api",
            "Expect unpredictable burst traffic up to 5000 RPS and store 200 GB of relational data.",
        )
        repo_context = RepoContext(
            repository="local",
            branch="main",
            runtime_family="node",
            packaging_strategy="docker",
            manifests={"package.json": "package.json", "Dockerfile": "Dockerfile"},
            notes=[],
        )
        citations = [
            KnowledgeCitation(
                id="container-fit",
                title="Container platform fit",
                summary="Managed containers are a strong default for packaged web workloads.",
                uri="research://compute/container-fit",
                score=0.92,
                tags=["compute", "containers"],
            ),
            KnowledgeCitation(
                id="pci-controls",
                title="PCI-DSS control baseline",
                summary="PCI workloads require encryption and edge protections.",
                uri="research://compliance/pci-dss",
                score=0.88,
                tags=["pci", "security"],
            ),
        ]
        aws_context = AwsReadOnlyContext(
            id="ctx-1",
            label="primary",
            status="connected",
            account_id="123456789012",
            role_arn="arn:aws:iam::123456789012:role/ReadOnlyAutocloud",
            regions=["us-east-1"],
            checks=[],
            inventory_summary={"ecs_clusters.us-east-1": "2"},
            notes=[],
        )
        blueprint, decision_records = plan_architecture(requirements, repo_context, aws_context, citations)

        self.assertEqual(blueprint.compute_service, "aws_ecs_fargate")
        self.assertEqual(blueprint.database_service, "aws_rds_postgresql")
        self.assertTrue(blueprint.cache_service)
        self.assertEqual([record.domain for record in decision_records], ["compute", "data", "network"])
        self.assertEqual(decision_records[0].selected, "aws_ecs_fargate")
        self.assertTrue(all(option.option != "aws_s3_static_site" for option in decision_records[0].alternatives))
        self.assertTrue(decision_records[0].evidence)
        self.assertTrue(any("containers" in item.lower() or "ecs" in item.lower() for item in decision_records[0].evidence))

    def test_negative_review_language_can_remove_aurora_and_observability(self) -> None:
        requirements = normalize_requirements(
            "orders-api",
            "We won't be needing these: Aurora PostgreSQL and the observability baseline, because keeping the price low is the priority.",
        )
        blueprint, _decision_records = plan_architecture(requirements)

        self.assertNotEqual(blueprint.database_service, "aws_aurora_postgresql")
        self.assertNotIn("aws_xray", blueprint.observability_services)

    def test_refresh_preferences_can_remove_cache_and_reduce_observability(self) -> None:
        requirements = normalize_requirements(
            "orders-api",
            "Need a public web API with PostgreSQL. Expect burst traffic up to 5000 RPS, sub-10 ms latency, and keep it as cheap as possible. Remove Redis, delete Aurora, and reduce observability.",
        )
        blueprint, _decision_records = plan_architecture(requirements)
        cost_estimate = estimate_costs(requirements, blueprint)

        self.assertIsNone(blueprint.cache_service)
        self.assertNotEqual(blueprint.database_service, "aws_aurora_postgresql")
        self.assertNotIn("aws_xray", blueprint.observability_services)
        observability_line = next(item for item in cost_estimate.line_items if item.name == "Observability Baseline")
        self.assertLess(observability_line.monthly_usd, 25)

    def test_budget_driven_stateless_plan_prefers_static_or_serverless(self) -> None:
        requirements = normalize_requirements(
            "landing-site",
            "Need a static web app in Australia for fewer than 20 users a day. Budget is 200 AUD a month and I do not need to store any data.",
        )
        blueprint, _decision_records = plan_architecture(requirements)
        cost_estimate = estimate_costs(requirements, blueprint)

        self.assertEqual(blueprint.compute_service, "aws_s3_static_site")
        self.assertEqual(blueprint.database_service, "none")
        self.assertEqual(blueprint.network_profile, "edge-static-site")
        self.assertLess(cost_estimate.total_monthly_usd, 130)


if __name__ == "__main__":
    unittest.main()
