from __future__ import annotations

from collections import defaultdict
from math import sqrt

from .models import (
    ArchitectureBlueprint,
    ArchitectureComponent,
    AwsReadOnlyContext,
    DecisionAlternative,
    DecisionRecord,
    KnowledgeCitation,
    RepoContext,
    RequirementSpec,
)


COMPUTE_OPTIONS = {
    "aws_s3_static_site": {
        "scores": {"elasticity": 0.98, "operational_simplicity": 0.97, "latency": 0.82, "cost_efficiency": 0.98, "budget_fit": 0.99, "portability": 0.54, "compliance": 0.74, "fit": 0.52},
        "strengths": ["Very low idle cost", "Simple global static delivery", "Strong fit for frontend-heavy workloads"],
        "risks": ["No server-side processing on its own", "Poor fit for stateful or long-lived backend logic"],
    },
    "aws_lambda": {
        "scores": {"elasticity": 0.95, "operational_simplicity": 0.89, "latency": 0.74, "cost_efficiency": 0.92, "budget_fit": 0.93, "portability": 0.42, "compliance": 0.8, "fit": 0.78},
        "strengths": ["Zero idle compute", "Excellent for event-driven or low-duty-cycle APIs"],
        "risks": ["Weaker fit for long-lived connections", "May require API Gateway and redesign for some container-first apps"],
    },
    "aws_ecs_fargate": {
        "scores": {"elasticity": 0.87, "operational_simplicity": 0.82, "latency": 0.8, "cost_efficiency": 0.58, "budget_fit": 0.45, "portability": 0.8, "compliance": 0.86, "fit": 0.9},
        "strengths": ["Managed containers", "Good private networking support", "Strong fit for long-running web services"],
        "risks": ["Higher steady-state cost than static or serverless patterns"],
    },
    "aws_ec2": {
        "scores": {"elasticity": 0.55, "operational_simplicity": 0.45, "latency": 0.82, "cost_efficiency": 0.42, "budget_fit": 0.25, "portability": 0.58, "compliance": 0.76, "fit": 0.52},
        "strengths": ["Kernel-level control", "Legacy compatibility"],
        "risks": ["Highest operational load", "Poor fit for cost-sensitive MVPs"],
    },
    "aws_eks": {
        "scores": {"elasticity": 0.84, "operational_simplicity": 0.4, "latency": 0.82, "cost_efficiency": 0.34, "budget_fit": 0.15, "portability": 0.92, "compliance": 0.8, "fit": 0.66},
        "strengths": ["Kubernetes portability", "Rich deployment controls"],
        "risks": ["Greatest platform complexity for the supported workload class"],
    },
}

DATABASE_OPTIONS = {
    "none": {
        "scores": {"transactional_fit": 0.2, "scale": 0.98, "latency": 0.99, "cost_efficiency": 1.0, "budget_fit": 0.99, "operational_simplicity": 0.98, "compliance": 0.76},
        "strengths": ["No managed database cost", "Simplest operational path when the app is stateless"],
        "risks": ["No durable application datastore is available if the workload later needs persistence"],
    },
    "aws_rds_postgresql": {
        "scores": {"transactional_fit": 0.92, "scale": 0.72, "latency": 0.74, "cost_efficiency": 0.68, "budget_fit": 0.45, "operational_simplicity": 0.85, "compliance": 0.86},
        "strengths": ["Managed relational service", "Strong fit for transactional schemas"],
        "risks": ["Higher fixed baseline than stateless architectures"],
    },
    "aws_aurora_postgresql": {
        "scores": {"transactional_fit": 0.93, "scale": 0.91, "latency": 0.86, "cost_efficiency": 0.48, "budget_fit": 0.22, "operational_simplicity": 0.78, "compliance": 0.88},
        "strengths": ["Higher throughput", "Better fit for larger relational footprints"],
        "risks": ["Highest relational cost baseline"],
    },
    "aws_dynamodb": {
        "scores": {"transactional_fit": 0.55, "scale": 0.95, "latency": 0.93, "cost_efficiency": 0.76, "budget_fit": 0.74, "operational_simplicity": 0.87, "compliance": 0.8},
        "strengths": ["Massive scale", "Low-latency serverless data path"],
        "risks": ["Poor fit for relational joins and classic SQL workloads"],
    },
}

NETWORK_OPTIONS = {
    "edge-static-site": {
        "scores": {"availability": 0.84, "latency": 0.84, "cost_efficiency": 0.97, "budget_fit": 0.99, "complexity": 0.96, "compliance": 0.76},
        "strengths": ["Simple global frontend delivery", "Very low operational overhead"],
        "risks": ["Not suitable for private east-west service networking"],
    },
    "regional-serverless-edge": {
        "scores": {"availability": 0.82, "latency": 0.82, "cost_efficiency": 0.92, "budget_fit": 0.9, "complexity": 0.93, "compliance": 0.78},
        "strengths": ["Good fit for lightweight APIs with edge delivery", "Avoids private subnet overhead"],
        "risks": ["Not ideal for private stateful data tiers"],
    },
    "multi-az-private-subnet": {
        "scores": {"availability": 0.78, "latency": 0.78, "cost_efficiency": 0.78, "budget_fit": 0.62, "complexity": 0.88, "compliance": 0.83},
        "strengths": ["Simple and secure private baseline", "Good default for managed web services"],
        "risks": ["Single-region disaster recovery only"],
    },
    "multi-region-active-passive": {
        "scores": {"availability": 0.9, "latency": 0.86, "cost_efficiency": 0.48, "budget_fit": 0.34, "complexity": 0.66, "compliance": 0.86},
        "strengths": ["Balanced resilience", "Good fit for geo-distributed demand"],
        "risks": ["Higher routing and replication cost"],
    },
    "multi-region-active-active": {
        "scores": {"availability": 0.97, "latency": 0.92, "cost_efficiency": 0.28, "budget_fit": 0.12, "complexity": 0.4, "compliance": 0.82},
        "strengths": ["Strongest availability posture", "Lowest global failover impact"],
        "risks": ["Most complex and expensive consistency model"],
    },
}

