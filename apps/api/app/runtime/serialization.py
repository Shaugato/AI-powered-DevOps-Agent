from __future__ import annotations

from datetime import datetime

from app.domain.models import (
    AdvisorySession,
    Ambiguity,
    ArchitectureBlueprint,
    ArchitectureComponent,
    ArchitecturePlanPack,
    AssistantConversation,
    AssistantMessage,
    AwsOnboardingPlan,
    AwsProvisioningResult,
    AwsReadOnlyContext,
    ComplianceInference,
    ControlLoopPlan,
    CostEstimate,
    CostLineItem,
    DecisionAlternative,
    DecisionRecord,
    DeploymentPlan,
    DeploymentRun,
    DeploymentStep,
    DeliveryStage,
    EvaluationAssertion,
    EvaluationCase,
    EvaluationCaseResult,
    EvaluationRun,
    FinOpsRecommendation,
    GovernanceReport,
    KnowledgeCitation,
    ObservabilityPlan,
    PolicyCheck,
    ProgressEvent,
    RepoContext,
    RepoInput,
    RequirementAnalysis,
    RequirementSignal,
    RequirementSpec,
    SecurityFinding,
    TerraformDraft,
    TerraformFile,
)


def _parse_datetime(value: str | datetime | None) -> datetime:
    if isinstance(value, datetime):
        return value
    if not value:
        return datetime.utcnow().astimezone()
    return datetime.fromisoformat(value)


def requirement_spec_from_dict(payload: dict | None) -> RequirementSpec | None:
    if not payload:
        return None
    return RequirementSpec(**payload)


def requirement_signal_from_dict(payload: dict) -> RequirementSignal:
    return RequirementSignal(**payload)


def ambiguity_from_dict(payload: dict) -> Ambiguity:
    return Ambiguity(**payload)


def requirement_analysis_from_dict(payload: dict | None) -> RequirementAnalysis | None:
    if not payload:
        return None
    return RequirementAnalysis(
        provider=payload["provider"],
        summary=payload["summary"],
        confidence=float(payload["confidence"]),
        signals=[requirement_signal_from_dict(item) for item in payload.get("signals", [])],
        ambiguities=[ambiguity_from_dict(item) for item in payload.get("ambiguities", [])],
    )


def repo_context_from_dict(payload: dict | None) -> RepoContext | None:
    if not payload:
        return None
    return RepoContext(**payload)


def aws_context_from_dict(payload: dict | None) -> AwsReadOnlyContext | None:
    if not payload:
        return None
    return AwsReadOnlyContext(**payload)


def aws_provisioning_result_from_dict(payload: dict | None) -> AwsProvisioningResult | None:
    if not payload:
        return None
    resolved = dict(payload)
    resolved["aws_context"] = aws_context_from_dict(payload.get("aws_context") or payload.get("awsContext"))
    return AwsProvisioningResult(**resolved)


def architecture_component_from_dict(payload: dict) -> ArchitectureComponent:
    return ArchitectureComponent(**payload)


def architecture_blueprint_from_dict(payload: dict | None) -> ArchitectureBlueprint | None:
    if not payload:
        return None
    return ArchitectureBlueprint(
        provider=payload["provider"],
        topology_name=payload["topology_name"],
        compute_service=payload["compute_service"],
        database_service=payload["database_service"],
        cache_service=payload.get("cache_service"),
        delivery_services=list(payload.get("delivery_services", [])),
        security_services=list(payload.get("security_services", [])),
        observability_services=list(payload.get("observability_services", [])),
        regions=list(payload.get("regions", [])),
        network_profile=payload["network_profile"],
        decision_log=list(payload.get("decision_log", [])),
        weighted_scores=dict(payload.get("weighted_scores", {})),
        components=[architecture_component_from_dict(item) for item in payload.get("components", [])],
    )


def decision_alternative_from_dict(payload: dict) -> DecisionAlternative:
    return DecisionAlternative(
        option=payload["option"],
        score=float(payload["score"]),
        strengths=list(payload.get("strengths", [])),
        risks=list(payload.get("risks", [])),
    )


