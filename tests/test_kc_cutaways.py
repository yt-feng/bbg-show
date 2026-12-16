import sys
import tempfile
import unittest
from pathlib import Path
import os
from unittest.mock import patch

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kc_cutaways as inserts
import render_clips_linux as render


class CutawayTests(unittest.TestCase):
    def test_sentence_aware_rhythm_keeps_the_opening_and_the_close(self):
        self.assertEqual(list(inserts.insert_windows(8)), [])
        passages = [(0, 5.2, {}), (5.2, 10.9, {}), (10.9, 13.7, {}), (13.7, 24, {})]
        self.assertEqual(list(inserts.insert_windows(24, passages)), [(5.2, 8), (10.9, 13.7), (16.4, 19.4)])
        windows = list(inserts.insert_windows(600))
        self.assertGreater(len(windows), 90)
        self.assertTrue(all(2.599 < end - start < 3.001 for start, end in windows))
        self.assertTrue(all(5 <= after[0] - before[0] <= 6 for before, after in zip(windows, windows[1:])))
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
            self.assertEqual([(a, b) for _, a, b, _ in layers], [(4, 6.8), (9.5, 12.1), (15, 18)])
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
            ("市场整体规模1.15万亿新台币", "1.15万亿新台币"), ("受益人数超过200万人", "超过200万人"),
            ("2025年外资持仓市值占比接近五成", "接近五成"),
        ]:
            self.assertEqual(inserts.METRIC.search(text).group(), expected)

    def test_graphics_strip_source_badges_without_touching_interview_cues(self):
        cues = [{"zh": "【彭博周末】供应商交货期为两周。", "en": "The lead time is two weeks."}]
        with patch.object(inserts, "metric_panel") as metric:
            inserts.analysis_panel({}, cues, str, 1, {}, 5)
            metric.assert_called_once_with("两周", "供应商交货期为两周", "发言中的数字")
        self.assertEqual(cues[0]["zh"], "【彭博周末】供应商交货期为两周。")
        card = {"comment": "【彭博周末】客户比较库存和交付。",
                "visual_pair": {"left": "彭博精选｜库存", "right": "交付", "relation": "对照"}}
        with patch.object(inserts, "comparison_panel") as comparison:
            inserts.analysis_panel(card, [], str, 0, {}, 5)
            comparison.assert_called_once_with("库存", "交付", "对照")

    def test_source_questions_and_qualified_judgments_survive_but_unrelated_tags_do_not(self):
        body = "观众比较的不再是“早看还是晚看”，而是“大银幕值不值这张票”。若供应长期不足，交货期才会延长。"
        excerpts = dict(inserts.editorial_excerpts(body))
        self.assertEqual(excerpts["大银幕值不值这张票？"], "KC 提问")
        self.assertEqual(excerpts["若供应长期不足，交货期才会延长"], "KC 判断")
        self.assertNotIn("交货期才会延长", excerpts)
        self.assertNotIn("观众比较的不再是“早看还是晚看”", excerpts)
        with patch.object(inserts, "metric_panel", wraps=inserts.metric_panel) as metric:
            inserts.analysis_panel({"comment": "如果运力不足，交货会延长两周。"}, [], str, 1, {}, 10)
            metric.assert_not_called()
        card = {"comment": "本场嘉宾谈到影院。票房另有报道。", "comment_highlights": ["影院", "票房"],
                "visual_pair": {"left": "影院", "right": "票房", "relation": "观察"}}
        self.assertIsNone(inserts.analysis_panel(card, [], str, 1, {}, 10))

    def test_photo_rich_passages_still_get_text_graphics_every_two_or_three_inserts(self):
        subjects = ["原油", "芯片", "航运", "楼市", "超市", "电网", "生产线", "数据中心", "主权基金"]
        passages = [(0, 4, {})]
        cards = []
        for i, subject in enumerate(subjects):
            start = 4 + i * 5.5
            passages.append((start, start + 5.5, {"zh": subject}))
            cards.append({"start": start, "end": start + 5.5,
                          "comment": f"{subject}的需求取决于交货进度。"})
        clip = {"start": 0, "end": 56, "kc_commentary": {"cards": cards}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(inserts, "photo_panel", wraps=inserts.photo_panel) as photo:
            layers = inserts.render_cutaways(clip, Path(tmp), Path(tmp), passages, str)
            self.assertEqual(len(layers), 9)
            photos = [call.args[0].name for call in photo.call_args_list]
            self.assertEqual(photos, ["energy.jpg", "chips.jpg", "housing.jpg", "grid.jpg",
                                      "factory.jpg", "markets.jpg"])

    def test_multiple_conditions_stay_with_their_conclusion_on_the_card(self):
        for claim in (
            "若这些事件只增加短期情绪波动，不改变企业现金流或监管路径，则对配置的实质影响有限",
            "若CFO三天前对收入确认的解释与后续证词出现口径差异，或公司调整确认政策，则需重估其增长质量",
            "若后续他反复追问“你怎么走到这一步”，而非只确认作品名单，就说明方法在起作用",
        ):
            with self.subTest(claim=claim), patch.object(inserts, "excerpt_panel") as panel:
                inserts.analysis_panel({"comment": claim + "。"}, [], str, 0, {}, 6)
                panel.assert_called_once_with(claim, "KC 判断", 0)

    def test_overlong_conditional_uses_the_next_complete_observation(self):
        long_claim = ("若超大规模资本支出指引继续上调，而高负债AI公司的发债利率不降，"
                      "说明资金正从举债扩张的一方流向现金流更稳的受益者")
        alternative = "债务负担会影响供应商的融资成本"
        with patch.object(inserts, "excerpt_panel") as panel:
            inserts.analysis_panel({"comment": long_claim + "。" + alternative + "。"}, [], str, 0, {}, 6)
            panel.assert_called_once_with(alternative, "KC 观察", 0)
        # A new conditional starts its own branch. Do not borrow its conclusion.
        excerpts = dict(inserts.editorial_excerpts("若需求回升，供应商会增加排班，若订单未到，则维持原有产能。"))
        self.assertIn("若需求回升，供应商会增加排班", excerpts)
        self.assertIn("若订单未到，则维持原有产能", excerpts)

    def test_natural_editorial_prose_yields_complete_contrasts_and_testable_questions(self):
        body = ("这个做法有个代价：数据好不代表有人愿意出门买票。"
                "会员的点击可能来自顺手打开，和专门去影院是两种行为。"
                "要检验这个判断，我会看非球迷中的认知度，以及票房里有多少来自比赛日之外的场次。"
                "热度必然会决定所有场次的票房。")
        excerpts = dict(inserts.editorial_excerpts(body))
        self.assertIn("数据好不代表有人愿意出门买票", excerpts)
        self.assertIn("会员的点击可能来自顺手打开，和专门去影院是两种行为", excerpts)
        self.assertEqual(excerpts["我会看非球迷中的认知度"], "KC 验证线索")
        self.assertEqual(excerpts["票房里有多少来自比赛日之外的场次？"], "KC 提问")
        self.assertNotIn("热度必然会决定所有场次的票房", excerpts)
        self.assertNotIn("这个做法有个代价", excerpts)

    def test_reported_fact_keeps_its_attribution_and_release_timing_keeps_its_subject(self):
        reported = "多家媒体报道亚马逊宣传主要限于周四赛事时段"
        card = {"comment": reported + "。", "evidence": [
            {"claim": "亚马逊宣传主要限于周四赛事时段", "quote": "Reported by multiple outlets.", "source_id": "S1"},
            {"claim": reported, "quote": "Reported by multiple outlets.", "source_id": "S1"},
        ]}
        with patch.object(inserts, "excerpt_panel", wraps=inserts.excerpt_panel) as excerpt:
            inserts.analysis_panel(card, [], str, 0, {}, 10)
        excerpt.assert_called_once_with(reported, "事件背景", 0)
        with patch.object(inserts, "metric_panel", wraps=inserts.metric_panel) as metric:
            inserts.analysis_panel({}, [{"zh": "影片先在院线上映，一周后才在线上推出。"}], str, 1, {}, 10)
        metric.assert_called_once_with("一周", "影片先在院线上映，一周后才在线上推出", "发言中的数字")

    def test_fact_rich_interview_uses_fresh_graphics_in_successive_windows(self):
        comment = "产品规模达到9亿元，参与人数超过20万人。持有人更分散，意味着单一渠道的占比会降低。"
        clip = {"start": 0, "end": 34, "kc_commentary": {"cards": [{"start": 0, "end": 34, "comment": comment}]}}
        passages = [(0, 4, {"zh": "先来看看产品规模。"}),
                    (4, 9.5, {"zh": "P乘以Q等于V，当P上升时，Q会下降。"}),
                    (9.5, 34, {"zh": "接下来看看参与人群。"})]
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            inserts, "metric_panel", wraps=inserts.metric_panel,
        ) as metric, patch.object(inserts, "excerpt_panel", wraps=inserts.excerpt_panel) as excerpt:
            layers = inserts.render_cutaways(clip, Path(tmp), Path(tmp), passages, str)
        self.assertEqual([call.args[:2] for call in metric.call_args_list], [
            ("P × Q = V", "当P上升时，Q会下降"), ("9亿元", "产品规模达到9亿元"), ("超过20万人", "参与人数超过20万人"),
        ])
        excerpt.assert_called_once_with("持有人更分散，意味着单一渠道的占比会降低", "KC 判断", 3)
        self.assertEqual([a for _, a, _, _ in layers], [4, 9.5, 15, 20.5])
        for (_, _, end, _), (_, start, _, _) in zip(layers, layers[1:]):
            self.assertTrue(2 <= start - end <= 3)
        # The next scheduled window has no distinct fact left to illustrate.
        self.assertEqual(len(list(inserts.insert_windows(34, passages))), 5)

    def test_graphics_fill_the_current_interview_window_and_show_the_whole_text(self):
        original = ImageDraw.ImageDraw.text
        painted = []

        def record(draw, xy, text, *args, **kwargs):
            box = draw.textbbox(xy, text, font=kwargs["font"], anchor=kwargs["anchor"])
            painted.append((text, box, kwargs["font"].size))
            return original(draw, xy, text, *args, **kwargs)

        for draw, args in [
            (inserts.excerpt_panel, ("若赛季内该片在Prime的观看集中在开赛前后，说明它承担的是平台拉新", "KC 判断", 0)),
            (inserts.comparison_panel, ("零散份额交易", "定期定额", "对照")),
            (inserts.metric_panel, ("1.15万亿新台币", "0050资产规模达到1.15万亿新台币", "发言中的数字")),
        ]:
            with self.subTest(panel=draw.__name__), patch.object(
                    ImageDraw.ImageDraw, "text", record):
                painted.clear()
                self.assertEqual(draw(*args).size, (render.OUT_W, render.MAIN_H))
                self.assertIn("KC 观察", painted[0][0])
                shown = "".join(text for text, _, _ in painted[1:])
                self.assertEqual(shown, args[0] if draw is inserts.excerpt_panel else args[0] + args[1])
                for _, (x, y, right, bottom), size in painted[1:]:
                    self.assertTrue(0 <= x < right <= render.OUT_W and 52 <= y < bottom <= render.MAIN_H - 10)
                    self.assertGreaterEqual(size, 30)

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

    def test_daily_renderer_uses_reviewed_observations_even_with_a_long_first_cue(self):
        # The enlarged source window must hand off to an opaque observation
        # on the real renderer path, independently of the subtitle/footer layers.
        remarks = ("老城区的商户正在重排送货时段。居民通常只能在傍晚开门收货。"
                   "若商户在中午送货，居民可能需要重新预约。")
        clip = {"start": 90, "end": 120, "subtitles": [{"start": 90, "end": 120, "zh": "社区访谈"}],
                "kc_commentary": {"cards": [{"start": 0, "end": 30, "comment": remarks}]}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(render, "run_render_command"):
            _, layers = render.render_overlay_images(Path("renderer"), Path(tmp), clip)
            cards = [(p, a, b) for p, a, b, y in layers if y == render.MAIN_Y]
            self.assertGreaterEqual(len(cards), 3)
            self.assertLessEqual(cards[0][1], 6)
            for path, start, end in cards:
                with Image.open(path) as image:
                    self.assertEqual((image.size, image.mode), ((render.OUT_W, render.MAIN_H), "RGB"))
                self.assertTrue(2.59 <= end - start <= 3.01)
            self.assertTrue(all(b < c for (_, _, b), (_, c, _) in zip(cards, cards[1:])))
            self.assertIn(render.CAPTION_Y, [layer[3] for layer in layers])
            self.assertIn(render.COMMENT_Y, [layer[3] for layer in layers])

    def test_encoded_check_samples_the_interview_and_rejects_a_blank_panel(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"KC_CUTAWAY_PREVIEW": "1"}):
            directory = Path(tmp)
            path = directory / "cutaway_0001_card.png"
            panel = Image.new("RGB", (render.OUT_W, render.MAIN_H), "#25313d")
            draw = ImageDraw.Draw(panel)
            draw.rectangle((40, 220, 170, 310), fill="white")
            panel.save(path)
            pixels = panel.resize((135, 96), Image.Resampling.BOX).tobytes()
            full = Image.new("RGB", (360, 640), "#848484").tobytes()
            with patch.object(inserts.subprocess, "check_output", side_effect=[pixels, full, full]) as decoder:
                receipt = inserts.verify_cutaways(Path("encoded.mp4"), [(path, 5.0, 8.0, render.MAIN_Y)])
                self.assertEqual((receipt[0]["kind"], receipt[0]["detail_error"]), ("card", 0))
                command = decoder.call_args_list[0].args[0]
                self.assertIn(f"crop={render.OUT_W}:{render.MAIN_H}:0:{render.MAIN_Y}", command[command.index("-vf") + 1])
                self.assertEqual(command[command.index("-ss") + 1], "6.500")
                with Image.open(directory / "cutaway-preview.jpg") as image:
                    self.assertEqual(image.size, (724, 640))
            blank = Image.new("RGB", (135, 96), "#25313d").tobytes()
            with patch.object(inserts.subprocess, "check_output", return_value=blank):
                with self.assertRaisesRegex(ValueError, "Encoded cutaway differs"):
                    inserts.verify_cutaways(Path("encoded.mp4"), [(path, 5.0, 8.0, render.MAIN_Y)])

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
