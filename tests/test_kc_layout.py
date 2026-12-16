from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kc_layout as layout
import render_clips_linux as renderer
import render_overlays_pillow as overlays


class KCLayoutTests(unittest.TestCase):
    def test_full_width_editorial_bands_meet_requested_proportions(self):
        # The encoded 4:2:0 interview and insert window share chroma boundaries.
        for edge in (layout.MAIN_Y, layout.MAIN_H, layout.PANEL_Y, layout.OUT_W):
            self.assertEqual(edge % 2, 0)
        self.assertEqual(layout.COMMENT_W, layout.OUT_W)
        self.assertEqual(layout.CAPTION_W, layout.OUT_W)
        self.assertEqual(layout.CAPTION_Y + layout.CAPTION_H, layout.COMMENT_Y)
        self.assertEqual(layout.COMMENT_Y + layout.COMMENT_H, layout.FOOTER_Y)
        self.assertGreaterEqual(layout.MAIN_H * 5, layout.OUT_H * 2)
        static = overlays.render_static_overlay({"width": layout.OUT_W, "height": layout.OUT_H})
        self.assertEqual(static.crop((0, layout.MAIN_Y, layout.OUT_W, layout.PANEL_Y)).getchannel("A").getextrema(), (0, 0))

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
        self.assertEqual(overlays.cover_titles("彭博调查显示票房回升", []), ("", "调查显示票房回升"))
        self.assertEqual(overlays.cover_titles(title, [title], "CNN记者张明"), ("CNN记者张明", title))
        self.assertEqual(overlays.cover_titles("铜价11月承压", ["铜市场", "11月铜价承压"], "Bloomberg"),
                         ("", "铜价11月承压"))
        for name in ("迈克尔·彭博", "迈克尔 · 彭博"):
            self.assertEqual(overlays.cover_titles(title, [name, title]), ("迈克尔·彭博", title))

    def test_source_placeholders_and_badges_do_not_replace_the_topic_or_guest(self):
        for source in ("【彭博周末】", "彭博中国秀", "彭博精选", "Bloomberg interview",
                       "Bloomberg Top", "Bloomberg TV", "Bloomberg Intelligence"):
            with self.subTest(source=source):
                self.assertEqual(overlays.strip_program_credit(source), "")
                self.assertEqual(overlays.cover_titles("降息还要等多久？", [], source), ("", "降息还要等多久？"))
        for text in ("迈克尔·彭博提出新计划",
                     "彭博指数走势如何？", "Bloomberg Intelligence estimates 5% growth"):
            self.assertEqual(overlays.strip_program_credit(text), text)
        self.assertEqual(overlays.strip_program_credit("据彭博社报道，票房回升"), "据报道，票房回升")
        self.assertEqual(overlays.strip_program_credit("编制名单时，彭博智库特别关注技术变化。"),
                         "编制名单时，研究团队特别关注技术变化。")
        self.assertEqual(overlays.strip_program_credit("彭博社记者张明"), "记者张明")
        self.assertEqual(overlays.strip_program_credit("张明【彭博周末】"), "张明")

    def test_archived_weekend_badges_render_exactly_like_plain_guest_and_topic(self):
        headline = "比亚迪全球扩张，本土竞争激烈如何破局？"
        job = {"width": layout.OUT_W, "height": layout.OUT_H, "title": headline, "speaker": "Tim Craighead",
               "sourceCredit": "彭博社", "openingCredit": "参考资料：彭博"}
        marked = {**job, "title": "【彭博周末】彭博智库Tim：" + headline,
                  "speaker": "Tim Craighead ｜ Bloomberg TV",
                  "titleLines": ["彭博智库Tim", "比亚迪全球扩张", "本土竞争激烈如何破局"]}
        # Both pixels in the title band and the source credit in the footer should match.
        self.assertEqual(overlays.render_static_overlay(marked), overlays.render_static_overlay(job))
        comment = "比亚迪转向海外本地化建厂，运输成本和交货期随之变化。"
        self.assertEqual(overlays.render_comment_overlay(dict(job, comment="KC评论：【彭博周末】" + comment)),
                         overlays.render_comment_overlay(dict(job, comment=comment)))

    def test_cover_prefers_two_short_verbatim_highlights_as_in_the_reference(self):
        reference = "华泰证券黄洁：中国企业出海，这次有何不同？"
        self.assertEqual(overlays.cover_highlights(reference, ["出海", "不同"]), ["出海", "不同"])
        title = "多数押注失效：瑞银却说AI需求没变，资本开支耐久性疑问何解？"
        accents = overlays.cover_highlights(title, ["多数押注失效", "AI需求没变", "资本开支耐久性疑问何解？"])
        self.assertGreaterEqual(len(accents), 1)
        self.assertLessEqual(len(accents), 2)
        self.assertTrue(all(a in title for a in accents))
        self.assertLessEqual(sum(title.count(a) * len(a) for a in accents), len(title) * 0.32)

    def test_title_hook_keeps_the_guest_and_both_render_paths_use_the_same_safe_area(self):
        title = "台湾50不只散户买：元大投信跑六地，主权产品能加仓吗？"
        self.assertEqual(overlays.cover_titles(title, ["台湾50不只散户买", "元大投信跑六地"], "Julian"),
                         ("Julian", title))
        for function, args in ((renderer.build_filter_complex, {"duration": 1}), (
                renderer.build_video_piece_filter, {"piece_start": 0, "piece_duration": 1})):
            graph = function(**args, timed_overlays=[], bloomberg_source=True)
            self.assertIn("ih*0.68", graph)
            self.assertIn("ih*116/1080", graph)
            self.assertNotIn("ih*0.68", function(**args, timed_overlays=[]))

    def test_title_safe_area_and_ink_centering_for_each_line_and_guest(self):
        # A smaller configured margin must fail even if all text obeys it.
        phone_clearance = 160
        self.assertGreaterEqual(layout.TITLE_SAFE_TOP, phone_clearance)
        for title, guest, min_size, line_count in (
            ("资金从哪里来？", "Julian", 130, 1),
            ("华泰证券黄洁：中国企业出海，这次有何不同？", "Jain Huang", 92, (2, 3)),
            ("外部限制加码：芯片国产替代反成亮点，舒畅点出科技支撑", "Chang Shu", 82, (2, 3)),
            ("新片很快就能在家看，谁还会买票？", "Caleb Silver", 102, 2),
            ("台湾50不只散户买：元大投信跑六地，主权产品能加仓吗？", "Julian", 82, (2, 3)),
            ("eBay用AI防假货：已鉴定超2000万件，买家还会绕开平台私下交易吗？", "Jamie Iannone", 60, (2, 3)),
            ("国际市场的资金流向何处，现在企业又是如何应对变化，个人客户接下来最关心什么？",
             "Julian", 60, 3),
            ("这个故事在不同市场有不同版本，当地如何回应公众的问题？" * 4,
             "Alexandra Catherine Montgomery-Sánchez · 亚太区长期策略研究负责人兼市场分析师", 20, 3),
        ):
            with self.subTest(title=title):
                image = Image.new("RGBA", (layout.OUT_W, layout.MAIN_Y), overlays.BLACK)
                with patch.object(overlays, "draw_line_segments", wraps=overlays.draw_line_segments) as draw:
                    overlays.draw_cover_title(image, title, guest, ["新片", "元大投信"])
                ink = image.convert("L")
                self.assertIsNone(ink.crop((0, 0, image.width, layout.TITLE_SAFE_TOP)).getbbox())
                headline = [c for c in draw.call_args_list if c.args[5] == overlays.WHITE]
                self.assertIn(len(headline), line_count if isinstance(line_count, tuple) else (line_count,))
                self.assertGreaterEqual(headline[0].args[4].size, min_size)
                if title.startswith("国际市场"):
                    self.assertTrue(all(overlays.line_text(c.args[1]).endswith("，") for c in headline[:-1]))
                by_color = {}
                previous_bottom = 0
                for call in draw.call_args_list:
                    brush, chars, _, y, font, color, *_ = call.args
                    text = overlays.line_text(chars)
                    by_color[color] = by_color.get(color, "") + text
                    bottom = y + overlays.measured_line_height(brush, text, font)
                    self.assertGreater(y, previous_bottom)
                    self.assertLessEqual(bottom, layout.MAIN_Y - 5)
                    left, _, right, _ = ink.crop((0, y, image.width, bottom)).getbbox()
                    self.assertAlmostEqual((left + right) / 2, image.width / 2, delta=2)
                    previous_bottom = bottom
                self.assertEqual(by_color[overlays.WHITE].replace(" ", ""), title.replace(" ", ""))
                self.assertEqual(by_color[overlays.SOFT_WHITE].replace(" ", ""), guest.replace(" ", ""))

    def test_footer_has_one_centered_cta_and_includes_sources_in_legal_text(self):
        domains = ["a-long-research-host.example.ai", "a-second-publisher.example.edu"]
        with patch.object(overlays, "draw_wrapped_text_with_highlights") as draw:
            image = overlays.render_static_overlay({
                "width": layout.OUT_W, "height": layout.OUT_H, "sourceCredit": "彭博社",
                "referenceDomains": domains, "watermark": "旧版额外署名",
            })
        cta, footer = draw.call_args_list
        self.assertEqual(cta.args[1], "关注「KC桌面」，追踪国际热点")
        self.assertEqual(cta.args[6], 50)
        self.assertTrue(cta.kwargs["centered"])
        self.assertEqual(2 * cta.args[2] + cta.args[4], layout.OUT_W)
        self.assertGreaterEqual(footer.args[3] - (cta.args[3] + cta.args[5]), 8)
        self.assertIn(overlays.DEFAULT_DISCLAIMER, footer.args[1])
        self.assertNotIn("参考资料：彭博", footer.args[1])
        for fragment in ("原片来源：彭博社", *domains, "AI辅助生成"):
            self.assertIn(fragment, footer.args[1])
        self.assertEqual(image.getpixel((0, layout.FOOTER_Y)), overlays.BLACK)
        self.assertEqual(footer.kwargs["color"], overlays.MUTED)

    def test_new_footer_names_publisher_once_and_fits_with_the_cited_domains(self):
        domains = [f"research-publisher-{i}.example.org" for i in range(8)]
        for publisher, expected in [("彭博社", "参考资料：彭博"), ("Bloomberg", "参考资料：彭博"),
                                    ("ARK Invest", "参考资料：ARK Invest"), ("CNN", "参考资料：CNN")]:
            with self.subTest(publisher=publisher), patch.object(
                overlays, "draw_line_segments", wraps=overlays.draw_line_segments
            ) as draw:
                credit = layout.reference_credit(publisher)
                self.assertEqual(credit, expected)
                image = overlays.render_static_overlay({
                    "width": layout.OUT_W, "height": layout.OUT_H, "sourceCredit": publisher,
                    "openingCredit": credit, "referenceDomains": [*domains, domains[0]],
                })
                lines = [call.args for call in draw.call_args_list if call.args[5] == overlays.MUTED]
                self.assertTrue(overlays.line_text(lines[0][1]).startswith(expected))
                text = "".join(overlays.line_text(line[1]) for line in lines)
                self.assertNotIn("原片来源", text)
                self.assertNotRegex(text, r"[【】\[\]]")
                for fragment in (expected, "参考资料", *domains, overlays.DEFAULT_DISCLAIMER, "AI辅助生成"):
                    self.assertEqual(text.count(fragment), 1)
                self.assertGreaterEqual(lines[0][3], layout.FOOTER_Y + 63)
                last = lines[-1]
                bottom = last[3] + overlays.measured_line_height(last[0], overlays.line_text(last[1]), last[4])
                self.assertLessEqual(bottom, image.height - 4)

    def test_new_footer_preserves_a_different_source_and_existing_credit(self):
        self.assertEqual(layout.reference_credit(""), "")
        with patch.object(overlays, "draw_wrapped_text_with_highlights") as draw:
            overlays.render_static_overlay({
                "width": layout.OUT_W, "height": layout.OUT_H, "sourceCredit": "CNN",
                "openingCredit": "参考资料：彭博", "referenceDomains": ["example.org"],
                "disclaimer": "参考资料：彭博。部分内容由AI辅助生成。",
            })
        text = draw.call_args.args[1]
        for fragment in ("原片来源：CNN", "参考资料：彭博", "AI辅助生成", "example.org"):
            self.assertEqual(text.count(fragment), 1)

    def test_only_cited_publishers_are_in_the_static_footer_and_never_in_comment_jobs(self):
        clip = {"start": 0, "end": 3, "title": "题目", "source_url": "https://www.bloomberg.com/video",
                "kc_commentary": {"sources": [
                    {"id": "used", "url": "https://research.example.org/study"},
                    {"id": "other", "url": "https://research.example.org/data"},
                    {"id": "unused", "url": "https://unrelated.example.org/"},
                ], "cards": [{"start": 0, "end": 3, "comment": "评论", "evidence": [
                    {"source_id": "used"}, {"source_id": "other"},
                ]}]}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(renderer, "run_render_command"):
            renderer.render_overlay_images(Path("renderer"), Path(tmp), clip)
            jobs = json.loads((Path(tmp) / "overlay_batch.json").read_text())["jobs"]
        self.assertEqual(jobs[0]["sourceCredit"], "彭博社")
        self.assertEqual(jobs[0]["referenceDomains"], ["research.example.org"])
        self.assertNotIn("sourceLabel", jobs[1])
        self.assertNotIn("research.example.org", str(jobs[1]))
        self.assertNotIn("followWithFooter", jobs[1])

    def test_static_footer_pixels_do_not_move_with_comments_or_disappear_in_a_gap(self):
        for domains in ([], ["research-publisher-{}.example.org".format(i) for i in range(8)]):
            static = overlays.render_static_overlay({"width": layout.OUT_W, "height": layout.OUT_H, "cta": "",
                                                     "referenceDomains": domains})
            region = (0, layout.FOOTER_Y, static.width, static.height)
            footer = static.crop(region).convert("RGB")
            self.assertIsNotNone(footer.getbbox())
            for text, height in (("", layout.COMMENT_H), ("这是一句旧评论。", 196),
                                 ("不同市场的需求会影响长期增长。" * 15, layout.COMMENT_H),
                                 ("这份计划来自旧版渲染。", layout.OUT_H - layout.COMMENT_Y)):
                frame = static.copy()
                card = overlays.render_comment_overlay({"width": layout.COMMENT_W, "height": height,
                                                       "comment": text, "followWithFooter": True})
                self.assertLessEqual(card.height, layout.COMMENT_H)
                frame.alpha_composite(card, (0, layout.COMMENT_Y))
                self.assertIsNone(ImageChops.difference(footer, frame.crop(region).convert("RGB")).getbbox())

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
                # Count actual source pixels at both edges, excluding any padded area.
                for edge in (2, layout.OUT_W - 3):
                    for y in (layout.MAIN_Y + 5, layout.PANEL_Y - 6):
                        self.assertGreater(max(image.getpixel((edge, y))[:3]), 100)
                x = layout.OUT_W // 2
                r, g, b = image.convert("RGB").getpixel((x, layout.MAIN_Y + 5))
                self.assertGreater(g, max(r, b) + 100)
                r, g, b = image.convert("RGB").getpixel((x, layout.PANEL_Y - 6))
                self.assertGreater(b, max(r, g) + 100)
            # The analogous Bloomberg source carries its corner bug in the
            # first 116/1080 of the source. Both render routes must trim it.
            source = {"start": 0, "end": 1, "source_url": "https://www.bloomberg.com/videos/x"}
            full_cmd = renderer.build_ffmpeg_command(
                source=work / "source.mp4", clip=source, static_png=overlay,
                timed_overlays=[], output=sample, threads=1,
            )
            piece_cmd = renderer.build_video_piece_command(
                source=work / "source.mp4", clip=source, static_png=overlay, timed_overlays=[],
                piece_start=0, piece_duration=1, output=sample, threads=1,
            )
            for command in (full_cmd, piece_cmd):
                self.assertIn("ih*116/1080", command[command.index("-filter_complex") + 1])
            subprocess.run([
                "ffmpeg", "-y", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                "color=blue:s=320x180,drawbox=y=0:h=18:c=lime:t=fill", "-i", str(overlay),
                "-filter_complex", piece_cmd[piece_cmd.index("-filter_complex") + 1],
                "-map", "[vout]", "-frames:v", "1", str(sample),
            ], check=True, timeout=20)
            with Image.open(sample) as image:
                r, g, b = image.convert("RGB").getpixel((x, layout.MAIN_Y + 5))
                self.assertGreater(b, max(r, g) + 100)
