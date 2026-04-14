from __future__ import annotations

from collections.abc import Awaitable, Callable

from app.config import Settings
from app.domain.architecture import plan_architecture
from app.domain.compliance import infer_security_and_compliance
from app.domain.costing import estimate_costs
from app.domain.delivery import plan_delivery_and_operations
from app.domain.diagram import render_mermaid
from app.domain.models import ArchitecturePlanPack, AwsReadOnlyContext, RepoContext
from app.domain.policy import evaluate_governance
from app.domain.terraform import render_terraform
from app.runtime.intelligence import RequirementIntelligenceService
from app.runtime.knowledge_service import KnowledgeService
from app.runtime.planning_intelligence import InternalPlanningService


ProgressHook = Callable[[str, str], Awaitable[None]]


class AdvisoryPipeline:
    def __init__(self, settings: Settings, knowledge_service: KnowledgeService) -> None:
        self._settings = settings
        self._knowledge_service = knowledge_service
        self._intelligence = RequirementIntelligenceService(settings)
        self._planner = InternalPlanningService(settings)

    async def _notify(self, progress_callback: ProgressHook | None, step: str, message: str) -> None:
        if progress_callback:
            await progress_callback(step, message)

    async def generate_plan_pack(
        self,
        workload_name: str,
        requirement_text: str,
        repo_context: RepoContext | None = None,
        aws_context: AwsReadOnlyContext | None = None,
        progress_callback: ProgressHook | None = None,
    ) -> ArchitecturePlanPack:
        await self._notify(progress_callback, "requirement-intelligence", "Understanding your app, repo, and deployment requirements.")
        requirements, requirement_analysis = await self._intelligence.analyze(
            workload_name,
            requirement_text,
            repo_context,
            aws_context,
        )

        await self._notify(progress_callback, "retrieve-knowledge", "Pulling in grounded AWS and platform guidance for validation.")
        knowledge_citations = await self._knowledge_service.retrieve(requirements, repo_context)
        retrieved_knowledge = [citation.title for citation in knowledge_citations]

        await self._notify(progress_callback, "draft-plan", "Drafting an internal AWS approach from the app, traffic, budget, and data needs.")
        internal_draft = await self._planner.draft(requirements, repo_context, aws_context, knowledge_citations)

        await self._notify(progress_callback, "grounded-validation", "Applying AWS Well-Architected priorities, hard rules, and decision scoring.")
        blueprint, decision_records = plan_architecture(
            requirements,
            repo_context,
            aws_context,
            knowledge_citations,
            draft_hints=internal_draft.as_hints(),
        )
        security_findings, compliance_inferences = infer_security_and_compliance(requirements, blueprint)
        cost_estimate = estimate_costs(requirements, blueprint, self._settings)
        deployment_plan, observability_plan, control_loop_plan = plan_delivery_and_operations(
            requirements,
            repo_context,
            aws_context,
            blueprint,
        )
        governance_report = evaluate_governance(
            requirements,
            repo_context,
            blueprint,
            cost_estimate,
            compliance_inferences,
            deployment_plan,
            observability_plan,
            control_loop_plan,
        )

        await self._notify(progress_callback, "finalize-plan", "Finalizing the validated AWS plan in plain language for review.")
        plan_summary = await self._planner.finalize_summary(
            requirements,
            repo_context,
            aws_context,
            internal_draft,
            blueprint,
            decision_records,
            cost_estimate,
            governance_report,
        )

        diagram = render_mermaid(blueprint)
        terraform = render_terraform(requirements, blueprint)
        return ArchitecturePlanPack(
            normalized_requirements=requirements,
            requirement_analysis=requirement_analysis,
            plan_summary=plan_summary,
            repo_context=repo_context,
            aws_context=aws_context,
            blueprint=blueprint,
            decision_records=decision_records,
            cost_estimate=cost_estimate,
            security_findings=security_findings,
            compliance_inferences=compliance_inferences,
            governance_report=governance_report,
            deployment_plan=deployment_plan,
            observability_plan=observability_plan,
            control_loop_plan=control_loop_plan,
            diagram_mermaid=diagram,
            terraform_draft=terraform,
            knowledge_citations=knowledge_citations,
            retrieved_knowledge=retrieved_knowledge,
        )
