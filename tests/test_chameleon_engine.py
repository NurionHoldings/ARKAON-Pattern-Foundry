import unittest

from apf.chameleon_engine import ORIGIN, ChameleonError, rehearse, snapshot, vary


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


if __name__ == "__main__":
    unittest.main()
