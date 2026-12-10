from django.test import SimpleTestCase

from apps.article_agent.application.full_article_pipeline import (
    QualityGate,
    _section_word_targets,
)
from apps.article_agent.domain import ArticleRequest


class QualityGateTests(SimpleTestCase):
    def setUp(self):
        self.request = ArticleRequest(
            "برق خورشیدی",
            20,
            ["مقدمه", "انتخاب تجهیزات"],
            keywords=["پنل خورشیدی"],
        )
        self.article = {
            "title": "برق خورشیدی",
            "meta_title": "راهنمای برق خورشیدی",
            "meta_description": "راهنمایی روشن برای انتخاب و بررسی سامانه‌های برق خورشیدی.",
            "publication_pack": {
                "slug": "برق-خورشیدی",
                "primary_keyword": "پنل خورشیدی",
                "secondary_keywords": [],
                "related_terms": [],
                "business_goal": "کمک به انتخاب آگاهانهٔ تجهیزات متناسب با نیاز.",
                "outline": [
                    {"heading": "مقدمه", "purpose": "پاسخ کوتاه به نیاز اصلی خواننده."},
                    {"heading": "انتخاب تجهیزات", "purpose": "توضیح معیارهای تصمیم‌گیری."},
                ],
                "related_products_services": ["پنل خورشیدی"],
                "internal_links": [],
                "image_suggestions": [
                    {"visual_brief": "نمودار سادهٔ اجزای سامانه.", "alt_text": "اجزای اصلی یک سامانهٔ برق خورشیدی."},
                ],
                "sources": [],
                "call_to_action": "برای انتخاب متناسب، مشخصات مصرف و محل نصب را بررسی کنید.",
            },
            "sections": [
                {"heading": "مقدمه", "content": "پنل خورشیدی برای تولید برق پاک به کار می‌رود.", "subheadings": []},
                {"heading": "انتخاب تجهیزات", "content": "توان مصرفی و شرایط نصب را پیش از انتخاب بررسی کنید.", "subheadings": []},
            ],
            "fact_check_notes": [],
        }

    def test_valid_complete_article_passes(self):
        report = QualityGate(0.5).evaluate(self.request, self.article)
        self.assertTrue(report.passed)
        self.assertEqual(report.checks["requested_headings_preserved"], True)
        self.assertEqual(report.checks["keywords_used_naturally"], True)
        self.assertTrue(report.checks["publication_pack_valid"])

    def test_quality_gate_rejects_internal_urls_outside_the_tejrun_brief(self):
        article = {
            **self.article,
            "publication_pack": {
                **self.article["publication_pack"],
                "internal_links": [{
                    "title": "Fake page",
                    "url": "https://example.com/",
                    "anchor_text": "a link",
                    "placement_heading": "مقدمه",
                    "reason": "Relevant",
                    "needs_live_check": True,
                }],
            },
        }

        report = QualityGate(0.5).evaluate(self.request, article)

        self.assertFalse(report.passed)
        self.assertFalse(report.checks["internal_links_allowlisted"])

    def test_heading_mismatch_and_meta_writing_block_publication(self):
        article = {
            **self.article,
            "sections": [
                {**self.article["sections"][0], "content": "در ادامه، نخست سازوکار را بررسی می‌کنیم."},
                {**self.article["sections"][1], "heading": "مقدمه"},
            ],
        }
        report = QualityGate(1.0).evaluate(self.request, article)
        self.assertFalse(report.passed)
        self.assertFalse(report.checks["requested_headings_preserved"])
        self.assertFalse(report.checks["direct_publication_prose"])

    def test_quality_gate_rejects_a_subtle_article_roadmap(self):
        for roadmap in (
            "در ادامه این مسیر، آشنایی با انتخاب تجهیزات به تصمیم بهتر کمک می‌کند.",
            "در این متن، ارزیابی یک فراخوان از شناخت انواع مناقصه‌ها آغاز می‌شود.",
            "در پایان این بخش، می‌توان هر فراخوان را با سه پرسش خلاصه کرد.",
            "این متن برای پیمانکارانی نوشته شده که فرصت‌های خورشیدی را ارزیابی می‌کنند.",
            "ظرفیت اجرایی شرکت در بخش‌های بعدی به‌تفصیل سنجیده می‌شود.",
        ):
            with self.subTest(roadmap=roadmap):
                article = {
                    **self.article,
                    "sections": [
                        {**self.article["sections"][0], "content": roadmap},
                        self.article["sections"][1],
                    ],
                }
                report = QualityGate(1.0).evaluate(self.request, article)
                self.assertFalse(report.checks["direct_publication_prose"])

    def test_word_budget_keeps_intro_and_conclusion_shorter_than_body(self):
        request = ArticleRequest(
            "مناقصات برق خورشیدی",
            2_000,
            ["مقدمه", "مناقصات", "پنل خورشیدی", "جمع‌بندی"],
        )
        targets = _section_word_targets(request, request.word_count)

        self.assertEqual(sum(item["target_words"] for item in targets), 2_000)
        self.assertLess(targets[0]["target_words"], targets[1]["target_words"])
        self.assertLess(targets[3]["target_words"], targets[2]["target_words"])

    def test_word_count_and_missing_keyword_fail(self):
        article = {
            **self.article,
            "sections": [
                {**self.article["sections"][0], "content": "کوتاه است."},
                {**self.article["sections"][1], "content": "متن کوتاه."},
            ],
        }
        request = ArticleRequest(
            "برق خورشیدی", 20, ["مقدمه", "انتخاب تجهیزات"], keywords=["توربین بادی"]
        )
        report = QualityGate(0.1).evaluate(request, article)
        self.assertFalse(report.passed)
        self.assertFalse(report.checks["word_count_within_tolerance"])
        self.assertFalse(report.checks["keywords_used_naturally"])

    def test_word_count_must_stay_near_the_requested_target(self):
        request = ArticleRequest("برق خورشیدی", 200, ["مقدمه"])
        within_near_range = {
            **self.article,
            "sections": [{
                "heading": "مقدمه",
                "content": " ".join(f"واژه{i}" for i in range(171)),
                "subheadings": [],
            }],
        }
        outside_near_range = {
            **within_near_range,
            "sections": [{
                **within_near_range["sections"][0],
                "content": " ".join(f"واژه{i}" for i in range(169)),
            }],
        }

        near_report = QualityGate(0.20).evaluate(request, within_near_range)
        outside_report = QualityGate(0.20).evaluate(request, outside_near_range)

        self.assertTrue(near_report.checks["word_count_near_target"])
        self.assertFalse(outside_report.checks["word_count_near_target"])

    def test_fifteen_percent_shortfall_is_accepted_even_when_configured_tolerance_is_stricter(self):
        request = ArticleRequest(
            "راهنمای پنل خورشیدی",
            4_000,
            ["مقدمه"],
            keywords=["پنل خورشیدی"],
        )
        article = {
            **self.article,
            "title": request.title,
            "publication_pack": {
                **self.article["publication_pack"],
                "outline": [{"heading": "مقدمه", "purpose": "پاسخ مستقیم به موضوع."}],
            },
            "sections": [{
                "heading": "مقدمه",
                "content": "پنل خورشیدی " + "واژه " * 3_498,
                "subheadings": [],
            }],
        }

        report = QualityGate(0.05).evaluate(request, article)

        self.assertEqual(report.actual_word_count, 3_500)
        self.assertFalse(report.checks["word_count_within_tolerance"])
        self.assertTrue(report.checks["word_count_near_target"])
        self.assertTrue(report.passed)
