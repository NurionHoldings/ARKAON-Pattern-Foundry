import tempfile
import unittest
from pathlib import Path

from apf.chameleon_engine import ORIGIN, ChameleonError, rehearse, render_isolated, snapshot, vary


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
            self.assertIn("https://example.com/item", page)
            (root / "variant-day.html").write_text("OLD", encoding="utf-8")
            failed_again = render_isolated(root, ORIGIN + "<script>")
            self.assertTrue(failed_again["rolled_back"])
            self.assertEqual((root / "variant-day.html").read_text(encoding="utf-8"), "OLD")
            held = render_isolated(root, "지원하지 않는 원본")
            self.assertTrue(held["held"])
            self.assertFalse(held["content_preserved"])
            self.assertIsNone(held["design_score"])
            self.assertEqual((root / "variant-day.html").read_text(encoding="utf-8"), "OLD")


if __name__ == "__main__":
    unittest.main()