FRONTEND_FRAMEWORKS = {"react", "vite", "vue", "svelte", "astro", "angular", "html"}
SERVER_FRAMEWORKS = {"express", "fastify", "koa", "nestjs", "fastapi", "flask", "django", "spring", "laravel", "socket.io", "ws"}
REALTIME_TOKENS = {"socket.io", "ws", "websocket", "websockets", "socketio"}


def _normalize_weights(weights: dict[str, float]) -> dict[str, float]:
    total = sum(weights.values())
    return {key: round(value / total, 3) for key, value in weights.items()}


def _budget_level(requirements: RequirementSpec) -> str | None:
    if requirements.monthly_budget is None:
        return None
    amount = requirements.monthly_budget
    currency = (requirements.budget_currency or "USD").upper()
    if currency == "AUD":
        if amount <= 300:
            return "tight"
        if amount <= 700:
            return "moderate"
        return "relaxed"
    if amount <= 200:
        return "tight"
    if amount <= 500:
        return "moderate"
    return "relaxed"


def _pillar_priorities(requirements: RequirementSpec, repo_context: RepoContext | None) -> dict[str, float]:
    repo_profile = _repo_characteristics(repo_context)
    weights = {
        "operational_excellence": 1.0,
        "security": 1.0,
        "reliability": 0.95,
        "performance_efficiency": 0.95,
        "cost_optimization": 0.95,
        "sustainability": 0.6,
    }
    budget_level = _budget_level(requirements)
    if requirements.compliances:
        weights["security"] += min(0.9, 0.18 * len(requirements.compliances))
        weights["reliability"] += 0.12
    if requirements.auth_required:
        weights["security"] += 0.14
    if len(requirements.regions) > 1:
        weights["reliability"] += 0.45
        weights["performance_efficiency"] += 0.12
    if requirements.bursty_traffic or requirements.expected_rps >= 1000:
        weights["reliability"] += 0.18
        weights["performance_efficiency"] += 0.25
    if requirements.latency_slo_ms <= 50:
        weights["performance_efficiency"] += 0.45
    if budget_level == "tight":
        weights["cost_optimization"] += 0.8
        weights["operational_excellence"] += 0.12
        weights["sustainability"] += 0.12
    elif budget_level == "moderate":
        weights["cost_optimization"] += 0.35
    if not requirements.requires_persistent_data:
        weights["cost_optimization"] += 0.12
        weights["operational_excellence"] += 0.08
    if repo_profile["static_frontend"] and not repo_profile["server_backend"]:
        weights["cost_optimization"] += 0.08
        weights["operational_excellence"] += 0.14
        weights["sustainability"] += 0.12
    if repo_profile["realtime"]:
        weights["reliability"] += 0.12
        weights["performance_efficiency"] += 0.1
    return _normalize_weights(weights)


def _pillar_summary(pillars: dict[str, float]) -> str:
    ordered = sorted(pillars.items(), key=lambda item: item[1], reverse=True)[:3]
    summary = ", ".join(f"{name.replace('_', ' ')}={value:.2f}" for name, value in ordered)
    return f"Well-Architected priorities for this plan: {summary}."


def _apply_exclusions(alternatives: list[DecisionAlternative], excluded: set[str]) -> list[DecisionAlternative]:
    filtered = [item for item in alternatives if item.option not in excluded]
    return filtered or alternatives


def _compute_exclusions(requirements: RequirementSpec, repo_context: RepoContext | None) -> tuple[set[str], list[str]]:
    repo_profile = _repo_characteristics(repo_context)
    excluded: set[str] = set()
    reasons: list[str] = []
    static_feasible = requirements.deployment_style == "static_site" and not requirements.requires_persistent_data and not repo_profile["server_backend"] and not repo_profile["realtime"]
    if not static_feasible:
        excluded.add("aws_s3_static_site")
        reasons.append("Static-site hosting was excluded because the workload is not a purely static, stateless frontend.")
    if repo_profile["realtime"]:
        excluded.add("aws_lambda")
        reasons.append("Lambda-only execution was excluded because realtime or long-lived connection signals require a steadier runtime.")
    if requirements.expected_rps >= 3000 and requirements.runtime_family == "container":
        excluded.add("aws_lambda")
        reasons.append("Lambda-only execution was excluded because the workload combines higher throughput with a container-oriented service profile.")
    return excluded, reasons