def decision_record_from_dict(payload: dict) -> DecisionRecord:
    return DecisionRecord(
        domain=payload["domain"],
        selected=payload["selected"],
        rationale=payload["rationale"],
        criteria_weights=dict(payload.get("criteria_weights", {})),
        alternatives=[decision_alternative_from_dict(item) for item in payload.get("alternatives", [])],
        evidence=list(payload.get("evidence", [])),
    )


def cost_line_item_from_dict(payload: dict) -> CostLineItem:
    return CostLineItem(
        name=payload["name"],
        monthly_usd=float(payload["monthly_usd"]),
        rationale=payload["rationale"],
    )


def finops_recommendation_from_dict(payload: dict) -> FinOpsRecommendation:
    return FinOpsRecommendation(
        title=payload["title"],
        detail=payload["detail"],
        estimated_monthly_savings_usd=float(payload.get("estimated_monthly_savings_usd", 0.0)),
        effort=payload["effort"],
        action=payload["action"],
    )


def cost_estimate_from_dict(payload: dict) -> CostEstimate:
    return CostEstimate(
        currency=payload["currency"],
        total_monthly_usd=float(payload["total_monthly_usd"]),
        assumptions=list(payload.get("assumptions", [])),
        line_items=[cost_line_item_from_dict(item) for item in payload.get("line_items", [])],
        pricing_source=payload.get("pricing_source", "catalog"),
        recommendations=[finops_recommendation_from_dict(item) for item in payload.get("recommendations", [])],
    )


def security_finding_from_dict(payload: dict) -> SecurityFinding:
    return SecurityFinding(**payload)


def compliance_inference_from_dict(payload: dict) -> ComplianceInference:
    return ComplianceInference(**payload)


def policy_check_from_dict(payload: dict) -> PolicyCheck:
    return PolicyCheck(
        id=payload["id"],
        framework=payload["framework"],
        pillar=payload["pillar"],
        title=payload["title"],
        status=payload["status"],
        severity=payload["severity"],
        detail=payload["detail"],
        recommendation=payload["recommendation"],
        source_uri=payload["source_uri"],
        evidence=list(payload.get("evidence", [])),
    )


def governance_report_from_dict(payload: dict | None) -> GovernanceReport | None:
    if not payload:
        return None
    return GovernanceReport(
        summary=payload["summary"],
        overall_score=float(payload["overall_score"]),
        profiles_applied=list(payload.get("profiles_applied", [])),
        passed_count=int(payload.get("passed_count", 0)),
        warning_count=int(payload.get("warning_count", 0)),
        failed_count=int(payload.get("failed_count", 0)),
        checks=[policy_check_from_dict(item) for item in payload.get("checks", [])],
    )


def delivery_stage_from_dict(payload: dict) -> DeliveryStage:
    return DeliveryStage(**payload)


def deployment_plan_from_dict(payload: dict | None) -> DeploymentPlan | None:
    if not payload:
        return None
    return DeploymentPlan(
        ci_provider=payload["ci_provider"],
        deployment_strategy=payload["deployment_strategy"],
        rationale=payload["rationale"],
        workflow_path=payload["workflow_path"],
        workflow_yaml=payload["workflow_yaml"],
        pipeline_stages=[delivery_stage_from_dict(item) for item in payload.get("pipeline_stages", [])],
        quality_gates=list(payload.get("quality_gates", [])),
        rollout_steps=list(payload.get("rollout_steps", [])),
        rollback_triggers=list(payload.get("rollback_triggers", [])),
    )


def observability_plan_from_dict(payload: dict | None) -> ObservabilityPlan | None:
    if not payload:
        return None
    return ObservabilityPlan(
        telemetry_stack=list(payload.get("telemetry_stack", [])),
        service_level_objectives=list(payload.get("service_level_objectives", [])),
        dashboards=list(payload.get("dashboards", [])),
        alerts=list(payload.get("alerts", [])),
        incident_automation=list(payload.get("incident_automation", [])),
        self_healing_actions=list(payload.get("self_healing_actions", [])),
        runbook_steps=list(payload.get("runbook_steps", [])),
    )


