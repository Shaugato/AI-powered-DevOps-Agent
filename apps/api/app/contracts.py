from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ApiModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")


class RepoInputModel(ApiModel):
    repo_url: str | None = Field(default=None, alias="repoUrl")
    branch: str = "main"
    sub_path: str = Field(default="", alias="subPath")
    local_path: str | None = Field(default=None, alias="localPath")


class AwsConnectionRequestModel(ApiModel):
    label: str
    role_arn: str | None = Field(default=None, alias="roleArn")
    external_id: str | None = Field(default=None, alias="externalId")
    regions: list[str] = Field(default_factory=lambda: ["us-east-1"])


class AdvisorySessionRequestModel(ApiModel):
    workload_name: str = Field(alias="workloadName")
    requirement_text: str = Field(alias="requirementText")
    repo_input: RepoInputModel | None = Field(default=None, alias="repoInput")
    aws_context_id: str | None = Field(default=None, alias="awsContextId")


class ProgressEventModel(ApiModel):
    step: str
    status: str
    message: str
    percent: int
    timestamp: datetime


class RepoContextModel(ApiModel):
    repository: str
    branch: str
    runtime_family: str = Field(alias="runtimeFamily")
    packaging_strategy: str = Field(alias="packagingStrategy")
    manifests: dict[str, str]
    ci_provider: str | None = Field(default=None, alias="ciProvider")
    notes: list[str]
    analysis_summary: str | None = Field(default=None, alias="analysisSummary")
    sampled_files: list[str] = Field(default_factory=list, alias="sampledFiles")
    frameworks: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    entrypoints: list[str] = Field(default_factory=list)
    analysis_depth: str = Field(default="manifest", alias="analysisDepth")


class AwsReadOnlyContextModel(ApiModel):
    id: str
    label: str
    status: str
    account_id: str | None = Field(default=None, alias="accountId")
    role_arn: str | None = Field(default=None, alias="roleArn")
    regions: list[str]
    checks: list[str]
    inventory_summary: dict[str, str] = Field(alias="inventorySummary")
    notes: list[str]


class AwsOnboardingRequestModel(ApiModel):
    role_name: str = Field(default="ReadOnlyAutocloud", alias="roleName")
    target_account_id: str | None = Field(default=None, alias="targetAccountId")
    external_id: str | None = Field(default=None, alias="externalId")
    regions: list[str] = Field(default_factory=lambda: ["us-east-1", "eu-central-1"])


class AwsOnboardingPlanModel(ApiModel):
    status: str
    base_profile_name: str = Field(alias="baseProfileName")
    base_account_id: str | None = Field(default=None, alias="baseAccountId")
    base_principal_arn: str | None = Field(default=None, alias="basePrincipalArn")
    target_account_id: str | None = Field(default=None, alias="targetAccountId")
    role_name: str = Field(alias="roleName")
    role_arn: str = Field(alias="roleArn")
    external_id: str | None = Field(default=None, alias="externalId")
    recommended_regions: list[str] = Field(alias="recommendedRegions")
    required_actions: list[str] = Field(alias="requiredActions")
    trust_policy_json: str = Field(alias="trustPolicyJson")
    permission_policy_json: str = Field(alias="permissionPolicyJson")
    cli_commands: list[str] = Field(alias="cliCommands")
    console_steps: list[str] = Field(alias="consoleSteps")
    notes: list[str]


class AwsProvisioningRequestModel(ApiModel):
    role_name: str = Field(default="ReadOnlyAutocloud", alias="roleName")
    target_account_id: str | None = Field(default=None, alias="targetAccountId")
    external_id: str | None = Field(default=None, alias="externalId")
    regions: list[str] = Field(default_factory=lambda: ["us-east-1", "eu-central-1"])
    auto_validate: bool = Field(default=True, alias="autoValidate")


class AwsProvisioningResultModel(ApiModel):
    status: str
    mode: str
    role_name: str = Field(alias="roleName")
    role_arn: str = Field(alias="roleArn")
    target_account_id: str | None = Field(default=None, alias="targetAccountId")
    inline_policy_name: str = Field(alias="inlinePolicyName")
    created: bool
    trust_policy_updated: bool = Field(alias="trustPolicyUpdated")
    permission_policy_updated: bool = Field(alias="permissionPolicyUpdated")
    validation_status: str = Field(alias="validationStatus")
    notes: list[str]
    warnings: list[str]
    cli_commands: list[str] = Field(alias="cliCommands")
    aws_context: AwsReadOnlyContextModel | None = Field(default=None, alias="awsContext")

