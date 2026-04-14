from __future__ import annotations

import asyncio
import copy
import uuid
from typing import Protocol

from app.config import Settings
from app.domain.models import (
    AdvisorySession,
    ArchitecturePlanPack,
    AssistantConversation,
    AwsReadOnlyContext,
    DeploymentRun,
    ProgressEvent,
    utc_now,
)
from app.runtime.postgres_store import PostgresSessionStore


class SessionStore(Protocol):
    async def create_session(self, workload_name: str, requirement_text: str) -> AdvisorySession: ...

    async def get_session(self, session_id: str) -> AdvisorySession | None: ...

    async def list_progress(self, session_id: str) -> list[ProgressEvent]: ...

    async def update_session(self, session: AdvisorySession) -> AdvisorySession: ...

    async def append_progress(self, session_id: str, event: ProgressEvent) -> None: ...

    async def complete_session(self, session_id: str, plan_pack: ArchitecturePlanPack) -> AdvisorySession: ...

    async def fail_session(self, session_id: str, message: str) -> AdvisorySession: ...

    async def save_aws_context(self, context: AwsReadOnlyContext) -> AwsReadOnlyContext: ...

    async def get_aws_context(self, context_id: str) -> AwsReadOnlyContext | None: ...

    async def create_conversation(self, workload_name: str = "") -> AssistantConversation: ...

    async def get_conversation(self, conversation_id: str) -> AssistantConversation | None: ...

    async def save_conversation(self, conversation: AssistantConversation) -> AssistantConversation: ...

    async def save_deployment_run(self, run: DeploymentRun) -> DeploymentRun: ...

    async def get_deployment_run(self, run_id: str) -> DeploymentRun | None: ...

    async def list_deployment_runs(self, session_id: str | None = None) -> list[DeploymentRun]: ...

    async def close(self) -> None: ...


class InMemorySessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, AdvisorySession] = {}
        self._aws_contexts: dict[str, AwsReadOnlyContext] = {}
        self._conversations: dict[str, AssistantConversation] = {}
        self._deployment_runs: dict[str, DeploymentRun] = {}
        self._lock = asyncio.Lock()

    async def create_session(self, workload_name: str, requirement_text: str) -> AdvisorySession:
        async with self._lock:
            session = AdvisorySession(
                id=uuid.uuid4().hex,
                status="queued",
                workload_name=workload_name,
                requirement_text=requirement_text,
            )
            self._sessions[session.id] = session
            return copy.deepcopy(session)

    async def get_session(self, session_id: str) -> AdvisorySession | None:
        async with self._lock:
            session = self._sessions.get(session_id)
            return copy.deepcopy(session) if session else None

    async def list_progress(self, session_id: str) -> list[ProgressEvent]:
        async with self._lock:
            session = self._sessions.get(session_id)
            return copy.deepcopy(session.progress_events) if session else []

    async def update_session(self, session: AdvisorySession) -> AdvisorySession:
        async with self._lock:
            session.updated_at = utc_now()
            self._sessions[session.id] = copy.deepcopy(session)
            return copy.deepcopy(session)

    async def append_progress(self, session_id: str, event: ProgressEvent) -> None:
        async with self._lock:
            session = self._sessions[session_id]
            session.progress_events.append(event)
            if event.status in {"queued", "running"}:
                session.status = "running"
            session.updated_at = utc_now()

    async def complete_session(self, session_id: str, plan_pack: ArchitecturePlanPack) -> AdvisorySession:
        async with self._lock:
            session = self._sessions[session_id]
            session.status = "completed"
            session.plan_pack = plan_pack
            session.normalized_requirements = plan_pack.normalized_requirements
            session.requirement_analysis = plan_pack.requirement_analysis
            session.blueprint_summary = plan_pack.blueprint
            session.updated_at = utc_now()
            return copy.deepcopy(session)

    async def fail_session(self, session_id: str, message: str) -> AdvisorySession:
        async with self._lock:
            session = self._sessions[session_id]
            session.status = "failed"
            session.error_message = message
            session.updated_at = utc_now()
            return copy.deepcopy(session)

    async def save_aws_context(self, context: AwsReadOnlyContext) -> AwsReadOnlyContext:
        async with self._lock:
            self._aws_contexts[context.id] = copy.deepcopy(context)
            return copy.deepcopy(context)

    async def get_aws_context(self, context_id: str) -> AwsReadOnlyContext | None:
        async with self._lock:
            context = self._aws_contexts.get(context_id)
            return copy.deepcopy(context) if context else None

    async def create_conversation(self, workload_name: str = "") -> AssistantConversation:
        async with self._lock:
            conversation = AssistantConversation(
                id=uuid.uuid4().hex,
                status="collecting",
                stage="intake",
                workload_name=workload_name,
            )
            self._conversations[conversation.id] = copy.deepcopy(conversation)
            return copy.deepcopy(conversation)

    async def get_conversation(self, conversation_id: str) -> AssistantConversation | None:
        async with self._lock:
            conversation = self._conversations.get(conversation_id)
            return copy.deepcopy(conversation) if conversation else None

    async def save_conversation(self, conversation: AssistantConversation) -> AssistantConversation:
        async with self._lock:
            conversation.updated_at = utc_now()
            self._conversations[conversation.id] = copy.deepcopy(conversation)
            return copy.deepcopy(conversation)

    async def save_deployment_run(self, run: DeploymentRun) -> DeploymentRun:
        async with self._lock:
            run.updated_at = utc_now()
            self._deployment_runs[run.id] = copy.deepcopy(run)
            return copy.deepcopy(run)

    async def get_deployment_run(self, run_id: str) -> DeploymentRun | None:
        async with self._lock:
            run = self._deployment_runs.get(run_id)
            return copy.deepcopy(run) if run else None

    async def list_deployment_runs(self, session_id: str | None = None) -> list[DeploymentRun]:
        async with self._lock:
            runs = list(self._deployment_runs.values())
            if session_id:
                runs = [run for run in runs if run.session_id == session_id]
            runs.sort(key=lambda item: item.created_at, reverse=True)
            return copy.deepcopy(runs)

    async def close(self) -> None:
        return None


async def create_session_store(settings: Settings) -> SessionStore:
    backend = getattr(settings, "session_store_backend", "auto")
    if backend == "inmemory" or not settings.database_url:
        return InMemorySessionStore()

    if backend in {"auto", "postgres"}:
        try:
            store = PostgresSessionStore(settings.database_url)
            await store.connect()
            return store
        except Exception:
            if backend == "postgres":
                raise
    return InMemorySessionStore()
