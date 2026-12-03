from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.db import transaction
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from uuid import uuid4

from apps.article_agent.models import Article, ArticleJob, ArticleSection, JobStatus
from apps.article_agent.tasks import generate_article_task


def _keywords(raw):
    result, seen = [], set()
    for value in raw.split("-"):
        value = " ".join(value.split())
        if value and value.casefold() not in seen:
            seen.add(value.casefold()); result.append(value)
    return result


def _owned(request, job_id):
    return get_object_or_404(ArticleJob.objects.select_related("article"), pk=job_id, article__owner=request.user)


def _enqueue_article_job(job_id: int, execution_version: int) -> str:
    """Persist Celery's identity before publishing its one-argument task.

    A worker only receives ``job_id``. Its Celery request ID is compared with
    this stored identity before work begins, which rejects stale retries
    without expanding the broker contract.
    """
    task_id = str(uuid4())
    updated = ArticleJob.objects.filter(pk=job_id, execution_version=execution_version).update(celery_task_id=task_id)
    if updated != 1:
        raise RuntimeError("Unable to enqueue the current article job execution.")
    generate_article_task.apply_async(args=[job_id], task_id=task_id, queue="article_generation")
    return task_id


@login_required
def create_article_view(request):
    return render(request, "article_agent/create_article.html", {"jobs": ArticleJob.objects.select_related("article").filter(article__owner=request.user)})


@require_POST
@login_required
def create_article_job(request):
    title = request.POST.get("title", "").strip()
    brand_name = " ".join(request.POST.get("brand_name", "").split())
    audience = " ".join(request.POST.get("audience", "").split()) or "general readers"
    seo_intent = request.POST.get("seo_intent", "informational").strip()
    editorial_context = request.POST.get("editorial_context", "").strip()
    headings = [" ".join(value.split()) for value in request.POST.getlist("headings") if value.strip()]
    keywords = _keywords(request.POST.get("keywords", ""))
    try: word_count = int(request.POST.get("word_count", ""))
    except ValueError: return JsonResponse({"success": False, "error": "Word count must be a number."}, status=400)
    if not title or len(title) > 255 or not headings or len(headings) > settings.ARTICLE_AGENT_MAX_HEADINGS or any(len(heading) > settings.ARTICLE_AGENT_MAX_HEADING_LENGTH for heading in headings) or len({heading.casefold() for heading in headings}) != len(headings) or not 100 <= word_count <= settings.ARTICLE_AGENT_MAX_WORD_COUNT:
        return JsonResponse({"success": False, "error": "Provide valid article details."}, status=400)
    if len(brand_name) > 160:
        return JsonResponse({"success": False, "error": "Brand name must be 160 characters or fewer."}, status=400)
    if not audience or len(audience) > 240:
        return JsonResponse({"success": False, "error": "Audience must be 240 characters or fewer."}, status=400)
    if seo_intent not in {"informational", "commercial", "transactional", "navigational"}:
        return JsonResponse({"success": False, "error": "Choose a valid search intent."}, status=400)
    if len(editorial_context) > 6000:
        return JsonResponse({"success": False, "error": "Editorial context must be 6000 characters or fewer."}, status=400)
    if len(keywords) > settings.ARTICLE_AGENT_MAX_KEYWORDS or any(len(item) > settings.ARTICLE_AGENT_MAX_KEYWORD_LENGTH for item in keywords):
        return JsonResponse({"success": False, "error": "Too many or overly long keywords."}, status=400)
    article = Article.objects.create(owner=request.user, title=title, word_count=word_count, headings=headings, keywords=keywords, brand_name=brand_name)
    job = ArticleJob.objects.create(
        article=article,
        total_sections=len(headings),
        request_payload={
            "title": title,
            "brand_name": brand_name,
            "word_count": word_count,
            "headings": headings,
            "keywords": keywords,
            "audience": audience,
            "seo_intent": seo_intent,
            "editorial_context": editorial_context,
        },
    )
    _enqueue_article_job(job.pk, job.execution_version)
    return JsonResponse({"success": True, "job_id": job.pk, "status": job.status}, status=201)


