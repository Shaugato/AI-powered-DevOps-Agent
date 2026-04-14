export type SessionStatus = "queued" | "running" | "completed" | "failed";
export type ProgressState = "queued" | "running" | "completed" | "failed";
export type Severity = "low" | "medium" | "high" | "critical";
export type PolicyStatus = "pass" | "warning" | "fail";

export interface RepoInput {
  repoUrl?: string;
  branch?: string;
  subPath?: string;
  localPath?: string;
}

export interface RepoContext {
  repository: string;
  branch: string;
  runtimeFamily: string;
  packagingStrategy: string;
  manifests: Record<string, string>;
  ciProvider?: string;
  notes: string[];
  analysisSummary?: string;
  sampledFiles: string[];
  frameworks: string[];
  dependencies: string[];
  entrypoints: string[];
  analysisDepth: string;
}

export interface AwsConnectionRequest {
  label: string;
  roleArn?: string;
  externalId?: string;
  regions: string[];
}

export interface AwsReadOnlyContext {
  id: string;
  label: string;
  status: string;
  accountId?: string;
  roleArn?: string;
  regions: string[];
  checks: string[];
  inventorySummary: Record<string, string>;
  notes: string[];
}

export interface AwsOnboardingRequest {
  roleName?: string;
  targetAccountId?: string;
  externalId?: string;
  regions?: string[];
}

export interface AwsOnboardingPlan {
  status: string;
  baseProfileName: string;
  baseAccountId?: string;
  basePrincipalArn?: string;
  targetAccountId?: string;
  roleName: string;
  roleArn: string;
  externalId?: string;
  recommendedRegions: string[];
  requiredActions: string[];
  trustPolicyJson: string;
  permissionPolicyJson: string;
  cliCommands: string[];
  consoleSteps: string[];
  notes: string[];
}

export interface AwsProvisioningRequest {
  roleName?: string;
  targetAccountId?: string;
  externalId?: string;
  regions?: string[];
  autoValidate?: boolean;
}

export interface AwsProvisioningResult {
  status: string;
  mode: string;
  roleName: string;
  roleArn: string;
  targetAccountId?: string;
  inlinePolicyName: string;
  created: boolean;
  trustPolicyUpdated: boolean;
  permissionPolicyUpdated: boolean;
  validationStatus: string;
  notes: string[];
  warnings: string[];
  cliCommands: string[];
  awsContext?: AwsReadOnlyContext;
}
export interface AdvisorySessionRequest {
  workloadName: string;
  requirementText: string;
  repoInput?: RepoInput;
  awsContextId?: string;
}

export interface RequirementSignal {
  name: string;
  value: string;
  confidence: number;
  source: string;
  rationale: string;
}

export interface Ambiguity {
  question: string;
  importance: string;
  currentAssumption: string;
  recommendedResolution: string;
}

export interface RequirementAnalysis {
  provider: string;
  summary: string;
  confidence: number;
  signals: RequirementSignal[];
  ambiguities: Ambiguity[];
}

export interface RequirementSpec {
  workloadName: string;
  rawText: string;
  runtimeFamily: string;
  deploymentStyle: string;
  expectedRps: number;
  maxMonthlyUsers: number;
  burstyTraffic: boolean;
  databaseKind: string;
  requiresPersistentData: boolean;
  dataSizeGb: number;
  latencySloMs: number;
  monthlyBudget?: number;
  budgetCurrency?: string;
  regions: string[];
  compliances: string[];
  authRequired: boolean;
  cacheRequired: boolean;
  backgroundWorkers: boolean;
  notes: string[];
}

export interface ArchitectureComponent {
  kind: string;
  name: string;
  purpose: string;
}

export interface DecisionAlternative {
  option: string;
  score: number;
  strengths: string[];
  risks: string[];
}

export interface DecisionRecord {
  domain: string;
  selected: string;
  rationale: string;
  criteriaWeights: Record<string, number>;
  alternatives: DecisionAlternative[];
  evidence: string[];
}

export interface KnowledgeCitation {
  id: string;
  title: string;
  summary: string;
  uri: string;
  score: number;
  tags: string[];
}

export interface ArchitectureBlueprint {
  provider: string;
  topologyName: string;
  computeService: string;
  databaseService: string;
  cacheService?: string;
  deliveryServices: string[];
  securityServices: string[];
  observabilityServices: string[];
  regions: string[];
  networkProfile: string;
  decisionLog: string[];
  weightedScores: Record<string, number>;
  components: ArchitectureComponent[];
}

export interface CostLineItem {
  name: string;
  monthlyUsd: number;
  rationale: string;
}

export interface FinOpsRecommendation {
  title: string;
  detail: string;
  estimatedMonthlySavingsUsd: number;
  effort: string;
  action: string;
}

export interface CostEstimate {
  currency: string;
  totalMonthlyUsd: number;
  assumptions: string[];
  lineItems: CostLineItem[];
  pricingSource: string;
  recommendations: FinOpsRecommendation[];
}

export interface SecurityFinding {
  severity: Severity;
  title: string;
  detail: string;
  recommendation: string;
}

export interface ComplianceInference {
  framework: string;
  control: string;
  inference: string;
  enforced: boolean;
}

export interface PolicyCheck {
  id: string;
  framework: string;
  pillar: string;
  title: string;
  status: PolicyStatus;
  severity: Severity;
  detail: string;
  recommendation: string;
  sourceUri: string;
  evidence: string[];
}

export interface GovernanceReport {
  summary: string;
  overallScore: number;
  profilesApplied: string[];
  passedCount: number;
  warningCount: number;
  failedCount: number;
  checks: PolicyCheck[];
}

