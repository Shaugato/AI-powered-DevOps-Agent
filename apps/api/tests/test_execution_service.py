import asyncio
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.config import Settings
from app.domain.models import (
    ArchitectureBlueprint,
    ArchitectureComponent,
    ArchitecturePlanPack,
    ControlLoopPlan,
    CostEstimate,
    DeploymentPlan,
    DeploymentRunRequest,
    GovernanceReport,
    ObservabilityPlan,
    RequirementAnalysis,
    RequirementSpec,
    TerraformDraft,
    TerraformFile,
)
from app.runtime.execution import DeploymentExecutionService
from app.runtime.store import InMemorySessionStore


def build_plan_pack() -> ArchitecturePlanPack:
    return ArchitecturePlanPack(
        normalized_requirements=RequirementSpec(
            workload_name="snake-game",
            raw_text="Deploy the snake game to AWS.",
            runtime_family="container",
            deployment_style="web_api",
            database_kind="none",
            requires_persistent_data=False,
            regions=["us-east-1"],
        ),
        requirement_analysis=RequirementAnalysis(
            provider="heuristic",
            summary="Simple game deployment.",
            confidence=0.82,
            signals=[],
            ambiguities=[],
        ),
        plan_summary="Deploy the game with a simple AWS runtime.",
        repo_context=None,
        aws_context=None,
        blueprint=ArchitectureBlueprint(
            provider="aws",
            topology_name="single-region-game",
            compute_service="aws_fargate",
            database_service="none",
            cache_service=None,
            delivery_services=["aws_ecs"],
            security_services=["aws_iam"],
            observability_services=["aws_cloudwatch"],
            regions=["us-east-1"],
            network_profile="public",
            decision_log=["Selected a single-region deployment for the sandbox test."],
            weighted_scores={"cost": 0.7, "operability": 0.3},
            components=[ArchitectureComponent(kind="compute", name="game-service", purpose="Serve the snake game")],
        ),
        decision_records=[],
        cost_estimate=CostEstimate(currency="USD", total_monthly_usd=12.0, assumptions=[], line_items=[]),
        security_findings=[],
        compliance_inferences=[],
        governance_report=GovernanceReport(summary="Ready for sandbox deployment.", overall_score=0.88),
        deployment_plan=DeploymentPlan(
            ci_provider="github-actions",
            deployment_strategy="rolling",
            rationale="Use a simple rolling strategy for the sandbox deployment.",
            workflow_path=".github/workflows/deploy.yml",
            workflow_yaml="name: deploy\n",
            pipeline_stages=[],
            quality_gates=[],
            rollout_steps=[],
            rollback_triggers=[],
        ),
        observability_plan=ObservabilityPlan(),
        control_loop_plan=ControlLoopPlan(),
        diagram_mermaid="graph TD; A[Game] --> B[AWS]",
        terraform_draft=TerraformDraft(
            summary="Minimal Terraform draft.",
            validation_status="valid",
            validation_notes=[],
            files=[TerraformFile(path="main.tf", content='terraform {}\nprovider "aws" {}\n')],
        ),
        knowledge_citations=[],
        retrieved_knowledge=[],
    )


