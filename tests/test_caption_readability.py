from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kc_layout as layout
import render_clips_linux as renderer
import render_overlays_pillow as overlay


class CaptionReadabilityTests(unittest.TestCase):
    def cue(self):
        return dict(width=layout.CAPTION_W, height=layout.CAPTION_H,
                    zh="利率回落后，企业融资成本下降。", en="Lower rates have reduced borrowing costs.",
                    zhHighlights=["融资成本"], enHighlights=["borrowing costs"])

    def test_short_pair_is_large_bold_and_inside_the_band(self):
        cue = self.cue()
        with patch.object(overlay, "draw_line_segments", wraps=overlay.draw_line_segments) as draw:
            image = overlay.render_subtitle_overlay(cue)
        self.assertEqual([call.args[4].size for call in draw.call_args_list], [50, 38])
        self.assertTrue(all(call.args[6] for call in draw.call_args_list))
        self.assertEqual(draw.call_args_list[1].args[4].getname(), overlay.get_font(38, True).getname())
        left, top, right, bottom = image.convert("L").getbbox()
        self.assertGreater(left, 50)
        self.assertLess(right, layout.OUT_W - 50)
        self.assertGreaterEqual(top, 9)
        self.assertLessEqual(bottom, layout.CAPTION_H - 9)

    def test_dense_pair_has_continuous_timing_and_complete_highlights(self):
        cue = self.cue()
        cue.update(zh=cue["zh"] * 6, en=" ".join([cue["en"]] * 6))
        pages = list(overlay.caption_pages(cue, 3, 23))
        self.assertGreater(len(pages), 1)
        cursor = 3
        for page, start, end in pages:
            self.assertEqual(start, cursor)
            self.assertGreaterEqual(end - start, 1.69)
            cursor = end
            self.assertTrue(page["zh"] and page["en"])
            self.assertLessEqual(overlay.caption_layout(page, 44)[1], layout.CAPTION_H - 20)
        self.assertEqual(cursor, 23)
        self.assertEqual("".join(p["zh"] for p, _, _ in pages), cue["zh"])
        self.assertEqual(" ".join(p["en"] for p, _, _ in pages), cue["en"])
        for key in ("zh", "en"):
            phrase = cue[key + "Highlights"][0]
            self.assertEqual(sum(p[key].count(phrase) for p, _, _ in pages), 6)
        self.assertEqual(list(overlay.caption_pages(cue, 0, 2)), [(cue, 0, 2)])

    def test_paging_does_not_split_the_comment_or_change_the_video_window(self):
        cue = self.cue()
        clip = dict(start=0, end=18, title="利率变化", subtitles=[
            dict(index=1, start=0, end=18, zh=cue["zh"] * 5, en=(cue["en"] + " ") * 5)],
            subtitle_comments=[dict(subtitle_index=1, comment="融资成本随利率下降。")])
        with tempfile.TemporaryDirectory() as tmp, patch.object(renderer, "run_render_command"):
            _, layers = renderer.render_overlay_images(Path("renderer"), Path(tmp), clip)
            jobs = json.loads((Path(tmp) / "overlay_batch.json").read_text())["jobs"]
        captions = [layer for layer in layers if layer[3] == layout.CAPTION_Y]
        self.assertGreater(len(captions), 1)
        self.assertEqual(len({p for p, *_ in captions}), len(captions))
        self.assertEqual([(a, b) for _, a, b, y in layers if y == layout.COMMENT_Y], [(0, 18)])
        self.assertEqual(sum(j["kind"] == "subtitle" for j in jobs), len(captions))
        self.assertEqual(layout.MAIN_H * 5, layout.OUT_H * 2)
