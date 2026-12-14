import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.tts import (
    edge_available,
    list_edge_voices,
    list_kokoro_voices,
    list_windows_voices,
    kokoro_voice_ids,
    _pick_voice,
)


class VoiceTests(unittest.TestCase):
    def test_edge_catalog_has_accents(self):
        voices = list_edge_voices()
        self.assertGreater(len(voices), 20)
        accents = {v["accent"] for v in voices}
        self.assertIn("British", accents)
        self.assertIn("Australian", accents)
        self.assertIn("Indian", accents)
        self.assertTrue(all(v["id"].startswith("edge:") for v in voices))
        if edge_available():
            self.assertTrue(any(v["provider"] == "edge" for v in voices))

    def test_kokoro_catalog(self):
        voices = list_kokoro_voices()
        self.assertTrue(any(v["accent"] == "British" for v in voices))
        self.assertTrue(any(v["accent"] == "American" for v in voices))
        self.assertTrue(all(v["id"].startswith("kokoro:") for v in voices))
        self.assertEqual(len(kokoro_voice_ids()), len(voices))

    def test_windows_voices_have_ids(self):
        for voice in list_windows_voices():
            self.assertTrue(voice["name"])

    def test_pick_voice_respects_installed(self):
        character = {"name": "MARA", "voice": "Microsoft Zira Desktop"}
        chosen, warnings = _pick_voice(character, [{"name": "Microsoft Zira Desktop"}])
        self.assertEqual(chosen, "Microsoft Zira Desktop")
        self.assertEqual(warnings, [])


if __name__ == "__main__":
    unittest.main()
