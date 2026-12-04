import unittest
from io import BytesIO

from PIL import Image

from apf.quality_evolution import QualityEvolution
from apf.trial_guard import trial_paths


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


class UnusedHoldoutTests(unittest.TestCase):
    def test_trial_server_cannot_take_the_live_port_or_state(self):
        with self.assertRaises(ValueError):
            trial_paths(4183, __import__("pathlib").Path(r"C:\temp\arkaon-image-trial"))
        with self.assertRaises(ValueError):
            trial_paths(4186, __import__("pathlib").Path(r"C:\Users\NEW\ARKAON-Image-AI\state"))
        with self.assertRaises(ValueError):
            trial_paths(4186, __import__("pathlib").Path(r"C:\temp\arkaon-image-guard"))
        token, jobs = trial_paths(4187, __import__("pathlib").Path(r"C:\temp\arkaon-image-guard"))
        self.assertTrue(str(token).endswith("bridge-token.txt"))
        self.assertTrue(str(jobs).endswith("image-jobs.jsonl"))

    def test_second_set_of_twenty_keeps_the_original_when_removal_would_damage_it(self):
        evo = QualityEvolution()
        seed = damage_image(20)
        failure = evo.record_failure(seed, "단색 배경 제거", "center", result=seed)
        rule = evo.propose(failure["id"])
        cases = [damage_image(index) for index in range(20, 32)] + [safe_image(index) for index in range(20, 28)]
        self.assertEqual(len(cases), 20)
        first_set = {damage_image(index) for index in range(12)} | {safe_image(index) for index in range(8)}
        self.assertTrue(set(cases).isdisjoint(first_set))
        trials = [evo.apply_copy(item, rule["id"]) for item in cases]
        self.assertTrue(all(item["improved"] for item in trials))
        damaged = [item for item in trials if item["suspected"]]
        safe = [item for item in trials if not item["suspected"]]
        self.assertEqual(len(damaged), 12)
        self.assertTrue(all(item["kept_original"] for item in damaged))
        self.assertTrue(all(not item["kept_original"] for item in safe))
        evo.mark_proved(rule["id"], True)
        self.assertTrue(evo.approve(rule["id"], True)["reusable"])


if __name__ == "__main__":
    unittest.main()
