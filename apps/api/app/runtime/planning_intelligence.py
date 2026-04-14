from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.config import Settings
from app.domain.models import (
    ArchitectureBlueprint,
    AwsReadOnlyContext,
    CostEstimate,
    DecisionRecord,
    GovernanceReport,
    KnowledgeCitation,
    RepoContext,
    RequirementSpec,
)
from app.runtime.openai_runtime import OpenAIRuntimeError, request_json_schema, request_text


FRONTEND_FRAMEWORKS = {"react", "vite", "vue", "svelte", "astro", "next.js", "nextjs", "angular", "html"}
SERVER_FRAMEWORKS = {"express", "fastify", "koa", "nestjs", "fastapi", "flask", "django", "spring", "laravel", "socket.io", "ws"}
REALTIME_TOKENS = {"socket.io", "ws", "websocket", "websockets", "socketio"}


@dataclass(slots=True)
class InternalPlanDraft:
    provider: str
    summary: str
    compute_candidate: str
    database_candidate: str
    network_candidate: str
    cache_preference: str = "auto"
    observability_mode: str = "standard"
    rationale: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)

    def as_hints(self) -> dict[str, str]:
        return {
            "compute": self.compute_candidate,
            "database": self.database_candidate,
            "network": self.network_candidate,
            "cache_preference": self.cache_preference,
            "observability_mode": self.observability_mode,
        }


def _repo_tokens(repo_context: RepoContext | None) -> set[str]:
    if not repo_context:
        return set()
    tokens = {item.lower() for item in repo_context.frameworks + repo_context.dependencies + repo_context.entrypoints}
    tokens.add(repo_context.runtime_family.lower())
    tokens.add(repo_context.packaging_strategy.lower())
    return tokens


def _repo_profile(repo_context: RepoContext | None) -> dict[str, bool]:
    tokens = _repo_tokens(repo_context)
    static_frontend = bool(tokens & FRONTEND_FRAMEWORKS) and not bool(tokens & SERVER_FRAMEWORKS) and (repo_context.packaging_strategy != "docker" if repo_context else True)
    server_backend = bool(tokens & SERVER_FRAMEWORKS) or (repo_context.packaging_strategy == "docker" if repo_context else False)
    realtime = bool(tokens & REALTIME_TOKENS)
    return {"static_frontend": static_frontend, "server_backend": server_backend, "realtime": realtime}


