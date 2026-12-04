import hashlib
import unittest
from io import BytesIO
from pathlib import Path

from PIL import Image

from apf.edit_planner import drafts, execute_steps, preview_drafts, region_mean
from apf.image_engine import decode_image

BASES = Path(r"d:\ARKAON-Document-Studio\promo\editor\bases")


def png(size, color, box=None, box_color=None):
    image = Image.new("RGBA", size, color)
    if box:
        for x in range(box[0], box[0] + box[2]):
            for y in range(box[1], box[1] + box[3]):
                image.putpixel((x, y), box_color)
    raw = BytesIO()
    image.save(raw, format="PNG")
    return raw.getvalue()


class PlannerTests(unittest.TestCase):
    def test_three_drafts_differ_and_name_the_rule_engine(self):
        body = preview_drafts(png((48, 32), (30, 30, 30, 255), (16, 8, 16, 16), (180, 40, 40, 255)), "밝고 선명하게")
        self.assertIsNone(body["model"])
        self.assertEqual([item["id"] for item in body["drafts"]], ["자연형", "고급형", "강조형"])
        hashes = {item["preview_png_base64"] for item in body["drafts"]}
        self.assertEqual(len(hashes), 3)
        self.assertIn("brightness", body["analysis"])
        self.assertTrue(all(step["instruction"] in {"밝게", "대비", "선택 영역 밝게"} for item in body["drafts"] for step in item["steps"]))

    def test_refuses_generation_without_adding_a_model_step(self):
        made, refused = drafts(32, 32, "고양이를 그려줘")
        self.assertTrue(refused)
        self.assertTrue(all(step["instruction"] != "생성" for draft in made for step in draft["steps"]))
        text_plan, text_refused = drafts(80, 80, "글자를 복원해줘")
        self.assertTrue(text_refused)
        self.assertTrue(all(step["instruction"] != "문자 영역 복원" for draft in text_plan for step in draft["steps"]))

    def test_failed_plan_does_not_replace_the_source_bytes(self):
        source = png((16, 16), (20, 40, 60, 255))
        digest = hashlib.sha256(source).hexdigest()
        with self.assertRaises(ValueError):
            execute_steps(source, [{"instruction": "사물 제거"}])
        self.assertEqual(hashlib.sha256(source).hexdigest(), digest)

    def test_text_restore_changes_the_marked_region(self):
        try:
            import cv2  # noqa: F401
        except ImportError:
            self.skipTest("opencv is not installed")
        source = png((24, 24), (0, 180, 0, 255), (8, 8, 8, 8), (0, 0, 0, 255))
        region = {"x": 8, "y": 8, "w": 8, "h": 8}
        before = region_mean(decode_image(source), region)
        result = execute_steps(source, [{"instruction": "문자 영역 복원", "explicit": True, "region": region}])
        after = region_mean(decode_image(result), region)
        self.assertLess(before[1], 20)
        self.assertGreater(after[1], 80)

    def test_background_removal_draft_refuses_when_the_product_would_be_damaged(self):
        image = Image.new("RGBA", (48, 48), (168, 40, 40, 255))
        for x in range(16, 32):
            for y in range(16, 32):
                image.putpixel((x, y), (176, 46, 44, 255))
        raw = BytesIO()
        image.save(raw, format="PNG")
        source = raw.getvalue()
        digest = hashlib.sha256(source).hexdigest()
        body = preview_drafts(source, "배경을 제거해줘")
        self.assertIsNone(body["model"])
        self.assertEqual(body["engine"], "rule")
        self.assertEqual(body["drafts"], [])
        self.assertTrue(any("stopped" in item for item in body["refused"]))
        self.assertEqual(hashlib.sha256(source).hexdigest(), digest)

    def test_all_originals_keep_their_hash_when_copies_are_planned(self):
        if not BASES.is_dir():
            self.skipTest("company originals are not in this environment")
        paths = sorted(BASES.glob("*.png"))
        if len(paths) != 24:
            self.skipTest("company originals are not in this environment")
        for path in paths:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            copy = path.read_bytes()
            with Image.open(BytesIO(copy)) as image:
                sample = image.convert("RGB")
                sample.thumbnail((64, 64))
                raw = BytesIO()
                sample.save(raw, format="PNG")
            preview_drafts(raw.getvalue(), "선명하게")
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)


if __name__ == "__main__":
    unittest.main()