class RequirementSignalModel(ApiModel):
    name: str
    value: str
    confidence: float
    source: str
    rationale: str


class AmbiguityModel(ApiModel):
    question: str
    importance: str
    current_assumption: str = Field(alias="currentAssumption")
    recommended_resolution: str = Field(alias="recommendedResolution")


class RequirementAnalysisModel(ApiModel):
    provider: str
    summary: str
    confidence: float
    signals: list[RequirementSignalModel]
    ambiguities: list[AmbiguityModel]


class RequirementSpecModel(ApiModel):
    workload_name: str = Field(alias="workloadName")
    raw_text: str = Field(alias="rawText")
    runtime_family: str = Field(alias="runtimeFamily")
    deployment_style: str = Field(alias="deploymentStyle")
    expected_rps: int = Field(alias="expectedRps")
    max_monthly_users: int = Field(alias="maxMonthlyUsers")
    bursty_traffic: bool = Field(alias="burstyTraffic")
    database_kind: str = Field(alias="databaseKind")
    requires_persistent_data: bool = Field(alias="requiresPersistentData")
    data_size_gb: int = Field(alias="dataSizeGb")
    latency_slo_ms: int = Field(alias="latencySloMs")
    monthly_budget: float | None = Field(default=None, alias="monthlyBudget")
    budget_currency: str | None = Field(default=None, alias="budgetCurrency")
    regions: list[str]
    compliances: list[str]
    auth_required: bool = Field(alias="authRequired")
    cache_required: bool = Field(alias="cacheRequired")
    background_workers: bool = Field(alias="backgroundWorkers")
    notes: list[str]


class ArchitectureComponentModel(ApiModel):
    kind: str
    name: str
    purpose: str


class DecisionAlternativeModel(ApiModel):
    option: str
    score: float
    strengths: list[str]
    risks: list[str]


class DecisionRecordModel(ApiModel):
    domain: str
    selected: str
    rationale: str
    criteria_weights: dict[str, float] = Field(alias="criteriaWeights")
    alternatives: list[DecisionAlternativeModel]
    evidence: list[str] = Field(default_factory=list)


class KnowledgeCitationModel(ApiModel):
    id: str
    title: str
    summary: str
    uri: str
    score: float
    tags: list[str]


class ArchitectureBlueprintModel(ApiModel):
    provider: str
    topology_name: str = Field(alias="topologyName")
    compute_service: str = Field(alias="computeService")
    database_service: str = Field(alias="databaseService")
    cache_service: str | None = Field(default=None, alias="cacheService")
    delivery_services: list[str] = Field(alias="deliveryServices")
    security_services: list[str] = Field(alias="securityServices")
    observability_services: list[str] = Field(alias="observabilityServices")
    regions: list[str]
    network_profile: str = Field(alias="networkProfile")
    decision_log: list[str] = Field(alias="decisionLog")
    weighted_scores: dict[str, float] = Field(alias="weightedScores")
    components: list[ArchitectureComponentModel]


class CostLineItemModel(ApiModel):
    name: str
    monthly_usd: float = Field(alias="monthlyUsd")
    rationale: str


class FinOpsRecommendationModel(ApiModel):
    title: str
    detail: str
    estimated_monthly_savings_usd: float = Field(alias="estimatedMonthlySavingsUsd")
    effort: str
    action: str


class CostEstimateModel(ApiModel):
    currency: str
    total_monthly_usd: float = Field(alias="totalMonthlyUsd")
    assumptions: list[str]
    line_items: list[CostLineItemModel] = Field(alias="lineItems")
    pricing_source: str = Field(alias="pricingSource")
    recommendations: list[FinOpsRecommendationModel]


class SecurityFindingModel(ApiModel):
    severity: str
    title: str
    detail: str
    recommendation: str


class ComplianceInferenceModel(ApiModel):
    framework: str
    control: str
    inference: str
    enforced: bool


class PolicyCheckModel(ApiModel):
    id: str
    framework: str
    pillar: str
    title: str
    status: str
    severity: str
    detail: str
    recommendation: str
    source_uri: str = Field(alias="sourceUri")
    evidence: list[str]


class GovernanceReportModel(ApiModel):
    summary: str
    overall_score: float = Field(alias="overallScore")
    profiles_applied: list[str] = Field(alias="profilesApplied")
    passed_count: int = Field(alias="passedCount")
    warning_count: int = Field(alias="warningCount")
    failed_count: int = Field(alias="failedCount")
    checks: list[PolicyCheckModel]


