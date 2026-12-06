from django.test import SimpleTestCase, override_settings

from apps.article_agent.application.tejrun_briefs import load_tejrun_brief_context


class TejrunBriefContextTests(SimpleTestCase):
    def test_context_uses_both_briefs_and_only_whitelisted_tejaran_urls(self):
        context = load_tejrun_brief_context()

        self.assertIn("نام تجاری شرکت", context.text)
        self.assertIn("Meta Title", context.text)
        self.assertIn("Alt", context.text)
        self.assertIn("سوالات متداول", context.text)
        self.assertGreaterEqual(len(context.internal_links), 20)
        self.assertTrue(all(link.url.startswith("https://tejrun.com/") for link in context.internal_links))
        self.assertNotRegex(context.text, r"(?<!\d)09\d{9}(?!\d)")

    def test_context_hash_changes_when_either_brief_changes(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as temporary_directory:
            base = Path(temporary_directory)
            briefs = base / "briefs"
            briefs.mkdir()
            brand_path = briefs / "1.md"
            article_path = briefs / "2.md"
            brand_path.write_text(
                "۱. معرفی برند\n\nتجران تجهیزات خورشیدی تأمین می‌کند.\n\n"
                "۱.۵. تماس\n\n09123456789\n\n۲. ساختار سایت\n\n"
                "دستهٔ خورشیدی.\nhttps://tejrun.com/product-category/solar-equipment/\n",
                encoding="utf-8",
            )
            article_path.write_text("متا تایتل و FAQ لازم‌اند.", encoding="utf-8")
            with override_settings(BASE_DIR=base):
                first = load_tejrun_brief_context()
                article_path.write_text("متا تایتل، FAQ و Alt لازم‌اند.", encoding="utf-8")
                second = load_tejrun_brief_context()

        self.assertNotEqual(first.fingerprint, second.fingerprint)
        self.assertNotIn("09123456789", first.text)
        self.assertEqual(len(first.internal_links), 1)

