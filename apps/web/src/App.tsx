import { startTransition, useEffect, useRef, useState } from "react";
import type {
  AdvisorySession,
  ArchitecturePlanPack,
  AssistantConversation,
  AssistantMessage,
  AwsOnboardingPlan,
  AwsProvisioningResult,
  AwsReadOnlyContext,
  DeploymentRun,
  EvaluationCase,
  EvaluationRun,
  ProgressEvent,
  RepoContext,
  SystemProfile,
  UserProfile,
} from "@autocloud/shared";
import {
  clearAuthToken,
  configureAuthMode,
  connectConversationAws,
  connectSessionStream,
  createAssistantConversation,
  createDeploymentRun,
  createPlanFromConversation,
  downloadTerraformBundle,
  getArtifacts,
  getAssistantConversation,
  getAuthToken,
  getCurrentUser,
  getEvaluationCases,
  getSession,
  getSystemProfile,
  inspectConversationRepo,
  listDeploymentRuns,
  prepareConversationAws,
  provisionConversationAws,
  runEvaluations,
  sendAssistantMessage,
  setAuthToken,
  transcribeConversationVoice,
  getAssistantSpeech,
} from "./api";

const workflowStages = [
  { id: "overview", label: "Mission", title: "Mission", detail: "Brief the platform and launch a deployment mission." },
  { id: "intake", label: "Source", title: "Source", detail: "Connect the repository, files, and AWS context so the system can understand the workload." },
  { id: "review", label: "Plan", title: "Plan", detail: "Inspect the validated AWS architecture, cost, trust posture, and rollout path." },
  { id: "deploy", label: "Deploy", title: "Deploy", detail: "Run a controlled launch sequence with preflight checks, logs, and remediations." },
  { id: "operate", label: "Operate", title: "Operate", detail: "Watch health, recovery actions, recommendations, and cost drift after launch." },
] as const;

const focusPlaceholders: Record<string, string> = {
  goal: "Example: I built an online store where users browse products and pay online.",
  traffic: "Example: Around 20,000 users per month with big spikes during promotions.",
  data: "Example: User accounts, orders, and payment details.",
  regions: "Example: Australia, Europe, and the US.",
  repo: "Example: https://github.com/org/repo or D:\\projects\\my-app",
  extra: "Example: Keep costs low at first, but make scaling easy later.",
  plan: "Ask to change the plan, explain a concern, or ask what happens next.",
};

const conversationStorageKey = "autocloud.conversationId";
const helperConversationStorageKeys = {
  aws: "autocloud.helperConversationId.aws",
  deploy: "autocloud.helperConversationId.deploy",
} as const;
const legacyAutoHelperPrompts = new Set([
  "Explain what this AWS check result means and what I should do next.",
  "Walk me through the AWS setup step by step using the latest account context.",
  "Explain what happened when creating the AWS role and what I should do next.",
]);
type StageId = (typeof workflowStages)[number]["id"];
type HelperScope = keyof typeof helperConversationStorageKeys;
type DeployTone = "live" | "reasoning" | "success" | "warning" | "danger" | "idle";
type DeployLogFilter = "all" | "errors" | "warnings" | "terraform";
type OperatorTaskAction = "open-chat" | "create-plan" | "check-aws" | "open-aws-help" | "preview-deploy" | "approve-deploy" | "open-evidence" | "open-deploy";
type OperatorTask = {
  scope: "source" | "aws" | "plan" | "deploy";
  stateLabel: string;
  tone: DeployTone;
  title: string;
  detail: string;
  steps: string[];
  primaryAction?: { label: string; action: OperatorTaskAction };
  secondaryAction?: { label: string; action: OperatorTaskAction };
};

const stageVisuals: Record<StageId, { code: string; status: string }> = {
  overview: { code: "MS", status: "Briefing" },
  intake: { code: "SR", status: "Analyzing" },
  review: { code: "PL", status: "Reviewing" },
  deploy: { code: "DP", status: "Launching" },
  operate: { code: "OP", status: "Watching" },
};

declare global {
  interface Window {
    google?: {
      accounts?: {
        id?: {
          initialize: (config: Record<string, unknown>) => void;
          renderButton: (element: HTMLElement, options: Record<string, unknown>) => void;
        };
      };
    };
  }
}

function loadGoogleIdentityScript(): Promise<void> {
  return new Promise((resolve, reject) => {
    if (window.google?.accounts?.id) {
      resolve();
      return;
    }
    const existing = document.querySelector<HTMLScriptElement>('script[data-google-identity="true"]');
    if (existing) {
      existing.addEventListener("load", () => resolve(), { once: true });
      existing.addEventListener("error", () => reject(new Error("Failed to load Google Identity Services.")), { once: true });
      return;
    }
    const script = document.createElement("script");
    script.src = "https://accounts.google.com/gsi/client";
    script.async = true;
    script.defer = true;
    script.dataset.googleIdentity = "true";
    script.onload = () => resolve();
    script.onerror = () => reject(new Error("Failed to load Google Identity Services."));
    document.head.appendChild(script);
  });
}

