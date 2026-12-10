"""Django persistence adapter around full-article authoring and self-review."""

import asyncio

from asgiref.sync import sync_to_async
from django.core.files.base import ContentFile
from django.db import connections, transaction
from django.utils import timezone

from apps.article_agent.application.article_pipeline import PipelineCancelled, PipelineQualityError
from apps.article_agent.application.full_article_pipeline import (
    FullArticlePipeline, QualityGate, section_markdown,
)
from apps.article_agent.domain import ArticleRequest
from apps.article_agent.domain.serialization import quality_report_to_dict
from apps.article_agent.infrastructure.ai.groq_client import GroqClient
from apps.article_agent.infrastructure.document.docx_generator import DocxGenerator
from apps.article_agent.models import ArticleJob, ArticleSection, JobStatus


class ArticleJobExecutionService:
    """The sole controlled sync/async boundary used by the Celery task."""

    def execute(self, job_id: int, *, task_id: str | None = None) -> None:
        asyncio.run(self._execute(job_id, task_id))

    async def _execute(self, job_id: int, expected_task_id: str | None) -> None:
        job = await sync_to_async(ArticleJob.objects.select_related("article").get)(pk=job_id)
        execution_version = job.execution_version
        if not await self._claim_execution(job_id, execution_version, expected_task_id):
            return
        job = await sync_to_async(ArticleJob.objects.select_related("article").get)(pk=job_id)
        article = job.article
        request_payload = job.request_payload if isinstance(job.request_payload, dict) else {}
        request = ArticleRequest(
            title=article.title, word_count=article.word_count, headings=article.headings,
            keywords=article.keywords, language=article.language, brand_name=article.brand_name,
            audience=request_payload.get("audience", "general readers"),
        )
        llm = GroqClient()
        try:
            pipeline = FullArticlePipeline(
                llm=llm, renderer=DocxGenerator(), quality_gate=QualityGate(),
                update_stage=lambda status, progress, stage, section: self._update_stage(job_id, execution_version, status, progress, stage, section),
                persist_checkpoint=lambda checkpoint: self._persist_checkpoint(job_id, execution_version, checkpoint),
                cancelled=lambda: self._cancel_requested(job_id, execution_version),
            )
            result = await pipeline.run(request, job.checkpoint_payload)
            if await self._cancel_requested(job_id, execution_version):
                await self._mark_cancelled(job_id, execution_version)
                return
            await self._persist_result(
                job_id, execution_version, article.pk, result.article, result.document,
                quality_report_to_dict(result.quality_report),
            )
        except PipelineCancelled:
            await self._mark_cancelled(job_id, execution_version)
        except PipelineQualityError:
            raise
        finally:
            await llm.close()
            # The Celery event-loop bridge uses a dedicated sync thread for ORM
            # calls. Close that thread's connection before the worker/task ends.
            await sync_to_async(connections.close_all, thread_sensitive=True)()

    @staticmethod
    async def _claim_execution(job_id: int, execution_version: int, expected_task_id: str | None) -> bool:
        def claim() -> bool:
            with transaction.atomic():
                job = ArticleJob.objects.select_for_update().get(pk=job_id)
                if job.execution_version != execution_version:
                    return False
                if expected_task_id and job.celery_task_id != expected_task_id:
                    return False
                if job.status == JobStatus.CANCEL_REQUESTED:
                    job.status, job.current_stage = JobStatus.CANCELLED, "Cancelled"
                    job.completed_at = timezone.now()
                    job.save(update_fields=["status", "current_stage", "completed_at", "updated_at"])
                    return False
                if job.status != JobStatus.QUEUED:
                    return False
                job.status, job.current_stage, job.started_at = JobStatus.PLANNING, "Planning article", timezone.now()
                job.save(update_fields=["status", "current_stage", "started_at", "updated_at"])
                return True
        return await sync_to_async(claim, thread_sensitive=True)()

    @staticmethod
    async def _update_stage(job_id: int, execution_version: int, status: str, progress: int, stage: str, section: int) -> None:
        def update() -> None:
            with transaction.atomic():
                job = ArticleJob.objects.select_for_update().filter(pk=job_id, execution_version=execution_version).first()
                if not job or job.status == JobStatus.CANCEL_REQUESTED:
                    return
                if not JobStatus.can_transition(job.status, status):
                    raise RuntimeError(f"illegal_job_transition:{job.status}:{status}")
                job.status = status
                job.progress = max(job.progress, min(progress, 100))
                job.current_stage, job.current_section = stage, section
                job.save(update_fields=["status", "progress", "current_stage", "current_section", "updated_at"])
        await sync_to_async(update, thread_sensitive=True)()

    @staticmethod
    async def _persist_checkpoint(job_id: int, execution_version: int, checkpoint: dict) -> None:
        await sync_to_async(ArticleJob.objects.filter(pk=job_id, execution_version=execution_version).update)(
            checkpoint_payload=checkpoint, updated_at=timezone.now()
        )

    @staticmethod
    async def _cancel_requested(job_id: int, execution_version: int) -> bool:
        job = await sync_to_async(ArticleJob.objects.only("status", "execution_version").get)(pk=job_id)
        return job.execution_version != execution_version or job.status == JobStatus.CANCEL_REQUESTED

    @staticmethod
    async def _mark_cancelled(job_id: int, execution_version: int) -> None:
        await sync_to_async(ArticleJob.objects.filter(pk=job_id, execution_version=execution_version).update)(
            status=JobStatus.CANCELLED, current_stage="Cancelled",
            completed_at=timezone.now(), updated_at=timezone.now()
        )

    @staticmethod
    async def _persist_result(
        job_id: int, execution_version: int, article_id: int, article: dict,
        document: bytes, report: dict,
    ) -> None:
        def save() -> None:
            with transaction.atomic():
                job = ArticleJob.objects.select_for_update().get(pk=job_id)
                if job.execution_version != execution_version or job.status == JobStatus.CANCEL_REQUESTED:
                    return
                ArticleSection.objects.filter(article_id=article_id).delete()
                review = {
                    "passed": bool(report.get("passed", True)),
                    "review_scope": "full_article_self_review",
                    "quality_warnings": report.get("warnings", []),
                }
                ArticleSection.objects.bulk_create([
                    ArticleSection(
                        article_id=article_id,
                        position=position,
                        heading=section["heading"],
                        content=section_markdown(section),
                        review_payload=review,
                        execution_version=execution_version,
                    )
                    for position, section in enumerate(article["sections"])
                ])
                job.result_payload = {"article": article, "quality_report": report}
                job.checkpoint_payload = {}
                job.total_sections = len(article["sections"])
                job.output_file.save(f"article-{job.article_id}.docx", ContentFile(document), save=False)
                job.status, job.progress, job.current_stage, job.completed_at = JobStatus.COMPLETED, 100, "Completed", timezone.now()
                job.save(update_fields=["result_payload", "checkpoint_payload", "total_sections", "output_file", "status", "progress", "current_stage", "completed_at", "updated_at"])
        await sync_to_async(save, thread_sensitive=True)()
