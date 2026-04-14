from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from .models import ArchitectureBlueprint, ComplianceInference, RequirementSpec, SecurityFinding


DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "compliance_catalog.json"


@lru_cache(maxsize=1)
def _load_catalog() -> dict:
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


def _append_entry(
    findings: list[SecurityFinding],
    inferences: list[ComplianceInference],
    entry: dict,
) -> None:
    findings.append(
        SecurityFinding(
            severity=entry["severity"],
            title=entry["title"],
            detail=entry["detail"],
            recommendation=entry["recommendation"],
        )
    )
    inferences.append(
        ComplianceInference(
            framework=entry["framework"],
            control=entry["control"],
            inference=entry["inference"],
            enforced=True,
        )
    )


def _dedupe_findings(findings: list[SecurityFinding]) -> list[SecurityFinding]:
    unique: list[SecurityFinding] = []
    seen: set[tuple[str, str]] = set()
    for item in findings:
        key = (item.title, item.detail)
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def _dedupe_inferences(inferences: list[ComplianceInference]) -> list[ComplianceInference]:
    unique: list[ComplianceInference] = []
    seen: set[tuple[str, str]] = set()
    for item in inferences:
        key = (item.framework, item.control)
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def infer_security_and_compliance(
    requirements: RequirementSpec,
    blueprint: ArchitectureBlueprint,
) -> tuple[list[SecurityFinding], list[ComplianceInference]]:
    catalog = _load_catalog()
    findings: list[SecurityFinding] = []
    inferences: list[ComplianceInference] = []

    for entry in catalog.get("baseline", []):
        _append_entry(findings, inferences, entry)

    if blueprint.network_profile == "multi-region-active-active":
        findings.append(
            SecurityFinding(
                severity="medium",
                title="High-complexity resilience posture",
                detail="Active-active multi-region architectures increase routing, replication, and state consistency complexity.",
                recommendation="Use this profile only when your recovery and latency targets justify the added operational surface area.",
            )
        )

    if requirements.cache_required and not blueprint.cache_service:
        findings.append(
            SecurityFinding(
                severity="medium",
                title="Cache expectation mismatch",
                detail="The workload signals low-latency or bursty behavior, but no cache layer is present in the final blueprint.",
                recommendation="Review cache needs or tighten latency expectations.",
            )
        )

    if requirements.auth_required and "aws_iam" not in blueprint.security_services:
        findings.append(
            SecurityFinding(
                severity="high",
                title="Identity boundary missing",
                detail="The workload requires authenticated access, but the blueprint summary does not include a managed identity boundary.",
                recommendation="Retain IAM, federated SSO, and workload-scoped roles as part of the default security posture.",
            )
        )

    if requirements.compliances and "aws_cloudtrail" not in blueprint.security_services:
        findings.append(
            SecurityFinding(
                severity="high",
                title="Compliance audit trail gap",
                detail="The workload declares a compliance framework, but the blueprint summary does not show durable audit coverage.",
                recommendation="Retain CloudTrail and protected logging for regulated environments.",
            )
        )

    if "aws_xray" not in blueprint.observability_services:
        findings.append(
            SecurityFinding(
                severity="medium",
                title="Reduced observability coverage",
                detail="The refreshed plan removes part of the tracing baseline, which lowers cost but also reduces the platform's ability to diagnose production issues quickly.",
                recommendation="Keep distributed tracing for production workloads unless you intentionally accept a lower observability posture.",
            )
        )

    for framework in requirements.compliances:
        for entry in catalog.get(framework, []):
            _append_entry(findings, inferences, entry)

    if any(framework in requirements.compliances for framework in ["PCI-DSS", "HIPAA", "GDPR"]) and "aws_waf" not in blueprint.security_services:
        findings.append(
            SecurityFinding(
                severity="high",
                title="Public edge protection requires review",
                detail="The selected framework scope includes data sensitivity that usually warrants a managed application edge policy.",
                recommendation="Review WAF, bot protection, and rate limiting before exposing the workload publicly.",
            )
        )

    if "GDPR" in requirements.compliances and not any(region.startswith("eu-") for region in requirements.regions):
        findings.append(
            SecurityFinding(
                severity="medium",
                title="GDPR regional placement assumption",
                detail="The workload references GDPR but does not currently target an EU region in the requirement envelope.",
                recommendation="Confirm data residency, transfer, and controller-processor obligations before production rollout.",
            )
        )

    if "HIPAA" in requirements.compliances and not requirements.auth_required:
        findings.append(
            SecurityFinding(
                severity="high",
                title="HIPAA workload missing explicit auth requirement",
                detail="HIPAA-regulated systems should not rely on anonymous access assumptions.",
                recommendation="Require strong authentication, auditable access, and role-scoped sessions for HIPAA environments.",
            )
        )

    return _dedupe_findings(findings), _dedupe_inferences(inferences)