function formatCurrency(value: number): string {
  return new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 }).format(value);
}
function formatPercent(value: number): string { return `${Math.round(value * 100)}%`; }
function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 102.4) / 10} KB`;
  return `${Math.round(bytes / 104857.6) / 10} MB`;
}
function labelize(value: string): string { return value.replace(/^aws_/, "").replace(/[_-]+/g, " ").replace(/\b\w/g, (segment) => segment.toUpperCase()); }
function statusLabel(status?: string): string {
  switch (status) {
    case "queued": return "Queued";
    case "running": return "Working";
    case "completed": return "Ready";
    case "failed": return "Needs attention";
    case "collecting": return "Learning";
    case "ready_for_plan": return "Ready for plan";
    case "planning": return "Planning";
    case "plan_ready": return "Plan ready";
    default: return "Waiting";
  }
}
function friendlyServiceName(value?: string): string {
  const dictionary: Record<string, string> = {
    aws_s3_static_site: "Amazon S3 static site",
    aws_ecs_fargate: "AWS Fargate containers",
    aws_lambda: "AWS Lambda",
    aws_api_gateway: "Amazon API Gateway",
    aws_rds_postgresql: "Amazon RDS for PostgreSQL",
    aws_aurora_postgresql: "Amazon Aurora PostgreSQL",
    aws_elasticache_redis: "Amazon ElastiCache Redis",
    aws_route53: "Amazon Route 53",
    aws_cloudfront: "Amazon CloudFront",
    aws_alb: "Application Load Balancer",
    aws_global_accelerator: "AWS Global Accelerator",
    none: "No managed database",
  };
  return dictionary[value ?? ""] ?? labelize(value ?? "unknown");
}
function friendlyNetworkLabel(value?: string): string {
  const dictionary: Record<string, string> = {
    "edge-static-site": "A simple edge-first static delivery setup",
    "regional-serverless-edge": "A regional serverless setup with edge delivery",
    "multi-region-active-passive": "One main region with a secondary standby region",
    "multi-az-private-subnet": "A private setup spread across multiple availability zones",
  };
  return dictionary[value ?? ""] ?? labelize(value ?? "network plan");
}
function extractRepoUrl(text: string): string | null { const match = text.match(/https?:\/\/github\.com\/[^\s)]+/i); return match ? match[0] : null; }
function extractLocalPath(text: string): string | null { const match = text.match(/[a-zA-Z]:\\[^\n]+/); return match ? match[0].trim() : null; }
function storeConversationId(id: string | null): void { if (id) localStorage.setItem(conversationStorageKey, id); else localStorage.removeItem(conversationStorageKey); }
function loadStoredConversationId(): string { return localStorage.getItem(conversationStorageKey) ?? ""; }
function storeHelperConversationId(scope: HelperScope, id: string | null): void { const key = helperConversationStorageKeys[scope]; if (id) localStorage.setItem(key, id); else localStorage.removeItem(key); }
function loadStoredHelperConversationId(scope: HelperScope): string { return localStorage.getItem(helperConversationStorageKeys[scope]) ?? ""; }
function deriveRoleName(roleArn: string): string { const parts = roleArn.trim().split("/"); return parts[parts.length - 1] || "ReadOnlyAutocloud"; }
function deriveAccountId(roleArn: string): string | undefined { return roleArn.match(/^arn:aws:iam::(\d{12}):role\//)?.[1]; }
function stagePromptSuggestions(stage: StageId): string[] {
  switch (stage) {
    case "overview": return ["Help me get started", "What do you need from me first?"];
    case "intake": return ["I want to deploy my app to AWS", "Help me share my repo", "Ask me the next question"];
    case "review": return ["Explain this plan simply", "Make the plan cheaper", "Tighten the security"];
    case "deploy": return ["Help me connect AWS", "Preview the deployment steps", "What could go wrong during deployment?"];
    case "operate": return ["How will the app be monitored?", "Explain auto-recovery", "What should I watch after launch?"];
    default: return [];
  }
}

function buildRepoDigest(context: RepoContext | null): string {
  if (!context) return "No project inspection yet.";
  const parts: string[] = [];
  if (context.analysisSummary) parts.push(context.analysisSummary);
  if (context.frameworks.length) parts.push(`Frameworks: ${context.frameworks.slice(0, 6).join(", ")}.`);
  if (context.dependencies.length) parts.push(`Libraries: ${context.dependencies.slice(0, 8).join(", ")}.`);
  if (context.entrypoints.length) parts.push(`Key files: ${context.entrypoints.slice(0, 6).join(", ")}.`);
  parts.push(`Analysis depth: ${context.analysisDepth}.`);
  return parts.join(" ");
}

function decisionDomainLabel(domain: string): string {
  switch (domain) {
    case "compute": return "Runtime choice";
    case "data": return "Data layer";
    case "network": return "Network path";
    default: return labelize(domain);
  }
}

function decisionSelectionLabel(domain: string, selected: string): string {
  if (domain === "network") return friendlyNetworkLabel(selected);
  return friendlyServiceName(selected);
}

function criterionLabel(value: string): string {
  const dictionary: Record<string, string> = {
    elasticity: "Auto-scaling fit",
    operational_simplicity: "Operational simplicity",
    latency: "Latency fit",
    cost_efficiency: "Cost efficiency",
    budget_fit: "Budget fit",
    portability: "Portability",
    compliance: "Compliance fit",
    fit: "Workload fit",
    transactional_fit: "Transaction fit",
    scale: "Scale fit",
    availability: "Availability",
    complexity: "Implementation simplicity",
  };
  return dictionary[value] ?? labelize(value);
}

function topCriteria(criteriaWeights: Record<string, number>): Array<[string, number]> {
  return Object.entries(criteriaWeights)
    .sort((left, right) => right[1] - left[1])
    .slice(0, 3);
}

function buildDecisionTrace(plan: ArchitecturePlanPack): Array<{ title: string; detail: string }> {
  const trace: Array<{ title: string; detail: string }> = [];
  if (plan.repoContext) {
    trace.push({
      title: "Studied the project",
      detail: plan.repoContext.analysisSummary || buildRepoDigest(plan.repoContext),
    });
  }
  trace.push({
    title: "Understood the workload",
    detail: plan.requirementAnalysis.summary,
  });
  plan.decisionRecords.forEach((record) => {
    trace.push({
      title: `Chose the ${decisionDomainLabel(record.domain).toLowerCase()}`,
      detail: record.evidence[0] || record.rationale,
    });
  });
  trace.push({
    title: "Checked guardrails",
    detail: plan.governanceReport.summary,
  });
  return trace;
}

function buildPlanningChecklist(): Array<{ title: string; detail: string }> {
  return [
    { title: "Reading the app", detail: "Inspecting the repo, manifests, runtime, and key files." },
    { title: "Understanding requirements", detail: "Pulling out budget, data, traffic, regions, and compliance needs." },
    { title: "Applying AWS rules", detail: "Using AWS Well-Architected priorities and decision guardrails to remove invalid options." },
    { title: "Scoring the remaining paths", detail: "Ranking the valid AWS choices and drafting the cheapest safe plan that still fits the workload." },
  ];
}

const planningPhaseDefinitions = [
  { id: "inspect-repo", title: "Studying the app", detail: "Reading the repo, runtime, and important files." },
  { id: "load-aws-context", title: "Checking AWS context", detail: "Looking at the connected AWS account and inventory." },
  { id: "requirement-intelligence", title: "Understanding requirements", detail: "Turning your chat and project into deployment needs." },
  { id: "retrieve-knowledge", title: "Loading AWS guidance", detail: "Pulling in grounded AWS and platform references." },
  { id: "draft-plan", title: "Drafting a plan", detail: "Letting the assistant sketch an internal AWS approach." },
  { id: "grounded-validation", title: "Validating the plan", detail: "Applying Well-Architected rules, hard constraints, and ranked comparisons." },
  { id: "finalize-plan", title: "Finalizing the answer", detail: "Turning the validated AWS plan into a simple explanation." },
  { id: "package-artifacts", title: "Preparing the bundle", detail: "Packaging the plan, Terraform draft, and review details." },
] as const;

type PlanningPhaseState = "completed" | "active" | "pending";

function budgetSummary(plan: ArchitecturePlanPack | null): string {
  const requirements = plan?.normalizedRequirements;
  if (!requirements?.monthlyBudget || !requirements.budgetCurrency) return "";
  return `${requirements.budgetCurrency} ${requirements.monthlyBudget}`;
}

function repoPhaseHint(context: RepoContext | null): string {
  if (!context) return "the project structure and key files";
  const frameworks = context.frameworks.slice(0, 3).join(", ");
  if (frameworks) return `${frameworks} project files and packaging details`;
  return `${context.runtimeFamily} project files and packaging details`;
}

function buildPhaseDetail(
  phaseId: string,
  context: {
    plan: ArchitecturePlanPack | null;
    repoContext: RepoContext | null;
    awsContext: AwsReadOnlyContext | null;
    workloadName: string;
    latestEvent?: ProgressEvent;
  },
): string {
  const { plan, repoContext, awsContext, workloadName, latestEvent } = context;
  const requirements = plan?.normalizedRequirements;
  const budget = budgetSummary(plan);
  switch (phaseId) {
    case "inspect-repo":
      return `Reading ${repoPhaseHint(repoContext)} for ${workloadName || "your app"}.`;
    case "load-aws-context":
      return awsContext?.accountId
        ? `Looking at AWS account ${awsContext.accountId} across ${awsContext.regions.join(", ")}.`
        : "Looking at the connected AWS account, regions, and current inventory.";
    case "requirement-intelligence":
      if (requirements) {
        const parts = [
          requirements.requiresPersistentData ? "persistent data needs" : "a stateless app shape",
          `${requirements.expectedRps} expected RPS`,
          requirements.regions.length > 1 ? `a ${requirements.regions.length}-region target` : `a ${requirements.regions[0]} target`,
        ];
        if (budget) parts.push(`a ${budget} monthly budget`);
        return `Turning your request into deployment constraints: ${parts.join(", ")}.`;
      }
      return latestEvent?.message ?? "Turning your chat and project into deployment constraints.";
    case "retrieve-knowledge":
      if (requirements?.compliances.length) {
        return `Loading AWS guidance and guardrails for ${requirements.compliances.join(", ")} plus the workload profile.`;
      }
      return "Loading AWS guidance for the app runtime, data, security, and cost profile.";
    case "draft-plan":
      if (requirements && !requirements.requiresPersistentData && budget) {
        return `Drafting a low-cost AWS path that stays within the ${budget} target and avoids a managed datastore.`;
      }
      if (requirements?.deploymentStyle === "static_site") {
        return "Drafting a simple static-edge plan before grounded validation checks it.";
      }
      return "Drafting an internal AWS plan from your app shape, traffic, and hosting goals.";
    case "grounded-validation":
      if (plan) {
        return `Checking ${friendlyServiceName(plan.blueprint.computeService)}, ${friendlyServiceName(plan.blueprint.databaseService)}, and ${friendlyNetworkLabel(plan.blueprint.networkProfile).toLowerCase()} against AWS guardrails.`;
      }
      return "Applying Well-Architected priorities, hard constraints, and ranked AWS comparisons.";
    case "finalize-plan":
      if (plan) {
        return `Turning the validated ${friendlyServiceName(plan.blueprint.computeService)} plan into a plain-language review.`;
      }
      return "Turning the validated AWS plan into a simple explanation you can review.";
    case "package-artifacts":
      return "Preparing the Terraform bundle, plan summary, and review details.";
    default:
      return latestEvent?.message ?? "Working through the current planning step.";
  }
}

function helperContextDetail(
  scope: "aws" | "deploy",
  context: {
    awsContext: AwsReadOnlyContext | null;
    awsProvisioningResult: AwsProvisioningResult | null;
    awsOnboardingPlan: AwsOnboardingPlan | null;
    deploymentRun: DeploymentRun | null;
    deploymentRemediation: { title: string; detail: string; steps: string[] } | null;
    plan: ArchitecturePlanPack | null;
  },
): string {
  if (scope === "aws") {
    if (context.awsProvisioningResult?.status === "validated") return "The assistant is ready to help with IAM roles, trust policies, and AWS account connection questions.";
    if (context.awsOnboardingPlan) return "The assistant can explain the generated trust policy, permissions, and setup commands step by step.";
    return "The assistant can help connect AWS, explain IAM permissions, and troubleshoot setup errors.";
  }
  if (context.deploymentRemediation) return `The assistant can help resolve this AWS launch blocker: ${context.deploymentRemediation.title}.`;
  if (context.deploymentRun) return "The assistant can help with Terraform, IAM, AWS permissions, and deployment-environment blockers during launch.";
  if (context.awsProvisioningResult || context.awsContext) return "The assistant can help validate AWS roles, Terraform readiness, and account access before launch.";
  return "The assistant can help with Terraform, IAM, AWS role setup, account access, and AWS deployment blockers.";
}

function buildPlanningPhases(events: ProgressEvent[], latestStatus: string, busyAction: string | null): Array<{ id: string; title: string; detail: string; state: PlanningPhaseState }> {
  const phases = planningPhaseDefinitions.map((phase) => ({ ...phase, state: "pending" as PlanningPhaseState }));
  const stepIndex = new Map<string, number>(phases.map((phase, index) => [phase.id, index]));
  let activeIndex = busyAction === "session" ? 0 : -1;
  for (const event of events) {
    const index = stepIndex.get(event.step);
    if (index === undefined) continue;
    if (event.status === "completed") {
      phases[index].state = "completed";
      if (activeIndex <= index) activeIndex = index + 1;
    } else if (event.status === "running") {
      phases[index].state = "active";
      activeIndex = index;
    } else if (event.status === "failed") {
      phases[index].state = "active";
      activeIndex = index;
    }
  }
  if (latestStatus === "completed") {
    return phases.map((phase) => ({ ...phase, state: "completed" as PlanningPhaseState }));
  }
  if (activeIndex >= 0) {
    return phases.map((phase, index) => ({ ...phase, state: phase.state === "completed" ? "completed" : index === activeIndex ? "active" : index < activeIndex ? "completed" : "pending" }));
  }
  return phases;
}


function getFriendlyDeploymentSummary(run: DeploymentRun | null): string | null {
  if (!run) return null;
  const diagnostic = [run.summary, ...run.logs].join(" ").toLowerCase();
  if (run.status === "awaiting-approval") {
    if (diagnostic.includes("no approval token") || diagnostic.includes("approve the deployment from the platform workspace")) {
      return "Terraform plan is ready. Waiting for your approval before AWS changes continue.";
    }
  }
  if (run.status === "awaiting-input" || run.status === "blocked") {
    if (diagnostic.includes("cloud mutation is disabled") || diagnostic.includes("platform-controlled aws writes are still disabled")) {
      return "Terraform plan is paused because platform-controlled AWS writes are still disabled.";
    }
    if (diagnostic.includes("terraform cli") || diagnostic.includes("not found on path")) {
      return "The deployment is paused because Terraform CLI is missing on the execution host.";
    }
    if (diagnostic.includes("workspace is missing") || diagnostic.includes("fresh preview")) {
      return "The deployment is paused because the prepared workspace is missing and needs a fresh preview.";
    }
    if (diagnostic.includes("apply failed")) {
      return "Terraform apply paused after an error. Review the evidence, fix the issue, and then retry the deployment.";
    }
    if (diagnostic.includes("validate failed")) {
      return "Terraform validation paused the deployment. Fix the validation issue, then preview again.";
    }
    if (diagnostic.includes("plan failed")) {
      return "Terraform plan paused the deployment. Fix the planning issue, then preview again.";
    }
  }
  return run.summary;
}

function deploymentStatusMeta(status?: string): { label: string; tone: DeployTone } {
  switch (status) {
    case "running": return { label: "Running", tone: "live" };
    case "completed": return { label: "Complete", tone: "success" };
    case "failed": return { label: "Failed", tone: "danger" };
    case "blocked": return { label: "Needs input", tone: "warning" };
    case "awaiting-input": return { label: "Needs input", tone: "warning" };
    case "awaiting-approval": return { label: "Needs approval", tone: "warning" };
    case "queued": return { label: "Queued", tone: "reasoning" };
    default: return { label: "Waiting", tone: "idle" };
  }
}
function deploymentStepIcon(name: string): string {
  const value = name.toLowerCase();
  if (value.includes("preflight")) return "PF";
  if (value.includes("credential") || value.includes("iam") || value.includes("role")) return "ID";
  if (value.includes("terraform")) return "TF";
  if (value.includes("apply") || value.includes("deploy") || value.includes("provision")) return "AP";
  if (value.includes("health") || value.includes("verify")) return "HC";
  if (value.includes("endpoint") || value.includes("dns") || value.includes("route")) return "EP";
  if (value.includes("observ") || value.includes("telemetry") || value.includes("monitor")) return "OB";
  if (value.includes("rollback")) return "RB";
  return "ST";
}
function summarizeStepDetail(detail: string): string {
  const firstSentence = detail.split(/(?<=[.!?])\s+/)[0] ?? detail;
  return firstSentence.length > 118 ? `${firstSentence.slice(0, 115).trimEnd()}...` : firstSentence;
}
function formatRunTimestamp(value?: string): string {
  if (!value) return "Not yet";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "Not yet";
  return new Intl.DateTimeFormat("en-AU", { day: "2-digit", month: "short", hour: "numeric", minute: "2-digit" }).format(parsed);
}
function formatStepTiming(step: { startedAt?: string; completedAt?: string }): string {
  if (step.startedAt && step.completedAt) {
    const durationMs = new Date(step.completedAt).getTime() - new Date(step.startedAt).getTime();
    if (Number.isFinite(durationMs) && durationMs >= 0) {
      const seconds = Math.round(durationMs / 1000);
      if (seconds < 60) return `${seconds}s`;
      const minutes = Math.round(seconds / 60);
      return `${minutes}m`;
    }
  }
  if (step.completedAt) return `Finished ${formatRunTimestamp(step.completedAt)}`;
  if (step.startedAt) return `Started ${formatRunTimestamp(step.startedAt)}`;
  return "Waiting";
}
function classifyLogLine(line: string): "error" | "warning" | "terraform" | "info" {
  const value = line.toLowerCase();
  if (/(error|failed|exception|denied|blocked)/.test(value)) return "error";
  if (/(warn|waiting for approval|attention|review)/.test(value)) return "warning";
  if (/(terraform|provider|plan|apply|init|workspace|module)/.test(value)) return "terraform";
  return "info";
}
function filterDeploymentLogs(logs: string[], filter: DeployLogFilter): string[] {
  if (filter === "errors") return logs.filter((line) => classifyLogLine(line) === "error");
  if (filter === "warnings") return logs.filter((line) => classifyLogLine(line) === "warning");
  if (filter === "terraform") return logs.filter((line) => classifyLogLine(line) === "terraform");
  return logs;
}
function buildDeployReasoningFeed(context: {
  approvalGate: boolean;
  awsContext: AwsReadOnlyContext | null;
  latestDeployment: DeploymentRun | null;
  busyAction: string | null;
  canApplyDeployment: boolean;
  activePlan: ArchitecturePlanPack | null;
}): Array<{ icon: string; title: string; detail: string; state: "active" | "completed" | "pending" | "blocked" }> {
  const awsState = context.awsContext?.status ?? "";
  const awsStepState = context.busyAction === "aws" || context.busyAction === "aws-setup" || context.busyAction === "aws-provision"
    ? "active"
    : awsState === "error"
      ? "blocked"
      : awsState
        ? (context.canApplyDeployment ? "completed" : "pending")
        : "pending";
  const prerequisitesState = context.busyAction === "deploy-plan"
    ? "active"
    : context.latestDeployment?.status === "failed" || context.latestDeployment?.status === "blocked" || context.latestDeployment?.status === "awaiting-input"
      ? "blocked"
      : context.latestDeployment
        ? "completed"
        : "pending";
  const terraformState = context.busyAction === "deploy-plan" || context.busyAction === "deploy-apply"
    ? "active"
    : context.latestDeployment?.steps.some((step) => step.name.toLowerCase().includes("terraform") && step.status === "failed")
      ? "blocked"
      : context.latestDeployment?.steps.some((step) => step.name.toLowerCase().includes("terraform") && ["completed", "running"].includes(step.status))
        ? "completed"
        : "pending";
  const approvalState = context.approvalGate
    ? "active"
    : context.latestDeployment?.status === "completed"
      ? "completed"
      : context.latestDeployment?.status === "failed" || context.latestDeployment?.status === "blocked" || context.latestDeployment?.status === "awaiting-input"
        ? "blocked"
        : "pending";
  return [
    {
      icon: "AWS",
      title: "Validating AWS role",
      detail: context.awsContext ? `AWS context is ${context.awsContext.status}.` : "No AWS context has been checked yet.",
      state: awsStepState,
    },
    {
      icon: "CHK",
      title: "Checking deployment prerequisites",
      detail: context.canApplyDeployment ? "The workspace has the minimum AWS and write controls required for launch." : "The platform is still checking local and AWS prerequisites before launch.",
      state: prerequisitesState,
    },
    {
      icon: "TF",
      title: "Preparing Terraform apply path",
      detail: context.activePlan ? `The validated ${friendlyServiceName(context.activePlan.blueprint.computeService)} path is prepared for Terraform.` : "Terraform preparation will start after the plan is validated.",
      state: terraformState,
    },
    {
      icon: "APR",
      title: "Waiting for approval",
      detail: context.approvalGate ? "The apply step is paused until you explicitly approve it." : "The approval gate appears as soon as the workspace has a launchable plan.",
      state: approvalState,
    },
  ];
}

function getDeploymentRemediation(run: DeploymentRun | null, cloudMutationEnabled: boolean): { title: string; detail: string; steps: string[] } | null {
  if (!run) return null;
  const diagnostic = [run.summary, ...run.logs].join(" ").toLowerCase();
  if (diagnostic.includes("terraform cli") || diagnostic.includes("terraform cli not found") || diagnostic.includes("not found on path")) {
    return {
      title: "Terraform is missing on this machine",
      detail: "The platform prepared the deployment bundle, then paused because Terraform is not installed on the computer running the platform.",
      steps: [
        "Install Terraform CLI. On Windows, the fastest path is: winget install Hashicorp.Terraform",
        "Restart the terminal or desktop app so Terraform is added to PATH.",
        "Run terraform version to confirm the install worked.",
        "Return here and click Preview deployment again.",
      ],
    };
  }
  if ((run.status === "awaiting-approval" || run.status === "awaiting-input") && !cloudMutationEnabled) {
    return {
      title: "Real AWS writes are still turned off",
      detail: "The platform can preview the deployment, but it cannot apply changes while cloud mutation is disabled.",
      steps: [
        "Set ALLOW_CLOUD_MUTATION=true in the platform .env file.",
        "Restart the backend after changing that setting.",
        "Reconnect AWS if needed, then retry the deployment.",
      ],
    };
  }
  if (diagnostic.includes("workspace is missing") || diagnostic.includes("fresh preview")) {
    return {
      title: "The prepared deployment workspace is missing",
      detail: "The platform cannot resume the apply step until it rebuilds the execution workspace.",
      steps: [
        "Click Retry preview workspace to rebuild the Terraform execution workspace.",
        "Open the approval gate again after the preview completes.",
        "Approve the deployment once the fresh workspace is ready.",
      ],
    };
  }
  if (diagnostic.includes("terraform apply failed") || diagnostic.includes("apply failed")) {
    return {
      title: "Terraform apply needs a fix before it can continue",
      detail: "AWS changes were attempted, but Terraform reported an error. The deployment is paused until you review the evidence and fix the underlying issue.",
      steps: [
        "Open execution evidence to inspect the exact Terraform error and affected resource.",
        "Fix the AWS or Terraform issue the logs call out.",
        "Run Retry preview workspace or Deploy to AWS again after the fix.",
      ],
    };
  }
  if (diagnostic.includes("terraform validate failed") || diagnostic.includes("validation failed")) {
    return {
      title: "Terraform validation needs attention",
      detail: "The deployment was paused because the generated Terraform did not validate cleanly.",
      steps: [
        "Open execution evidence and read the terraform validate output.",
        "Adjust the deployment inputs or Terraform configuration causing the validation error.",
        "Preview the deployment again after the fix.",
      ],
    };
  }
  if (diagnostic.includes("terraform plan failed") || diagnostic.includes("plan failed")) {
    return {
      title: "Terraform planning needs attention",
      detail: "The deployment was paused because terraform plan could not complete with the current configuration.",
      steps: [
        "Open execution evidence and inspect the planning error.",
        "Fix the missing provider setting, variable, or AWS prerequisite the logs mention.",
        "Preview the deployment again after the fix.",
      ],
    };
  }
  return null;
}

function buildSourceInspectionSteps(context: { repoUrl: string; localPath: string; repoBranch: string; attachedFileCount: number; workloadName: string }): Array<{ title: string; detail: string }> {
  const targetLabel = context.localPath.trim()
    ? `the local project at ${context.localPath.trim()}`
    : context.repoUrl.trim()
      ? `the repository on ${context.repoBranch || "main"}`
      : "the connected source";
  const fileSuffix = context.attachedFileCount
    ? ` and comparing ${context.attachedFileCount} supporting file${context.attachedFileCount === 1 ? "" : "s"}`
    : "";
  return [
    {
      title: "Opening the source",
      detail: context.localPath.trim()
        ? `Checking that ${targetLabel} can be read from this machine.`
        : `Checking that ${targetLabel} can be reached and copied safely for inspection.`,
    },
    {
      title: "Reading project files",
      detail: `Looking through manifests, entrypoints, and key source files for ${context.workloadName || "the app"}${fileSuffix}.`,
    },
    {
      title: "Detecting the stack",
      detail: "Identifying the framework, runtime, dependencies, and build path that shape the AWS deployment.",
    },
    {
      title: "Preparing the deployment context",
      detail: "Summarizing what the platform learned so it can ask the right next question or draft the AWS plan.",
    },
  ];
}

function getAwsProvisioningGuidance(result: AwsProvisioningResult | null, onboarding: AwsOnboardingPlan | null, cloudMutationEnabled: boolean): { title: string; detail: string; steps: string[] } | null {
  if (result?.status === "mutation-disabled") {
    return {
      title: "The platform knows the role to create, but writes are disabled",
      detail: "Automatic IAM role creation is blocked because cloud mutation is turned off in the platform settings.",
      steps: [
        "Set ALLOW_CLOUD_MUTATION=true in the platform .env file.",
        "Restart the backend after changing the setting.",
        onboarding?.cliCommands[0] ?? "If you prefer not to enable platform writes yet, use the generated AWS setup commands manually.",
      ],
    };
  }
  if (!result && onboarding) {
    return {
      title: "AWS setup is ready",
      detail: "The platform already prepared the trust policy, permissions policy, and console steps you need.",
      steps: onboarding.consoleSteps.slice(0, 4),
    };
  }
  if (result?.warnings.length) {
    return {
      title: "AWS role automation needs one more step",
      detail: result.warnings[0],
      steps: result.cliCommands.slice(0, 3),
    };
  }
  if (!cloudMutationEnabled) {
    return {
      title: "Platform-side AWS automation is currently in safe mode",
      detail: "The platform can guide the setup, but it cannot create IAM roles directly until cloud mutation is enabled.",
      steps: [
        "Use Check AWS connection to validate read-only access first.",
        "Use Show AWS setup help to review the trust policy and CLI commands.",
        "Enable platform writes later only when you are ready for automatic IAM changes.",
      ],
    };
  }
  return null;
}

function getAwsFailedChecks(awsContext: AwsReadOnlyContext | null): string[] {
  return awsContext?.notes?.filter((note) => note.includes(" failed:")).map((note) => note.split(" failed:", 1)[0].trim()) ?? [];
}

function getActionableAwsReadinessNotes(awsContext: AwsReadOnlyContext | null): string[] {
  return (awsContext?.notes ?? []).filter((note) => {
    const lowered = note.toLowerCase();
    if (lowered.startsWith("base credentials were sourced")) return false;
    if (lowered === "read-only aws context created successfully.") return false;
    return lowered.includes("failed:")
      || lowered.includes("partial visibility")
      || lowered.includes("denied")
      || lowered.includes("validationexception")
      || lowered.includes("accessdenied")
      || lowered.includes("not enabled")
      || lowered.includes("enable cost explorer");
  });
}

function getAwsAutoDiagnosis(
  awsContext: AwsReadOnlyContext | null,
  awsProvisioningResult: AwsProvisioningResult | null,
  awsOnboardingPlan: AwsOnboardingPlan | null,
  frontendError: string | null,
  browserDiagnostics: string[],
  baseProfileName: string,
): { title: string; detail: string; steps: string[]; commands?: string[]; notes?: string[] } | null {
  const awsNotes = awsContext?.notes ?? [];
  const provisioningNotes = awsProvisioningResult?.notes ?? [];
  const provisioningWarnings = awsProvisioningResult?.warnings ?? [];
  const latestBrowserDiagnostic = browserDiagnostics[0] ?? "";
  const combinedText = [frontendError ?? "", latestBrowserDiagnostic, ...awsNotes.slice(0, 2), ...provisioningWarnings.slice(0, 2), ...provisioningNotes.slice(0, 2)].join(" ").toLowerCase();
  const failedChecks = getAwsFailedChecks(awsContext);

  if (combinedText.includes("invalidclienttokenid") || combinedText.includes("security token included in the request is invalid")) {
    return {
      title: "The backend AWS credentials are invalid",
      detail: `The platform is failing before it reaches the role assumption step because the base AWS profile ${baseProfileName} is not authenticating cleanly.`,
      steps: [
        `In the same terminal that runs the backend, test aws sts get-caller-identity --profile ${baseProfileName}.`,
        "If that fails, refresh the local AWS access key or re-run aws configure for the profile.",
        "Clear any stale AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, and AWS_SESSION_TOKEN environment variables in that terminal.",
        "Restart the backend and run Check AWS connection again.",
      ],
      commands: [
        "Remove-Item Env:AWS_ACCESS_KEY_ID -ErrorAction SilentlyContinue",
        "Remove-Item Env:AWS_SECRET_ACCESS_KEY -ErrorAction SilentlyContinue",
        "Remove-Item Env:AWS_SESSION_TOKEN -ErrorAction SilentlyContinue",
        `aws sts get-caller-identity --profile ${baseProfileName}`,
      ],
      notes: awsNotes.slice(0, 2),
    };
  }

  if (combinedText.includes("/assistant/conversations/") && combinedText.includes("404")) {
    return {
      title: "The browser is using a stale assistant thread",
      detail: "The AWS check never reached AWS because the frontend tried to use an old assistant conversation that the backend no longer has in memory.",
      steps: [
        "Refresh the page to create a fresh assistant thread.",
        "If it still happens, clear the stored helper and assistant conversation ids from localStorage.",
        "Then run Check AWS connection again.",
      ],
      commands: [
        'localStorage.removeItem("autocloud.conversationId")',
        'localStorage.removeItem("autocloud.helperConversationId.aws")',
        'localStorage.removeItem("autocloud.helperConversationId.deploy")',
      ],
      notes: latestBrowserDiagnostic ? [latestBrowserDiagnostic] : undefined,
    };
  }

  if (awsContext?.status === "connected-partial") {
    return {
      title: "AWS is partly connected",
      detail: failedChecks.length ? `The role assumption worked, but these checks still need permission: ${failedChecks.slice(0, 4).join(", ")}.` : "The role assumption worked, but one or more AWS read-only checks are still missing permission.",
      steps: [
        `Update ${awsOnboardingPlan?.roleName ?? "ReadOnlyAutocloud"} with the missing read-only actions shown in the notes.`,
        "If Cost Explorer is one of the blocked checks, enable Cost Explorer in AWS Billing as well.",
        "Save the IAM changes and run Check AWS connection again.",
      ],
      notes: awsNotes.slice(0, 3),
    };
  }

  if (awsProvisioningResult?.status === "profile-unavailable") {
    return {
      title: "The platform cannot use the base AWS profile yet",
      detail: `Automatic role setup is blocked because the backend cannot initialize the AWS profile ${baseProfileName}.`,
      steps: [
        `Run aws sts get-caller-identity --profile ${baseProfileName} in the backend terminal.`,
        "If that fails, fix the local AWS profile first, then restart the backend.",
        "When the profile works again, click Create AWS role for me or Check AWS connection one more time.",
      ],
      commands: [`aws sts get-caller-identity --profile ${baseProfileName}`],
      notes: [...provisioningWarnings.slice(0, 1), ...provisioningNotes.slice(0, 2)],
    };
  }

  if (awsContext?.status === "error") {
    return {
      title: "AWS returned an error",
      detail: awsNotes[1] ?? awsNotes[0] ?? "The AWS check failed before the account could be validated.",
      steps: [
        "Read the exact AWS error in the notes below.",
        "Fix the base profile, trust policy, or missing permission that the error mentions.",
        "Run Check AWS connection again after the fix.",
      ],
      notes: awsNotes.slice(0, 3),
    };
  }

  if (frontendError || latestBrowserDiagnostic) {
    return {
      title: "The browser saw a local app error",
      detail: frontendError ?? latestBrowserDiagnostic,
      steps: [
        "Check whether the backend is still running on http://127.0.0.1:8000.",
        "Refresh the page after the backend is healthy.",
        "Retry the AWS action once the local app errors stop.",
      ],
      notes: [frontendError, latestBrowserDiagnostic].filter((value): value is string => Boolean(value)),
    };
  }

  return null;
}

function buildHelperMessages(conversation: AssistantConversation | null): AssistantMessage[] {
  if (!conversation) return [];
  const hiddenTitles = new Set(["AutoCloud assistant", "Tell me about the app"]);
  return conversation.messages.filter((message) => {
    if (hiddenTitles.has(message.title)) return false;
    return !(message.role === "user" && /^\[auto\]/i.test(parseInlineHelperUserQuestion(message.body)));
  });
}

function filterAgentRailMessages(messages: AssistantMessage[]): AssistantMessage[] {
  const hiddenAssistantTitles = new Set(["AWS connection checked", "AWS setup guide ready", "AWS role provisioning", "Let's fix the setup"]);
  return messages.filter((message) => {
    if (message.role === "user") return !/^(aws helper|aws setup helper|aws launch helper|deployment helper):/i.test(message.body.trim());
    return !hiddenAssistantTitles.has(message.title);
  });
}

function parseInlineHelperUserQuestion(body: string): string {
  const questionMatch = body.match(new RegExp("User question:\\s*([^\\n]+)", "i"));
  if (questionMatch?.[1]?.trim()) return questionMatch[1].trim();
  return body.trim();
}

function helperConversationNeedsReset(conversation: AssistantConversation): boolean {
  return conversation.messages.some((message) => message.role === "user" && legacyAutoHelperPrompts.has(parseInlineHelperUserQuestion(message.body)));
}

function renderInlineHelperMessage(scope: HelperScope, message: AssistantMessage): { title: string; body: string } {
  if (message.role === "user") {
    return {
      title: "You",
      body: parseInlineHelperUserQuestion(message.body),
    };
  }

  return { title: message.title, body: message.body };
}

function extractHelperReportedAwsStatus(body: string): string | null {
  const match = body.match(/Current AWS status:\s*([a-z-]+)/i);
  return match?.[1]?.trim().toLowerCase() ?? null;
}

function isStaleAwsHelperMessage(message: AssistantMessage, currentStatus: string | null, hasAutoDiagnosis: boolean): boolean {
  if (message.role !== "assistant") return false;
  if (hasAutoDiagnosis && message.title === "AWS setup guidance") return true;
  const normalizedStatus = currentStatus?.toLowerCase() ?? null;
  const reportedStatus = extractHelperReportedAwsStatus(message.body);
  if (normalizedStatus && reportedStatus && reportedStatus !== normalizedStatus) return true;
  if (normalizedStatus === "connected-partial" && message.title === "AWS is not connected yet") return true;
  if (normalizedStatus === "connected" && ["AWS is not connected yet", "AWS needs one more permission fix", "AWS is partly connected"].includes(message.title)) return true;
  if (normalizedStatus === "error" && message.title === "AWS is connected") return true;
  return false;
}

function StepCard(props: { stage: (typeof workflowStages)[number]; index: number; state: "current" | "ready" | "pending"; active: boolean; onSelect: (id: StageId) => void }) {
  const stateLabel = props.state === "current" ? "Live" : props.state === "ready" ? "Ready" : "Pending";
  const visual = stageVisuals[props.stage.id];
  return (
    <button
      type="button"
      className={`rail-step ${props.state} ${props.active ? "active" : ""}`}
      onClick={() => props.onSelect(props.stage.id)}
    >
      <div className="rail-step__lead">
        <span className="rail-step__index">0{props.index + 1}</span>
        <span className="rail-step__glyph" aria-hidden="true">{visual.code}</span>
      </div>
      <div className="rail-step__copy">
        <span className="rail-step__eyebrow">{props.stage.title}</span>
        <strong>{props.stage.label}</strong>
        <small>{visual.status}</small>
      </div>
      <span className={`rail-step__state ${props.state}`}>{stateLabel}</span>
    </button>
  );
}
function Tile(props: { label: string; value: string; detail: string }) {
  return (
    <article className="command-signal-tile">
      <span className="card-kicker">{props.label}</span>
      <strong>{props.value}</strong>
      <p>{props.detail}</p>
    </article>
  );
}
function EmptyStage(props: { title: string; detail: string; actionLabel: string; onAction: () => void }) {
  return (
    <section className="assistant-stage-shell cmd-stage">
      <article className="panel command-empty-state">
        <span className="card-kicker">Awaiting signal</span>
        <h3>{props.title}</h3>
        <p>{props.detail}</p>
        <button type="button" className="button-accent" onClick={props.onAction}>{props.actionLabel}</button>
      </article>
    </section>
  );
}

export default function App() {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [systemProfile, setSystemProfile] = useState<SystemProfile | null>(null);
  const [evaluationCases, setEvaluationCases] = useState<EvaluationCase[]>([]);
  const [evaluationRun, setEvaluationRun] = useState<EvaluationRun | null>(null);
  const [workloadName, setWorkloadName] = useState("checkout-platform");
  const [repoUrl, setRepoUrl] = useState("");
  const [repoBranch, setRepoBranch] = useState("main");
  const [localPath, setLocalPath] = useState("");
  const [attachedFiles, setAttachedFiles] = useState<File[]>([]);
  const [awsHelperInput, setAwsHelperInput] = useState("");
  const [deployHelperInput, setDeployHelperInput] = useState("");
  const [assistantConversation, setAssistantConversation] = useState<AssistantConversation | null>(null);
  const [awsHelperConversation, setAwsHelperConversation] = useState<AssistantConversation | null>(null);
  const [deployHelperConversation, setDeployHelperConversation] = useState<AssistantConversation | null>(null);
  const [chatInput, setChatInput] = useState("");
  const [isRecording, setIsRecording] = useState(false);
  const [playingMessageId, setPlayingMessageId] = useState<string | null>(null);
  const [awsLabel, setAwsLabel] = useState("primary-aws-account");
  const [roleArn, setRoleArn] = useState("");
  const [externalId, setExternalId] = useState("");
  const [regions, setRegions] = useState("us-east-1,eu-central-1");
  const [repoContext, setRepoContext] = useState<RepoContext | null>(null);
  const [awsContext, setAwsContext] = useState<AwsReadOnlyContext | null>(null);
  const [awsOnboardingPlan, setAwsOnboardingPlan] = useState<AwsOnboardingPlan | null>(null);
  const [awsProvisioningResult, setAwsProvisioningResult] = useState<AwsProvisioningResult | null>(null);
  const [session, setSession] = useState<AdvisorySession | null>(null);
  const [planPack, setPlanPack] = useState<ArchitecturePlanPack | null>(null);
  const [deploymentRuns, setDeploymentRuns] = useState<DeploymentRun[]>([]);
  const [events, setEvents] = useState<ProgressEvent[]>([]);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [activityPulse, setActivityPulse] = useState(0);
  const [helperActivityRequest, setHelperActivityRequest] = useState<{ scope: HelperScope; query: string } | null>(null);
  const [pendingDeploymentApproval, setPendingDeploymentApproval] = useState<{ sessionId: string; provider: string; targetRegions: string[]; source: "request" | "resume"; runId?: string } | null>(null);
  const [browserDiagnostics, setBrowserDiagnostics] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [activeStage, setActiveStage] = useState<StageId>("overview");
  const [agentRailTab, setAgentRailTab] = useState<"chat" | "reasoning" | "context" | "actions">("chat");
  const [deployEvidenceOpen, setDeployEvidenceOpen] = useState(false);
  const [deployLogFilter, setDeployLogFilter] = useState<DeployLogFilter>("all");
  const googleButtonRef = useRef<HTMLDivElement | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);

  function applyConversation(nextConversation: AssistantConversation): void {
    setAssistantConversation(nextConversation);
    storeConversationId(nextConversation.id);
    if (nextConversation.workloadName) setWorkloadName(nextConversation.workloadName);
    setRepoContext(nextConversation.repoContext ?? null);
    setAwsContext(nextConversation.awsContext ?? nextConversation.awsProvisioningResult?.awsContext ?? null);
    setAwsProvisioningResult(nextConversation.awsProvisioningResult ?? null);
    setAwsOnboardingPlan(nextConversation.awsOnboardingPlan ?? null);
    if (nextConversation.awsProvisioningResult?.roleArn) setRoleArn(nextConversation.awsProvisioningResult.roleArn);
    if (!nextConversation.awsProvisioningResult?.roleArn && nextConversation.awsOnboardingPlan?.roleArn) setRoleArn(nextConversation.awsOnboardingPlan.roleArn);
    const repoSource = nextConversation.collectedInputs.repo ?? "";
    const repoMatch = extractRepoUrl(repoSource);
    const pathMatch = extractLocalPath(repoSource);
    if (repoMatch) setRepoUrl(repoMatch);
    if (pathMatch) setLocalPath(pathMatch);
  }

  function applyHelperConversation(scope: HelperScope, nextConversation: AssistantConversation): void {
    if (scope === "aws") setAwsHelperConversation(nextConversation);
    else setDeployHelperConversation(nextConversation);
    storeHelperConversationId(scope, nextConversation.id);
  }

  function isConversationMissingError(error: unknown): boolean {
    return error instanceof Error && /conversation not found|not found/i.test(error.message);
  }

  async function ensureConversation(): Promise<AssistantConversation> {
    if (assistantConversation?.id) {
      try {
        const existing = await getAssistantConversation(assistantConversation.id);
        applyConversation(existing);
        return existing;
      } catch (error) {
        if (!isConversationMissingError(error)) throw error;
        setAssistantConversation(null);
        storeConversationId(null);
      }
    }
    const storedId = loadStoredConversationId();
    if (storedId) {
      try {
        const existing = await getAssistantConversation(storedId);
        applyConversation(existing);
        return existing;
      } catch (error) {
        if (!isConversationMissingError(error)) throw error;
        storeConversationId(null);
      }
    }
    const created = await createAssistantConversation({ workloadName });
    applyConversation(created);
    return created;
  }

  async function ensureHelperConversation(scope: HelperScope): Promise<AssistantConversation> {
    const current = scope === "aws" ? awsHelperConversation : deployHelperConversation;
    if (current?.id) {
      try {
        const existing = await getAssistantConversation(current.id);
        if (!helperConversationNeedsReset(existing)) {
          applyHelperConversation(scope, existing);
          return existing;
        }
        if (scope === "aws") setAwsHelperConversation(null);
        else setDeployHelperConversation(null);
        storeHelperConversationId(scope, null);
      } catch (error) {
        if (!isConversationMissingError(error)) throw error;
        if (scope === "aws") setAwsHelperConversation(null);
        else setDeployHelperConversation(null);
        storeHelperConversationId(scope, null);
      }
    }
    const storedId = loadStoredHelperConversationId(scope);
    if (storedId) {
      try {
        const existing = await getAssistantConversation(storedId);
        if (!helperConversationNeedsReset(existing)) {
          applyHelperConversation(scope, existing);
          return existing;
        }
        storeHelperConversationId(scope, null);
      } catch (error) {
        if (!isConversationMissingError(error)) throw error;
        storeHelperConversationId(scope, null);
      }
    }
    const created = await createAssistantConversation({ workloadName });
    applyHelperConversation(scope, created);
    return created;
  }

  function buildInlineHelperMessage(scope: HelperScope, question: string): string {
    if (scope === "aws") {
      const lines = [
        "AWS setup helper:",
        `Workload: ${workloadName || "Unknown app"}`,
        `Connection name: ${awsLabel || "not set"}`,
        `AWS status: ${awsContext?.status ?? "unconfigured"}`,
        `Role ARN: ${roleArn || "not provided"}`,
        `Regions: ${regions || "not set"}`,
        `Cloud mutation: ${systemProfile?.cloudMutationEnabled ? "enabled" : "disabled"}`,
      ];
      const failedChecks = awsContext?.notes?.filter((note) => note.includes(" failed:")).map((note) => note.split(" failed:", 1)[0].trim()) ?? [];
      if (externalId.trim()) lines.push(`External ID: ${externalId}`);
      if (awsProvisioningResult?.status) lines.push(`Provisioning status: ${awsProvisioningResult.status}`);
      if (awsProvisioningResult?.warnings?.[0]) lines.push(`Provisioning warning: ${awsProvisioningResult.warnings[0]}`);
      if (awsProvisioningResult?.notes?.[0]) lines.push(`Provisioning note: ${awsProvisioningResult.notes[0]}`);
      if (awsOnboardingPlan?.consoleSteps[0]) lines.push(`Suggested setup step: ${awsOnboardingPlan.consoleSteps[0]}`);
      if (awsOnboardingPlan?.cliCommands[0]) lines.push(`Suggested CLI command: ${awsOnboardingPlan.cliCommands[0]}`);
      if (failedChecks.length) lines.push(`Failed checks: ${failedChecks.join("; ")}`);
      if (awsContext?.notes?.[0]) lines.push(`AWS note: ${awsContext.notes[0]}`);
      if (error) lines.push(`Frontend error: ${error}`);
      if (browserDiagnostics[0]) lines.push(`Browser diagnostic: ${browserDiagnostics[0]}`);
      lines.push(`User question: ${question}`);
      return lines.join("\n");
    }

    const lines = [
      "AWS launch helper:",
      `Workload: ${workloadName || "Unknown app"}`,
      `AWS status: ${awsContext?.status ?? "not checked"}`,
      `Cloud mutation: ${systemProfile?.cloudMutationEnabled ? "enabled" : "disabled"}`,
      `Plan runtime: ${activePlan ? friendlyServiceName(activePlan.blueprint.computeService) : "not planned yet"}`,
    ];
    if (latestDeployment?.status) lines.push(`Deployment status: ${latestDeployment.status}`);
    const friendlyDeploymentSummary = getFriendlyDeploymentSummary(latestDeployment);
    if (friendlyDeploymentSummary) lines.push(`Deployment summary: ${friendlyDeploymentSummary}`);
    if (deploymentRemediation?.title) lines.push(`Deployment blocker: ${deploymentRemediation.title}`);
    if (deploymentRemediation?.steps?.[0]) lines.push(`Suggested setup step: ${deploymentRemediation.steps[0]}`);
    if (activePlan?.terraformDraft.validationNotes[0]) lines.push(`Terraform note: ${activePlan.terraformDraft.validationNotes[0]}`);
    lines.push(`User question: ${question}`);
    return lines.join("\n");
  }

  async function syncHelperConversation(scope: HelperScope, question: string): Promise<AssistantConversation> {
    const helperConversation = await ensureHelperConversation(scope);
    const updated = await sendAssistantMessage(helperConversation.id, { message: buildInlineHelperMessage(scope, question) });
    applyHelperConversation(scope, updated);
    return updated;
  }

  async function refreshConversation(conversationId?: string): Promise<void> {
    const targetId = conversationId ?? assistantConversation?.id;
    if (!targetId) return;
    const nextConversation = await getAssistantConversation(targetId);
    startTransition(() => applyConversation(nextConversation));
  }

  async function refreshSession(sessionId: string, conversationId?: string): Promise<void> {
    const nextSession = await getSession(sessionId);
    startTransition(() => {
      setSession(nextSession);
      setEvents(nextSession.progressEvents);
    });
    if (nextSession.status === "completed") {
      const [artifacts, runs] = await Promise.all([getArtifacts(sessionId), listDeploymentRuns(sessionId)]);
      startTransition(() => {
        setPlanPack(artifacts);
        setDeploymentRuns(runs);
        setActiveStage("review");
      });
    }
    if (conversationId || assistantConversation?.id) await refreshConversation(conversationId);
  }

  async function loadOperatorContext(profile: SystemProfile): Promise<void> {
    const [currentUser, cases] = await Promise.all([getCurrentUser(), getEvaluationCases()]);
    setUser(currentUser);
    setEvaluationCases(cases);
    const conversation = await ensureConversation();
    if (conversation.linkedSessionId) await refreshSession(conversation.linkedSessionId, conversation.id);
    if (profile.authMode === "oidc") setError(null);
  }

  useEffect(() => {
    let disposed = false;
    async function bootstrap(): Promise<void> {
      try {
        const profile = await getSystemProfile();
        if (disposed) return;
        configureAuthMode(profile.authMode);
        setSystemProfile(profile);
        if (profile.authMode === "demo") {
          await loadOperatorContext(profile);
          return;
        }
        if (getAuthToken()) {
          try {
            await loadOperatorContext(profile);
          } catch (err) {
            clearAuthToken();
            setUser(null);
            setError((err as Error).message);
          }
        }
      } catch (err) {
        if (!disposed) setError((err as Error).message);
      }
    }
    void bootstrap();
    return () => { disposed = true; };
  }, []);

  useEffect(() => {
    if (systemProfile?.authMode !== "oidc" || !systemProfile.oidcIssuerUrl.includes("accounts.google.com") || !systemProfile.oidcAudience || user || !googleButtonRef.current) return;
    let disposed = false;
    void loadGoogleIdentityScript().then(() => {
      if (disposed || !googleButtonRef.current || !window.google?.accounts?.id) return;
      googleButtonRef.current.innerHTML = "";
      window.google.accounts.id.initialize({
        client_id: systemProfile.oidcAudience,
        callback: async (response: { credential?: string }) => {
          if (!response.credential) {
            setError("Google sign-in did not return an ID token.");
            return;
          }
          setBusyAction("login");
          setError(null);
          try {
            setAuthToken(response.credential);
            await loadOperatorContext(systemProfile);
          } catch (err) {
            clearAuthToken();
            setUser(null);
            setError((err as Error).message);
          } finally {
            setBusyAction(null);
          }
        },
      });
      window.google.accounts.id.renderButton(googleButtonRef.current, { theme: "outline", size: "large", shape: "pill", text: "continue_with", width: 280 });
    }).catch((err: Error) => setError(err.message));
    return () => { disposed = true; };
  }, [systemProfile?.authMode, systemProfile?.oidcAudience, systemProfile?.oidcIssuerUrl, user]);

  useEffect(() => {
    if (!assistantConversation?.linkedSessionId) return;
    if (session?.id === assistantConversation.linkedSessionId) return;
    void refreshSession(assistantConversation.linkedSessionId, assistantConversation.id).catch(() => undefined);
  }, [assistantConversation?.linkedSessionId]);

  useEffect(() => {
    if (!session?.id || !user) return;
    void listDeploymentRuns(session.id).then((runs) => setDeploymentRuns(runs)).catch(() => undefined);
  }, [session?.id, user?.subject]);

  useEffect(() => {
    if (!session?.id) return;
    const currentSessionId = session.id;
    let disposed = false;
    const socket = connectSessionStream(currentSessionId);
    socket.onmessage = (message) => {
      const event = JSON.parse(message.data) as ProgressEvent;
      startTransition(() => {
        setEvents((current) => current.some((item) => item.timestamp === event.timestamp && item.step === event.step) ? current : [...current, event]);
      });
      if (event.status === "completed" || event.status === "failed") void refreshSession(currentSessionId).catch(() => undefined);
    };
    socket.onerror = () => { if (!disposed) void refreshSession(currentSessionId).catch(() => undefined); };
    return () => { disposed = true; socket.close(); };
  }, [session?.id]);

  useEffect(() => {
    if (!session?.id || !deploymentRuns.some((run) => run.status === "queued" || run.status === "running")) return;
    const timer = window.setInterval(() => { void listDeploymentRuns(session.id).then((runs) => setDeploymentRuns(runs)).catch(() => undefined); }, 4000);
    return () => window.clearInterval(timer);
  }, [session?.id, deploymentRuns.map((run) => `${run.id}:${run.status}`).join("|")]);

  useEffect(() => {
    const handleWindowError = (event: ErrorEvent) => {
      const message = (event.message || String(event.error || "Browser error")).trim();
      if (!message) return;
      setBrowserDiagnostics((current) => [message, ...current.filter((item) => item != message)].slice(0, 4));
    };
    const handleUnhandledRejection = (event: PromiseRejectionEvent) => {
      const reason = typeof event.reason === "string" ? event.reason : event.reason?.message ? String(event.reason.message) : String(event.reason ?? "Unhandled promise rejection");
      const message = reason.trim();
      if (!message) return;
      setBrowserDiagnostics((current) => [message, ...current.filter((item) => item != message)].slice(0, 4));
    };
    window.addEventListener("error", handleWindowError);
    window.addEventListener("unhandledrejection", handleUnhandledRejection);
    return () => {
      window.removeEventListener("error", handleWindowError);
      window.removeEventListener("unhandledrejection", handleUnhandledRejection);
    };
  }, []);

  useEffect(() => {
    const tracked = new Set(["aws", "aws-setup", "aws-provision", "aws-helper", "deploy-helper", "deploy-plan", "deploy-apply"]);
    if (!busyAction || !tracked.has(busyAction)) {
      setActivityPulse(0);
      return;
    }
    const timer = window.setInterval(() => setActivityPulse((current) => current + 1), 1200);
    return () => window.clearInterval(timer);
  }, [busyAction]);

  async function handleChatSubmit(messageOverride?: string): Promise<void> {
    const value = (messageOverride ?? chatInput).trim();
    if (!value) return;
    const conversation = await ensureConversation();
    setBusyAction("chat");
    setError(null);
    try {
      const updated = await sendAssistantMessage(conversation.id, { message: value });
      applyConversation(updated);
      setChatInput("");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusyAction(null);
    }
  }

  async function handleVoiceRecord(): Promise<void> {
    if (isRecording) {
      mediaRecorderRef.current?.stop();
      return;
    }
    const conversation = await ensureConversation();
    setError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream, { mimeType: "audio/webm" });
      mediaRecorderRef.current = recorder;
      audioChunksRef.current = [];
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) audioChunksRef.current.push(event.data);
      };
      recorder.onstop = async () => {
        setIsRecording(false);
        const blob = new Blob(audioChunksRef.current, { type: "audio/webm" });
        stream.getTracks().forEach((track) => track.stop());
        if (!blob.size) return;
        setBusyAction("voice");
        try {
          const updated = await transcribeConversationVoice(conversation.id, blob);
          applyConversation(updated);
        } catch (err) {
          setError((err as Error).message);
        } finally {
          setBusyAction(null);
        }
      };
      recorder.start();
      setIsRecording(true);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function handlePlayMessage(messageId: string, text: string): Promise<void> {
    if (!text.trim()) return;
    setPlayingMessageId(messageId);
    setError(null);
    try {
      const audioBlob = await getAssistantSpeech(text);
      const url = URL.createObjectURL(audioBlob);
      const audio = new Audio(url);
      audio.onended = () => {
        URL.revokeObjectURL(url);
        setPlayingMessageId((current) => (current === messageId ? null : current));
      };
      audio.onerror = () => {
        URL.revokeObjectURL(url);
        setPlayingMessageId((current) => (current === messageId ? null : current));
      };
      await audio.play();
    } catch (err) {
      setPlayingMessageId(null);
      setError((err as Error).message);
    }
  }
  async function handleRepoInspection(): Promise<void> {
    const conversation = await ensureConversation();
    setBusyAction("repo");
    setError(null);
    try {
      const updated = await inspectConversationRepo(conversation.id, { repoUrl: repoUrl || undefined, branch: repoBranch, localPath: localPath || undefined });
      applyConversation(updated);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusyAction(null);
    }
  }

  async function handleAwsTest(): Promise<void> {
    const conversation = await ensureConversation();
    setBusyAction("aws");
    setHelperActivityRequest({ scope: "aws", query: `check aws connection for ${roleArn || awsLabel || "the current AWS setup"}` });
    setError(null);
    try {
      const updated = await connectConversationAws(conversation.id, { label: awsLabel, roleArn: roleArn || undefined, externalId: externalId || undefined, regions: regions.split(",").map((item) => item.trim()).filter(Boolean) });
      applyConversation(updated);
      if (["error", "connected-partial"].includes(updated.awsContext?.status ?? "") || updated.awsProvisioningResult?.status === "profile-unavailable") {
        setBusyAction("aws-helper");
        setHelperActivityRequest({ scope: "aws", query: "[auto] diagnose the latest aws status, backend notes, and browser errors" });
        try {
          await syncHelperConversation("aws", "[auto] Diagnose the latest AWS status, backend notes, and browser errors, then tell me the first fix and the exact command or AWS step the user should run next.");
        } catch {
          // best-effort helper sync
        } finally {
          setBusyAction(null);
          setHelperActivityRequest(null);
        }
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusyAction(null);
      setHelperActivityRequest(null);
    }
  }

  async function handlePrepareAwsSetup(): Promise<void> {
    const conversation = await ensureConversation();
    setBusyAction("aws-setup");
    setHelperActivityRequest({ scope: "aws", query: `prepare aws setup for ${deriveRoleName(roleArn) || "ReadOnlyAutocloud"}` });
    setError(null);
    try {
      const updated = await prepareConversationAws(conversation.id, { roleName: deriveRoleName(roleArn), targetAccountId: deriveAccountId(roleArn), externalId: externalId || undefined, regions: regions.split(",").map((item) => item.trim()).filter(Boolean) });
      applyConversation(updated);
      if (updated.awsOnboardingPlan || updated.awsProvisioningResult?.status === "profile-unavailable") {
        setBusyAction("aws-helper");
        setHelperActivityRequest({ scope: "aws", query: "[auto] diagnose the latest aws setup state" });
        try {
          await syncHelperConversation("aws", "[auto] Diagnose the latest AWS setup state and tell me the first thing the user should do next.");
        } catch {
          // best-effort helper sync
        } finally {
          setBusyAction(null);
          setHelperActivityRequest(null);
        }
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusyAction(null);
      setHelperActivityRequest(null);
    }
  }

  async function handleProvisionAwsRole(): Promise<void> {
    const conversation = await ensureConversation();
    setBusyAction("aws-provision");
    setHelperActivityRequest({ scope: "aws", query: `create or update the aws role ${deriveRoleName(roleArn) || "ReadOnlyAutocloud"}` });
    setError(null);
    try {
      const updated = await provisionConversationAws(conversation.id, {
        roleName: deriveRoleName(roleArn),
        targetAccountId: deriveAccountId(roleArn),
        externalId: externalId || undefined,
        regions: regions.split(",").map((item) => item.trim()).filter(Boolean),
        autoValidate: true,
      });
      applyConversation(updated);
      if (updated.awsProvisioningResult) {
        setBusyAction("aws-helper");
        setHelperActivityRequest({ scope: "aws", query: "[auto] diagnose the latest aws role provisioning result" });
        try {
          await syncHelperConversation("aws", "[auto] Diagnose the latest AWS role provisioning result and tell me the first fix and the exact next step.");
        } catch {
          // best-effort helper sync
        } finally {
          setBusyAction(null);
          setHelperActivityRequest(null);
        }
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusyAction(null);
      setHelperActivityRequest(null);
    }
  }

  async function handleInlineHelperSubmit(scope: HelperScope, messageOverride?: string): Promise<void> {
    const value = (messageOverride ?? (scope === "aws" ? awsHelperInput : deployHelperInput)).trim();
    if (!value) return;
    setBusyAction(scope === "aws" ? "aws-helper" : "deploy-helper");
    setHelperActivityRequest({ scope, query: value });
    setError(null);
    try {
      await syncHelperConversation(scope, value);
      if (scope === "aws") setAwsHelperInput("");
      else setDeployHelperInput("");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusyAction(null);
      setHelperActivityRequest(null);
    }
  }

  async function handleCreatePlan(): Promise<void> {
    const conversation = await ensureConversation();
    setBusyAction("session");
    setError(null);
    setPlanPack(null);
    setEvents([]);
    try {
      const updated = await createPlanFromConversation(conversation.id);
      applyConversation(updated);
      if (updated.linkedSessionId) {
        const createdSession = await getSession(updated.linkedSessionId);
        setSession(createdSession);
        setEvents(createdSession.progressEvents);
        setActiveStage("review");
        if (createdSession.status === "completed") await refreshSession(createdSession.id, updated.id);
      }
    } catch (err) {
      setError((err as Error).message);
      setActiveStage("intake");
    } finally {
      setBusyAction(null);
    }
  }

  async function handleRunBenchmark(): Promise<void> {
    setBusyAction("benchmark");
    setError(null);
    try {
      const run = await runEvaluations();
      setEvaluationRun(run);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusyAction(null);
    }
  }

  async function handleCreateDeployment(mode: "plan" | "apply"): Promise<void> {
    if (!session?.id) {
      setError("Create a plan before trying to deploy.");
      return;
    }
    if (mode === "apply" && !canApplyDeployment) {
      setError("Connect AWS or let the platform create the AWS role before starting a real deployment.");
      setActiveStage("deploy");
      return;
    }
    if (mode === "apply") {
      setPendingDeploymentApproval({
        sessionId: session.id,
        provider: activePlan?.blueprint.provider ?? "aws",
        targetRegions: activePlan?.blueprint.regions ?? [],
        source: latestDeployment?.status === "awaiting-approval" ? "resume" : "request",
        runId: latestDeployment?.status === "awaiting-approval" ? latestDeployment.id : undefined,
      });
      setActiveStage("deploy");
      setError(null);
      return;
    }
    setBusyAction("deploy-plan");
    setError(null);
    setActiveStage("deploy");
    try {
      const run = await createDeploymentRun({ sessionId: session.id, provider: activePlan?.blueprint.provider ?? "aws", mode, targetRegions: activePlan?.blueprint.regions ?? [] });
      setDeploymentRuns((current) => [run, ...current.filter((item) => item.id !== run.id)]);
      if (assistantConversation) {
        const updated = await sendAssistantMessage(assistantConversation.id, { message: "Please preview the deployment steps for me." });
        applyConversation(updated);
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusyAction(null);
    }
  }

  async function handleApproveDeployment(): Promise<void> {
    if (!session?.id || !activePlan || !approvalGate) return;
    setBusyAction("deploy-apply");
    setError(null);
    setActiveStage("deploy");
    try {
      const approvalToken = typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}-approved`;
      const run = await createDeploymentRun({
        sessionId: approvalGate.sessionId,
        provider: approvalGate.provider,
        mode: "apply",
        approvalToken,
        resumeRunId: approvalGate.runId,
        targetRegions: approvalGate.targetRegions,
      });
      setDeploymentRuns((current) => [run, ...current.filter((item) => item.id !== run.id)]);
      setPendingDeploymentApproval(null);
      if (assistantConversation) {
        const updated = await sendAssistantMessage(
          assistantConversation.id,
          { message: approvalGate.source === "resume" ? "I approved the deployment. Continue the apply step now." : "I approved the deployment. Please deploy the validated plan to AWS now." },
        );
        applyConversation(updated);
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusyAction(null);
    }
  }

  function handleCancelDeploymentApproval(): void {
    setPendingDeploymentApproval(null);
  }

  function handleSignOut(): void {

    clearAuthToken();
    setUser(null);
    setEvaluationCases([]);
    setEvaluationRun(null);
    setDeploymentRuns([]);
    setPendingDeploymentApproval(null);
    setError(null);
    setAssistantConversation(null);
    setAwsHelperConversation(null);
    setDeployHelperConversation(null);
    storeConversationId(null);
    storeHelperConversationId("aws", null);
    storeHelperConversationId("deploy", null);
  }

  const activePlan = planPack ?? session?.planPack ?? null;
  const latestStatus = session?.status ?? assistantConversation?.status ?? "idle";
  const latestEvent = events[events.length - 1];
  const operatorConfidence = activePlan?.requirementAnalysis?.confidence ?? session?.requirementAnalysis?.confidence ?? 0;
  const benchmarkPassRate = evaluationRun ? formatPercent(evaluationRun.passedCases / Math.max(evaluationRun.totalCases, 1)) : "Pending";
  const operatorReady = systemProfile?.authMode !== "oidc" || Boolean(user);
  const latestDeployment = deploymentRuns[0] ?? null;
  const activeStageMeta = workflowStages.find((stage) => stage.id === activeStage) ?? workflowStages[0];
  const conversationMessages: AssistantMessage[] = assistantConversation?.messages ?? [];
  const agentRailMessages = filterAgentRailMessages(conversationMessages);
  const collectedInputs = assistantConversation?.collectedInputs ?? {};
  const answeredCount = Object.values(collectedInputs).filter((value) => value && value.trim()).length;
  const currentFocus = assistantConversation?.currentFocus ?? "goal";
  const canCreatePlan = Boolean(assistantConversation && (assistantConversation.status === "ready_for_plan" || assistantConversation.status === "plan_ready" || answeredCount >= 3));
  const awsReadyForDeployment = Boolean(
    (awsContext && ["connected", "connected-partial"].includes(awsContext.status)) ||
    (awsProvisioningResult && ["validated", "validated-partial", "provisioned"].includes(awsProvisioningResult.status))
  );
  const canApplyDeployment = Boolean(systemProfile?.cloudMutationEnabled && awsReadyForDeployment);
  const deploymentNeedsInput = Boolean(latestDeployment && ["awaiting-input", "blocked", "failed"].includes(latestDeployment.status));
  const approvalGate = pendingDeploymentApproval ?? (
    latestDeployment?.status === "awaiting-approval" && canApplyDeployment && session && activePlan
      ? {
          sessionId: session.id,
          provider: activePlan.blueprint.provider ?? "aws",
          targetRegions: activePlan.blueprint.regions ?? [],
          source: "resume" as const,
          runId: latestDeployment.id,
        }
      : null
  );
  const latestAssistantTurn = [...agentRailMessages].reverse().find((turn) => turn.role === "assistant" || turn.role === "status") ?? null;
  const latestAssistantProvider = String(latestAssistantTurn?.metadata.provider ?? "");
  const latestAssistantModel = String(latestAssistantTurn?.metadata.model ?? "");
  const latestAssistantError = String(latestAssistantTurn?.metadata.error ?? "");
  const assistantMode = latestAssistantProvider.startsWith("openai")
    ? {
        label: "OpenAI live",
        tone: "live",
        detail: latestAssistantModel ? `Using ${latestAssistantModel}` : "Using the configured OpenAI model path.",
      }
    : latestAssistantProvider === "heuristic"
      ? {
          label: "Backup path",
          tone: "backup",
          detail: latestAssistantError || "A local backup path answered this turn because the primary model path did not complete.",
        }
      : systemProfile?.openaiConfigured && systemProfile.aiProvider === "openai"
        ? {
            label: "OpenAI ready",
            tone: "ready",
            detail: systemProfile.openaiModel ? `Waiting to use ${systemProfile.openaiModel}` : "OpenAI is configured and ready.",
          }
        : {
            label: "Catalog mode",
            tone: "catalog",
            detail: "The assistant is currently using the local planning and knowledge path.",
          };
  const workspaceAwsDiagnosis = getAwsAutoDiagnosis(
    awsContext,
    awsProvisioningResult,
    awsOnboardingPlan,
    error,
    browserDiagnostics,
    awsLabel || "default",
  );
  const deploymentRemediation = getDeploymentRemediation(latestDeployment, Boolean(systemProfile?.cloudMutationEnabled));
  const currentOperatorTask: OperatorTask | null = (() => {
    if (busyAction === "repo") {
      return {
        scope: "source",
        stateLabel: "Working",
        tone: "live",
        title: "Inspecting the source",
        detail: "The platform is reading the repository or local project structure and preparing deployment context.",
        steps: buildSourceInspectionSteps({ repoUrl, localPath, repoBranch, attachedFileCount: attachedFiles.length, workloadName }).map((step) => step.title),
      };
    }
    if (busyAction === "aws") {
      return {
        scope: "aws",
        stateLabel: "Working",
        tone: "live",
        title: "Checking AWS connection",
        detail: "The platform is validating the base profile, role assumption path, and read-only inventory checks.",
        steps: ["Validating base AWS credentials", "Assuming the advisory role", "Checking AWS inventory permissions"],
      };
    }
    if (busyAction === "aws-setup" || busyAction === "aws-provision") {
      return {
        scope: "aws",
        stateLabel: "Working",
        tone: "live",
        title: busyAction === "aws-provision" ? "Preparing AWS role automation" : "Preparing AWS setup guidance",
        detail: busyAction === "aws-provision" ? "The platform is generating or validating the IAM role path it needs for this workspace." : "The platform is assembling the next AWS setup steps from the current account context.",
        steps: ["Reading the latest AWS status", "Preparing the next setup steps", "Waiting to report the result"],
      };
    }
    if (busyAction === "session") {
      return {
        scope: "plan",
        stateLabel: "Working",
        tone: "reasoning",
        title: "Building the AWS plan",
        detail: latestEvent?.message ?? assistantConversation?.summary ?? "The platform is re-reading your latest instructions and updating the AWS plan.",
        steps: buildPlanningPhases(events, latestStatus, busyAction).filter((phase) => phase.state !== "pending").map((phase) => phase.title),
      };
    }
    if (busyAction === "deploy-plan" || busyAction === "deploy-apply") {
      return {
        scope: "deploy",
        stateLabel: "Working",
        tone: "live",
        title: busyAction === "deploy-apply" ? "Submitting deployment approval" : "Preparing deployment preview",
        detail: busyAction === "deploy-apply" ? "The platform is resuming the prepared apply path with your approval token." : "The platform is materializing the deployment workspace and running non-mutating Terraform checks.",
        steps: busyAction === "deploy-apply" ? ["Passing approval to the backend", "Resuming Terraform apply", "Waiting for the execution result"] : ["Materializing the Terraform workspace", "Running init / validate / plan", "Preparing reviewable execution evidence"],
      };
    }
    if (approvalGate) {
      return {
        scope: "deploy",
        stateLabel: "Needs approval",
        tone: "warning",
        title: "Deployment approval required",
        detail: approvalGate.source === "resume" ? "The apply step is paused and waiting for your approval to continue AWS changes." : "The launch path is staged. Nothing will change in AWS until you explicitly approve it.",
        steps: ["Review the execution evidence if needed", "Approve the deployment", "The platform resumes Terraform apply automatically"],
        primaryAction: { label: approvalGate.source === "resume" ? "Approve and continue" : "Approve and deploy", action: "approve-deploy" },
        secondaryAction: { label: "Inspect execution evidence", action: "open-evidence" },
      };
    }
    if (deploymentNeedsInput) {
      return {
        scope: "deploy",
        stateLabel: "Needs input",
        tone: "warning",
        title: deploymentRemediation?.title ?? "Deployment paused for the next fix",
        detail: getFriendlyDeploymentSummary(latestDeployment) ?? deploymentRemediation?.detail ?? "The latest deployment run paused because it needs a fix before it can continue.",
        steps: deploymentRemediation?.steps?.length ? deploymentRemediation.steps : ["Open execution evidence", "Fix the issue the logs call out", "Retry preview or deploy from this workspace"],
        primaryAction: { label: "Inspect execution evidence", action: "open-evidence" },
        secondaryAction: { label: "Retry preview workspace", action: "preview-deploy" },
      };
    }
    if ((awsContext?.status === "connected-partial" || awsContext?.status === "error") && workspaceAwsDiagnosis) {
      return {
        scope: "aws",
        stateLabel: "Needs input",
        tone: awsContext?.status === "error" ? "danger" : "warning",
        title: workspaceAwsDiagnosis.title,
        detail: workspaceAwsDiagnosis.detail,
        steps: workspaceAwsDiagnosis.steps,
        primaryAction: { label: "Re-check AWS", action: "check-aws" },
        secondaryAction: { label: "Open AWS setup help", action: "open-aws-help" },
      };
    }
    if (!activePlan && assistantConversation && !canCreatePlan) {
      return {
        scope: "source",
        stateLabel: "Needs input",
        tone: "warning",
        title: "The platform needs one more input",
        detail: focusPlaceholders[currentFocus] ?? "Open the chat and answer the assistant so it can continue building the plan.",
        steps: ["Open the copilot chat", "Answer the current question", "The platform will continue automatically"],
        primaryAction: { label: "Open chat", action: "open-chat" },
      };
    }
    if (activeStage === "deploy" && canApplyDeployment) {
      return {
        scope: "deploy",
        stateLabel: "Ready",
        tone: "live",
        title: "The launch path is ready for review",
        detail: "AWS checks and platform write controls are ready. Preview the workspace or open the approval gate when you want to continue.",
        steps: ["Preview the deployment workspace", "Inspect evidence if needed", "Approve the deployment when ready"],
        primaryAction: { label: "Preview deployment workspace", action: "preview-deploy" },
        secondaryAction: { label: "Open deploy workspace", action: "open-deploy" },
      };
    }
    return null;
  })();
  const stageSuggestions = stagePromptSuggestions(activeStage);
  const showDock = activeStage !== "intake";
  const repoDigest = buildRepoDigest(repoContext);
  const planIsWorking = busyAction === "session" || latestStatus === "planning" || latestStatus === "running";
  const reviewWorkingMessage = latestEvent?.message ?? assistantConversation?.summary ?? "The platform is re-reading your latest instructions and updating the AWS plan.";
  const planningPhases = buildPlanningPhases(events, latestStatus, busyAction).map((phase) => ({
    ...phase,
    detail: buildPhaseDetail(phase.id, {
      plan: activePlan,
      repoContext,
      awsContext,
      workloadName,
      latestEvent,
    }),
  }));
  const awsProvisioningGuidance = getAwsProvisioningGuidance(awsProvisioningResult, awsOnboardingPlan, Boolean(systemProfile?.cloudMutationEnabled));
  const sourceInspectionSteps = buildSourceInspectionSteps({
    repoUrl,
    localPath,
    repoBranch,
    attachedFileCount: attachedFiles.length,
    workloadName,
  });
  const activeSourceInspectionStep = busyAction === "repo"
    ? sourceInspectionSteps[activityPulse % sourceInspectionSteps.length]
    : null;
  const awsHelperMessages = buildHelperMessages(awsHelperConversation);
  const deployHelperMessages = buildHelperMessages(deployHelperConversation);
  const assistantBusyCopy = (() => {
    if (busyAction === "chat") {
      const lastUserTurn = [...conversationMessages].reverse().find((turn) => turn.role === "user");
      return lastUserTurn
        ? `The assistant is thinking through your latest request: ${lastUserTurn.title.toLowerCase()}.`
        : "The assistant is thinking through your last message.";
    }
    if (busyAction === "repo") {
      return activeSourceInspectionStep?.detail ?? `The assistant is inspecting ${repoPhaseHint(repoContext)} to understand how ${workloadName || "your app"} was built.`;
    }
    if (busyAction === "session") {
      return buildPhaseDetail(
        planningPhases.find((phase) => phase.state === "active")?.id ?? "draft-plan",
        { plan: activePlan, repoContext, awsContext, workloadName, latestEvent },
      );
    }
    if (busyAction === "aws") {
      return awsContext?.accountId
        ? `The assistant is checking access to AWS account ${awsContext.accountId} and the selected regions.`
        : "The assistant is checking the AWS connection and account access.";
    }
    if (busyAction === "aws-setup") {
      return helperContextDetail("aws", {
        awsContext,
        awsProvisioningResult,
        awsOnboardingPlan,
        deploymentRun: latestDeployment,
        deploymentRemediation,
        plan: activePlan,
      });
    }
    if (busyAction === "aws-provision") {
      return awsProvisioningResult?.roleArn
        ? `The assistant is updating and validating the IAM role ${deriveRoleName(awsProvisioningResult.roleArn)}.`
        : "The assistant is creating and validating the AWS IAM role this platform needs.";
    }
    if (busyAction === "deploy-plan") {
      return helperContextDetail("deploy", {
        awsContext,
        awsProvisioningResult,
        awsOnboardingPlan,
        deploymentRun: latestDeployment,
        deploymentRemediation,
        plan: activePlan,
      });
    }
    if (busyAction === "deploy-apply") {
      return activePlan
        ? `The assistant is sending the validated ${friendlyServiceName(activePlan.blueprint.computeService)} deployment workflow to AWS.`
        : "The assistant is sending the deployment workflow to AWS.";
    }
    if (busyAction === "voice") return "The assistant is transcribing your voice message and turning it into the next planning step.";
    if (busyAction === "aws-helper") {
      return helperContextDetail("aws", {
        awsContext,
        awsProvisioningResult,
        awsOnboardingPlan,
        deploymentRun: latestDeployment,
        deploymentRemediation,
        plan: activePlan,
      });
    }
    if (busyAction === "deploy-helper") {
      return helperContextDetail("deploy", {
        awsContext,
        awsProvisioningResult,
        awsOnboardingPlan,
        deploymentRun: latestDeployment,
        deploymentRemediation,
        plan: activePlan,
      });
    }
    if (latestStatus === "running" || latestStatus === "planning") return latestEvent?.message ?? "The assistant is building the latest plan.";
    if (latestDeployment?.status === "running") return latestDeployment.summary || "The deployment workflow is running.";
    if (latestDeployment?.status === "queued") return "The deployment workflow is queued and about to start.";
    return null;
  })();

  useEffect(() => {
    if (activePlan && (activeStage === "overview" || activeStage === "intake")) setActiveStage("review");
  }, [activePlan?.blueprint.topologyName, activeStage]);

  useEffect(() => {
    if (latestDeployment?.status === "completed" && latestDeployment.mode === "apply" && activeStage === "deploy") setActiveStage("operate");
  }, [latestDeployment?.status, latestDeployment?.mode, activeStage]);

  function getStageState(id: StageId): "current" | "ready" | "pending" {
    if (activeStage === id) return "current";
    if (id === "overview") return "ready";
    if (id === "intake") return operatorReady ? "ready" : "pending";
    if (id === "review") return activePlan || session ? "ready" : "pending";
    if (id === "deploy") return activePlan ? "ready" : "pending";
    return activePlan || latestDeployment ? "ready" : "pending";
  }

  function helperIntent(scope: HelperScope): string {
    return helperActivityRequest?.scope === scope ? helperActivityRequest.query.toLowerCase() : "";
  }

  function buildHelperActivitySteps(scope: HelperScope): Array<{ title: string; detail: string }> {
    const query = helperIntent(scope);
    const connectedRole = roleArn || awsContext?.roleArn || awsOnboardingPlan?.roleArn || "the selected AWS role";
    const roleName = roleArn ? deriveRoleName(roleArn) : awsOnboardingPlan?.roleName || "ReadOnlyAutocloud";
    const regionSummary = regions || awsContext?.regions.join(", ") || "the selected regions";
    if (scope === "aws") {
      if (busyAction === "aws") {
        return [
          { title: "Checking the role details", detail: `Validating ${connectedRole} and the region list ${regionSummary} before calling AWS.` },
          { title: "Calling AWS account APIs", detail: "Using STS and read-only AWS APIs to confirm account access and detect any missing permissions." },
          { title: "Summarizing the result", detail: "Turning the AWS response into the exact next setup step for this account." },
        ];
      }
      if (busyAction === "aws-setup") {
        return [
          { title: "Reviewing your target account", detail: `Using the role ${roleName}, the target account from the ARN, and the regions ${regionSummary}.` },
          { title: "Preparing setup guidance", detail: "Building the trust policy, permission policy, AWS CLI commands, and console steps." },
          { title: "Tailoring the next step", detail: "Preparing the shortest safe AWS setup path for this exact account." },
        ];
      }
      if (busyAction === "aws-provision") {
        return [
          { title: "Checking platform write mode", detail: "Confirming whether platform-side AWS writes are enabled before trying to change IAM." },
          { title: "Creating or updating the role", detail: `Creating or updating ${roleName} and attaching the read-only discovery policy if writes are enabled.` },
          { title: "Validating AWS access", detail: "Testing whether the resulting role can actually be assumed and used by the platform." },
        ];
      }
      if (query.includes("[auto]") || query.includes("diagnose the latest aws status")) {
        return [
          { title: "Reading the latest AWS result", detail: "Looking at the newest AWS status, backend notes, provisioning warnings, and failed checks." },
          { title: "Comparing client and backend diagnostics", detail: "Combining the platform error state, browser diagnostics, and AWS notes to pinpoint the first blocker." },
          { title: "Preparing the first fix", detail: "Getting the shortest command, IAM change, or backend step the user should run next." },
        ];
      }
      if (query.includes("terraform")) {
        return [
          { title: "Reading the Terraform blocker", detail: "Looking at the exact Terraform error or install question you asked." },
          { title: "Checking the local tooling requirement", detail: "Comparing that blocker with the current deployment workspace and PATH expectations." },
          { title: "Preparing install commands", detail: "Getting the exact Windows install and verification commands you should run next." },
        ];
      }
      if (query.includes("write permission") || query.includes("cloud mutation")) {
        return [
          { title: "Reading the platform write request", detail: "Looking at whether the platform itself is allowed to create or update IAM roles." },
          { title: "Checking write prerequisites", detail: "Comparing cloud mutation mode with the base AWS profile permissions the platform needs." },
          { title: "Preparing the exact fix", detail: "Getting the exact backend setting and IAM actions you should enable next." },
        ];
      }
      if (query.includes("access denied") || query.includes("not authorized") || query.includes("permission")) {
        return [
          { title: "Reading the denied action", detail: "Looking at the exact AWS permission problem or access denied message you asked about." },
          { title: "Matching it to the AWS role", detail: "Comparing the error with the current role, trust path, and missing API checks." },
          { title: "Preparing the fix", detail: "Getting the exact IAM permissions or setup step you should change next." },
        ];
      }
      if (query.includes("role") || query.includes("trust") || query.includes("external id")) {
        return [
          { title: "Reading the role setup question", detail: `Looking at how ${roleName} is supposed to be assumed by the platform.` },
          { title: "Checking trust and permissions", detail: "Comparing the trust policy, required read-only actions, and optional external ID settings." },
          { title: "Preparing exact steps", detail: "Getting the shortest console or CLI path to fix the role setup." },
        ];
      }
      return [
        { title: "Reading your AWS question", detail: "Looking at the exact setup issue, permission question, or AWS error you asked about." },
        { title: "Comparing it with account context", detail: "Using the latest AWS status, role details, setup guide, and account notes to narrow the answer." },
        { title: "Drafting the next step", detail: "Preparing the shortest safe action, command, or policy change you should take next." },
      ];
    }

    if (query.includes("terraform")) {
      return [
        { title: "Reading the Terraform blocker", detail: "Looking at the exact Terraform or tooling issue behind the blocked launch." },
        { title: "Checking the launch context", detail: "Comparing the blocker with the current deployment run and workspace state." },
        { title: "Preparing the command fix", detail: "Getting the install or retry command you should run next." },
      ];
    }
    return [
      { title: "Reading the deployment blocker", detail: "Looking at the Terraform, IAM, or launch error you asked about." },
      { title: "Checking AWS launch context", detail: "Comparing the blocker with the current deployment and account state." },
      { title: "Drafting the next step", detail: "Preparing the safest action, command, or AWS fix to get the launch moving again." },
    ];
  }

  function renderHelperActivity(scope: HelperScope) {
    const steps = buildHelperActivitySteps(scope);
    const activeIndex = activityPulse % steps.length;
    return <div className="assistant-phase-list compact assistant-phase-list--helper">{steps.map((step, index) => <article key={`${scope}-${step.title}`} className={`assistant-phase-item ${index < activeIndex ? "completed" : index === activeIndex ? "active" : "pending"}`}><span className="assistant-phase-item__index">0{index + 1}</span><div><strong>{step.title}</strong><p>{step.detail}</p></div><span className={`assistant-phase-item__status ${index < activeIndex ? "completed" : index === activeIndex ? "active" : "pending"}`}>{index < activeIndex ? "Done" : index === activeIndex ? "Now" : "Next"}</span></article>)}</div>;
  }

  function renderAwsReadinessActivity() {
    if (!["aws", "aws-setup", "aws-provision"].includes(busyAction ?? "")) return null;
    const roleName = roleArn ? deriveRoleName(roleArn) : awsOnboardingPlan?.roleName || "ReadOnlyAutocloud";
    const accountLabel = deriveAccountId(roleArn) || awsContext?.accountId || "the target account";
    return <div className="assistant-guidance-card assistant-guidance-card--inline-status"><div className="assistant-thinking"><span className="assistant-thinking__pulse" />{busyAction === "aws" ? `Checking whether ${roleName} can be assumed in ${accountLabel} and which read-only AWS checks still pass.` : busyAction === "aws-setup" ? `Preparing the trust policy, permission policy, and commands for ${roleName}.` : `Checking whether platform writes are enabled before trying to create or update ${roleName}.`}</div>{renderHelperActivity("aws")}</div>;
  }

  function renderSourceInspectionActivity() {
    if (busyAction !== "repo") return null;
    const activeIndex = activityPulse % sourceInspectionSteps.length;
    return (
      <div className="assistant-guidance-card assistant-guidance-card--inline-status">
        <div className="assistant-thinking">
          <span className="assistant-thinking__pulse" />
          {activeSourceInspectionStep?.detail ?? "Inspecting the source and preparing the deployment context."}
        </div>
        <div className="assistant-phase-list compact assistant-phase-list--helper">
          {sourceInspectionSteps.map((step, index) => (
            <article
              key={`source-${step.title}`}
              className={`assistant-phase-item ${index < activeIndex ? "completed" : index === activeIndex ? "active" : "pending"}`}
            >
              <span className="assistant-phase-item__index">0{index + 1}</span>
              <div>
                <strong>{step.title}</strong>
                <p>{step.detail}</p>
              </div>
              <span className={`assistant-phase-item__status ${index < activeIndex ? "completed" : index === activeIndex ? "active" : "pending"}`}>
                {index < activeIndex ? "Done" : index === activeIndex ? "Now" : "Next"}
              </span>
            </article>
          ))}
        </div>
      </div>
    );
  }

  function renderPlanningPhaseCard(mode: "compact" | "full" = "compact") {
    const activePhase = planningPhases.find((phase) => phase.state === "active") ?? planningPhases[0];
    const visiblePhases = mode === "compact" ? planningPhases.slice(0, 6) : planningPhases;
    return <div className={`assistant-thinking-board ${mode}`}><div className="assistant-brain-card compact"><div className={`assistant-brain ${planIsWorking ? "assistant-brain--working" : "assistant-brain--small"}`} aria-hidden="true"><span className="assistant-brain__core" /><span className="assistant-brain__ring assistant-brain__ring--one" /><span className="assistant-brain__ring assistant-brain__ring--two" /><span className="assistant-brain__ring assistant-brain__ring--three" /></div><div><strong>{planIsWorking ? "The assistant is thinking through your AWS plan" : "How the last planning pass ran"}</strong><p>{planIsWorking ? (activePhase?.detail ?? reviewWorkingMessage) : "The final plan below was produced after these internal planning stages completed."}</p></div></div><div className={`assistant-phase-list ${mode === "compact" ? "compact" : ""}`}>{visiblePhases.map((phase, index) => <article key={phase.id} className={`assistant-phase-item ${phase.state}`}><span className="assistant-phase-item__index">0{index + 1}</span><div><strong>{phase.title}</strong><p>{phase.detail}</p></div><span className={`assistant-phase-item__status ${phase.state}`}>{phase.state === "completed" ? "Done" : phase.state === "active" ? "Now" : "Next"}</span></article>)}</div></div>;
  }

  function renderInlineHelperCard(scope: "aws" | "deploy") {
    const title = scope === "aws" ? "AWS setup helper" : "AWS launch helper";
    const detail = helperContextDetail(scope, {
      awsContext,
      awsProvisioningResult,
      awsOnboardingPlan,
      deploymentRun: latestDeployment,
      deploymentRemediation,
      plan: activePlan,
    });
    const messages = scope === "aws" ? awsHelperMessages : deployHelperMessages;
    const awsAutoDiagnosis = scope === "aws"
      ? getAwsAutoDiagnosis(
          awsContext,
          awsProvisioningResult,
          awsOnboardingPlan,
          error,
          browserDiagnostics,
          awsContext?.inventorySummary.base_profile ?? awsOnboardingPlan?.baseProfileName ?? "autocloud-admin",
        )
      : null;
    const visibleMessages = scope === "aws"
      ? messages.filter((message) => !isStaleAwsHelperMessage(message, awsContext?.status ?? null, Boolean(awsAutoDiagnosis)))
      : messages;
    const value = scope === "aws" ? awsHelperInput : deployHelperInput;
    const setValue = scope === "aws" ? setAwsHelperInput : setDeployHelperInput;
    const suggestions = scope === "aws"
      ? [
          awsContext ? "Explain what this AWS check result means" : "Walk me through AWS setup step by step",
          roleArn ? `Explain role ${deriveRoleName(roleArn)} simply` : "Explain how to create the AWS role",
          "I got an access denied error",
        ]
      : [
          deploymentRemediation ? `Help me fix: ${deploymentRemediation.title}` : "How do I install Terraform?",
          "Why is AWS launch blocked?",
          "How do I fix IAM or role permissions?",
        ];
    const emptyCopy = scope === "aws"
      ? "No AWS-specific guidance has been generated yet. Ask a question or use the setup helper to start the walkthrough."
      : "No AWS launch guidance has been generated yet. Ask about Terraform, IAM, AWS access, or what to do next.";
    const placeholder = scope === "aws"
      ? "Paste an AWS error, ask about IAM setup, or ask what to do next."
      : "Ask about Terraform, IAM, AWS account access, or deployment blockers.";
    const isWorking = (scope === "aws" ? busyAction === "aws-helper" : busyAction === "deploy-helper")
      || (scope === "aws" && (busyAction === "aws-setup" || busyAction === "aws-provision" || busyAction === "aws"))
      || (scope === "deploy" && (busyAction === "deploy-plan" || busyAction === "deploy-apply"));
    const helperQuery = helperIntent(scope);
    const helperBusyCopy = scope === "aws"
      ? (busyAction === "aws-provision"
          ? `Trying to create or update ${roleArn ? deriveRoleName(roleArn) : awsOnboardingPlan?.roleName || "the AWS role"} and then validate it.`
          : busyAction === "aws-setup"
            ? `Building the AWS setup guide with exact IAM steps, trust settings, and CLI commands for ${roleArn ? deriveRoleName(roleArn) : awsOnboardingPlan?.roleName || "the target role"}.`
            : busyAction === "aws"
              ? "Reading the latest AWS connection result and turning it into the next AWS setup step."
              : helperQuery.includes("[auto]") || helperQuery.includes("diagnose the latest aws status")
                ? "Reading the latest AWS response, backend notes, and browser errors to explain the first thing the user should fix."
                : helperQuery.includes("write permission") || helperQuery.includes("cloud mutation")
                  ? "Checking platform write mode and the exact AWS permissions needed before the platform can create IAM roles."
                  : helperQuery.includes("permission") || helperQuery.includes("access denied")
                    ? "Checking the permission issue against the current AWS role and preparing the exact fix."
                    : helperQuery.includes("terraform")
                      ? "Checking the Terraform blocker and preparing the install or retry commands."
                      : helperQuery.includes("role") || helperQuery.includes("trust")
                        ? "Reviewing the IAM role setup and preparing the exact trust and permission steps."
                        : "Reading your AWS setup question and preparing the most direct next step.")
      : (busyAction === "deploy-plan"
          ? "Reviewing the deployment preview and checking for blockers."
          : busyAction === "deploy-apply"
            ? "Tracking the live deployment and checking where intervention may be needed."
            : helperQuery.includes("terraform")
              ? "Checking the Terraform blocker and preparing the shortest recovery path."
              : "Reading your AWS launch question and preparing the next safe action.");

    const autoDiagnosisBody = awsAutoDiagnosis
      ? [
          awsAutoDiagnosis.detail,
          awsAutoDiagnosis.steps.length
            ? `Next steps:\n${awsAutoDiagnosis.steps.map((step, index) => `${index + 1}. ${step}`).join("\n")}`
            : "",
          awsAutoDiagnosis.commands?.length
            ? `Commands:\n${awsAutoDiagnosis.commands.map((command) => `- ${command}`).join("\n")}`
            : "",
          awsAutoDiagnosis.notes?.length
            ? `Notes:\n${awsAutoDiagnosis.notes.map((note) => `- ${note}`).join("\n")}`
            : "",
        ].filter(Boolean).join("\n\n")
      : "";

    return (
      <div className="assistant-guidance-card assistant-helper-card">
        <div className="panel-head">
          <div>
            <span className="card-kicker">Inline helper</span>
            <strong>{title}</strong>
          </div>
          <span className="pill">live</span>
        </div>

        <div className="assistant-brain-card compact assistant-helper-card__hero">
          <div className={`assistant-brain assistant-brain--small ${isWorking ? "assistant-brain--working" : ""}`} aria-hidden="true">
            <span className="assistant-brain__core" />
            <span className="assistant-brain__ring assistant-brain__ring--one" />
            <span className="assistant-brain__ring assistant-brain__ring--two" />
            <span className="assistant-brain__ring assistant-brain__ring--three" />
          </div>
          <div>
            <strong>{scope === "aws" ? "Focused on AWS setup" : "Focused on AWS launch"}</strong>
            <p>{detail}</p>
          </div>
        </div>

        {isWorking ? (
          <>
            <div className="assistant-thinking">
              <span className="assistant-thinking__pulse" />
              {helperBusyCopy}
            </div>
            {renderHelperActivity(scope)}
          </>
        ) : null}

        {scope === "aws" && awsAutoDiagnosis ? (
          <article className="assistant-chat-bubble assistant">
            <span className="assistant-chat-role">assistant</span>
            <strong>{awsAutoDiagnosis.title}</strong>
            <p>{autoDiagnosisBody}</p>
          </article>
        ) : null}

        {visibleMessages.length ? (
          <div className="assistant-helper-card__log">
            {visibleMessages.map((message) => {
              const display = renderInlineHelperMessage(scope, message);
              return (
                <article key={message.id} className={`assistant-chat-bubble ${message.role}`}>
                  <span className="assistant-chat-role">{message.role}</span>
                  <strong>{display.title}</strong>
                  <p>{display.body}</p>
                </article>
              );
            })}
          </div>
        ) : (!awsAutoDiagnosis ? <p className="muted">{emptyCopy}</p> : null)}

        <div className="assistant-prompt-row">
          {suggestions.map((suggestion) => (
            <button
              key={`${scope}-${suggestion}`}
              type="button"
              className="assistant-suggestion"
              onClick={() => void handleInlineHelperSubmit(scope, suggestion)}
              disabled={busyAction !== null || !operatorReady}
            >
              {suggestion}
            </button>
          ))}
        </div>

        <label className="assistant-dock__composer">
          <span>{scope === "aws" ? "Ask the AWS helper" : "Ask the AWS launch helper"}</span>
          <textarea
            rows={3}
            value={value}
            onChange={(event) => setValue(event.target.value)}
            placeholder={placeholder}
          />
        </label>

        <div className="assistant-actions">
          <button
            type="button"
            className="button-ghost"
            onClick={() => void handleInlineHelperSubmit(scope)}
            disabled={!value.trim() || busyAction !== null || !operatorReady}
          >
            {(scope === "aws" ? busyAction === "aws-helper" : busyAction === "deploy-helper") ? "Thinking..." : "Ask helper"}
          </button>
        </div>
      </div>
    );
  }

  function renderDeploymentApprovalGate() {
    if (!activePlan) return null;
    const stateMeta = approvalGate
      ? { label: "Review", tone: "warning" as const, title: "Waiting for your approval" }
      : deploymentNeedsInput
        ? { label: "Needs input", tone: "warning" as const, title: "Waiting for the next fix" }
        : canApplyDeployment
          ? { label: "Ready", tone: "live" as const, title: "Launch approval can be prepared" }
          : { label: "Blocked", tone: "danger" as const, title: "Launch is still blocked" };
    const approvalSummary = approvalGate
      ? approvalGate.source === "resume"
        ? "The previous deployment run is paused at Terraform apply. Approve it to continue AWS changes from the prepared workspace."
        : `The validated ${friendlyServiceName(activePlan.blueprint.computeService)} launch path is staged and waiting for an explicit apply approval.`
      : deploymentNeedsInput
        ? getFriendlyDeploymentSummary(latestDeployment) ?? deploymentRemediation?.detail ?? "The last deployment run paused because it needs a fix or review before it can continue."
        : canApplyDeployment
          ? "Preview and AWS checks are in a good state. You can prepare the approval gate when you are ready to start the live launch."
          : "The platform still needs one or more prerequisites before it can open a safe approval gate for AWS changes.";
    const primaryLabel = approvalGate
      ? approvalGate.source === "resume"
        ? "Approve and continue deployment"
        : "Approve and deploy"
      : deploymentNeedsInput
        ? "Inspect blocker"
        : "Open approval gate";

    return (
      <article className={`panel deploy-control-surface deploy-tone--${stateMeta.tone}`}>
        <div className="deploy-control-surface__header">
          <div className={`deploy-icon deploy-icon--${stateMeta.tone}`} aria-hidden="true">{approvalGate ? "AP" : deploymentNeedsInput ? "FX" : canApplyDeployment ? "GO" : "BL"}</div>
          <div>
            <span className="card-kicker">Approval gate</span>
            <h3>{stateMeta.title}</h3>
            <p>{approvalSummary}</p>
          </div>
          <span className={`deploy-state-chip deploy-state-chip--${stateMeta.tone}`}>{stateMeta.label}</span>
        </div>

        <div className="deploy-control-surface__facts">
          <div>
            <span>Safe before approval</span>
            <strong>Nothing changes in AWS until you approve.</strong>
          </div>
          <div>
            <span>Blocked right now</span>
            <strong>{approvalGate ? "Terraform apply is paused at the approval boundary." : deploymentNeedsInput ? (deploymentRemediation?.title ?? (latestDeployment ? deploymentStatusMeta(latestDeployment.status).label : "Deployment input is required.")) : (canApplyDeployment ? "No critical blocker is active." : "The launch path still needs setup work.")}</strong>
          </div>
          <div>
            <span>You can still change</span>
            <strong>{deploymentNeedsInput ? "Open the evidence, fix the issue, then retry preview or deploy from this workspace." : "Inspect the plan, open evidence, or refresh AWS setup before applying."}</strong>
          </div>
        </div>

        <div className="deploy-control-surface__actions">
          <button
            type="button"
            className="button-accent"
            onClick={() => {
              if (approvalGate) {
                void handleApproveDeployment();
                return;
              }
              if (deploymentNeedsInput) {
                setDeployEvidenceOpen(true);
                setDeployLogFilter("errors");
                return;
              }
              void handleCreateDeployment("apply");
            }}
            disabled={busyAction !== null || !operatorReady || (!approvalGate && !deploymentNeedsInput && !canApplyDeployment)}
          >
            {busyAction === "deploy-apply" ? "Sending approval..." : primaryLabel}
          </button>
          <button
            type="button"
            className="button-ghost"
            onClick={() => {
              setDeployEvidenceOpen(true);
              setDeployLogFilter(deploymentNeedsInput ? "errors" : "all");
            }}
            disabled={busyAction !== null}
          >
            Inspect details
          </button>
          <button
            type="button"
            className="button-ghost"
            onClick={() => void handleCreateDeployment("plan")}
            disabled={busyAction !== null || !operatorReady || !session}
          >
            {busyAction === "deploy-plan" ? "Refreshing preview..." : deploymentNeedsInput ? "Retry preview workspace" : "Preview deployment workspace"}
          </button>
          {approvalGate ? (
            <button
              type="button"
              className="button-ghost"
              onClick={handleCancelDeploymentApproval}
              disabled={busyAction !== null || !operatorReady || approvalGate.source === "resume"}
            >
              Keep reviewing
            </button>
          ) : null}
        </div>
      </article>
    );
  }

  function renderOverviewStage() {

    const capabilityStrip = [
      "Analyze repositories",
      "Infer runtime and data shape",
      "Choose an AWS architecture",
      "Generate Terraform and rollout steps",
      "Validate IAM and networking",
      "Monitor and improve after launch",
    ];
    return (
      <section className="assistant-stage-shell cmd-stage">
        <article className="panel command-hero-panel">
          <div className="command-hero-panel__main">
            <span className="card-kicker">Mission control</span>
            <h2>What do you want this platform to deploy to AWS?</h2>
            <p>
              Brief the platform in plain language, connect the source, and let it build a validated AWS launch plan before anything changes in your account.
            </p>
            <div className="assistant-actions">
              <button type="button" className="button-accent" onClick={() => { setActiveStage("intake"); setAgentRailTab("chat"); }}>
                Connect source
              </button>
              {activePlan ? <button type="button" className="button-ghost" onClick={() => setActiveStage("review")}>Open current plan</button> : null}
            </div>
          </div>
          <div className="command-capability-strip">
            {capabilityStrip.map((item) => <span key={item} className="command-capability-chip">{item}</span>)}
          </div>
        </article>

        <div className="command-grid command-grid--three">
          <article className="panel command-action-card">
            <span className="card-kicker">Source</span>
            <h3>Connect a GitHub repository</h3>
            <p>Link a repo or local project path so the platform can study the stack, build flow, files, and deployment shape.</p>
            <button type="button" className="button-ghost" onClick={() => { setActiveStage("intake"); setAgentRailTab("chat"); setChatInput("I want to connect my repository and let you inspect it."); }}>
              Start source intake
            </button>
          </article>
          <article className="panel command-action-card">
            <span className="card-kicker">Brief</span>
            <h3>Describe the app in plain English</h3>
            <p>Tell the platform what the app does, who it serves, expected traffic, data needs, and how cost-sensitive the launch should be.</p>
            <button type="button" className="button-ghost" onClick={() => { setActiveStage("intake"); setAgentRailTab("chat"); setChatInput("I want to describe my app and what I need from AWS."); }}>
              Open briefing chat
            </button>
          </article>
          <article className="panel command-action-card">
            <span className="card-kicker">Artifacts</span>
            <h3>Upload supporting files</h3>
            <p>Attach screenshots, manifests, architecture notes, or config snippets when the platform needs more context to make a grounded plan.</p>
            <button type="button" className="button-ghost" onClick={() => setActiveStage("intake")}>Go to intake workspace</button>
          </article>
        </div>

        <div className="assistant-tile-grid assistant-tile-grid-wide">
          <Tile label="Mode" value={systemProfile?.cloudMutationEnabled ? "Launch enabled" : "Review only"} detail="This tells you whether the platform can make real AWS changes right now." />
          <Tile label="Assistant" value={assistantMode.label} detail={assistantMode.detail} />
          <Tile label="Current status" value={statusLabel(latestStatus)} detail={latestEvent ? latestEvent.message : assistantConversation?.summary ?? "No mission is running yet."} />
          <Tile label="Confidence" value={operatorConfidence ? formatPercent(operatorConfidence) : "Pending"} detail="Confidence rises as the platform studies the source and validates the plan." />
        </div>
      </section>
    );
  }

  function renderIntakeStage() {
    return (
      <section className="assistant-stage-shell cmd-stage">
        <article className="panel command-stage-intro">
          <div>
            <span className="card-kicker">Source workspace</span>
            <h3>Feed the system the project, the brief, and any AWS context</h3>
            <p>The assistant lives on the right. This workspace is where you connect the source, inspect what the platform has learned, and prepare the AWS account context.</p>
          </div>
          {assistantBusyCopy ? <div className="assistant-thinking"><span className="assistant-thinking__pulse" />{assistantBusyCopy}</div> : <div className="command-inline-note">The agent will keep asking follow-up questions until it has enough context to build a grounded plan.</div>}
        </article>

        <div className="command-grid command-grid--source">
          <article className="panel assistant-form-card">
            <div className="panel-head">
              <div>
                <span className="card-kicker">Source intake</span>
                <h3>Connect repository and files</h3>
              </div>
              <span className="pill strong">Live parse</span>
            </div>
            <label>Project name<input value={workloadName} onChange={(event) => setWorkloadName(event.target.value)} placeholder="checkout-platform" /></label>
            <label>GitHub repo URL<input value={repoUrl} onChange={(event) => setRepoUrl(event.target.value)} placeholder="https://github.com/org/repo" /></label>
            <div className="split-grid">
              <label>Branch<input value={repoBranch} onChange={(event) => setRepoBranch(event.target.value)} placeholder="main" /></label>
              <label>Local project path<input value={localPath} onChange={(event) => setLocalPath(event.target.value)} placeholder="D:\projects\my-app" /><span className="assistant-help">Use this when the app only exists on this machine. The platform will run deep local inspection on the local project path.</span></label>
            </div>
            <label className="assistant-upload-field">Supporting files<input type="file" multiple onChange={(event) => setAttachedFiles(Array.from(event.target.files ?? []))} /><span className="assistant-help">Attach screenshots, manifests, notes, or config files the platform should inspect.</span></label>
            {attachedFiles.length ? <div className="assistant-chip-row">{attachedFiles.map((file) => <span className="assistant-chip" key={`${file.name}-${file.size}`}>{file.name} <small>{formatBytes(file.size)}</small></span>)}</div> : null}
            <div className="assistant-actions">
              <button type="button" onClick={() => void handleRepoInspection()} disabled={busyAction !== null || !operatorReady || (!repoUrl && !localPath)}>{busyAction === "repo" ? "Inspecting source..." : "Inspect source"}</button>
              <button type="button" className="button-ghost" onClick={() => setAgentRailTab("chat")}>Open chat</button>
            </div>
          </article>

          <article className="panel command-intelligence-card">
            <div className="panel-head">
              <div>
                <span className="card-kicker">Repository intelligence</span>
                <h3>What the system understands about the source</h3>
              </div>
              <span className="pill">{repoContext?.analysisDepth ?? "waiting"}</span>
            </div>
            {repoContext ? (
              <>
                <p>{repoDigest}</p>
                <div className="command-stack-grid">
                  <div>
                    <span>Runtime family</span>
                    <strong>{labelize(repoContext.runtimeFamily)}</strong>
                  </div>
                  <div>
                    <span>Detected frameworks</span>
                    <strong>{repoContext.frameworks.length ? repoContext.frameworks.slice(0, 3).join(", ") : "No clear framework yet"}</strong>
                  </div>
                  <div>
                    <span>Entrypoints</span>
                    <strong>{repoContext.entrypoints.length ? repoContext.entrypoints.slice(0, 3).join(", ") : "No clear entrypoint yet"}</strong>
                  </div>
                  <div>
                    <span>Dependency signal</span>
                    <strong>{repoContext.dependencies.length ? `${repoContext.dependencies.length} libraries detected` : "Dependency signal pending"}</strong>
                  </div>
                </div>
                {repoContext.frameworks.length ? <div className="command-tag-cloud">{repoContext.frameworks.slice(0, 10).map((item) => <span key={item} className="command-tag">{item}</span>)}</div> : null}
                {repoContext.dependencies.length ? <details className="assistant-details"><summary>Sample libraries detected</summary><div className="command-tag-cloud">{repoContext.dependencies.slice(0, 16).map((item) => <span key={item} className="command-tag muted">{item}</span>)}</div></details> : null}
              </>
            ) : <p className="muted">Connect a repo or local path to let the platform inspect the source, frameworks, dependencies, and build flow.</p>}
          </article>
        </div>

        {busyAction === "repo" ? <div className="command-grid command-grid--single">{renderSourceInspectionActivity()}</div> : null}

        <div className="command-grid command-grid--two">
          <article className="panel command-intelligence-card">
            <div className="panel-head">
              <div>
                <span className="card-kicker">Workload profile</span>
                <h3>What the assistant has captured so far</h3>
              </div>
              <span className="pill">{answeredCount} signals</span>
            </div>
            <div className="command-stack-grid">
              <div><span>Goal</span><strong>{collectedInputs.goal || "Not shared yet"}</strong></div>
              <div><span>Traffic</span><strong>{collectedInputs.traffic || "Not shared yet"}</strong></div>
              <div><span>Data</span><strong>{collectedInputs.data || "Not shared yet"}</strong></div>
              <div><span>Regions</span><strong>{collectedInputs.regions || "Not shared yet"}</strong></div>
              <div><span>Repo</span><strong>{collectedInputs.repo || repoUrl || localPath || "Not shared yet"}</strong></div>
              <div><span>Next thing needed</span><strong>{focusPlaceholders[currentFocus] ?? "The assistant will ask the next question in chat."}</strong></div>
            </div>
            {assistantConversation?.summary ? <p className="command-summary-note">{assistantConversation.summary}</p> : null}
            {activePlan?.requirementAnalysis.ambiguities.length ? <details className="assistant-details"><summary>Missing details the system may still ask for</summary><ul className="bullet-list">{activePlan.requirementAnalysis.ambiguities.map((item) => <li key={item.question}>{item.question}</li>)}</ul></details> : null}
          </article>

          <article className="panel assistant-form-card">
            <div className="panel-head">
              <div>
                <span className="card-kicker">AWS readiness</span>
                <h3>Connect the target account context</h3>
              </div>
              <span className="pill">{awsContext?.status ?? "optional"}</span>
            </div>
            <label>Connection name<input value={awsLabel} onChange={(event) => setAwsLabel(event.target.value)} /></label>
            <label>AWS role ARN<input value={roleArn} onChange={(event) => setRoleArn(event.target.value)} placeholder="arn:aws:iam::123456789012:role/ReadOnlyAutocloud" /></label>
            <div className="split-grid">
              <label>External ID<input value={externalId} onChange={(event) => setExternalId(event.target.value)} /></label>
              <label>Regions<input value={regions} onChange={(event) => setRegions(event.target.value)} /></label>
            </div>
            <div className="assistant-actions">
              <button type="button" onClick={() => void handleAwsTest()} disabled={busyAction !== null || !operatorReady}>{busyAction === "aws" ? "Checking AWS..." : "Check AWS connection"}</button>
              <button type="button" className="button-ghost" onClick={() => void handlePrepareAwsSetup()} disabled={busyAction !== null || !operatorReady}>{busyAction === "aws-setup" ? "Preparing..." : "Show AWS setup help"}</button>
              <button type="button" className="button-accent" onClick={() => void handleProvisionAwsRole()} disabled={busyAction !== null || !operatorReady}>{busyAction === "aws-provision" ? "Provisioning role..." : "Create AWS role for me"}</button>
            </div>
            <p className="assistant-note">{awsProvisioningResult ? `AWS role setup: ${awsProvisioningResult.status}.` : awsContext ? `AWS status: ${awsContext.status}` : "You can do this later, before deployment."}</p>
            {renderAwsReadinessActivity()}
          </article>
        </div>

        <div className="command-grid command-grid--single">
          {renderInlineHelperCard("aws")}
        </div>
      </section>
    );
  }

  function renderReviewStage() {
    if (!activePlan) {
      if (planIsWorking) {
        return (
          <section className="assistant-stage-shell cmd-stage">
            <article className="panel command-empty-state command-empty-state--working">
              <span className="card-kicker">Planning loop active</span>
              <h3>The platform is drafting, validating, and finalizing the AWS plan</h3>
              <p>{reviewWorkingMessage}</p>
              {renderPlanningPhaseCard("full")}
            </article>
          </section>
        );
      }
      return <EmptyStage title="No plan yet" detail="Connect the source, answer the assistant's questions, then create the first validated plan." actionLabel="Go to source" onAction={() => { setActiveStage("intake"); setAgentRailTab("chat"); }} />;
    }

    const decisionTrace = buildDecisionTrace(activePlan);
    return (
      <section className="assistant-stage-shell cmd-stage">
        <div className="assistant-tile-grid assistant-tile-grid-wide">
          <Tile label="Runtime" value={friendlyServiceName(activePlan.blueprint.computeService)} detail="This is the runtime the platform selected for the workload." />
          <Tile label="Data layer" value={friendlyServiceName(activePlan.blueprint.databaseService)} detail="This is the chosen persistence path after validation." />
          <Tile label="Monthly cost" value={formatCurrency(activePlan.costEstimate.totalMonthlyUsd)} detail="This is the current estimated AWS monthly cost envelope." />
          <Tile label="Trust score" value={formatPercent(activePlan.governanceReport.overallScore)} detail="Higher means the plan stays closer to the selected AWS guardrails." />
          <Tile label="Confidence" value={formatPercent(activePlan.requirementAnalysis.confidence)} detail="This is how confident the platform is that the plan matches the workload." />
        </div>

        <div className="command-grid command-grid--plan">
          <article className="panel command-canvas-panel">
            <div className="panel-head">
              <div>
                <span className="card-kicker">Architecture canvas</span>
                <h3>The deployment shape the platform will build</h3>
              </div>
              <span className="pill strong">validated</span>
            </div>
            <p>{activePlan.planSummary}</p>
            <div className="command-node-grid">
              {activePlan.blueprint.components.map((component) => (
                <article key={`${component.kind}-${component.name}`} className="command-node">
                  <span className="command-node__kind">{labelize(component.kind)}</span>
                  <strong>{component.name}</strong>
                  <p>{component.purpose}</p>
                </article>
              ))}
            </div>
            <details className="assistant-details">
              <summary>Open infrastructure graph source</summary>
              <pre className="assistant-code cmd-pre">{activePlan.diagramMermaid}</pre>
            </details>
          </article>

          <article className="panel assistant-review-card">
            <div className="panel-head">
              <div>
                <span className="card-kicker">Validated plan</span>
                <h3>What the platform recommends</h3>
              </div>
              <span className="pill">final</span>
            </div>
            <div className="assistant-summary-list assistant-summary-list--plain">
              <div><span>Main runtime</span><strong>{friendlyServiceName(activePlan.blueprint.computeService)}</strong></div>
              <div><span>Network path</span><strong>{friendlyNetworkLabel(activePlan.blueprint.networkProfile)}</strong></div>
              <div><span>Regions</span><strong>{activePlan.blueprint.regions.join(" / ")}</strong></div>
              <div><span>Delivery strategy</span><strong>{activePlan.deploymentPlan.deploymentStrategy}</strong></div>
            </div>
            <p>{activePlan.planSummary}</p>
            <div className="assistant-actions">
              <button type="button" className="button-accent" onClick={() => setActiveStage("deploy")}>Approve and move to deploy</button>
              <button type="button" className="button-ghost" onClick={() => { setAgentRailTab("chat"); setChatInput("Make this plan cheaper and simpler."); }}>Ask for changes</button>
            </div>
            {renderPlanningPhaseCard("compact")}
          </article>
        </div>

        <div className="command-grid command-grid--two">
          <article className="panel assistant-review-card">
            <div className="panel-head">
              <div>
                <span className="card-kicker">Reasoning trace</span>
                <h3>Why this path won</h3>
              </div>
              <span className="pill">inspectable</span>
            </div>
            <div className="assistant-trace-list">
              {decisionTrace.map((item, index) => (
                <article key={`${item.title}-${index}`} className="assistant-trace-item">
                  <span className="assistant-trace-item__index">0{index + 1}</span>
                  <div>
                    <strong>{item.title}</strong>
                    <p>{item.detail}</p>
                  </div>
                </article>
              ))}
            </div>
            <details className="assistant-details">
              <summary>Weighted choices per domain</summary>
              <div className="assistant-decision-grid">
                {activePlan.decisionRecords.map((record) => (
                  <article key={record.domain} className="assistant-decision-card">
                    <div className="assistant-decision-card__head">
                      <div>
                        <span className="card-kicker">{decisionDomainLabel(record.domain)}</span>
                        <strong>{decisionSelectionLabel(record.domain, record.selected)}</strong>
                      </div>
                      <span className="pill">selected</span>
                    </div>
                    <p>{record.rationale}</p>
                    <div className="assistant-weight-row">
                      {topCriteria(record.criteriaWeights).map(([name, value]) => <span key={`${record.domain}-${name}`} className="assistant-weight-chip">{criterionLabel(name)} <strong>{Math.round(value * 100)}%</strong></span>)}
                    </div>
                  </article>
                ))}
              </div>
            </details>
          </article>

          <article className="panel assistant-review-card">
            <div className="panel-head">
              <div>
                <span className="card-kicker">Trust and cost</span>
                <h3>What to know before you approve</h3>
              </div>
              <span className="pill strong">review</span>
            </div>
            <details className="assistant-details">
              <summary>Estimated monthly cost</summary>
              <ul className="bullet-list">{activePlan.costEstimate.lineItems.map((item) => <li key={item.name}>{item.name}: {formatCurrency(item.monthlyUsd)}</li>)}</ul>
            </details>
            <details className="assistant-details">
              <summary>Safety and compliance checks</summary>
              <ul className="bullet-list">{activePlan.governanceReport.checks.slice(0, 6).map((item) => <li key={item.id}>{item.title}: {item.detail}</li>)}</ul>
            </details>
            <details className="assistant-details">
              <summary>Grounding sources used for this plan</summary>
              {activePlan.knowledgeCitations.length ? <ul className="bullet-list">{activePlan.knowledgeCitations.slice(0, 6).map((item) => <li key={item.id}>{item.title}: {item.summary}</li>)}</ul> : <p className="muted">No external grounding sources were attached to this plan.</p>}
            </details>
          </article>
        </div>
      </section>
    );
  }

  function renderDeployStage() {
    if (!activePlan || !session) return <EmptyStage title="No deployment package yet" detail="Create a validated plan first. Then you can preview or run the deployment from here." actionLabel="Go to plan" onAction={() => setActiveStage(activePlan ? "review" : "intake")} />;

    const latestRunMeta = deploymentStatusMeta(latestDeployment?.status);
    const launchSteps = latestDeployment?.steps.length
      ? latestDeployment.steps.map((step) => ({
          key: `${latestDeployment.id}-${step.name}`,
          icon: deploymentStepIcon(step.name),
          title: step.name,
          summary: summarizeStepDetail(step.detail),
          detail: step.detail,
          status: deploymentStatusMeta(step.status),
          timing: formatStepTiming(step),
          command: step.command,
          expanded: step.status === "running" || step.status === "failed" || step.status === "awaiting-approval" || step.status === "awaiting-input",
        }))
      : activePlan.deploymentPlan.pipelineStages.map((stage, index) => ({
          key: `${stage.name}-${index}`,
          icon: deploymentStepIcon(stage.name),
          title: stage.name,
          summary: summarizeStepDetail(stage.detail),
          detail: stage.detail,
          status: stage.automated
            ? { label: "Prepared", tone: "reasoning" as DeployTone }
            : { label: "Review", tone: "warning" as DeployTone },
          timing: stage.automated ? "Automated path" : "Needs review",
          command: undefined,
          expanded: index === 0,
        }));

    const failedChecks = getAwsFailedChecks(awsContext);
    const actionableAwsNotes = getActionableAwsReadinessNotes(awsContext);
    const readinessRequirements = [
      !awsContext ? "Run the AWS connection check from this workspace." : "",
      failedChecks.length ? `Missing AWS read-only permissions or unavailable inventory checks: ${failedChecks.slice(0, 3).join(", ")}.` : "",
      awsContext?.status === "connected-partial" && !failedChecks.length ? (actionableAwsNotes[0] ?? "One or more AWS inventory checks still need attention.") : "",
      !systemProfile?.cloudMutationEnabled ? "Enable platform writes before requesting a live apply." : "",
      deploymentRemediation?.title === "Terraform is missing on this machine" ? "Install Terraform on the machine running this workspace." : "",
    ].filter(Boolean);

    const readinessSummary = canApplyDeployment
      ? "The AWS context, platform write mode, and current launch path are ready for a controlled deployment."
      : awsContext?.status === "connected-partial"
        ? "AWS is reachable, but there is still at least one readiness gap to resolve before a live apply should begin."
        : "The platform still needs a validated AWS account context before it can open a live launch path.";

    const readinessHighlights = [
      { label: "Connection", value: awsContext?.status ?? "Not checked" },
      { label: "Account", value: awsContext?.accountId ?? awsOnboardingPlan?.targetAccountId ?? "Unknown" },
      { label: "Role", value: deriveRoleName(roleArn || awsOnboardingPlan?.roleArn || "ReadOnlyAutocloud") },
      { label: "Regions", value: (awsContext?.regions.length ? awsContext.regions : activePlan.blueprint.regions).join(" / ") },
    ];

    const filteredLogs = filterDeploymentLogs(latestDeployment?.logs ?? [], deployLogFilter);
    const visibleLogs = filteredLogs.slice(-80);
    const nextAction = approvalGate
      ? "Approve the apply step"
      : deploymentRemediation?.title ?? (latestDeployment ? "Inspect the execution evidence" : "Run a preview first");

    return (
      <section className="assistant-stage-shell cmd-stage deploy-stage-shell">
        <div className="deploy-cockpit-grid">
          <article className="panel deploy-launch-surface">
            <div className="deploy-section-head deploy-section-head--hero">
              <div>
                <span className="card-kicker">Launch sequence</span>
                <h3>Controlled AWS launch deck</h3>
                <p>{getFriendlyDeploymentSummary(latestDeployment) ?? activePlan.deploymentPlan.rationale}</p>
              </div>
              <div className="deploy-hero-state">
                <span className={`deploy-state-chip deploy-state-chip--${latestRunMeta.tone}`}>{latestRunMeta.label}</span>
                <strong>{latestDeployment ? formatRunTimestamp(latestDeployment.updatedAt) : "No run yet"}</strong>
              </div>
            </div>

            <div className="deploy-signal-grid">
              <article className="deploy-signal-card">
                <span>Strategy</span>
                <strong>{activePlan.deploymentPlan.deploymentStrategy}</strong>
                <small>{friendlyServiceName(activePlan.blueprint.computeService)}</small>
              </article>
              <article className="deploy-signal-card">
                <span>Current run</span>
                <strong>{latestDeployment ? latestRunMeta.label : "Preview pending"}</strong>
                <small>{latestDeployment ? formatRunTimestamp(latestDeployment.updatedAt) : "Use preview to open the launch workspace."}</small>
              </article>
              <article className="deploy-signal-card">
                <span>Target regions</span>
                <strong>{activePlan.blueprint.regions.join(" / ")}</strong>
                <small>{canApplyDeployment ? "Launch path ready" : "Still validating launch prerequisites"}</small>
              </article>
            </div>

            <ol className="deploy-sequence-list">
              {launchSteps.map((step) => (
                <li key={step.key}>
                  <details className={`deploy-sequence-step deploy-tone--${step.status.tone}`} open={step.expanded}>
                    <summary>
                      <span className={`deploy-icon deploy-icon--${step.status.tone}`} aria-hidden="true">{step.icon}</span>
                      <div className="deploy-sequence-step__copy">
                        <strong>{step.title}</strong>
                        <p>{step.summary}</p>
                      </div>
                      <div className="deploy-sequence-step__meta">
                        <span className={`deploy-state-chip deploy-state-chip--${step.status.tone}`}>{step.status.label}</span>
                        <small>{step.timing}</small>
                      </div>
                    </summary>
                    <div className="deploy-sequence-step__detail">
                      <p>{step.detail}</p>
                      {step.command ? <code>{step.command}</code> : null}
                    </div>
                  </details>
                </li>
              ))}
            </ol>
          </article>

          <aside className="deploy-side-deck">
            {renderDeploymentApprovalGate()}
            <article className="panel deploy-readiness-surface">
              <div className="deploy-section-head">
                <div>
                  <span className="card-kicker">AWS readiness</span>
                  <h3>{canApplyDeployment ? "Launch-ready AWS context" : awsContext?.status === "connected-partial" ? "AWS is reachable but still needs a fix" : awsContext?.status ?? "AWS still needs setup"}</h3>
                  <p>{readinessSummary}</p>
                </div>
                <span className={`deploy-state-chip deploy-state-chip--${canApplyDeployment ? "success" : awsContext?.status === "connected-partial" ? "warning" : "danger"}`}>{canApplyDeployment ? "Verified" : awsContext?.status ?? "Setup"}</span>
              </div>

              <div className="deploy-readiness-grid">
                {readinessHighlights.map((item) => (
                  <article key={item.label} className="deploy-readiness-pod">
                    <span>{item.label}</span>
                    <strong>{item.value}</strong>
                  </article>
                ))}
              </div>

              <div className="deploy-readiness-checklist">
                <span className="deploy-readiness-checklist__label">Missing requirements</span>
                {readinessRequirements.length ? (
                  <ul className="plain-list compact-list deploy-compact-list">
                    {readinessRequirements.slice(0, 3).map((item) => <li key={item}><span>{item}</span></li>)}
                  </ul>
                ) : (
                  <p className="muted">No active readiness blocker is visible in this workspace.</p>
                )}
              </div>

              <div className="deploy-readiness-actions">
                <button type="button" className="button-ghost" onClick={() => void handleAwsTest()} disabled={busyAction !== null || !operatorReady}>{busyAction === "aws" ? "Checking AWS..." : "Re-check AWS"}</button>
                <button type="button" className="button-ghost" onClick={() => void handlePrepareAwsSetup()} disabled={busyAction !== null || !operatorReady}>{busyAction === "aws-setup" ? "Refreshing..." : "Open AWS setup help"}</button>
                <button type="button" className="button-accent" onClick={() => void handleProvisionAwsRole()} disabled={busyAction !== null || !operatorReady}>{busyAction === "aws-provision" ? "Provisioning role..." : "Create AWS role for me"}</button>
              </div>

              <details className="assistant-details deploy-side-details">
                <summary>Open AWS setup helper</summary>
                {renderInlineHelperCard("aws")}
              </details>
            </article>
          </aside>
        </div>

        <section className={`panel deploy-evidence-surface ${deployEvidenceOpen ? "open" : ""}`}>
          <div className="deploy-section-head">
            <div>
              <span className="card-kicker">Technical details</span>
              <h3>Execution evidence and recovery surfaces</h3>
              <p>Keep the critical launch state visible first. Open the drawer only when you need logs, workflow detail, or a troubleshooting path.</p>
            </div>
            <button type="button" className="button-ghost" onClick={() => setDeployEvidenceOpen((current) => !current)}>
              {deployEvidenceOpen ? "Hide execution evidence" : "Open execution evidence"}
            </button>
          </div>

          <div className="deploy-evidence-summary">
            <article>
              <span>Run status</span>
              <strong>{latestDeployment ? latestRunMeta.label : "No run yet"}</strong>
            </article>
            <article>
              <span>Last check</span>
              <strong>{latestDeployment ? formatRunTimestamp(latestDeployment.updatedAt) : "Not yet"}</strong>
            </article>
            <article>
              <span>Evidence lines</span>
              <strong>{latestDeployment ? `${visibleLogs.length}/${latestDeployment.logs.length}` : "0"}</strong>
            </article>
            <article>
              <span>Next action</span>
              <strong>{nextAction}</strong>
            </article>
          </div>

          {deployEvidenceOpen ? (
            <div className="deploy-evidence-drawer">
              {deploymentRemediation ? (
                <article className="deploy-remediation-card">
                  <div className="deploy-remediation-card__head">
                    <span className="deploy-icon deploy-icon--warning" aria-hidden="true">WRN</span>
                    <div>
                      <strong>{deploymentRemediation.title}</strong>
                      <p>{deploymentRemediation.detail}</p>
                    </div>
                  </div>
                  <ul className="bullet-list deploy-remediation-card__steps">
                    {deploymentRemediation.steps.map((step) => <li key={step}>{step}</li>)}
                  </ul>
                </article>
              ) : null}

              <div className="deploy-evidence-grid">
                <article className="deploy-console-card">
                  <div className="deploy-console-card__head">
                    <div>
                      <span className="card-kicker">Execution stream</span>
                      <strong>{latestDeployment ? getFriendlyDeploymentSummary(latestDeployment) ?? latestDeployment.summary : "No run has produced execution evidence yet."}</strong>
                    </div>
                    <div className="deploy-log-filter-row">
                      {(["all", "errors", "warnings", "terraform"] as DeployLogFilter[]).map((filter) => (
                        <button
                          key={filter}
                          type="button"
                          className={`deploy-log-filter ${deployLogFilter === filter ? "active" : ""}`}
                          onClick={() => setDeployLogFilter(filter)}
                        >
                          {filter}
                        </button>
                      ))}
                    </div>
                  </div>
                  {latestDeployment ? (
                    visibleLogs.length ? (
                      <div className="deploy-console-stream">
                        {visibleLogs.map((line, index) => {
                          const tone = classifyLogLine(line);
                          return (
                            <div key={`${line}-${index}`} className={`deploy-console-line deploy-console-line--${tone}`}>
                              <span className="deploy-console-line__tone">{tone}</span>
                              <code>{line}</code>
                            </div>
                          );
                        })}
                      </div>
                    ) : (
                      <p className="muted">No log lines match the current filter.</p>
                    )
                  ) : (
                    <p className="muted">Run a preview or prepare the approval gate to start building live execution evidence.</p>
                  )}
                </article>

                <div className="deploy-evidence-stack">
                  <details className="assistant-details deploy-drawer-card">
                    <summary>Terraform validation notes</summary>
                    <ul className="bullet-list">{activePlan.terraformDraft.validationNotes.map((item) => <li key={item}>{item}</li>)}</ul>
                  </details>
                  <details className="assistant-details deploy-drawer-card">
                    <summary>Workflow preview</summary>
                    <pre className="assistant-code">{activePlan.deploymentPlan.workflowYaml}</pre>
                  </details>
                  <details className="assistant-details deploy-drawer-card">
                    <summary>AWS launch helper</summary>
                    {renderInlineHelperCard("deploy")}
                  </details>
                </div>
              </div>
            </div>
          ) : null}
        </section>
      </section>
    );
  }

  function renderOperateStage() {
    if (!activePlan) return <EmptyStage title="Nothing to monitor yet" detail="Once a plan exists, this screen will show the operations, health, and recovery view." actionLabel="Go to plan" onAction={() => setActiveStage("review")} />;
    return (
      <section className="assistant-stage-shell cmd-stage">
        <div className="assistant-tile-grid assistant-tile-grid-wide">
          <Tile label="Availability" value={activePlan.governanceReport.failedCount === 0 ? "Guarded" : "Needs review"} detail="This is a quick view of the current guardrail health for the plan." />
          <Tile label="Latency" value={activePlan.observabilityPlan.serviceLevelObjectives[0] ?? "Baseline pending"} detail="The platform uses these SLOs and checks to track runtime health." />
          <Tile label="Error watch" value={activePlan.observabilityPlan.alerts.length ? `${activePlan.observabilityPlan.alerts.length} alert rules` : "No rules yet"} detail="This is how the system will look for failures and abnormal behavior." />
          <Tile label="Cost drift" value={activePlan.costEstimate.recommendations.length ? `${activePlan.costEstimate.recommendations.length} watchpoints` : "Stable"} detail="These are the FinOps moves the platform is watching after launch." />
        </div>

        <div className="command-grid command-grid--operate">
          <article className="panel assistant-operate-card">
            <div className="panel-head">
              <div>
                <span className="card-kicker">Signals and events</span>
                <h3>What the platform will watch live</h3>
              </div>
              <span className="pill">health</span>
            </div>
            <ul className="bullet-list">{activePlan.observabilityPlan.serviceLevelObjectives.map((item) => <li key={item}>{item}</li>)}{activePlan.observabilityPlan.alerts.map((item) => <li key={item}>{item}</li>)}</ul>
            <details className="assistant-details">
              <summary>Recent deployment history in this workspace</summary>
              {deploymentRuns.length ? <ul className="bullet-list">{deploymentRuns.slice(0, 5).map((run) => <li key={run.id}>{getFriendlyDeploymentSummary(run) ?? run.summary} - {run.status}</li>)}</ul> : <p className="muted">No deployment runs have been recorded yet.</p>}
            </details>
          </article>
          <article className="panel assistant-operate-card">
            <div className="panel-head">
              <div>
                <span className="card-kicker">Recommendations</span>
                <h3>What the platform can improve or recover</h3>
              </div>
              <span className="pill strong">guided</span>
            </div>
            <ul className="bullet-list">{activePlan.controlLoopPlan.remediationActions.map((item) => <li key={item}>{item}</li>)}{activePlan.controlLoopPlan.safetyGuards.map((item) => <li key={item}>{item}</li>)}</ul>
            <details className="assistant-details">
              <summary>Auto-recovery and incident automation</summary>
              <ul className="bullet-list">{activePlan.controlLoopPlan.eventSources.map((item) => <li key={item}>{item}</li>)}{activePlan.observabilityPlan.incidentAutomation.map((item) => <li key={item}>{item}</li>)}</ul>
            </details>
          </article>
        </div>

        <section className="panel assistant-benchmark-card">
          <div className="panel-head">
            <div>
              <span className="card-kicker">Quality checks</span>
              <h3>Benchmark the planning engine</h3>
            </div>
            <button type="button" onClick={() => void handleRunBenchmark()} disabled={busyAction !== null || !operatorReady}>{busyAction === "benchmark" ? "Running..." : "Run benchmark"}</button>
          </div>
          <div className="assistant-tile-grid assistant-tile-grid-wide">
            <Tile label="Benchmark cases" value={`${evaluationCases.length}`} detail="Saved example scenarios used to compare planning quality." />
            <Tile label="Pass rate" value={benchmarkPassRate} detail="Higher means the planner is staying closer to expected outcomes." />
            <Tile label="Latest run" value={evaluationRun ? `${evaluationRun.passedCases}/${evaluationRun.totalCases}` : "Not run yet"} detail="Run this after major changes to the planner or knowledge base." />
            <Tile label="Mode" value={systemProfile?.cloudMutationEnabled ? "Live deploy" : "Safe review"} detail="This tells you whether the platform can deploy or only prepare a plan." />
          </div>
        </section>
      </section>
    );
  }

  function renderAssistantDock() {
    const decisionTrace = activePlan ? buildDecisionTrace(activePlan) : [];
    const agentTabs = [
      { id: "chat", label: "Chat" },
      { id: "reasoning", label: "Reasoning" },
      { id: "context", label: "Context" },
      { id: "actions", label: "Actions" },
    ] as const;
    const liveState = busyAction ? "Thinking" : approvalGate ? "Waiting" : error ? "Needs input" : "Live";
    const focusLabel = currentFocus === "plan" ? "Reviewing the validated plan" : labelize(currentFocus);
    const railHeadline = assistantBusyCopy ?? latestEvent?.message ?? assistantConversation?.summary ?? "The co-pilot is ready for the next instruction.";
    const reasoningFeed = buildDeployReasoningFeed({
      approvalGate: Boolean(approvalGate),
      awsContext,
      latestDeployment,
      busyAction,
      canApplyDeployment,
      activePlan,
    });
    const activityTone = busyAction ? "live" : approvalGate ? "warning" : error ? "danger" : "reasoning";
    const contextCards = [
      { label: "Mission", value: workloadName || "Untitled app", detail: assistantConversation?.summary ?? "The co-pilot will summarize the mission here as it learns more." },
      { label: "AWS", value: awsContext?.status ?? "Not checked", detail: awsContext ? `Account ${awsContext.accountId ?? "unknown"} in ${(awsContext.regions.length ? awsContext.regions : activePlan?.blueprint.regions ?? []).join(" / ")}.` : "AWS context has not been checked yet." },
      { label: "Plan", value: activePlan ? "Validated" : "Not ready", detail: activePlan ? activePlan.planSummary : "No validated plan is available yet." },
      { label: "Launch", value: latestDeployment ? deploymentStatusMeta(latestDeployment.status).label : approvalGate ? "Awaiting approval" : "Idle", detail: getFriendlyDeploymentSummary(latestDeployment) ?? "No deployment run is active yet." },
    ];

    return (
      <aside className="panel agent-rail">
        <div className="agent-rail__header">
          <div className="agent-rail__identity">
            <div className={`agent-signal ${busyAction ? "busy" : approvalGate ? "waiting" : ""}`} aria-hidden="true">
              <span className="agent-signal__core" />
              <span className="agent-signal__ring agent-signal__ring--one" />
              <span className="agent-signal__ring agent-signal__ring--two" />
            </div>
            <div className="agent-rail__identity-copy">
              <span className="card-kicker">Persistent co-pilot</span>
              <h3>Agent Copilot</h3>
              <p>{railHeadline}</p>
            </div>
            <div className="agent-rail__presence">
              <span className={`agent-live-indicator agent-live-indicator--${activityTone}`}>{liveState}</span>
              <span className="agent-focus-chip">{focusLabel}</span>
            </div>
          </div>

          <div className="agent-rail__activity">
            <span className="card-kicker">Live backend activity</span>
            <strong>{busyAction ? railHeadline : approvalGate ? "The deployment flow is paused at the approval boundary." : "The copilot is watching the workspace and waiting for the next instruction."}</strong>
          </div>

          <div className="agent-rail__tabs">
            {agentTabs.map((tab) => (
              <button key={tab.id} type="button" className={`agent-tab ${agentRailTab === tab.id ? "active" : ""}`} onClick={() => setAgentRailTab(tab.id)}>
                {tab.label}
              </button>
            ))}
          </div>
        </div>

        <div className="agent-rail__body">
          {agentRailTab === "chat" ? (
            <div className="agent-pane agent-pane--chat">
              <div className="agent-pane__status-row">
                {repoContext ? <span className="assistant-mini-pill live">Analyzed repo</span> : null}
                {awsContext ? <span className="assistant-mini-pill">AWS {awsContext.status}</span> : null}
                {approvalGate ? <span className="assistant-mini-pill backup">Approval required</span> : null}
              </div>
              <div className="agent-chat-stream">
                {agentRailMessages.length ? agentRailMessages.map((turn) => {
                  const turnProvider = String(turn.metadata.provider ?? "");
                  const turnModel = String(turn.metadata.model ?? "");
                  const turnError = String(turn.metadata.error ?? "");
                  return (
                    <article className={`assistant-chat-bubble ${turn.role}`} key={turn.id}>
                      <div className="assistant-chat-bubble__top">
                        <span className="assistant-chat-role">{turn.role}</span>
                        {turn.role !== "user" ? (
                          <div className="assistant-chat-bubble__actions">
                            {turnProvider ? <span className={`assistant-mini-pill ${turnProvider.startsWith("openai") ? "live" : "backup"}`}>{turnProvider.startsWith("openai") ? "OpenAI" : "Backup"}</span> : null}
                            {turnModel ? <span className="assistant-mini-pill">{turnModel}</span> : null}
                            {turn.role === "assistant" ? (
                              <button type="button" className="assistant-icon-button" onClick={() => void handlePlayMessage(turn.id, turn.body)} disabled={playingMessageId !== null && playingMessageId !== turn.id} title="Play spoken response">
                                {playingMessageId === turn.id ? "Playing..." : "Play voice"}
                              </button>
                            ) : null}
                          </div>
                        ) : null}
                      </div>
                      <strong>{turn.title}</strong>
                      <p>{turn.body}</p>
                      {turnError ? <small className="assistant-inline-note">Recovered with a backup path: {turnError}</small> : null}
                    </article>
                  );
                }) : (
                  <article className="assistant-chat-bubble assistant">
                    <span className="assistant-chat-role">assistant</span>
                    <strong>Ready when you are</strong>
                    <p>Start by telling me what your app does. I will stay with you from source intake through deployment and operations.</p>
                  </article>
                )}
              </div>
            </div>
          ) : null}

          {agentRailTab === "reasoning" ? (
            <div className="agent-pane agent-pane--reasoning">
              <div className="agent-reasoning-list">
                {reasoningFeed.map((item) => (
                  <article key={item.title} className={`agent-reasoning-item ${item.state}`}>
                    <span className={`deploy-icon deploy-icon--${item.state === "blocked" ? "danger" : item.state === "completed" ? "success" : item.state === "active" ? "live" : "reasoning"}`} aria-hidden="true">{item.icon}</span>
                    <div>
                      <strong>{item.title}</strong>
                      <p>{item.detail}</p>
                    </div>
                    <span className={`deploy-state-chip deploy-state-chip--${item.state === "blocked" ? "danger" : item.state === "completed" ? "success" : item.state === "active" ? "live" : "idle"}`}>{item.state}</span>
                  </article>
                ))}
              </div>
              {decisionTrace.length ? (
                <details className="assistant-details agent-drawer-card">
                  <summary>Open decision trace</summary>
                  <div className="assistant-trace-list">
                    {decisionTrace.slice(0, 5).map((item, index) => (
                      <article key={`${item.title}-${index}`} className="assistant-trace-item">
                        <span className="assistant-trace-item__index">0{index + 1}</span>
                        <div>
                          <strong>{item.title}</strong>
                          <p>{item.detail}</p>
                        </div>
                      </article>
                    ))}
                  </div>
                </details>
              ) : null}
            </div>
          ) : null}

          {agentRailTab === "context" ? (
            <div className="agent-pane agent-pane--context">
              <div className="agent-context-grid">
                {contextCards.map((card) => (
                  <article key={card.label} className="agent-context-card">
                    <span>{card.label}</span>
                    <strong>{card.value}</strong>
                    <p>{card.detail}</p>
                  </article>
                ))}
              </div>
            </div>
          ) : null}

          {agentRailTab === "actions" ? (
            <div className="agent-pane agent-pane--actions">
              <div className="agent-action-grid">
                <button type="button" onClick={() => { setActiveStage("intake"); void handleRepoInspection(); }} disabled={busyAction !== null || !operatorReady || (!repoUrl && !localPath)}>Inspect source</button>
                <button type="button" onClick={() => void handleCreatePlan()} disabled={!canCreatePlan || busyAction !== null || !operatorReady}>{activePlan ? "Refresh plan" : "Create plan"}</button>
                <button type="button" className="button-ghost" onClick={() => void handleAwsTest()} disabled={busyAction !== null || !operatorReady}>Check AWS</button>
                <button type="button" className="button-ghost" onClick={() => void handlePrepareAwsSetup()} disabled={busyAction !== null || !operatorReady}>AWS setup help</button>
                <button type="button" className="button-ghost" onClick={() => void handleCreateDeployment("plan")} disabled={busyAction !== null || !operatorReady || !session}>Preview deploy</button>
                {approvalGate ? <button type="button" className="button-accent" onClick={() => void handleApproveDeployment()} disabled={busyAction !== null || !operatorReady}>{busyAction === "deploy-apply" ? "Sending approval..." : "Approve deploy"}</button> : <button type="button" className="button-accent" onClick={() => void handleCreateDeployment("apply")} disabled={busyAction !== null || !operatorReady || !session || !canApplyDeployment}>Deploy to AWS</button>}
                {session && activePlan ? <button type="button" className="button-ghost" onClick={() => void downloadTerraformBundle(session.id)}>Download bundle</button> : null}
                <button type="button" className="button-ghost" onClick={() => setDeployEvidenceOpen((current) => !current)}>{deployEvidenceOpen ? "Hide evidence" : "Open evidence"}</button>
              </div>
            </div>
          ) : null}
        </div>

        <div className="agent-rail__composer">
          {agentRailTab === "chat" ? (
            <>
              <div className="assistant-prompt-row">{stageSuggestions.map((suggestion) => <button key={suggestion} type="button" className="assistant-suggestion" onClick={() => setChatInput(suggestion)}>{suggestion}</button>)}</div>
              <label className="assistant-dock__composer"><span>Your message</span><textarea rows={4} value={chatInput} onChange={(event) => setChatInput(event.target.value)} placeholder={focusPlaceholders[currentFocus] ?? "Type your reply here"} /></label>
              <div className="assistant-actions assistant-actions--dock"><button type="button" onClick={() => void handleChatSubmit()} disabled={!chatInput.trim() || busyAction !== null || !operatorReady}>{busyAction === "chat" ? "Sending..." : "Send"}</button><button type="button" className="button-ghost" onClick={() => void handleChatSubmit("skip")} disabled={busyAction !== null || !operatorReady}>Skip</button><button type="button" className={`button-ghost ${isRecording ? "recording" : ""}`} onClick={() => void handleVoiceRecord()} disabled={busyAction !== null || !operatorReady}>{isRecording ? "Stop voice" : busyAction === "voice" ? "Transcribing..." : "Voice"}</button><button type="button" className="button-accent" onClick={() => void handleCreatePlan()} disabled={!canCreatePlan || busyAction !== null || !operatorReady}>{busyAction === "session" ? "Creating..." : activePlan ? "Refresh plan" : "Create plan"}</button></div>
            </>
          ) : (
            <div className="agent-rail__footer-shell">
              <div className="agent-rail__footer-note">
                <span className={`agent-live-indicator agent-live-indicator--${activityTone}`}>{liveState}</span>
                <p>{busyAction ? railHeadline : currentOperatorTask ? currentOperatorTask.detail : approvalGate ? "The deployment flow is paused until you approve it." : "Use Chat when you want to change the plan or ask the copilot for the next move."}</p>
              </div>
              <div className="assistant-actions assistant-actions--dock">
                <button type="button" className="button-ghost" onClick={() => setAgentRailTab("chat")}>Open chat</button>
                {currentOperatorTask?.primaryAction ? (
                  <button type="button" className="button-accent" onClick={() => void handleOperatorTaskAction(currentOperatorTask.primaryAction?.action)} disabled={busyAction !== null || !operatorReady}>{busyAction === "deploy-apply" ? "Sending approval..." : currentOperatorTask.primaryAction.label}</button>
                ) : approvalGate ? <button type="button" className="button-accent" onClick={() => void handleApproveDeployment()} disabled={busyAction !== null || !operatorReady}>{busyAction === "deploy-apply" ? "Sending approval..." : "Approve deploy"}</button> : <button type="button" className="button-ghost" onClick={() => setActiveStage("deploy")}>Open deploy</button>}
              </div>
            </div>
          )}
        </div>
      </aside>
    );
  }

  async function handleOperatorTaskAction(action?: OperatorTaskAction): Promise<void> {
    if (!action) return;
    switch (action) {
      case "open-chat":
        setAgentRailTab("chat");
        return;
      case "create-plan":
        await handleCreatePlan();
        return;
      case "check-aws":
        await handleAwsTest();
        return;
      case "open-aws-help":
        setActiveStage(activePlan ? "deploy" : "intake");
        await handlePrepareAwsSetup();
        return;
      case "preview-deploy":
        setActiveStage("deploy");
        await handleCreateDeployment("plan");
        return;
      case "approve-deploy":
        setActiveStage("deploy");
        await handleApproveDeployment();
        return;
      case "open-evidence":
        setActiveStage("deploy");
        setDeployEvidenceOpen(true);
        setDeployLogFilter("errors");
        return;
      case "open-deploy":
        setActiveStage("deploy");
        return;
      default:
        return;
    }
  }

  function renderStage() {
    switch (activeStage) {
      case "overview": return renderOverviewStage();
      case "intake": return renderIntakeStage();
      case "review": return renderReviewStage();
      case "deploy": return renderDeployStage();
      case "operate": return renderOperateStage();
      default: return renderOverviewStage();
    }
  }

  const workspaceSignal = assistantBusyCopy ?? latestEvent?.message ?? getFriendlyDeploymentSummary(latestDeployment) ?? assistantConversation?.summary ?? "Waiting for the next instruction.";
  const readinessLabel = canApplyDeployment ? "Ready to launch" : activePlan ? "Plan under review" : repoContext ? "Source analyzed" : "Awaiting mission brief";

  return (
    <div className="command-shell">
      <aside className="command-shell__nav">
        <div className="mission-brand">
          <div className="mission-brand__signal" aria-hidden="true">
            <span className="mission-brand__signal-core" />
            <span className="mission-brand__signal-ring mission-brand__signal-ring--one" />
            <span className="mission-brand__signal-ring mission-brand__signal-ring--two" />
          </div>
          <div className="mission-brand__copy">
            <span className="card-kicker">Autocloud</span>
            <h1>Intelligent deployment command center</h1>
            <p>One workspace for AWS planning, validation, launch control, and post-deploy operations.</p>
          </div>
        </div>

        <div className="mission-project">
          <div className="mission-project__header">
            <span className="card-kicker">Current mission</span>
            <span className="pill">{readinessLabel}</span>
          </div>
          <strong>{workloadName || "Untitled app"}</strong>
          <p>{activePlan ? activePlan.planSummary : assistantConversation?.summary ?? "No validated plan yet. Start by briefing the platform and connecting the source."}</p>
          <div className="mission-project__meta">
            <span className="mission-health-chip">AWS {awsContext?.status ?? "not checked"}</span>
            <span className="mission-health-chip">Assistant {assistantMode.label}</span>
          </div>
        </div>

        <nav className="mission-nav" aria-label="Mission stages">
          {workflowStages.map((stage, index) => <StepCard key={stage.id} stage={stage} index={index} state={getStageState(stage.id)} active={activeStage === stage.id} onSelect={setActiveStage} />)}
        </nav>

        <div className="mission-health">
          <div className="mission-health__row"><span>Environment</span><strong>{systemProfile?.cloudMutationEnabled ? "Launch enabled" : "Review only"}</strong></div>
          <div className="mission-health__row"><span>Plan</span><strong>{statusLabel(latestStatus)}</strong></div>
          <div className="mission-health__row"><span>Assistant</span><strong>{assistantMode.label}</strong></div>
          <div className="mission-health__row"><span>Confidence</span><strong>{operatorConfidence ? formatPercent(operatorConfidence) : "Pending"}</strong></div>
        </div>

        <div className="mission-rail__footer">
          <button type="button" className="button-accent" onClick={() => setActiveStage(activePlan ? "deploy" : "intake")}>
            {activePlan ? "Open deploy workspace" : "Start source intake"}
          </button>
          {session && activePlan ? <button type="button" className="button-ghost" onClick={() => void downloadTerraformBundle(session.id)}>Download plan bundle</button> : null}
          {systemProfile?.authMode === "oidc" && !user ? <div className="auth-block"><p className="muted">Sign in with Google to unlock planning, AWS setup, and deployment controls.</p><div ref={googleButtonRef} /></div> : systemProfile?.authMode === "oidc" ? <button type="button" className="button-ghost" onClick={handleSignOut}>Sign out</button> : null}
        </div>
      </aside>

      <main className="command-shell__workspace">
        <header className="workspace-commandbar panel">
          <div className="workspace-commandbar__main">
            <span className="card-kicker">{activeStageMeta.label}</span>
            <h2>{activeStageMeta.title}</h2>
            <p>{activeStageMeta.detail}</p>
            <div className="workspace-commandbar__chips">
              <span className="assistant-status-pill"><span>App</span><strong>{workloadName || "Untitled app"}</strong></span>
              <span className="assistant-status-pill"><span>AWS</span><strong>{awsContext?.status ?? "Not checked"}</strong></span>
              <span className="assistant-status-pill"><span>Plan</span><strong>{statusLabel(latestStatus)}</strong></span>
              <span className="assistant-status-pill"><span>Assistant</span><strong>{assistantMode.label}</strong></span>
            </div>
          </div>
          <div className={`workspace-commandbar__signal ${currentOperatorTask ? `workspace-commandbar__signal--${currentOperatorTask.tone}` : ""}`}>
            <span className="card-kicker">{currentOperatorTask ? "Current action request" : "Current system signal"}</span>
            <strong>{currentOperatorTask ? currentOperatorTask.title : workspaceSignal}</strong>
            <p>{currentOperatorTask ? currentOperatorTask.detail : "The workspace stays focused on the current decision, while the agent keeps the deeper context one click away."}</p>
            {currentOperatorTask?.steps.length ? (
              <ul className="plain-list compact-list operator-task-list">
                {currentOperatorTask.steps.slice(0, 3).map((step) => <li key={step}><span>{step}</span></li>)}
              </ul>
            ) : null}
            {currentOperatorTask ? (
              <div className="operator-task-actions">
                {currentOperatorTask.primaryAction ? (
                  <button
                    type="button"
                    className="button-accent"
                    onClick={() => void handleOperatorTaskAction(currentOperatorTask.primaryAction?.action)}
                    disabled={busyAction !== null || !operatorReady}
                  >
                    {currentOperatorTask.primaryAction.label}
                  </button>
                ) : null}
                {currentOperatorTask.secondaryAction ? (
                  <button
                    type="button"
                    className="button-ghost"
                    onClick={() => void handleOperatorTaskAction(currentOperatorTask.secondaryAction?.action)}
                    disabled={busyAction !== null || !operatorReady}
                  >
                    {currentOperatorTask.secondaryAction.label}
                  </button>
                ) : null}
              </div>
            ) : null}
          </div>
        </header>
        {error ? <div className="error-banner">{error}</div> : null}
        {renderStage()}
      </main>

      <div className="command-shell__agent">
        {renderAssistantDock()}
      </div>
    </div>
  );
}




