class InternalPlanningService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _heuristic_draft(
        self,
        requirements: RequirementSpec,
        repo_context: RepoContext | None,
        aws_context: AwsReadOnlyContext | None,
        knowledge_citations: list[KnowledgeCitation],
    ) -> InternalPlanDraft:
        repo = _repo_profile(repo_context)
        if requirements.deployment_style == "static_site" and not requirements.requires_persistent_data and not repo["server_backend"]:
            compute = "aws_s3_static_site"
            network = "edge-static-site"
            database = "none"
        elif requirements.runtime_family == "serverless" and requirements.expected_rps < 700 and not repo["realtime"]:
            compute = "aws_lambda"
            network = "regional-serverless-edge" if not requirements.requires_persistent_data and len(requirements.regions) == 1 else "multi-az-private-subnet"
            database = "none" if not requirements.requires_persistent_data else ("aws_dynamodb" if requirements.database_kind == "dynamodb" else "aws_rds_postgresql")
        else:
            compute = "aws_ecs_fargate"
            network = "multi-region-active-passive" if len(requirements.regions) > 1 else "multi-az-private-subnet"
            if not requirements.requires_persistent_data:
                database = "none"
            elif requirements.database_kind == "dynamodb":
                database = "aws_dynamodb"
            elif requirements.data_size_gb >= 1024 or requirements.latency_slo_ms <= 10:
                database = "aws_aurora_postgresql"
            else:
                database = "aws_rds_postgresql"
        observability_mode = "minimal" if requirements.monthly_budget is not None or not requirements.requires_persistent_data else "standard"
        cache_preference = "avoid" if (not requirements.cache_required or not requirements.requires_persistent_data) else "prefer"
        rationale = [
            f"Initial draft compute candidate: {compute}.",
            f"Initial draft datastore candidate: {database}.",
            f"Initial draft network candidate: {network}.",
        ]
        if repo_context and repo_context.analysis_summary:
            rationale.append(repo_context.analysis_summary)
        if aws_context and aws_context.account_id:
            rationale.append(f"Read-only AWS account context is available for account {aws_context.account_id}.")
        if knowledge_citations:
            rationale.append("Grounding references prepared for validation: " + ", ".join(citation.title for citation in knowledge_citations[:3]) + ".")
        summary = "An internal draft plan was formed from the workload, repo structure, and AWS operating context before grounded validation."
        return InternalPlanDraft(
            provider="heuristic",
            summary=summary,
            compute_candidate=compute,
            database_candidate=database,
            network_candidate=network,
            cache_preference=cache_preference,
            observability_mode=observability_mode,
            rationale=rationale,
            assumptions=list(requirements.notes[:4]),
        )

    def _draft_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "summary": {"type": "string"},
                "compute_candidate": {"type": "string"},
                "database_candidate": {"type": "string"},
                "network_candidate": {"type": "string"},
                "cache_preference": {"type": "string"},
                "observability_mode": {"type": "string"},
                "rationale": {"type": "array", "items": {"type": "string"}},
                "assumptions": {"type": "array", "items": {"type": "string"}},
            },
            "required": [
                "summary",
                "compute_candidate",
                "database_candidate",
                "network_candidate",
                "cache_preference",
                "observability_mode",
                "rationale",
                "assumptions",
            ],
        }

    async def draft(
        self,
        requirements: RequirementSpec,
        repo_context: RepoContext | None,
        aws_context: AwsReadOnlyContext | None,
        knowledge_citations: list[KnowledgeCitation],
    ) -> InternalPlanDraft:
        if self._settings.ai_provider != "openai" or not self._settings.openai_api_key:
            return self._heuristic_draft(requirements, repo_context, aws_context, knowledge_citations)

        prompt = (
            "You are the internal draft planner for an AWS deployment assistant. Produce an initial architecture draft only. "
            "Do not optimize away user constraints. Respect budget, persistence, latency, traffic, and repo shape. "
            "This draft will be validated by a grounded engine, so prefer realistic AWS choices."
        )
        payload = {
            "requirements": requirements.to_dict(),
            "repo_context": repo_context.to_dict() if repo_context else None,
            "aws_context": aws_context.to_dict() if aws_context else None,
            "knowledge_citations": [citation.to_dict() for citation in knowledge_citations[:6]],
            "allowed_compute": ["aws_s3_static_site", "aws_lambda", "aws_ecs_fargate", "aws_ec2", "aws_eks"],
            "allowed_database": ["none", "aws_rds_postgresql", "aws_aurora_postgresql", "aws_dynamodb"],
            "allowed_network": ["edge-static-site", "regional-serverless-edge", "multi-az-private-subnet", "multi-region-active-passive", "multi-region-active-active"],
            "allowed_cache_preferences": ["auto", "prefer", "avoid"],
            "allowed_observability_modes": ["minimal", "standard"],
        }
        try:
            response = await request_json_schema(
                self._settings,
                system_prompt=prompt,
                user_payload=payload,
                schema_name="internal_plan_draft",
                schema=self._draft_schema(),
            )
            result = response.payload
            return InternalPlanDraft(
                provider=f"openai:{response.model}",
                summary=result["summary"],
                compute_candidate=result["compute_candidate"],
                database_candidate=result["database_candidate"],
                network_candidate=result["network_candidate"],
                cache_preference=result.get("cache_preference", "auto"),
                observability_mode=result.get("observability_mode", "standard"),
                rationale=list(result.get("rationale", [])),
                assumptions=list(result.get("assumptions", [])),
            )
        except OpenAIRuntimeError:
            return self._heuristic_draft(requirements, repo_context, aws_context, knowledge_citations)

    async def finalize_summary(
        self,
        requirements: RequirementSpec,
        repo_context: RepoContext | None,
        aws_context: AwsReadOnlyContext | None,
        draft: InternalPlanDraft,
        blueprint: ArchitectureBlueprint,
        decision_records: list[DecisionRecord],
        cost_estimate: CostEstimate,
        governance_report: GovernanceReport,
    ) -> str:
        fallback = self._heuristic_final_summary(requirements, blueprint, cost_estimate, governance_report)
        if self._settings.ai_provider != "openai" or not self._settings.openai_api_key:
            return fallback

        prompt = (
            "You are the final plan narrator for an AWS deployment assistant. The user should only see the validated plan, not the draft. "
            "Explain the final AWS plan in plain language, under 110 words, using non-expert wording. Mention the main runtime, data path, cost posture, and one important tradeoff."
        )
        payload = {
            "requirements": requirements.to_dict(),
            "repo_context": repo_context.to_dict() if repo_context else None,
            "aws_context": aws_context.to_dict() if aws_context else None,
            "internal_draft": {
                "provider": draft.provider,
                "summary": draft.summary,
                "rationale": draft.rationale,
            },
            "validated_blueprint": blueprint.to_dict(),
            "decision_records": [record.to_dict() for record in decision_records],
            "cost_estimate": cost_estimate.to_dict(),
            "governance_report": governance_report.to_dict(),
        }
        try:
            response = await request_text(self._settings, system_prompt=prompt, user_payload=payload)
            return response.text.strip() or fallback
        except OpenAIRuntimeError:
            return fallback

    def _heuristic_final_summary(
        self,
        requirements: RequirementSpec,
        blueprint: ArchitectureBlueprint,
        cost_estimate: CostEstimate,
        governance_report: GovernanceReport,
    ) -> str:
        runtime = blueprint.compute_service.replace("aws_", "").replace("_", " ")
        database = "without a managed application database" if blueprint.database_service == "none" else blueprint.database_service.replace("aws_", "").replace("_", " ")
        cost_note = f"The estimated monthly cost is about ${cost_estimate.total_monthly_usd:.0f} USD"
        if requirements.monthly_budget is not None and requirements.budget_currency:
            cost_note += f", compared with your target of {requirements.budget_currency} {requirements.monthly_budget:g}"
        return f"The platform finalized a validated AWS plan using {runtime} with {database}. {cost_note}. The plan keeps a governance score of {round(governance_report.overall_score * 100)}% after applying reliability, security, and cost rules."
