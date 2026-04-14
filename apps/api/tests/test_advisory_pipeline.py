import asyncio
import unittest

from app.config import Settings
from app.runtime.evaluation import EvaluationService
from app.runtime.knowledge_service import CatalogKnowledgeService
from app.runtime.pipeline import AdvisoryPipeline


class AdvisoryPipelineTests(unittest.TestCase):
    def test_pipeline_generates_plan_pack(self) -> None:
        pipeline = AdvisoryPipeline(Settings(), CatalogKnowledgeService())
        plan_pack = asyncio.run(
            pipeline.generate_plan_pack(
                "checkout-platform",
                "Need an internet-facing web API with PostgreSQL. Expect burst traffic up to 10k RPS, sub-50ms API latency, deployment in Europe and the US, and PCI-DSS controls.",
            )
        )

        self.assertEqual(plan_pack.blueprint.compute_service, "aws_ecs_fargate")
        self.assertEqual(plan_pack.blueprint.database_service, "aws_rds_postgresql")
        self.assertEqual(plan_pack.blueprint.network_profile, "multi-region-active-passive")
        self.assertGreater(plan_pack.governance_report.overall_score, 0.5)
        self.assertTrue(plan_pack.knowledge_citations)
        self.assertTrue(plan_pack.plan_summary)
        self.assertTrue(any(record.evidence for record in plan_pack.decision_records))
        self.assertTrue(plan_pack.deployment_plan.pipeline_stages)
        self.assertTrue(plan_pack.observability_plan.alerts)

    def test_evaluation_service_matches_golden_cases(self) -> None:
        service = EvaluationService(Settings(), CatalogKnowledgeService())
        run = asyncio.run(service.run())

        self.assertEqual(run.total_cases, 4)
        self.assertEqual(run.failed_cases, 0)
        self.assertEqual(run.passed_cases, 4)
        self.assertTrue(all(result.passed for result in run.results))


if __name__ == "__main__":
    unittest.main()