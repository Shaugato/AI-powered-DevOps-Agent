from __future__ import annotations

import asyncio
import io
import zipfile
from typing import cast

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from app.config import Settings
from app.contracts import (
    AdvisorySessionModel,
    AdvisorySessionRequestModel,
    ArchitecturePlanPackModel,
    AssistantConversationCreateRequestModel,
    AssistantConversationModel,
    AssistantMessageRequestModel,
    AwsConnectionRequestModel,
    AwsOnboardingPlanModel,
    AwsOnboardingRequestModel,
    AwsProvisioningRequestModel,
    AwsProvisioningResultModel,
    AwsReadOnlyContextModel,
    DeploymentRunModel,
    DeploymentRunRequestModel,
    EvaluationCaseModel,
    EvaluationRunModel,
    EvaluationRunRequestModel,
    RepoContextModel,
    RepoInputModel,
    SystemProfileModel,
    UserProfileModel,
)
from app.domain.models import AwsConnectionRequest, AwsOnboardingRequest, AwsProvisioningRequest, DeploymentRunRequest, RepoInput
from app.runtime.repo_intelligence import enrich_repo_context
from app.runtime.assistant import AssistantConversationService
from app.runtime.auth import UserProfile, current_user, require_role
from app.runtime.aws import test_aws_connection
from app.runtime.aws_onboarding import build_aws_onboarding_plan
from app.runtime.aws_provisioning import provision_aws_role
from app.runtime.evaluation import EvaluationService
from app.runtime.execution import DeploymentExecutionService
from app.runtime.knowledge_service import CatalogKnowledgeService, KnowledgeService, PostgresKnowledgeService, create_knowledge_service
from app.runtime.openai_runtime import OpenAIRuntimeError, text_to_speech, transcribe_audio
from app.runtime.orchestrator import AdvisoryOrchestrator
from app.runtime.postgres_store import PostgresSessionStore
from app.runtime.progress import ProgressHub
from app.runtime.store import InMemorySessionStore, SessionStore, create_session_store


settings = Settings.from_env()
progress_hub = ProgressHub()

