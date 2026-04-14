import asyncio
import unittest

from app.config import Settings
from app.domain.architecture import plan_architecture
from app.domain.compliance import infer_security_and_compliance
from app.domain.costing import estimate_costs
from app.domain.diagram import render_mermaid
from app.domain.delivery import plan_delivery_and_operations
from app.domain.policy import evaluate_governance
from app.domain.terraform import render_terraform
from app.runtime.intelligence import RequirementIntelligenceService
from app.runtime.knowledge_service import CatalogKnowledgeService


class EndToEndDomainTests(unittest.TestCase):
    def test_plan_pack_pipeline(self) -> None:
        service = RequirementIntelligenceService(Settings())
        requirements, analysis = asyncio.run(
            service.analyze(
                "catalog-service",
                "Need to store 5TB of relational data with sub-millisecond read latency and burst traffic in Europe.",
                None,
                None,
            )
        )
        citations = asyncio.run(CatalogKnowledgeService(Settings(embedding_provider="hash")).retrieve(requirements, None))
        blueprint, decision_records = plan_architecture(requirements, None, None, citations)
        findings, inferences = infer_security_and_compliance(requirements, blueprint)
        cost = estimate_costs(requirements, blueprint)
        deployment_plan, observability_plan, control_loop_plan = plan_delivery_and_operations(requirements, None, None, blueprint)
        governance = evaluate_governance(requirements, None, blueprint, cost, inferences, deployment_plan, observability_plan, control_loop_plan)
        diagram = render_mermaid(blueprint)
        terraform = render_terraform(requirements, blueprint)

        self.assertGreaterEqual(analysis.confidence, 0.5)
        self.assertTrue(decision_records)
        self.assertTrue(any(record.evidence for record in decision_records))
        self.assertTrue(citations)
        self.assertTrue(findings)
        self.assertTrue(inferences)
        self.assertGreater(cost.total_monthly_usd, 0)
        self.assertGreater(governance.overall_score, 0)
        self.assertIn("flowchart TD", diagram)
        self.assertGreater(len(terraform.files), 3)


if __name__ == "__main__":
    unittest.main()