import asyncio
from dataclasses import dataclass
import logging

from aiogram import Bot, Dispatcher
from aiogram.types import Message
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest

from apps.social_media_chatbot.application.use_cases.chat import (
    ChatUseCase,
)
from apps.social_media_chatbot.application.retry_policy import retry_delay
from apps.social_media_chatbot.infrastructure.ai.autogen_chatbot import (
    AutoGenChatbot,
)
from apps.social_media_chatbot.infrastructure.telegram.formatting import (
    render_telegram_response,
)
from apps.social_media_chatbot.infrastructure.persistence.repositories.django_chat_memory import (
    DjangoChatMemoryRepository,
)
from apps.agents.models import Chatbot as ChatbotConfig


logger = logging.getLogger(__name__)
TELEGRAM_SAFE_MESSAGE_LENGTH = 3900


def _telegram_text_units(text: str) -> int:
    # Counting UTF-16 units leaves room for supplementary characters such as emoji.
    return sum(2 if ord(character) > 0xFFFF else 1 for character in text)


def _split_telegram_text(text: str, limit: int = TELEGRAM_SAFE_MESSAGE_LENGTH) -> list[str]:
    chunks = []
    start = 0
    while start < len(text):
        end = start
        units = 0
        while end < len(text):
            units_for_character = 2 if ord(text[end]) > 0xFFFF else 1
            if units + units_for_character > limit:
                break
            units += units_for_character
            end += 1
        if end < len(text):
            boundary = max(text.rfind("\n", start, end), text.rfind(" ", start, end))
            if boundary > start + limit // 2:
                end = boundary + 1
        chunks.append(text[start:end])
        start = end
    return chunks


async def _send_response(message: Message, response: str) -> None:
    formatted, plain_text = render_telegram_response(response)
    if _telegram_text_units(plain_text) > TELEGRAM_SAFE_MESSAGE_LENGTH:
        for chunk in _split_telegram_text(plain_text):
            await message.answer(chunk, parse_mode=None)
        return

    try:
        await message.answer(formatted, parse_mode=ParseMode.HTML)
    except TelegramBadRequest as exc:
        error_text = str(exc).casefold()
        if "parse" in error_text or "entit" in error_text:
            await message.answer(plain_text, parse_mode=None)
            return
        if "too long" in error_text:
            for chunk in _split_telegram_text(plain_text):
                await message.answer(chunk, parse_mode=None)
            return
        raise


@dataclass
class TelegramBotConfig:
    bot_id: str
    token: str
    updated_at: str = ""


class TelegramBot:

    def __init__(self, config: TelegramBotConfig):
        self.config = config

        self.bot = Bot(
            token=config.token,
            default=DefaultBotProperties(
                parse_mode=ParseMode.HTML,
            ),
        )

        self.dp = Dispatcher()

        self._register_handlers()

    def _register_handlers(self):

        @self.dp.message()
        async def message_handler(message: Message):

            if not message.text:
                return

            if not message.from_user:
                return

            telegram_user_id = str(
                message.from_user.id
            )

            response = None
            failed_attempt = 0
            while True:
                chatbot = None
                try:
                    if response is None:
                        bot_config = await self._load_bot_config()
                        if bot_config is None:
                            return
                        chatbot = AutoGenChatbot(bot_config)
                        use_case = ChatUseCase(
                            chatbot=chatbot,
                            memory_repository=DjangoChatMemoryRepository(),
                        )
                        response = await use_case.execute(
                            source="telegram",
                            bot_id=self.config.bot_id,
                            external_id=telegram_user_id,
                            message=message.text,
                        )

                    await _send_response(message, response)
                    return
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    delay = retry_delay(failed_attempt)
                    failed_attempt += 1
                    logger.error(
                        "Telegram message processing failed for bot_id=%s "
                        "(error=%s); retrying in %.1f seconds (attempt=%s)",
                        self.config.bot_id,
                        type(exc).__name__,
                        delay,
                        failed_attempt,
                    )
                    await asyncio.sleep(delay)
                finally:
                    if chatbot is not None:
                        await chatbot.close()

    async def _load_bot_config(self):
        from asgiref.sync import sync_to_async

        @sync_to_async
        def load():
            return ChatbotConfig.objects.filter(
                pk=self.config.bot_id,
                social_media="telegram",
                is_active=True,
                knowledge_status=ChatbotConfig.KNOWLEDGE_READY,
            ).first()

        return await load()

    async def run(self):

        logger.info("Starting Telegram bot: %s", self.config.bot_id)

        await self.dp.start_polling(
            self.bot
        )

    async def close(self):

        await self.bot.session.close()
