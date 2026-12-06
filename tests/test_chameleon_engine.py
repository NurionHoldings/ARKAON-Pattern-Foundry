import tempfile
import unittest
from pathlib import Path

from apf.chameleon_engine import ORIGIN, SECOND_SOURCE, ChameleonError, publish_isolated, rehearse, render_isolated, snapshot, vary


class ChameleonEngineTests(unittest.TestCase):
    def test_four_variants_return_to_the_original_hash(self):
        result = rehearse()
        self.assertEqual(result["execution"], "isolated")
        self.assertEqual(result["delivery"], "mock")
        self.assertEqual(len(result["variants"]), 4)
        self.assertTrue(result["returned"])
        self.assertEqual(snapshot(ORIGIN), result["origin"])
        self.assertNotEqual(result["variants"][0]["hash"], result["origin"])

    def test_a_failed_variant_rolls_back_to_the_original(self):
        with self.assertRaises(ChameleonError):
            vary(ORIGIN + "<script>", {"name": "day", "accent": "#14532d", "layout": "stack"})
        result = rehearse(ORIGIN + "<script>")
        self.assertTrue(result["rolled_back"])
        self.assertTrue(result["returned"])
        self.assertEqual(result["variants"], [])

    def test_isolated_html_keeps_contrast_viewports_and_restores_origin(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            origin = root / "origin.html"
            origin.write_text("KEEP", encoding="utf-8")
            failed = render_isolated(root, ORIGIN + "<script>")
            self.assertTrue(failed["rolled_back"])
            self.assertTrue(failed["returned"])
            self.assertEqual(origin.read_text(encoding="utf-8"), "KEEP")
            self.assertEqual(list(root.glob("variant-*.html")), [])
            self.assertIsNone(failed["design_score"])
            rendered = render_isolated(root)
            self.assertEqual(rendered["delivery"], "isolated-file")
            self.assertIsNone(rendered["design_score"])
            self.assertEqual(len(rendered["variants"]), 4)
            self.assertTrue(rendered["returned"])
            self.assertEqual(origin.read_text(encoding="utf-8"), "KEEP")
            self.assertTrue(all(item["contrast"] >= 4.5 for item in rendered["variants"]))
            page = (root / "variant-wide.html").read_text(encoding="utf-8")
            self.assertIn("@media (max-width: 700px)", page)
            self.assertIn("@media (min-width: 960px)", page)
            self.assertIn("시험 상품", page)
            self.assertIn("시험 본문", page)
            self.assertIn("안내", page)
            self.assertIn("https://example.com/item", page)
            escaped_dir = root / "escaped"
            escaped_dir.mkdir()
            escaped = render_isolated(escaped_dir, "<main data-brand=\"arkaon\"><h1>A &amp; B</h1><p>본문</p><a href=\"https://example.com/item\">링크 &lt;문구&gt;</a></main>")
            self.assertTrue(escaped["content_preserved"])
            self.assertIsNone(escaped["design_score"])
            self.assertIsNotNone(escaped["design_observation"])
            escaped_page = (escaped_dir / "variant-day.html").read_text(encoding="utf-8")
            self.assertIn("A &amp; B", escaped_page)
            self.assertIn("링크 &lt;문구&gt;", escaped_page)
            self.assertNotIn("<script", escaped_page)
            (root / "variant-day.html").write_text("OLD", encoding="utf-8")
            failed_again = render_isolated(root, ORIGIN + "<script>")
            self.assertTrue(failed_again["rolled_back"])
            self.assertEqual((root / "variant-day.html").read_text(encoding="utf-8"), "OLD")
            held = render_isolated(root, "지원하지 않는 원본")
            self.assertTrue(held["held"])
            self.assertFalse(held["content_preserved"])
            self.assertIsNone(held["design_score"])
            self.assertEqual((root / "variant-day.html").read_text(encoding="utf-8"), "OLD")

    def test_publish_uses_a_temporary_directory_and_keeps_existing_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "one"
            published = publish_isolated(ORIGIN, first)
            self.assertTrue(published["published"])
            self.assertTrue(published["staging_removed"])
            self.assertTrue(published["content_preserved"])
            self.assertIsNone(published["design_score"])
            day = (first / "variant-day.html").read_text(encoding="utf-8")
            self.assertIn("시험 본문", day)
            self.assertIn("안내", day)
            (first / "variant-day.html").write_text("OLD", encoding="utf-8")
            blocked = publish_isolated(SECOND_SOURCE, first)
            self.assertFalse(blocked["published"])
            self.assertEqual((first / "variant-day.html").read_text(encoding="utf-8"), "OLD")
            second = publish_isolated(SECOND_SOURCE, root / "two")
            self.assertTrue(second["published"])
            page = (root / "two" / "variant-wide.html").read_text(encoding="utf-8")
            self.assertIn("시험 안내문", page)
            self.assertIn("두 번째 본문", page)
            self.assertIn("자세히 보기", page)
            self.assertIn("https://example.org/notice", page)
            self.assertIsNone(second["design_score"])


if __name__ == "__main__":
    unittest.main()
