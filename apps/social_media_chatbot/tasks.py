import logging
from urllib.parse import urlsplit

import httpx
from asgiref.sync import async_to_sync
from celery import shared_task
from django.conf import settings
from django.db import transaction

from apps.agents.models import Chatbot as ChatbotConfig
from apps.social_media_chatbot.application.use_cases.chat import ChatUseCase
from apps.social_media_chatbot.application.retry_policy import retry_delay
from apps.social_media_chatbot.infrastructure.ai.autogen_chatbot import AutoGenChatbot
from apps.social_media_chatbot.infrastructure.persistence.models import InboundMessageEvent
from apps.social_media_chatbot.infrastructure.persistence.repositories.django_chat_memory import (
    DjangoChatMemoryRepository,
)
from apps.social_media_chatbot.infrastructure.ai.knowledge import (
    KnowledgeIndexError,
    publish_knowledge_index,
)
from apps.social_media_chatbot.infrastructure.whatsapp.evolution import (
    EvolutionApiError,
    configure_instance_webhook,
    send_text,
)


logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    name="social_media_chatbot.process_evolution_message",
    max_retries=None,
    default_retry_delay=5,
    acks_late=True,
    reject_on_worker_lost=True,
)
def process_evolution_message(self, event_id: int):
    delivery_info = getattr(self.request, "delivery_info", None) or {}
    redelivered = bool(delivery_info.get("redelivered"))
    with transaction.atomic():
        event = (
            InboundMessageEvent.objects.select_for_update()
            .select_related("chatbot")
            .get(pk=event_id)
        )
        if event.status == InboundMessageEvent.STATUS_SENT:
            return
        if (
            not event.chatbot.is_active
            or event.chatbot.knowledge_status != ChatbotConfig.KNOWLEDGE_READY
        ):
            event.status = InboundMessageEvent.STATUS_FAILED
            event.last_error = "chatbot_inactive"
            event.save(update_fields=["status", "last_error", "updated_at"])
            return
        if (
            event.status == InboundMessageEvent.STATUS_PROCESSING
            and not event.is_stale()
            and not redelivered
        ):
            return
        event.status = InboundMessageEvent.STATUS_PROCESSING
        event.last_error = ""
        event.save(update_fields=["status", "last_error", "updated_at"])

    try:
        if not event.response:
            chatbot = AutoGenChatbot(event.chatbot)
            try:
                use_case = ChatUseCase(chatbot, DjangoChatMemoryRepository())
                event.response = async_to_sync(use_case.execute)(
                    source="whatsapp",
                    bot_id=str(event.chatbot_id),
                    external_id=event.sender_id,
                    message=event.message,
                    retry_provider_failures=False,
                )
                event.save(update_fields=["response", "updated_at"])
            finally:
                async_to_sync(chatbot.close)()
        if not ChatbotConfig.objects.filter(
            pk=event.chatbot_id,
            is_active=True,
            knowledge_status=ChatbotConfig.KNOWLEDGE_READY,
            social_media="whatsapp",
        ).exists():
            InboundMessageEvent.objects.filter(pk=event.pk).update(
                status=InboundMessageEvent.STATUS_FAILED,
                last_error="chatbot_inactive",
            )
            return
        send_text(event.chatbot, event.sender_id, event.response)
        InboundMessageEvent.objects.filter(pk=event.pk).update(
            status=InboundMessageEvent.STATUS_SENT,
            last_error="",
        )
    except Exception as exc:
        InboundMessageEvent.objects.filter(pk=event.pk).update(
            status=InboundMessageEvent.STATUS_PENDING,
            last_error=type(exc).__name__[:255],
        )
        delay = retry_delay(self.request.retries)
        logger.warning(
            "WhatsApp message event id=%s failed (%s); retrying in %.1f seconds (attempt=%s)",
            event.pk,
            type(exc).__name__,
            delay,
            self.request.retries + 1,
        )
        raise self.retry(exc=exc, countdown=delay)


def _set_knowledge_failed(chatbot_id: int, generation: int, error_code: str) -> None:
    ChatbotConfig.objects.filter(
        pk=chatbot_id,
        knowledge_generation=generation,
    ).update(
        is_active=False,
        knowledge_status=ChatbotConfig.KNOWLEDGE_FAILED,
        site_crawl_job_id="",
        knowledge_error=error_code[:255],
    )


def _business_discovery_request(method: str, path: str, *, payload=None):
    base_url = settings.SOCIAL_MEDIA_CHATBOT_BUSINESS_DISCOVERY_BASE_URL.rstrip("/")
    api_key = settings.SOCIAL_MEDIA_CHATBOT_BUSINESS_DISCOVERY_API_KEY
    if not base_url or not api_key:
        raise KnowledgeIndexError("Business Discovery is not configured")
    with httpx.Client(timeout=httpx.Timeout(30, connect=5), trust_env=False) as client:
        response = client.request(
            method,
            f"{base_url}{path}",
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
        )
        response.raise_for_status()
        return response.json()


