import hashlib
import unittest
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageFont

from apf.image_engine import assess_removal, decode_image, execute, preview_background_removal
from apf.quality_evolution import QualityEvolution

ORIGINAL = Path(r"d:\ARKAON-Document-Studio\promo\editor\bases\07.png")
FONT = Path(__file__).resolve().parents[1] / "assets" / "fonts" / "NanumGothic.ttf"


def png(image: Image.Image) -> bytes:
    raw = BytesIO()
    image.save(raw, format="PNG")
    return raw.getvalue()


def damage_image(shift: int) -> bytes:
    red = 160 + shift
    image = Image.new("RGBA", (48, 48), (red, 36, 36, 255))
    for x in range(16, 32):
        for y in range(16, 32):
            image.putpixel((x, y), (red + 8, 42, 40, 255))
    return png(image)


def safe_image(shift: int) -> bytes:
    image = Image.new("RGBA", (48, 48), (240, 240, 236, 255))
    ink = (20 + shift, 24, 28, 255)
    for x in range(10, 38):
        for y in range(10, 38):
            image.putpixel((x, y), ink)
    return png(image)


class BackgroundGuardTests(unittest.TestCase):
    def test_original_07_is_stopped_and_unchanged(self):
        if not ORIGINAL.is_file():
            self.skipTest("07.png is not on this machine")
        source = ORIGINAL.read_bytes()
        digest = hashlib.sha256(source).hexdigest()
        plan = assess_removal(decode_image(source))
        self.assertTrue(plan["suspected"])
        self.assertEqual(plan["reason"], "center")
        self.assertIsNone(plan["model"])
        with self.assertRaises(ValueError):
            execute(source, "단색 배경 제거")
        self.assertEqual(hashlib.sha256(source).hexdigest(), digest)
        preview, summary = preview_background_removal(decode_image(source))
        self.assertTrue(summary["suspected"])
        self.assertEqual(preview.size, decode_image(source).size)

    def test_protected_region_stops_a_safe_edge(self):
        from apf.image_engine import execute_request
        source = safe_image(0)
        digest = hashlib.sha256(source).hexdigest()
        with self.assertRaises(ValueError):
            execute_request(source, {"instruction": "단색 배경 제거", "protected": {"x": 0, "y": 0, "w": 8, "h": 8}})
        self.assertEqual(hashlib.sha256(source).hexdigest(), digest)

    def test_held_out_cases_keep_only_a_better_copy(self):
        evo = QualityEvolution()
        seed = damage_image(0)
        failure = evo.record_failure(seed, "단색 배경 제거", "center", result=seed)
        rule = evo.propose(failure["id"])
        self.assertIsNone(rule["model"])
        self.assertFalse(rule["reusable"])
        cases = [damage_image(index) for index in range(12)] + [safe_image(index) for index in range(8)]
        self.assertGreaterEqual(len(cases), 20)
        self.assertNotIn(hashlib.sha256(ORIGINAL.read_bytes()).hexdigest() if ORIGINAL.is_file() else "", {hashlib.sha256(item).hexdigest() for item in cases})
        trials = [evo.apply_copy(item, rule["id"]) for item in cases]
        self.assertTrue(all(item["improved"] for item in trials))
        self.assertTrue(all(item["engine"] == "rule" for item in trials))
        evo.mark_proved(rule["id"], True)
        with self.assertRaises(ValueError):
            evo.approve(rule["id"], False)
        approved = evo.approve(rule["id"], True)
        self.assertTrue(approved["reusable"])
        review = evo.open_human_review("ab" * 32)
        self.assertIsNone(review["scores"])
        with self.assertRaises(ValueError):
            evo.record_human_review(review["id"], "engine", {"total": 90}, "rule")

    def test_nanum_gothic_has_hangul_glyphs(self):
        if not FONT.is_file():
            self.skipTest("vendored NanumGothic is not in this worktree yet")
        from PIL import ImageDraw
        font = ImageFont.truetype(str(FONT), 48)
        blank = Image.new("L", (64, 64), 0)
        drawn = blank.copy()
        ImageDraw.Draw(blank).text((2, 2), "\uffff", font=font, fill=255)
        ImageDraw.Draw(drawn).text((2, 2), "한", font=font, fill=255)
        self.assertNotEqual(blank.tobytes(), drawn.tobytes())
