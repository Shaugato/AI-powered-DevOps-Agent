import unittest

from app.domain.architecture import plan_architecture
from app.domain.compliance import infer_security_and_compliance
from app.domain.normalizer import normalize_requirements


class ComplianceTests(unittest.TestCase):
    def test_pci_inference_adds_controls(self) -> None:
        requirements = normalize_requirements("billing", "Must be strictly PCI-DSS compliant with burst traffic.")
        blueprint, _ = plan_architecture(requirements)
        findings, inferences = infer_security_and_compliance(requirements, blueprint)

        self.assertGreaterEqual(len(findings), 4)
        self.assertTrue(any(item.framework == "PCI-DSS" for item in inferences))
        self.assertTrue(any(item.title == "Web application firewall required" for item in findings))


if __name__ == "__main__":
    unittest.main()