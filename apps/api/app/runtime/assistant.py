from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass
from typing import Any

from app.config import Settings
from app.domain.models import (
    AdvisorySession,
    AssistantConversation,
    AssistantMessage,
    AwsConnectionRequest,
    AwsOnboardingPlan,
    AwsOnboardingRequest,
    AwsProvisioningRequest,
    RepoInput,
    RequirementAnalysis,
)
from app.runtime.repo_intelligence import enrich_repo_context
from app.runtime.aws import test_aws_connection
from app.runtime.aws_onboarding import build_aws_onboarding_plan
from app.runtime.aws_provisioning import provision_aws_role
from app.runtime.intelligence import RequirementIntelligenceService
from app.runtime.openai_runtime import OpenAIRuntimeError, request_json_schema
from app.runtime.orchestrator import AdvisoryOrchestrator
from app.runtime.store import SessionStore


SLOT_ORDER: list[tuple[str, str]] = [
    ("goal", "What are you trying to launch, and what does the app do?"),
    ("traffic", "How much traffic or how many users do you expect at launch?"),
    ("data", "What kind of data does the app store, and is any of it sensitive?"),
    ("regions", "Where should the app be fast or highly available?"),
    ("repo", "Can you share a GitHub repository URL or a local project path so I can inspect the project?"),
    ("extra", "Anything else I should know before I build the first plan?"),
]


@dataclass(slots=True)
class AssistantDraft:
    title: str
    body: str
    next_focus: str | None
    next_question: str | None
    provider: str = "heuristic"
    model: str | None = None
    error: str | None = None


class HeuristicAssistantReplyProvider:
    def compose(self, conversation: AssistantConversation, analysis: RequirementAnalysis | None) -> AssistantDraft:
        next_focus = _next_focus(conversation)
        if next_focus:
            prompt = dict(SLOT_ORDER)[next_focus]
            title = _slot_title(next_focus)
            body = "Thanks. "
            if analysis and analysis.summary:
                body += f"So far I understand this as: {analysis.summary} "
            body += prompt
            return AssistantDraft(title=title, body=body.strip(), next_focus=next_focus, next_question=prompt)

        body = "I have enough information to create a first AWS deployment plan. If you want, I can now turn this into a reviewed plan and keep refining it with you."
        if analysis and analysis.ambiguities:
            body += f" The main open question is: {analysis.ambiguities[0].question}"
        return AssistantDraft(
            title="Ready to build the first plan",
            body=body,
            next_focus=None,
            next_question=None,
        )


class OpenAIAssistantReplyProvider:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._fallback = HeuristicAssistantReplyProvider()

    def _schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "reply_title": {"type": "string"},
                "reply_body": {"type": "string"},
                "next_focus": {"type": ["string", "null"]},
                "next_question": {"type": ["string", "null"]},
            },
            "required": ["reply_title", "reply_body", "next_focus", "next_question"],
        }

    async def compose(self, conversation: AssistantConversation, analysis: RequirementAnalysis | None) -> AssistantDraft:
        if not self._settings.openai_api_key:
            return self._fallback.compose(conversation, analysis)

        next_focus = _next_focus(conversation)
        state_payload = {
            "status": conversation.status,
            "stage": conversation.stage,
            "workload_name": conversation.workload_name,
            "summary": conversation.summary,
            "current_focus": conversation.current_focus,
            "collected_inputs": conversation.collected_inputs,
            "repo_context": conversation.repo_context.to_dict() if conversation.repo_context else None,
            "aws_context": conversation.aws_context.to_dict() if conversation.aws_context else None,
            "latest_messages": [message.to_dict() for message in conversation.messages[-6:]],
            "analysis": analysis.to_dict() if analysis else None,
            "next_focus": next_focus,
            "suggested_next_question": dict(SLOT_ORDER).get(next_focus) if next_focus else None,
        }
        try:
            response = await request_json_schema(
                self._settings,
                system_prompt=(
                    "You are AutoCloud, a friendly cloud deployment assistant for non-DevOps users. "
                    "Reply in plain English, keep it short, avoid jargon, and ask only one follow-up question at a time. "
                    "Use the repo summary and AWS account notes when they are available. If enough information is available, say you are ready to build the first plan."
                ),
                user_payload=state_payload,
                schema_name="assistant_reply",
                schema=self._schema(),
            )
            reply_payload = response.payload
            return AssistantDraft(
                title=reply_payload["reply_title"],
                body=reply_payload["reply_body"],
                next_focus=reply_payload.get("next_focus"),
                next_question=reply_payload.get("next_question"),
                provider="openai",
                model=response.model,
            )
        except OpenAIRuntimeError as exc:
            draft = self._fallback.compose(conversation, analysis)
            draft.error = str(exc)
            return draft


