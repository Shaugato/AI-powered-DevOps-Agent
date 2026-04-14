from __future__ import annotations

from textwrap import dedent

from .models import (
    ArchitectureBlueprint,
    AwsReadOnlyContext,
    ControlLoopPlan,
    DeploymentPlan,
    DeliveryStage,
    ObservabilityPlan,
    RepoContext,
    RequirementSpec,
)


def _ci_provider(repo_context: RepoContext | None) -> str:
    if repo_context and repo_context.ci_provider:
        return repo_context.ci_provider
    return "github-actions"


def _deployment_strategy(requirements: RequirementSpec, blueprint: ArchitectureBlueprint) -> tuple[str, str]:
    if requirements.expected_rps >= 5000 or requirements.bursty_traffic or requirements.latency_slo_ms <= 50:
        return (
            "canary",
            "High-traffic or latency-sensitive workloads benefit from progressive traffic shifting with telemetry-based rollback gates.",
        )
    if requirements.compliances or len(requirements.regions) > 1:
        return (
            "blue-green",
            "Compliance-sensitive or geographically distributed workloads benefit from an isolated parallel release target and instant rollback.",
        )
    return (
        "rolling",
        "The workload fits a lower-risk rolling deployment because operational complexity can stay low without introducing extra environments.",
    )


def _pipeline_stages(strategy: str, ci_provider: str, blueprint: ArchitectureBlueprint) -> list[DeliveryStage]:
    deploy_detail = {
        "canary": "Route an initial 5% of traffic to the new revision, validate metrics and traces, then expand to 20%, 50%, and 100%.",
        "blue-green": "Provision a parallel target environment, warm health checks and smoke tests, then switch ingress when gates pass.",
        "rolling": "Replace tasks gradually while service health checks and error rates remain within tolerance.",
    }[strategy]
    return [
        DeliveryStage("static-analysis", "quality", True, "Run linting, type checks, SAST, dependency audit, and unit tests before build promotion."),
        DeliveryStage("artifact-build", "build", True, "Build the application artifact and container image, then attach provenance and registry metadata."),
        DeliveryStage("terraform-validate", "infrastructure", True, "Validate Terraform syntax, policy guardrails, and drift-safe plan generation before any environment changes."),
        DeliveryStage("deploy", "release", True, deploy_detail),
        DeliveryStage("telemetry-gate", "operations", True, f"Use {', '.join(blueprint.observability_services)} to evaluate error budgets, saturation, and deployment health before promotion."),
        DeliveryStage("rollback", "recovery", True, f"If deployment health degrades, trigger the {strategy} rollback path and retain the last known-good revision in {ci_provider}."),
    ]


def _workflow_yaml(ci_provider: str, blueprint: ArchitectureBlueprint, strategy: str) -> tuple[str, str]:
    workflow_path = ".github/workflows/autocloud-advisory.yml"
    workflow = dedent(
        f"""
        name: autocloud-advisory-release
        on:
          push:
            branches: [main]
          workflow_dispatch:

        jobs:
          quality:
            runs-on: ubuntu-latest
            steps:
              - uses: actions/checkout@v4
              - name: Run quality gates
                run: echo "lint, tests, sast, and dependency checks go here"

          package:
            runs-on: ubuntu-latest
            needs: quality
            steps:
              - uses: actions/checkout@v4
              - name: Build release artifact
                run: echo "build artifact and container image for {blueprint.compute_service}"

          deploy:
            runs-on: ubuntu-latest
            needs: package
            steps:
              - uses: actions/checkout@v4
              - name: Validate Terraform
                run: echo "terraform fmt -check && terraform validate"
              - name: Execute {strategy} rollout
                run: echo "apply {strategy} release controls for {blueprint.compute_service}"
              - name: Evaluate telemetry gate
                run: echo "inspect CloudWatch and tracing signals before full promotion"
        """
    ).strip()
    return workflow_path, workflow if ci_provider == "github-actions" else "workflow generation not implemented for this provider"


def _quality_gates(requirements: RequirementSpec) -> list[str]:
    gates = [
        "Unit, integration, and smoke tests must pass.",
        "SAST and dependency audit must not introduce new high-severity findings.",
        "Terraform validation and policy checks must pass before release promotion.",
        "Governance score must remain above 0.70 for automatic promotion.",
    ]
    if requirements.compliances:
        gates.append("Framework-specific encryption, logging, edge protection, and access controls must remain enforced.")
    return gates


def _rollout_steps(strategy: str) -> list[str]:
    if strategy == "canary":
        return [
            "Deploy the new revision to a small canary slice.",
            "Shift 5% of traffic to the new revision.",
            "Evaluate errors, latency, resource saturation, and traces.",
            "Promote to 20%, 50%, and 100% only if the telemetry gate remains healthy.",
        ]
    if strategy == "blue-green":
        return [
            "Provision the green environment with the new revision.",
            "Run smoke tests and warm health checks against green.",
            "Swap ingress from blue to green when all gates pass.",
            "Keep blue available for immediate rollback until post-release verification completes.",
        ]
    return [
        "Deploy the new revision to a small batch of tasks.",
        "Wait for health checks and baseline telemetry to remain stable.",
        "Continue replacing the remaining tasks until the fleet is fully updated.",
    ]


def _rollback_triggers(requirements: RequirementSpec) -> list[str]:
    triggers = [
        "HTTP 5xx error rate increases beyond baseline.",
        "Latency SLO regression exceeds the advisory threshold.",
        "Deployment health checks or readiness probes fail.",
        "Critical infrastructure validation or policy gates fail post-deploy.",
    ]
    if requirements.cache_required or requirements.bursty_traffic:
        triggers.append("Cache miss amplification or saturation causes abnormal compute pressure.")
    return triggers


