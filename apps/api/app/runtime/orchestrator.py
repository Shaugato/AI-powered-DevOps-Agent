from __future__ import annotations

import asyncio

from app.config import Settings
from app.domain.models import AwsReadOnlyContext, ProgressEvent, RepoContext, RepoInput
from app.domain.repo_inspector import inspect_repo
from app.runtime.knowledge_service import KnowledgeService
from app.runtime.pipeline import AdvisoryPipeline
from app.runtime.progress import ProgressHub
from app.runtime.store import SessionStore


class AdvisoryOrchestrator:
    def __init__(
        self,
        settings: Settings,
        store: SessionStore,
        progress_hub: ProgressHub,
        knowledge_service: KnowledgeService,
    ) -> None:
        self._settings = settings
        self._store = store
        self._progress_hub = progress_hub
        self._pipeline = AdvisoryPipeline(settings, knowledge_service)

    async def _emit(self, session_id: str, step: str, status: str, percent: int, message: str) -> None:
        event = ProgressEvent(step=step, status=status, percent=percent, message=message)
        await self._store.append_progress(session_id, event)
        await self._progress_hub.publish(session_id, event)

    async def run(
        self,
        session_id: str,
        repo_input: RepoInput | None,
        aws_context_id: str | None,
        repo_context: RepoContext | None = None,
        aws_context: AwsReadOnlyContext | None = None,
    ) -> None:
        session = await self._store.get_session(session_id)
        if not session:
            return

        try:
            if repo_context is None and repo_input:
                await self._emit(session_id, "inspect-repo", "running", 12, "Inspecting repository manifests, runtime hints, and key project files.")
                repo_context = inspect_repo(repo_input, allow_remote_clone=self._settings.allow_remote_repo_clone)
                await asyncio.sleep(0.05)

            if aws_context is None and aws_context_id:
                await self._emit(session_id, "load-aws-context", "running", 22, "Loading read-only AWS inventory context.")
                aws_context = await self._store.get_aws_context(aws_context_id)
                await asyncio.sleep(0.05)

            step_progress = {
                "requirement-intelligence": 36,
                "retrieve-knowledge": 50,
                "draft-plan": 62,
                "grounded-validation": 78,
                "finalize-plan": 92,
            }

            async def progress_callback(step: str, message: str) -> None:
                await self._emit(session_id, step, "running", step_progress.get(step, 60), message)
                await asyncio.sleep(0.03)

            plan_pack = await self._pipeline.generate_plan_pack(
                session.workload_name,
                session.requirement_text,
                repo_context,
                aws_context,
                progress_callback=progress_callback,
            )
            session.normalized_requirements = plan_pack.normalized_requirements
            session.requirement_analysis = plan_pack.requirement_analysis
            session.blueprint_summary = plan_pack.blueprint
            await self._store.update_session(session)
            await asyncio.sleep(0.05)

            await self._emit(session_id, "package-artifacts", "running", 97, "Packaging the validated AWS plan, deployment bundle, and review artifacts.")
            await self._store.complete_session(session_id, plan_pack)
            await self._emit(session_id, "complete", "completed", 100, "Validated AWS plan ready for review.")
        except Exception as exc:
            await self._store.fail_session(session_id, str(exc))
            await self._emit(session_id, "failed", "failed", 100, f"Session failed: {exc}")
