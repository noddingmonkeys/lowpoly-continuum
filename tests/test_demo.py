import tempfile
import unittest
from pathlib import Path

from app import demo, media


@unittest.skipUnless(media.has_ffmpeg(), "ffmpeg is not available")
class DemoTests(unittest.TestCase):
    def test_keyframe_and_segment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = demo.render_keyframe(root / "key.png", width=320, height=180, character="MARA", seed=1)
            self.assertTrue(key.exists())
            audio = root / "silence.wav"
            media.make_silence(audio, 1.0)
            seg = root / "seg.mp4"
            info = demo.render_segment(
                seg,
                reference=key,
                audio=audio,
                start_time=0,
                duration=1.0,
                width=320,
                height=180,
                fps=8,
                character="MARA",
                seed=1,
                mouth=True,
                detail=0.8,
            )
            self.assertTrue(seg.exists())
            self.assertGreaterEqual(info["frames"], 8)
            probe = media.video_info(seg)
            self.assertGreater(probe["duration"], 0.5)


if __name__ == "__main__":
    unittest.main()
