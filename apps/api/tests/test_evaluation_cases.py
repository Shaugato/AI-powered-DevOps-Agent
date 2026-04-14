import json
from pathlib import Path
import unittest

from app.domain.architecture import plan_architecture
from app.domain.normalizer import normalize_requirements


DATA_PATH = Path(__file__).resolve().parent.parent / "app" / "data" / "evaluation_cases.json"


class EvaluationCaseTests(unittest.TestCase):
    def test_golden_cases_match_expected_blueprints(self) -> None:
        cases = json.loads(DATA_PATH.read_text(encoding="utf-8"))

        for case in cases:
            with self.subTest(case=case["name"]):
                requirements = normalize_requirements(case["name"], case["prompt"])
                blueprint, _ = plan_architecture(requirements)

                self.assertEqual(blueprint.compute_service, case["expected_compute"])
                self.assertEqual(blueprint.database_service, case["expected_database"])
                self.assertEqual(blueprint.network_profile, case["expected_network"])


if __name__ == "__main__":
    unittest.main()