"""Only the space below both subtitle tracks changes for the live cover."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kc_opening_art as art
import render_overlays_pillow as overlays
from kc_layout import COMMENT_Y, OUT_W, OUT_H


class OpeningArtTests(unittest.TestCase):
    def test_uses_title_face_and_only_black_white_gold(self):
        self.assertIs(art.get_font, overlays.get_font)
        with patch.object(art, "get_font", wraps=art.get_font) as get_font:
            image = art.render_cover("AI Financing")
        self.assertEqual(image.size, (OUT_W, OUT_H - COMMENT_Y))
        self.assertEqual(image.getchannel("A").getextrema(), (255, 255))
        self.assertTrue(get_font.called)
        colors = {color for _, color in image.getcolors(image.width * image.height)}
        self.assertTrue({art.BLACK, art.WHITE, art.YELLOW}.issubset(colors))
        # Antialiased type should still stay on the warm side of neutral.
        self.assertTrue(all(r >= g >= b for r, g, b, _ in colors))

    def test_one_topic_line_and_safe_margins(self):
        for text in ("Inflation", "Consumer Confidence", "Corporate Governance", "Will Montgomery Williams"):
            with self.subTest(text=text):
                image = art.render_cover(text).convert("RGB")
                x0, y0, x1, y1 = image.getbbox()
                self.assertGreaterEqual(min(x0, OUT_W - x1), 54)
                self.assertLessEqual(abs(x0 + x1 - OUT_W), 5)
                self.assertGreater(y0, 25)
                self.assertLess(y1, 280)
        self.assertIsNone(art.render_cover("").convert("RGB").getbbox())

    def test_named_badges_cannot_reappear_through_the_body_title_or_guest(self):
        title = "AI融资与回报成焦点，资本开支钱从哪来？"
        self.assertEqual(overlays.cover_titles("【KC 桌面】观察重点：" + title, [], "彭博周末"), ("", title))
        self.assertEqual(overlays.cover_titles(title, ["【观察重点】", title], "KC桌面"), ("", title))
        self.assertEqual(overlays.strip_program_credit("本周观察重点有哪些？"), "本周观察重点有哪些？")
