import asyncio
import logging

from apps.social_media_chatbot.application.retry_policy import retry_delay
from apps.social_media_chatbot.infrastructure.ai.autogen_chatbot import ModelChainUnavailable


logger = logging.getLogger(__name__)


class ChatUseCase:

    def __init__(
        self,
        chatbot,
        memory_repository,
    ):
        self.chatbot = chatbot
        self.memory_repository = memory_repository

    async def execute(
        self,
        source: str,
        external_id: str,
        message: str,
        bot_id: str | None = None,
        retry_provider_failures: bool = True,
    ):
        # 1. Find or create user
        user = await self.memory_repository.get_or_create_user(
            source=source,
            external_id=external_id,
            bot_id=bot_id,
        )

        # 2. Find or create conversation
        conversation = await self.memory_repository.get_or_create_conversation(user)

        # 3. Load previous history
        history = await self.memory_repository.get_history(
            conversation=conversation,
            limit=20,
        )

        # 4. Send history + current message to AI
        failed_attempt = 0
        while True:
            try:
                response = await self.chatbot.chat(
                    message=message,
                    history=history,
                    **({"source": source} if source == "telegram" else {}),
                )
                break
            except ModelChainUnavailable:
                if not retry_provider_failures:
                    raise
                delay = retry_delay(failed_attempt)
                failed_attempt += 1
                logger.warning(
                    "All social chatbot models failed for bot_id=%s; retrying "
                    "the priority chain in %.1f seconds (round=%s)",
                    bot_id,
                    delay,
                    failed_attempt,
                )
                await asyncio.sleep(delay)

        # Save the user/assistant pair atomically so a transient database
        # failure cannot leave half an exchange in the next prompt's history.
        await self.memory_repository.save_exchange(
            conversation=conversation,
            user_message=message,
            assistant_message=response,
        )

        return response
