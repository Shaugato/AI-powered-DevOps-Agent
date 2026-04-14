from __future__ import annotations

import re
from typing import Iterable

from .models import RepoContext, RequirementSpec


REGION_PATTERNS = [
    (r"\beurope\b", "eu-central-1"),
    (r"\basia\b", "ap-northeast-1"),
    (r"\baustralia\b", "ap-southeast-2"),
    (r"\bnorth america\b", "us-east-1"),
    (r"\busa\b", "us-east-1"),
    (r"\bu\.?s\.?\b", "us-east-1"),
]

NO_DATA_PHRASES = [
    "no data",
    "no database",
    "without database",
    "without a database",
    "avoid a managed database",
    "avoid managed database",
    "avoid the managed database",
    "without a managed database",
    "no persistent data",
    "no persistent storage",
    "do not need to store data",
    "do not need to store any data",
    "don't need to store data",
    "don't need to store any data",
    "dont need to store data",
    "dont need to store any data",
    "not need to store data",
    "stateless",
]

PUBLIC_SITE_HINTS = ["landing page", "marketing site", "brochure site", "public website", "static site", "static web app", "single page app", "spa"]
AUTH_HINTS = ["login", "sign in", "signup", "user account", "admin", "authenticated", "private api", "members only", "oauth"]
FRONTEND_FRAMEWORKS = {"react", "vite", "vue", "svelte", "astro", "next.js", "nextjs", "angular", "html"}
SERVER_FRAMEWORKS = {"express", "fastify", "koa", "nestjs", "fastapi", "flask", "django", "spring", "laravel", "socket.io", "ws"}
REALTIME_HINTS = {"socket.io", "ws", "websocket", "websockets", "socketio"}


def _extract_first_int(pattern: str, text: str, default: int) -> int:
    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        return default
    return int(match.group(1))


def _extract_rps(text: str) -> int | None:
    match = re.search(r"(\d+(?:\.\d+)?)\s*([km])?\s*rps", text, re.IGNORECASE)
    if not match:
        return None
    value = float(match.group(1))
    suffix = (match.group(2) or "").lower()
    if suffix == "k":
        value *= 1000
    elif suffix == "m":
        value *= 1_000_000
    return max(1, int(value))


def _extract_daily_users(text: str) -> tuple[int | None, int | None]:
    daily_match = re.search(r"(\d+)\s*(?:users?|customers?|people)\s*(?:a|per)?\s*day", text, re.IGNORECASE)
    peak_match = re.search(r"peak(?:\s+times)?[^\d]{0,24}(\d+)\s*(?:users?|customers?|people)", text, re.IGNORECASE)
    daily_users = int(daily_match.group(1)) if daily_match else None
    peak_users = int(peak_match.group(1)) if peak_match else None
    return daily_users, peak_users


