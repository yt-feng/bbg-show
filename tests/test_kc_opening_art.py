"""The small live shot, a topic pictogram and three simultaneous keywords."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kc_opening_art as art
import render_overlays_pillow as overlays
from kc_layout import (
    CAPTION_H, COVER_CAPTION_Y, COVER_DIAGRAM_Y, COVER_H, COVER_W, COVER_X, COVER_Y,
    MAIN_H, MAIN_Y, OUT_W, OUT_H,
)


class OpeningArtTests(unittest.TestCase):
    clip = {"title": "AI融资与资本开支", "subtitles": [{"zh": "投入回报如何？"}]}

    def test_inset_is_thirty_percent_of_previous_size_without_stretching(self):
        self.assertEqual((COVER_W, COVER_H), (900 * .30, 640 * .30))
        self.assertEqual(COVER_W * MAIN_H, OUT_W * COVER_H)
        self.assertEqual(COVER_X + COVER_W, OUT_W - 62)
        self.assertGreater(COVER_Y, MAIN_Y)
        self.assertLess(COVER_Y + COVER_H, COVER_CAPTION_Y)
        self.assertEqual(COVER_CAPTION_Y + CAPTION_H, COVER_DIAGRAM_Y)
        for pos in (COVER_X, COVER_Y, COVER_H, COVER_W, COVER_CAPTION_Y):
            self.assertEqual(pos % 2, 0)

    def test_uses_title_face_and_only_black_white_gold(self):
        self.assertIs(art.get_font, overlays.get_font)
        with patch.object(art, "get_font", wraps=art.get_font) as get_font:
            image = art.render_cover(self.clip)
        self.assertEqual(image.size, (OUT_W, OUT_H))
        self.assertEqual(image.getchannel("A").getbbox(), (0, MAIN_Y, OUT_W, OUT_H))
        self.assertTrue(get_font.called)
        colors = {color for _, color in image.getcolors(image.width * image.height)}
        self.assertTrue({art.BLACK, art.WHITE, art.YELLOW}.issubset(colors))
        # Allow for resampling at antialiased edges.
        self.assertTrue(all(g - r < 10 for r, g, b, _ in colors))

    def test_one_topic_icon_and_all_three_terms_are_present_on_frame_zero(self):
        labels = ("AI融资", "资本开支", "投入回报")
        with patch.object(art, "cover_keywords", return_value=labels), \
                patch.object(art, "_symbol", wraps=art._symbol) as symbol, \
                patch.object(art, "_text", wraps=art._text) as text:
            image = art.render_cover(self.clip).convert("RGB")
        self.assertEqual(symbol.call_count, 1)
        self.assertEqual(symbol.call_args.args[0], "chip")
        self.assertEqual([call.args[1] for call in text.call_args_list], ["AI Financing", *labels])
        # The icon has a larger bounding box than the live video on both axes.
        x0, y0, x1, y1 = image.crop((0, COVER_DIAGRAM_Y, 460, OUT_H)).getbbox()
        self.assertGreater(x1 - x0, COVER_W)
        self.assertGreater(y1 - y0, COVER_H)
        for y in (1082, 1320, 1558):
            self.assertIsNotNone(image.crop((670, y-50, 1020, y+50)).getbbox())

    def test_other_subjects_and_long_phrases_fit_without_losing_a_row(self):
        for title, subject in [("消费信心", "wallet"), ("存款利率", "bank"), ("产业工厂", "factory"),
                               ("住房", "property"), ("全球贸易", "globe"), ("未来", "document")]:
            with self.subTest(title=title), \
                    patch.object(art, "cover_keywords", return_value=("可选消费需求回升", "利率", "工业生产")), \
                    patch.object(art, "english_topic", return_value="Corporate Governance"):
                self.assertEqual(art._subject(title), subject)
                image = art.render_cover({"title": title}).convert("RGB")
                x0, y0, x1, y1 = image.getbbox()
                self.assertGreaterEqual(min(x0, OUT_W - x1), 36)
                self.assertGreater(y0, MAIN_Y)
                self.assertLess(y1, OUT_H - 280)
                self.assertIsNone(image.crop((COVER_X-32, MAIN_Y, OUT_W, COVER_CAPTION_Y)).getbbox())
        self.assertIsNone(art.render_cover({}).convert("RGB").getbbox())

    def test_named_badges_cannot_reappear_through_the_body_title_or_guest(self):
        title = "AI融资与回报成焦点，资本开支钱从哪来？"
        self.assertEqual(overlays.cover_titles("【KC 桌面】观察重点：" + title, [], "彭博周末"), ("", title))
        self.assertEqual(overlays.cover_titles(title, ["【观察重点】", title], "KC桌面"), ("", title))
        self.assertEqual(overlays.strip_program_credit("本周观察重点有哪些？"), "本周观察重点有哪些？")
