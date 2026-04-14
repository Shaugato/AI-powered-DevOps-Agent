from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import Settings

from .models import ArchitectureBlueprint, CostEstimate, CostLineItem, FinOpsRecommendation, RequirementSpec

try:
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound
except ImportError:  # pragma: no cover
    boto3 = None
    BotoCoreError = Exception
    ClientError = Exception
    NoCredentialsError = Exception
    ProfileNotFound = Exception


DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "pricing_catalog.json"
MONTHLY_HOURS = 730
AWS_REGION_NAMES = {
    "us-east-1": "US East (N. Virginia)",
    "us-east-2": "US East (Ohio)",
    "us-west-2": "US West (Oregon)",
    "eu-central-1": "EU (Frankfurt)",
    "eu-west-1": "EU (Ireland)",
    "ap-southeast-2": "Asia Pacific (Sydney)",
    "ap-northeast-1": "Asia Pacific (Tokyo)",
}
FX_TO_USD = {"USD": 1.0, "AUD": 0.66, "EUR": 1.08}


@lru_cache(maxsize=1)
def _load_catalog() -> dict:
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _default_settings() -> Settings:
    return Settings.from_env()


def _base_cost(key: str) -> dict:
    return _load_catalog()[key]


def _source_session(settings: Settings):
    if boto3 is None:
        return None
    kwargs: dict[str, Any] = {}
    if settings.aws_profile_name:
        kwargs["profile_name"] = settings.aws_profile_name
    if settings.aws_default_region:
        kwargs["region_name"] = settings.aws_default_region
    return boto3.Session(**kwargs)


def _pricing_client(settings: Settings):
    source_session = _source_session(settings)
    if source_session is None:
        return None
    return source_session.client("pricing", region_name="us-east-1")


def _first_price_per_unit(payload: dict) -> float | None:
    for term in payload.get("terms", {}).get("OnDemand", {}).values():
        for dimension in term.get("priceDimensions", {}).values():
            usd = dimension.get("pricePerUnit", {}).get("USD")
            if usd:
                try:
                    return float(usd)
                except ValueError:
                    continue
    return None


def _get_products_price(settings: Settings, service_code: str, filters: list[dict[str, str]]) -> float | None:
    if boto3 is None:
        return None
    try:
        client = _pricing_client(settings)
        if client is None:
            return None
        response = client.get_products(ServiceCode=service_code, Filters=filters, MaxResults=10)
        price_list = response.get("PriceList", [])
        for item in price_list:
            payload = json.loads(item)
            price = _first_price_per_unit(payload)
            if price is not None:
                return price
    except (ClientError, BotoCoreError, NoCredentialsError, ProfileNotFound, ValueError):
        return None
    return None


def _location(region_code: str) -> str:
    return AWS_REGION_NAMES.get(region_code, AWS_REGION_NAMES["us-east-1"])


def _live_ec2_monthly(settings: Settings, region_code: str) -> float | None:
    price = _get_products_price(
        settings,
        "AmazonEC2",
        [
            {"Type": "TERM_MATCH", "Field": "location", "Value": _location(region_code)},
            {"Type": "TERM_MATCH", "Field": "instanceType", "Value": "t4g.medium"},
            {"Type": "TERM_MATCH", "Field": "operatingSystem", "Value": "Linux"},
            {"Type": "TERM_MATCH", "Field": "tenancy", "Value": "Shared"},
            {"Type": "TERM_MATCH", "Field": "preInstalledSw", "Value": "NA"},
            {"Type": "TERM_MATCH", "Field": "capacitystatus", "Value": "Used"},
        ],
    )
    return round(price * MONTHLY_HOURS, 2) if price is not None else None


def _live_rds_monthly(settings: Settings, region_code: str) -> float | None:
    price = _get_products_price(
        settings,
        "AmazonRDS",
        [
            {"Type": "TERM_MATCH", "Field": "location", "Value": _location(region_code)},
            {"Type": "TERM_MATCH", "Field": "instanceType", "Value": "db.t4g.medium"},
            {"Type": "TERM_MATCH", "Field": "databaseEngine", "Value": "PostgreSQL"},
            {"Type": "TERM_MATCH", "Field": "deploymentOption", "Value": "Multi-AZ"},
        ],
    )
    return round(price * MONTHLY_HOURS, 2) if price is not None else None


