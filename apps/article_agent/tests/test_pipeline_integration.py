import asyncio
import json
from io import BytesIO

from django.test import SimpleTestCase, override_settings

from apps.article_agent.application.full_article_pipeline import (
    FullArticlePipeline,
    QualityGate,
    article_markdown,
    _parse_article,
)
from apps.article_agent.application.tejrun_briefs import load_tejrun_brief_context
from apps.article_agent.domain import ArticleRequest


def article_payload(*, second_content="six seven eight nine ten eleven twelve thirteen fourteen fifteen"):
    return {
        "title": "A complete article",
        "meta_title": "A useful article title",
        "meta_description": "A concise description that accurately describes the complete article.",
        "publication_pack": {
            "slug": "complete-article",
            "primary_keyword": "one",
            "secondary_keywords": [],
            "related_terms": [],
            "business_goal": "Help the reader understand the topic and choose a suitable next step.",
            "outline": [
                {"heading": "Introduction", "purpose": "Answer the main question directly."},
                {"heading": "Details", "purpose": "Explain the practical considerations."},
            ],
            "related_products_services": [],
            "internal_links": [],
            "image_suggestions": [
                {"visual_brief": "A simple explanatory diagram.", "alt_text": "Diagram of the main process."},
            ],
            "sources": [],
            "call_to_action": "Review the requirements before choosing a solution.",
        },
        "sections": [
            {"heading": "Introduction", "content": "one two three four five", "subheadings": []},
            {
                "heading": "Details",
                "content": second_content,
                "subheadings": [{"heading": "A practical example", "content": "sixteen seventeen eighteen nineteen twenty"}],
            },
        ],
        "fact_check_notes": [],
    }


class FakeLlm:
    def __init__(
        self,
        *,
        payload=None,
        review_payload=None,
        quality_repair_outputs=None,
        review_error=None,
    ):
        self.calls = []
        self.last_model = None
        self.review_error = review_error
        self.payload = payload or article_payload()
        self.review_payload = review_payload or self.payload
        self.quality_repair_outputs = list(quality_repair_outputs or [])

    async def generate(self, prompt, **kwargs):
        self.calls.append((prompt, kwargs))
        self.last_model = kwargs.get("preferred_model") or "test-model"
        if kwargs["operation"] == "full_article_review" and self.review_error:
            raise self.review_error
        if kwargs["operation"] == "full_article_quality_repair" and self.quality_repair_outputs:
            output = self.quality_repair_outputs.pop(0)
            return output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
        payload = self.review_payload if kwargs["operation"] == "full_article_review" else self.payload
        return json.dumps(payload, ensure_ascii=False)


class FakeRenderer:
    def __init__(self):
        self.article = None

    def generate(self, article):
        self.article = article
        return BytesIO(b"docx-bytes")


def async_noop(*_args):
    async def result():
        return None
    return result()


async def not_cancelled():
    return False


