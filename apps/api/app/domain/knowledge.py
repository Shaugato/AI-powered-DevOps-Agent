from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path

from .models import KnowledgeCitation, RepoContext, RequirementSpec


KNOWLEDGE_PATH = Path(__file__).resolve().parent.parent / "data" / "knowledge_catalog.json"
STANDARDS_PATH = Path(__file__).resolve().parent.parent / "data" / "standards_catalog.json"
TOKEN_PATTERN = re.compile(r"[a-z0-9][a-z0-9\-]+")


@lru_cache(maxsize=1)
def load_knowledge_catalog() -> list[dict]:
    return json.loads(KNOWLEDGE_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_standards_catalog() -> list[dict]:
    return json.loads(STANDARDS_PATH.read_text(encoding="utf-8"))


def _tokenize(text: str) -> set[str]:
    return set(TOKEN_PATTERN.findall((text or "").lower()))



def _merge_unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    merged: list[str] = []
    for item in items:
        normalized = item.strip()
        if not normalized:
            continue
        lowered = normalized.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        merged.append(normalized)
    return merged



def _standard_as_knowledge(entry: dict) -> dict:
    expectation = entry.get("expectation", "")
    body = f"{entry.get('framework', '')} {entry.get('pillar', '')} {expectation}".strip()
    tags = [
        str(entry.get("framework", "standard")).lower(),
        str(entry.get("pillar", "guidance")).lower().replace(" ", "-"),
        str(entry.get("severity", "medium")).lower(),
        "standard",
    ]
    keywords = sorted(_tokenize(f"{entry.get('title', '')} {expectation}"))
    return {
        "id": entry["id"],
        "title": entry["title"],
        "summary": expectation,
        "body": body,
        "uri": entry.get("uri", ""),
        "tags": tags,
        "keywords": keywords,
    }



def prepare_grounding_entries(entries: list[dict]) -> list[dict]:
    prepared: list[dict] = []
    for entry in entries:
        title = str(entry.get("title", ""))
        summary = str(entry.get("summary", ""))
        body = str(entry.get("body", summary))
        tags = [str(tag) for tag in entry.get("tags", [])]
        keywords = _merge_unique(
            [
                *[str(keyword) for keyword in entry.get("keywords", [])],
                *sorted(_tokenize(title)),
                *sorted(_tokenize(summary)),
                *sorted(_tokenize(body)),
                *[tag.lower() for tag in tags],
            ]
        )
        search_text = "\n".join(
            [
                title,
                summary,
                body,
                " ".join(tags),
                " ".join(keywords),
            ]
        ).strip()
        prepared.append(
            {
                "id": entry["id"],
                "title": title,
                "summary": summary,
                "body": body,
                "uri": str(entry.get("uri", "")),
                "tags": tags,
                "keywords": keywords,
                "search_text": search_text,
            }
        )
    return prepared


@lru_cache(maxsize=1)
def load_grounding_catalog() -> list[dict]:
    catalog = [*load_knowledge_catalog(), *[_standard_as_knowledge(item) for item in load_standards_catalog()]]
    return prepare_grounding_entries(catalog)



def knowledge_corpus_terms(requirements: RequirementSpec, repo_context: RepoContext | None) -> set[str]:
    corpus_terms = _tokenize(requirements.raw_text)
    corpus_terms.update(_tokenize(" ".join(requirements.notes)))
    corpus_terms.update(_tokenize(requirements.runtime_family))
    corpus_terms.update(_tokenize(requirements.deployment_style))
    corpus_terms.update(_tokenize(requirements.database_kind))
    corpus_terms.update({region.lower() for region in requirements.regions})
    corpus_terms.update({framework.lower() for framework in requirements.compliances})
    if repo_context:
        corpus_terms.update(_tokenize(repo_context.runtime_family))
        corpus_terms.update(_tokenize(repo_context.packaging_strategy))
        corpus_terms.update(_tokenize(" ".join(repo_context.notes)))
    return corpus_terms



def build_grounding_query(requirements: RequirementSpec, repo_context: RepoContext | None) -> str:
    sections = [
        requirements.workload_name,
        requirements.raw_text,
        f"runtime_family={requirements.runtime_family}",
        f"deployment_style={requirements.deployment_style}",
        f"expected_rps={requirements.expected_rps}",
        f"database_kind={requirements.database_kind}",
        f"latency_slo_ms={requirements.latency_slo_ms}",
        f"regions={' '.join(requirements.regions)}",
        f"compliances={' '.join(requirements.compliances)}",
        " ".join(requirements.notes),
    ]
    if repo_context:
        sections.extend(
            [
                repo_context.repository,
                repo_context.runtime_family,
                repo_context.packaging_strategy,
                " ".join(repo_context.manifests.keys()),
                " ".join(repo_context.notes),
            ]
        )
    return "\n".join(section for section in sections if section).strip()



def _cosine_similarity(left: list[float] | None, right: list[float] | None) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return max(0.0, min(1.0, sum(a * b for a, b in zip(left, right)) / (left_norm * right_norm)))



def score_knowledge_entries(
    requirements: RequirementSpec,
    repo_context: RepoContext | None,
    entries: list[dict],
    query_embedding: list[float] | None = None,
) -> list[KnowledgeCitation]:
    corpus_terms = knowledge_corpus_terms(requirements, repo_context)
    citations: list[KnowledgeCitation] = []
    for entry in entries:
        keywords = {item.lower() for item in entry.get("keywords", [])}
        tags = {item.lower() for item in entry.get("tags", [])}
        title_terms = _tokenize(entry.get("title", ""))
        summary_terms = _tokenize(entry.get("summary", ""))
        body_terms = _tokenize(entry.get("body", ""))
        entry_terms = keywords.union(tags).union(title_terms).union(summary_terms).union(body_terms)

        keyword_hits = len(corpus_terms.intersection(keywords.union(title_terms).union(summary_terms).union(body_terms)))
        tag_hits = len(corpus_terms.intersection(tags))
        lexical_score = min(1.0, keyword_hits / max(len(entry_terms), 1) * 6.0)
        tag_score = min(1.0, tag_hits / max(len(tags), 1)) if tags else 0.0
        semantic_score = _cosine_similarity(query_embedding, entry.get("embedding"))

        heuristic_bonus = 0.0
        entry_id = str(entry.get("id", "")).lower()
        if requirements.runtime_family == "serverless" and ("serverless" in tags or entry_id == "serverless-fit"):
            heuristic_bonus += 0.08
        if requirements.database_kind == "postgres" and ("postgres" in tags or entry_id == "relational-postgres"):
            heuristic_bonus += 0.08
        if len(requirements.regions) > 1 and ("resilience" in tags or entry_id == "multi-region-dr"):
            heuristic_bonus += 0.06
        if "PCI-DSS" in requirements.compliances and ("pci" in tags or entry_id == "pci-controls"):
            heuristic_bonus += 0.08
        if repo_context and repo_context.packaging_strategy == "docker" and ("containers" in tags or entry_id == "container-fit"):
            heuristic_bonus += 0.06

        score = round((lexical_score * 0.42) + (tag_score * 0.18) + (semantic_score * 0.32) + heuristic_bonus, 3)
        if score < 0.16:
            continue
        citations.append(
            KnowledgeCitation(
                id=entry["id"],
                title=entry["title"],
                summary=entry["summary"],
                uri=entry["uri"],
                score=score,
                tags=entry.get("tags", []),
            )
        )

    citations.sort(key=lambda item: item.score, reverse=True)
    return citations[:8]



def retrieve_knowledge(
    requirements: RequirementSpec,
    repo_context: RepoContext | None,
    query_embedding: list[float] | None = None,
) -> list[KnowledgeCitation]:
    return score_knowledge_entries(requirements, repo_context, load_grounding_catalog(), query_embedding=query_embedding)
