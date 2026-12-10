from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.article_agent.models import Article, ArticleJob, ArticleSection, JobStatus


class ArticleJobEndpointTests(TestCase):
    def setUp(self) -> None:
        self.user = get_user_model().objects.create_user(username="owner", password="pass")
        self.other_user = get_user_model().objects.create_user(username="other", password="pass")
        self.client.force_login(self.user)

    @patch("apps.article_agent.presentation.web.views.generate_article_task.apply_async")
    def test_create_job_normalizes_keywords_and_returns_immediately(self, apply_async) -> None:
        response = self.client.post(
            reverse("article_job_create"),
            {"title": "AI in medicine", "word_count": 1200, "headings": ["Introduction", "Use cases"], "keywords": " AI - medicine - ai - "},
        )

        self.assertEqual(response.status_code, 201)
        job = ArticleJob.objects.get()
        self.assertEqual(job.article.keywords, ["AI", "medicine"])
        self.assertEqual(job.status, JobStatus.QUEUED)
        apply_async.assert_called_once_with(args=[job.pk], task_id=job.celery_task_id, queue="article_generation")
        self.assertTrue(job.celery_task_id)

    @patch("apps.article_agent.presentation.web.views.generate_article_task.apply_async")
    def test_create_job_persists_normalized_optional_brand_name(self, apply_async) -> None:
        response = self.client.post(
            reverse("article_job_create"),
            {"title": "Brand", "brand_name": "  انرژی   نو  ", "word_count": 1200,
             "headings": ["Introduction"], "keywords": "energy"},
        )
        self.assertEqual(response.status_code, 201)
        job = ArticleJob.objects.get()
        self.assertEqual(job.article.brand_name, "انرژی نو")
        self.assertEqual(job.request_payload["brand_name"], "انرژی نو")

    @patch("apps.article_agent.presentation.web.views.generate_article_task.apply_async")
    def test_create_job_ignores_removed_search_intent_and_editorial_context(self, apply_async) -> None:
        response = self.client.post(
            reverse("article_job_create"),
            {
                "title": "راهنمای خرید",
                "word_count": 1200,
                "headings": ["مقدمه"],
                "keywords": "راهنمای خرید",
                "audience": "مدیران خرید",
                "seo_intent": "commercial",
                "editorial_context": "فقط از داده‌های تأییدشده استفاده کن.",
            },
        )

        self.assertEqual(response.status_code, 201)
        job = ArticleJob.objects.get()
        self.assertEqual(job.request_payload["audience"], "مدیران خرید")
        self.assertNotIn("seo_intent", job.request_payload)
        self.assertNotIn("editorial_context", job.request_payload)

    @patch("apps.article_agent.presentation.web.views.generate_article_task.apply_async")
    def test_blank_audience_defaults_to_general_readers(self, apply_async) -> None:
        response = self.client.post(
            reverse("article_job_create"),
            {
                "title": "راهنما",
                "word_count": 1200,
                "headings": ["مقدمه"],
                "keywords": "",
                "audience": "",
            },
        )

        self.assertEqual(response.status_code, 201)
        job = ArticleJob.objects.get()
        self.assertEqual(job.request_payload["audience"], "general readers")
        apply_async.assert_called_once()

    @patch("apps.article_agent.presentation.web.views.generate_article_task.apply_async")
    def test_create_job_rejects_overlong_brand_name(self, apply_async) -> None:
        response = self.client.post(
            reverse("article_job_create"),
            {"title": "Brand", "brand_name": "x" * 161, "word_count": 1200,
             "headings": ["Introduction"], "keywords": ""},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Brand name", response.json()["error"])
        apply_async.assert_not_called()

    def test_other_user_cannot_read_or_download_job(self) -> None:
        article = Article.objects.create(owner=self.user, title="Private", word_count=1000, headings=["One"], keywords=[])
        job = ArticleJob.objects.create(article=article)
        self.client.force_login(self.other_user)

        self.assertEqual(self.client.get(reverse("article_job_status", args=[job.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("article_job_download", args=[job.pk])).status_code, 404)

    def test_queued_job_can_be_cancelled(self) -> None:
        article = Article.objects.create(owner=self.user, title="Cancel", word_count=1000, headings=["One"], keywords=[])
        job = ArticleJob.objects.create(article=article)

        response = self.client.post(reverse("article_job_cancel", args=[job.pk]))

        self.assertEqual(response.status_code, 200)
        job.refresh_from_db()
        self.assertEqual(job.status, JobStatus.CANCELLED)
        self.assertIsNotNone(job.completed_at)

    def test_article_dashboard_has_accessible_modal_live_progress_and_empty_state(self) -> None:
        response = self.client.get(reverse("article_agent"))
        self.assertContains(response, 'id="article-modal"')
        self.assertContains(response, 'aria-live="polite"')
        self.assertContains(response, 'name="headings_text"')
        self.assertContains(response, 'setInterval(poll,3000)')
        self.assertContains(response, 'name="brand_name"')
        self.assertContains(response, 'max="10000"')
        self.assertNotContains(response, 'name="seo_intent"')
        self.assertNotContains(response, 'name="editorial_context"')
        self.assertContains(response, "لینک‌های داخلی پیشنهادی")
        self.assertContains(response, "image_suggestions")

    def test_job_status_exposes_brand_metadata_and_specialist_review_summary(self) -> None:
        article = Article.objects.create(owner=self.user, title="Status", word_count=1000, headings=["One"], keywords=[], brand_name="Brand")
        job = ArticleJob.objects.create(
            article=article,
            result_payload={"article": {"seo_metadata": {
                "meta_title": "Title", "meta_description": "Description",
                "slug": "solar-guide", "primary_keyword": "solar",
                "internal_links": [{"title": "Solar", "url": "https://tejrun.com/solar/"}],
            }, "specialist_reviews": [{"role": "seo"}], "content_warnings": ["unsupported_operational_claim: sanitized"]}},
            request_payload={"audience": "Readers"},
        )
        response = self.client.get(reverse("article_job_status", args=[job.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["brand_name"], "Brand")
        self.assertEqual(response.json()["seo_metadata"]["meta_title"], "Title")
        self.assertEqual(response.json()["seo_metadata"]["slug"], "solar-guide")
        self.assertEqual(response.json()["seo_metadata"]["primary_keyword"], "solar")
        self.assertEqual(len(response.json()["seo_metadata"]["internal_links"]), 1)
        self.assertEqual(response.json()["specialist_reviews"], [{"role": "seo"}])
        self.assertEqual(response.json()["content_warnings"], ["unsupported_operational_claim: sanitized"])
        self.assertEqual(response.json()["audience"], "Readers")
        self.assertNotIn("seo_intent", response.json())

    def test_quality_gate_failure_status_exposes_failed_sections_and_actionable_fixes(self) -> None:
        article = Article.objects.create(
            owner=self.user, title="Status", word_count=1000,
            headings=["مقدمه", "بخش فنی"], keywords=[],
        )
        job = ArticleJob.objects.create(
            article=article,
            status=JobStatus.FAILED,
            error_code="quality_gate_failed",
            error_message="PipelineQualityError: article_quality_gate_failed:section_reviews_passed",
            execution_version=2,
        )
        ArticleSection.objects.create(
            article=article,
            position=1,
            heading="بخش فنی",
            execution_version=2,
            review_payload={
                "passed": False,
                "required_fixes": ["ادعای بدون منبع را حذف کنید."],
            },
        )

        response = self.client.get(reverse("article_job_status", args=[job.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["error_code"], "quality_gate_failed")
        self.assertEqual(response.json()["failed_sections"], [{
            "position": 1,
            "heading": "بخش فنی",
            "required_fixes": ["ادعای بدون منبع را حذف کنید."],
        }])
        self.assertIn("کنترل کیفیت", response.json()["failure_summary"])

    @patch("apps.article_agent.presentation.web.views.generate_article_task.apply_async")
    def test_failed_job_can_be_retried_but_completed_job_cannot(self, apply_async) -> None:
        article = Article.objects.create(owner=self.user, title="Retry", word_count=1000, headings=["One"], keywords=[])
        job = ArticleJob.objects.create(article=article, status=JobStatus.FAILED)
        job.checkpoint_payload = {"old": "draft"}
        job.result_payload = {"old": "result"}
        job.save(update_fields=["checkpoint_payload", "result_payload"])

        self.assertEqual(self.client.post(reverse("article_job_retry", args=[job.pk])).status_code, 200)
        job.refresh_from_db()
        self.assertEqual(job.checkpoint_payload, {})
        self.assertEqual(job.result_payload, {})
        job.status = JobStatus.COMPLETED
        job.save()
        self.assertEqual(self.client.post(reverse("article_job_retry", args=[job.pk])).status_code, 409)

    @patch("apps.article_agent.presentation.web.views.generate_article_task.apply_async")
    def test_retry_increments_execution_version_but_task_still_receives_only_job_id(self, apply_async) -> None:
        article = Article.objects.create(owner=self.user, title="Retry safely", word_count=1000, headings=["One"], keywords=[])
        job = ArticleJob.objects.create(article=article, status=JobStatus.FAILED, execution_version=4)
        response = self.client.post(reverse("article_job_retry", args=[job.pk]))
        self.assertEqual(response.status_code, 200)
        job.refresh_from_db()
        self.assertEqual(job.execution_version, 5)
        apply_async.assert_called_once_with(args=[job.pk], task_id=job.celery_task_id, queue="article_generation")
        self.assertTrue(job.celery_task_id)

    @patch("apps.article_agent.presentation.web.views.generate_article_task.apply_async")
    def test_quality_failed_retry_keeps_the_complete_checkpoint_for_targeted_repair(self, apply_async) -> None:
        article = Article.objects.create(
            owner=self.user, title="Quality retry", word_count=2000,
            headings=["مقدمه", "بخش فنی"], keywords=["پنل خورشیدی"],
        )
        checkpoint = {
            "request_fingerprint": "request-fingerprint",
            "draft_model": "test-model",
            "final_article": {"title": "Quality retry", "sections": []},
        }
        job = ArticleJob.objects.create(
            article=article,
            status=JobStatus.FAILED,
            error_code="quality_gate_failed",
            checkpoint_payload=checkpoint,
            execution_version=3,
        )

        response = self.client.post(reverse("article_job_retry", args=[job.pk]))

        self.assertEqual(response.status_code, 200)
        job.refresh_from_db()
        self.assertEqual(job.status, JobStatus.QUEUED)
        self.assertEqual(job.execution_version, 4)
        self.assertEqual(job.checkpoint_payload, checkpoint)
        apply_async.assert_called_once_with(args=[job.pk], task_id=job.celery_task_id, queue="article_generation")

    @patch("apps.article_agent.presentation.web.views.generate_article_task.apply_async")
    def test_retry_with_a_complete_article_checkpoint_keeps_it_after_non_quality_error(self, apply_async) -> None:
        article = Article.objects.create(
            owner=self.user, title="Checkpoint retry", word_count=2000,
            headings=["مقدمه", "بخش فنی"], keywords=["نمونه"],
        )
        checkpoint = {
            "request_fingerprint": "request-fingerprint",
            "draft_model": "test-model",
            "final_article": {"title": "Checkpoint retry", "sections": [{"heading": "مقدمه"}]},
        }
        job = ArticleJob.objects.create(
            article=article,
            status=JobStatus.FAILED,
            error_code="generation_error",
            checkpoint_payload=checkpoint,
        )

        response = self.client.post(reverse("article_job_retry", args=[job.pk]))

        self.assertEqual(response.status_code, 200)
        job.refresh_from_db()
        self.assertEqual(job.status, JobStatus.QUEUED)
        self.assertEqual(job.checkpoint_payload, checkpoint)
        apply_async.assert_called_once_with(args=[job.pk], task_id=job.celery_task_id, queue="article_generation")