def _control_loop_plan(
    requirements: RequirementSpec,
    blueprint: ArchitectureBlueprint,
    aws_context: AwsReadOnlyContext | None,
) -> ControlLoopPlan:
    event_sources = [
        "Amazon EventBridge service health and deployment events.",
        "CloudWatch alarms for error rate, latency, and saturation thresholds.",
        "Application traces and log-derived anomaly signals.",
    ]
    automation_components = [
        "AWS Lambda remediation handlers.",
        "AWS Step Functions rollback and recovery workflows.",
        "Parameterized Terraform or service API actions for bounded remediation.",
    ]
    remediation_actions = [
        f"Scale {blueprint.compute_service} horizontally when saturation persists.",
        "Roll traffic back to the last known-good release when telemetry gates fail.",
        "Quarantine poison messages to a dead-letter path when background worker failures repeat.",
        "Re-evaluate database or cache pressure before escalating to manual intervention.",
    ]
    safety_guards = [
        "Require bounded action scopes tied to the target environment and workload.",
        "Stop automation after repeated unsuccessful remediations.",
        "Record every remediation event with immutable audit context.",
        "Escalate to human approval for destructive or cross-region actions.",
    ]
    escalation_policy = [
        "Create an operator incident when rollback or scale-out fails to stabilize the service.",
        "Require human approval before retrying remediation after the safety threshold is exceeded.",
        "Capture deployment context, AWS inventory, and governance findings in the incident summary.",
    ]
    if len(requirements.regions) > 1:
        remediation_actions.append("Shift ingress toward the healthy region when a regional fault is detected.")
    if aws_context and aws_context.account_id:
        escalation_policy.append(
            f"Scope automated remediations to account {aws_context.account_id} and the discovered environment inventory."
        )
    return ControlLoopPlan(
        event_sources=event_sources,
        automation_components=automation_components,
        remediation_actions=remediation_actions,
        safety_guards=safety_guards,
        escalation_policy=escalation_policy,
    )


def plan_delivery_and_operations(
    requirements: RequirementSpec,
    repo_context: RepoContext | None,
    aws_context: AwsReadOnlyContext | None,
    blueprint: ArchitectureBlueprint,
) -> tuple[DeploymentPlan, ObservabilityPlan, ControlLoopPlan]:
    ci_provider = _ci_provider(repo_context)
    strategy, rationale = _deployment_strategy(requirements, blueprint)
    workflow_path, workflow_yaml = _workflow_yaml(ci_provider, blueprint, strategy)
    deployment_plan = DeploymentPlan(
        ci_provider=ci_provider,
        deployment_strategy=strategy,
        rationale=rationale,
        workflow_path=workflow_path,
        workflow_yaml=workflow_yaml,
        pipeline_stages=_pipeline_stages(strategy, ci_provider, blueprint),
        quality_gates=_quality_gates(requirements),
        rollout_steps=_rollout_steps(strategy),
        rollback_triggers=_rollback_triggers(requirements),
    )

    telemetry_stack = list(dict.fromkeys([*blueprint.observability_services, "aws_cloudtrail", "opentelemetry"]))
    slo_targets = [
        f"API latency should remain under {requirements.latency_slo_ms} ms under normal load.",
        "Deployment error rate should remain within the baseline confidence window.",
        "Availability should align with the selected network resilience posture.",
    ]
    dashboards = [
        "Service overview: latency, traffic, error rate, saturation.",
        "Release view: canary or rollout progression, health checks, and rollback markers.",
        "Data tier view: connection pressure, replication lag, and storage growth.",
    ]
    alerts = [
        "Alert on elevated 5xx error rate relative to baseline.",
        "Alert on sustained latency regression versus the declared SLO.",
        "Alert on compute saturation or runaway scaling behavior.",
        "Alert on database connection exhaustion or replica lag anomalies.",
    ]
    incident_automation = [
        "Capture release marker annotations for each deployment event.",
        "Correlate application logs, traces, and infrastructure signals for rollback decisions.",
        "Open an incident summary with suspected blast radius when critical deployment gates fail.",
    ]
    self_healing = [
        f"Scale {blueprint.compute_service} horizontally when saturation persists.",
        "Re-route traffic to the last known-good revision when release health degrades.",
        "Isolate failing messages to a dead-letter path when background workers are introduced.",
        "Escalate to human review when remediation repeats without restoring service health.",
    ]
    if aws_context and aws_context.account_id:
        self_healing.append(f"Compare remediation decisions against current AWS account posture for account {aws_context.account_id}.")
    runbook_steps = [
        "Confirm whether the incident is isolated to the latest release or affects the baseline service.",
        "Inspect deployment, trace, and infrastructure dashboards together before taking action.",
        "Trigger the rollback path if the release breaches the telemetry gate.",
        "Document the root-cause hypothesis and unresolved ambiguities for the next advisory iteration.",
    ]

    observability_plan = ObservabilityPlan(
        telemetry_stack=telemetry_stack,
        service_level_objectives=slo_targets,
        dashboards=dashboards,
        alerts=alerts,
        incident_automation=incident_automation,
        self_healing_actions=self_healing,
        runbook_steps=runbook_steps,
    )
    control_loop_plan = _control_loop_plan(requirements, blueprint, aws_context)
    return deployment_plan, observability_plan, control_loop_plan