export interface DeliveryStage {
  name: string;
  category: string;
  automated: boolean;
  detail: string;
}

export interface DeploymentPlan {
  ciProvider: string;
  deploymentStrategy: string;
  rationale: string;
  workflowPath: string;
  workflowYaml: string;
  pipelineStages: DeliveryStage[];
  qualityGates: string[];
  rolloutSteps: string[];
  rollbackTriggers: string[];
}

export interface ObservabilityPlan {
  telemetryStack: string[];
  serviceLevelObjectives: string[];
  dashboards: string[];
  alerts: string[];
  incidentAutomation: string[];
  selfHealingActions: string[];
  runbookSteps: string[];
}

export interface ControlLoopPlan {
  eventSources: string[];
  automationComponents: string[];
  remediationActions: string[];
  safetyGuards: string[];
  escalationPolicy: string[];
}

export interface TerraformFile {
  path: string;
  content: string;
}

export interface TerraformDraft {
  summary: string;
  validationStatus: string;
  validationNotes: string[];
  files: TerraformFile[];
}

export interface ArchitecturePlanPack {
  normalizedRequirements: RequirementSpec;
  requirementAnalysis: RequirementAnalysis;
  planSummary: string;
  repoContext?: RepoContext;
  awsContext?: AwsReadOnlyContext;
  blueprint: ArchitectureBlueprint;
  decisionRecords: DecisionRecord[];
  costEstimate: CostEstimate;
  securityFindings: SecurityFinding[];
  complianceInferences: ComplianceInference[];
  governanceReport: GovernanceReport;
  deploymentPlan: DeploymentPlan;
  observabilityPlan: ObservabilityPlan;
  controlLoopPlan: ControlLoopPlan;
  diagramMermaid: string;
  terraformDraft: TerraformDraft;
  knowledgeCitations: KnowledgeCitation[];
  retrievedKnowledge: string[];
}

export interface DeploymentStep {
  name: string;
  status: string;
  detail: string;
  command?: string;
  startedAt?: string;
  completedAt?: string;
}

export interface DeploymentRunRequest {
  sessionId: string;
  provider?: string;
  mode?: string;
  approvalToken?: string;
  resumeRunId?: string;
  targetRegions?: string[];
}

export interface DeploymentRun {
  id: string;
  sessionId: string;
  provider: string;
  mode: string;
  status: string;
  summary: string;
  targetRegions: string[];
  steps: DeploymentStep[];
  logs: string[];
  artifacts: Record<string, string>;
  approvalRequired: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface EvaluationCase {
  name: string;
  prompt: string;
  expectedCompute: string;
  expectedDatabase: string;
  expectedNetwork: string;
}

export interface EvaluationAssertion {
  field: string;
  expected: string;
  actual: string;
  passed: boolean;
}

export interface EvaluationCaseResult {
  name: string;
  prompt: string;
  passed: boolean;
  summary: string;
  selectedCompute: string;
  selectedDatabase: string;
  selectedNetwork: string;
  requirementProvider: string;
  confidence: number;
  governanceScore: number;
  assertions: EvaluationAssertion[];
}

export interface EvaluationRunRequest {
  caseNames?: string[];
}

export interface EvaluationRun {
  startedAt: string;
  completedAt: string;
  totalCases: number;
  passedCases: number;
  failedCases: number;
  results: EvaluationCaseResult[];
}

export interface ProgressEvent {
  step: string;
  status: ProgressState;
  message: string;
  percent: number;
  timestamp: string;
}

export interface AdvisorySession {
  id: string;
  status: SessionStatus;
  workloadName: string;
  requirementText: string;
  normalizedRequirements?: RequirementSpec;
  requirementAnalysis?: RequirementAnalysis;
  blueprintSummary?: ArchitectureBlueprint;
  progressEvents: ProgressEvent[];
  planPack?: ArchitecturePlanPack;
  createdAt: string;
  updatedAt: string;
  errorMessage?: string;
}

export interface UserProfile {
  subject: string;
  displayName: string;
  role: "admin" | "architect" | "reviewer" | "viewer";
}

export interface SystemProfile {
  apiVersion: string;
  advisoryBoundary: string;
  authMode: string;
  aiProvider: string;
  openaiModel: string;
  openaiConfigured: boolean;
  embeddingProvider: string;
  embeddingModel: string;
  oidcIssuerUrl: string;
  oidcAudience: string;
  cloudMutationEnabled: boolean;
  sessionStoreBackend: string;
  knowledgeBackend: string;
  databaseConfigured: boolean;
  redisConfigured: boolean;
  allowRemoteRepoClone: boolean;
}
export interface AssistantMessage {
  id: string;
  role: "assistant" | "user" | "status";
  title: string;
  body: string;
  createdAt: string;
  metadata: Record<string, string | number | boolean | null>;
}

export interface AssistantConversationCreateRequest {
  workloadName?: string;
  initialMessage?: string;
}

export interface AssistantMessageRequest {
  message: string;
}

export interface AssistantConversation {
  id: string;
  status: string;
  stage: string;
  workloadName: string;
  summary: string;
  currentFocus: string;
  collectedInputs: Record<string, string>;
  repoContext?: RepoContext;
  awsContext?: AwsReadOnlyContext;
  awsOnboardingPlan?: AwsOnboardingPlan;
  awsProvisioningResult?: AwsProvisioningResult;
  linkedSessionId?: string;
  messages: AssistantMessage[];
  createdAt: string;
  updatedAt: string;
}





