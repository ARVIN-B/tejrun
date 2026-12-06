import asyncio

from django.test import SimpleTestCase

from apps.article_agent.application.full_article_pipeline import (
    FullArticlePipeline,
    PipelineCancelled,
    PipelineQualityError,
    QualityGate,
)
from apps.article_agent.domain import ArticleRequest


class ReviewRecoveryTests(SimpleTestCase):
    def test_bad_structured_output_fails_without_emitting_a_partial_article(self):
        class Llm:
            async def generate(self, _prompt, **_kwargs):
                return "not json"

        async def noop(*_args):
            return None

        async def active():
            return False

        pipeline = FullArticlePipeline(
            llm=Llm(),
            renderer=object(),
            update_stage=noop,
            persist_checkpoint=noop,
            cancelled=active,
            quality_gate=QualityGate(1.0),
        )
        request = ArticleRequest("Topic", 500, ["Heading"], language="en")

        with self.assertRaisesRegex(PipelineQualityError, "invalid_json"):
            asyncio.run(pipeline.run(request))

    def test_cancelled_job_does_not_call_the_model(self):
        class Llm:
            calls = 0

            async def generate(self, *_args, **_kwargs):
                self.calls += 1
                raise AssertionError("cancelled jobs must not call the model")

        async def noop(*_args):
            return None

        async def cancelled():
            return True

        llm = Llm()
        pipeline = FullArticlePipeline(
            llm=llm,
            renderer=object(),
            update_stage=noop,
            persist_checkpoint=noop,
            cancelled=cancelled,
            quality_gate=QualityGate(1.0),
        )
        request = ArticleRequest("Topic", 500, ["Heading"], language="en")

        with self.assertRaises(PipelineCancelled):
            asyncio.run(pipeline.run(request))
        self.assertEqual(llm.calls, 0)
