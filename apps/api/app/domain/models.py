from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class RequirementSignal:
    name: str
    value: str
    confidence: float
    source: str
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class Ambiguity:
    question: str
    importance: str
    current_assumption: str
    recommended_resolution: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class RequirementAnalysis:
    provider: str
    summary: str
    confidence: float
    signals: list[RequirementSignal] = field(default_factory=list)
    ambiguities: list[Ambiguity] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class KnowledgeCitation:
    id: str
    title: str
    summary: str
    uri: str
    score: float
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class DecisionAlternative:
    option: str
    score: float
    strengths: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class DecisionRecord:
    domain: str
    selected: str
    rationale: str
    criteria_weights: dict[str, float] = field(default_factory=dict)
    alternatives: list[DecisionAlternative] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class RequirementSpec:
    workload_name: str
    raw_text: str
    runtime_family: str = "container"
    deployment_style: str = "web_api"
    expected_rps: int = 100
    max_monthly_users: int = 10000
    bursty_traffic: bool = False
    database_kind: str = "postgres"
    requires_persistent_data: bool = True
    data_size_gb: int = 100
    latency_slo_ms: int = 150
    monthly_budget: float | None = None
    budget_currency: str | None = None
    regions: list[str] = field(default_factory=lambda: ["us-east-1"])
    compliances: list[str] = field(default_factory=list)
    auth_required: bool = True
    cache_required: bool = False
    background_workers: bool = False
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class RepoInput:
    repo_url: str | None = None
    branch: str = "main"
    sub_path: str = ""
    local_path: str | None = None


@dataclass(slots=True)
class RepoContext:
    repository: str
    branch: str
    runtime_family: str
    packaging_strategy: str
    manifests: dict[str, str]
    ci_provider: str | None = None
    notes: list[str] = field(default_factory=list)
    analysis_summary: str | None = None
    sampled_files: list[str] = field(default_factory=list)
    frameworks: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    entrypoints: list[str] = field(default_factory=list)
    analysis_depth: str = 'manifest'

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class AwsConnectionRequest:
    label: str
    role_arn: str | None = None
    external_id: str | None = None
    regions: list[str] = field(default_factory=lambda: ["us-east-1"])


@dataclass(slots=True)
class AwsReadOnlyContext:
    id: str
    label: str
    status: str
    account_id: str | None = None
    role_arn: str | None = None
    regions: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    inventory_summary: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class AwsOnboardingRequest:
    role_name: str = "ReadOnlyAutocloud"
    target_account_id: str | None = None
    external_id: str | None = None
    regions: list[str] = field(default_factory=lambda: ["us-east-1", "eu-central-1"])

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class AwsOnboardingPlan:
    status: str
    base_profile_name: str
    base_account_id: str | None
    base_principal_arn: str | None
    target_account_id: str | None
    role_name: str
    role_arn: str
    external_id: str | None
    recommended_regions: list[str] = field(default_factory=list)
    required_actions: list[str] = field(default_factory=list)
    trust_policy_json: str = ""
    permission_policy_json: str = ""
    cli_commands: list[str] = field(default_factory=list)
    console_steps: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

@dataclass(slots=True)
class AwsProvisioningRequest:
    role_name: str = "ReadOnlyAutocloud"
    target_account_id: str | None = None
    external_id: str | None = None
    regions: list[str] = field(default_factory=lambda: ["us-east-1", "eu-central-1"])
    auto_validate: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class AwsProvisioningResult:
    status: str
    mode: str
    role_name: str
    role_arn: str
    target_account_id: str | None
    inline_policy_name: str
    created: bool = False
    trust_policy_updated: bool = False
    permission_policy_updated: bool = False
    validation_status: str = "not-run"
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    cli_commands: list[str] = field(default_factory=list)
    aws_context: AwsReadOnlyContext | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

@dataclass(slots=True)
class ArchitectureComponent:
    kind: str
    name: str
    purpose: str


@dataclass(slots=True)
class ArchitectureBlueprint:
    provider: str
    topology_name: str
    compute_service: str
    database_service: str
    cache_service: str | None
    delivery_services: list[str]
    security_services: list[str]
    observability_services: list[str]
    regions: list[str]
    network_profile: str
    decision_log: list[str]
    weighted_scores: dict[str, float]
    components: list[ArchitectureComponent]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class CostLineItem:
    name: str
    monthly_usd: float
    rationale: str