class DeliveryStageModel(ApiModel):
    name: str
    category: str
    automated: bool
    detail: str


class DeploymentPlanModel(ApiModel):
    ci_provider: str = Field(alias="ciProvider")
    deployment_strategy: str = Field(alias="deploymentStrategy")
    rationale: str
    workflow_path: str = Field(alias="workflowPath")
    workflow_yaml: str = Field(alias="workflowYaml")
    pipeline_stages: list[DeliveryStageModel] = Field(alias="pipelineStages")
    quality_gates: list[str] = Field(alias="qualityGates")
    rollout_steps: list[str] = Field(alias="rolloutSteps")
    rollback_triggers: list[str] = Field(alias="rollbackTriggers")


class ObservabilityPlanModel(ApiModel):
    telemetry_stack: list[str] = Field(alias="telemetryStack")
    service_level_objectives: list[str] = Field(alias="serviceLevelObjectives")
    dashboards: list[str]
    alerts: list[str]
    incident_automation: list[str] = Field(alias="incidentAutomation")
    self_healing_actions: list[str] = Field(alias="selfHealingActions")
    runbook_steps: list[str] = Field(alias="runbookSteps")


class ControlLoopPlanModel(ApiModel):
    event_sources: list[str] = Field(alias="eventSources")
    automation_components: list[str] = Field(alias="automationComponents")
    remediation_actions: list[str] = Field(alias="remediationActions")
    safety_guards: list[str] = Field(alias="safetyGuards")
    escalation_policy: list[str] = Field(alias="escalationPolicy")


class TerraformFileModel(ApiModel):
    path: str
    content: str


class TerraformDraftModel(ApiModel):
    summary: str
    validation_status: str = Field(alias="validationStatus")
    validation_notes: list[str] = Field(alias="validationNotes")
    files: list[TerraformFileModel]


class ArchitecturePlanPackModel(ApiModel):
    normalized_requirements: RequirementSpecModel = Field(alias="normalizedRequirements")
    requirement_analysis: RequirementAnalysisModel = Field(alias="requirementAnalysis")
    plan_summary: str = Field(alias="planSummary")
    repo_context: RepoContextModel | None = Field(default=None, alias="repoContext")
    aws_context: AwsReadOnlyContextModel | None = Field(default=None, alias="awsContext")
    blueprint: ArchitectureBlueprintModel
    decision_records: list[DecisionRecordModel] = Field(alias="decisionRecords")
    cost_estimate: CostEstimateModel = Field(alias="costEstimate")
    security_findings: list[SecurityFindingModel] = Field(alias="securityFindings")
    compliance_inferences: list[ComplianceInferenceModel] = Field(alias="complianceInferences")
    governance_report: GovernanceReportModel = Field(alias="governanceReport")
    deployment_plan: DeploymentPlanModel = Field(alias="deploymentPlan")
    observability_plan: ObservabilityPlanModel = Field(alias="observabilityPlan")
    control_loop_plan: ControlLoopPlanModel = Field(alias="controlLoopPlan")
    diagram_mermaid: str = Field(alias="diagramMermaid")
    terraform_draft: TerraformDraftModel = Field(alias="terraformDraft")
    knowledge_citations: list[KnowledgeCitationModel] = Field(alias="knowledgeCitations")
    retrieved_knowledge: list[str] = Field(alias="retrievedKnowledge")


class DeploymentStepModel(ApiModel):
    name: str
    status: str
    detail: str
    command: str | None = None
    started_at: datetime | None = Field(default=None, alias="startedAt")
    completed_at: datetime | None = Field(default=None, alias="completedAt")


class DeploymentRunRequestModel(ApiModel):
    session_id: str = Field(alias="sessionId")
    provider: str = "aws"
    mode: str = "plan"
    approval_token: str | None = Field(default=None, alias="approvalToken")
    resume_run_id: str | None = Field(default=None, alias="resumeRunId")
    target_regions: list[str] = Field(default_factory=list, alias="targetRegions")


class DeploymentRunModel(ApiModel):
    id: str
    session_id: str = Field(alias="sessionId")
    provider: str
    mode: str
    status: str
    summary: str
    target_regions: list[str] = Field(alias="targetRegions")
    steps: list[DeploymentStepModel]
    logs: list[str]
    artifacts: dict[str, str]
    approval_required: bool = Field(alias="approvalRequired")
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")


