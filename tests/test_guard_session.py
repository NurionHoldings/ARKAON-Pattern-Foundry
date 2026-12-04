import unittest
from hashlib import sha256
from io import BytesIO

from PIL import Image

from apf.guard_session import GuardSession
from apf.image_engine import assess_removal, decode_image


def _flat(color) -> bytes:
    raw = BytesIO()
    Image.new("RGBA", (48, 48), color).save(raw, format="PNG")
    return raw.getvalue()


class GuardSessionTests(unittest.TestCase):
    def test_preview_stop_cancel_and_restore_do_not_replace_the_source(self):
        image = _flat((180, 40, 40, 255))
        summary = assess_removal(decode_image(image))
        self.assertTrue(summary["suspected"])
        session = GuardSession()
        preview = session.preview(image, summary)
        stopped = session.stop(image, summary)
        self.assertTrue(stopped["stopped"])
        self.assertFalse(stopped["changed"])
        self.assertEqual(stopped["original_sha256"], sha256(image).hexdigest())
        self.assertTrue(session.cancel(preview["job_id"])["cancelled"])
        restored = session.restore(preview["job_id"])
        self.assertTrue(restored["restored"])
        self.assertEqual(restored["original_sha256"], sha256(image).hexdigest())
        self.assertEqual(session.failures()[0]["reason"], "center")
        self.assertIsNone(session.failures()[0]["model"])
        restored_bytes = session.restore(preview["job_id"])["original_png"]
        self.assertEqual(restored_bytes, image)
        self.assertNotEqual(restored_bytes, image + b"changed")
        limited = GuardSession(max_jobs=1)
        limited.preview(image, summary)
        with self.assertRaises(ValueError):
            limited.preview(image, summary)


if __name__ == "__main__":
    unittest.main()