def _data_exclusions(requirements: RequirementSpec) -> tuple[set[str], list[str]]:
    excluded: set[str] = set()
    reasons: list[str] = []
    if not requirements.requires_persistent_data or requirements.database_kind == "none":
        excluded.update({"aws_rds_postgresql", "aws_aurora_postgresql", "aws_dynamodb"})
        reasons.append("Managed datastores were excluded because the user explicitly said persistent application data is not needed.")
        return excluded, reasons
    if requirements.database_kind == "postgres":
        excluded.add("none")
        excluded.add("aws_dynamodb")
        reasons.append("No-database and DynamoDB options were excluded because the workload calls for relational PostgreSQL-style persistence.")
    elif requirements.database_kind == "dynamodb":
        excluded.update({"none", "aws_rds_postgresql", "aws_aurora_postgresql"})
        reasons.append("Relational database options were excluded because the workload signals a key-value or serverless data model.")
    return excluded, reasons


def _network_exclusions(requirements: RequirementSpec, compute_service: str) -> tuple[set[str], list[str]]:
    excluded: set[str] = set()
    reasons: list[str] = []
    if compute_service == "aws_s3_static_site":
        excluded.update({"regional-serverless-edge", "multi-az-private-subnet", "multi-region-active-passive", "multi-region-active-active"})
        reasons.append("Only the edge-static-site profile was kept because the plan is a static-edge delivery path.")
    elif compute_service == "aws_lambda" and not requirements.requires_persistent_data and len(requirements.regions) == 1:
        excluded.update({"edge-static-site", "multi-az-private-subnet", "multi-region-active-passive", "multi-region-active-active"})
        reasons.append("The lightweight single-region serverless path keeps the simpler regional serverless edge profile.")
    elif len(requirements.regions) == 1:
        excluded.update({"edge-static-site", "regional-serverless-edge", "multi-region-active-passive", "multi-region-active-active"})
        reasons.append("Multi-region profiles were excluded because the workload only targets one region.")
    else:
        excluded.update({"edge-static-site"})
        reasons.append("A static edge-only network profile was excluded because the workload spans multiple regions or stateful services.")
    return excluded, reasons


def _revision_preferences(requirements: RequirementSpec) -> dict[str, bool]:
    lowered = requirements.raw_text.lower()
    negative_context = any(phrase in lowered for phrase in ["don't need", "dont need", "do not need", "won't need", "wont need", "won't be needing", "wont be needing", "not needing", "not need", "remove", "delete", "drop", "without", "skip"])

    def mentions_removed(*terms: str) -> bool:
        return any(term in lowered for term in terms) and negative_context

    return {
        "prefer_low_cost": any(phrase in lowered for phrase in ["low cost", "lowest cost", "as cheap as possible", "make it cheaper", "cost as low as possible", "keep the price low", "keep price low", "keep the cost low", "as low cost as possible", "under budget", "stay under", "budget is"]) or _budget_level(requirements) == "tight",
        "avoid_cache": any(phrase in lowered for phrase in ["remove redis", "delete redis", "without redis", "no redis", "remove cache", "no cache", "without cache"]) or mentions_removed("redis", "cache"),
        "avoid_aurora": any(phrase in lowered for phrase in ["remove aurora", "delete aurora", "without aurora", "no aurora", "remove aurora postgresql", "delete aurora postgresql"]) or mentions_removed("aurora", "aurora postgresql"),
        "minimal_observability": any(phrase in lowered for phrase in ["remove observability", "delete observability", "minimal observability", "reduce observability", "without observability", "no observability", "remove observability baseline", "remove tracing", "without tracing"]) or mentions_removed("observability", "observability baseline", "tracing", "xray"),
        "no_persistent_data": (not requirements.requires_persistent_data) or any(phrase in lowered for phrase in ["no database", "no data", "no persistent data", "do not need to store data", "don't need to store data", "stateless"]),
    }


def _repo_characteristics(repo_context: RepoContext | None) -> dict[str, bool]:
    if not repo_context:
        return {"static_frontend": False, "server_backend": False, "realtime": False}
    tokens = {item.lower() for item in repo_context.frameworks + repo_context.dependencies + repo_context.entrypoints}
    tokens.add(repo_context.runtime_family.lower())
    tokens.add(repo_context.packaging_strategy.lower())
    static_frontend = bool(tokens & FRONTEND_FRAMEWORKS) and not bool(tokens & SERVER_FRAMEWORKS) and repo_context.packaging_strategy != "docker"
    server_backend = bool(tokens & SERVER_FRAMEWORKS) or repo_context.packaging_strategy == "docker"
    realtime = bool(tokens & REALTIME_TOKENS)
    return {"static_frontend": static_frontend, "server_backend": server_backend, "realtime": realtime}