class DeploymentExecutionServiceTests(unittest.TestCase):
    def test_apply_without_approval_pauses_at_an_explicit_gate(self) -> None:
        async def scenario() -> None:
            workdir_root = Path(__file__).parent / ".execution-test-workdir-1"
            shutil.rmtree(workdir_root, ignore_errors=True)
            workdir_root.mkdir(parents=True, exist_ok=True)
            try:
                settings = Settings(allow_cloud_mutation=True, deployment_workdir=str(workdir_root))
                store = InMemorySessionStore()
                service = DeploymentExecutionService(settings, store)
                provider = service._providers["aws"]
                session = await store.create_session("snake-game", "Deploy the snake game to AWS.")
                session.plan_pack = build_plan_pack()
                await store.update_session(session)

                with patch("app.runtime.execution.shutil.which", return_value="terraform"), patch.object(
                    provider,
                    "_run_command",
                    side_effect=[(True, "init ok"), (True, "validate ok"), (True, "plan ok")],
                ):
                    run = await service.execute(DeploymentRunRequest(session_id=session.id, mode="apply"))

                self.assertEqual(run.status, "awaiting-approval")
                self.assertTrue(run.approval_required)
                self.assertIn("Waiting for your approval", run.summary)
                self.assertTrue(any(step.name == "approval-gate" and step.status == "awaiting-input" for step in run.steps))
                self.assertTrue(Path(run.artifacts["workspace"]).exists())
            finally:
                shutil.rmtree(workdir_root, ignore_errors=True)

        asyncio.run(scenario())

    def test_approval_resume_reuses_the_same_run_and_executes_only_apply(self) -> None:
        async def scenario() -> None:
            workdir_root = Path(__file__).parent / ".execution-test-workdir-1"
            shutil.rmtree(workdir_root, ignore_errors=True)
            workdir_root.mkdir(parents=True, exist_ok=True)
            try:
                settings = Settings(allow_cloud_mutation=True, deployment_workdir=str(workdir_root))
                store = InMemorySessionStore()
                service = DeploymentExecutionService(settings, store)
                provider = service._providers["aws"]
                session = await store.create_session("snake-game", "Deploy the snake game to AWS.")
                session.plan_pack = build_plan_pack()
                await store.update_session(session)

                with patch("app.runtime.execution.shutil.which", return_value="terraform"), patch.object(
                    provider,
                    "_run_command",
                    side_effect=[(True, "init ok"), (True, "validate ok"), (True, "plan ok")],
                ):
                    paused = await service.execute(DeploymentRunRequest(session_id=session.id, mode="apply"))

                commands: list[list[str]] = []

                def record_apply(command: list[str], cwd: Path) -> tuple[bool, str]:
                    commands.append(command)
                    self.assertEqual(Path(paused.artifacts["workspace"]), cwd)
                    return True, "apply ok"

                with patch("app.runtime.execution.shutil.which", return_value="terraform"), patch.object(
                    provider,
                    "_run_command",
                    side_effect=record_apply,
                ):
                    resumed = await service.execute(
                        DeploymentRunRequest(
                            session_id=session.id,
                            mode="apply",
                            approval_token="approved",
                            resume_run_id=paused.id,
                        )
                    )

                self.assertEqual(resumed.id, paused.id)
                self.assertEqual(resumed.status, "completed")
                self.assertEqual(commands, [["terraform", "apply", "-auto-approve"]])
                self.assertTrue(any(step.name == "approval-gate" and step.status == "completed" for step in resumed.steps))
                self.assertTrue(any(step.name == "terraform-apply" and step.status == "completed" for step in resumed.steps))
            finally:
                shutil.rmtree(workdir_root, ignore_errors=True)

        asyncio.run(scenario())

    def test_missing_terraform_pauses_for_user_fix(self) -> None:
        async def scenario() -> None:
            workdir_root = Path(__file__).parent / ".execution-test-workdir-terraform-missing"
            shutil.rmtree(workdir_root, ignore_errors=True)
            workdir_root.mkdir(parents=True, exist_ok=True)
            try:
                settings = Settings(allow_cloud_mutation=True, deployment_workdir=str(workdir_root))
                store = InMemorySessionStore()
                service = DeploymentExecutionService(settings, store)
                session = await store.create_session("snake-game", "Deploy the snake game to AWS.")
                session.plan_pack = build_plan_pack()
                await store.update_session(session)

                with patch("app.runtime.execution.shutil.which", return_value=None):
                    run = await service.execute(DeploymentRunRequest(session_id=session.id, mode="plan"))

                self.assertEqual(run.status, "awaiting-input")
                self.assertIn("Terraform CLI is missing", run.summary)
                self.assertTrue(any("winget install Hashicorp.Terraform" in line for line in run.logs))
            finally:
                shutil.rmtree(workdir_root, ignore_errors=True)

        asyncio.run(scenario())

    def test_apply_failure_pauses_for_fix(self) -> None:
        async def scenario() -> None:
            workdir_root = Path(__file__).parent / ".execution-test-workdir-apply-failure"
            shutil.rmtree(workdir_root, ignore_errors=True)
            workdir_root.mkdir(parents=True, exist_ok=True)
            try:
                settings = Settings(allow_cloud_mutation=True, deployment_workdir=str(workdir_root))
                store = InMemorySessionStore()
                service = DeploymentExecutionService(settings, store)
                provider = service._providers["aws"]
                session = await store.create_session("snake-game", "Deploy the snake game to AWS.")
                session.plan_pack = build_plan_pack()
                await store.update_session(session)

                with patch("app.runtime.execution.shutil.which", return_value="terraform"), patch.object(
                    provider,
                    "_run_command",
                    side_effect=[(True, "init ok"), (True, "validate ok"), (True, "plan ok")],
                ):
                    paused = await service.execute(DeploymentRunRequest(session_id=session.id, mode="apply"))

                with patch("app.runtime.execution.shutil.which", return_value="terraform"), patch.object(
                    provider,
                    "_run_command",
                    return_value=(False, "apply failed: AccessDenied"),
                ):
                    resumed = await service.execute(
                        DeploymentRunRequest(
                            session_id=session.id,
                            mode="apply",
                            approval_token="approved",
                            resume_run_id=paused.id,
                        )
                    )

                self.assertEqual(resumed.status, "awaiting-input")
                self.assertIn("fix the issue", resumed.summary.lower())
                self.assertTrue(any(step.name == "terraform-apply" and step.status == "failed" for step in resumed.steps))
            finally:
                shutil.rmtree(workdir_root, ignore_errors=True)

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
