from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import asyncpg

from app.domain.models import AdvisorySession, ArchitecturePlanPack, AssistantConversation, AwsReadOnlyContext, DeploymentRun, ProgressEvent
from app.runtime.serialization import (
    advisory_session_from_dict,
    assistant_conversation_from_dict,
    aws_context_from_dict,
    deployment_run_from_dict,
    progress_event_from_dict,
)


class PostgresSessionStore:
    def __init__(self, database_url: str) -> None:
        self._database_url = database_url
        self._pool: asyncpg.Pool | None = None

    async def connect(self) -> None:
        self._pool = await asyncpg.create_pool(self._database_url)

    async def close(self) -> None:
        if self._pool:
            await self._pool.close()

    def _require_pool(self) -> asyncpg.Pool:
        if not self._pool:
            raise RuntimeError("Store is not connected.")
        return self._pool

    @staticmethod
    def _json_value(value: object, default: object) -> object:
        if value is None:
            return default
        if isinstance(value, str):
            return json.loads(value)
        return value

    async def create_session(self, workload_name: str, requirement_text: str) -> AdvisorySession:
        session = AdvisorySession(
            id=uuid.uuid4().hex,
            status="queued",
            workload_name=workload_name,
            requirement_text=requirement_text,
        )
        pool = self._require_pool()
        async with pool.acquire() as connection:
            await connection.execute(
                """
                insert into advisory_sessions (id, status, request_payload, progress_events, created_at, updated_at)
                values ($1, $2, $3::jsonb, $4::jsonb, $5, $6)
                """,
                session.id,
                session.status,
                json.dumps(session.to_dict()),
                json.dumps([]),
                session.created_at,
                session.updated_at,
            )
        return session

    async def get_session(self, session_id: str) -> AdvisorySession | None:
        pool = self._require_pool()
        async with pool.acquire() as connection:
            row = await connection.fetchrow(
                """
                select id, status, request_payload, plan_pack, progress_events, created_at, updated_at
                from advisory_sessions
                where id = $1
                """,
                session_id,
            )
        if not row:
            return None

        payload = dict(self._json_value(row["request_payload"], {}))
        progress_events = self._json_value(row["progress_events"], [])
        plan_pack = self._json_value(row["plan_pack"], None)

        payload["id"] = row["id"]
        payload["status"] = row["status"]
        payload["created_at"] = row["created_at"].isoformat()
        payload["updated_at"] = row["updated_at"].isoformat()
        payload["progress_events"] = progress_events
        payload["plan_pack"] = plan_pack
        if plan_pack:
            payload.setdefault("normalized_requirements", plan_pack.get("normalized_requirements"))
            payload.setdefault("requirement_analysis", plan_pack.get("requirement_analysis"))
            payload.setdefault("blueprint_summary", plan_pack.get("blueprint"))
        return advisory_session_from_dict(payload)

    async def list_progress(self, session_id: str) -> list[ProgressEvent]:
        pool = self._require_pool()
        async with pool.acquire() as connection:
            row = await connection.fetchrow("select progress_events from advisory_sessions where id = $1", session_id)
        if not row:
            return []
        progress_payload = self._json_value(row["progress_events"], [])
        return [progress_event_from_dict(item) for item in progress_payload]

    async def update_session(self, session: AdvisorySession) -> AdvisorySession:
        session.updated_at = datetime.now(timezone.utc)
        pool = self._require_pool()
        async with pool.acquire() as connection:
            await connection.execute(
                """
                update advisory_sessions
                set status = $2,
                    request_payload = $3::jsonb,
                    updated_at = $4
                where id = $1
                """,
                session.id,
                session.status,
                json.dumps(session.to_dict()),
                session.updated_at,
            )
        return session

    async def append_progress(self, session_id: str, event: ProgressEvent) -> None:
        pool = self._require_pool()
        async with pool.acquire() as connection:
            await connection.execute(
                """
                update advisory_sessions
                set progress_events = coalesce(progress_events, '[]'::jsonb) || $2::jsonb,
                    status = case when status = 'queued' then 'running' else status end,
                    updated_at = now()
                where id = $1
                """,
                session_id,
                json.dumps([event.to_dict()]),
            )

    async def complete_session(self, session_id: str, plan_pack: ArchitecturePlanPack) -> AdvisorySession:
        pool = self._require_pool()
        async with pool.acquire() as connection:
            await connection.execute(
                """
                update advisory_sessions
                set status = 'completed',
                    plan_pack = $2::jsonb,
                    updated_at = now()
                where id = $1
                """,
                session_id,
                json.dumps(plan_pack.to_dict()),
            )
        session = await self.get_session(session_id)
        if not session:
            raise KeyError(session_id)
        return session

    async def fail_session(self, session_id: str, message: str) -> AdvisorySession:
        session = await self.get_session(session_id)
        if not session:
            raise KeyError(session_id)
        session.status = "failed"
        session.error_message = message
        await self.update_session(session)
        return session

    async def save_aws_context(self, context: AwsReadOnlyContext) -> AwsReadOnlyContext:
        pool = self._require_pool()
        async with pool.acquire() as connection:
            await connection.execute(
                """
                insert into aws_contexts (id, payload)
                values ($1, $2::jsonb)
                on conflict (id) do update set payload = excluded.payload
                """,
                context.id,
                json.dumps(context.to_dict()),
            )
        return context

    async def get_aws_context(self, context_id: str) -> AwsReadOnlyContext | None:
        pool = self._require_pool()
        async with pool.acquire() as connection:
            row = await connection.fetchrow("select payload from aws_contexts where id = $1", context_id)
        if not row:
            return None
        payload = self._json_value(row["payload"], None)
        return aws_context_from_dict(payload if isinstance(payload, dict) else None)

    async def create_conversation(self, workload_name: str = "") -> AssistantConversation:
        conversation = AssistantConversation(
            id=uuid.uuid4().hex,
            status="collecting",
            stage="intake",
            workload_name=workload_name,
        )
        return await self.save_conversation(conversation)

    async def get_conversation(self, conversation_id: str) -> AssistantConversation | None:
        pool = self._require_pool()
        async with pool.acquire() as connection:
            row = await connection.fetchrow(
                """
                select payload from assistant_conversations where id = $1
                """,
                conversation_id,
            )
        if not row:
            return None
        payload = self._json_value(row["payload"], None)
        return assistant_conversation_from_dict(payload if isinstance(payload, dict) else None)

    async def save_conversation(self, conversation: AssistantConversation) -> AssistantConversation:
        conversation.updated_at = datetime.now(timezone.utc)
        pool = self._require_pool()
        async with pool.acquire() as connection:
            await connection.execute(
                """
                insert into assistant_conversations (id, status, stage, workload_name, payload, created_at, updated_at)
                values ($1, $2, $3, $4, $5::jsonb, $6, $7)
                on conflict (id) do update
                set status = excluded.status,
                    stage = excluded.stage,
                    workload_name = excluded.workload_name,
                    payload = excluded.payload,
                    updated_at = excluded.updated_at
                """,
                conversation.id,
                conversation.status,
                conversation.stage,
                conversation.workload_name,
                json.dumps(conversation.to_dict()),
                conversation.created_at,
                conversation.updated_at,
            )
        return conversation

    async def save_deployment_run(self, run: DeploymentRun) -> DeploymentRun:
        run.updated_at = datetime.now(timezone.utc)
        pool = self._require_pool()
        async with pool.acquire() as connection:
            await connection.execute(
                """
                insert into deployment_runs (id, session_id, status, payload, created_at, updated_at)
                values ($1, $2, $3, $4::jsonb, $5, $6)
                on conflict (id) do update
                set session_id = excluded.session_id,
                    status = excluded.status,
                    payload = excluded.payload,
                    updated_at = excluded.updated_at
                """,
                run.id,
                run.session_id,
                run.status,
                json.dumps(run.to_dict()),
                run.created_at,
                run.updated_at,
            )
        return run

    async def get_deployment_run(self, run_id: str) -> DeploymentRun | None:
        pool = self._require_pool()
        async with pool.acquire() as connection:
            row = await connection.fetchrow("select payload from deployment_runs where id = $1", run_id)
        if not row:
            return None
        payload = self._json_value(row["payload"], None)
        return deployment_run_from_dict(payload if isinstance(payload, dict) else None)

    async def list_deployment_runs(self, session_id: str | None = None) -> list[DeploymentRun]:
        pool = self._require_pool()
        query = "select payload from deployment_runs"
        args: tuple[object, ...] = ()
        if session_id:
            query += " where session_id = $1"
            args = (session_id,)
        query += " order by created_at desc"
        async with pool.acquire() as connection:
            rows = await connection.fetch(query, *args)
        runs: list[DeploymentRun] = []
        for row in rows:
            payload = self._json_value(row["payload"], None)
            run = deployment_run_from_dict(payload if isinstance(payload, dict) else None)
            if run:
                runs.append(run)
        return runs
