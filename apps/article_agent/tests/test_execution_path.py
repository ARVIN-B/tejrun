import tempfile
from io import BytesIO
from unittest.mock import ANY, AsyncMock, patch

from billiard.exceptions import SoftTimeLimitExceeded
from celery.exceptions import Retry
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, override_settings

from apps.article_agent.application.article_pipeline import PipelineQualityError, PipelineResult
from apps.article_agent.application.job_execution import ArticleJobExecutionService
from apps.article_agent.domain import QualityReport
from apps.article_agent.models import Article, ArticleJob, JobStatus
from apps.article_agent.tasks import _is_rate_limited, _is_transient_provider_error, _retry_delay, generate_article_task
from apps.article_agent.infrastructure.ai.groq_client import ProviderEmptyResponseError, ProviderRateLimitError
from apps.article_agent.infrastructure.rate_limit import RateLimitExceeded


class ExecutionPathTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self) -> None:
        user = get_user_model().objects.create_user(username="pipeline-owner", password="pass")
        article = Article.objects.create(owner=user, title="Pipeline title", word_count=100, headings=["Heading"], keywords=[])
        self.job = ArticleJob.objects.create(article=article)

    @override_settings(MEDIA_ROOT=tempfile.gettempdir())
    @patch("apps.article_agent.application.job_execution.GroqClient")
    @patch("apps.article_agent.application.job_execution.FullArticlePipeline")
    def test_execution_service_uses_full_article_pipeline_and_marks_job_completed(self, pipeline_class, client_class) -> None:
        client_class.return_value.close = AsyncMock()
        pipeline = pipeline_class.return_value
        pipeline.run = AsyncMock(return_value=PipelineResult(
            article={"title": "Pipeline title", "sections": [{"heading": "Heading", "content": "content", "subheadings": []}]},
            document=b"docx", quality_report=QualityReport(True, 100, 100, 0.25),
        ))

        ArticleJobExecutionService().execute(self.job.pk)

        self.job.refresh_from_db()
        pipeline.run.assert_awaited_once()
        self.assertIsNotNone(pipeline_class.call_args.kwargs["quality_gate"])
        self.assertIsNotNone(pipeline_class.call_args.kwargs["renderer"])
        self.assertEqual(self.job.status, JobStatus.COMPLETED)
        self.assertTrue(self.job.output_file.name)
        section = self.job.article.sections.get(position=0)
        self.assertEqual(section.heading, "Heading")
        self.assertTrue(section.review_payload["passed"])

    @patch("apps.article_agent.tasks.ArticleJobExecutionService.execute")
    def test_celery_task_invokes_execution_service_with_job_id_only(self, execute) -> None:
        generate_article_task.apply(args=(self.job.pk,)).get()
        execute.assert_called_once_with(self.job.pk, task_id=ANY)

    def test_task_contract_has_exactly_one_broker_argument(self) -> None:
        import inspect
        parameters = list(inspect.signature(generate_article_task.run).parameters)
        # ``run`` is already bound by Celery, so ``self`` is not exposed to
        # callers. The broker contract is exactly one positional argument.
        self.assertEqual(parameters, ["job_id"])

    @override_settings(ARTICLE_AGENT_MAX_RETRIES=1)
    @patch("apps.article_agent.tasks.generate_article_task.retry", side_effect=Retry())
    @patch("apps.article_agent.tasks.ArticleJobExecutionService.execute", side_effect=TimeoutError("timeout"))
    def test_provider_retry_reuses_the_one_job_id_task_contract(self, execute, retry) -> None:
        self.job.celery_task_id = "retry-contract-task"
        self.job.save(update_fields=["celery_task_id"])
        generate_article_task.apply(args=(self.job.pk,), task_id="retry-contract-task")
        execute.assert_called_once_with(self.job.pk, task_id="retry-contract-task")
        self.assertEqual(retry.call_args.args, ())
        self.assertIn("countdown", retry.call_args.kwargs)

    @override_settings(
        ARTICLE_AGENT_SOFT_TIME_LIMIT_MAX_RETRIES=2,
        ARTICLE_AGENT_SOFT_TIME_LIMIT_RETRY_DELAY_SECONDS=17,
    )
    @patch("apps.article_agent.tasks.generate_article_task.retry", side_effect=Retry())
    @patch(
        "apps.article_agent.tasks.ArticleJobExecutionService.execute",
        side_effect=SoftTimeLimitExceeded(),
    )
    def test_soft_time_limit_requeues_job_for_checkpoint_resume(self, execute, retry) -> None:
        self.job.celery_task_id = "soft-timeout-task"
        self.job.save(update_fields=["celery_task_id"])

        generate_article_task.apply(args=(self.job.pk,), task_id="soft-timeout-task")

        execute.assert_called_once_with(self.job.pk, task_id="soft-timeout-task")
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, JobStatus.QUEUED)
        self.assertEqual(
            self.job.current_stage,
            "Time limit reached; resuming from checkpoint",
        )
        self.assertEqual(self.job.retry_count, 1)
        self.assertEqual(retry.call_args.args, ())
        self.assertEqual(retry.call_args.kwargs["countdown"], 17)
        self.assertEqual(retry.call_args.kwargs["max_retries"], 2)

    @override_settings(ARTICLE_AGENT_SOFT_TIME_LIMIT_MAX_RETRIES=2)
    @patch(
        "apps.article_agent.tasks.ArticleJobExecutionService.execute",
        side_effect=SoftTimeLimitExceeded(),
    )
    def test_exhausted_soft_time_limit_retries_record_an_actionable_failure(self, execute) -> None:
        self.job.celery_task_id = "soft-timeout-exhausted-task"
        self.job.save(update_fields=["celery_task_id"])

        generate_article_task.apply(
            args=(self.job.pk,),
            task_id="soft-timeout-exhausted-task",
            retries=2,
        )

        execute.assert_called_once_with(self.job.pk, task_id="soft-timeout-exhausted-task")
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, JobStatus.FAILED)
        self.assertEqual(self.job.error_code, "soft_time_limit_exhausted")
        self.assertIn("86400 seconds", self.job.error_message)
        self.assertIsNotNone(self.job.completed_at)

    @patch(
        "apps.article_agent.tasks.ArticleJobExecutionService.execute",
        side_effect=PipelineQualityError(
            "article_output_invalid_json:line=1"
        ),
    )
    def test_invalid_article_output_is_not_mislabeled_as_a_quality_gate_failure(self, execute) -> None:
        self.job.celery_task_id = "quality-failed-task"
        self.job.save(update_fields=["celery_task_id"])

        generate_article_task.apply(
            args=(self.job.pk,), task_id="quality-failed-task"
        )

        execute.assert_called_once_with(self.job.pk, task_id="quality-failed-task")
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, JobStatus.FAILED)
        self.assertEqual(self.job.error_code, "generation_error")
        self.assertEqual(
            self.job.error_message,
            "PipelineQualityError: article_output_invalid_json:line=1",
        )
        self.assertIsNotNone(self.job.completed_at)

    @patch("apps.article_agent.application.job_execution.GroqClient")
    @patch("apps.article_agent.application.job_execution.FullArticlePipeline")
    def test_duplicate_execution_version_is_claimed_once(self, pipeline_class, client_class) -> None:
        client_class.return_value.close = AsyncMock()
        pipeline_class.return_value.run = AsyncMock(return_value=PipelineResult(
            article={"title": "Pipeline title", "sections": []},
            document=b"docx", quality_report=QualityReport(True, 100, 100, 0.25),
        ))
        service = ArticleJobExecutionService()
        service.execute(self.job.pk)
        service.execute(self.job.pk)
        pipeline_class.return_value.run.assert_awaited_once()

    def test_stale_execution_cannot_update_current_job_stage(self) -> None:
        self.job.execution_version = 2
        self.job.save(update_fields=["execution_version"])
        import asyncio
        asyncio.run(ArticleJobExecutionService._update_stage(self.job.pk, 1, JobStatus.WRITING, 50, "stale", 0))
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, JobStatus.QUEUED)

    def test_stale_celery_task_identity_cannot_claim_current_job(self) -> None:
        import asyncio
        self.job.celery_task_id = "current-task"
        self.job.save(update_fields=["celery_task_id"])
        claimed = asyncio.run(
            ArticleJobExecutionService._claim_execution(
                self.job.pk, self.job.execution_version, "stale-task"
            )
        )
        self.assertFalse(claimed)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, JobStatus.QUEUED)

    def test_final_result_persists_nested_headings_and_clears_checkpoint(self) -> None:
        import asyncio
        self.job.checkpoint_payload = {"full_article_draft": {"stale": True}}
        self.job.save(update_fields=["checkpoint_payload"])
        article = {
            "title": "Pipeline title",
            "sections": [{
                "heading": "Heading",
                "content": "Introduction.",
                "subheadings": [{"heading": "A child heading", "content": "Nested content."}],
            }],
        }
        asyncio.run(ArticleJobExecutionService._persist_result(
            self.job.pk,
            self.job.execution_version,
            self.job.article_id,
            article,
            b"docx",
            {"passed": True},
        ))
        self.job.refresh_from_db()
        row = self.job.article.sections.get(position=0)
        self.assertEqual(row.review_payload, {
            "passed": True,
            "review_scope": "full_article_self_review",
            "quality_warnings": [],
        })
        self.assertIn("### A child heading", row.content)
        self.assertEqual(self.job.checkpoint_payload, {})
        self.assertEqual(self.job.status, JobStatus.COMPLETED)

    def test_job_state_machine_rejects_illegal_terminal_resurrection(self) -> None:
        self.assertTrue(JobStatus.can_transition(JobStatus.QUEUED, JobStatus.PLANNING))
        self.assertTrue(JobStatus.can_transition(JobStatus.WRITING, JobStatus.CANCEL_REQUESTED))
        self.assertTrue(JobStatus.can_transition(JobStatus.WRITING, JobStatus.QUALITY_CHECK))
        self.assertFalse(JobStatus.can_transition(JobStatus.COMPLETED, JobStatus.WRITING))

    def test_rate_limit_classifier_detects_429(self) -> None:
        self.assertTrue(_is_rate_limited(RuntimeError("HTTP 429 rate limit")))
        self.assertFalse(_is_rate_limited(RuntimeError("invalid request")))

    def test_local_limiter_and_provider_429_remain_distinct(self) -> None:
        local = RateLimitExceeded("model_tokens", 17)
        provider = ProviderRateLimitError(model="primary", retry_after=9, detail="Http429")
        self.assertTrue(_is_transient_provider_error(local))
        self.assertTrue(_is_transient_provider_error(provider))
        self.assertNotEqual(type(local), type(provider))

    def test_empty_provider_response_is_retryable_not_a_budget_acceptance(self) -> None:
        error = ProviderEmptyResponseError(model="primary", finish_reason="stop")
        self.assertTrue(_is_transient_provider_error(error))

    @override_settings(ARTICLE_AGENT_RETRY_BACKOFF_SECONDS=10)
    @patch("apps.article_agent.tasks.random.randint", return_value=3)
    def test_transient_errors_use_jittered_provider_aware_backoff(self, randint) -> None:
        error = TimeoutError("retry-after: 45")
        self.assertTrue(_is_transient_provider_error(error))
        self.assertEqual(_retry_delay(error, 0), 48)
        self.assertEqual(_retry_delay(RuntimeError("429"), 2), 43)
        self.assertEqual(randint.call_count, 2)

    @override_settings(ARTICLE_AGENT_RETRY_BACKOFF_SECONDS=60)
    @patch("apps.article_agent.tasks.random.randint", return_value=1)
    def test_limiter_retry_delay_uses_blocking_quota_time(self, _randint) -> None:
        self.assertEqual(_retry_delay(RateLimitExceeded("account_tokens", 11), 3), 12)
        self.assertEqual(
            _retry_delay(ProviderRateLimitError(model="primary", retry_after=7, detail="429"), 3), 8
        )
