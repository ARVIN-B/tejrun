import asyncio
import unittest
from django.test import override_settings

from apps.article_agent.application.context_builder import ContextBuilder
from apps.article_agent.application.planning import ArticlePlanner
from apps.article_agent.application.services import ArticleReviewer, FinalEditor, _strip_heading_echo
from apps.article_agent.domain import ArticleMemory, ArticleRequest, ArticleReview, ResearchData, ReviewIssue, ReviewResult, SectionDraft, StyleProfile


class ArticleReviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_removes_a_model_repeated_heading_before_rendering_prose(self):
        self.assertEqual(
            _strip_heading_echo("## ثبت‌نام\n\nمتن اصلی بخش.", "ثبت نام"),
            "متن اصلی بخش.",
        )
        self.assertEqual(
            _strip_heading_echo(
                "شرایط ثبت‌نام در مناقصات برق خورشیدی\n\nمتن اصلی بخش.",
                "شرایط ثبت‌نام",
            ),
            "متن اصلی بخش.",
        )

    async def test_article_reviewer_receives_real_prose_and_affected_units(self):
        class Llm:
            prompt = ""
            response_format = None
            async def generate(self, prompt, **kwargs):
                self.prompt = prompt
                self.response_format = kwargs.get("response_format")
                return (
                    '{"score":4,"findings":[{"affected_units":["section:1"],'
                    '"severity":"high","evidence":"second prose second prose",'
                    '"issue":"Repeated opening",'
                    '"recommendation":"Replace the repeated opening."}]}'
                )
        llm = Llm()
        plan = ArticlePlanner().create_plan(ArticleRequest("Topic", 1000, ["One", "Two"], language="en"))
        sections = [SectionDraft(0, "One", "first prose " * 120), SectionDraft(1, "Two", "second prose " * 120)]
        review = await ArticleReviewer(llm, ContextBuilder()).review(
            plan, ArticleMemory(), sections, [ReviewResult(True, 9), ReviewResult(True, 9)],
            {"conclusion": "end", "FAQ": [], "common_mistakes": "mistakes", "applications": "uses"}, ResearchData(),
        )
        self.assertIn("first prose", llm.prompt)
        self.assertIn("minimum_words", llm.prompt)
        self.assertIn("planning target, not a pass/fail threshold", llm.prompt)
        self.assertEqual(llm.response_format["type"], "json_schema")
        self.assertEqual(review.findings[0].affected_units, ["section:1"])

    async def test_article_reviewer_targets_only_the_sections_with_verbatim_evidence(self):
        class Llm:
            async def generate(self, _prompt, **_kwargs):
                return '{"score":5,"findings":[' \
                    '{"affected_units":["section:1"],"severity":"medium",' \
                    '"evidence":"second prose second prose",' \
                    '"issue":"Duplicate wording",' \
                    '"recommendation":"Remove the duplicate."},' \
                    '{"affected_units":["section:0"],"severity":"high",' \
                    '"evidence":"first prose first prose",' \
                    '"issue":"Unsupported date",' \
                    '"recommendation":"Remove the unsupported date."}]}'

        plan = ArticlePlanner().create_plan(ArticleRequest("Topic", 1000, ["One", "Two"], language="en"))
        sections = [SectionDraft(0, "One", "first prose " * 100), SectionDraft(1, "Two", "second prose " * 100)]
        reviews = [ReviewResult(True, 9), ReviewResult(True, 9)]

        review = await ArticleReviewer(Llm(), ContextBuilder()).review(
            plan, ArticleMemory(), sections, reviews, {}, ResearchData()
        )

        self.assertEqual(
            [issue.affected_units for issue in review.findings],
            [["section:1"], ["section:0"]],
        )
        self.assertEqual(len(review.required_fixes), 2)

    async def test_article_reviewer_discards_findings_without_exact_evidence(self):
        class Llm:
            async def generate(self, _prompt, **_kwargs):
                return '{"score":3,"findings":[{"affected_units":["section:0"],' \
                    '"severity":"high","evidence":"a claim never in this section",' \
                    '"issue":"Unsupported claim",' \
                    '"recommendation":"Remove the claim."}]}'

        plan = ArticlePlanner().create_plan(ArticleRequest("Topic", 500, ["One"], language="en"))
        sections = [SectionDraft(0, "One", "This section contains the visible source text." * 20)]
        review = await ArticleReviewer(Llm(), ContextBuilder()).review(
            plan, ArticleMemory(), sections, [ReviewResult(True, 9)], {}, ResearchData()
        )

        self.assertTrue(review.passed)
        self.assertEqual(review.findings, [])
        self.assertEqual(review.required_fixes, [])

    async def test_article_reviewer_targets_both_sides_of_a_repeated_phrase(self):
        class Llm:
            async def generate(self, _prompt, **_kwargs):
                return '{"score":5,"findings":[{"affected_units":["section:0","section:1"],' \
                    '"severity":"medium","evidence":"before every decision readers should",' \
                    '"issue":"Repeated phrase",' \
                    '"recommendation":"Rewrite one occurrence."}]}'

        plan = ArticlePlanner().create_plan(ArticleRequest("Topic", 800, ["One", "Two"], language="en"))
        phrase = "Before every decision readers should compare the documents. "
        sections = [SectionDraft(0, "One", phrase * 15), SectionDraft(1, "Two", phrase * 15)]
        review = await ArticleReviewer(Llm(), ContextBuilder()).review(
            plan, ArticleMemory(), sections,
            [ReviewResult(True, 9), ReviewResult(True, 9)], {}, ResearchData()
        )

        self.assertFalse(review.passed)
        self.assertEqual(review.findings[0].affected_units, ["section:0", "section:1"])

    async def test_final_editor_edits_only_affected_section(self):
        class Llm:
            calls = 0
            async def generate(self, _prompt, **_kwargs):
                self.calls += 1
                return "edited prose " * 100
        llm = Llm()
        plan = ArticlePlanner().create_plan(ArticleRequest("Topic", 1000, ["One", "Two"], language="en"))
        original = [SectionDraft(0, "One", "one " * 100), SectionDraft(1, "Two", "two " * 100)]
        review = ArticleReview(False, 5, [ReviewIssue("style", "medium", "fix", ["section:1"], "Improve style")], required_fixes=["fix"])
        edited = await FinalEditor(llm, ContextBuilder()).edit(plan, original, review, StyleProfile(language="en"))
        self.assertEqual(llm.calls, 1)
        self.assertEqual(edited[0].content, original[0].content)
        self.assertNotEqual(edited[1].content, original[1].content)

    @override_settings(
        ARTICLE_AGENT_LLM_MAX_OUTPUT_TOKENS=2048,
        ARTICLE_AGENT_OUTPUT_TOKENS_PER_WORD=4.0,
        ARTICLE_AGENT_OUTPUT_TOKEN_BUFFER=128,
        ARTICLE_AGENT_GROQ_TOKENS_PER_MINUTE=8000,
    )
    async def test_final_editor_splits_a_long_section_at_safe_boundaries(self):
        class Llm:
            calls = []
            async def generate(self, prompt, **_kwargs):
                self.calls.append(prompt)
                return "edited prose " * 100

        llm = Llm()
        plan = ArticlePlanner().create_plan(ArticleRequest("Topic", 1000, ["One", "Two"], language="en"))
        paragraph = "word " * 200
        original = [
            SectionDraft(0, "One", "one " * 100),
            SectionDraft(1, "Two", "\n\n".join([paragraph, paragraph, paragraph])),
        ]
        review = ArticleReview(
            False,
            5,
            [ReviewIssue("style", "medium", "fix", ["section:1"], "Improve style")],
            required_fixes=["section:1 — Improve style"],
        )

        edited = await FinalEditor(llm, ContextBuilder()).edit(
            plan, original, review, StyleProfile(language="en")
        )

        self.assertEqual(len(llm.calls), 3)
        self.assertIn("fragment 1 of 3", llm.calls[0])
        self.assertEqual(edited[0].content, original[0].content)
        self.assertEqual(len(edited[1].content.split()), 600)
