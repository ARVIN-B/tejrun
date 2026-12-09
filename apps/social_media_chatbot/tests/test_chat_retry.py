import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

from asgiref.sync import async_to_sync
from aiogram.enums import ParseMode
from django.test import SimpleTestCase, TestCase

from apps.social_media_chatbot.application.use_cases.chat import ChatUseCase
from apps.social_media_chatbot.infrastructure.ai.autogen_chatbot import ModelChainUnavailable
from apps.social_media_chatbot.infrastructure.persistence.repositories.django_chat_memory import (
    DjangoChatMemoryRepository,
)
from apps.social_media_chatbot.models import ChatUser, Conversation, Message
from apps.social_media_chatbot.infrastructure.telegram.bot import (
    TELEGRAM_SAFE_MESSAGE_LENGTH,
    TelegramBot,
    TelegramBotConfig,
    _send_response,
    _split_telegram_text,
    _telegram_text_units,
)
from apps.social_media_chatbot.infrastructure.telegram.formatting import (
    render_telegram_response,
)
from apps.social_media_chatbot.tasks import process_evolution_message


class ChatUseCaseRetryTests(SimpleTestCase):
    def test_whatsapp_message_task_has_unlimited_retries(self):
        self.assertIsNone(process_evolution_message.max_retries)

    def test_telegram_retries_transient_processing_errors_without_static_reply(self):
        message = SimpleNamespace(
            text="hello",
            from_user=SimpleNamespace(id=123),
            answer=AsyncMock(),
        )
        bot_instance = Mock()
        bot_instance.close = AsyncMock()
        use_case = Mock()
        use_case.execute = AsyncMock(side_effect=[RuntimeError("temporary"), "real answer"])

        with patch("apps.social_media_chatbot.infrastructure.telegram.bot.Bot"), \
             patch.object(TelegramBot, "_load_bot_config", new=AsyncMock(return_value=object())), \
             patch("apps.social_media_chatbot.infrastructure.telegram.bot.AutoGenChatbot", return_value=bot_instance), \
             patch("apps.social_media_chatbot.infrastructure.telegram.bot.ChatUseCase", return_value=use_case), \
             patch("apps.social_media_chatbot.infrastructure.telegram.bot.retry_delay", return_value=0.01), \
             patch("apps.social_media_chatbot.infrastructure.telegram.bot.asyncio.sleep", new=AsyncMock()):
            telegram = TelegramBot(TelegramBotConfig(bot_id="42", token="123456:fake-token"))
            handler = telegram.dp.message.handlers[0].callback
            asyncio.run(handler(message))

        self.assertEqual(use_case.execute.await_count, 2)
        message.answer.assert_awaited_once_with("real answer", parse_mode=ParseMode.HTML)
        bot_instance.close.assert_awaited()

    def test_invalid_html_is_retried_as_plain_text(self):
        class FakeBadRequest(Exception):
            pass

        message = Mock()
        message.answer = AsyncMock(side_effect=[FakeBadRequest("can't parse entities"), None])
        with patch(
            "apps.social_media_chatbot.infrastructure.telegram.bot.TelegramBadRequest",
            FakeBadRequest,
        ):
            asyncio.run(_send_response(message, "5 < 10 and text"))

        self.assertEqual(
            message.answer.await_args_list,
            [
                call("5 &lt; 10 and text", parse_mode=ParseMode.HTML),
                call("5 < 10 and text", parse_mode=None),
            ],
        )

    def test_links_and_phone_numbers_keep_their_direction_and_asset_links_are_removed(self):
        formatted, plain = render_telegram_response(
            "برای تماس 0912 058 0103 و اطلاعات [صفحهٔ تماس](https://example.test/contact) را ببینید. "
            "یا https://example.test/faq را باز کنید. "
            "![🌟](https://fonts.gstatic.com/s/e/notoemoji/17.0/1f31f/32.png)"
        )

        self.assertIn("\u200e0912 058 0103\u200e", formatted)
        self.assertIn("\u200e0912 058 0103\u200e", plain)
        self.assertIn(
            '<a href="https://example.test/contact">صفحهٔ تماس</a>',
            formatted,
        )
        self.assertIn("صفحهٔ تماس: \u200ehttps://example.test/contact\u200e", plain)
        self.assertIn(
            '<a href="https://example.test/faq">\u200ehttps://example.test/faq\u200e</a>',
            formatted,
        )
        self.assertIn("\u200ehttps://example.test/faq\u200e", plain)
        self.assertNotIn("\u2069", formatted)
        self.assertNotIn("\u2069", plain)
        self.assertNotIn("fonts.gstatic.com", formatted)
        self.assertNotIn("fonts.gstatic.com", plain)
        self.assertNotIn("**", formatted)

    def test_long_telegram_answers_are_split_below_platform_limit(self):
        for text in ("word " * 2000, "🙂 " * 2500):
            with self.subTest(sample=text[:4]):
                chunks = _split_telegram_text(text)
                self.assertEqual("".join(chunks), text)
                self.assertGreater(len(chunks), 1)
                self.assertTrue(all(
                    _telegram_text_units(chunk) <= TELEGRAM_SAFE_MESSAGE_LENGTH
                    for chunk in chunks
                ))

                message = Mock()
                message.answer = AsyncMock()
                asyncio.run(_send_response(message, text))
                self.assertEqual(message.answer.await_count, len(chunks))
        self.assertTrue(all(entry.kwargs == {"parse_mode": None} for entry in message.answer.await_args_list))


