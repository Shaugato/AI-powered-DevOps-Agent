import unittest

from app.domain.normalizer import normalize_requirements


class RequirementNormalizerTests(unittest.TestCase):
    def test_normalizes_burst_and_compliance(self) -> None:
        requirements = normalize_requirements(
            "checkout-service",
            "Expect unpredictable burst traffic up to 10k RPS. Must be strictly PCI-DSS compliant and serve Europe and Asia.",
        )

        self.assertEqual(requirements.expected_rps, 10000)
        self.assertTrue(requirements.bursty_traffic)
        self.assertIn("PCI-DSS", requirements.compliances)
        self.assertIn("eu-central-1", requirements.regions)
        self.assertIn("ap-northeast-1", requirements.regions)

    def test_extracts_budget_and_no_database_requirements(self) -> None:
        requirements = normalize_requirements(
            "landing-site",
            "Keep the monthly budget under 200 AUD, less than 20 users a day, and do not need to store any data.",
        )

        self.assertEqual(requirements.database_kind, "none")
        self.assertFalse(requirements.requires_persistent_data)
        self.assertEqual(requirements.budget_currency, "AUD")
        self.assertEqual(requirements.monthly_budget, 200.0)
        self.assertLessEqual(requirements.expected_rps, 5)


if __name__ == "__main__":
    unittest.main()