def _business_discovery_path(value: str) -> str:
    """Accept only relative paths or same-origin links returned by Business Discovery."""
    if not value:
        raise ValueError("Business Discovery omitted a link")
    base = urlsplit(settings.SOCIAL_MEDIA_CHATBOT_BUSINESS_DISCOVERY_BASE_URL)
    parsed = urlsplit(str(value))
    if parsed.scheme or parsed.netloc:
        if parsed.scheme != base.scheme or parsed.netloc != base.netloc:
            raise ValueError("Business Discovery returned a cross-origin site-crawl link")
    path = parsed.path
    if (
        parsed.query
        or parsed.fragment
        or any(part in {".", ".."} for part in path.split("/"))
    ):
        raise ValueError("Business Discovery returned an invalid site-crawl link")
    return path


def _site_crawl_path(value: str) -> str:
    """Accept only Business Discovery's same-origin site-crawl links."""
    path = _business_discovery_path(value)
    if not path.startswith("/v1/site-crawls/"):
        raise ValueError("Business Discovery returned an invalid site-crawl link")
    return path


def _site_crawl_stop_path(value: str) -> str:
    """Validate the separate shared-job stop route returned for a site crawl."""
    path = _business_discovery_path(value)
    parts = path.split("/")
    if (
        len(parts) != 5
        or parts[1:3] != ["v1", "jobs"]
        or not parts[3]
        or not all(char.isalnum() or char in "-_" for char in parts[3])
        or parts[4] != "stop"
    ):
        raise ValueError("Business Discovery returned an invalid site-crawl stop link")
    return path


def _schedule_site_crawl_cancel(job_id: str, status_url: str = "", stop_url: str = "") -> None:
    if not job_id:
        return
    try:
        cancel_site_crawl.apply_async(
            args=(job_id, status_url, stop_url, False),
            queue="social_chatbot",
        )
    except Exception:
        logger.exception("Could not schedule cancellation for site crawl job %s", job_id)