class AssistantConversationService:
    def __init__(self, settings: Settings, store: SessionStore, orchestrator: AdvisoryOrchestrator) -> None:
        self._settings = settings
        self._store = store
        self._orchestrator = orchestrator
        self._intelligence = RequirementIntelligenceService(settings)
        if settings.ai_provider == "openai":
            self._reply_provider: Any = OpenAIAssistantReplyProvider(settings)
        else:
            self._reply_provider = HeuristicAssistantReplyProvider()

    async def create_conversation(self, workload_name: str = "", initial_message: str | None = None) -> AssistantConversation:
        conversation = await self._store.create_conversation(workload_name)
        conversation.messages = [
            self._message(
                "assistant",
                "AutoCloud assistant",
                "Hi. I can help you understand your app, prepare the AWS setup, and build a deployment plan one step at a time.",
            ),
            self._message("assistant", _slot_title("goal"), dict(SLOT_ORDER)["goal"]),
        ]
        conversation.current_focus = "goal"
        conversation.summary = "Waiting for the first app description."
        await self._store.save_conversation(conversation)
        if initial_message:
            return await self.send_message(conversation.id, initial_message)
        return conversation

    async def get_conversation(self, conversation_id: str) -> AssistantConversation | None:
        conversation = await self._store.get_conversation(conversation_id)
        if not conversation:
            return None
        updated = await self._sync_linked_session(conversation)
        if updated.updated_at != conversation.updated_at or updated.status != conversation.status:
            await self._store.save_conversation(updated)
        return updated

    async def send_message(self, conversation_id: str, message: str) -> AssistantConversation:
        conversation = await self._require_conversation(conversation_id)
        conversation = await self._sync_linked_session(conversation)
        user_text = message.strip()
        if not user_text:
            return conversation

        conversation.messages.append(self._message("user", "You", user_text))

        if self._looks_like_aws_troubleshooting(user_text):
            draft = self._aws_troubleshooting_reply(conversation, user_text)
            conversation.messages.append(self._message("assistant", draft.title, draft.body, metadata={"provider": draft.provider, "model": draft.model or "", "error": draft.error or ""}))
            saved = await self._store.save_conversation(conversation)
            return saved

        force_plan_focus = conversation.stage == "review" or conversation.status in {"planning", "plan_ready"} or bool(conversation.linked_session_id)
        focus = "plan" if force_plan_focus else (conversation.current_focus or _next_focus(conversation) or "goal")
        normalized = user_text.lower()
        if normalized in {"skip", "skip for now", "not sure", "i don't know", "unsure"}:
            conversation.collected_inputs.setdefault(focus, "")
        else:
            if focus == "plan" and conversation.collected_inputs.get("plan"):
                conversation.collected_inputs["plan"] = f"{conversation.collected_inputs['plan']}\n{user_text}".strip()
            else:
                conversation.collected_inputs[focus] = user_text

        self._derive_state_from_inputs(conversation)
        requirement_text = _build_requirement_text(conversation)
        analysis: RequirementAnalysis | None = None
        if requirement_text:
            _, analysis = await self._intelligence.analyze(
                conversation.workload_name or "autocloud-workload",
                requirement_text,
                conversation.repo_context,
                conversation.aws_context,
            )
        conversation.summary = _conversation_summary(conversation, analysis)
        next_focus = None if focus == "plan" else _next_focus(conversation)
        conversation.current_focus = next_focus or "plan"
        if next_focus is None:
            conversation.status = "ready_for_plan"
            conversation.stage = "review"
        else:
            conversation.status = "collecting"
            conversation.stage = "intake"

        draft_result = self._reply_provider.compose(conversation, analysis)
        draft = await draft_result if asyncio.iscoroutine(draft_result) else draft_result
        conversation.messages.append(self._message("assistant", draft.title, draft.body, metadata={"provider": draft.provider, "model": draft.model or "", "error": draft.error or ""}))
        saved = await self._store.save_conversation(conversation)
        return saved

    async def inspect_repo(self, conversation_id: str, repo_input: RepoInput) -> AssistantConversation:
        conversation = await self._require_conversation(conversation_id)
        try:
            repo_context = await enrich_repo_context(repo_input, self._settings, allow_remote_clone=self._settings.allow_remote_repo_clone)
        except Exception as exc:
            conversation.messages.append(
                self._message(
                    "assistant",
                    "I could not inspect the project yet",
                    f"I hit this issue while checking the repo or local path: {exc}. Double-check the path or access, then try again.",
                )
            )
            return await self._store.save_conversation(conversation)

        conversation.repo_input = repo_input
        conversation.repo_context = repo_context
        if repo_input.repo_url or repo_input.local_path:
            conversation.collected_inputs["repo"] = repo_input.repo_url or repo_input.local_path or ""
        self._derive_state_from_inputs(conversation)

        requirement_text = _build_requirement_text(conversation)
        analysis: RequirementAnalysis | None = None
        if requirement_text:
            _, analysis = await self._intelligence.analyze(
                conversation.workload_name or "autocloud-workload",
                requirement_text,
                conversation.repo_context,
                conversation.aws_context,
            )
        conversation.summary = _conversation_summary(conversation, analysis)
        next_focus = _next_focus(conversation)
        conversation.current_focus = next_focus or "plan"
        if next_focus is None:
            conversation.status = "ready_for_plan"
            conversation.stage = "review"
        else:
            conversation.status = "collecting"
            conversation.stage = "intake"

        repo_follow_up = repo_context.analysis_summary or "I will use what I learned from the repo when I build the plan."
        git_note = next((note for note in repo_context.notes if "Git is not installed" in note), "")
        if git_note:
            repo_follow_up = f"{repo_follow_up} {git_note}"
        frameworks = f" Frameworks I detected: {', '.join(repo_context.frameworks[:6])}." if repo_context.frameworks else ""
        dependencies = f" Key libraries: {', '.join(repo_context.dependencies[:8])}." if repo_context.dependencies else ""
        entrypoints = f" Important files: {', '.join(repo_context.entrypoints[:6])}." if repo_context.entrypoints else ""
        conversation.messages.append(
            self._message(
                "assistant",
                "Project understood",
                f"I checked the project in {repo_context.analysis_depth} mode. It looks like a {repo_context.runtime_family} application packaged as {repo_context.packaging_strategy}.{frameworks}{dependencies}{entrypoints} {repo_follow_up}",
            )
        )

        draft_result = self._reply_provider.compose(conversation, analysis)
        draft = await draft_result if asyncio.iscoroutine(draft_result) else draft_result
        conversation.messages.append(self._message("assistant", draft.title, draft.body, metadata={"provider": draft.provider, "model": draft.model or "", "error": draft.error or ""}))
        return await self._store.save_conversation(conversation)

    async def test_aws_connection(self, conversation_id: str, payload: AwsConnectionRequest) -> AssistantConversation:
        conversation = await self._require_conversation(conversation_id)
        context = await test_aws_connection(payload, self._settings)
        await self._store.save_aws_context(context)
        conversation.aws_context = context
        conversation.messages.append(
            self._message(
                "assistant",
                "AWS connection checked",
                self._aws_status_message(context.status, context.notes),
            )
        )
        return await self._store.save_conversation(conversation)

    async def prepare_aws_setup(self, conversation_id: str, payload: AwsOnboardingRequest) -> AssistantConversation:
        conversation = await self._require_conversation(conversation_id)
        plan = await build_aws_onboarding_plan(payload, self._settings)
        conversation.aws_onboarding_plan = plan
        first_steps = "; ".join(plan.console_steps[:2]) if plan.console_steps else "I created the AWS setup guide."
        conversation.messages.append(
            self._message(
                "assistant",
                "AWS setup guide ready",
                f"I prepared the AWS setup steps for you. Start with this: {first_steps}",
            )
        )
        return await self._store.save_conversation(conversation)

    async def provision_aws_role(self, conversation_id: str, payload: AwsProvisioningRequest) -> AssistantConversation:
        conversation = await self._require_conversation(conversation_id)
        onboarding_request = AwsOnboardingRequest(
            role_name=payload.role_name,
            target_account_id=payload.target_account_id,
            external_id=payload.external_id,
            regions=payload.regions,
        )
        plan = await build_aws_onboarding_plan(onboarding_request, self._settings)
        result = await provision_aws_role(payload, self._settings)
        conversation.aws_onboarding_plan = plan
        conversation.aws_provisioning_result = result
        if result.aws_context:
            await self._store.save_aws_context(result.aws_context)
            conversation.aws_context = result.aws_context
        conversation.messages.append(
            self._message(
                "assistant",
                "AWS role provisioning",
                self._aws_provisioning_message(result),
            )
        )
        return await self._store.save_conversation(conversation)

    async def create_plan(self, conversation_id: str) -> tuple[AssistantConversation, AdvisorySession]:
        conversation = await self._require_conversation(conversation_id)
        requirement_text = _build_requirement_text(conversation)
        if not requirement_text.strip():
            raise ValueError("I still need a description of the app before I can build a plan.")

        session = await self._store.create_session(
            conversation.workload_name or "autocloud-workload",
            requirement_text,
        )
        conversation.linked_session_id = session.id
        conversation.status = "planning"
        conversation.stage = "review"
        conversation.current_focus = "plan"
        conversation.messages.append(
            self._message(
                "status",
                "Creating the first plan",
                "I have enough information now. I am building the first AWS deployment plan for you.",
            )
        )
        await self._store.save_conversation(conversation)
        asyncio.create_task(
            self._orchestrator.run(
                session.id,
                conversation.repo_input,
                conversation.aws_context.id if conversation.aws_context else None,
                repo_context=conversation.repo_context,
                aws_context=conversation.aws_context,
            )
        )
        return conversation, session

    async def _require_conversation(self, conversation_id: str) -> AssistantConversation:
        conversation = await self._store.get_conversation(conversation_id)
        if not conversation:
            raise KeyError(conversation_id)
        return conversation

    async def _sync_linked_session(self, conversation: AssistantConversation) -> AssistantConversation:
        if not conversation.linked_session_id:
            return conversation
        session = await self._store.get_session(conversation.linked_session_id)
        if not session:
            return conversation
        if session.status == "completed" and conversation.status != "plan_ready":
            conversation.status = "plan_ready"
            conversation.stage = "review"
            conversation.current_focus = "plan"
            conversation.messages.append(
                self._message(
                    "assistant",
                    "Plan ready",
                    f"Your first AWS plan is ready. The app would run on {session.plan_pack.blueprint.compute_service.replace('aws_', '').replace('_', ' ')} with {session.plan_pack.blueprint.database_service.replace('aws_', '').replace('_', ' ')}.",
                )
            )
        elif session.status == "failed" and conversation.status != "failed":
            conversation.status = "failed"
            conversation.stage = "intake"
            conversation.messages.append(
                self._message(
                    "assistant",
                    "Plan failed",
                    session.error_message or "The planning run failed. You can adjust the inputs and try again.",
                )
            )
        elif session.status in {"queued", "running"}:
            conversation.status = "planning"
            conversation.stage = "review"
        return conversation

    def _derive_state_from_inputs(self, conversation: AssistantConversation) -> None:
        goal_text = conversation.collected_inputs.get("goal", "")
        workload_slug = _slugify(goal_text)
        if workload_slug and not conversation.workload_name:
            conversation.workload_name = workload_slug

        repo_value = conversation.collected_inputs.get("repo", "")
        if repo_value and not conversation.repo_input:
            repo_url_match = re.search(r"https?://github\.com/[^\s)]+", repo_value, re.IGNORECASE)
            local_path_match = re.search(r"[a-zA-Z]:\\[^\n]+", repo_value)
            if repo_url_match or local_path_match:
                conversation.repo_input = RepoInput(
                    repo_url=repo_url_match.group(0) if repo_url_match else None,
                    local_path=local_path_match.group(0).strip() if local_path_match else None,
                )

    def _looks_like_aws_troubleshooting(self, text: str) -> bool:
        lowered = text.lower().strip()
        if lowered.startswith("aws helper:") or lowered.startswith("deployment helper:") or lowered.startswith("aws launch helper:") or lowered.startswith("aws setup helper:"):
            return True
        keywords = [
            "access denied",
            "permission",
            "assume role",
            "sts",
            "aws error",
            "role arn",
            "external id",
            "not authorized",
            "aws setup",
            "terraform",
            "cloud mutation",
            "not connected",
            "not configured",
            "deploy blocker",
        ]
        return any(keyword in lowered for keyword in keywords)

    def _extract_helper_value(self, text: str, label: str) -> str:
        match = re.search(rf"{label}:\s*([^\n]+)", text, re.IGNORECASE)
        return match.group(1).strip() if match else ""

    def _format_helper_body(
        self,
        summary: str,
        *,
        steps: list[str] | None = None,
        commands: list[str] | None = None,
        notes: list[str] | None = None,
    ) -> str:
        sections = [summary.strip()]
        if steps:
            sections.append("Next steps:\n" + "\n".join(f"{index + 1}. {step}" for index, step in enumerate(steps[:4]) if step))
        if commands:
            sections.append("Commands:\n" + "\n".join(f"- {command}" for command in commands[:3] if command))
        if notes:
            sections.append("Notes:\n" + "\n".join(f"- {note}" for note in notes[:3] if note))
        return "\n\n".join(section for section in sections if section)

    def _failed_aws_checks(self, conversation: AssistantConversation) -> list[str]:
        if not conversation.aws_context:
            return []
        failed: list[str] = []
        for note in conversation.aws_context.notes:
            if " failed:" in note:
                failed.append(note.split(" failed:", 1)[0].strip())
        return failed

    def _missing_actions(self, failed_checks: list[str]) -> list[str]:
        actions: list[str] = []
        for check in failed_checks:
            action = check.split(" (", 1)[0].strip()
            if action and action not in actions:
                actions.append(action)
        return actions

    def _action_fix_note(self, action: str) -> str:
        if action == "ce:GetCostAndUsage":
            return "Keep ce:GetCostAndUsage on the role and make sure Cost Explorer is enabled in the AWS Billing console."
        if action.startswith("ec2:"):
            return f"Add {action} to the role so the platform can inspect the target network and regions."
        if action.startswith("ecs:"):
            return f"Add {action} so the platform can inspect ECS clusters in the selected regions."
        if action.startswith("rds:"):
            return f"Add {action} so the platform can inspect managed database instances."
        if action.startswith("elasticache:"):
            return f"Add {action} so the platform can inspect Redis or cache clusters."
        if action.startswith("lambda:"):
            return f"Add {action} so the platform can inspect serverless functions."
        if action.startswith("s3:"):
            return f"Add {action} so the platform can inspect S3 buckets used by the workload."
        if action.startswith("cloudfront:"):
            return f"Add {action} so the platform can inspect CDN distributions."
        return f"Add {action} to the AWS role before checking the connection again."

    def _aws_troubleshooting_reply(self, conversation: AssistantConversation, text: str) -> AssistantDraft:
        user_question = self._extract_helper_value(text, "User question") or text.strip()
        question_lower = user_question.lower()
        onboarding = conversation.aws_onboarding_plan
        provisioning = conversation.aws_provisioning_result
        aws_context = conversation.aws_context
        role_hint = onboarding.role_arn if onboarding and onboarding.role_arn else self._extract_helper_value(text, "Role ARN")
        role_name = onboarding.role_name if onboarding else (role_hint.split("/")[-1] if role_hint and "/" in role_hint else "ReadOnlyAutocloud")
        setup_steps = onboarding.console_steps if onboarding else []
        cli_commands = onboarding.cli_commands if onboarding else []
        setup_step = setup_steps[0] if setup_steps else self._extract_helper_value(text, "Suggested setup step")
        cli_step = cli_commands[0] if cli_commands else self._extract_helper_value(text, "Suggested CLI command")
        status_hint = aws_context.status if aws_context else self._extract_helper_value(text, "AWS status")
        provisioning_status = provisioning.status if provisioning else self._extract_helper_value(text, "Provisioning status")
        blocker_hint = self._extract_helper_value(text, "Deployment blocker")
        cloud_mutation_hint = self._extract_helper_value(text, "Cloud mutation")
        frontend_error = self._extract_helper_value(text, "Frontend error")
        browser_diagnostic = self._extract_helper_value(text, "Browser diagnostic")
        base_profile = self._settings.aws_profile_name or "the default AWS credential chain"
        failed_checks = self._failed_aws_checks(conversation)
        if not failed_checks:
            failed_checks_text = self._extract_helper_value(text, "Failed checks")
            if failed_checks_text:
                failed_checks = [item.strip() for item in failed_checks_text.split(";") if item.strip()]
        missing_actions = self._missing_actions(failed_checks)
        fix_notes = [self._action_fix_note(action) for action in missing_actions]
        aws_note = " ".join(aws_context.notes[:2]) if aws_context and aws_context.notes else self._extract_helper_value(text, "AWS note")
        helper_context = " ".join(
            value for value in [frontend_error, browser_diagnostic, aws_note, *(provisioning.warnings[:2] if provisioning else [])] if value
        ).lower()

        if "invalidclienttokenid" in helper_context or "security token included in the request is invalid" in helper_context:
            return AssistantDraft(
                title="The backend AWS credentials need to be refreshed",
                body=self._format_helper_body(
                    f"The platform is failing before it reaches {role_name} because the base AWS profile {base_profile} is not authenticating cleanly.",
                    steps=[
                        f"In the same terminal that runs the backend, run aws sts get-caller-identity --profile {base_profile}.",
                        "If that fails, refresh the local AWS access key or re-run aws configure for that profile.",
                        "Clear any stale AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, and AWS_SESSION_TOKEN environment variables in that terminal.",
                        "Restart the backend and run Check AWS connection again.",
                    ],
                    commands=[
                        "Remove-Item Env:AWS_ACCESS_KEY_ID -ErrorAction SilentlyContinue",
                        "Remove-Item Env:AWS_SECRET_ACCESS_KEY -ErrorAction SilentlyContinue",
                        "Remove-Item Env:AWS_SESSION_TOKEN -ErrorAction SilentlyContinue",
                        f"aws sts get-caller-identity --profile {base_profile}",
                    ],
                    notes=[note for note in [aws_note, frontend_error, browser_diagnostic] if note],
                ),
                next_focus=conversation.current_focus,
                next_question=dict(SLOT_ORDER).get(conversation.current_focus),
            )

        if "/assistant/conversations/" in helper_context and "404" in helper_context:
            return AssistantDraft(
                title="The browser is using a stale assistant thread",
                body=self._format_helper_body(
                    "The AWS action did not reach AWS because the browser tried to use an old assistant conversation that the backend no longer has in memory.",
                    steps=[
                        "Refresh the page first.",
                        "If it still happens, clear the stored assistant and helper conversation ids from localStorage.",
                        "Run Check AWS connection again after the page creates a fresh thread.",
                    ],
                    commands=[
                        'localStorage.removeItem("autocloud.conversationId")',
                        'localStorage.removeItem("autocloud.helperConversationId.aws")',
                        'localStorage.removeItem("autocloud.helperConversationId.deploy")',
                    ],
                    notes=[note for note in [browser_diagnostic, frontend_error] if note],
                ),
                next_focus=conversation.current_focus,
                next_question=dict(SLOT_ORDER).get(conversation.current_focus),
            )

        if frontend_error or browser_diagnostic:
            return AssistantDraft(
                title="The local app hit an error before AWS finished responding",
                body=self._format_helper_body(
                    frontend_error or browser_diagnostic,
                    steps=[
                        "Check whether the backend is still running on http://127.0.0.1:8000.",
                        "Refresh the page after the backend is healthy.",
                        "Retry the AWS action once the local browser error is gone.",
                    ],
                    notes=[note for note in [browser_diagnostic, frontend_error, aws_note] if note],
                ),
                next_focus=conversation.current_focus,
                next_question=dict(SLOT_ORDER).get(conversation.current_focus),
            )

        if any(phrase in question_lower for phrase in ["enable the write permission", "enable write permission", "enable platform write", "platform write", "cloud mutation", "write permission"]):
            return AssistantDraft(
                title="How to enable platform writes",
                body=self._format_helper_body(
                    "The platform can only create or update IAM roles when platform-side AWS writes are enabled.",
                    steps=[
                        "Open the backend .env file and set ALLOW_CLOUD_MUTATION=true.",
                        "Restart the backend so the new setting is loaded.",
                        f"Make sure the base AWS profile ({base_profile}) can run iam:GetRole, iam:CreateRole, iam:UpdateAssumeRolePolicy, iam:PutRolePolicy, and sts:GetCallerIdentity.",
                        "Return to the app and click Create AWS role for me again.",
                    ],
                    commands=[r".\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir .\apps\api --reload"],
                    notes=["This changes whether the platform may write to AWS. It does not replace the AWS IAM permissions required by your base profile."],
                ),
                next_focus=conversation.current_focus,
                next_question=dict(SLOT_ORDER).get(conversation.current_focus),
            )

        if "manual iam" in question_lower or "manual role" in question_lower or "manual steps" in question_lower or "create the aws role" in question_lower:
            manual_steps = setup_steps[:3] or [setup_step or "Use Show AWS setup help to generate the trust policy and permissions policy."]
            return AssistantDraft(
                title="Manual IAM setup",
                body=self._format_helper_body(
                    f"You can finish the AWS role setup manually for {role_name}.",
                    steps=manual_steps,
                    commands=cli_commands[:3],
                    notes=[f"Paste the final role ARN back into the platform once the role exists: {role_hint}" if role_hint else "Paste the final role ARN back into the platform once the role exists."],
                ),
                next_focus=conversation.current_focus,
                next_question=dict(SLOT_ORDER).get(conversation.current_focus),
            )

        if "explain role" in question_lower or "what is this role" in question_lower:
            return AssistantDraft(
                title="What this AWS role does",
                body=self._format_helper_body(
                    f"{role_name} is the AWS role the platform assumes so it can inspect the target account without changing infrastructure.",
                    steps=[
                        "The trust policy must allow your base AWS identity to assume this role.",
                        "The role policy must include the read-only discovery actions the platform needs.",
                        "After that, run Check AWS connection to confirm the role works.",
                    ],
                    notes=[f"Current role ARN: {role_hint}" if role_hint else "The role ARN is not filled in yet."],
                ),
                next_focus=conversation.current_focus,
                next_question=dict(SLOT_ORDER).get(conversation.current_focus),
            )

        if "terraform" in question_lower or blocker_hint:
            step = blocker_hint or "Terraform is missing on this machine."
            return AssistantDraft(
                title="Terraform needs to be installed",
                body=self._format_helper_body(
                    step,
                    steps=[
                        "Install Terraform on Windows.",
                        "Restart the terminal or desktop app so terraform is added to PATH.",
                        "Run terraform version to confirm the install worked.",
                        "Return to the platform and retry the blocked deployment action.",
                    ],
                    commands=["winget install Hashicorp.Terraform", "terraform version"],
                ),
                next_focus=conversation.current_focus,
                next_question=dict(SLOT_ORDER).get(conversation.current_focus),
            )

        if "access denied" in question_lower or "not authorized" in question_lower:
            trust_step = setup_steps[1] if len(setup_steps) > 1 else "Check the trust policy and make sure it still points at your base AWS identity."
            return AssistantDraft(
                title="AWS denied access",
                body=self._format_helper_body(
                    f"AWS rejected the current identity while trying to use {role_name}.",
                    steps=[
                        trust_step,
                        "Confirm the role still has the read-only discovery permissions the platform needs.",
                        "If you are using an External ID, make sure the same value is entered in the platform.",
                        "Run Check AWS connection again after the role is updated.",
                    ],
                    notes=fix_notes[:2] or ([f"Focus on role ARN: {role_hint}"] if role_hint else None),
                ),
                next_focus=conversation.current_focus,
                next_question=dict(SLOT_ORDER).get(conversation.current_focus),
            )

        if "check result" in question_lower or "what this aws" in question_lower or "what does this mean" in question_lower or "what should i do next" in question_lower:
            if status_hint == "connected-partial":
                missing_text = ", ".join(failed_checks[:4]) if failed_checks else "one or more read-only AWS checks"
                return AssistantDraft(
                    title="AWS is partly connected",
                    body=self._format_helper_body(
                        f"The role assumption worked, but these checks are still blocked: {missing_text}.",
                        steps=[
                            f"Add the missing read-only actions to {role_name}.",
                            "If Cost Explorer is one of the blocked checks, enable Cost Explorer in the AWS Billing console too.",
                            "Save the IAM role changes.",
                            "Run Check AWS connection again from the platform.",
                        ],
                        notes=fix_notes[:3] or ([aws_note] if aws_note else None),
                    ),
                    next_focus=conversation.current_focus,
                    next_question=dict(SLOT_ORDER).get(conversation.current_focus),
                )
            if status_hint == "connected":
                return AssistantDraft(
                    title="AWS is connected",
                    body=self._format_helper_body(
                        "The platform can read the target AWS account now.",
                        steps=[
                            "Keep refining the plan if you still want changes.",
                            "Move to the deployment stage when you are ready to preview or launch.",
                        ],
                    ),
                    next_focus=conversation.current_focus,
                    next_question=dict(SLOT_ORDER).get(conversation.current_focus),
                )
            return AssistantDraft(
                title="AWS is not connected yet",
                body=self._format_helper_body(
                    "The platform still cannot read the target AWS account.",
                    steps=[setup_step or "Use Show AWS setup help to generate the next AWS setup step.", "After updating the role or trust policy, run Check AWS connection again."],
                    commands=[cli_step] if cli_step else None,
                    notes=[aws_note] if aws_note else None,
                ),
                next_focus=conversation.current_focus,
                next_question=dict(SLOT_ORDER).get(conversation.current_focus),
            )

        if (provisioning and provisioning.status == "mutation-disabled") or cloud_mutation_hint == "disabled":
            return AssistantDraft(
                title="Automatic AWS role creation is off",
                body=self._format_helper_body(
                    "The platform knows how to create the IAM role, but platform-side AWS writes are disabled right now.",
                    steps=[
                        "Enable ALLOW_CLOUD_MUTATION=true in the backend .env file if you want the platform to create the role for you.",
                        "Restart the backend after changing that setting.",
                        "If you prefer manual setup, ask for the IAM steps and run them yourself.",
                    ],
                    commands=[r".\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir .\apps\api --reload"],
                ),
                next_focus=conversation.current_focus,
                next_question=dict(SLOT_ORDER).get(conversation.current_focus),
            )

        if provisioning_status in {"validated", "validated-partial", "provisioned"}:
            return AssistantDraft(
                title="AWS role is ready",
                body=self._format_helper_body(
                    f"The role {role_name} is prepared for the platform.",
                    steps=[
                        "Run Check AWS connection if you want to confirm account visibility one more time.",
                        "Return to the plan or deployment stage when you are ready.",
                    ],
                    notes=[f"Role ARN: {role_hint}"] if role_hint else None,
                ),
                next_focus=conversation.current_focus,
                next_question=dict(SLOT_ORDER).get(conversation.current_focus),
            )

        if status_hint == "connected-partial":
            missing_text = ", ".join(failed_checks[:4]) if failed_checks else "one or more AWS read-only checks"
            return AssistantDraft(
                title="AWS needs one more permission fix",
                body=self._format_helper_body(
                    f"The account is partly connected, but these checks still need permission: {missing_text}.",
                    steps=[
                        f"Update {role_name} with the missing read-only actions.",
                        "Save the role.",
                        "Run Check AWS connection again.",
                    ],
                    notes=fix_notes[:3] or ([aws_note] if aws_note else None),
                ),
                next_focus=conversation.current_focus,
                next_question=dict(SLOT_ORDER).get(conversation.current_focus),
            )

        notes = []
        if role_hint and role_hint != "not provided":
            notes.append(f"Role ARN: {role_hint}")
        if status_hint:
            notes.append(f"Current AWS status: {status_hint}")
        if aws_note:
            notes.append(aws_note)
        if blocker_hint:
            notes.append(f"Current blocker: {blocker_hint}")
        return AssistantDraft(
            title="AWS setup guidance",
            body=self._format_helper_body(
                "I can help with AWS setup, IAM roles, Terraform blockers, and account connection issues.",
                steps=[setup_step] if setup_step else None,
                commands=[cli_step] if cli_step else None,
                notes=notes or None,
            ),
            next_focus=conversation.current_focus,
            next_question=dict(SLOT_ORDER).get(conversation.current_focus),
        )

    def _aws_status_message(self, status: str, notes: list[str]) -> str:
        if status == "connected":
            return "I can read the AWS account now. I will use this to compare the plan against the current account setup."
        if status == "connected-partial":
            return "I reached AWS, but a few permissions are still missing. I can still guide you, and I included the missing checks in the notes."
        if status == "unconfigured":
            return "AWS is not connected yet. I can still build a plan, and I can also walk you through the setup when you are ready."
        detail = notes[0] if notes else "I could not validate the AWS connection yet."
        return detail

    def _aws_provisioning_message(self, result) -> str:
        if result.status in {"validated", "validated-partial", "provisioned"}:
            created_text = "created" if result.created else "updated"
            validation_text = "and validated it against AWS" if result.validation_status in {"connected", "connected-partial"} else "and prepared it for connection testing"
            warning_text = f" Warnings: {' '.join(result.warnings[:2])}" if result.warnings else ""
            return f"I {created_text} the IAM role {result.role_name} for you {validation_text}. You can now keep going with the deployment flow.{warning_text}"
        if result.status == "mutation-disabled":
            next_step = result.cli_commands[0] if result.cli_commands else "Enable ALLOW_CLOUD_MUTATION=true and restart the backend before asking me to create the role again."
            return f"I know exactly which IAM role to create, but platform-side AWS mutation is disabled right now. Enable ALLOW_CLOUD_MUTATION=true and restart the backend, or run this first setup command yourself: {next_step}"
        if result.status == "cross-account-bootstrap-required":
            return "I prepared the role definition, but automatic creation still needs a bootstrap admin path in the target AWS account."
        if result.warnings:
            return f"I could not finish the AWS role setup automatically. {result.warnings[0]}"
        return "I could not finish the AWS role setup automatically yet."

    def _message(self, role: str, title: str, body: str, metadata: dict[str, Any] | None = None) -> AssistantMessage:
        return AssistantMessage(id=uuid.uuid4().hex, role=role, title=title, body=body, metadata=metadata or {})