def _topsis_alternatives(options: dict[str, dict], weights: dict[str, float], bonuses: dict[str, float] | None = None) -> list[DecisionAlternative]:
    bonuses = bonuses or {}
    criteria = list(weights.keys())
    denominators = {criterion: sqrt(sum(meta["scores"].get(criterion, 0.0) ** 2 for meta in options.values())) or 1.0 for criterion in criteria}
    weighted_vectors: dict[str, dict[str, float]] = {}
    for option, meta in options.items():
        weighted_vectors[option] = {criterion: (meta["scores"].get(criterion, 0.0) / denominators[criterion]) * weights[criterion] for criterion in criteria}
    ideal_best = {criterion: max(vector[criterion] for vector in weighted_vectors.values()) for criterion in criteria}
    ideal_worst = {criterion: min(vector[criterion] for vector in weighted_vectors.values()) for criterion in criteria}
    alternatives: list[DecisionAlternative] = []
    for option, meta in options.items():
        vector = weighted_vectors[option]
        distance_best = sqrt(sum((vector[criterion] - ideal_best[criterion]) ** 2 for criterion in criteria))
        distance_worst = sqrt(sum((vector[criterion] - ideal_worst[criterion]) ** 2 for criterion in criteria))
        closeness = distance_worst / (distance_best + distance_worst) if (distance_best + distance_worst) else 0.0
        closeness += bonuses.get(option, 0.0)
        alternatives.append(DecisionAlternative(option=option, score=round(closeness, 3), strengths=meta["strengths"], risks=meta["risks"]))
    alternatives.sort(key=lambda item: item.score, reverse=True)
    return alternatives

def _compute_weights(requirements: RequirementSpec, repo_context: RepoContext | None) -> dict[str, float]:
    pillars = _pillar_priorities(requirements, repo_context)
    repo_profile = _repo_characteristics(repo_context)
    weights = {
        "elasticity": 0.35 + pillars["reliability"] * 0.65 + pillars["performance_efficiency"] * 0.2,
        "operational_simplicity": 0.3 + pillars["operational_excellence"] * 0.9 + pillars["sustainability"] * 0.18,
        "latency": 0.25 + pillars["performance_efficiency"] * 0.9,
        "cost_efficiency": 0.25 + pillars["cost_optimization"] * 0.9 + pillars["sustainability"] * 0.12,
        "budget_fit": 0.2 + pillars["cost_optimization"] * 1.0,
        "portability": 0.18 + pillars["operational_excellence"] * 0.16 + pillars["performance_efficiency"] * 0.1,
        "compliance": 0.2 + pillars["security"] * 0.95,
        "fit": 0.3 + pillars["performance_efficiency"] * 0.45 + pillars["reliability"] * 0.2,
    }
    if requirements.runtime_family == "serverless":
        weights["operational_simplicity"] += 0.16
        weights["cost_efficiency"] += 0.16
    if requirements.runtime_family == "container":
        weights["fit"] += 0.08
    if requirements.deployment_style == "microservices":
        weights["portability"] += 0.14
    if requirements.deployment_style == "static_site":
        weights["cost_efficiency"] += 0.18
        weights["operational_simplicity"] += 0.18
        weights["fit"] += 0.12
    if repo_profile["static_frontend"]:
        weights["fit"] += 0.15
    return _normalize_weights(weights)


def _database_weights(requirements: RequirementSpec) -> dict[str, float]:
    pillars = _pillar_priorities(requirements, None)
    weights = {
        "transactional_fit": 0.35 + pillars["performance_efficiency"] * 0.25 + pillars["reliability"] * 0.2,
        "scale": 0.2 + pillars["performance_efficiency"] * 0.6,
        "latency": 0.2 + pillars["performance_efficiency"] * 0.75,
        "cost_efficiency": 0.2 + pillars["cost_optimization"] * 0.85,
        "budget_fit": 0.2 + pillars["cost_optimization"] * 0.95,
        "operational_simplicity": 0.2 + pillars["operational_excellence"] * 0.8,
        "compliance": 0.2 + pillars["security"] * 0.9,
    }
    if requirements.data_size_gb >= 1024:
        weights["scale"] += 0.35
    if requirements.latency_slo_ms <= 10:
        weights["latency"] += 0.35
    if requirements.requires_persistent_data and requirements.database_kind == "postgres":
        weights["transactional_fit"] += 0.35
    return _normalize_weights(weights)


def _network_weights(requirements: RequirementSpec) -> dict[str, float]:
    pillars = _pillar_priorities(requirements, None)
    weights = {
        "availability": 0.3 + pillars["reliability"] * 0.95,
        "latency": 0.2 + pillars["performance_efficiency"] * 0.85,
        "cost_efficiency": 0.2 + pillars["cost_optimization"] * 0.85,
        "budget_fit": 0.2 + pillars["cost_optimization"] * 0.95,
        "complexity": 0.2 + pillars["operational_excellence"] * 0.8,
        "compliance": 0.2 + pillars["security"] * 0.75,
    }
    if len(requirements.regions) > 1:
        weights["availability"] += 0.35
        weights["latency"] += 0.12
    if requirements.latency_slo_ms <= 50:
        weights["latency"] += 0.22
    return _normalize_weights(weights)


def _citation_index(citations: list[KnowledgeCitation]) -> tuple[set[str], set[str], set[str]]:
    ids = {citation.id.lower() for citation in citations}
    tags = {tag.lower() for citation in citations for tag in citation.tags}
    titles = {citation.title.lower() for citation in citations}
    return ids, tags, titles


def _inventory_count(aws_context: AwsReadOnlyContext | None, prefix: str) -> int:
    if not aws_context:
        return 0
    total = 0
    for key, value in aws_context.inventory_summary.items():
        if key.startswith(prefix):
            try:
                total += int(value)
            except (TypeError, ValueError):
                continue
    return total