def _line_item(name: str, monthly_usd: float, rationale: str) -> CostLineItem:
    return CostLineItem(name=name, monthly_usd=round(monthly_usd, 2), rationale=rationale)


def _approx_budget_usd(requirements: RequirementSpec) -> float | None:
    if requirements.monthly_budget is None:
        return None
    rate = FX_TO_USD.get((requirements.budget_currency or "USD").upper(), 1.0)
    return round(requirements.monthly_budget * rate, 2)


def _finops_recommendations(requirements: RequirementSpec, blueprint: ArchitectureBlueprint, total_monthly_usd: float) -> list[FinOpsRecommendation]:
    recommendations: list[FinOpsRecommendation] = []
    budget_usd = _approx_budget_usd(requirements)
    if blueprint.compute_service in {"aws_ec2", "aws_ecs_fargate", "aws_eks"} and requirements.expected_rps >= 1500:
        recommendations.append(
            FinOpsRecommendation(
                title="Evaluate Savings Plans",
                detail="The workload shows a persistent production baseline where compute commitment discounts are usually more effective than pure on-demand pricing.",
                estimated_monthly_savings_usd=round(total_monthly_usd * 0.12, 2),
                effort="medium",
                action="Compare the baseline compute envelope against 1-year or 3-year Compute Savings Plans before production rollout.",
            )
        )
    if requirements.background_workers or requirements.bursty_traffic:
        recommendations.append(
            FinOpsRecommendation(
                title="Segment burst or async capacity",
                detail="Burst-oriented or non-critical workloads are good candidates for separate autoscaling envelopes and lower-priority capacity strategies.",
                estimated_monthly_savings_usd=round(total_monthly_usd * 0.08, 2),
                effort="medium",
                action="Run non-critical worker capacity independently and evaluate spot-friendly execution paths where interruption tolerance exists.",
            )
        )
    if requirements.data_size_gb >= 1024:
        recommendations.append(
            FinOpsRecommendation(
                title="Review storage tiering and retention",
                detail="Large stateful footprints often accumulate hidden backup, snapshot, and log-retention costs faster than compute spend.",
                estimated_monthly_savings_usd=round(total_monthly_usd * 0.05, 2),
                effort="low",
                action="Set explicit retention, snapshot, and archive policies for database backups, logs, and object storage.",
            )
        )
    if len(requirements.regions) > 1:
        recommendations.append(
            FinOpsRecommendation(
                title="Audit multi-region premium",
                detail="Cross-region delivery, replication, and failover services improve resilience but create a meaningful fixed-cost premium.",
                estimated_monthly_savings_usd=round(total_monthly_usd * 0.06, 2),
                effort="low",
                action="Validate the active-passive or active-active posture against the target RTO and RPO before locking in regional duplication.",
            )
        )
    if budget_usd is not None and total_monthly_usd > budget_usd:
        recommendations.append(
            FinOpsRecommendation(
                title="Current plan is above the stated budget",
                detail="The current architecture estimate is above the monthly budget target provided by the user.",
                estimated_monthly_savings_usd=round(total_monthly_usd - budget_usd, 2),
                effort="medium",
                action="Prefer static hosting, Lambda, lighter observability, and no managed database unless persistence is explicitly required.",
            )
        )
    return recommendations


