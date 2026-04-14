import asyncio
import os
import unittest

from app.config import Settings
from app.domain.models import AwsOnboardingRequest, AwsReadOnlyContext, RepoInput
from app.runtime.assistant import AssistantConversationService
from app.runtime.knowledge_service import CatalogKnowledgeService
from app.runtime.orchestrator import AdvisoryOrchestrator
from app.runtime.progress import ProgressHub
from app.runtime.store import InMemorySessionStore


class AssistantConversationTests(unittest.TestCase):
    def test_conversation_collects_inputs_and_links_a_plan(self) -> None:
        store = InMemorySessionStore()
        orchestrator = AdvisoryOrchestrator(Settings(), store, ProgressHub(), CatalogKnowledgeService())
        service = AssistantConversationService(Settings(), store, orchestrator)

        async def scenario() -> None:
            conversation = await service.create_conversation("checkout-platform")
            conversation = await service.send_message(conversation.id, "I want to launch an online store where users browse products and pay online.")
            conversation = await service.send_message(conversation.id, "We expect about 10,000 requests per second during promotions.")
            conversation = await service.send_message(conversation.id, "It stores accounts, orders, and payment details.")
            conversation = await service.send_message(conversation.id, "Australia, Europe, and the US.")
            fixture_path = os.path.join(os.path.dirname(__file__), "fixtures", "node-sample")
            conversation = await service.inspect_repo(conversation.id, RepoInput(local_path=fixture_path))
            conversation = await service.send_message(conversation.id, "Keep costs controlled at the start, but make scaling easy later.")
            self.assertIn(conversation.status, {"ready_for_plan", "collecting"})
            conversation, session = await service.create_plan(conversation.id)
            self.assertEqual(conversation.status, "planning")
            self.assertIsNotNone(conversation.linked_session_id)
            self.assertEqual(session.id, conversation.linked_session_id)
            self.assertIsNotNone(await store.get_session(session.id))

        asyncio.run(scenario())

    def test_repo_inspection_prompts_the_next_follow_up_question(self) -> None:
        store = InMemorySessionStore()
        orchestrator = AdvisoryOrchestrator(Settings(), store, ProgressHub(), CatalogKnowledgeService())
        service = AssistantConversationService(Settings(), store, orchestrator)

        async def scenario() -> None:
            conversation = await service.create_conversation("checkout-platform")
            fixture_path = os.path.join(os.path.dirname(__file__), "fixtures", "node-sample")
            updated = await service.inspect_repo(conversation.id, RepoInput(local_path=fixture_path))
            self.assertIsNotNone(updated.repo_context)
            self.assertGreaterEqual(len(updated.messages), 4)
            self.assertEqual(updated.messages[-1].role, "assistant")
            self.assertTrue(updated.current_focus in {"goal", "traffic", "data", "regions", "extra", "plan"})

        asyncio.run(scenario())

    def test_aws_onboarding_reply_is_attached_to_conversation(self) -> None:
        store = InMemorySessionStore()
        orchestrator = AdvisoryOrchestrator(Settings(), store, ProgressHub(), CatalogKnowledgeService())
        service = AssistantConversationService(Settings(), store, orchestrator)

        async def scenario() -> None:
            conversation = await service.create_conversation("checkout-platform")
            updated = await service.prepare_aws_setup(
                conversation.id,
                AwsOnboardingRequest(role_name="ReadOnlyAutocloud", regions=["us-east-1", "eu-central-1"]),
            )
            self.assertIsNotNone(updated.aws_onboarding_plan)
            self.assertTrue(any(message.title == "AWS setup guide ready" for message in updated.messages))

        asyncio.run(scenario())

    def test_review_stage_messages_are_forced_into_plan_revisions(self) -> None:
        store = InMemorySessionStore()
        orchestrator = AdvisoryOrchestrator(Settings(), store, ProgressHub(), CatalogKnowledgeService())
        service = AssistantConversationService(Settings(), store, orchestrator)

        async def scenario() -> None:
            conversation = await service.create_conversation("checkout-platform")
            conversation.collected_inputs.update(
                {
                    "goal": "I want to launch an online store where users browse products and pay online.",
                    "traffic": "We expect about 10,000 requests per second during promotions.",
                    "data": "It stores accounts, orders, and payment details.",
                    "regions": "Australia, Europe, and the US.",
                    "repo": "",
                    "extra": "Keep costs controlled at the start, but make scaling easy later.",
                }
            )
            conversation.current_focus = "extra"
            conversation.status = "plan_ready"
            conversation.stage = "review"
            conversation.linked_session_id = "existing-session"
            await store.save_conversation(conversation)
            conversation = await service.send_message(conversation.id, "Please remove Aurora PostgreSQL and reduce observability to lower cost.")
            self.assertIn("plan", conversation.collected_inputs)
            self.assertIn("Aurora PostgreSQL", conversation.collected_inputs["plan"])
            self.assertEqual(conversation.current_focus, "plan")

        asyncio.run(scenario())

    def test_plan_refresh_includes_review_stage_revision_requests(self) -> None:
        store = InMemorySessionStore()
        orchestrator = AdvisoryOrchestrator(Settings(), store, ProgressHub(), CatalogKnowledgeService())
        service = AssistantConversationService(Settings(), store, orchestrator)

        async def scenario() -> None:
            conversation = await service.create_conversation("checkout-platform")
            conversation.collected_inputs.update(
                {
                    "goal": "I want to launch an online store where users browse products and pay online.",
                    "traffic": "We expect about 10,000 requests per second during promotions.",
                    "data": "It stores accounts, orders, and payment details.",
                    "regions": "Australia, Europe, and the US.",
                    "repo": "",
                    "extra": "Keep costs controlled at the start, but make scaling easy later.",
                }
            )
            conversation.current_focus = "plan"
            conversation.status = "ready_for_plan"
            await store.save_conversation(conversation)
            conversation = await service.send_message(conversation.id, "Make the refreshed plan as low cost as possible and remove Redis from it.")
            conversation, session = await service.create_plan(conversation.id)
            self.assertIn("Plan revision requests:", session.requirement_text)
            self.assertIn("remove Redis", session.requirement_text)

        asyncio.run(scenario())

    def test_aws_helper_explains_how_to_enable_platform_writes(self) -> None:
        store = InMemorySessionStore()
        orchestrator = AdvisoryOrchestrator(Settings(), store, ProgressHub(), CatalogKnowledgeService())
        service = AssistantConversationService(Settings(), store, orchestrator)

        async def scenario() -> None:
            conversation = await service.create_conversation("checkout-platform")
            updated = await service.send_message(
                conversation.id,
                "AWS setup helper:\nCloud mutation: disabled\nUser question: how should I enable the write permission",
            )
            self.assertEqual(updated.messages[-1].title, "How to enable platform writes")
            self.assertIn("ALLOW_CLOUD_MUTATION=true", updated.messages[-1].body)
            self.assertIn("iam:CreateRole", updated.messages[-1].body)

        asyncio.run(scenario())

    def test_aws_helper_explains_connected_partial_precisely(self) -> None:
        store = InMemorySessionStore()
        orchestrator = AdvisoryOrchestrator(Settings(), store, ProgressHub(), CatalogKnowledgeService())
        service = AssistantConversationService(Settings(), store, orchestrator)

        async def scenario() -> None:
            conversation = await service.create_conversation("checkout-platform")
            conversation.aws_context = AwsReadOnlyContext(
                id="aws-ctx",
                label="primary-aws-account",
                status="connected-partial",
                account_id="123456789012",
                role_arn="arn:aws:iam::123456789012:role/ReadOnlyAutocloud",
                regions=["us-east-1"],
                checks=["sts:GetCallerIdentity succeeded"],
                inventory_summary={},
                notes=[
                    "ce:GetCostAndUsage failed: AccessDeniedException - Access denied",
                    "rds:DescribeDBInstances (us-east-1) failed: AccessDeniedException - Access denied",
                ],
            )
            await store.save_conversation(conversation)
            updated = await service.send_message(
                conversation.id,
                "AWS setup helper:\nUser question: explain what this AWS check result means and what I should do next",
            )
            self.assertEqual(updated.messages[-1].title, "AWS is partly connected")
            self.assertIn("ce:GetCostAndUsage", updated.messages[-1].body)
            self.assertIn("Check AWS connection again", updated.messages[-1].body)

        asyncio.run(scenario())

    def test_aws_helper_explains_invalid_base_credentials_precisely(self) -> None:
        store = InMemorySessionStore()
        orchestrator = AdvisoryOrchestrator(Settings(), store, ProgressHub(), CatalogKnowledgeService())
        service = AssistantConversationService(Settings(), store, orchestrator)

        async def scenario() -> None:
            conversation = await service.create_conversation("checkout-platform")
            conversation.aws_context = AwsReadOnlyContext(
                id="aws-ctx",
                label="primary-aws-account",
                status="error",
                account_id="123456789012",
                role_arn="arn:aws:iam::123456789012:role/ReadOnlyAutocloud",
                regions=["us-east-1"],
                checks=[],
                inventory_summary={"base_profile": "autocloud-admin"},
                notes=[
                    "Base credentials were sourced from AWS profile 'autocloud-admin'.",
                    "AWS validation failed: InvalidClientTokenId - The security token included in the request is invalid.",
                ],
            )
            await store.save_conversation(conversation)
            updated = await service.send_message(
                conversation.id,
                "AWS setup helper:\nUser question: explain what this AWS check result means and what I should do next\nBrowser diagnostic: Failed to load resource: the server responded with a status of 500",
            )
            self.assertEqual(updated.messages[-1].title, "The backend AWS credentials need to be refreshed")
            self.assertIn("aws sts get-caller-identity --profile", updated.messages[-1].body)
            self.assertIn("AWS_SESSION_TOKEN", updated.messages[-1].body)

        asyncio.run(scenario())

    def test_aws_helper_explains_stale_helper_thread_precisely(self) -> None:
        store = InMemorySessionStore()
        orchestrator = AdvisoryOrchestrator(Settings(), store, ProgressHub(), CatalogKnowledgeService())
        service = AssistantConversationService(Settings(), store, orchestrator)

        async def scenario() -> None:
            conversation = await service.create_conversation("checkout-platform")
            updated = await service.send_message(
                conversation.id,
                "AWS setup helper:\nUser question: what happened\nBrowser diagnostic: Failed to load resource: the server responded with a status of 404 (Not Found) /assistant/conversations/abc/aws-connection",
            )
            self.assertEqual(updated.messages[-1].title, "The browser is using a stale assistant thread")
            self.assertIn("localStorage.removeItem", updated.messages[-1].body)
            self.assertIn("Check AWS connection again", updated.messages[-1].body)

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()


