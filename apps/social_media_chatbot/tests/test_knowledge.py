import asyncio
import math
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from apps.agents.models import Agent, Chatbot
from apps.social_media_chatbot.infrastructure.ai.autogen_chatbot import (
    AutoGenChatbot,
    ModelChainUnavailable,
)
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
    @staticmethod
    def _chatbot_config(*, knowledge_revision=0):
        return SimpleNamespace(
            pk=100,
            system_prompt="",
            brand_name="",
            knowledge_markdown="",
            knowledge_revision=knowledge_revision,
            website_url="",
        )

    @override_settings(
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY="main-key",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL="https://openrouter.ai/api/v1",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODELS=("haiku-model", "qwen-model", "deepseek-model"),
        SOCIAL_MEDIA_CHATBOT_LLM_API_KEY="groq-key",
        SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL="https://api.groq.com/openai/v1",
        SOCIAL_MEDIA_CHATBOT_LLM_MODEL="groq-model",
        SOCIAL_MEDIA_CHATBOT_LLM_REQUEST_TIMEOUT_SECONDS=45,
    )
    @patch(
        "apps.social_media_chatbot.infrastructure.ai.autogen_chatbot.retrieve_knowledge_context",
        return_value=[{
            "title": "Contact page",
            "url": "https://example.test/contact",
            "content": "Support: 09120000000",
        }],
    )
    def test_main_chain_then_groq_receive_the_same_history_and_rag_prompt(
        self, _mock_knowledge
    ):
        agents = [
            _FakeAgent(error=RuntimeError("haiku unavailable")),
            _FakeAgent(error=RuntimeError("qwen unavailable")),
            _FakeAgent(error=RuntimeError("deepseek unavailable")),
            _FakeAgent(response="draft from Groq"),
            _FakeAgent(response="reviewed answer from Groq"),
        ]
        history = [SimpleNamespace(role="user", content="Earlier question")]
        with patch.object(
            AutoGenChatbot,
            "_create_model_client",
            side_effect=[_FakeClient() for _ in range(4)],
        ) as create_client, patch.object(
            AutoGenChatbot,
            "_create_agent",
            side_effect=agents,
        ):
            chatbot = AutoGenChatbot(self._chatbot_config(knowledge_revision=1))
            answer = asyncio.run(
                chatbot.chat("Current question", history=history)
            )
            asyncio.run(chatbot.close())

        self.assertEqual(answer, "reviewed answer from Groq")
        self.assertEqual(
            [call.args[0] for call in create_client.call_args_list],
            ["haiku-model", "qwen-model", "deepseek-model", "groq-model"],
        )
        self.assertTrue(all(call.args[1] == "main-key" for call in create_client.call_args_list[:3]))
        self.assertTrue(all(
            call.args[2] == "https://openrouter.ai/api/v1"
            for call in create_client.call_args_list[:3]
        ))
        self.assertEqual(create_client.call_args_list[3].args,
                         ("groq-model", "groq-key", "https://api.groq.com/openai/v1"))
        answer_prompt = agents[0].tasks[0]
        self.assertIn('"reference_material"', answer_prompt)
        self.assertIn("Support: 09120000000", answer_prompt)
        self.assertIn("Earlier question", answer_prompt)
        self.assertIn("Current question", answer_prompt)
        review_prompt = agents[4].tasks[0]
        self.assertIn('"draft_response":"draft from Groq"', review_prompt)
        self.assertIn("Current question", review_prompt)
        self.assertIn("Support: 09120000000", review_prompt)

    @override_settings(
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY="main-key",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL="https://openrouter.ai/api/v1",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODELS=("haiku-model", "qwen-model", "deepseek-model"),
        SOCIAL_MEDIA_CHATBOT_LLM_API_KEY="groq-key",
        SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL="https://api.groq.com/openai/v1",
        SOCIAL_MEDIA_CHATBOT_LLM_MODEL="groq-model",
        SOCIAL_MEDIA_CHATBOT_LLM_REQUEST_TIMEOUT_SECONDS=45,
    )
    def test_each_new_telegram_prompt_restarts_priority_at_first_main_model(self):
        main_rate_limited_first_prompt = _FakeAgent(error=_RateLimitError("rate limit"))
        second_main_first_prompt = _FakeAgent(response="draft from second main")
        second_main_review = _FakeAgent(response="second main answer")
        main_succeeds_next_prompt = _FakeAgent(response="draft from main")
        main_review_next_prompt = _FakeAgent(response="main recovered")
        with patch.object(
            AutoGenChatbot,
            "_create_model_client",
            side_effect=[_FakeClient(), _FakeClient()],
        ), patch.object(
            AutoGenChatbot,
            "_create_agent",
            side_effect=[
                main_rate_limited_first_prompt,
                second_main_first_prompt,
                second_main_review,
                main_succeeds_next_prompt,
                main_review_next_prompt,
            ],
        ):
            chatbot = AutoGenChatbot(self._chatbot_config())
            first_answer = asyncio.run(chatbot.chat("first prompt", source="telegram"))
            second_answer = asyncio.run(chatbot.chat("second prompt", source="telegram"))
            asyncio.run(chatbot.close())

        self.assertEqual(first_answer, "second main answer")
        self.assertEqual(second_answer, "main recovered")
        self.assertEqual(main_rate_limited_first_prompt.calls, 1)
        self.assertEqual(second_main_first_prompt.calls, 1)
        self.assertEqual(second_main_review.calls, 1)
        self.assertEqual(main_succeeds_next_prompt.calls, 1)
        self.assertEqual(main_review_next_prompt.calls, 1)

    @override_settings(
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY="main-key",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL="https://openrouter.ai/api/v1",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODELS=("haiku-model", "qwen-model", "deepseek-model"),
        SOCIAL_MEDIA_CHATBOT_LLM_API_KEY="groq-key",
        SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL="https://api.groq.com/openai/v1",
        SOCIAL_MEDIA_CHATBOT_LLM_MODEL="groq-model",
        SOCIAL_MEDIA_CHATBOT_LLM_REQUEST_TIMEOUT_SECONDS=45,
    )
    def test_telegram_rate_limit_moves_immediately_to_next_openrouter_model(self):
        agents = [
            _FakeAgent(error=_RateLimitError("provider rate limit")),
            _FakeAgent(response="draft from qwen"),
            _FakeAgent(response="answer from qwen"),
        ]
        with patch.object(
            AutoGenChatbot,
            "_create_model_client",
            side_effect=[_FakeClient(), _FakeClient()],
        ) as create_client, patch.object(
            AutoGenChatbot,
            "_create_agent",
            side_effect=agents,
        ), patch(
            "apps.social_media_chatbot.infrastructure.ai.autogen_chatbot.asyncio.sleep",
            new=AsyncMock(),
        ) as sleep:
            chatbot = AutoGenChatbot(self._chatbot_config())
            answer = asyncio.run(chatbot.chat("hello", source="telegram"))
            asyncio.run(chatbot.close())

        self.assertEqual(answer, "answer from qwen")
        self.assertEqual(
            [call.args[0] for call in create_client.call_args_list],
            ["haiku-model", "qwen-model"],
        )
        self.assertEqual(agents[1].calls, 1)
        self.assertEqual(agents[2].calls, 1)
        sleep.assert_not_awaited()

    @override_settings(
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY="main-key",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL="https://openrouter.ai/api/v1",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODELS=("haiku-model", "qwen-model", "deepseek-model"),
        SOCIAL_MEDIA_CHATBOT_LLM_API_KEY="groq-key",
        SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL="https://api.groq.com/openai/v1",
        SOCIAL_MEDIA_CHATBOT_LLM_MODEL="groq-model",
        SOCIAL_MEDIA_CHATBOT_LLM_REQUEST_TIMEOUT_SECONDS=45,
    )
    def test_telegram_never_uses_groq_after_all_openrouter_models_are_limited(self):
        agents = [
            _FakeAgent(error=_RateLimitError("rate limit"))
            for _ in range(3)
        ]
        with patch.object(
            AutoGenChatbot,
            "_create_model_client",
            side_effect=[_FakeClient() for _ in agents],
        ) as create_client, patch.object(
            AutoGenChatbot,
            "_create_agent",
            side_effect=agents,
        ):
            chatbot = AutoGenChatbot(self._chatbot_config())
            with self.assertRaises(ModelChainUnavailable):
                asyncio.run(chatbot.chat("hello", source="telegram"))
            asyncio.run(chatbot.close())

        self.assertEqual(
            [call.args[0] for call in create_client.call_args_list],
            ["haiku-model", "qwen-model", "deepseek-model"],
        )

    @override_settings(
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY="main-key",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL="https://openrouter.ai/api/v1",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODELS=("haiku-model", "qwen-model", "deepseek-model"),
        SOCIAL_MEDIA_CHATBOT_LLM_API_KEY="groq-key",
        SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL="https://api.groq.com/openai/v1",
        SOCIAL_MEDIA_CHATBOT_LLM_MODEL="groq-model",
        SOCIAL_MEDIA_CHATBOT_LLM_REQUEST_TIMEOUT_SECONDS=45,
    )
    def test_telegram_non_rate_error_retries_ten_times_at_30_seconds_then_falls_through(self):
        first_model_attempts = [
            _FakeAgent(error=RuntimeError("temporary provider error"))
            for _ in range(11)
        ]
        second_model = _FakeAgent(response="answer from qwen")
        second_model_review = _FakeAgent(response="reviewed answer from qwen")
        with patch.object(
            AutoGenChatbot,
            "_create_model_client",
            side_effect=[_FakeClient(), _FakeClient()],
        ) as create_client, patch.object(
            AutoGenChatbot,
            "_create_agent",
            side_effect=[*first_model_attempts, second_model, second_model_review],
        ), patch(
            "apps.social_media_chatbot.infrastructure.ai.autogen_chatbot.asyncio.sleep",
            new=AsyncMock(),
        ) as sleep:
            chatbot = AutoGenChatbot(self._chatbot_config())
            answer = asyncio.run(chatbot.chat("hello", source="telegram"))
            asyncio.run(chatbot.close())

        self.assertEqual(answer, "reviewed answer from qwen")
        self.assertEqual(sleep.await_count, 10)
        self.assertEqual(
            [entry.args[0] for entry in sleep.await_args_list],
            [30] * 10,
        )
        self.assertEqual(
            [call.args[0] for call in create_client.call_args_list],
            ["haiku-model", "qwen-model"],
        )

    @override_settings(
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY="main-key",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL="https://openrouter.ai/api/v1",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODELS=("haiku-model", "qwen-model"),
        SOCIAL_MEDIA_CHATBOT_LLM_API_KEY="groq-key",
        SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL="https://api.groq.com/openai/v1",
        SOCIAL_MEDIA_CHATBOT_LLM_MODEL="groq-model",
        SOCIAL_MEDIA_CHATBOT_LLM_REQUEST_TIMEOUT_SECONDS=45,
    )
    def test_telegram_retries_only_the_review_stage_when_a_draft_is_available(self):
        draft = _FakeAgent(response="Draft phone: 09120000000")
        failed_review = _FakeAgent(error=RuntimeError("temporary review error"))
        final_review = _FakeAgent(response="Phone: 0912 000 0000")
        with patch.object(
            AutoGenChatbot,
            "_create_model_client",
            return_value=_FakeClient(),
        ) as create_client, patch.object(
            AutoGenChatbot,
            "_create_agent",
            side_effect=[draft, failed_review, final_review],
        ), patch(
            "apps.social_media_chatbot.infrastructure.ai.autogen_chatbot.asyncio.sleep",
            new=AsyncMock(),
        ) as sleep:
            chatbot = AutoGenChatbot(self._chatbot_config())
            answer = asyncio.run(chatbot.chat("phone?", source="telegram"))
            asyncio.run(chatbot.close())

        self.assertEqual(answer, "Phone: 0912 000 0000")
        self.assertEqual(draft.calls, 1)
        self.assertIn("Draft phone: 09120000000", failed_review.tasks[0])
        self.assertIn("Draft phone: 09120000000", final_review.tasks[0])
        self.assertEqual(sleep.await_args_list[0].args, (30,))
        create_client.assert_called_once_with(
            "haiku-model", "main-key", "https://openrouter.ai/api/v1"
        )

    @override_settings(
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY="main-key",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL="https://openrouter.ai/api/v1",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODELS=("haiku-model",),
        SOCIAL_MEDIA_CHATBOT_LLM_API_KEY="groq-key",
        SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL="https://api.groq.com/openai/v1",
        SOCIAL_MEDIA_CHATBOT_LLM_MODEL="groq-model",
        SOCIAL_MEDIA_CHATBOT_LLM_REQUEST_TIMEOUT_SECONDS=45,
    )
    @patch(
        "apps.social_media_chatbot.infrastructure.ai.autogen_chatbot.retrieve_knowledge_context",
        return_value=[{
            "title": "Contact page",
            "url": "https://example.test/contact",
            "content": "Support phone: 0912 000 0000",
        }],
    )
    def test_every_answer_is_reviewed_by_the_same_model_with_rag_and_history(
        self, _mock_knowledge
    ):
        history = [SimpleNamespace(role="user", content="Previous question")]
        draft = _FakeAgent(response="Phone: 09120000000")
        reviewer = _FakeAgent(response="Phone: 0912 000 0000")
        with patch.object(
            AutoGenChatbot,
            "_create_model_client",
            return_value=_FakeClient(),
        ) as create_client, patch.object(
            AutoGenChatbot,
            "_create_agent",
            side_effect=[draft, reviewer],
        ):
            chatbot = AutoGenChatbot(self._chatbot_config(knowledge_revision=1))
            answer = asyncio.run(
                chatbot.chat("Support number?", history=history, source="telegram")
            )
            asyncio.run(chatbot.close())

        self.assertEqual(answer, "Phone: 0912 000 0000")
        self.assertEqual(draft.calls, 1)
        self.assertEqual(reviewer.calls, 1)
        self.assertIn("Support phone: 0912 000 0000", draft.tasks[0])
        self.assertIn("Previous question", reviewer.tasks[0])
        self.assertIn("Support phone: 0912 000 0000", reviewer.tasks[0])
        self.assertIn("Phone: 09120000000", reviewer.tasks[0])
        create_client.assert_called_once_with(
            "haiku-model", "main-key", "https://openrouter.ai/api/v1"
        )

    @override_settings(
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY="",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL="",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODELS=(),
        SOCIAL_MEDIA_CHATBOT_LLM_API_KEY="groq-key",
        SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL="https://api.groq.com/openai/v1",
        SOCIAL_MEDIA_CHATBOT_LLM_MODEL="groq-model",
        SOCIAL_MEDIA_CHATBOT_LLM_REQUEST_TIMEOUT_SECONDS=45,
    )
    def test_groq_can_run_when_main_chain_is_not_configured(self):
        fallback_draft = _FakeAgent(response="fallback draft")
        fallback_review = _FakeAgent(response="fallback only answer")
        with patch.object(
            AutoGenChatbot,
            "_create_model_client",
            return_value=_FakeClient(),
        ) as create_client, patch.object(
            AutoGenChatbot,
            "_create_agent",
            side_effect=[fallback_draft, fallback_review],
        ):
            chatbot = AutoGenChatbot(self._chatbot_config())
            answer = asyncio.run(chatbot.chat("hello"))
            asyncio.run(chatbot.close())

        self.assertEqual(answer, "fallback only answer")
        create_client.assert_called_once_with(
            "groq-model", "groq-key", "https://api.groq.com/openai/v1"
        )

    @override_settings(
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY="main-key",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL="https://openrouter.ai/api/v1",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODELS=("haiku-model",),
        SOCIAL_MEDIA_CHATBOT_LLM_API_KEY="groq-key",
        SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL="https://api.groq.com/openai/v1",
        SOCIAL_MEDIA_CHATBOT_LLM_MODEL="groq-model",
        SOCIAL_MEDIA_CHATBOT_LLM_REQUEST_TIMEOUT_SECONDS=45,
    )
    def test_legacy_website_fetch_error_does_not_block_chat_answer(self):
        config = self._chatbot_config()
        config.website_url = "https://unavailable.example"
        with patch(
            "apps.social_media_chatbot.infrastructure.ai.autogen_chatbot.fetch_website_context",
            side_effect=RuntimeError("crawl service unavailable"),
        ), patch.object(
            AutoGenChatbot,
            "_create_model_client",
            return_value=_FakeClient(),
        ), patch.object(
            AutoGenChatbot,
            "_create_agent",
            side_effect=[
                _FakeAgent(response="draft without legacy context"),
                _FakeAgent(response="answer without legacy context"),
            ],
        ):
            chatbot = AutoGenChatbot(config)
            answer = asyncio.run(chatbot.chat("hello"))
            asyncio.run(chatbot.close())
        self.assertEqual(answer, "answer without legacy context")

    @override_settings(
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY="main-key",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL="https://openrouter.ai/api/v1",
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODELS=("haiku-model", "qwen-model", "deepseek-model"),
        SOCIAL_MEDIA_CHATBOT_LLM_API_KEY="groq-key",
        SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL="https://api.groq.com/openai/v1",
        SOCIAL_MEDIA_CHATBOT_LLM_MODEL="groq-model",
        SOCIAL_MEDIA_CHATBOT_LLM_REQUEST_TIMEOUT_SECONDS=45,
    )
    def test_failing_full_chain_raises_retryable_provider_error(self):
        agents = [_FakeAgent(error=RuntimeError("unavailable")) for _ in range(4)]
        with patch.object(
            AutoGenChatbot,
            "_create_model_client",
            side_effect=[_FakeClient() for _ in agents],
        ), patch.object(AutoGenChatbot, "_create_agent", side_effect=agents):
            chatbot = AutoGenChatbot(self._chatbot_config())
            with self.assertRaises(ModelChainUnavailable):
                asyncio.run(chatbot.chat("hello"))
            asyncio.run(chatbot.close())


class _FakeClient:
    async def close(self):
        pass


class _RateLimitError(RuntimeError):
    status_code = 429


class _FakeAgent:
    def __init__(self, *, response=None, error=None, outcomes=None):
        self.response = response
        self.error = error
        self.outcomes = list(outcomes or [])
        self.calls = 0
        self.tasks = []

    async def run(self, *, task):
        self.calls += 1
        self.tasks.append(task)
        if self.outcomes:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return SimpleNamespace(messages=[SimpleNamespace(content=outcome)])
        if self.error is not None:
            raise self.error
        return SimpleNamespace(messages=[SimpleNamespace(content=self.response)])