app = FastAPI(title=settings.app_name, version="0.10.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.state.settings = settings
app.state.progress_hub = progress_hub
app.state.store = InMemorySessionStore()
app.state.knowledge_service = CatalogKnowledgeService(settings)
app.state.evaluation_service = EvaluationService(settings, app.state.knowledge_service)
app.state.orchestrator = AdvisoryOrchestrator(settings, app.state.store, progress_hub, app.state.knowledge_service)
app.state.execution_service = DeploymentExecutionService(settings, app.state.store)
app.state.assistant_service = AssistantConversationService(settings, app.state.store, app.state.orchestrator)


async def _maybe_close(resource: object) -> None:
    close = getattr(resource, "close", None)
    if callable(close):
        result = close()
        if asyncio.iscoroutine(result):
            await result


@app.on_event("startup")
async def startup_event() -> None:
    store = await create_session_store(settings)
    knowledge_service = await create_knowledge_service(settings)
    app.state.store = store
    app.state.knowledge_service = knowledge_service
    app.state.evaluation_service = EvaluationService(settings, knowledge_service)
    app.state.orchestrator = AdvisoryOrchestrator(settings, store, progress_hub, knowledge_service)
    app.state.execution_service = DeploymentExecutionService(settings, store)
    app.state.assistant_service = AssistantConversationService(settings, store, app.state.orchestrator)


@app.on_event("shutdown")
async def shutdown_event() -> None:
    await _maybe_close(app.state.store)
    await _maybe_close(app.state.knowledge_service)


def _store(request: Request) -> SessionStore:
    return cast(SessionStore, request.app.state.store)


def _knowledge_service(request: Request) -> KnowledgeService:
    return cast(KnowledgeService, request.app.state.knowledge_service)


def _evaluation_service(request: Request) -> EvaluationService:
    return cast(EvaluationService, request.app.state.evaluation_service)


def _orchestrator(request: Request) -> AdvisoryOrchestrator:
    return cast(AdvisoryOrchestrator, request.app.state.orchestrator)


def _execution_service(request: Request) -> DeploymentExecutionService:
    return cast(DeploymentExecutionService, request.app.state.execution_service)


def _assistant_service(request: Request) -> AssistantConversationService:
    return cast(AssistantConversationService, request.app.state.assistant_service)


def _store_backend_name(store: object) -> str:
    if isinstance(store, PostgresSessionStore):
        return "postgres"
    if isinstance(store, InMemorySessionStore):
        return "inmemory"
    return store.__class__.__name__.lower()


def _knowledge_backend_name(service: object) -> str:
    if isinstance(service, PostgresKnowledgeService):
        return "postgres"
    if isinstance(service, CatalogKnowledgeService):
        return "catalog"
    return service.__class__.__name__.lower()


@app.get("/health")
async def healthcheck() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/system-profile", response_model=SystemProfileModel)
async def system_profile(request: Request) -> SystemProfileModel:
    store = _store(request)
    knowledge_service = _knowledge_service(request)
    return SystemProfileModel.model_validate(
        {
            "apiVersion": app.version,
            "advisoryBoundary": "advisory-only",
            "authMode": settings.auth_mode,
            "aiProvider": settings.ai_provider,
            "openaiModel": settings.openai_model,
            "openaiConfigured": bool(settings.openai_api_key),
            "embeddingProvider": settings.embedding_provider,
            "embeddingModel": settings.embedding_model,
            "oidcIssuerUrl": settings.oidc_issuer_url,
            "oidcAudience": settings.oidc_audience,
            "cloudMutationEnabled": settings.allow_cloud_mutation,
            "sessionStoreBackend": _store_backend_name(store),
            "knowledgeBackend": _knowledge_backend_name(knowledge_service),
            "databaseConfigured": bool(settings.database_url),
            "redisConfigured": bool(settings.redis_url),
            "allowRemoteRepoClone": settings.allow_remote_repo_clone,
        }
    )


@app.get("/me", response_model=UserProfileModel)
async def get_me(user: UserProfile = Depends(current_user)) -> UserProfileModel:
    return UserProfileModel.model_validate(
        {"subject": user.subject, "displayName": user.display_name, "role": user.role}
    )


@app.post("/assistant/conversations", response_model=AssistantConversationModel, status_code=status.HTTP_201_CREATED)
async def create_assistant_conversation(
    request: Request,
    payload: AssistantConversationCreateRequestModel | None = None,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer", "viewer")),
) -> AssistantConversationModel:
    conversation = await _assistant_service(request).create_conversation(
        workload_name=payload.workload_name if payload else "",
        initial_message=payload.initial_message if payload else None,
    )
    return AssistantConversationModel.model_validate(conversation.to_dict())


@app.get("/assistant/conversations/{conversation_id}", response_model=AssistantConversationModel)
async def get_assistant_conversation(
    conversation_id: str,
    request: Request,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer", "viewer")),
) -> AssistantConversationModel:
    conversation = await _assistant_service(request).get_conversation(conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return AssistantConversationModel.model_validate(conversation.to_dict())


@app.post("/assistant/conversations/{conversation_id}/messages", response_model=AssistantConversationModel)
async def send_assistant_message(
    conversation_id: str,
    payload: AssistantMessageRequestModel,
    request: Request,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer", "viewer")),
) -> AssistantConversationModel:
    try:
        conversation = await _assistant_service(request).send_message(conversation_id, payload.message)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc
    return AssistantConversationModel.model_validate(conversation.to_dict())


@app.post("/assistant/conversations/{conversation_id}/repo-inspection", response_model=AssistantConversationModel)
async def inspect_conversation_repo(
    conversation_id: str,
    payload: RepoInputModel,
    request: Request,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer", "viewer")),
) -> AssistantConversationModel:
    try:
        conversation = await _assistant_service(request).inspect_repo(
            conversation_id,
            RepoInput(
                repo_url=payload.repo_url,
                branch=payload.branch,
                sub_path=payload.sub_path,
                local_path=payload.local_path,
            ),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc
    return AssistantConversationModel.model_validate(conversation.to_dict())


@app.post("/assistant/conversations/{conversation_id}/aws-connection", response_model=AssistantConversationModel)
async def connect_conversation_aws(
    conversation_id: str,
    payload: AwsConnectionRequestModel,
    request: Request,
    _: UserProfile = Depends(require_role("admin", "architect")),
) -> AssistantConversationModel:
    try:
        conversation = await _assistant_service(request).test_aws_connection(
            conversation_id,
            AwsConnectionRequest(
                label=payload.label,
                role_arn=payload.role_arn,
                external_id=payload.external_id,
                regions=payload.regions,
            ),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc
    return AssistantConversationModel.model_validate(conversation.to_dict())


@app.post("/assistant/conversations/{conversation_id}/aws-onboarding", response_model=AssistantConversationModel)
async def prepare_conversation_aws_onboarding(
    conversation_id: str,
    payload: AwsOnboardingRequestModel | None,
    request: Request,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer", "viewer")),
) -> AssistantConversationModel:
    plan_request = AwsOnboardingRequest(
        role_name=payload.role_name if payload else "ReadOnlyAutocloud",
        target_account_id=payload.target_account_id if payload else None,
        external_id=payload.external_id if payload else None,
        regions=payload.regions if payload else ["us-east-1", "eu-central-1"],
    )
    try:
        conversation = await _assistant_service(request).prepare_aws_setup(conversation_id, plan_request)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc
    return AssistantConversationModel.model_validate(conversation.to_dict())


@app.post("/assistant/conversations/{conversation_id}/aws-provisioning", response_model=AssistantConversationModel)
async def provision_conversation_aws_role(
    conversation_id: str,
    payload: AwsProvisioningRequestModel | None,
    request: Request,
    _: UserProfile = Depends(require_role("admin", "architect")),
) -> AssistantConversationModel:
    provision_request = AwsProvisioningRequest(
        role_name=payload.role_name if payload else "ReadOnlyAutocloud",
        target_account_id=payload.target_account_id if payload else None,
        external_id=payload.external_id if payload else None,
        regions=payload.regions if payload else ["us-east-1", "eu-central-1"],
        auto_validate=payload.auto_validate if payload else True,
    )
    try:
        conversation = await _assistant_service(request).provision_aws_role(conversation_id, provision_request)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc
    return AssistantConversationModel.model_validate(conversation.to_dict())


@app.post("/assistant/conversations/{conversation_id}/plan", response_model=AssistantConversationModel, status_code=status.HTTP_202_ACCEPTED)
async def create_plan_from_conversation(
    conversation_id: str,
    request: Request,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer")),
) -> AssistantConversationModel:
    try:
        conversation, _session = await _assistant_service(request).create_plan(conversation_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return AssistantConversationModel.model_validate(conversation.to_dict())


@app.post("/assistant/conversations/{conversation_id}/voice-transcription", response_model=AssistantConversationModel)
async def transcribe_conversation_voice(
    conversation_id: str,
    request: Request,
    audio: UploadFile = File(...),
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer", "viewer")),
) -> AssistantConversationModel:
    try:
        audio_bytes = await audio.read()
        transcript = await transcribe_audio(
            settings,
            audio_bytes=audio_bytes,
            filename=audio.filename or "voice-input.webm",
            content_type=audio.content_type or "audio/webm",
            preferred_model=settings.openai_voice_transcribe_model,
        )
        conversation = await _assistant_service(request).send_message(conversation_id, transcript.text)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc
    except OpenAIRuntimeError as exc:
        raise HTTPException(status_code=502, detail=f"Voice transcription failed: {exc}") from exc
    return AssistantConversationModel.model_validate(conversation.to_dict())


@app.get("/assistant/speech")
async def synthesize_assistant_speech(
    text: str,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer", "viewer")),
) -> StreamingResponse:
    try:
        audio_bytes, _model, media_type = await text_to_speech(
            settings,
            text=text,
            preferred_model=settings.openai_voice_tts_model,
            voice=settings.openai_voice,
        )
    except OpenAIRuntimeError as exc:
        raise HTTPException(status_code=502, detail=f"Speech synthesis failed: {exc}") from exc
    return StreamingResponse(io.BytesIO(audio_bytes), media_type=media_type)

@app.post("/aws-onboarding/plan", response_model=AwsOnboardingPlanModel)
async def create_aws_onboarding_plan(
    payload: AwsOnboardingRequestModel | None = None,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer", "viewer")),
) -> AwsOnboardingPlanModel:
    request_payload = AwsOnboardingRequest(
        role_name=payload.role_name if payload else "ReadOnlyAutocloud",
        target_account_id=payload.target_account_id if payload else None,
        external_id=payload.external_id if payload else None,
        regions=payload.regions if payload else ["us-east-1", "eu-central-1"],
    )
    plan = await build_aws_onboarding_plan(request_payload, settings)
    return AwsOnboardingPlanModel.model_validate(plan.to_dict())


@app.post("/aws-onboarding/provision", response_model=AwsProvisioningResultModel)
async def create_aws_onboarding_provisioning(
    payload: AwsProvisioningRequestModel | None,
    request: Request,
    user: UserProfile = Depends(require_role("admin", "architect")),
) -> AwsProvisioningResultModel:
    provision_request = AwsProvisioningRequest(
        role_name=payload.role_name if payload else "ReadOnlyAutocloud",
        target_account_id=payload.target_account_id if payload else None,
        external_id=payload.external_id if payload else None,
        regions=payload.regions if payload else ["us-east-1", "eu-central-1"],
        auto_validate=payload.auto_validate if payload else True,
    )
    result = await provision_aws_role(provision_request, settings)
    if result.aws_context:
        result.aws_context.notes.append(f"Provisioned by {user.display_name}.")
        await _store(request).save_aws_context(result.aws_context)
    return AwsProvisioningResultModel.model_validate(result.to_dict())


@app.get("/evaluations/cases", response_model=list[EvaluationCaseModel])
async def list_evaluation_cases(
    request: Request,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer", "viewer")),
) -> list[EvaluationCaseModel]:
    return [
        EvaluationCaseModel.model_validate(
            {
                "name": case.name,
                "prompt": case.prompt,
                "expectedCompute": case.expected_compute,
                "expectedDatabase": case.expected_database,
                "expectedNetwork": case.expected_network,
            }
        )
        for case in _evaluation_service(request).load_cases()
    ]


@app.post("/evaluations/run", response_model=EvaluationRunModel)
async def run_evaluations(
    request: Request,
    payload: EvaluationRunRequestModel | None = None,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer")),
) -> EvaluationRunModel:
    try:
        run = await _evaluation_service(request).run(payload.case_names if payload else None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return EvaluationRunModel.model_validate(run.to_dict())


@app.post("/repo-inspections", response_model=RepoContextModel)
async def create_repo_inspection(
    payload: RepoInputModel,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer", "viewer")),
) -> RepoContextModel:
    context = await enrich_repo_context(
        RepoInput(
            repo_url=payload.repo_url,
            branch=payload.branch,
            sub_path=payload.sub_path,
            local_path=payload.local_path,
        ),
        settings,
        allow_remote_clone=settings.allow_remote_repo_clone,
    )
    return RepoContextModel.model_validate(context.to_dict())


@app.post("/aws-connections/test", response_model=AwsReadOnlyContextModel)
async def create_aws_context(
    payload: AwsConnectionRequestModel,
    request: Request,
    user: UserProfile = Depends(require_role("admin", "architect")),
) -> AwsReadOnlyContextModel:
    context = await test_aws_connection(
        AwsConnectionRequest(
            label=payload.label,
            role_arn=payload.role_arn,
            external_id=payload.external_id,
            regions=payload.regions,
        ),
        settings,
    )
    context.notes.append(f"Validated by {user.display_name}.")
    await _store(request).save_aws_context(context)
    return AwsReadOnlyContextModel.model_validate(context.to_dict())


@app.post("/advisory-sessions", response_model=AdvisorySessionModel, status_code=status.HTTP_202_ACCEPTED)
async def create_advisory_session(
    payload: AdvisorySessionRequestModel,
    request: Request,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer")),
) -> AdvisorySessionModel:
    store = _store(request)
    session = await store.create_session(payload.workload_name, payload.requirement_text)
    repo_input = None
    if payload.repo_input:
        repo_input = RepoInput(
            repo_url=payload.repo_input.repo_url,
            branch=payload.repo_input.branch,
            sub_path=payload.repo_input.sub_path,
            local_path=payload.repo_input.local_path,
        )
    asyncio.create_task(_orchestrator(request).run(session.id, repo_input, payload.aws_context_id))
    stored = await store.get_session(session.id)
    if not stored:
        raise HTTPException(status_code=500, detail="Failed to persist session.")
    return AdvisorySessionModel.model_validate(stored.to_dict())


@app.get("/advisory-sessions/{session_id}", response_model=AdvisorySessionModel)
async def get_advisory_session(
    session_id: str,
    request: Request,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer", "viewer")),
) -> AdvisorySessionModel:
    session = await _store(request).get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")
    return AdvisorySessionModel.model_validate(session.to_dict())


@app.get("/advisory-sessions/{session_id}/artifacts", response_model=ArchitecturePlanPackModel)
async def get_artifacts(
    session_id: str,
    request: Request,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer", "viewer")),
) -> ArchitecturePlanPackModel:
    session = await _store(request).get_session(session_id)
    if not session or not session.plan_pack:
        raise HTTPException(status_code=409, detail="Plan pack is not ready.")
    return ArchitecturePlanPackModel.model_validate(session.plan_pack.to_dict())


@app.get("/advisory-sessions/{session_id}/artifacts/terraform.zip")
async def download_terraform_bundle(
    session_id: str,
    request: Request,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer", "viewer")),
) -> StreamingResponse:
    session = await _store(request).get_session(session_id)
    if not session or not session.plan_pack:
        raise HTTPException(status_code=409, detail="Plan pack is not ready.")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for terraform_file in session.plan_pack.terraform_draft.files:
            archive.writestr(terraform_file.path, terraform_file.content)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{session_id}-terraform.zip"'},
    )


@app.post("/deployments", response_model=DeploymentRunModel)
async def create_deployment_run(
    payload: DeploymentRunRequestModel,
    request: Request,
    _: UserProfile = Depends(require_role("admin", "architect")),
) -> DeploymentRunModel:
    try:
        run = await _execution_service(request).execute(
            DeploymentRunRequest(
                session_id=payload.session_id,
                provider=payload.provider,
                mode=payload.mode,
                approval_token=payload.approval_token,
                resume_run_id=payload.resume_run_id,
                target_regions=payload.target_regions,
            )
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Session or plan pack not found.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DeploymentRunModel.model_validate(run.to_dict())


@app.get("/deployments", response_model=list[DeploymentRunModel])
async def list_deployments(
    request: Request,
    session_id: str | None = None,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer", "viewer")),
) -> list[DeploymentRunModel]:
    runs = await _execution_service(request).list_runs(session_id)
    return [DeploymentRunModel.model_validate(run.to_dict()) for run in runs]


@app.get("/deployments/{run_id}", response_model=DeploymentRunModel)
async def get_deployment_run(
    run_id: str,
    request: Request,
    _: UserProfile = Depends(require_role("admin", "architect", "reviewer", "viewer")),
) -> DeploymentRunModel:
    run = await _execution_service(request).get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Deployment run not found.")
    return DeploymentRunModel.model_validate(run.to_dict())


@app.websocket("/ws/advisory-sessions/{session_id}")
async def advisory_session_ws(websocket: WebSocket, session_id: str) -> None:
    await progress_hub.connect(session_id, websocket)
    try:
        store = cast(SessionStore, websocket.app.state.store)
        for event in await store.list_progress(session_id):
            await websocket.send_json(event.to_dict())
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        await progress_hub.disconnect(session_id, websocket)








