import unittest

from app.domain.architecture import plan_architecture
from app.domain.compliance import infer_security_and_compliance
from app.domain.normalizer import normalize_requirements
from app.domain.delivery import plan_delivery_and_operations
from app.domain.policy import evaluate_governance


class PolicyEngineTests(unittest.TestCase):
    def test_governance_report_scores_pci_workload(self) -> None:
        requirements = normalize_requirements(
            "checkout-service",
            "Need an internet-facing web API with PostgreSQL. Expect burst traffic up to 10k RPS, sub-50ms API latency, deployment in Europe and the US, and PCI-DSS controls.",
        )
        blueprint, _ = plan_architecture(requirements)
        _, compliance_inferences = infer_security_and_compliance(requirements, blueprint)
        cost_estimate = __import__('app.domain.costing', fromlist=['estimate_costs']).estimate_costs(requirements, blueprint)
        deployment_plan, observability_plan, control_loop_plan = plan_delivery_and_operations(requirements, None, None, blueprint)
        report = evaluate_governance(requirements, None, blueprint, cost_estimate, compliance_inferences, deployment_plan, observability_plan, control_loop_plan)

        self.assertGreater(report.overall_score, 0.7)
        self.assertEqual(report.failed_count, 0)
        self.assertTrue(any(check.framework == "PCI-DSS" for check in report.checks))
        self.assertTrue(any(check.pillar == "Security" for check in report.checks))


if __name__ == "__main__":
    unittest.main()