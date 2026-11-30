from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kc_layout as layout
import render_clips_linux as renderer


class KCLayoutTests(unittest.TestCase):
    def test_full_width_editorial_bands_meet_requested_proportions(self):
        self.assertEqual(layout.COMMENT_W, layout.OUT_W)
        self.assertEqual(layout.CAPTION_W, layout.OUT_W)
        self.assertEqual(layout.CAPTION_Y + layout.CAPTION_H, layout.COMMENT_Y)
        self.assertEqual(layout.COMMENT_Y + layout.COMMENT_H, layout.FOOTER_Y)
        self.assertGreaterEqual(layout.COMMENT_H * 3, layout.OUT_H)
        self.assertGreater((layout.COMMENT_H + layout.CAPTION_H) * 3, 2 * layout.OUT_H)

    def test_source_credit_uses_only_verified_publisher_domains(self):
        for url, expected in [
            ("https://www.bloomberg.com/news/videos/example", "彭博社"),
            ("https://www.ark-invest.com/feed", "ARK Invest"),
            ("https://edition.cnn.com/videos/example", "CNN"),
            ("https://bloomberg.com.example.org/story", ""),
            ("https://www.youtube.com/watch?v=example", ""),
            (None, ""),
        ]:
            with self.subTest(url=url):
                self.assertEqual(layout.source_publisher(url), expected)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_top_of_small_source_is_kept_and_bottom_chyron_is_cropped(self):
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            overlay = work / "static.png"
            sample = work / "frame.png"
            Image.new("RGBA", (layout.OUT_W, layout.OUT_H)).save(overlay)
            # The source is shorter than the old fixed 340-pixel crop.
            subprocess.run([
                "ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                "color=blue:s=320x180,drawbox=y=0:h=18:c=lime:t=fill,"
                "drawbox=y=140:h=40:c=red:t=fill", "-i", str(overlay),
                "-filter_complex", renderer.build_video_piece_filter(
                    piece_start=0, piece_duration=1, timed_overlays=[],
                ), "-map", "[vout]", "-frames:v", "1", str(sample),
            ], check=True, timeout=20)
            with Image.open(sample) as image:
                x = layout.OUT_W // 2
                r, g, b = image.convert("RGB").getpixel((x, layout.MAIN_Y + 5))
                self.assertGreater(g, max(r, b) + 100)
                r, g, b = image.convert("RGB").getpixel((x, layout.PANEL_Y - 6))
                self.assertGreater(b, max(r, g) + 100)