@require_GET
@login_required
def job_status(request, job_id):
    job = _owned(request, job_id)
    article_result = job.result_payload.get("article", {}) if isinstance(job.result_payload, dict) else {}
    result_payload = job.result_payload if isinstance(job.result_payload, dict) else {}
    request_payload = job.request_payload if isinstance(job.request_payload, dict) else {}
    is_quality_failure = (
        job.status == JobStatus.FAILED
        and (
            job.error_code == "quality_gate_failed"
            or "article_quality_gate_failed:" in job.error_message
        )
    )
    failed_sections = []
    if is_quality_failure:
        for section in ArticleSection.objects.filter(
            article_id=job.article_id, execution_version=job.execution_version
        ).order_by("position"):
            review = section.review_payload if isinstance(section.review_payload, dict) else {}
            if review.get("passed") is not False:
                continue
            fixes = review.get("required_fixes", [])
            failed_sections.append({
                "position": section.position,
                "heading": section.heading,
                "required_fixes": [
                    str(fix)[:400] for fix in fixes[:5] if isinstance(fix, str)
                ] if isinstance(fixes, list) else [],
            })
    if is_quality_failure:
        failure_summary = "مقاله از کنترل کیفیت نهایی عبور نکرد. موارد هر بخش را بررسی کنید و سپس تلاش مجدد را بزنید."
    elif job.error_code == "provider_error":
        failure_summary = "سرویس تولید متن پاسخ نداد یا موقتاً در دسترس نبود. می‌توانید دوباره تلاش کنید."
    elif job.error_code == "soft_time_limit_exhausted":
        failure_summary = "تولید مقاله از محدودیت زمان اجرا عبور کرد و پس از چند تلاش متوقف شد. می‌توانید دوباره تلاش کنید."
    elif job.status == JobStatus.FAILED:
        failure_summary = "تولید مقاله متوقف شد. می‌توانید دوباره تلاش کنید؛ خطای فنی برای بررسی ثبت شده است."
    else:
        failure_summary = ""
    return JsonResponse({
        "id": job.pk,
        "title": job.article.title,
        "brand_name": job.article.brand_name,
        "keywords": job.article.keywords,
        "word_count": job.article.word_count,
        "audience": request_payload.get("audience", "general readers"),
        "seo_intent": request_payload.get("seo_intent", "informational"),
        "seo_metadata": article_result.get("seo_metadata", {}),
        "editorial_review": article_result.get("editorial_review", {}),
        "quality_report": result_payload.get("quality_report", {}),
        "specialist_reviews": article_result.get("specialist_reviews", []),
        "content_warnings": article_result.get("content_warnings", []),
        "headings": job.article.headings,
        "status": job.status,
        "progress": job.progress,
        "current_stage": job.current_stage,
        "current_section": job.current_section,
        "total_sections": job.total_sections,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "failure_summary": failure_summary,
        "failed_sections": failed_sections,
        "created_at": job.created_at.isoformat(),
        "updated_at": job.updated_at.isoformat(),
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "download_available": job.status == JobStatus.COMPLETED and bool(job.output_file),
    })


@require_POST
@login_required
def cancel_job(request, job_id):
    job = _owned(request, job_id)
    if job.status == JobStatus.QUEUED:
        job.status, job.current_stage, job.completed_at = JobStatus.CANCELLED, "Cancelled", timezone.now()
    elif job.status in JobStatus.active(): job.status, job.current_stage = JobStatus.CANCEL_REQUESTED, "Cancellation requested"
    else: return JsonResponse({"success": False, "error": "This job cannot be cancelled."}, status=409)
    job.save(update_fields=["status", "current_stage", "completed_at", "updated_at"]); return JsonResponse({"success": True, "status": job.status})


@require_POST
@login_required
def retry_job(request, job_id):
    with transaction.atomic():
        job = _owned(request, job_id)
        job = ArticleJob.objects.select_for_update().get(pk=job.pk)
        if job.status not in {JobStatus.FAILED, JobStatus.CANCELLED}:
            return JsonResponse({"success": False, "error": "This job cannot be retried."}, status=409)
        job.status, job.progress, job.current_stage, job.error_message, job.error_code = JobStatus.QUEUED, 0, "Queued", "", ""
        job.execution_version += 1
        job.completed_at = None
        job.save(update_fields=["status", "progress", "current_stage", "error_message", "error_code", "execution_version", "completed_at", "updated_at"])
        execution_version = job.execution_version
    _enqueue_article_job(job.pk, execution_version)
    return JsonResponse({"success": True, "status": JobStatus.QUEUED})


@require_GET
@login_required
def download_job(request, job_id):
    job = _owned(request, job_id)
    if job.status != JobStatus.COMPLETED or not job.output_file: raise Http404("Output is not available.")
    return FileResponse(job.output_file.open("rb"), as_attachment=True, filename=f"article-{job.article_id}.docx")
