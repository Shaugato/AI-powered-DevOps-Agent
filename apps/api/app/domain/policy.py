from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from .models import (
    ArchitectureBlueprint,
    ComplianceInference,
    ControlLoopPlan,
    CostEstimate,
    DeploymentPlan,
    GovernanceReport,
    ObservabilityPlan,
    PolicyCheck,
    RepoContext,
    RequirementSpec,
)


DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "standards_catalog.json"


@lru_cache(maxsize=1)
def _load_catalog() -> list[dict]:
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


def _status_weight(status: str) -> float:
    return {"pass": 1.0, "warning": 0.6, "fail": 0.0}.get(status, 0.0)


def _make_check(entry: dict, status: str, detail: str, recommendation: str, evidence: list[str]) -> PolicyCheck:
    return PolicyCheck(
        id=entry["id"],
        framework=entry["framework"],
        pillar=entry["pillar"],
        title=entry["title"],
        status=status,
        severity=entry["severity"],
        detail=detail,
        recommendation=recommendation,
        source_uri=entry["uri"],
        evidence=evidence,
    )


def evaluate_governance(
    requirements: RequirementSpec,
    repo_context: RepoContext | None,
    blueprint: ArchitectureBlueprint,
    cost_estimate: CostEstimate,
    compliance_inferences: list[ComplianceInference],
    deployment_plan: DeploymentPlan,
    observability_plan: ObservabilityPlan,
    control_loop_plan: ControlLoopPlan,
) -> GovernanceReport:
    catalog = {entry["id"]: entry for entry in _load_catalog()}
    checks: list[PolicyCheck] = []

    controlled_ingress = "aws_cloudfront" in blueprint.delivery_services and (
        "aws_alb" in blueprint.delivery_services or blueprint.compute_service in {"aws_lambda", "aws_s3_static_site"} or "aws_s3" in blueprint.delivery_services
    )
    checks.append(
        _make_check(
            catalog["wa-security-controlled-ingress"],
            "pass" if controlled_ingress else "fail",
            "Managed edge and load-balancing boundaries are present for public ingress."
            if controlled_ingress
            else "The blueprint is missing a clear managed ingress boundary for the workload surface.",
            "Retain CloudFront and a managed ingress tier in front of private application or serverless runtimes.",
            [f"delivery:{service}" for service in blueprint.delivery_services],
        )
    )

    encryption_ok = "aws_kms" in blueprint.security_services
    checks.append(
        _make_check(
            catalog["wa-security-encryption"],
            "pass" if encryption_ok else "warning",
            "KMS-backed encryption is present in the security service set."
            if encryption_ok
            else "No explicit KMS-backed encryption service is visible in the blueprint summary.",
            "Include KMS-backed encryption for stateful services, logs, and secret material.",
            [f"security:{service}" for service in blueprint.security_services],
        )
    )

    observability_ok = "aws_cloudwatch" in blueprint.observability_services and "aws_xray" in blueprint.observability_services
    checks.append(
        _make_check(
            catalog["wa-operational-observability"],
            "pass" if observability_ok else "warning",
            "Metrics, logs, and tracing services are present in the observability surface."
            if observability_ok
            else "The observability stack is missing part of the metrics/logs/traces baseline.",
            "Keep CloudWatch and distributed tracing in the default architecture path.",
            [f"observability:{service}" for service in blueprint.observability_services],
        )
    )

    if len(requirements.regions) > 1:
        resilience_ok = blueprint.network_profile in {"multi-region-active-passive", "multi-region-active-active"}
        resilience_status = "pass" if resilience_ok else "fail"
    else:
        resilience_ok = blueprint.network_profile in {"multi-az-private-subnet", "regional-serverless-edge", "edge-static-site"}
        resilience_status = "pass" if resilience_ok else "warning"
    checks.append(
        _make_check(
            catalog["wa-reliability-resilience-fit"],
            resilience_status,
            f"Network profile {blueprint.network_profile} aligns with the declared geography envelope."
            if resilience_status == "pass"
            else f"Network profile {blueprint.network_profile} does not fully align with the declared geography envelope.",
            "Match single-region workloads to multi-AZ designs and multi-region workloads to an explicit DR profile.",
            [f"regions:{','.join(requirements.regions)}", f"network:{blueprint.network_profile}"],
        )
    )

    cost_ok = cost_estimate.total_monthly_usd > 0 and len(cost_estimate.assumptions) >= 3 and len(cost_estimate.line_items) >= 3
    checks.append(
        _make_check(
            catalog["wa-cost-explicit-assumptions"],
            "pass" if cost_ok else "warning",
            f"The cost estimate includes explicit assumptions, service line items, and pricing source '{cost_estimate.pricing_source}'."
            if cost_ok
            else "The cost view is missing enough assumptions or line-item detail to be decision-grade.",
            "Keep advisory cost estimates auditable with assumptions and service-level line items.",
            [f"cost:{cost_estimate.total_monthly_usd}", f"assumptions:{len(cost_estimate.assumptions)}", f"pricing:{cost_estimate.pricing_source}"],
        )
    )

    cache_required = requirements.cache_required or requirements.latency_slo_ms <= 10 or requirements.expected_rps >= 3000
    if cache_required:
        cache_status = "pass" if blueprint.cache_service else "warning"
        cache_detail = (
            "Cache acceleration is present for a low-latency or burst-heavy workload."
            if blueprint.cache_service
            else "The workload signals cache-friendly traffic or latency goals, but the blueprint does not include a cache layer."
        )
    else:
        cache_status = "pass"
        cache_detail = "The workload does not strongly require a cache layer under the current assumptions."
    checks.append(
        _make_check(
            catalog["wa-performance-cache-fit"],
            cache_status,
            cache_detail,
            "Keep Redis in the design when latency or burst handling requires it.",
            [f"cache:{blueprint.cache_service or 'none'}", f"latency:{requirements.latency_slo_ms}", f"rps:{requirements.expected_rps}"],
        )
    )

    runtime_status = "pass"
    runtime_detail = "Blueprint runtime matches the inferred workload packaging and execution model."
    if repo_context and repo_context.packaging_strategy == "docker" and blueprint.compute_service not in {"aws_ecs_fargate", "aws_eks"}:
        runtime_status = "warning"
        runtime_detail = "The repository is docker-packaged, but the selected compute plane is not a managed container path."
    if requirements.runtime_family == "serverless" and blueprint.compute_service not in {"aws_lambda", "aws_s3_static_site"}:
        runtime_status = "warning"
        runtime_detail = "The workload was inferred as serverless, but the compute plane is not a serverless or static-edge path."
    checks.append(
        _make_check(
            catalog["platform-runtime-fit"],
            runtime_status,
            runtime_detail,
            "Keep runtime selection aligned with repository packaging and workload execution style.",
            [f"runtime:{requirements.runtime_family}", f"compute:{blueprint.compute_service}"] + ([f"packaging:{repo_context.packaging_strategy}"] if repo_context else []),
        )
    )

    identity_ok = not requirements.auth_required or "aws_iam" in blueprint.security_services
    checks.append(
        _make_check(
            catalog["platform-identity-boundary"],
            "pass" if identity_ok else "fail",
            "The blueprint retains an identity boundary for authenticated workloads."
            if identity_ok
            else "The workload requires authentication, but the blueprint does not show a managed identity boundary.",
            "Retain IAM roles, federated SSO, and short-lived credentials for operators and workloads.",
            [f"auth_required:{requirements.auth_required}", *[f"security:{service}" for service in blueprint.security_services]],
        )
    )

    control_loop_ok = bool(control_loop_plan.remediation_actions) and bool(control_loop_plan.safety_guards)
    checks.append(
        _make_check(
            catalog["platform-control-loop-safety"],
            "pass" if control_loop_ok else "warning",
            "The platform defines bounded remediation actions and safety guards for automated control loops."
            if control_loop_ok
            else "Event-driven remediation is missing either explicit safety guards or remediation actions.",
            "Keep remediation bounded, auditable, and escalation-aware before enabling unattended execution.",
            [*control_loop_plan.automation_components, *control_loop_plan.safety_guards],
        )
    )

    framework_status = "pass"
    framework_detail = "All declared compliance frameworks are mapped to concrete control inferences."
    if requirements.compliances:
        mapped_frameworks = {item.framework for item in compliance_inferences}
        missing_frameworks = [framework for framework in requirements.compliances if framework not in mapped_frameworks]
        if missing_frameworks:
            framework_status = "fail"
            framework_detail = f"The following declared frameworks do not yet have explicit control mappings: {', '.join(missing_frameworks)}."
    checks.append(
        _make_check(
            catalog["framework-coverage"],
            framework_status,
            framework_detail,
            "Extend the compliance catalog or refine requirement extraction until each named framework maps to explicit controls.",
            [f"framework:{item.framework}/{item.control}" for item in compliance_inferences],
        )
    )

    if "PCI-DSS" in requirements.compliances:
        pci_ok = "aws_waf" in blueprint.security_services and any(item.framework == "PCI-DSS" for item in compliance_inferences)
        checks.append(
            _make_check(
                catalog["pci-edge-protection"],
                "pass" if pci_ok else "fail",
                "PCI-scoped workload includes edge protection and compliance control inferences."
                if pci_ok
                else "PCI-scoped workload is missing either WAF coverage or framework-specific control mapping.",
                "Retain AWS WAF and explicit PCI control mappings for public cardholder-facing services.",
                [f"security:{service}" for service in blueprint.security_services] + [f"control:{item.control}" for item in compliance_inferences if item.framework == "PCI-DSS"],
            )
        )

    if "HIPAA" in requirements.compliances:
        hipaa_ok = any(item.framework == "HIPAA" for item in compliance_inferences) and "aws_cloudtrail" in blueprint.security_services
        checks.append(
            _make_check(
                catalog["hipaa-access-audit"],
                "pass" if hipaa_ok else "warning",
                "HIPAA-related access and audit controls are represented in the advisory output."
                if hipaa_ok
                else "HIPAA scope is declared, but the advisory output is missing either control mappings or durable audit coverage.",
                "Retain access logging, federated identity, and transmission security controls for HIPAA systems.",
                [f"control:{item.control}" for item in compliance_inferences if item.framework == "HIPAA"],
            )
        )

    if "GDPR" in requirements.compliances:
        gdpr_ok = any(item.framework == "GDPR" for item in compliance_inferences)
        checks.append(
            _make_check(
                catalog["gdpr-processing-security"],
                "pass" if gdpr_ok else "warning",
                "GDPR secure-processing controls are represented in the advisory output."
                if gdpr_ok
                else "GDPR scope is declared, but the advisory output does not yet show explicit secure-processing mappings.",
                "Document regional placement, encryption, and retention assumptions for GDPR workloads.",
                [f"regions:{','.join(requirements.regions)}", *[f"control:{item.control}" for item in compliance_inferences if item.framework == "GDPR"]],
            )
        )

    if "NIST-CSF" in requirements.compliances:
        nist_ok = bool(observability_plan.alerts) and bool(control_loop_plan.escalation_policy)
        checks.append(
            _make_check(
                catalog["nist-detect-respond"],
                "pass" if nist_ok else "warning",
                "Detection, response, and escalation controls are represented in telemetry and control-loop planning."
                if nist_ok
                else "NIST-CSF scope is declared, but detect/respond artifacts are still too thin.",
                "Retain alerting, incident automation, and escalation policy artifacts for NIST-aligned deployments.",
                [*observability_plan.alerts, *control_loop_plan.escalation_policy],
            )
        )

    if "CIS-AWS" in requirements.compliances:
        cis_ok = "aws_cloudtrail" in blueprint.security_services and "aws_iam" in blueprint.security_services
        checks.append(
            _make_check(
                catalog["cis-logging-identity"],
                "pass" if cis_ok else "warning",
                "Account-level logging and identity guardrails are represented in the blueprint."
                if cis_ok
                else "CIS-AWS scope is declared, but account-level logging or identity guardrails are not explicit in the blueprint.",
                "Retain CloudTrail, IAM guardrails, and landing-zone identity protections in the default AWS posture.",
                [f"security:{service}" for service in blueprint.security_services],
            )
        )

    passed_count = len([check for check in checks if check.status == "pass"])
    warning_count = len([check for check in checks if check.status == "warning"])
    failed_count = len([check for check in checks if check.status == "fail"])
    overall_score = round(sum(_status_weight(check.status) for check in checks) / max(len(checks), 1), 2)
    profiles_applied = sorted({f"{check.framework}: {check.pillar}" for check in checks})
    summary = (
        f"{passed_count} checks passed, {warning_count} warnings, and {failed_count} failures across {len(profiles_applied)} governance profiles."
    )

    return GovernanceReport(
        summary=summary,
        overall_score=overall_score,
        profiles_applied=profiles_applied,
        passed_count=passed_count,
        warning_count=warning_count,
        failed_count=failed_count,
        checks=checks,
    )