@dataclass(slots=True)
class FinOpsRecommendation:
    title: str
    detail: str
    estimated_monthly_savings_usd: float
    effort: str
    action: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class CostEstimate:
    currency: str
    total_monthly_usd: float
    assumptions: list[str]
    line_items: list[CostLineItem]
    pricing_source: str = "catalog"
    recommendations: list[FinOpsRecommendation] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SecurityFinding:
    severity: str
    title: str
    detail: str
    recommendation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ComplianceInference:
    framework: str
    control: str
    inference: str
    enforced: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PolicyCheck:
    id: str
    framework: str
    pillar: str
    title: str
    status: str
    severity: str
    detail: str
    recommendation: str
    source_uri: str
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class GovernanceReport:
    summary: str
    overall_score: float
    profiles_applied: list[str] = field(default_factory=list)
    passed_count: int = 0
    warning_count: int = 0
    failed_count: int = 0
    checks: list[PolicyCheck] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class DeliveryStage:
    name: str
    category: str
    automated: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class DeploymentPlan:
    ci_provider: str
    deployment_strategy: str
    rationale: str
    workflow_path: str
    workflow_yaml: str
    pipeline_stages: list[DeliveryStage] = field(default_factory=list)
    quality_gates: list[str] = field(default_factory=list)
    rollout_steps: list[str] = field(default_factory=list)
    rollback_triggers: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ObservabilityPlan:
    telemetry_stack: list[str] = field(default_factory=list)
    service_level_objectives: list[str] = field(default_factory=list)
    dashboards: list[str] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    incident_automation: list[str] = field(default_factory=list)
    self_healing_actions: list[str] = field(default_factory=list)
    runbook_steps: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ControlLoopPlan:
    event_sources: list[str] = field(default_factory=list)
    automation_components: list[str] = field(default_factory=list)
    remediation_actions: list[str] = field(default_factory=list)
    safety_guards: list[str] = field(default_factory=list)
    escalation_policy: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class TerraformFile:
    path: str
    content: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class TerraformDraft:
    summary: str
    validation_status: str
    validation_notes: list[str]
    files: list[TerraformFile]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class DeploymentStep:
    name: str
    status: str
    detail: str
    command: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        if self.started_at:
            payload["started_at"] = self.started_at.isoformat()
        if self.completed_at:
            payload["completed_at"] = self.completed_at.isoformat()
        return payload


@dataclass(slots=True)
class DeploymentRunRequest:
    session_id: str
    provider: str = "aws"
    mode: str = "plan"
    approval_token: str | None = None
    resume_run_id: str | None = None
    target_regions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class DeploymentRun:
    id: str
    session_id: str
    provider: str
    mode: str
    status: str
    summary: str
    target_regions: list[str] = field(default_factory=list)
    steps: list[DeploymentStep] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)
    artifacts: dict[str, str] = field(default_factory=dict)
    approval_required: bool = False
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["created_at"] = self.created_at.isoformat()
        payload["updated_at"] = self.updated_at.isoformat()
        payload["steps"] = [step.to_dict() for step in self.steps]
        return payload


@dataclass(slots=True)
class ArchitecturePlanPack:
    normalized_requirements: RequirementSpec
    requirement_analysis: RequirementAnalysis
    plan_summary: str
    repo_context: RepoContext | None
    aws_context: AwsReadOnlyContext | None
    blueprint: ArchitectureBlueprint
    decision_records: list[DecisionRecord]
    cost_estimate: CostEstimate
    security_findings: list[SecurityFinding]
    compliance_inferences: list[ComplianceInference]
    governance_report: GovernanceReport
    deployment_plan: DeploymentPlan
    observability_plan: ObservabilityPlan
    control_loop_plan: ControlLoopPlan
    diagram_mermaid: str
    terraform_draft: TerraformDraft
    knowledge_citations: list[KnowledgeCitation]
    retrieved_knowledge: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class EvaluationCase:
    name: str
    prompt: str
    expected_compute: str
    expected_database: str
    expected_network: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class EvaluationAssertion:
    field: str
    expected: str
    actual: str
    passed: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class EvaluationCaseResult:
    name: str
    prompt: str
    passed: bool
    summary: str
    selected_compute: str
    selected_database: str
    selected_network: str
    requirement_provider: str
    confidence: float
    governance_score: float
    assertions: list[EvaluationAssertion] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class EvaluationRun:
    started_at: datetime
    completed_at: datetime
    total_cases: int
    passed_cases: int
    failed_cases: int
    results: list[EvaluationCaseResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["started_at"] = self.started_at.isoformat()
        payload["completed_at"] = self.completed_at.isoformat()
        return payload


@dataclass(slots=True)
class ProgressEvent:
    step: str
    status: str
    message: str
    percent: int
    timestamp: datetime = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["timestamp"] = self.timestamp.isoformat()
        return payload


@dataclass(slots=True)
class AdvisorySession:
    id: str
    status: str
    workload_name: str
    requirement_text: str
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    normalized_requirements: RequirementSpec | None = None
    requirement_analysis: RequirementAnalysis | None = None
    blueprint_summary: ArchitectureBlueprint | None = None
    progress_events: list[ProgressEvent] = field(default_factory=list)
    plan_pack: ArchitecturePlanPack | None = None
    error_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["created_at"] = self.created_at.isoformat()
        payload["updated_at"] = self.updated_at.isoformat()
        payload["progress_events"] = [event.to_dict() for event in self.progress_events]
        return payload

@dataclass(slots=True)
class AssistantMessage:
    id: str
    role: str
    title: str
    body: str
    created_at: datetime = field(default_factory=utc_now)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["created_at"] = self.created_at.isoformat()
        return payload


@dataclass(slots=True)
class AssistantConversation:
    id: str
    status: str
    stage: str
    workload_name: str = ""
    summary: str = ""
    current_focus: str = "goal"
    collected_inputs: dict[str, str] = field(default_factory=dict)
    repo_input: RepoInput | None = None
    repo_context: RepoContext | None = None
    aws_context: AwsReadOnlyContext | None = None
    aws_onboarding_plan: AwsOnboardingPlan | None = None
    aws_provisioning_result: AwsProvisioningResult | None = None
    linked_session_id: str | None = None
    messages: list[AssistantMessage] = field(default_factory=list)
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["created_at"] = self.created_at.isoformat()
        payload["updated_at"] = self.updated_at.isoformat()
        payload["messages"] = [message.to_dict() for message in self.messages]
        return payload