def control_loop_plan_from_dict(payload: dict | None) -> ControlLoopPlan | None:
    if not payload:
        return None
    return ControlLoopPlan(
        event_sources=list(payload.get("event_sources", [])),
        automation_components=list(payload.get("automation_components", [])),
        remediation_actions=list(payload.get("remediation_actions", [])),
        safety_guards=list(payload.get("safety_guards", [])),
        escalation_policy=list(payload.get("escalation_policy", [])),
    )


def terraform_file_from_dict(payload: dict) -> TerraformFile:
    return TerraformFile(**payload)


def terraform_draft_from_dict(payload: dict) -> TerraformDraft:
    return TerraformDraft(
        summary=payload["summary"],
        validation_status=payload["validation_status"],
        validation_notes=list(payload.get("validation_notes", [])),
        files=[terraform_file_from_dict(item) for item in payload.get("files", [])],
    )


def knowledge_citation_from_dict(payload: dict) -> KnowledgeCitation:
    return KnowledgeCitation(
        id=payload["id"],
        title=payload["title"],
        summary=payload["summary"],
        uri=payload["uri"],
        score=float(payload["score"]),
        tags=list(payload.get("tags", [])),
    )


def deployment_step_from_dict(payload: dict) -> DeploymentStep:
    return DeploymentStep(
        name=payload["name"],
        status=payload["status"],
        detail=payload["detail"],
        command=payload.get("command"),
        started_at=_parse_datetime(payload.get("started_at")) if payload.get("started_at") else None,
        completed_at=_parse_datetime(payload.get("completed_at")) if payload.get("completed_at") else None,
    )


def deployment_run_from_dict(payload: dict | None) -> DeploymentRun | None:
    if not payload:
        return None
    return DeploymentRun(
        id=payload["id"],
        session_id=payload["session_id"],
        provider=payload["provider"],
        mode=payload["mode"],
        status=payload["status"],
        summary=payload["summary"],
        target_regions=list(payload.get("target_regions", [])),
        steps=[deployment_step_from_dict(item) for item in payload.get("steps", [])],
        logs=list(payload.get("logs", [])),
        artifacts=dict(payload.get("artifacts", {})),
        approval_required=bool(payload.get("approval_required", False)),
        created_at=_parse_datetime(payload.get("created_at")),
        updated_at=_parse_datetime(payload.get("updated_at")),
    )


def plan_pack_from_dict(payload: dict | None) -> ArchitecturePlanPack | None:
    if not payload:
        return None
    return ArchitecturePlanPack(
        normalized_requirements=requirement_spec_from_dict(payload.get("normalized_requirements")),
        requirement_analysis=requirement_analysis_from_dict(payload.get("requirement_analysis")),
        repo_context=repo_context_from_dict(payload.get("repo_context")),
        aws_context=aws_context_from_dict(payload.get("aws_context")),
        blueprint=architecture_blueprint_from_dict(payload.get("blueprint")),
        decision_records=[decision_record_from_dict(item) for item in payload.get("decision_records", [])],
        cost_estimate=cost_estimate_from_dict(payload.get("cost_estimate", {})),
        security_findings=[security_finding_from_dict(item) for item in payload.get("security_findings", [])],
        compliance_inferences=[compliance_inference_from_dict(item) for item in payload.get("compliance_inferences", [])],
        governance_report=governance_report_from_dict(payload.get("governance_report")),
        deployment_plan=deployment_plan_from_dict(payload.get("deployment_plan")),
        observability_plan=observability_plan_from_dict(payload.get("observability_plan")),
        control_loop_plan=control_loop_plan_from_dict(payload.get("control_loop_plan")),
        diagram_mermaid=payload["diagram_mermaid"],
        terraform_draft=terraform_draft_from_dict(payload.get("terraform_draft", {})),
        knowledge_citations=[knowledge_citation_from_dict(item) for item in payload.get("knowledge_citations", [])],
        retrieved_knowledge=list(payload.get("retrieved_knowledge", [])),
    )


def progress_event_from_dict(payload: dict) -> ProgressEvent:
    return ProgressEvent(
        step=payload["step"],
        status=payload["status"],
        message=payload["message"],
        percent=int(payload["percent"]),
        timestamp=_parse_datetime(payload.get("timestamp")),
    )