def _slot_title(slot_id: str) -> str:
    mapping = {
        "goal": "Tell me about the app",
        "traffic": "Traffic and scale",
        "data": "Data and sensitivity",
        "regions": "Where the app should be fast",
        "repo": "Project access",
        "extra": "Final details",
    }
    return mapping.get(slot_id, "Next question")


def _next_focus(conversation: AssistantConversation) -> str | None:
    for slot_id, _prompt in SLOT_ORDER:
        if slot_id not in conversation.collected_inputs:
            return slot_id
    return None


def _slugify(value: str) -> str:
    if not value:
        return ""
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:40]


def _build_requirement_text(conversation: AssistantConversation) -> str:
    parts: list[str] = []
    if conversation.collected_inputs.get("goal"):
        parts.append(conversation.collected_inputs["goal"])
    if conversation.collected_inputs.get("traffic"):
        parts.append(f"Traffic expectations: {conversation.collected_inputs['traffic']}")
    if conversation.collected_inputs.get("data"):
        parts.append(f"Data profile: {conversation.collected_inputs['data']}")
    if conversation.collected_inputs.get("regions"):
        parts.append(f"Preferred geography: {conversation.collected_inputs['regions']}")
    if conversation.collected_inputs.get("extra"):
        parts.append(f"Additional preferences: {conversation.collected_inputs['extra']}")
    if conversation.collected_inputs.get("plan"):
        parts.append(f"Plan revision requests: {conversation.collected_inputs['plan']}")
    if conversation.repo_context:
        repo_context = conversation.repo_context
        repo_bits = [
            f"runtime={repo_context.runtime_family}",
            f"packaging={repo_context.packaging_strategy}",
            f"depth={repo_context.analysis_depth}",
        ]
        if repo_context.frameworks:
            repo_bits.append(f"frameworks={', '.join(repo_context.frameworks[:6])}")
        if repo_context.dependencies:
            repo_bits.append(f"dependencies={', '.join(repo_context.dependencies[:10])}")
        if repo_context.entrypoints:
            repo_bits.append(f"entrypoints={', '.join(repo_context.entrypoints[:6])}")
        if repo_context.analysis_summary:
            repo_bits.append(f"summary={repo_context.analysis_summary}")
        else:
            repo_bits.append(f"notes={'; '.join(repo_context.notes[:4])}")
        parts.append("Repository analysis: " + ", ".join(repo_bits))
    if conversation.aws_context:
        parts.append(
            f"AWS account posture: status={conversation.aws_context.status}, regions={', '.join(conversation.aws_context.regions)}"
        )
    return "\n\n".join(part.strip() for part in parts if part and part.strip())


def _conversation_summary(conversation: AssistantConversation, analysis: RequirementAnalysis | None) -> str:
    if analysis:
        return analysis.summary
    answered = [slot_id for slot_id, _prompt in SLOT_ORDER if conversation.collected_inputs.get(slot_id)]
    if not answered:
        return "Waiting for the first app description."
    if len(answered) < len(SLOT_ORDER):
        return f"Collected {len(answered)} of {len(SLOT_ORDER)} core inputs so far."
    return "Core app details collected and ready for the first plan."