@override_settings(
    ARTICLE_AGENT_WORD_COUNT_TOLERANCE=0.0,
    ARTICLE_AGENT_LLM_MAX_OUTPUT_TOKENS=90000,
    ARTICLE_AGENT_OUTPUT_TOKENS_PER_WORD=7.0,
    ARTICLE_AGENT_OUTPUT_TOKEN_BUFFER=3000,
    ARTICLE_AGENT_SPECIALIST_REVIEW_ROLES=(
        "seo", "persian_editor", "article_writer", "industrial_electrical", "electrician", "solar",
    ),
)
class FullArticlePipelineTests(SimpleTestCase):
    def setUp(self):
        self.request = ArticleRequest(
            title="A complete article",
            word_count=23,
            headings=["Introduction", "Details"],
            keywords=[],
            language="en",
        )

    def pipeline(self, llm, renderer, checkpoints=None, quality_gate=None):
        checkpoints = checkpoints if checkpoints is not None else []

        async def persist(checkpoint):
            checkpoints.append(checkpoint)

        return FullArticlePipeline(
            llm=llm,
            renderer=renderer,
            update_stage=async_noop,
            persist_checkpoint=persist,
            cancelled=not_cancelled,
            quality_gate=quality_gate if quality_gate is not None else QualityGate(0.0),
        )

    def test_writes_and_reviews_the_complete_article_in_exactly_two_model_calls(self):
        llm, renderer = FakeLlm(), FakeRenderer()
        checkpoints = []
        result = asyncio.run(self.pipeline(llm, renderer, checkpoints).run(self.request))

        self.assertTrue(result.quality_report.passed)
        self.assertEqual([call[1]["operation"] for call in llm.calls], [
            "full_article_write", "full_article_review",
        ])
        self.assertEqual(llm.calls[1][1]["preferred_model"], "test-model")
        self.assertIn("پیشنهاد به سفارش‌دهنده", llm.calls[0][0])
        self.assertIn("ویراستار ارشد فارسی", llm.calls[0][0])
        self.assertIn("مرجع برند و بریف تجران", llm.calls[0][0])
        self.assertIn("فهرست مجاز پیشنهاد لینک داخلی", llm.calls[0][0])
        self.assertIn("پیش‌نویس کامل برای بازبینی", llm.calls[1][0])
        self.assertIn("مرجع برند و بریف تجران", llm.calls[1][0])
        self.assertIn("اندازه‌گیری بدنهٔ پیش‌نویس با شمارشگر برنامه 23 کلمه است", llm.calls[1][0])
        self.assertIn("A practical example", llm.calls[1][0])
        self.assertEqual(
            [section["heading"] for section in result.article["sections"]],
            self.request.headings,
        )
        self.assertIn("### A practical example", article_markdown(result.article))
        self.assertEqual(renderer.article["specialist_reviews"], [])
        self.assertEqual(checkpoints[-1]["final_article"]["title"], self.request.title)
        self.assertIn("متخصص طراحی سامانه‌های خورشیدی", renderer.article["editorial_review"]["review_board"])
        self.assertEqual(renderer.article["seo_metadata"]["slug"], "complete-article")
        self.assertEqual(renderer.article["seo_metadata"]["outline"][0]["heading"], "Introduction")
        self.assertEqual(result.document, b"docx-bytes")

    def test_quality_failures_trigger_targeted_model_repair_and_do_not_stop_generation(self):
        short_payload = article_payload(second_content="six seven")
        llm = FakeLlm(
            payload=short_payload,
            review_payload=short_payload,
            quality_repair_outputs=[article_payload()],
        )
        renderer = FakeRenderer()

        result = asyncio.run(
            self.pipeline(llm, renderer, quality_gate=QualityGate(0.15)).run(self.request)
        )

        self.assertTrue(result.quality_report.passed)
        self.assertEqual(
            [call[1]["operation"] for call in llm.calls],
            ["full_article_write", "full_article_review", "full_article_quality_repair"],
        )
        repair_prompt = llm.calls[-1][0]
        self.assertIn("شکست یک معیار نباید باعث توقف یا حذف مقاله شود", repair_prompt)
        self.assertIn("مرجع برند و بریف تجران", repair_prompt)
        self.assertIn("word_count_near_target", repair_prompt)
        self.assertEqual(renderer.article["editorial_review"]["quality_repair_attempts"], 1)

    def test_unrepairable_quality_report_is_returned_as_warning_with_a_complete_document(self):
        short_payload = article_payload(second_content="six seven")
        llm = FakeLlm(
            payload=short_payload,
            review_payload=short_payload,
            quality_repair_outputs=["not json", "still not json"],
        )
        renderer = FakeRenderer()

        result = asyncio.run(
            self.pipeline(llm, renderer, quality_gate=QualityGate(0.15)).run(self.request)
        )

        self.assertFalse(result.quality_report.passed)
        self.assertTrue(result.document)
        self.assertIsNotNone(renderer.article)
        self.assertEqual(renderer.article["editorial_review"]["passed"], False)
        self.assertTrue(renderer.article["content_warnings"])
        self.assertEqual(
            [call[1]["operation"] for call in llm.calls].count("full_article_quality_repair"),
            FullArticlePipeline.MAX_QUALITY_REPAIR_ATTEMPTS,
        )

    def test_unapproved_links_and_unverified_sources_are_removed_from_publication_pack(self):
        context = load_tejrun_brief_context()
        payload = article_payload()
        payload["publication_pack"]["internal_links"] = [{
            "title": "Fake page",
            "url": "https://tejrun.com/not-in-the-brief/",
            "anchor_text": "a link",
            "placement_heading": "Details",
            "reason": "Relevant",
        }]
        payload["publication_pack"]["sources"] = [{
            "title": "Unverified source",
            "url": "https://example.com/fabricated",
            "supports": "A technical claim",
        }]

        normalized = _parse_article(
            json.dumps(payload, ensure_ascii=False),
            request=self.request,
            brief_context=context,
        )

        self.assertEqual(normalized["publication_pack"]["internal_links"], [])
        self.assertEqual(normalized["publication_pack"]["sources"], [])
        self.assertEqual(len(normalized["fact_check_notes"]), 2)

    def test_checkpoint_resume_runs_only_self_review_with_the_original_model(self):
        checkpoints = []
        interrupted_writer = FakeLlm(review_error=RuntimeError("simulated worker restart"))
        with self.assertRaisesRegex(RuntimeError, "simulated worker restart"):
            asyncio.run(self.pipeline(interrupted_writer, FakeRenderer(), checkpoints).run(self.request))
        self.assertEqual(len(checkpoints), 1)
        self.assertEqual(checkpoints[0]["draft_model"], "test-model")

        resumed_llm, renderer = FakeLlm(), FakeRenderer()
        resumed_llm.last_model = None
        result = asyncio.run(
            self.pipeline(resumed_llm, renderer, checkpoints).run(self.request, checkpoints[-1])
        )

        self.assertTrue(result.quality_report.passed)
        self.assertEqual(len(resumed_llm.calls), 1)
        self.assertEqual(resumed_llm.calls[0][1]["operation"], "full_article_review")
        self.assertEqual(resumed_llm.calls[0][1]["preferred_model"], "test-model")

    def test_quality_gate_rejects_meta_writing_and_wrong_heading_order(self):
        gate = QualityGate(1.0)
        article = article_payload()
        article["sections"][0]["content"] = "در این مقاله به بررسی موضوع می‌پردازیم."
        article["sections"].reverse()
        report = gate.evaluate(self.request, article)

        self.assertFalse(report.passed)
        self.assertFalse(report.checks["direct_publication_prose"])
        self.assertFalse(report.checks["requested_headings_preserved"])

    def test_review_prompt_uses_an_inner_word_range_for_safety_margin(self):
        request = ArticleRequest("مقاله", 2_000, ["مقدمه", "بدنه", "جمع‌بندی"])
        with self.settings(ARTICLE_AGENT_WORD_COUNT_TOLERANCE=0.2):
            prompt = FullArticlePipeline._review_prompt(request, article_payload())

        self.assertIn("بازهٔ امن 1,700 تا 2,300", prompt)
        self.assertIn("بازهٔ 1,700 تا 2,300", prompt)

    def test_article_request_enforces_the_ten_thousand_word_ceiling(self):
        with self.assertRaisesRegex(ValueError, "10,000 or fewer"):
            ArticleRequest("Too long", 10_001, ["Heading"])