class EvaluationCaseModel(ApiModel):
    name: str
    prompt: str
    expected_compute: str = Field(alias="expectedCompute")
    expected_database: str = Field(alias="expectedDatabase")
    expected_network: str = Field(alias="expectedNetwork")


class EvaluationAssertionModel(ApiModel):
    field: str
    expected: str
    actual: str
    passed: bool


class EvaluationCaseResultModel(ApiModel):
    name: str
    prompt: str
    passed: bool
    summary: str
    selected_compute: str = Field(alias="selectedCompute")
    selected_database: str = Field(alias="selectedDatabase")
    selected_network: str = Field(alias="selectedNetwork")
    requirement_provider: str = Field(alias="requirementProvider")
    confidence: float
    governance_score: float = Field(alias="governanceScore")
    assertions: list[EvaluationAssertionModel]


class EvaluationRunRequestModel(ApiModel):
    case_names: list[str] | None = Field(default=None, alias="caseNames")


class EvaluationRunModel(ApiModel):
    started_at: datetime = Field(alias="startedAt")
    completed_at: datetime = Field(alias="completedAt")
    total_cases: int = Field(alias="totalCases")
    passed_cases: int = Field(alias="passedCases")
    failed_cases: int = Field(alias="failedCases")
    results: list[EvaluationCaseResultModel]


class AdvisorySessionModel(ApiModel):
    id: str
    status: str
    workload_name: str = Field(alias="workloadName")
    requirement_text: str = Field(alias="requirementText")
    normalized_requirements: RequirementSpecModel | None = Field(default=None, alias="normalizedRequirements")
    requirement_analysis: RequirementAnalysisModel | None = Field(default=None, alias="requirementAnalysis")
    blueprint_summary: ArchitectureBlueprintModel | None = Field(default=None, alias="blueprintSummary")
    progress_events: list[ProgressEventModel] = Field(alias="progressEvents")
    plan_pack: ArchitecturePlanPackModel | None = Field(default=None, alias="planPack")
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")
    error_message: str | None = Field(default=None, alias="errorMessage")


class UserProfileModel(ApiModel):
    subject: str
    display_name: str = Field(alias="displayName")
    role: str


class SystemProfileModel(ApiModel):
    api_version: str = Field(alias="apiVersion")
    advisory_boundary: str = Field(alias="advisoryBoundary")
    auth_mode: str = Field(alias="authMode")
    ai_provider: str = Field(alias="aiProvider")
    openai_model: str = Field(alias="openaiModel")
    openai_configured: bool = Field(alias="openaiConfigured")
    embedding_provider: str = Field(alias="embeddingProvider")
    embedding_model: str = Field(alias="embeddingModel")
    oidc_issuer_url: str = Field(default="", alias="oidcIssuerUrl")
    oidc_audience: str = Field(default="", alias="oidcAudience")
    cloud_mutation_enabled: bool = Field(default=False, alias="cloudMutationEnabled")
    session_store_backend: str = Field(alias="sessionStoreBackend")
    knowledge_backend: str = Field(alias="knowledgeBackend")
    database_configured: bool = Field(alias="databaseConfigured")
    redis_configured: bool = Field(alias="redisConfigured")
    allow_remote_repo_clone: bool = Field(alias="allowRemoteRepoClone")

class AssistantMessageModel(ApiModel):
    id: str
    role: str
    title: str
    body: str
    created_at: datetime = Field(alias="createdAt")
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class AssistantConversationCreateRequestModel(ApiModel):
    workload_name: str | None = Field(default=None, alias="workloadName")
    initial_message: str | None = Field(default=None, alias="initialMessage")


class AssistantMessageRequestModel(ApiModel):
    message: str


class AssistantConversationModel(ApiModel):
    id: str
    status: str
    stage: str
    workload_name: str = Field(alias="workloadName")
    summary: str
    current_focus: str = Field(alias="currentFocus")
    collected_inputs: dict[str, str] = Field(alias="collectedInputs")
    repo_context: RepoContextModel | None = Field(default=None, alias="repoContext")
    aws_context: AwsReadOnlyContextModel | None = Field(default=None, alias="awsContext")
    aws_onboarding_plan: AwsOnboardingPlanModel | None = Field(default=None, alias="awsOnboardingPlan")
    aws_provisioning_result: AwsProvisioningResultModel | None = Field(default=None, alias="awsProvisioningResult")
    linked_session_id: str | None = Field(default=None, alias="linkedSessionId")
    messages: list[AssistantMessageModel]
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")






