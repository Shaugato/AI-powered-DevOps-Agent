from __future__ import annotations

import json
from pathlib import Path

from app.config import Settings
from app.domain.models import EvaluationAssertion, EvaluationCase, EvaluationCaseResult, EvaluationRun, utc_now
from app.runtime.knowledge_service import KnowledgeService
from app.runtime.pipeline import AdvisoryPipeline


DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "evaluation_cases.json"


class EvaluationService:
    def __init__(self, settings: Settings, knowledge_service: KnowledgeService) -> None:
        self._pipeline = AdvisoryPipeline(settings, knowledge_service)

    def load_cases(self) -> list[EvaluationCase]:
        payload = json.loads(DATA_PATH.read_text(encoding="utf-8"))
        return [EvaluationCase(**item) for item in payload]

    async def run(self, case_names: list[str] | None = None) -> EvaluationRun:
        cases = self.load_cases()
        if case_names:
            allowed = set(case_names)
            cases = [case for case in cases if case.name in allowed]
            missing = allowed - {case.name for case in cases}
            if missing:
                raise ValueError(f"Unknown evaluation cases requested: {', '.join(sorted(missing))}")

        started_at = utc_now()
        results: list[EvaluationCaseResult] = []
        for case in cases:
            plan_pack = await self._pipeline.generate_plan_pack(case.name, case.prompt)
            assertions = [
                EvaluationAssertion(
                    field="compute_service",
                    expected=case.expected_compute,
                    actual=plan_pack.blueprint.compute_service,
                    passed=plan_pack.blueprint.compute_service == case.expected_compute,
                ),
                EvaluationAssertion(
                    field="database_service",
                    expected=case.expected_database,
                    actual=plan_pack.blueprint.database_service,
                    passed=plan_pack.blueprint.database_service == case.expected_database,
                ),
                EvaluationAssertion(
                    field="network_profile",
                    expected=case.expected_network,
                    actual=plan_pack.blueprint.network_profile,
                    passed=plan_pack.blueprint.network_profile == case.expected_network,
                ),
            ]
            passed = all(assertion.passed for assertion in assertions)
            if passed:
                summary = "Current advisory engine matched the golden-path expectation across compute, data, and network."
            else:
                failed_fields = ", ".join(assertion.field for assertion in assertions if not assertion.passed)
                summary = f"Current advisory engine diverged from the golden-path expectation for: {failed_fields}."
            results.append(
                EvaluationCaseResult(
                    name=case.name,
                    prompt=case.prompt,
                    passed=passed,
                    summary=summary,
                    selected_compute=plan_pack.blueprint.compute_service,
                    selected_database=plan_pack.blueprint.database_service,
                    selected_network=plan_pack.blueprint.network_profile,
                    requirement_provider=plan_pack.requirement_analysis.provider,
                    confidence=plan_pack.requirement_analysis.confidence,
                    governance_score=plan_pack.governance_report.overall_score,
                    assertions=assertions,
                )
            )

        completed_at = utc_now()
        passed_cases = sum(1 for result in results if result.passed)
        return EvaluationRun(
            started_at=started_at,
            completed_at=completed_at,
            total_cases=len(results),
            passed_cases=passed_cases,
            failed_cases=len(results) - passed_cases,
            results=results,
        )