from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol

import httpx

from app.config import Settings

TOKEN_PATTERN = re.compile(r"[a-z0-9][a-z0-9\-]+")


class EmbeddingService(Protocol):
    async def embed_texts(self, texts: list[str]) -> list[list[float]]: ...

    async def close(self) -> None: ...


def _normalize(vector: list[float]) -> list[float]:
    magnitude = math.sqrt(sum(value * value for value in vector))
    if magnitude == 0:
        return vector
    return [round(value / magnitude, 6) for value in vector]


class HashEmbeddingService:
    def __init__(self, dimensions: int = 8) -> None:
        self._dimensions = max(4, dimensions)

    def _embed(self, text: str) -> list[float]:
        vector = [0.0] * self._dimensions
        tokens = TOKEN_PATTERN.findall(text.lower())
        if not tokens:
            return vector
        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            bucket = digest[0] % self._dimensions
            sign = -1.0 if digest[1] % 2 else 1.0
            weight = 0.75 + (digest[2] / 255.0)
            vector[bucket] += sign * weight
        return _normalize(vector)

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    async def close(self) -> None:
        return None


class OpenAIEmbeddingService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._fallback = HashEmbeddingService(settings.embedding_dimensions)

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if not self._settings.openai_api_key:
            return await self._fallback.embed_texts(texts)

        request_payload: dict[str, object] = {
            "model": self._settings.embedding_model,
            "input": texts,
            "encoding_format": "float",
        }
        if self._settings.embedding_model.startswith("text-embedding-3"):
            request_payload["dimensions"] = self._settings.embedding_dimensions

        try:
            async with httpx.AsyncClient(timeout=self._settings.embedding_timeout_seconds) as client:
                response = await client.post(
                    f"{self._settings.openai_base_url}/embeddings",
                    headers={
                        "Authorization": f"Bearer {self._settings.openai_api_key}",
                        "Content-Type": "application/json",
                    },
                    json=request_payload,
                )
                response.raise_for_status()
                payload = response.json()
            data = sorted(payload.get("data", []), key=lambda item: item.get("index", 0))
            vectors = [list(item.get("embedding", [])) for item in data]
            if len(vectors) != len(texts):
                raise ValueError("Embedding response did not match the requested input count.")
            return [_normalize([float(value) for value in vector]) for vector in vectors]
        except Exception:
            return await self._fallback.embed_texts(texts)

    async def close(self) -> None:
        return None


def create_embedding_service(settings: Settings) -> EmbeddingService:
    provider = settings.embedding_provider
    if provider == "hash":
        return HashEmbeddingService(settings.embedding_dimensions)
    if provider == "openai":
        return OpenAIEmbeddingService(settings)
    if settings.openai_api_key:
        return OpenAIEmbeddingService(settings)
    return HashEmbeddingService(settings.embedding_dimensions)