def _compute_bonuses(
    requirements: RequirementSpec,
    repo_context: RepoContext | None,
    aws_context: AwsReadOnlyContext | None,
    knowledge_citations: list[KnowledgeCitation],
    draft_hints: dict[str, str] | None = None,
) -> tuple[dict[str, float], dict[str, float], dict[str, float], list[str], list[str], list[str]]:
    ids, tags, _titles = _citation_index(knowledge_citations)
    preferences = _revision_preferences(requirements)
    repo_profile = _repo_characteristics(repo_context)
    budget_level = _budget_level(requirements)
    draft_hints = draft_hints or {}

    compute_bonuses: dict[str, float] = defaultdict(float)
    data_bonuses: dict[str, float] = defaultdict(float)
    network_bonuses: dict[str, float] = defaultdict(float)
    compute_evidence: list[str] = []
    data_evidence: list[str] = []
    network_evidence: list[str] = []

    if repo_profile["static_frontend"] and not repo_profile["server_backend"]:
        compute_bonuses["aws_s3_static_site"] += 0.16
        compute_bonuses["aws_lambda"] += 0.05
        compute_bonuses["aws_ecs_fargate"] -= 0.05
        compute_evidence.append("Repo analysis suggests a frontend-heavy project without an obvious long-running backend service.")
    if repo_profile["server_backend"]:
        compute_bonuses["aws_ecs_fargate"] += 0.08
        compute_bonuses["aws_lambda"] -= 0.03
        compute_evidence.append("Repo analysis suggests a server-oriented application path, which increases managed containers and ECS fit.")
    if repo_profile["realtime"]:
        compute_bonuses["aws_ecs_fargate"] += 0.08
        compute_bonuses["aws_lambda"] -= 0.08
        compute_evidence.append("Realtime or WebSocket signals reduce the fit of purely short-lived serverless compute for long-lived sessions.")

    if requirements.runtime_family == "container":
        compute_bonuses["aws_ecs_fargate"] += 0.08
        compute_bonuses["aws_lambda"] -= 0.04
        compute_evidence.append("The extracted runtime intent favors a container-based execution model over function-first execution.")

    if requirements.expected_rps >= 1000:
        compute_bonuses["aws_ecs_fargate"] += 0.08
        compute_bonuses["aws_lambda"] -= 0.07
        compute_evidence.append("Higher sustained or burst traffic increases the fit of a managed long-running service over a purely pay-per-invocation path.")

    if requirements.requires_persistent_data:
        compute_bonuses["aws_ecs_fargate"] += 0.05
        compute_bonuses["aws_lambda"] -= 0.03
        compute_evidence.append("A stateful application profile increases the fit of a steady managed service tier.")


    if preferences["no_persistent_data"]:
        data_bonuses["none"] += 0.4
        data_bonuses["aws_rds_postgresql"] -= 0.18
        data_bonuses["aws_aurora_postgresql"] -= 0.25
        data_evidence.append("The user explicitly removed persistent application storage from the current plan request.")

    if requirements.requires_persistent_data:
        compute_bonuses["aws_s3_static_site"] -= 0.12
        compute_bonuses["aws_lambda"] -= 0.03
        compute_bonuses["aws_ecs_fargate"] += 0.04
        compute_evidence.append("Persistent application state reduces the fit of a purely static delivery path.")

    if requirements.data_size_gb >= 256:
        compute_bonuses["aws_s3_static_site"] -= 0.16
        compute_bonuses["aws_lambda"] -= 0.05
        compute_bonuses["aws_ecs_fargate"] += 0.06
        compute_evidence.append("A larger data footprint increases the fit of a steady application tier over a static-only pattern.")

    if requirements.data_size_gb >= 1024 or requirements.latency_slo_ms <= 10:
        compute_bonuses["aws_s3_static_site"] -= 0.18
        compute_bonuses["aws_lambda"] -= 0.05
        compute_bonuses["aws_ecs_fargate"] += 0.07
        compute_evidence.append("Very low latency or large relational storage increases the fit of a managed service tier with a dedicated data plane.")

    if requirements.database_kind == "postgres":
        data_bonuses["aws_rds_postgresql"] += 0.05
        data_bonuses["aws_aurora_postgresql"] += 0.04
    elif requirements.database_kind == "dynamodb":
        data_bonuses["aws_dynamodb"] += 0.12
        data_evidence.append("The workload explicitly signals a key-value or serverless data pattern, increasing DynamoDB fit.")
    elif requirements.database_kind == "none":
        data_bonuses["none"] += 0.2

    if budget_level == "tight":
        compute_bonuses["aws_s3_static_site"] += 0.08
        compute_bonuses["aws_lambda"] += 0.08
        compute_bonuses["aws_ecs_fargate"] -= 0.08
        compute_bonuses["aws_ec2"] -= 0.1
        compute_bonuses["aws_eks"] -= 0.14
        data_bonuses["none"] += 0.12
        data_bonuses["aws_rds_postgresql"] -= 0.08
        data_bonuses["aws_aurora_postgresql"] -= 0.16
        network_bonuses["edge-static-site"] += 0.08
        network_bonuses["regional-serverless-edge"] += 0.06
        network_bonuses["multi-region-active-passive"] -= 0.08
        compute_evidence.append("A tight monthly budget increased the score of static and serverless patterns while penalizing heavier always-on runtimes.")
        data_evidence.append("A tight monthly budget penalized managed relational baselines unless the workload clearly required them.")
        network_evidence.append("A tight monthly budget shifted the network score toward simpler edge and regional delivery patterns.")
    elif budget_level == "moderate":
        compute_bonuses["aws_lambda"] += 0.04
        data_bonuses["aws_rds_postgresql"] -= 0.03

    if requirements.runtime_family == "serverless":
        compute_bonuses["aws_lambda"] += 0.07
        compute_evidence.append("The extracted runtime intent favored a serverless operating model.")
    if requirements.deployment_style == "static_site":
        compute_bonuses["aws_s3_static_site"] += 0.1
        network_bonuses["edge-static-site"] += 0.08
        compute_evidence.append("The extracted deployment style favored a static-site delivery path.")
        network_evidence.append("Static-site delivery requirements increased the score of an edge-first network profile.")
    if requirements.expected_rps <= 20 and not requirements.requires_persistent_data:
        compute_bonuses["aws_lambda"] += 0.05
        compute_bonuses["aws_s3_static_site"] += 0.04
        compute_evidence.append("Very light traffic and a stateless profile favor low-idle-cost execution paths.")

    if requirements.latency_slo_ms <= 10 and requirements.requires_persistent_data:
        data_bonuses["aws_aurora_postgresql"] += 0.06
        data_evidence.append("Strict latency with persistent data increased Aurora's throughput fit.")
    if requirements.data_size_gb >= 1024:
        data_bonuses["aws_aurora_postgresql"] += 0.06
        data_evidence.append("Large persistent data volume increased Aurora's scale fit.")
    if preferences["avoid_aurora"]:
        data_bonuses["aws_aurora_postgresql"] -= 0.24
        data_evidence.append("The review-stage revision request explicitly asked to avoid Aurora in the refreshed plan.")

    if "serverless" in tags or "serverless-fit" in ids:
        compute_bonuses["aws_lambda"] += 0.05
        compute_evidence.append("Knowledge grounding reinforced serverless execution for light or event-driven workloads.")
    if "containers" in tags or "container-fit" in ids:
        compute_bonuses["aws_ecs_fargate"] += 0.05
        compute_evidence.append("Knowledge grounding reinforced the managed-container path for packaged application services.")
    if "postgres" in tags or "transactional" in tags or "relational-postgres" in ids:
        data_bonuses["aws_rds_postgresql"] += 0.03
        data_bonuses["aws_aurora_postgresql"] += 0.03
        data_evidence.append("Knowledge grounding reinforced managed PostgreSQL for transactional relational workloads.")
    if len(requirements.regions) > 1 and ("resilience" in tags or "routing" in tags or "multi-region-dr" in ids):
        network_bonuses["multi-region-active-passive"] += 0.05
        network_evidence.append("Knowledge grounding reinforced multi-region disaster-recovery posture for geo-distributed workloads.")

    ecs_clusters = _inventory_count(aws_context, "ecs_clusters.")
    lambda_functions = _inventory_count(aws_context, "lambda_functions.")
    if ecs_clusters:
        compute_bonuses["aws_ecs_fargate"] += 0.03
        compute_evidence.append(f"AWS account context reported {ecs_clusters} ECS cluster(s), which reduces adoption friction for ECS.")
    if lambda_functions:
        compute_bonuses["aws_lambda"] += 0.03
        compute_evidence.append(f"AWS account context reported {lambda_functions} Lambda function(s), which supports the serverless operating model.")

    draft_compute = draft_hints.get("compute")
    if draft_compute in COMPUTE_OPTIONS:
        compute_bonuses[draft_compute] += 0.04
        compute_evidence.append(f"The internal AI draft first leaned toward {draft_compute.replace('aws_', '').replace('_', ' ')}, which the grounded engine considered during validation.")
    draft_database = draft_hints.get("database")
    if draft_database in DATABASE_OPTIONS:
        data_bonuses[draft_database] += 0.04
        data_evidence.append(f"The internal AI draft first leaned toward {draft_database.replace('aws_', '').replace('_', ' ')}, which the grounded engine considered during validation.")
    draft_network = draft_hints.get("network")
    if draft_network in NETWORK_OPTIONS:
        network_bonuses[draft_network] += 0.04
        network_evidence.append(f"The internal AI draft first leaned toward the {draft_network.replace('-', ' ')} profile, which the grounded engine considered during validation.")

    top_titles = ", ".join(citation.title for citation in knowledge_citations[:3])
    if top_titles:
        compute_evidence.append(f"Top grounding references: {top_titles}.")
        data_evidence.append(f"Top grounding references: {top_titles}.")
        network_evidence.append(f"Top grounding references: {top_titles}.")

    return dict(compute_bonuses), dict(data_bonuses), dict(network_bonuses), compute_evidence[:5], data_evidence[:5], network_evidence[:5]