def estimate_costs(
    requirements: RequirementSpec,
    blueprint: ArchitectureBlueprint,
    settings: Settings | None = None,
) -> CostEstimate:
    settings = settings or _default_settings()
    line_items: list[CostLineItem] = []
    live_hits = 0

    edge = _base_cost("route53_cloudfront")
    line_items.append(_line_item("Route 53 + CloudFront", edge["base_monthly"], edge["description"]))

    if "aws_alb" in blueprint.delivery_services:
        alb = _base_cost("application_load_balancer")
        line_items.append(_line_item("Application Load Balancer", alb["base_monthly"], alb["description"]))

    compute = _base_cost(blueprint.compute_service)
    compute_cost = compute["base_monthly"]
    if requirements.expected_rps >= 3000:
        compute_cost *= compute.get("high_throughput_multiplier", 1.0)
    if blueprint.compute_service == "aws_ec2":
        live_compute = _live_ec2_monthly(settings, requirements.regions[0])
        if live_compute is not None:
            compute_cost = live_compute
            live_hits += 1
    compute_name = {
        "aws_s3_static_site": "S3 Static Site",
        "aws_lambda": "AWS Lambda",
    }.get(blueprint.compute_service, blueprint.compute_service.replace("aws_", "").replace("_", " ").title())
    line_items.append(_line_item(compute_name, compute_cost, compute["description"]))

    if blueprint.compute_service == "aws_lambda" and "aws_api_gateway" in blueprint.delivery_services:
        api_gateway = _base_cost("aws_api_gateway")
        line_items.append(_line_item("API Gateway", api_gateway["base_monthly"], api_gateway["description"]))

    if blueprint.database_service != "none":
        database = _base_cost(blueprint.database_service)
        database_cost = database["base_monthly"]
        if requirements.data_size_gb >= 1024:
            database_cost *= database.get("large_storage_multiplier", 1.0)
        if blueprint.database_service in {"aws_rds_postgresql", "aws_aurora_postgresql"}:
            live_database = _live_rds_monthly(settings, requirements.regions[0])
            if live_database is not None:
                database_cost = live_database * (1.2 if blueprint.database_service == "aws_aurora_postgresql" else 1.0)
                live_hits += 1
        line_items.append(_line_item(blueprint.database_service.replace("aws_", "").replace("_", " ").title(), database_cost, database["description"]))

    if blueprint.cache_service:
        cache = _base_cost(blueprint.cache_service)
        line_items.append(_line_item("ElastiCache Redis", cache["base_monthly"], cache["description"]))

    if "aws_global_accelerator" in blueprint.delivery_services:
        ga = _base_cost("global_accelerator")
        line_items.append(_line_item("Global Accelerator", ga["base_monthly"], ga["description"]))

    if "aws_waf" in blueprint.security_services:
        waf = _base_cost("aws_waf")
        line_items.append(_line_item("AWS WAF", waf["base_monthly"], waf["description"]))

    observability = _base_cost("observability_stack")
    if blueprint.observability_services:
        observability_cost = observability["base_monthly"]
        observability_rationale = observability["description"]
        if "aws_xray" not in blueprint.observability_services or len(blueprint.observability_services) < 2:
            observability_cost = round(observability_cost * 0.45, 2)
            observability_rationale = "Reduced observability mode keeps a lighter monitoring baseline but removes part of the tracing surface."
        line_items.append(_line_item("Observability Baseline", observability_cost, observability_rationale))

    total = round(sum(item.monthly_usd for item in line_items), 2)
    recommendations = _finops_recommendations(requirements, blueprint, total)
    pricing_source = "catalog"
    if live_hits:
        pricing_source = "mixed-live-catalog" if live_hits < 2 else "live-aws-price-list"
    assumptions = [
        "The estimate includes a baseline production footprint for the currently selected AWS architecture pattern.",
        "Where available, AWS Price List API lookups were used for representative compute or database SKUs; the remaining services fall back to the local advisory catalog.",
        "Savings Plans, Reserved Instances, Spot pricing, data transfer out, and enterprise discount programs are not automatically applied.",
        "Storage growth, IOPS, request volume, and log ingestion are modeled conservatively rather than as contractual forecasts.",
    ]
    if requirements.monthly_budget is not None and requirements.budget_currency:
        assumptions.append(f"User budget target: {requirements.budget_currency} {requirements.monthly_budget:g} per month.")
        budget_usd = _approx_budget_usd(requirements)
        if budget_usd is not None:
            assumptions.append("The estimate is compared against the budget using an approximate advisory FX conversion when the budget is not in USD.")
    return CostEstimate(
        currency="USD",
        total_monthly_usd=total,
        assumptions=assumptions,
        line_items=line_items,
        pricing_source=pricing_source,
        recommendations=recommendations,
    )

