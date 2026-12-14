import unittest

from app.hardware import effective_settings, profile_for, sanitize_hardware


class HardwareTests(unittest.TestCase):
    def test_profile_for_vram(self):
        self.assertEqual(profile_for(4), "potato")
        self.assertEqual(profile_for(6), "low")
        self.assertEqual(profile_for(8), "mid")
        self.assertEqual(profile_for(12), "high")
        self.assertEqual(profile_for(24), "ultra")

    def test_scaling_changes_resolution(self):
        low = effective_settings({"profile": "potato", "quality": "low", "aspect": "16:9"})
        high = effective_settings({"profile": "high", "quality": "high", "aspect": "16:9"})
        self.assertLess(low["width"], high["width"])
        self.assertLess(low["fps"], high["fps"])
        self.assertTrue(low["low_vram"])

    def test_aspect(self):
        out = effective_settings({"profile": "mid", "quality": "balanced", "aspect": "9:16"})
        self.assertLess(out["width"], out["height"])

    def test_sanitize(self):
        out = sanitize_hardware({"profile": "nope", "quality": "nope", "aspect": "nope"})
        self.assertEqual(out["profile"], "auto")
        self.assertEqual(out["quality"], "balanced")
        self.assertEqual(out["aspect"], "16:9")


if __name__ == "__main__":
    unittest.main()
