from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from PIL import ImageChops

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from kc_layout import COMMENT_BODY_TOP, COMMENT_H, COMMENT_W
import render_overlays_pillow as overlays


class CommentTypographyTests(unittest.TestCase):
    def render(self, body, highlights=(), height=COMMENT_H):
        with patch.object(overlays, "draw_line_segments", wraps=overlays.draw_line_segments) as painted:
            image = overlays.render_comment_overlay({
                "width": COMMENT_W, "height": height, "comment": body, "commentHighlights": highlights,
            })
        return image.convert("RGB"), [call.args for call in painted.call_args_list]

    def test_cards_keep_full_copy_regular_type_and_top_alignment(self):
        sentence = "窗口期压缩后，等待上线的观众会重新衡量票价。"
        regular = overlays.get_font(36, bold=False)
        for length in (24, 145, 185):
            body = (sentence * 10)[:length]
            with self.subTest(length=length):
                image, lines = self.render(body)
                self.assertEqual("".join(overlays.line_text(line[1]) for line in lines), body)
                size = lines[0][4].size
                self.assertIn(size, range(33, 37))
                if length <= 145:
                    self.assertEqual(size, 36)
                self.assertEqual({(line[4].size, line[4].getname()) for line in lines},
                                 {(size, regular.getname())})
                bounds = image.crop((0, COMMENT_BODY_TOP, COMMENT_W, COMMENT_H)).getbbox()
                self.assertGreaterEqual(bounds[0], 58)
                self.assertLessEqual(bounds[2], COMMENT_W - 58)
                self.assertIn(bounds[1], range(4))
                self.assertLessEqual(COMMENT_BODY_TOP + bounds[3], COMMENT_H - 18)
                boxes = [line[0].textbbox((0, 0), overlays.line_text(line[1]),
                                          font=line[4], anchor="ls") for line in lines]
                block_height = max(box[3] for box in boxes) - min(box[1] for box in boxes)
                baselines = [line[3] - box[1] for line, box in zip(lines, boxes)]
                for first, second in zip(baselines, baselines[1:]):
                    self.assertEqual(second - first - block_height, round(size * 0.29))

    def test_emphasis_changes_only_color_across_line_breaks(self):
        body = "观" * 24 + "周末票价" + "值不值得等到线上再看？"
        plain, _ = self.render(body)
        accented, lines = self.render(body, ["周末票价"])
        self.assertIsNotNone(ImageChops.subtract(plain.getchannel("R"), plain.getchannel("B"))
                             .crop((0, 0, COMMENT_W, COMMENT_BODY_TOP)).getbbox())
        self.assertIsNone(ImageChops.subtract(plain.getchannel("R"), plain.getchannel("B"))
                          .crop((0, COMMENT_BODY_TOP, COMMENT_W, COMMENT_H)).getbbox())
        colored_lines = [
            line for line in lines if any(overlays.is_highlighted(i, line[6]) for _, i in line[1])
        ]
        self.assertEqual(len(colored_lines), 2)
        # Both colors have the same red channel. Identical red ink across
        # every pixel verifies that highlighting did not move or embolden a glyph.
        self.assertIsNone(ImageChops.difference(plain.getchannel("R"), accented.getchannel("R")).getbbox())
        diff = ImageChops.difference(plain, accented).getbbox()
        self.assertGreaterEqual(diff[1], COMMENT_BODY_TOP)
        self.assertGreater(ImageChops.subtract(accented.getchannel("R"),
                                               accented.getchannel("B")).crop(diff).getextrema()[1], 150)

    def test_old_multiline_comment_and_narrow_overlay_retain_the_last_character(self):
        body = "旧片进入Prime\nVideo之后。\n订阅价格影响观众选择。" * 15 + "末"
        expected = body.replace("Prime\nVideo", "Prime Video").replace("\n", "")
        for height, prefix in ((COMMENT_H, ""), (196, "KC评论：")):
            with self.subTest(height=height):
                image, lines = self.render("KC点评：" + body, ["末"], height)
                drawn = "".join(overlays.line_text(line[1]) for line in lines)
                self.assertEqual(drawn.replace(" ", ""), (prefix + expected).replace(" ", ""))
                self.assertLess(lines[0][4].size, 36)
                self.assertEqual(len({id(line[4]) for line in lines}), 1)
                last_top = lines[-1][3]
                last_line = image.crop((0, last_top, COMMENT_W, height))
                self.assertIsNotNone(ImageChops.subtract(last_line.getchannel("R"),
                                                         last_line.getchannel("B")).getbbox())
                self.assertLessEqual(last_top + last_line.getbbox()[3], height - 10)


if __name__ == "__main__":
    unittest.main()
