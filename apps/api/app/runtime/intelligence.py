from __future__ import annotations

from dataclasses import asdict
from typing import Any, Protocol

from app.config import Settings
from app.domain.models import Ambiguity, AwsReadOnlyContext, RepoContext, RequirementAnalysis, RequirementSignal, RequirementSpec
from app.domain.normalizer import normalize_requirements
from app.runtime.openai_runtime import OpenAIRuntimeError, request_json_schema


class RequirementIntelligenceProvider(Protocol):
    async def analyze(
        self,
        workload_name: str,
        requirement_text: str,
        repo_context: RepoContext | None,
        aws_context: AwsReadOnlyContext | None,
    ) -> tuple[RequirementSpec, RequirementAnalysis]: ...


class HeuristicRequirementIntelligenceProvider:
    def _build_analysis(self, spec: RequirementSpec, repo_context: RepoContext | None) -> RequirementAnalysis:
        signals = [
            RequirementSignal("runtime_family", spec.runtime_family, 0.82, "heuristic", "Derived from workload wording, repo packaging hints, and static-vs-service cues."),
            RequirementSignal("deployment_style", spec.deployment_style, 0.8, "heuristic", "Derived from workload wording, repo frameworks, and architectural cues."),
            RequirementSignal("expected_rps", str(spec.expected_rps), 0.82 if spec.expected_rps > 20 else 0.68, "heuristic", "Parsed from explicit RPS or estimated from user-scale wording when RPS was omitted."),
            RequirementSignal("database_kind", spec.database_kind, 0.9 if spec.database_kind != "postgres" else 0.72, "heuristic", "Derived from explicit data requirements; defaults only when the prompt does not clarify persistence needs."),
            RequirementSignal("regions", ", ".join(spec.regions), 0.8, "heuristic", "Derived from geography keywords."),
        ]
        if spec.monthly_budget is not None and spec.budget_currency:
            signals.append(RequirementSignal("monthly_budget", f"{spec.budget_currency} {spec.monthly_budget}", 0.9, "heuristic", "Parsed from explicit monthly budget wording."))
        signals.append(RequirementSignal("requires_persistent_data", str(spec.requires_persistent_data).lower(), 0.88, "heuristic", "Derived from explicit storage requirements and negative datastore language."))
        if repo_context:
            signals.append(RequirementSignal("repo_packaging", repo_context.packaging_strategy, 0.9, "repo-inspection", "Derived from repository manifests and packaging files."))
            if repo_context.analysis_summary:
                signals.append(RequirementSignal("repo_analysis", repo_context.analysis_summary, 0.86, "repo-intelligence", "Derived from sampled project files and deployment-oriented repo analysis."))

        ambiguities: list[Ambiguity] = []
        if spec.expected_rps == 100:
            ambiguities.append(Ambiguity("What sustained and peak request rate should the production system handle?", "high", "Assuming a conservative baseline of 100 RPS because no explicit traffic envelope was found.", "Provide expected sustained RPS and burst ceiling."))
        if spec.regions == ["us-east-1"] and "us" not in spec.raw_text.lower():
            ambiguities.append(Ambiguity("Which AWS region should be treated as the primary production region?", "medium", "Defaulting to us-east-1 because no explicit deployment geography was found.", "Name the primary AWS region or business geographies."))
        if not spec.compliances:
            ambiguities.append(Ambiguity("Which regulatory or internal compliance frameworks apply?", "medium", "Applying only a generic AWS security baseline.", "List frameworks such as PCI-DSS, HIPAA, GDPR, SOC 2, or internal policy sets."))

        confidence = max(0.52, round(0.92 - (len(ambiguities) * 0.08), 2))
        summary = f"Heuristic extraction identified a {spec.runtime_family} {spec.deployment_style} workload with {spec.expected_rps} RPS expectations across {len(spec.regions)} region(s)."
        if spec.monthly_budget is not None and spec.budget_currency:
            summary += f" The user also set a monthly budget target of {spec.budget_currency} {spec.monthly_budget:g}."
        if not spec.requires_persistent_data:
            summary += " The workload currently looks stateless and does not require a managed application datastore."
        return RequirementAnalysis(provider="heuristic", summary=summary, confidence=confidence, signals=signals, ambiguities=ambiguities)

    async def analyze(
        self,
        workload_name: str,
        requirement_text: str,
        repo_context: RepoContext | None,
        aws_context: AwsReadOnlyContext | None,
    ) -> tuple[RequirementSpec, RequirementAnalysis]:
        spec = normalize_requirements(workload_name, requirement_text, repo_context=repo_context)
        return spec, self._build_analysis(spec, repo_context)


