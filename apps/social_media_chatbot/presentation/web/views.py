from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST
import logging
import uuid
import secrets

from apps.agents.models import Agent, Chatbot
from apps.social_media_chatbot.infrastructure.persistence.models import ChatbotKnowledgeChunk

from .forms import ChatbotForm
from apps.social_media_chatbot.infrastructure.whatsapp.evolution import (
    EvolutionApiError,
    configure_instance_webhook,
    connect_instance,
    connection_state,
    delete_instance,
    disable_instance_webhook,
)


logger = logging.getLogger(__name__)


def _sync_whatsapp_webhook(chatbot, *, enabled):
    if chatbot.social_media != "whatsapp":
        return True
    try:
        if enabled:
            configure_instance_webhook(chatbot)
        else:
            disable_instance_webhook(chatbot)
        chatbot.evolution_webhook_configured = enabled
        chatbot.save(update_fields=["evolution_webhook_configured", "updated_at"])
        return True
    except EvolutionApiError:
        logger.warning("Evolution webhook configuration failed for chatbot id=%s", chatbot.pk)
        chatbot.evolution_webhook_configured = False
        chatbot.save(update_fields=["evolution_webhook_configured", "updated_at"])
        return False


def _management_agent(owner):
    agent, _ = Agent.objects.get_or_create(
        slug=f"social-media-chatbots-{owner.pk}",
        defaults={
            "name": "Social Media Chatbots",
            "description": "Bots managed from the Social Media Chatbot dashboard.",
            "is_active": True,
        },
    )
    return agent


def _schedule_knowledge_build(chatbot):
    from apps.social_media_chatbot.tasks import prepare_chatbot_knowledge

    try:
        prepare_chatbot_knowledge.delay(chatbot.pk, chatbot.knowledge_generation)
        return True
    except Exception as exc:
        logger.exception("Could not queue knowledge build for chatbot id=%s", chatbot.pk)
        Chatbot.objects.filter(
            pk=chatbot.pk,
            knowledge_generation=chatbot.knowledge_generation,
        ).update(
            is_active=False,
            knowledge_status=Chatbot.KNOWLEDGE_FAILED,
            knowledge_error="task_queue_unavailable",
        )
        return False


def _queue_knowledge_build(chatbot):
    config_fields = (
        "name",
        "social_media",
        "brand_name",
        "system_prompt",
        "website_url",
        "knowledge_markdown",
        "knowledge_filename",
        "model",
        "base_url",
        "platform_api_key",
        "telegram_bot_token",
    )
    previous_crawl_job_id = ""
    with transaction.atomic():
        current = Chatbot.objects.select_for_update().get(pk=chatbot.pk)
        # Persist the submitted form fields under the same row lock as the
        # generation change, so simultaneous refreshes cannot reuse a generation.
        for field in config_fields:
            setattr(current, field, getattr(chatbot, field))
        previous_crawl_job_id = current.site_crawl_job_id
        has_knowledge_source = bool(current.website_url or current.knowledge_markdown.strip())
        current.knowledge_generation += 1
        current.knowledge_request_id = f"social-{current.pk}-{uuid.uuid4().hex}"
        current.site_crawl_job_id = ""
        current.knowledge_error = ""
        if has_knowledge_source:
            current.is_active = False
            current.knowledge_status = Chatbot.KNOWLEDGE_QUEUED
        else:
            # Removing the final source must also remove its old vectors.
            current.knowledge_revision = 0
            current.is_active = True
            current.knowledge_status = Chatbot.KNOWLEDGE_READY
        current.save()
        if not has_knowledge_source:
            ChatbotKnowledgeChunk.objects.filter(chatbot=current).delete()
    chatbot.refresh_from_db()
    if previous_crawl_job_id:
        from apps.social_media_chatbot.tasks import cancel_site_crawl

        try:
            cancel_site_crawl.apply_async(
                args=(previous_crawl_job_id,),
                queue="social_chatbot",
            )
        except Exception:
            logger.exception(
                "Could not schedule cancellation for previous site crawl of chatbot id=%s",
                chatbot.pk,
            )
    return _schedule_knowledge_build(chatbot) if has_knowledge_source else True


@login_required
def chatbot_list(request):
    chatbots = Chatbot.objects.filter(owner=request.user).only(
        "id",
        "name",
        "social_media",
        "is_active",
        "evolution_webhook_configured",
        "system_prompt",
        "brand_name",
        "website_url",
        "knowledge_filename",
        "knowledge_status",
        "knowledge_error",
        "knowledge_revision",
        "created_at",
    ).order_by("-created_at")
    return render(
        request,
        "dashboard/social_media_chatbots.html",
        {
            "chatbots": chatbots,
            "active_count": chatbots.filter(is_active=True).count(),
            "has_pending_knowledge": chatbots.filter(knowledge_status__in=(
                Chatbot.KNOWLEDGE_QUEUED,
                Chatbot.KNOWLEDGE_CRAWLING,
                Chatbot.KNOWLEDGE_INDEXING,
            )).exists(),
            "editing": None,
        },
    )


