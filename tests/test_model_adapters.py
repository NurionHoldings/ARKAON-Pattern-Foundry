import unittest
from io import BytesIO

from PIL import Image

from apf.ocr_objects import OcrRefused, from_synthetic, recognize
from apf.segmentation import SeparationRefused, assess_mask, preview_mask, separate, validate_image


def png(color) -> bytes:
    raw = BytesIO()
    Image.new("RGBA", (32, 32), color).save(raw, format="PNG")
    return raw.getvalue()


class ModelAdapterTests(unittest.TestCase):
    def test_mobilesam_is_refused_before_download(self):
        source = png((240, 240, 236, 255))
        image = validate_image(source)
        self.assertEqual(image.size, (32, 32))
        with self.assertRaises(SeparationRefused):
            separate(source)
        with self.assertRaises(SeparationRefused):
            separate(source, weight_path="weights/mobile_sam.pt")
        mask = bytearray(32 * 32)
        for y in range(12, 20):
            for x in range(12, 20):
                mask[y * 32 + x] = 1
        plan = assess_mask(image, mask)
        self.assertTrue(plan["suspected"])
        self.assertEqual(plan["model"], None)
        preview, summary = preview_mask(image, mask)
        self.assertEqual(preview.size, image.size)
        self.assertTrue(summary["suspected"])

    def test_synthetic_text_objects_do_not_call_tesseract(self):
        items = from_synthetic([
            {"text": "시험 상품", "x": 10, "y": 12, "w": 120, "h": 36, "confidence": 1},
            {"text": "49,000원 19,900원", "x": 10, "y": 56, "w": 180, "h": 28, "confidence": 1},
            {"text": "010-1234-5678", "x": 10, "y": 92, "w": 160, "h": 24, "confidence": 1},
            {"text": "https://example.com/item", "x": 10, "y": 124, "w": 220, "h": 20, "confidence": 1},
        ])
        self.assertEqual([item["role"] for item in items], ["title", "price", "contact", "link"])
        self.assertTrue(all(item["engine"] == "synthetic" and item["model"] is None for item in items))
        with self.assertRaises(OcrRefused):
            recognize(png((255, 255, 255, 255)))
        with self.assertRaises(ValueError):
            from_synthetic([{"text": "", "x": 0, "y": 0, "w": 10, "h": 10}])


if __name__ == "__main__":
    unittest.main()
