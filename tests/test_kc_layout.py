from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kc_layout as layout
import render_clips_linux as renderer
import render_overlays_pillow as overlays


class KCLayoutTests(unittest.TestCase):
    def test_full_width_editorial_bands_meet_requested_proportions(self):
        self.assertEqual(layout.COMMENT_W, layout.OUT_W)
        self.assertEqual(layout.CAPTION_W, layout.OUT_W)
        self.assertEqual(layout.CAPTION_Y + layout.CAPTION_H, layout.COMMENT_Y)
        self.assertEqual(layout.COMMENT_Y + layout.COMMENT_H, layout.FOOTER_Y)
        self.assertGreaterEqual(layout.COMMENT_H * 2, layout.OUT_H)
        self.assertGreater((layout.COMMENT_H + layout.CAPTION_H) * 3, 2 * layout.OUT_H)

    def test_cover_removes_show_labels_and_preserves_people_and_headlines(self):
        title = "新片很快就能在家看，谁还会买票？"
        for label in (
            "彭博周末访谈 · 凯莱布·西尔弗",
            "【彭博周末访谈】凯莱布·西尔弗",
            "凯莱布 · 西尔弗 ｜ Bloomberg This Weekend",
        ):
            with self.subTest(label=label):
                self.assertEqual(overlays.cover_titles(title, [label, title]), ("凯莱布·西尔弗", title))
        self.assertEqual(overlays.cover_titles("CNN：票房回升了吗？", ["CNN", "票房回升了吗？"]),
                         ("", "票房回升了吗？"))
        self.assertEqual(overlays.cover_titles("彭博调查显示票房回升", []), ("", "彭博调查显示票房回升"))
        self.assertEqual(overlays.cover_titles(title, [title], "CNN记者张明"), ("CNN记者张明", title))
        for name in ("迈克尔·彭博", "迈克尔 · 彭博"):
            self.assertEqual(overlays.cover_titles(title, [name, title]), ("迈克尔·彭博", title))

    def test_footer_keeps_brand_cta_full_disclaimer_and_ai_note_without_a_source_badge(self):
        for source in ({"sourceCredit": "彭博社"}, {"disclaimer": overlays.DEFAULT_DISCLAIMER
                     + "参考资料：彭博社；部分内容由AI辅助生成。"}):
            with self.subTest(source=source), patch.object(overlays, "draw_wrapped_text_with_highlights") as draw:
                image = overlays.render_static_overlay({"width": layout.OUT_W, "height": layout.OUT_H, **source})
                texts = [call.args[1] for call in draw.call_args_list]
                self.assertIn("KC桌面", texts)
                self.assertIn("关注「KC桌面」，追踪国际热点", texts)
                self.assertIn(overlays.DEFAULT_DISCLAIMER, texts[-1])
                self.assertIn("AI辅助生成", texts[-1])
                self.assertNotIn("彭博", "".join(texts))
                self.assertEqual(image.getpixel((0, layout.FOOTER_Y)), overlays.BLACK)
                self.assertEqual(draw.call_args_list[-1].kwargs["color"], overlays.MUTED)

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
