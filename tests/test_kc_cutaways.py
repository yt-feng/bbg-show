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
    def test_sentence_aware_rhythm_keeps_the_opening_and_the_close(self):
        self.assertEqual(list(inserts.insert_windows(8)), [])
        passages = [(0, 5.2, {}), (5.2, 11.4, {}), (11.4, 14.2, {}), (14.2, 24, {})]
        self.assertEqual(list(inserts.insert_windows(24, passages)), [(5.2, 8), (11.4, 14.2), (17.4, 20.4)])
        windows = list(inserts.insert_windows(600))
        self.assertGreater(len(windows), 90)
        self.assertTrue(all(2.599 < end - start < 3.001 for start, end in windows))
        self.assertTrue(all(5 <= after[0] - before[0] <= 7 for before, after in zip(windows, windows[1:])))
        self.assertGreaterEqual(600 - windows[-1][1], 3.2)

    def test_plan_relative_slot_image_and_topic_then_analysis(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            work = folder / "work"
            work.mkdir()
            Image.new("RGB", (20, 10), "magenta").save(folder / "custom.png")
            card = {"start": 9, "end": 23, "comment": "观察上游库存和下游交付。",
                    "visual_pair": {"left": "上游库存", "right": "下游交付", "relation": "观察"}}
            clip = {"start": 120, "end": 143, "title": "本期访谈", "kc_commentary": {"cards": [card]},
                    "cutaway_images": [{"slot": 1, "path": "custom.png", "credit": "AI 生成示意图"}]}
            passages = [(0, 4, {"zh": "开场"}), (4, 10.2, {"zh": "话题"}),
                        (10.2, 21, {"zh": "半导体厂商", "en": "chipmaker"})]
            with patch.object(inserts, "photo_panel", wraps=inserts.photo_panel) as photo, patch.object(
                inserts, "comparison_panel", wraps=inserts.comparison_panel,
            ) as diagram:
                layers = inserts.render_cutaways(clip, work, folder, passages, str)
            self.assertEqual([call.args[0].name for call in photo.call_args_list], ["custom.png", "chips.jpg"])
            diagram.assert_called_once_with("上游库存", "下游交付", "观察")
            self.assertEqual([(a, b) for _, a, b, _ in layers], [(4, 6.8), (10.2, 12.8), (16.2, 19.2)])
            for path, _, _, y in layers:
                with Image.open(path) as img:
                    self.assertEqual((y, img.size), (render.MAIN_Y, (render.OUT_W, render.MAIN_H)))
            with Image.open(layers[0][0]) as img:
                self.assertEqual(img.getcolors(), [(render.OUT_W * render.MAIN_H, (255, 0, 255))])

    def test_time_pinned_older_plans_and_fresh_graphics(self):
        pin = {"start": 60, "path": "cinema.jpg"}
        cues = inserts.scheduled_cutaways(90, [], [pin])
        self.assertIn((60, 63, pin), cues)
        self.assertTrue(all(a[1] < b[0] for a, b in zip(cues, cues[1:])))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            card = {"start": 0, "end": 28, "comment": "合同约定交货期为两周。供应商与客户直接确认。",
                    "visual_pair": {"left": "供应商", "right": "客户", "relation": "观察"}}
            clip = {"start": 0, "end": 28, "kc_commentary": {"cards": [card]}}
            with patch.object(inserts, "metric_panel", wraps=inserts.metric_panel) as metric, patch.object(
                inserts, "comparison_panel", wraps=inserts.comparison_panel,
            ) as contrast:
                layers = inserts.render_cutaways(clip, folder, folder, [], str)
            metric.assert_called_once_with("两周", "合同约定交货期为两周", "KC 观察中的数字")
            contrast.assert_called_once()
            self.assertEqual(len(layers), 2)

    def test_metric_keeps_sign_range_and_qualifier(self):
        for text, expected in [
            ("同比变化为−1.5%", "−1.5%"), ("区间预计为3–5%", "3–5%"),
            ("成本不超过8万元", "不超过8万元"), ("新片定于11月18日上线", "11月18日"),
        ]:
            self.assertEqual(inserts.METRIC.search(text).group(), expected)

    def test_old_subtitle_comments_still_supply_editorial_evidence(self):
        clip = {"start": 0, "end": 13, "subtitle_comments": [
            {"subtitle_index": 2, "comment": "KC评论：首次回应约八秒，门店还需要人工核对。"},
        ]}
        subtitles = [(0, 4, {"index": 1}), (4, 9, {"index": 2, "zh": "这次点单等了一会儿。"})]
        with tempfile.TemporaryDirectory() as tmp, patch.object(inserts, "metric_panel", wraps=inserts.metric_panel) as metric:
            folder = Path(tmp)
            layers = inserts.render_cutaways(clip, folder, folder, subtitles, str)
        self.assertEqual(len(layers), 1)
        metric.assert_called_once_with("约八秒", "首次回应约八秒", "KC 观察中的数字")

    def test_local_actions_beat_the_broader_commentary_during_cooldown(self):
        clip = {"start": 0, "end": 18, "kc_commentary": {"cards": [
            {"start": 0, "end": 18, "comment": "影院要为新片排片，再加场。"},
        ]}}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for speech, expected in [
                ("你还记得以前怎么倒带吗？", ["rewind.jpg", "rental.jpg"]),
                ("百视达当年的做法已成过去，如今电影公司按当地情况排片。", ["returns.jpg", "screen_booking.jpg"]),
            ]:
                with self.subTest(speech=speech), patch.object(inserts, "photo_panel", wraps=inserts.photo_panel) as photo:
                    inserts.render_cutaways(clip, folder, folder, [(0, 4, {}), (4, 15, {"zh": speech})], str)
                    self.assertEqual([call.args[0].name for call in photo.call_args_list], expected)

    def test_football_screen_images_require_both_topics_in_current_passage(self):
        examples = [
            ("新电影首映", "这部动画片在院线取得出色票房。", "projection.jpg"),
            ("流媒体的新剧", "这部纪录片由流媒体平台发行。", "home_catalogue.jpg"),
            ("足球转播", "英超足球正在流媒体平台转播。", None),
            ("NFL 与流媒体", "两家公司宣布续订纪录片。", None),
            ("本周比赛", "美式橄榄球赛季进入尾声。", None),
            ("新片上映", "美式橄榄球纪录片吸引了观众走进影院。", "cinema.jpg"),
            ("体育版权", "The NFL signed with a streaming service.", "streaming.jpg"),
            ("转播收入", "今年NFL赛事改由流媒体播出。", "streaming.jpg"),
            ("体育转播", "解说员准备讲解这场美式橄榄球赛。", "football_booth.jpg"),
            ("交通出行", "今年高铁票预售提前，许多家长正准备买票。", None),
            ("软件升级", "平台缩短了软件发行窗口。", None),
            ("影市", "这部电影要加场，经理得重新排片。", "screen_booking.jpg"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for title, speech, expected in examples:
                with self.subTest(title=title), patch.object(inserts, "photo_panel", wraps=inserts.photo_panel) as photo:
                    inserts.render_cutaways({"start": 0, "end": 13, "title": title}, folder, folder,
                                            [(0, 4, {"zh": "开场"}), (4, 8, {"zh": speech})], str)
                    chosen = photo.call_args.args[0].name if photo.called else None
                    self.assertEqual(chosen, expected)

    def test_market_participants_and_physical_shoppers_get_different_images(self):
        cases = [
            ("本地和国际，以及零售和机构。", "as well as retail and institutional", "散户申赎与机构申购。", "markets.jpg"),
            ("本地和国际，以及零售和机构。", "as well as retail and institutional", "", None),
            ("更多人定期定额买入ETF。", "", "", "markets.jpg"),
            ("", "Demand for ETFs grew.", "", "markets.jpg"),
            ("主权基金与养老基金", "", "", "markets.jpg"),
            ("基金定投的持有人", "", "", "markets.jpg"),
            ("超市购物支出增加。", "Retail sales at grocery stores rose.", "", "retail.jpg"),
            ("争取市场份额。", "maintaining market share", "", None),
            ("", "Netflix increased its market share.", "", None),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for zh, en, comment, expected in cases:
                clip = {"start": 0, "end": 13, "kc_commentary": {"cards": [
                    {"start": 0, "end": 13, "comment": comment},
                ]}}
                with self.subTest(zh=zh, en=en, comment=comment), patch.object(inserts, "photo_panel", wraps=inserts.photo_panel) as photo:
                    inserts.render_cutaways(clip, folder, folder, [(0, 4, {}), (4, 9, {"zh": zh, "en": en})], str)
                    self.assertEqual(photo.call_args.args[0].name if photo.called else None, expected)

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
