from __future__ import annotations

import json

from redis.asyncio import Redis

from app.domain.models import ProgressEvent


class RedisProgressPublisher:
    def __init__(self, redis_url: str) -> None:
        self._redis = Redis.from_url(redis_url, decode_responses=True)

    async def publish(self, session_id: str, event: ProgressEvent) -> None:
        await self._redis.publish(f"advisory-session:{session_id}", json.dumps(event.to_dict()))
