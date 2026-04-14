from __future__ import annotations

import asyncio
from typing import Protocol

import asyncpg

from app.config import Settings
from app.domain.knowledge import build_grounding_query, load_grounding_catalog, score_knowledge_entries
from app.domain.models import KnowledgeCitation, RepoContext, RequirementSpec
from app.runtime.embeddings import EmbeddingService, create_embedding_service


class KnowledgeService(Protocol):
    async def retrieve(self, requirements: RequirementSpec, repo_context: RepoContext | None) -> list[KnowledgeCitation]: ...

    async def close(self) -> None: ...



def _vector_literal(values: list[float]) -> str:
    return "[" + ",".join(f"{value:.6f}" for value in values) + "]"



def _parse_vector(value: object) -> list[float] | None:
    if value is None:
        return None
    if isinstance(value, list):
        return [float(item) for item in value]
    text = str(value).strip().strip("[]")
    if not text:
        return None
    return [float(item) for item in text.split(",")]


class CatalogKnowledgeService:
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or Settings()
        self._embedder: EmbeddingService = create_embedding_service(self._settings)
        self._entries = [dict(entry) for entry in load_grounding_catalog()]
        self._prepared = False
        self._lock = asyncio.Lock()

    async def _ensure_embeddings(self) -> None:
        if self._prepared:
            return
        async with self._lock:
            if self._prepared:
                return
            vectors = await self._embedder.embed_texts([entry["search_text"] for entry in self._entries])
            for entry, vector in zip(self._entries, vectors):
                entry["embedding"] = vector
            self._prepared = True

    async def retrieve(self, requirements: RequirementSpec, repo_context: RepoContext | None) -> list[KnowledgeCitation]:
        await self._ensure_embeddings()
        query_vector = (await self._embedder.embed_texts([build_grounding_query(requirements, repo_context)]))[0]
        return score_knowledge_entries(requirements, repo_context, self._entries, query_embedding=query_vector)

    async def close(self) -> None:
        await self._embedder.close()


class PostgresKnowledgeService:
    def __init__(self, settings: Settings, bootstrap_on_startup: bool = True) -> None:
        self._settings = settings
        self._database_url = settings.database_url
        self._bootstrap_on_startup = bootstrap_on_startup
        self._pool: asyncpg.Pool | None = None
        self._embedder: EmbeddingService = create_embedding_service(settings)

    async def connect(self) -> None:
        self._pool = await asyncpg.create_pool(self._database_url)
        if self._bootstrap_on_startup:
            await self.bootstrap_catalog()

    async def close(self) -> None:
        await self._embedder.close()
        if self._pool:
            await self._pool.close()

    def _require_pool(self) -> asyncpg.Pool:
        if not self._pool:
            raise RuntimeError("Knowledge service is not connected.")
        return self._pool

    async def bootstrap_catalog(self) -> None:
        pool = self._require_pool()
        entries = [dict(entry) for entry in load_grounding_catalog()]
        vectors = await self._embedder.embed_texts([entry["search_text"] for entry in entries])
        async with pool.acquire() as connection:
            for entry, vector in zip(entries, vectors):
                await connection.execute(
                    """
                    insert into knowledge_chunks (id, title, summary, body, uri, tags, embedding)
                    values ($1, $2, $3, $4, $5, $6, $7::vector)
                    on conflict (id) do update
                    set title = excluded.title,
                        summary = excluded.summary,
                        body = excluded.body,
                        uri = excluded.uri,
                        tags = excluded.tags,
                        embedding = excluded.embedding
                    """,
                    entry["id"],
                    entry["title"],
                    entry["summary"],
                    entry["body"],
                    entry["uri"],
                    entry.get("tags", []),
                    _vector_literal(vector),
                )

    async def retrieve(self, requirements: RequirementSpec, repo_context: RepoContext | None) -> list[KnowledgeCitation]:
        pool = self._require_pool()
        query_vector = (await self._embedder.embed_texts([build_grounding_query(requirements, repo_context)]))[0]
        rows: list[asyncpg.Record]
        async with pool.acquire() as connection:
            try:
                rows = await connection.fetch(
                    """
                    select id, title, summary, body, uri, tags, embedding::text as embedding
                    from knowledge_chunks
                    where embedding is not null
                    order by embedding <=> $1::vector
                    limit 16
                    """,
                    _vector_literal(query_vector),
                )
            except Exception:
                rows = await connection.fetch(
                    "select id, title, summary, body, uri, tags, embedding::text as embedding from knowledge_chunks"
                )
        entries = [
            {
                "id": row["id"],
                "title": row["title"],
                "summary": row["summary"],
                "body": row["body"],
                "uri": row["uri"],
                "tags": list(row["tags"] or []),
                "keywords": [],
                "embedding": _parse_vector(row["embedding"]),
            }
            for row in rows
        ]
        return score_knowledge_entries(requirements, repo_context, entries, query_embedding=query_vector)


async def create_knowledge_service(settings: Settings) -> KnowledgeService:
    backend = getattr(settings, "knowledge_backend", "auto")
    if backend == "catalog" or not settings.database_url:
        return CatalogKnowledgeService(settings)

    if backend in {"auto", "postgres"}:
        try:
            service = PostgresKnowledgeService(
                settings,
                bootstrap_on_startup=getattr(settings, "bootstrap_knowledge_on_startup", True),
            )
            await service.connect()
            return service
        except Exception:
            if backend == "postgres":
                raise
    return CatalogKnowledgeService(settings)
