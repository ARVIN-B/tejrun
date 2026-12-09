import asyncio
import logging

from autogen_agentchat.agents import AssistantAgent
from autogen_ext.models.openai import OpenAIChatCompletionClient
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from apps.social_media_chatbot.application.retry_policy import (
    TELEGRAM_MODEL_RETRIES,
    TELEGRAM_MODEL_RETRY_DELAY_SECONDS,
)
from apps.social_media_chatbot.infrastructure.ai.knowledge import retrieve_knowledge_context
from apps.social_media_chatbot.infrastructure.ai.context_loader import fetch_website_context
from apps.social_media_chatbot.infrastructure.ai.prompts import (
    build_answer_prompt,
    build_review_prompt,
    build_system_prompt,
)


logger = logging.getLogger(__name__)


class AutoGenChatbot:
    def __init__(self, chatbot_config):
        self.chatbot_config = chatbot_config
        self.main_models = self._configured_main_models()
        self.last_resort_model = self._configured_last_resort_model()
        if (
            getattr(chatbot_config, "social_media", None) == "telegram"
            and not self.main_models
        ):
            raise ImproperlyConfigured(
                "Telegram chatbots require the configured OpenRouter main-model chain."
            )
        if not self.main_models and not self.last_resort_model:
            raise ImproperlyConfigured(
                "Configure the main social chatbot LLM chain or its final Groq fallback."
            )
        self.system_message = self._system_message()
        self.model_clients = {}

    @staticmethod
    def _configured_main_models() -> tuple[tuple[str, str, str], ...]:
        if not (
            settings.SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY
            and settings.SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL
        ):
            return ()

        return tuple(
            (
                model,
                settings.SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY,
                settings.SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL,
            )
            for model in settings.SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODELS
        )

    @staticmethod
    def _configured_last_resort_model() -> tuple[str, str, str] | None:
        if not all((
            settings.SOCIAL_MEDIA_CHATBOT_LLM_API_KEY,
            settings.SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL,
            settings.SOCIAL_MEDIA_CHATBOT_LLM_MODEL,
        )):
            return None
        return (
            settings.SOCIAL_MEDIA_CHATBOT_LLM_MODEL,
            settings.SOCIAL_MEDIA_CHATBOT_LLM_API_KEY,
            settings.SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL,
        )

    @staticmethod
    def _create_model_client(model: str, api_key: str, base_url: str):
        return OpenAIChatCompletionClient(
            model=model,
            api_key=api_key,
            base_url=base_url,
            timeout=settings.SOCIAL_MEDIA_CHATBOT_LLM_REQUEST_TIMEOUT_SECONDS,
            max_retries=0,
            model_info={
                "vision": False,
                "function_calling": False,
                "json_output": False,
                "family": "unknown",
                "structured_output": False,
            },
        )

    def _create_agent(self, model_client):
        return AssistantAgent(
            name="social_media_assistant",
            model_client=model_client,
            system_message=self.system_message,
        )

    def _get_agent(self, model_config: tuple[str, str, str]):
        model, api_key, base_url = model_config
        cache_key = (model, api_key, base_url)
        client = self.model_clients.get(cache_key)
        if client is None:
            client = self._create_model_client(model, api_key, base_url)
            self.model_clients[cache_key] = client
        # Rebuild the agent for every attempt so conversation state comes only
        # from this bot's persisted history and bot-specific RAG context.
        return self._create_agent(client)

    @staticmethod
    def _response_text(result) -> str:
        messages = getattr(result, "messages", None) or []
        if messages:
            content = getattr(messages[-1], "content", None)
            if isinstance(content, str) and content.strip():
                return content.strip()
            if isinstance(content, list):
                parts = [
                    str(getattr(item, "text", "")).strip()
                    for item in content
                    if getattr(item, "text", None)
                ]
                if parts:
                    answer = "\n".join(part for part in parts if part).strip()
                    if answer:
                        return answer
        raise RuntimeError("The language model returned an empty response")

    def _system_message(self) -> str:
        return build_system_prompt(
            brand_name=self.chatbot_config.brand_name,
            custom_instructions=self.chatbot_config.system_prompt,
        )

    async def chat(
        self,
        message: str,
        history=None,
        source: str | None = None,
    ) -> str:
        references = []

        # Keep pre-migration bots working until their owner runs the new site refresh.
        if self.chatbot_config.website_url and not self.chatbot_config.knowledge_revision:
            try:
                website_context = await asyncio.to_thread(
                    fetch_website_context,
                    self.chatbot_config.website_url,
                )
            except Exception as exc:
                logger.warning(
                    "Legacy website context retrieval failed for chatbot id=%s (%s); "
                    "continuing without it",
                    self.chatbot_config.pk,
                    type(exc).__name__,
                )
                website_context = ""
            if website_context:
                references.append({
                    "type": "legacy_website",
                    "title": "Website reference",
                    "url": self.chatbot_config.website_url,
                    "content": website_context,
                })

        if self.chatbot_config.knowledge_markdown and not self.chatbot_config.knowledge_revision:
            references.append({
                "type": "uploaded_file",
                "title": self.chatbot_config.knowledge_filename or "Bot reference file",
                "url": "",
                "content": self.chatbot_config.knowledge_markdown[:12_000],
            })

        if self.chatbot_config.knowledge_revision:
            try:
                knowledge = await asyncio.to_thread(
                    retrieve_knowledge_context,
                    self.chatbot_config.pk,
                    self.chatbot_config.knowledge_revision,
                    message,
                )
            except Exception as exc:
                logger.warning(
                    "Knowledge retrieval failed for chatbot id=%s (%s)",
                    self.chatbot_config.pk,
                    type(exc).__name__,
                )
                knowledge = []
            if knowledge:
                for item in knowledge:
                    references.append({
                        "type": "website" if item.get("url") else "bot_reference",
                        "title": str(item.get("title") or "Reference"),
                        "url": str(item.get("url") or ""),
                        "content": str(item.get("content") or ""),
                    })

        context = {
            "conversation_history": [
                {
                    "role": "user" if item.role == "user" else "assistant",
                    "content": item.content,
                }
                for item in (history or [])
            ],
            "reference_material": references,
            "current_user_message": message,
        }
        prompt = build_answer_prompt(context)

        is_telegram = source == "telegram"
        model_chain = [(model_config, "main") for model_config in self.main_models]
        if self.last_resort_model and not is_telegram:
            model_chain.append((self.last_resort_model, "last_resort"))

        last_error = None
        for model_config, tier in model_chain:
            model = model_config[0]
            retries = TELEGRAM_MODEL_RETRIES if is_telegram else 0
            draft = None
            for attempt in range(retries + 1):
                try:
                    if draft is None:
                        draft = await self._run_model(model_config, prompt)
                    review_prompt = build_review_prompt(context, draft)
                    return await self._run_model(model_config, review_prompt)
                except Exception as exc:
                    last_error = exc
                    if not is_telegram:
                        break
                    if self._is_rate_limit_error(exc):
                        logger.warning(
                            "Telegram model %s hit a rate limit for chatbot id=%s; "
                            "moving to the next model",
                            model,
                            self.chatbot_config.pk,
                        )
                        break
                    if attempt >= retries:
                        logger.warning(
                            "Telegram model %s failed after %s attempts for chatbot id=%s; "
                            "moving to the next model (%s)",
                            model,
                            retries + 1,
                            self.chatbot_config.pk,
                            type(exc).__name__,
                        )
                        break
                    logger.warning(
                        "Telegram model %s failed for chatbot id=%s (%s); retry %s/%s "
                        "in %s seconds",
                        model,
                        self.chatbot_config.pk,
                        type(exc).__name__,
                        attempt + 1,
                        retries,
                        TELEGRAM_MODEL_RETRY_DELAY_SECONDS,
                    )
                    await asyncio.sleep(TELEGRAM_MODEL_RETRY_DELAY_SECONDS)

            if not is_telegram:
                logger.warning(
                    "Social chatbot %s model %s failed for chatbot id=%s (%s)",
                    tier,
                    model,
                    self.chatbot_config.pk,
                    type(last_error).__name__ if last_error else "unknown",
                )
        if last_error is not None:
            raise ModelChainUnavailable(
                f"All {len(model_chain)} configured social chatbot models failed."
            ) from last_error
        raise ImproperlyConfigured(
            "No social chatbot LLM is configured for this request."
        )

    async def _run_model(self, model_config: tuple[str, str, str], prompt: str) -> str:
        result = await self._get_agent(model_config).run(task=prompt)
        return self._response_text(result)

    @staticmethod
    def _is_rate_limit_error(exc: BaseException) -> bool:
        pending = [exc]
        inspected: set[int] = set()
        while pending:
            current = pending.pop()
            if id(current) in inspected:
                continue
            inspected.add(id(current))

            if getattr(current, "status_code", None) == 429:
                return True
            response = getattr(current, "response", None)
            if getattr(response, "status_code", None) == 429:
                return True

            body = getattr(current, "body", None)
            if isinstance(body, dict):
                error = body.get("error")
                if isinstance(error, dict):
                    code = str(error.get("code") or error.get("type") or "").casefold()
                    if "rate_limit" in code or "too_many_requests" in code:
                        return True

            error_code = str(getattr(current, "code", "")).casefold()
            if "rate_limit" in error_code or "too_many_requests" in error_code:
                return True

            if isinstance(current, BaseExceptionGroup):
                pending.extend(current.exceptions)
            cause = getattr(current, "__cause__", None)
            context = getattr(current, "__context__", None)
            if cause is not None:
                pending.append(cause)
            if context is not None:
                pending.append(context)

        return False

    async def close(self):
        for client in self.model_clients.values():
            try:
                await client.close()
            except Exception as exc:
                logger.warning(
                    "Could not close social chatbot LLM client (%s)",
                    type(exc).__name__,
                )


class ModelChainUnavailable(RuntimeError):
    """Raised after every configured provider/model failed one full cycle."""