class OpenAIRequirementIntelligenceProvider:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._fallback = HeuristicRequirementIntelligenceProvider()

    def _schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "summary": {"type": "string"},
                "confidence": {"type": "number"},
                "requirement_spec": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "runtime_family": {"type": "string"},
                        "deployment_style": {"type": "string"},
                        "expected_rps": {"type": "integer"},
                        "database_kind": {"type": "string"},
                        "requires_persistent_data": {"type": "boolean"},
                        "data_size_gb": {"type": "integer"},
                        "latency_slo_ms": {"type": "integer"},
                        "monthly_budget": {"type": ["number", "null"]},
                        "budget_currency": {"type": ["string", "null"]},
                        "regions": {"type": "array", "items": {"type": "string"}},
                        "compliances": {"type": "array", "items": {"type": "string"}},
                        "auth_required": {"type": "boolean"},
                        "cache_required": {"type": "boolean"},
                        "background_workers": {"type": "boolean"},
                        "bursty_traffic": {"type": "boolean"},
                        "notes": {"type": "array", "items": {"type": "string"}}
                    },
                    "required": ["runtime_family", "deployment_style", "expected_rps", "database_kind", "requires_persistent_data", "data_size_gb", "latency_slo_ms", "monthly_budget", "budget_currency", "regions", "compliances", "auth_required", "cache_required", "background_workers", "bursty_traffic", "notes"]
                },
                "signals": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "name": {"type": "string"},
                            "value": {"type": "string"},
                            "confidence": {"type": "number"},
                            "rationale": {"type": "string"}
                        },
                        "required": ["name", "value", "confidence", "rationale"]
                    }
                },
                "ambiguities": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "question": {"type": "string"},
                            "importance": {"type": "string"},
                            "current_assumption": {"type": "string"},
                            "recommended_resolution": {"type": "string"}
                        },
                        "required": ["question", "importance", "current_assumption", "recommended_resolution"]
                    }
                }
            },
            "required": ["summary", "confidence", "requirement_spec", "signals", "ambiguities"]
        }

    async def analyze(
        self,
        workload_name: str,
        requirement_text: str,
        repo_context: RepoContext | None,
        aws_context: AwsReadOnlyContext | None,
    ) -> tuple[RequirementSpec, RequirementAnalysis]:
        if not self._settings.openai_api_key:
            return await self._fallback.analyze(workload_name, requirement_text, repo_context, aws_context)

        repo_payload = asdict(repo_context) if repo_context else None
        aws_payload = asdict(aws_context) if aws_context else None
        system_prompt = (
            "You are an infrastructure requirement intelligence engine. Extract only the concrete infrastructure intent "
            "from the user input. Prefer precise constraints, keep assumptions explicit, and preserve ambiguity instead "
            "of inventing details. Use repo analysis and AWS posture when they are available. If the user says they do not need to store application data, set database_kind to none and requires_persistent_data to false. If they give a monthly budget, extract it exactly and keep the currency. Prefer static-site or serverless interpretations when the repo and prompt indicate a frontend-heavy application with little or no backend state."
        )
        user_payload = {
            "workload_name": workload_name,
            "requirement_text": requirement_text,
            "repo_context": repo_payload,
            "aws_context": aws_payload,
            "supported_database_kinds": ["none", "postgres", "dynamodb", "object_storage"],
            "supported_runtime_families": ["container", "serverless", "vm", "kubernetes"],
            "supported_deployment_styles": ["web_api", "microservices", "event_driven", "monolith", "static_site"],
        }

        try:
            response = await request_json_schema(
                self._settings,
                system_prompt=system_prompt,
                user_payload=user_payload,
                schema_name="requirement_intelligence",
                schema=self._schema(),
            )
            extracted_payload = response.payload
            spec = normalize_requirements(workload_name, requirement_text, repo_context=repo_context, extracted=extracted_payload.get("requirement_spec"))
            analysis = RequirementAnalysis(
                provider=f"openai:{response.model}",
                summary=extracted_payload.get("summary", "LLM-assisted extraction completed."),
                confidence=float(extracted_payload.get("confidence", 0.8)),
                signals=[RequirementSignal(name=item["name"], value=item["value"], confidence=float(item["confidence"]), source=f"openai-structured-output:{response.model}", rationale=item["rationale"]) for item in extracted_payload.get("signals", [])],
                ambiguities=[Ambiguity(question=item["question"], importance=item["importance"], current_assumption=item["current_assumption"], recommended_resolution=item["recommended_resolution"]) for item in extracted_payload.get("ambiguities", [])],
            )
            return spec, analysis
        except OpenAIRuntimeError:
            spec, fallback_analysis = await self._fallback.analyze(workload_name, requirement_text, repo_context, aws_context)
            fallback_analysis.provider = f"openai-backup:{self._settings.openai_model}"
            fallback_analysis.summary = "The primary model path did not complete cleanly, so a backup reasoning path was used for this plan."
            return spec, fallback_analysis


class RequirementIntelligenceService:
    def __init__(self, settings: Settings) -> None:
        self._provider: RequirementIntelligenceProvider = OpenAIRequirementIntelligenceProvider(settings) if settings.ai_provider == "openai" else HeuristicRequirementIntelligenceProvider()

    async def analyze(
        self,
        workload_name: str,
        requirement_text: str,
        repo_context: RepoContext | None,
        aws_context: AwsReadOnlyContext | None,
    ) -> tuple[RequirementSpec, RequirementAnalysis]:
        return await self._provider.analyze(workload_name, requirement_text, repo_context, aws_context)
