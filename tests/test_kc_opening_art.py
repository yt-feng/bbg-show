"""Exercise the first frame, timed freeze and subject-specific opening graphics."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kc_opening_art as art


class OpeningArtTests(unittest.TestCase):
    def setUp(self):
        self.first = Image.new("RGB", (1080, 1920), "#ff0000")
        d = ImageDraw.Draw(self.first)
        d.rectangle((0, 420, 1079, 1097), fill="#113355")
        d.rectangle((24, 433, 280, 741), fill="#999999")
        self.copy = {
            "headline": "2,800家银行如何联手反诈？",
            "phrases": ["几笔看似无关的转账，", "可能都流向了", "同一个账户。"],
            "labels": ["甲银行", "乙银行", "丙银行"],
            "detail": "比对收款人，找出跨行交易的联系。",
            "kind": "banks", "series": "彭博周末", "speaker": "Adena Friedman",
            "credit": "参考资料：彭博",
        }

    def background(self, **overrides):
        with patch.object(art.subprocess, "check_output", return_value=self.first.tobytes()):
            return art.background(Path("archived.mp4"), dict(self.copy, **overrides))

    def test_only_first_frame_inset_and_short_dissolve(self):
        base = self.background()
        expected = self.first.crop((0, 420, 1080, 1098)).resize((540, 339), Image.Resampling.LANCZOS)
        seen = [art.opening_frame(base, t, [1.7, 3.0]).crop((476, 392, 1016, 731))
                for t in (0, 1.09, 1.25, 1.40, 3.50)]
        self.assertEqual(seen[0], expected)
        self.assertEqual(seen[1], expected)
        self.assertNotEqual(seen[2], expected)
        self.assertNotEqual(seen[2], seen[3])
        self.assertNotEqual(seen[3], expected)
        self.assertEqual(seen[3], seen[4])

    def test_graphic_and_timed_caption_start_at_zero_for_each_kind(self):
        for kind in ("banks", "focus", "flow", "compare"):
            with self.subTest(kind=kind):
                base = self.background(kind=kind, speaker="")
                frames = [art.opening_frame(base, t, [1.5, 2.8]) for t in (0, 1.9, 3.1)]
                self.assertEqual((frames[0].size, frames[0].mode), ((1080, 1920), "RGB"))
                for region in ((64, 780, 1016, 1540), (64, 1573, 1016, 1777)):
                    stages = [frame.crop(region) for frame in frames]
                    self.assertGreater(stages[0].convert("L").getextrema()[1], 180)
                    self.assertNotEqual(stages[0], stages[1])
                    self.assertNotEqual(stages[1], stages[2])

    def test_legacy_credits_and_series_have_no_pixels_in_the_opener(self):
        original = self.background()
        alternate = self.background(series="彭博精选", credit="参考资料：ARK Invest")
        for t in (0, 1.2, 2, 3.6):
            frame = art.opening_frame(original, t, [1.8, 2.9])
            self.assertEqual(frame, art.opening_frame(alternate, t, [1.8, 2.9]))
            for box in ((500, 135, 1040, 223), (0, 1798, 1080, 1920)):
                crop = frame.crop(box)
                self.assertEqual(crop, Image.new("RGB", crop.size, art.INK))

    def test_only_topic_terms_appear_on_focus_and_flow_diagrams(self):
        labels = ["支出总额", "可选消费占比", "支出结构"]
        for kind in ("focus", "flow"):
            base = self.background(kind=kind, labels=labels, headline="消费支出")
            for t in (0, 1.9, 3.1):
                with self.subTest(kind=kind, t=t), patch.object(art, "_label", wraps=art._label) as draw:
                    art.opening_frame(base, t, [1.5, 2.8])
                    self.assertEqual([c.args[3] for c in draw.call_args_list], labels)

    def test_topic_symbol_is_stable_across_narration_and_distinct_by_subject(self):
        icons = set()
        for term in ("消费支出", "芯片", "住宅", "利率", "产能", "关税", "观点"):
            base = self.background(kind="focus", headline=term, labels=[term, "市场", "需求"], detail="分析市场需求变化")
            shots = [art.opening_frame(base, t, [1.5, 2.8]).crop((50, 960, 376, 1360))
                     for t in (0, 1.9, 3.1)]
            self.assertEqual(shots[0], shots[1])
            self.assertEqual(shots[1], shots[2])
            self.assertGreater(shots[0].convert("L").getextrema()[1], 180)
            icons.add(shots[0].tobytes())
        self.assertEqual(len(icons), 7)

    def test_long_copy_keeps_horizontal_text_margins_and_complete_words(self):
        detail = "海外工厂投产前要先承担设备采购与安装成本。"
        base = self.background(kind="flow", labels=["建厂前期投入额", "安装设备的成本", "海外工厂的产能"],
                               detail=detail, headline="海外建厂的前期投入需要多长时间收回",
                               phrases=["工厂建成后需要多久才能回本，", "取决于订单", "能否填满新增的产能。"])
        lines = art._detail_lines(ImageDraw.Draw(base.background), detail, [])
        self.assertEqual("".join(lines), detail)
        self.assertLessEqual(len(lines), 3)
        frame = art.opening_frame(base, 0, [2.3, 3.2])
        bounds = ImageChops.difference(frame, Image.new("RGB", frame.size, art.INK)).getbbox()
        self.assertGreater(bounds[0], 35)
        self.assertLess(bounds[2], 1045)


if __name__ == "__main__":
    unittest.main()
