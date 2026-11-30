import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kc_cutaways as inserts
import render_clips_linux as render


class CutawayTests(unittest.TestCase):
    def test_only_complete_three_second_windows(self):
        self.assertEqual(list(inserts.insert_windows(62.99)), [])
        self.assertEqual(list(inserts.insert_windows(63)), [(60, 63)])
        self.assertEqual(list(inserts.insert_windows(91.3)), [(60, 63), (70, 73), (80, 83)])

    def test_plan_relative_image_and_topic_then_analysis(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            work = folder / "work"
            work.mkdir()
            Image.new("RGB", (20, 10), "magenta").save(folder / "custom.png")
            card = {"start": 69, "end": 91.3, "comment": "观察上游库存和下游交付。",
                    "visual_pair": {"left": "上游库存", "right": "下游交付", "relation": "观察"}}
            clip = {"start": 120, "end": 211.3, "title": "本期访谈", "kc_commentary": {"cards": [card]},
                    "cutaway_images": [{"start": 60, "path": "custom.png", "credit": "定制配图"}]}
            passages = [(69, 86, {"zh": "半导体厂商", "en": "chipmaker"})]
            with patch.object(inserts, "photo_panel", wraps=inserts.photo_panel) as photo, patch.object(
                inserts, "comparison_panel", wraps=inserts.comparison_panel,
            ) as diagram:
                layers = inserts.render_cutaways(clip, work, folder, passages, str)
            self.assertEqual([call.args[0].name for call in photo.call_args_list], ["custom.png", "chips.jpg"])
            diagram.assert_called_once_with("上游库存", "下游交付", "观察")
            self.assertEqual([(a, b) for _, a, b, _ in layers], [(60, 63), (70, 73), (80, 83)])
            for path, _, _, y in layers:
                with Image.open(path) as img:
                    self.assertEqual((y, img.size), (render.MAIN_Y, (render.OUT_W, render.MAIN_H)))
            with Image.open(layers[0][0]) as img:
                self.assertEqual(img.getpixel((10, 10)), (255, 0, 255))

    def test_football_screen_images_require_both_topics_in_current_passage(self):
        examples = [
            ("新电影首映", "这部动画片在院线取得出色票房。", "projection.jpg"),
            ("流媒体的新剧", "这部纪录片由流媒体平台发行。", None),
            ("足球转播", "英超足球正在流媒体平台转播。", None),
            ("NFL 与流媒体", "两家公司宣布续订纪录片。", None),
            ("本周比赛", "美式橄榄球赛季进入尾声。", None),
            ("新片上映", "美式橄榄球纪录片吸引了观众走进影院。", "cinema.jpg"),
            ("体育版权", "The NFL signed with a streaming service.", "streaming.jpg"),
            ("转播收入", "今年NFL赛事改由流媒体播出。", "streaming.jpg"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for title, speech, expected in examples:
                with self.subTest(title=title), patch.object(inserts, "photo_panel", wraps=inserts.photo_panel) as photo:
                    inserts.render_cutaways({"start": 0, "end": 63, "title": title}, folder, folder,
                                            [(60, 63, {"zh": speech})], str)
                    chosen = photo.call_args.args[0].name if photo.called else None
                    self.assertEqual(chosen, expected)

    def test_layers_that_span_a_chunk_boundary_appear_on_both_sides(self):
        cutaway = (Path("insert.png"), 60, 63, render.MAIN_Y)
        comment = (Path("analysis.png"), 57, 78, render.COMMENT_Y)
        captions = [(Path(f"{second}.png"), second, second + 1, render.CAPTION_Y) for second in range(55, 78)]
        layers = [cutaway, comment, *captions]
        pieces = render.build_render_pieces(78, layers)
        self.assertGreater(len([p for p in pieces if cutaway in p[2]]), 1)
        self.assertGreater(len([p for p in pieces if comment in p[2]]), 1)
        for start, end, group in pieces:
            self.assertEqual(set(group), {o for o in layers if o[1] < end and o[2] > start})


if __name__ == "__main__":
    unittest.main()