def plan_architecture(
    requirements: RequirementSpec,
    repo_context: RepoContext | None = None,
    aws_context: AwsReadOnlyContext | None = None,
    knowledge_citations: list[KnowledgeCitation] | None = None,
    draft_hints: dict[str, str] | None = None,
) -> tuple[ArchitectureBlueprint, list[DecisionRecord]]:
    knowledge_citations = knowledge_citations or []
    preferences = _revision_preferences(requirements)
    repo_profile = _repo_characteristics(repo_context)
    budget_level = _budget_level(requirements)
    pillar_priorities = _pillar_priorities(requirements, repo_context)
    compute_bonus, data_bonus, network_bonus, compute_evidence, data_evidence, network_evidence = _compute_bonuses(
        requirements,
        repo_context,
        aws_context,
        knowledge_citations,
        draft_hints,
    )

    pillar_evidence = _pillar_summary(pillar_priorities)
    compute_evidence = [pillar_evidence] + compute_evidence
    data_evidence = [pillar_evidence] + data_evidence
    network_evidence = [pillar_evidence] + network_evidence

    compute_weights = _compute_weights(requirements, repo_context)
    compute_alternatives = _topsis_alternatives(COMPUTE_OPTIONS, compute_weights, compute_bonus)
    compute_excluded, compute_rule_evidence = _compute_exclusions(requirements, repo_context)
    compute_alternatives = _apply_exclusions(compute_alternatives, compute_excluded)
    compute_evidence.extend(compute_rule_evidence)
    if requirements.deployment_style == "static_site" or (repo_profile["static_frontend"] and not repo_profile["server_backend"] and not repo_profile["realtime"]):
        compute_alternatives.sort(key=lambda item: (item.option != "aws_s3_static_site", -item.score))
    elif requirements.runtime_family == "serverless" and requirements.expected_rps < 700 and not repo_profile["realtime"]:
        compute_alternatives.sort(key=lambda item: (item.option != "aws_lambda", -item.score))
    compute_record = DecisionRecord(
        domain="compute",
        selected=compute_alternatives[0].option,
        rationale="Ranked with Well-Architected pillar priorities, explicit feasibility rules, and a TOPSIS-style multi-criteria pass across cost, budget fit, elasticity, latency, compliance, and workload fit.",
        criteria_weights=compute_weights,
        alternatives=compute_alternatives,
        evidence=compute_evidence,
    )

    database_weights = _database_weights(requirements)
    database_alternatives = _topsis_alternatives(DATABASE_OPTIONS, database_weights, data_bonus)
    data_excluded, data_rule_evidence = _data_exclusions(requirements)
    database_alternatives = _apply_exclusions(database_alternatives, data_excluded)
    data_evidence.extend(data_rule_evidence)
    if not requirements.requires_persistent_data or requirements.database_kind == "none":
        database_alternatives.sort(key=lambda item: (item.option != "none", -item.score))
    elif requirements.database_kind == "postgres":
        if preferences["avoid_aurora"]:
            database_alternatives.sort(key=lambda item: (item.option == "aws_aurora_postgresql", -item.score))
        elif requirements.data_size_gb >= 1024 or requirements.latency_slo_ms <= 10:
            database_alternatives.sort(key=lambda item: (item.option != "aws_aurora_postgresql", item.option == "aws_dynamodb", -item.score))
        else:
            database_alternatives.sort(key=lambda item: (item.option != "aws_rds_postgresql", item.option == "aws_dynamodb", -item.score))
    elif requirements.database_kind == "dynamodb":
        database_alternatives.sort(key=lambda item: (item.option != "aws_dynamodb", -item.score))
    database_record = DecisionRecord(
        domain="data",
        selected=database_alternatives[0].option,
        rationale="Ranked with Well-Architected pillar priorities, explicit datastore feasibility rules, and a TOPSIS-style multi-criteria pass across schema fit, scale, latency, operational simplicity, cost, and budget fit.",
        criteria_weights=database_weights,
        alternatives=database_alternatives,
        evidence=data_evidence,
    )

    compute_service = compute_record.selected
    database_service = database_record.selected

    network_weights = _network_weights(requirements)
    network_alternatives = _topsis_alternatives(NETWORK_OPTIONS, network_weights, network_bonus)
    network_excluded, network_rule_evidence = _network_exclusions(requirements, compute_service)
    network_alternatives = _apply_exclusions(network_alternatives, network_excluded)
    network_evidence.extend(network_rule_evidence)
    if compute_service == "aws_s3_static_site":
        network_alternatives.sort(key=lambda item: (item.option != "edge-static-site", -item.score))
    elif compute_service == "aws_lambda" and not requirements.requires_persistent_data and len(requirements.regions) == 1:
        network_alternatives.sort(key=lambda item: (item.option != "regional-serverless-edge", -item.score))
    elif len(requirements.regions) == 1:
        network_alternatives.sort(key=lambda item: (item.option != "multi-az-private-subnet", -item.score))
    elif requirements.latency_slo_ms > 20:
        network_alternatives.sort(key=lambda item: (item.option != "multi-region-active-passive", -item.score))
    network_record = DecisionRecord(
        domain="network",
        selected=network_alternatives[0].option,
        rationale="Ranked with Well-Architected pillar priorities, explicit network feasibility rules, and a TOPSIS-style multi-criteria pass across availability, latency, complexity, cost, and budget fit.",
        criteria_weights=network_weights,
        alternatives=network_alternatives,
        evidence=network_evidence,
    )

    network_profile = network_record.selected
    if compute_service == "aws_s3_static_site" or not requirements.requires_persistent_data or requirements.expected_rps < 500:
        cache_service = None
    else:
        cache_service = None if preferences["avoid_cache"] else ("aws_elasticache_redis" if requirements.cache_required else None)

    budget_note = ""
    if requirements.monthly_budget is not None and requirements.budget_currency:
        budget_note = f" The user-set budget target is {requirements.budget_currency} {requirements.monthly_budget:g} per month."

    decision_log = [
        f"Compute selected via a TOPSIS-style weighted ranking: {compute_service}.",
        f"Data selected via a TOPSIS-style weighted ranking: {database_service}.",
        f"Network selected via a TOPSIS-style weighted ranking: {network_profile}.",
    ]
    if budget_note:
        decision_log.append("Budget was treated as a first-class planning constraint." + budget_note)
    if not requirements.requires_persistent_data:
        decision_log.append("The plan removed the managed application datastore because the user said persistent data storage is not needed.")
    if repo_profile["static_frontend"] and not repo_profile["server_backend"]:
        decision_log.append("Repo analysis indicated a frontend-heavy codebase, which increased the score of static and serverless delivery patterns.")
    if repo_profile["realtime"]:
        decision_log.append("Realtime or WebSocket signals kept long-lived compute options in consideration.")
    if preferences["prefer_low_cost"]:
        decision_log.append("The refreshed plan was re-scored with a strong low-cost preference.")
    if preferences["avoid_cache"]:
        decision_log.append("The refreshed plan removed Redis because the review-stage request asked to avoid a cache layer.")
    if preferences["avoid_aurora"]:
        decision_log.append("The refreshed plan avoided Aurora because the review-stage request explicitly removed it.")
    if knowledge_citations:
        decision_log.append("Knowledge grounding influenced the plan through: " + ", ".join(citation.title for citation in knowledge_citations[:3]) + ".")
    if aws_context and aws_context.account_id:
        decision_log.append(f"Read-only AWS context was available for account {aws_context.account_id}.")

    delivery_services = ["aws_route53", "aws_cloudfront"]
    if compute_service == "aws_s3_static_site":
        delivery_services.append("aws_s3")
    elif compute_service == "aws_lambda":
        delivery_services.append("aws_api_gateway")
    else:
        delivery_services.append("aws_alb")

    security_services = ["aws_iam", "aws_cloudwatch", "aws_cloudtrail"]
    if compute_service != "aws_s3_static_site" or requirements.requires_persistent_data:
        security_services.append("aws_kms")

    internet_facing = any(term in requirements.raw_text.lower() for term in ["internet-facing", "public", "website", "customer", "web app", "web api"]) or compute_service in {"aws_s3_static_site", "aws_lambda"}
    needs_waf = any(framework in requirements.compliances for framework in ["PCI-DSS", "HIPAA", "GDPR", "SOC2", "NIST-CSF", "CIS-AWS"])
    if not needs_waf and internet_facing and budget_level != "tight" and (requirements.auth_required or requirements.requires_persistent_data or requirements.expected_rps >= 1000):
        needs_waf = True
    if needs_waf:
        security_services.append("aws_waf")

    minimal_observability = preferences["minimal_observability"] or budget_level == "tight" or (draft_hints or {}).get("observability_mode") == "minimal"
    observability_services = ["aws_cloudwatch"] if minimal_observability else ["aws_cloudwatch", "aws_xray"]

    if network_profile in {"multi-region-active-passive", "multi-region-active-active"}:
        delivery_services.append("aws_global_accelerator")

    components = [
        ArchitectureComponent("dns", "Route 53", "Global DNS and routing policy control"),
        ArchitectureComponent("edge", "CloudFront", "Edge delivery, HTTPS, and caching boundary"),
    ]
    if compute_service == "aws_s3_static_site":
        components.append(ArchitectureComponent("frontend", "Amazon S3 Static Website", "Primary application presentation layer"))
    elif compute_service == "aws_lambda":
        components.append(ArchitectureComponent("gateway", "Amazon API Gateway", "Public API entry point and request throttling"))
        components.append(ArchitectureComponent("compute", "AWS Lambda", "Primary application execution plane"))
    else:
        components.append(ArchitectureComponent("load-balancer", "Application Load Balancer", "HTTP routing into private workloads"))
        components.append(ArchitectureComponent("compute", compute_service.replace("aws_", "").replace("_", " ").title(), "Primary application execution plane"))

    if database_service != "none":
        components.append(ArchitectureComponent("data", database_service.replace("aws_", "").replace("_", " ").title(), "Primary managed datastore"))
    if cache_service:
        components.append(ArchitectureComponent("cache", "ElastiCache Redis", "Read optimization and burst smoothing"))
    components.append(ArchitectureComponent("network", network_profile.replace("-", " ").title(), "Resilience and connectivity posture"))

    blueprint = ArchitectureBlueprint(
        provider="aws",
        topology_name=f"{requirements.workload_name}-advisory-blueprint",
        compute_service=compute_service,
        database_service=database_service,
        cache_service=cache_service,
        delivery_services=delivery_services,
        security_services=list(dict.fromkeys(security_services)),
        observability_services=observability_services,
        regions=requirements.regions,
        network_profile=network_profile,
        decision_log=decision_log,
        weighted_scores={item.option: item.score for item in compute_alternatives},
        components=components,
    )
    return blueprint, [compute_record, database_record, network_record]