@shared_task(
    bind=True,
    name="social_media_chatbot.prepare_chatbot_knowledge",
    max_retries=5,
    default_retry_delay=30,
    acks_late=True,
    reject_on_worker_lost=True,
)
def prepare_chatbot_knowledge(
    self,
    chatbot_id: int,
    generation: int,
    crawl_job_id: str = "",
    status_url: str = "",
    result_url: str = "",
):
    """Poll a queued site crawl, then atomically publish this bot's vector index."""
    chatbot = ChatbotConfig.objects.filter(pk=chatbot_id).first()
    if chatbot is None or chatbot.knowledge_generation != generation:
        return

    site_pages = []
    if chatbot.website_url:
        try:
            if not crawl_job_id:
                result = _business_discovery_request(
                    "POST",
                    "/v1/site-crawls",
                    payload={
                        "request_id": chatbot.knowledge_request_id,
                        "bot_id": str(chatbot.pk),
                        "url": chatbot.website_url,
                    },
                )
                crawl_job_id = str(result["job_id"])
                status_url = _site_crawl_path(result.get("status_url", ""))
                result_url = _site_crawl_path(result.get("result_url", ""))
                stop_url = str(result.get("stop_url") or "")
                if stop_url:
                    stop_url = _site_crawl_stop_path(stop_url)
                updated = ChatbotConfig.objects.filter(
                    pk=chatbot_id,
                    knowledge_generation=generation,
                ).update(
                    site_crawl_job_id=crawl_job_id,
                    knowledge_status=ChatbotConfig.KNOWLEDGE_CRAWLING,
                    knowledge_error="",
                )
                if not updated:
                    _schedule_site_crawl_cancel(
                        crawl_job_id,
                        status_url,
                        stop_url,
                    )
                    return
                prepare_chatbot_knowledge.apply_async(
                    args=(chatbot_id, generation, crawl_job_id, status_url, result_url),
                    countdown=7,
                    queue="social_chatbot",
                )
                return

            if not status_url:
                status_url = f"/v1/site-crawls/{crawl_job_id}"
            if not result_url:
                result_url = f"/v1/site-crawls/{crawl_job_id}/result"
            status_data = _business_discovery_request(
                "GET", _site_crawl_path(status_url)
            )
            crawl_status = status_data.get("status")
            if crawl_status in {"queued", "running", "crawling", "stopping", "stop_requested"}:
                prepare_chatbot_knowledge.apply_async(
                    args=(chatbot_id, generation, crawl_job_id, status_url, result_url),
                    countdown=8,
                    queue="social_chatbot",
                )
                return
            if crawl_status != "completed":
                _set_knowledge_failed(chatbot_id, generation, "site_crawl_failed")
                return
            result = _business_discovery_request(
                "GET", _site_crawl_path(result_url)
            )
            site_pages = result.get("pages") or []
            page_limit_reached = bool(
                status_data.get("page_limit_reached") or result.get("page_limit_reached")
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code >= 500 or exc.response.status_code == 429:
                if self.request.retries < self.max_retries:
                    raise self.retry(exc=exc, countdown=min(300, 30 * (self.request.retries + 1)))
            _set_knowledge_failed(chatbot_id, generation, "business_discovery_http_error")
            return
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            if self.request.retries < self.max_retries:
                raise self.retry(exc=exc, countdown=min(300, 30 * (self.request.retries + 1)))
            _set_knowledge_failed(chatbot_id, generation, "business_discovery_unavailable")
            return
        except KnowledgeIndexError:
            _set_knowledge_failed(chatbot_id, generation, "business_discovery_not_configured")
            return

    ChatbotConfig.objects.filter(
        pk=chatbot_id,
        knowledge_generation=generation,
    ).update(knowledge_status=ChatbotConfig.KNOWLEDGE_INDEXING)
    chatbot.refresh_from_db()
    if chatbot.knowledge_generation != generation:
        return
    try:
        if chatbot.social_media == "whatsapp":
            configure_instance_webhook(chatbot)
        published = publish_knowledge_index(
            chatbot_id=chatbot_id,
            generation=generation,
            site_pages=site_pages,
            page_limit_reached=page_limit_reached if chatbot.website_url else False,
        )
        if published and chatbot.social_media == "whatsapp":
            ChatbotConfig.objects.filter(pk=chatbot_id).update(
                evolution_webhook_configured=True
            )
    except (KnowledgeIndexError, EvolutionApiError) as exc:
        if (
            isinstance(exc, KnowledgeIndexError)
            and "request failed" in str(exc)
            and self.request.retries < self.max_retries
        ):
            raise self.retry(exc=exc, countdown=min(300, 30 * (self.request.retries + 1)))
        if isinstance(exc, KnowledgeIndexError):
            message = str(exc).lower()
            if "authentication failed" in message:
                error_code = "embedding_auth_failed"
            elif "content safety screening" in message:
                error_code = "embedding_input_rejected"
            elif "limit" in message:
                error_code = "knowledge_limit"
            elif "usable page content" in message:
                error_code = "site_content_unavailable"
            else:
                error_code = "embedding_failed"
        else:
            error_code = "whatsapp_webhook_failed"
        _set_knowledge_failed(chatbot_id, generation, error_code)
        return
    except Exception as exc:
        logger.exception(
            "Unexpected knowledge build failure for chatbot id=%s generation=%s (%s)",
            chatbot_id,
            generation,
            type(exc).__name__,
        )
        _set_knowledge_failed(chatbot_id, generation, "knowledge_build_failed")
        return


@shared_task(
    bind=True,
    name="social_media_chatbot.cancel_site_crawl",
    max_retries=5,
    default_retry_delay=15,
    acks_late=True,
    reject_on_worker_lost=True,
)
def cancel_site_crawl(
    self,
    job_id: str,
    status_url: str = "",
    stop_url: str = "",
    stop_requested: bool = False,
):
    """Stop a superseded bot crawl and poll until its queue slot is released."""
    status_url = status_url or f"/v1/site-crawls/{job_id}"
    try:
        status_data = _business_discovery_request("GET", _site_crawl_path(status_url))
        if status_data.get("status") in {"completed", "failed", "stopped", "cancelled"}:
            return
        if not stop_requested:
            stop_url = _site_crawl_stop_path(stop_url or status_data.get("stop_url", ""))
            _business_discovery_request("POST", stop_url)
        cancel_site_crawl.apply_async(
            args=(job_id, status_url, stop_url, True),
            countdown=8,
            queue="social_chatbot",
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return
        if exc.response.status_code == 409:
            cancel_site_crawl.apply_async(
                args=(job_id, status_url, stop_url, True),
                countdown=8,
                queue="social_chatbot",
            )
            return
        if exc.response.status_code >= 500 or exc.response.status_code == 429:
            raise self.retry(exc=exc, countdown=min(120, 15 * (self.request.retries + 1)))
        logger.warning("Site crawl cancellation rejected for job %s (HTTP %s)", job_id, exc.response.status_code)
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        raise self.retry(exc=exc, countdown=min(120, 15 * (self.request.retries + 1)))