def advisory_session_from_dict(payload: dict) -> AdvisorySession:
    return AdvisorySession(
        id=payload["id"],
        status=payload["status"],
        workload_name=payload["workload_name"],
        requirement_text=payload["requirement_text"],
        created_at=_parse_datetime(payload.get("created_at")),
        updated_at=_parse_datetime(payload.get("updated_at")),
        normalized_requirements=requirement_spec_from_dict(payload.get("normalized_requirements")),
        requirement_analysis=requirement_analysis_from_dict(payload.get("requirement_analysis")),
        blueprint_summary=architecture_blueprint_from_dict(payload.get("blueprint_summary")),
        progress_events=[progress_event_from_dict(item) for item in payload.get("progress_events", [])],
        plan_pack=plan_pack_from_dict(payload.get("plan_pack")),
        error_message=payload.get("error_message"),
    )


def evaluation_assertion_from_dict(payload: dict) -> EvaluationAssertion:
    return EvaluationAssertion(**payload)


def evaluation_case_from_dict(payload: dict) -> EvaluationCase:
    return EvaluationCase(**payload)


def evaluation_case_result_from_dict(payload: dict) -> EvaluationCaseResult:
    return EvaluationCaseResult(
        name=payload["name"],
        prompt=payload["prompt"],
        passed=payload["passed"],
        summary=payload["summary"],
        selected_compute=payload["selected_compute"],
        selected_database=payload["selected_database"],
        selected_network=payload["selected_network"],
        requirement_provider=payload["requirement_provider"],
        confidence=float(payload["confidence"]),
        governance_score=float(payload["governance_score"]),
        assertions=[evaluation_assertion_from_dict(item) for item in payload.get("assertions", [])],
    )


def evaluation_run_from_dict(payload: dict) -> EvaluationRun:
    return EvaluationRun(
        started_at=_parse_datetime(payload.get("started_at")),
        completed_at=_parse_datetime(payload.get("completed_at")),
        total_cases=int(payload["total_cases"]),
        passed_cases=int(payload["passed_cases"]),
        failed_cases=int(payload["failed_cases"]),
        results=[evaluation_case_result_from_dict(item) for item in payload.get("results", [])],
    )


def assistant_message_from_dict(payload: dict) -> AssistantMessage:
    return AssistantMessage(
        id=payload["id"],
        role=payload["role"],
        title=payload["title"],
        body=payload["body"],
        created_at=_parse_datetime(payload.get("created_at") or payload.get("createdAt")),
        metadata=dict(payload.get("metadata", {})),
    )


def assistant_conversation_from_dict(payload: dict | None) -> AssistantConversation | None:
    if not payload:
        return None
    return AssistantConversation(
        id=payload["id"],
        status=payload["status"],
        stage=payload["stage"],
        workload_name=payload.get("workload_name") or payload.get("workloadName") or "",
        summary=payload.get("summary", ""),
        current_focus=payload.get("current_focus") or payload.get("currentFocus") or "goal",
        collected_inputs=dict(payload.get("collected_inputs") or payload.get("collectedInputs") or {}),
        repo_input=RepoInput(**payload["repo_input"]) if payload.get("repo_input") else None,
        repo_context=repo_context_from_dict(payload.get("repo_context") or payload.get("repoContext")),
        aws_context=aws_context_from_dict(payload.get("aws_context") or payload.get("awsContext")),
        aws_onboarding_plan=AwsOnboardingPlan(**(payload.get("aws_onboarding_plan") or payload.get("awsOnboardingPlan"))) if (payload.get("aws_onboarding_plan") or payload.get("awsOnboardingPlan")) else None,
        aws_provisioning_result=aws_provisioning_result_from_dict(payload.get("aws_provisioning_result") or payload.get("awsProvisioningResult")),
        linked_session_id=payload.get("linked_session_id") or payload.get("linkedSessionId"),
        messages=[assistant_message_from_dict(item) for item in payload.get("messages", [])],
        created_at=_parse_datetime(payload.get("created_at") or payload.get("createdAt")),
        updated_at=_parse_datetime(payload.get("updated_at") or payload.get("updatedAt")),
    )