def _rps_from_user_scale(text: str) -> int | None:
    daily_users, peak_users = _extract_daily_users(text)
    if peak_users is not None:
        return max(1, min(50, max(peak_users // 4, 1)))
    if daily_users is not None:
        return max(1, min(30, max(daily_users // 8, 1)))
    return None


def _coerce_regions(requirement_text: str, extracted_regions: list[str] | None) -> list[str]:
    if extracted_regions:
        return list(dict.fromkeys(extracted_regions))

    lowered = requirement_text.lower()
    regions: list[str] = []
    for pattern, region in REGION_PATTERNS:
        if re.search(pattern, lowered) and region not in regions:
            regions.append(region)
    if not regions:
        regions.append("us-east-1")
    return regions


def _coerce_compliances(requirement_text: str, extracted_compliances: list[str] | None) -> list[str]:
    aliases = {
        "pci": "PCI-DSS",
        "pci-dss": "PCI-DSS",
        "hipaa": "HIPAA",
        "gdpr": "GDPR",
        "soc2": "SOC2",
        "soc 2": "SOC2",
        "soc-2": "SOC2",
        "nist": "NIST-CSF",
        "nist-csf": "NIST-CSF",
        "cis": "CIS-AWS",
        "cis-aws": "CIS-AWS",
    }
    if extracted_compliances:
        normalized: list[str] = []
        for framework in extracted_compliances:
            key = framework.strip().lower().replace("_", "-")
            candidate = aliases.get(key, framework.strip().upper().replace("_", "-"))
            if candidate not in normalized:
                normalized.append(candidate)
        return normalized

    lowered = requirement_text.lower()
    compliances: list[str] = []
    for key, value in aliases.items():
        if key in lowered and value not in compliances:
            compliances.append(value)
    return compliances


def _normalize_currency(value: str | None) -> str | None:
    if not value:
        return None
    lowered = value.strip().lower()
    if lowered in {"aud", "australian", "australian dollar", "australian dollars"}:
        return "AUD"
    if lowered in {"usd", "us dollar", "us dollars", "usd$"}:
        return "USD"
    return value.strip().upper()


def _extract_budget(requirement_text: str, extracted: dict) -> tuple[float | None, str | None]:
    if extracted.get("monthly_budget") is not None:
        return float(extracted.get("monthly_budget")), _normalize_currency(extracted.get("budget_currency") or "USD")

    text = requirement_text.lower()
    patterns = [
        r"(?:budget|cap|limit)[^\d$]{0,24}(?:is|of|around|about|at)?\s*\$?\s*(\d+(?:\.\d+)?)\s*(aud|usd|australian dollars?|us dollars?)?",
        r"\$\s*(\d+(?:\.\d+)?)\s*(aud|usd|australian dollars?|us dollars?)\s*(?:budget|monthly|per month)?",
        r"(\d+(?:\.\d+)?)\s*(aud|usd|australian dollars?|us dollars?)\s*(?:budget|monthly|per month)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            amount = float(match.group(1))
            currency = _normalize_currency(match.group(2) or ("AUD" if "australian" in text else "USD"))
            return amount, currency
    return None, None


def _repo_tokens(repo_context: RepoContext | None) -> set[str]:
    if not repo_context:
        return set()
    tokens = {item.lower() for item in repo_context.frameworks + repo_context.dependencies}
    tokens.update(entry.lower() for entry in repo_context.entrypoints)
    tokens.add(repo_context.runtime_family.lower())
    tokens.add(repo_context.packaging_strategy.lower())
    return tokens


def _looks_static(repo_context: RepoContext | None, requirement_text: str) -> bool:
    lowered = requirement_text.lower()
    if any(phrase in lowered for phrase in PUBLIC_SITE_HINTS):
        return True
    tokens = _repo_tokens(repo_context)
    frontend = bool(tokens & FRONTEND_FRAMEWORKS)
    backend = bool(tokens & SERVER_FRAMEWORKS) or (repo_context.packaging_strategy == "docker" if repo_context else False)
    frontend_entry = any(item.endswith(("index.html", "main.tsx", "main.jsx", "app.tsx", "app.jsx")) for item in (repo_context.entrypoints if repo_context else []))
    return (frontend or frontend_entry) and not backend


def _looks_realtime(repo_context: RepoContext | None, requirement_text: str) -> bool:
    lowered = requirement_text.lower()
    if "websocket" in lowered or "real-time" in lowered or "realtime" in lowered:
        return True
    return bool(_repo_tokens(repo_context) & REALTIME_HINTS)


def _contains_any(text: str, phrases: Iterable[str]) -> bool:
    lowered = text.lower()
    return any(phrase in lowered for phrase in phrases)


def normalize_requirements(
    workload_name: str,
    requirement_text: str,
    repo_context: RepoContext | None = None,
    extracted: dict | None = None,
) -> RequirementSpec:
    lowered = requirement_text.lower()
    extracted = extracted or {}

    parsed_rps = extracted.get("expected_rps") or _extract_rps(lowered) or _rps_from_user_scale(lowered)
    expected_rps = int(parsed_rps or 100)
    if expected_rps < 1:
        expected_rps = 1

    monthly_budget, budget_currency = _extract_budget(requirement_text, extracted)

    no_data_requested = bool(extracted.get("requires_persistent_data") is False) or _contains_any(lowered, NO_DATA_PHRASES)
    database_kind = str(extracted.get("database_kind") or "").strip().lower()
    if not database_kind:
        if no_data_requested:
            database_kind = "none"
        elif "dynamodb" in lowered or "key-value" in lowered or "key value" in lowered:
            database_kind = "dynamodb"
        elif "object storage" in lowered or "s3" in lowered:
            database_kind = "object_storage"
        else:
            database_kind = "postgres"
    requires_persistent_data = database_kind not in {"none", "stateless"}

    data_size_tb = _extract_first_int(r"(\d+)\s*tb", lowered, 0)
    data_size_gb = int(
        extracted.get("data_size_gb")
        or (
            0
            if not requires_persistent_data
            else data_size_tb * 1024 if data_size_tb else _extract_first_int(r"(\d+)\s*gb", lowered, 100)
        )
    )

    latency_ms = int(extracted.get("latency_slo_ms") or _extract_first_int(r"(\d+)\s*ms", lowered, 150))
    if "sub-millisecond" in lowered and not extracted.get("latency_slo_ms"):
        latency_ms = 1

    static_candidate = _looks_static(repo_context, requirement_text)
    realtime_candidate = _looks_realtime(repo_context, requirement_text)

    runtime_family = str(extracted.get("runtime_family") or "").strip().lower()
    if not runtime_family:
        runtime_family = "serverless" if static_candidate or "event-driven" in lowered or "sporadic" in lowered else "container"
        if "legacy" in lowered or "gpu" in lowered:
            runtime_family = "vm"
        if repo_context and repo_context.packaging_strategy == "docker":
            runtime_family = "container"

    deployment_style = str(extracted.get("deployment_style") or "").strip().lower()
    if not deployment_style:
        if static_candidate:
            deployment_style = "static_site"
        elif "microservice" in lowered or "service mesh" in lowered:
            deployment_style = "microservices"
        elif "monolith" in lowered:
            deployment_style = "monolith"
        elif runtime_family == "serverless" and ("event-driven" in lowered or "webhook" in lowered or "queue" in lowered):
            deployment_style = "event_driven"
        else:
            deployment_style = "web_api"

    regions = _coerce_regions(requirement_text, extracted.get("regions"))
    compliances = _coerce_compliances(requirement_text, extracted.get("compliances"))

    if extracted.get("auth_required") is not None:
        auth_required = bool(extracted.get("auth_required"))
    else:
        auth_required = _contains_any(lowered, AUTH_HINTS) or ("internal" in lowered and "public" not in lowered)

    if extracted.get("cache_required") is not None:
        cache_required = bool(extracted.get("cache_required"))
    else:
        cache_required = requires_persistent_data and ("cache" in lowered or latency_ms <= 10 or expected_rps >= 3000)

    if extracted.get("background_workers") is not None:
        background_workers = bool(extracted.get("background_workers"))
    else:
        background_workers = "background" in lowered or "queue" in lowered

    daily_users, peak_users = _extract_daily_users(lowered)
    if daily_users:
        max_monthly_users = max(daily_users * 30, peak_users or daily_users)
    else:
        max_monthly_users = max(expected_rps * 100, 1000 if expected_rps <= 5 else 10000)

    notes = list(extracted.get("notes") or [])
    if "burst" in lowered or "spike" in lowered:
        notes.append("Burst traffic profile detected.")
    if background_workers:
        notes.append("Background workers inferred from requirements.")
    if repo_context and repo_context.packaging_strategy == "docker":
        notes.append("Repository packaging indicates a container-oriented deployment path.")
    if static_candidate:
        notes.append("Repo and requirement signals suggest a static or frontend-heavy application surface.")
    if realtime_candidate:
        notes.append("Realtime or WebSocket behavior was detected and may require long-lived connection handling.")
    if monthly_budget is not None and budget_currency:
        notes.append(f"A monthly budget target of {budget_currency} {int(monthly_budget) if monthly_budget.is_integer() else monthly_budget} was provided.")
    if not requires_persistent_data:
        notes.append("The user explicitly asked for no persistent application datastore.")

    bursty_traffic = bool(extracted.get("bursty_traffic")) if extracted.get("bursty_traffic") is not None else (
        "burst" in lowered or "spike" in lowered or expected_rps >= 1000
    )

    return RequirementSpec(
        workload_name=workload_name,
        raw_text=requirement_text,
        runtime_family=runtime_family,
        deployment_style=deployment_style,
        expected_rps=expected_rps,
        max_monthly_users=max_monthly_users,
        bursty_traffic=bursty_traffic,
        database_kind=database_kind,
        requires_persistent_data=requires_persistent_data,
        data_size_gb=data_size_gb,
        latency_slo_ms=latency_ms,
        monthly_budget=monthly_budget,
        budget_currency=budget_currency,
        regions=regions,
        compliances=compliances,
        auth_required=auth_required,
        cache_required=cache_required,
        background_workers=background_workers,
        notes=list(dict.fromkeys(notes)),
    )