@login_required
def chatbot_create(request):
    form = ChatbotForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        chatbot = form.save(commit=False)
        chatbot.agent = _management_agent(request.user)
        chatbot.owner = request.user
        has_knowledge_source = bool(chatbot.website_url or chatbot.knowledge_markdown.strip())
        queued = True
        chatbot.is_active = not has_knowledge_source
        chatbot.knowledge_status = (
            Chatbot.KNOWLEDGE_QUEUED if has_knowledge_source else Chatbot.KNOWLEDGE_READY
        )
        chatbot.knowledge_generation = 1 if has_knowledge_source else 0
        chatbot.knowledge_request_id = f"social-new-{uuid.uuid4().hex}"
        if chatbot.social_media == "whatsapp":
            chatbot.evolution_instance_name = f"wa-{request.user.pk}-{uuid.uuid4().hex[:16]}"
            chatbot.platform_api_key = str(uuid.uuid4())
            chatbot.social_webhook_secret = secrets.token_urlsafe(32)
            chatbot.whatsapp_connection_state = "creating"
        chatbot.save()
        if chatbot.social_media == "whatsapp":
            qr_data_url = None
            try:
                chatbot.whatsapp_connection_state, qr_data_url = connect_instance(
                    chatbot,
                    configure_webhook=chatbot.is_active,
                )
                chatbot.evolution_webhook_configured = chatbot.is_active
                chatbot.save(update_fields=[
                    "whatsapp_connection_state",
                    "evolution_webhook_configured",
                    "updated_at",
                ])
            except EvolutionApiError:
                chatbot.whatsapp_connection_state = "error"
                chatbot.evolution_webhook_configured = False
                chatbot.save(update_fields=[
                    "whatsapp_connection_state",
                    "evolution_webhook_configured",
                    "updated_at",
                ])
                messages.warning(request, "بات ذخیره شد، اما اتصال Evolution کامل نشد. از گزینه اتصال مجدد تلاش کن.")
            if has_knowledge_source:
                queued = _schedule_knowledge_build(chatbot)
                if not queued:
                    messages.error(request, "درخواست آماده‌سازی دانش در صف قرار نگرفت؛ بعداً بازسازی را دوباره اجرا کنید.")
            response = render(
                request,
                "dashboard/chatbot_whatsapp_connect.html",
                {
                    "chatbot": chatbot,
                    "qr_data_url": qr_data_url,
                    "knowledge_pending": has_knowledge_source and queued,
                    "knowledge_failed": has_knowledge_source and not queued,
                },
            )
            response["Cache-Control"] = "no-store, private"
            response["Referrer-Policy"] = "no-referrer"
            return response
        if has_knowledge_source:
            if _schedule_knowledge_build(chatbot):
                messages.info(request, "بات در صف آماده‌سازی دانش قرار گرفت و پس از تکمیل فعال می‌شود.")
            else:
                messages.error(request, "درخواست آماده‌سازی دانش در صف قرار نگرفت؛ بعداً بازسازی را دوباره اجرا کنید.")
            return redirect("social_media_chatbots")
        messages.success(request, "بات با موفقیت ساخته و فعال شد.")
        return redirect("social_media_chatbots")
    return render(request, "dashboard/chatbot_form.html", {"form": form, "is_create": True})


@login_required
def chatbot_edit(request, chatbot_id):
    chatbot = get_object_or_404(Chatbot, pk=chatbot_id, owner=request.user)
    form = ChatbotForm(request.POST or None, request.FILES or None, instance=chatbot)
    if request.method == "POST" and form.is_valid():
        previous_website = chatbot.website_url
        uploaded_file = bool(form.cleaned_data.get("knowledge_file"))
        chatbot = form.save(commit=False)
        rebuild_knowledge = previous_website != chatbot.website_url or uploaded_file
        queued = True
        if rebuild_knowledge:
            queued = _queue_knowledge_build(chatbot)
        else:
            chatbot.save()
        webhook_ok = _sync_whatsapp_webhook(
            chatbot,
            enabled=chatbot.is_active and chatbot.knowledge_status == Chatbot.KNOWLEDGE_READY,
        )
        if rebuild_knowledge:
            if queued:
                messages.info(request, "بات تا پایان بازسازی دانش غیرفعال می‌ماند و سپس دوباره فعال می‌شود.")
            else:
                messages.error(request, "درخواست بازسازی در صف قرار نگرفت؛ بعداً دوباره تلاش کنید.")
            return redirect("social_media_chatbots")
        if webhook_ok:
            messages.success(request, "تنظیمات بات ذخیره شد.")
        else:
            messages.warning(request, "تنظیمات ذخیره شد، اما webhook در Evolution API هماهنگ نشد.")
        return redirect("social_media_chatbots")
    return render(
        request,
        "dashboard/chatbot_form.html",
        {"form": form, "is_create": False, "chatbot": chatbot},
    )


