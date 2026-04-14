from __future__ import annotations

import asyncio
from collections import defaultdict

from fastapi import WebSocket

from app.domain.models import ProgressEvent


class ProgressHub:
    def __init__(self) -> None:
        self._connections: dict[str, set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()

    async def connect(self, session_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections[session_id].add(websocket)

    async def disconnect(self, session_id: str, websocket: WebSocket) -> None:
        async with self._lock:
            self._connections[session_id].discard(websocket)
            if not self._connections[session_id]:
                self._connections.pop(session_id, None)

    async def publish(self, session_id: str, event: ProgressEvent) -> None:
        payload = event.to_dict()
        async with self._lock:
            targets = list(self._connections.get(session_id, set()))
        for websocket in targets:
            await websocket.send_json(payload)
