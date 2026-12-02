import asyncio
import math
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from apps.agents.models import Agent, Chatbot
from apps.social_media_chatbot.infrastructure.ai.autogen_chatbot import AutoGenChatbot
from apps.social_media_chatbot.infrastructure.ai.knowledge import (
    _sources,
    retrieve_knowledge_context,
)
from apps.social_media_chatbot.infrastructure.persistence.models import ChatbotKnowledgeChunk


def _vector(first, second=0.0):
    return [first, second, *([0.0] * 382)]


class KnowledgeSourceTests(SimpleTestCase):
    def test_short_wordpress_error_pages_are_skipped(self):
        sources, skipped = _sources(
            [
                {
                    "url": "https://example.test/",
                    "title": "Home",
                    "markdown": "Useful site content " * 60,
                },
                {
                    "url": "https://example.test/broken",
                    "title": "WordPress error",
                    "markdown": "یک خطای مهم در این وب سایت رخ داده است",
                },
            ],
            "",
            "",
        )

        self.assertEqual(skipped, 1)
        self.assertEqual([source["source_url"] for source in sources], ["https://example.test/"])


class KnowledgeRetrievalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(username="knowledge-owner", password="pw")
        cls.agent = Agent.objects.create(name="Knowledge bots", slug="knowledge-bots")
        cls.bot = Chatbot.objects.create(
            agent=cls.agent,
            owner=cls.owner,
            name="Primary bot",
            social_media="telegram",
            knowledge_revision=1,
        )
        cls.other_bot = Chatbot.objects.create(
            agent=cls.agent,
            owner=cls.owner,
            name="Other bot",
            social_media="telegram",
            knowledge_revision=1,
        )

        for index in range(4):
            ChatbotKnowledgeChunk.objects.create(
                chatbot=cls.bot,
                revision=1,
                source_type=ChatbotKnowledgeChunk.SOURCE_WEBSITE,
                source_url=f"https://example.test/product-{index}",
                source_title=f"Product {index}",
                content=f"Unrelated but close result {index}",
                embedding=_vector(1.0),
            )

        contact_url = "https://example.test/contact"
        for title, content, embedding in (
            ("Contact", "FAQ: How do I reach support?", _vector(0.95, math.sqrt(1 - 0.95**2))),
            ("Contact", "Support phones: 09120580103, 09130540105, 09163532116", _vector(0.8, 0.6)),
            ("Contact", "More contact page information", _vector(0.7, math.sqrt(1 - 0.7**2))),
        ):
            ChatbotKnowledgeChunk.objects.create(
                chatbot=cls.bot,
                revision=1,
                source_type=ChatbotKnowledgeChunk.SOURCE_WEBSITE,
                source_url=contact_url,
                source_title=title,
                content=content,
                embedding=embedding,
            )

        ChatbotKnowledgeChunk.objects.create(
            chatbot=cls.other_bot,
            revision=1,
            source_type=ChatbotKnowledgeChunk.SOURCE_WEBSITE,
            source_url=contact_url,
            source_title="Other bot contact",
            content="Other tenant secret phone 09999999999",
            embedding=_vector(1.0),
        )

    @override_settings(SOCIAL_MEDIA_CHATBOT_RAG_TOP_K=5)
    @patch(
        "apps.social_media_chatbot.infrastructure.ai.knowledge._embed",
        return_value=[_vector(1.0)],
    )
    def test_retrieval_adds_best_chunks_from_matched_page_without_crossing_bots(
        self, _mock_embed
    ):
        context = retrieve_knowledge_context(
            self.bot.pk,
            1,
            "What is the support phone number?",
        )
        combined = "\n".join(item["content"] for item in context)

        self.assertIn("09120580103", combined)
        self.assertIn("09130540105", combined)
        self.assertIn("09163532116", combined)
        self.assertNotIn("09999999999", combined)


class ChatModelFallbackTests(SimpleTestCase):
    @override_settings(
        SOCIAL_MEDIA_CHATBOT_LLM_API_KEY="primary-key",
        SOCIAL_MEDIA_CHATBOT_DEFAULT_MODEL="primary-model",
        SOCIAL_MEDIA_CHATBOT_DEFAULT_BASE_URL="https://primary.example/v1",
        SOCIAL_MEDIA_CHATBOT_FALLBACK_LLM_API_KEY="fallback-key",
        SOCIAL_MEDIA_CHATBOT_FALLBACK_LLM_BASE_URL="https://fallback.example/v1",
        SOCIAL_MEDIA_CHATBOT_FALLBACK_LLM_MODEL="fallback-model",
    )
    def test_fallback_is_used_after_primary_error_or_empty_response(self):
        for primary_agent in (
            _FakeAgent(error=RuntimeError("simulated outage")),
            _FakeAgent(response=""),
        ):
            fallback_agent = _FakeAgent(response="fallback answer")
            with self.subTest(primary_agent=primary_agent):
                with patch.object(
                    AutoGenChatbot,
                    "_create_model_client",
                    side_effect=[_FakeClient(), _FakeClient()],
                ), patch.object(
                    AutoGenChatbot,
                    "_create_agent",
                    side_effect=[primary_agent, fallback_agent],
                ):
                    config = SimpleNamespace(
                        pk=100,
                        system_prompt="",
                        brand_name="",
                        knowledge_markdown="",
                        knowledge_revision=0,
                        website_url="",
                    )
                    chatbot = AutoGenChatbot(config)
                    answer = asyncio.run(chatbot.chat("hello"))
                    asyncio.run(chatbot.close())

                self.assertEqual(answer, "fallback answer")
                self.assertEqual(primary_agent.calls, 1)
                self.assertEqual(fallback_agent.calls, 1)


class _FakeClient:
    async def close(self):
        pass


class _FakeAgent:
    def __init__(self, *, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = 0

    async def run(self, *, task):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return SimpleNamespace(messages=[SimpleNamespace(content=self.response)])