@login_required
@require_POST
def chatbot_toggle(request, chatbot_id):
    chatbot = get_object_or_404(Chatbot, pk=chatbot_id, owner=request.user)
    if not chatbot.is_active and chatbot.knowledge_status != Chatbot.KNOWLEDGE_READY:
        messages.warning(request, "بات تا آماده‌شدن پایگاه دانش قابل فعال‌سازی نیست.")
        return redirect("social_media_chatbots")
    if not chatbot.is_active and chatbot.website_url and chatbot.knowledge_revision == 0:
        messages.warning(request, "ابتدا اطلاعات سایت را با گزینهٔ بازسازی دانش دریافت کنید.")
        return redirect("social_media_chatbots")
    chatbot.is_active = not chatbot.is_active
    chatbot.save(update_fields=["is_active", "updated_at"])
    webhook_ok = _sync_whatsapp_webhook(chatbot, enabled=chatbot.is_active)
    status_text = "فعال" if chatbot.is_active else "غیرفعال"
    if webhook_ok:
        messages.success(request, f"بات {status_text} شد.")
    else:
        messages.warning(request, f"بات {status_text} شد، اما webhook در Evolution API هماهنگ نشد.")
    return redirect("social_media_chatbots")


@login_required
@require_POST
def chatbot_refresh_knowledge(request, chatbot_id):
    chatbot = get_object_or_404(Chatbot, pk=chatbot_id, owner=request.user)
    if not chatbot.website_url and not chatbot.knowledge_markdown.strip():
        messages.warning(request, "برای این بات سایت یا فایل دانشی ثبت نشده است.")
        return redirect("social_media_chatbots")
    chatbot.is_active = False
    chatbot.save(update_fields=["is_active", "updated_at"])
    webhook_ok = _sync_whatsapp_webhook(chatbot, enabled=False)
    queued = _queue_knowledge_build(chatbot)
    if webhook_ok and queued:
        messages.info(request, "بات غیرفعال شد و درخواست بازسازی پایگاه دانش در صف قرار گرفت.")
    elif not queued:
        messages.error(request, "درخواست بازسازی دانش در صف قرار نگرفت؛ بعداً دوباره تلاش کنید.")
    else:
        messages.warning(request, "بازسازی پایگاه دانش در صف است؛ غیرفعال‌سازی webhook در Evolution کامل نشد.")
    return redirect("social_media_chatbots")


@login_required
@require_POST
def chatbot_delete(request, chatbot_id):
    chatbot = get_object_or_404(Chatbot, pk=chatbot_id, owner=request.user)
    if chatbot.social_media == "whatsapp":
        try:
            delete_instance(chatbot)
        except EvolutionApiError:
            messages.error(request, "بات حذف نشد؛ حذف Instance از Evolution API ناموفق بود.")
            return redirect("social_media_chatbots")
    chatbot.delete()
    messages.success(request, "بات حذف شد.")
    return redirect("social_media_chatbots")


@login_required
@require_http_methods(["GET", "POST"])
def chatbot_whatsapp_connect(request, chatbot_id):
    chatbot = get_object_or_404(
        Chatbot,
        pk=chatbot_id,
        owner=request.user,
        social_media="whatsapp",
    )
    qr_data_url = None
    try:
        if request.method == "POST":
            enable_webhook = (
                chatbot.is_active
                and chatbot.knowledge_status == Chatbot.KNOWLEDGE_READY
            )
            chatbot.whatsapp_connection_state, qr_data_url = connect_instance(
                chatbot,
                configure_webhook=enable_webhook,
            )
            chatbot.evolution_webhook_configured = enable_webhook
        else:
            chatbot.whatsapp_connection_state = connection_state(chatbot)
        chatbot.save(update_fields=[
            "whatsapp_connection_state",
            "evolution_webhook_configured",
            "updated_at",
        ])
    except EvolutionApiError:
        chatbot.whatsapp_connection_state = "error"
        chatbot.evolution_webhook_configured = False
        chatbot.save(update_fields=[
            "whatsapp_connection_state",
            "evolution_webhook_configured",
            "updated_at",
        ])
        messages.warning(request, "وضعیت یا QR از Evolution API دریافت نشد؛ تنظیمات اتصال سرور را بررسی کن.")
    response = render(
        request,
        "dashboard/chatbot_whatsapp_connect.html",
        {
            "chatbot": chatbot,
            "qr_data_url": qr_data_url,
            "knowledge_pending": chatbot.knowledge_status in {
                Chatbot.KNOWLEDGE_QUEUED,
                Chatbot.KNOWLEDGE_CRAWLING,
                Chatbot.KNOWLEDGE_INDEXING,
            },
            "knowledge_failed": chatbot.knowledge_status == Chatbot.KNOWLEDGE_FAILED,
        },
    )
    response["Cache-Control"] = "no-store, private"
    response["Referrer-Policy"] = "no-referrer"
    return response
