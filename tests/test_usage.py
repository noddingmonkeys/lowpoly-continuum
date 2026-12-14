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

    def test_endpoint_hours(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracker = UsageTracker(Path(tmp) / "usage.json")
            tracker.add_endpoint("gpu-a", 90.0, video_seconds=4.0)
            tracker.add_endpoint("gpu-a", 30.0, video_seconds=2.0, error="timeout")
            summary = tracker.endpoint_summary("gpu-a")
            self.assertAlmostEqual(summary["week_hours"], 120.0 / 3600.0, places=3)
            self.assertEqual(summary["requests"], 2)
            self.assertEqual(summary["errors"], 1)
            self.assertIn("gpu-a", tracker.snapshot()["by_endpoint"])


if __name__ == "__main__":
    unittest.main()