class ChatExchangePersistenceTests(TestCase):
    def test_user_message_and_answer_are_saved_as_one_exchange(self):
        user = ChatUser.objects.create(
            source=ChatUser.SOURCE_TELEGRAM,
            bot_id="42",
            external_id="user-7",
        )
        conversation = Conversation.objects.create(user=user)

        async_to_sync(DjangoChatMemoryRepository().save_exchange)(
            conversation=conversation,
            user_message="hello",
            assistant_message="hello there",
        )

        self.assertEqual(
            list(Message.objects.filter(conversation=conversation).values_list("role", "content")),
            [(Message.ROLE_USER, "hello"), (Message.ROLE_ASSISTANT, "hello there")],
        )

    def test_provider_recovery_reuses_history_and_persists_one_exchange(self):
        conversation = object()

        class Memory:
            async def get_or_create_user(self, **_kwargs):
                return object()

            async def get_or_create_conversation(self, _user):
                return conversation

            async def get_history(self, **_kwargs):
                return ["prior history"]

            save_exchange = AsyncMock()

        class Chatbot:
            def __init__(self):
                self.calls = []

            async def chat(self, *, message, history, source=None):
                self.calls.append((message, history))
                if len(self.calls) == 1:
                    raise ModelChainUnavailable("providers unavailable")
                return "answer after recovery"

        chatbot = Chatbot()
        memory = Memory()
        use_case = ChatUseCase(chatbot, memory)

        with patch(
            "apps.social_media_chatbot.application.use_cases.chat.retry_delay",
            return_value=0.01,
        ), patch(
            "apps.social_media_chatbot.application.use_cases.chat.asyncio.sleep",
            new=AsyncMock(),
        ) as sleep:
            result = asyncio.run(use_case.execute(
                source="telegram",
                bot_id="42",
                external_id="user-7",
                message="current question",
            ))

        self.assertEqual(result, "answer after recovery")
        self.assertEqual(len(chatbot.calls), 2)
        self.assertEqual(chatbot.calls[0], chatbot.calls[1])
        sleep.assert_awaited_once_with(0.01)
        memory.save_exchange.assert_awaited_once_with(
            conversation=conversation,
            user_message="current question",
            assistant_message="answer after recovery",
        )

    def test_whatsapp_can_return_after_one_model_cycle_for_celery_retry(self):
        class Memory:
            async def get_or_create_user(self, **_kwargs):
                return object()

            async def get_or_create_conversation(self, _user):
                return object()

            async def get_history(self, **_kwargs):
                return []

            save_exchange = AsyncMock()

        chatbot = Mock()

        async def fail_one_cycle(*_args, **_kwargs):
            raise ModelChainUnavailable("providers unavailable")

        chatbot.chat.side_effect = fail_one_cycle
        use_case = ChatUseCase(chatbot, Memory())

        with patch(
            "apps.social_media_chatbot.application.use_cases.chat.asyncio.sleep",
            new=AsyncMock(),
        ) as sleep:
            with self.assertRaises(ModelChainUnavailable):
                asyncio.run(use_case.execute(
                    source="whatsapp",
                    bot_id="42",
                    external_id="user-7",
                    message="current question",
                    retry_provider_failures=False,
                ))

        sleep.assert_not_awaited()
