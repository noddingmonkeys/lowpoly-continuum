import tempfile
import unittest
from pathlib import Path

from app.usage import UsageTracker, new_usage


class UsageTests(unittest.TestCase):
    def test_counters(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracker = UsageTracker(Path(tmp) / "usage.json")
            project = new_usage()
            tracker.add_tokens(project, "hello world " * 10)
            tracker.add_tts(project, "tts:test", 100, 4.0)
            tracker.add_video(project, "video:test", 5.0, 120, 2.5, retries=1)
            tracker.add_lipsync(project, "lipsync:test", 5.0, 1.0)
            tracker.add_run(project)
            self.assertGreater(project["tokens_estimated"], 0)
            self.assertGreater(project["compute_units"], 0)
            self.assertEqual(project["runs"], 1)
            self.assertIn("video:test", project["by_model"])


if __name__ == "__main__":
    unittest.main()
