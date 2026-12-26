"""Production activation, recovery and an offline end-to-end render with a 25 fps source."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import kc_opening as opening
import render_clips_linux as renderer
from PIL import Image
from kc_opening_art import COVER_FILE, LEGACY_COVER_FILE, POSTER_FILE
from kc_layout import (
    CAPTION_Y, COMMENT_Y, COVER_ART_Y, COVER_CAPTION_Y, COVER_DIAGRAM_Y,
    COVER_H, COVER_W, COVER_X, COVER_Y, MAIN_Y, POSTER_SECONDS,
)


class ManualDeepSeekWorkflowTests(unittest.TestCase):
    def test_manual_deepseek_steps_wait_before_starting_the_worker(self):
        for workflow in ("cut-speaker", "render-speaker-full", "extract-speaker",
                         "rerender-published-clips", "test-title-refinement", "test-china-show-overlay"):
            jobs = yaml.safe_load((ROOT / ".github/workflows" / f"{workflow}.yml").read_text())["jobs"]
            self.assertEqual(jobs["offpeak"]["uses"], "./.github/workflows/wait-for-deepseek.yml")
            self.assertNotIn("secrets", jobs["offpeak"])
            for name, job in jobs.items():
                for step in job.get("steps", []):
                    if "DEEPSEEK_API_KEY" not in step.get("env", {}):
                        continue
                    with self.subTest(workflow=workflow, job=name):
                        needs = job.get("needs", [])
                        self.assertIn("offpeak", [needs] if isinstance(needs, str) else needs)
                        # The next peak can start after the worker has begun.
                        self.assertEqual(job.get("timeout-minutes", 360), 360)
                        self.assertGreater(step.get("timeout-minutes", 360), 240)

    def test_rerender_only_skips_the_wait_for_a_fully_reused_batch(self):
        path = ROOT / ".github/workflows/rerender-published-clips.yml"
        jobs = yaml.safe_load(path.read_text())["jobs"]
        self.assertEqual(jobs["offpeak"]["needs"], "selection")
        self.assertEqual(jobs["offpeak"]["if"], "needs.selection.outputs.clips != '[]'")
        self.assertIn("needs.render.result == 'skipped' && needs.selection.outputs.clips == '[]'",
                      jobs["publish"]["if"])


class OpeningTests(unittest.TestCase):
    def test_midpoint_cover_starts_on_dec_27_in_beijing(self):
        midnight = datetime(2026, 12, 26, 16, tzinfo=timezone.utc)
        self.assertFalse(opening.midpoint_cover_enabled(midnight.replace(hour=15, minute=59, second=59)))
        self.assertTrue(opening.midpoint_cover_enabled(midnight))
        legacy = renderer.build_video_piece_filter(
            piece_start=0, piece_duration=4,
            timed_overlays=[(Path(LEGACY_COVER_FILE), 0, 3, COVER_ART_Y)])
        self.assertIn("scale=270:192", legacy)
        self.assertNotIn("[wide_src]", legacy)

    def test_poster_finds_nearby_speaker_and_full_copy_between_inserts(self):
        layers = [(Path("sub"), 21, 47, CAPTION_Y), (Path("kc"), 22, 40, COMMENT_Y),
                  (Path("insert"), 29, 32, MAIN_Y), (Path(COVER_FILE), 0, 3, COVER_ART_Y)]
        self.assertEqual(opening.poster_time(60, layers, [28, 30, 32.05, 33]), 28)
        self.assertLess(opening.poster_time(60, layers), 29)
        self.assertEqual(opening.poster_time(60, layers[:2]), 30)
        self.assertEqual(opening.poster_time(60, layers[:2], [23, 31.5]), 31.5)
        self.assertEqual(opening.poster_time(2, []), 1)

    def test_new_renders_switch_at_midnight_in_shanghai(self):
        midnight = datetime(2026, 12, 13, 16, tzinfo=timezone.utc)
        before = midnight.replace(hour=15, minute=59, second=59)
        with patch.dict(os.environ, KC_OPENING_FROM="2026-12-14", KC_OPENING_SERIES="weekend"):
            self.assertEqual(opening.active_series(before), "")
            self.assertEqual(opening.active_series(midnight), "weekend")
            del os.environ["KC_OPENING_FROM"]
            self.assertEqual(opening.active_series(midnight), "")

    def test_enabled_only_for_the_five_fresh_render_steps(self):
        for name, series in [("daily-china-show", "${{ env.SHOW_TYPE }}"),
                             ("daily-top-videos", "top-videos"), ("daily-ark-invest-videos", "ark-invest"),
                             ("cut-speaker", "speaker"), ("render-speaker-full", "speaker")]:
            workflow = yaml.safe_load((ROOT / ".github/workflows" / f"{name}.yml").read_text())
            steps = [s for j in workflow["jobs"].values() for s in j.get("steps", [])
                     if "KC_OPENING_SERIES" in s.get("env", {})]
            self.assertEqual(len(steps), 1)
            self.assertRegex(steps[0]["run"], r"(render_clips_linux|process_top_videos|process_ark_videos)\.py")
            env = steps[0]["env"]
            self.assertEqual(env["KC_OPENING_FROM"], "2026-12-14")
            self.assertEqual(env["KC_OPENING_SERIES"], series)
            self.assertNotIn("KC_JIANYING_CLIENT", str(workflow))

    def test_actual_publisher_credit_and_audio_filters(self):
        for series in ("china", "weekend", "top-videos"):
            self.assertEqual(opening.configure({}, series)["opening_credit"], "参考资料：彭博")
        self.assertEqual(opening.configure({}, "ark-invest")["opening_credit"], "参考资料：ARK Invest")
        self.assertEqual(opening.configure({"source_publisher": "CNN"}, "top-videos")["opening_credit"],
                         "参考资料：CNN")
        with patch.dict(os.environ, KC_OPENING_URL="https://www.bloomberg.com/videos/"):
            self.assertEqual(opening.configure({}, "speaker")["opening_credit"], "参考资料：彭博")
        self.assertNotIn("afade=t=in", renderer.build_audio_filter(20))
        self.assertNotIn("afade=t=in", renderer.build_filter_complex(20, []))
        self.assertNotIn("afade=t=in", " ".join(renderer.build_audio_command(
            source=Path("in"), output=Path("out"), duration=20, clip={"start": 0, "opening_series": "china"})))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
    def test_live_footage_sound_and_exact_boundary_in_both_encoders(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = root / "source.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25",
                        "-f", "lavfi", "-i", "anoisesrc=sample_rate=48000:seed=7", "-t", "7",
                        "-c:v", "libx264", "-c:a", "aac", str(source)], check=True)
        plan = root / "plan.json"
        clip = {"start": 0, "end": 7, "title": "新厂投产，利润还要等多久？", "title_highlights": ["新厂", "利润"],
                "subtitles": [{"start": 0, "end": 3.2, "zh": "新厂投产之后，产能利用率仍然影响每辆车的成本。",
                               "en": "Capacity utilization still affects the cost of each car."},
                              {"start": 3.2, "end": 7, "zh": "销量得跟上新增产能。",
                               "en": "Sales need to keep pace with capacity."}],
                "subtitle_comments": [{"index": 2, "comment": "销量若跟不上扩产，折旧会推高单车成本。"
                                     "需要比较新增订单和实际交付，才能判断新生产线何时摊薄固定支出。"}]}
        plan.write_text(json.dumps({"show_date": "2025-01-01", "clips": [clip]}))
        argv = ["render_clips_linux.py", "--source", str(source), "--plan", str(plan),
                "--out-dir", str(root/"final"), "--work-dir", str(root/"work")]
        self.enterContext(patch.dict(os.environ, KC_OPENING_FROM="2025-01-02", KC_OPENING_SERIES="weekend",
                                     KC_REQUIRE_EDITORIAL="0", DEEPSEEK_API_KEY=""))
        self.enterContext(patch.object(sys, "argv", argv))
        self.enterContext(patch.object(renderer, "midpoint_cover_enabled", return_value=True))
        folder = root / "work/clip_01"
        for chunked in (False, True):
            with self.subTest(chunked=chunked), \
                    patch.object(renderer, "CHUNKED_SUBTITLE_THRESHOLD", 0 if chunked else 24):
                (folder / "rendered-commentary.json").unlink(missing_ok=True)
                with patch.object(renderer, "render_clip", wraps=renderer.render_clip) as render:
                    renderer.main()
                    renderer.main()
                    render.assert_called_once()
                movie, = (root / "final").glob("*.mp4")
                renderer.validate_video(movie, 7)
                info = json.loads((folder / "rendered-commentary.json").read_text())
                self.assertEqual(info["cutaways"], [])
                # At 25 fps the poster occupies frames 0-2, live opening 3-74.
                # Seeking to 3.5s produces frame 88, the first frame at or after it.
                frames = subprocess.check_output([
                    "ffmpeg", "-v", "error", "-i", str(movie), "-vf",
                    r"select=lte(n\,3)+eq(n\,74)+eq(n\,75)+eq(n\,88)", "-vsync", "0", "-frames:v", "7",
                    "-pix_fmt", "gray", "-f", "rawvideo", "-",
                ])
                *posters, first, last, body, middle = np.frombuffer(
                    frames, np.uint8).reshape(7, 1920, 1080).astype(np.int16)
                cover = np.asarray(Image.open(folder / COVER_FILE).convert("L"), float)
                static = np.asarray(Image.open(folder / "static.png").convert("L"), float)
                for frame in posters:
                    for region in (np.s_[:MAIN_Y], np.s_[MAIN_Y:CAPTION_Y],
                                   np.s_[CAPTION_Y:COMMENT_Y], np.s_[COMMENT_Y:]):
                        self.assertLess(np.abs(frame[region] - middle[region]).mean(), 3)
                    self.assertGreater(np.abs(frame[COMMENT_Y:] - static[COMMENT_Y:]).mean(), 3)
                inset = np.s_[COVER_Y:COVER_Y+COVER_H, COVER_X:COVER_X+COVER_W]
                for frame in (first, last):
                    for region in (np.s_[COVER_DIAGRAM_Y:], np.s_[MAIN_Y:COVER_Y]):
                        self.assertLess(np.abs(frame[region] - cover[region]).mean(), 3)
                    self.assertLess(np.abs(frame[:MAIN_Y] - body[:MAIN_Y]).mean(), 3)
                    self.assertLess(frame[COVER_Y:COVER_Y+COVER_H, COVER_X+COVER_W:].mean(), 2)
                    self.assertGreater(frame[inset].mean(), 25)
                    self.assertLess(np.abs(frame[COVER_CAPTION_Y:COVER_DIAGRAM_Y] -
                                           body[CAPTION_Y:COMMENT_Y]).mean(), 3)
                self.assertGreater(body[CAPTION_Y:COMMENT_Y].mean(), 3)
                self.assertGreater(np.abs(first[inset] - last[inset]).mean(), 3)
                self.assertGreater(body[MAIN_Y:CAPTION_Y, :COVER_X].mean(), 25)
                self.assertLess(np.abs(body[COMMENT_Y:] - static[COMMENT_Y:]).mean(), 3)
                self.assertGreater(np.abs(first[COVER_DIAGRAM_Y:] - body[COVER_DIAGRAM_Y:]).mean(), 5)
                # Compare the first second of decoded audio with the same
                # source through the normal programme audio chain.
                def audio(path, *filters):
                    samples = subprocess.check_output([
                        "ffmpeg", "-v", "error", "-i", str(path), "-vn", *filters,
                        "-t", "1", "-ac", "1", "-ar", "48000", "-f", "f32le", "-",
                    ])
                    return np.frombuffer(samples, np.float32)
                original = audio(source, "-af", renderer.build_audio_filter(7))
                actual = audio(movie)
                self.assertGreater(np.corrcoef(actual, original)[0, 1], .9)
                self.assertGreater(actual[:4800].std(), original[:4800].std() * .8)

    def test_chunked_cover_stays_above_every_comment_and_keeps_cue_boundaries(self):
        cover = (Path(COVER_FILE), 0, 3, COVER_ART_Y)
        poster = (Path(POSTER_FILE), 0, POSTER_SECONDS, COVER_ART_Y)
        cues = [(Path(f"c{i}.png"), i * .25, i * .25 + 1, renderer.COMMENT_Y) for i in range(25)]
        chunks = renderer.build_render_pieces(8, [*cues, cover, poster])
        self.assertEqual([p[:2] for p in chunks], [p[:2] for p in renderer.build_render_pieces(8, cues)])
        for start, end, layers in chunks:
            if start < 3:
                self.assertEqual(layers[-2:] if start == 0 else layers[-1:],
                                 [cover, poster] if start == 0 else [cover])
                graph = renderer.build_video_piece_filter(
                    piece_start=start, piece_duration=end-start, timed_overlays=layers)
                self.assertIn(f"enable=lt(t\\,{min(end, 3) - start:.3f})", graph)
                self.assertEqual("enable=lt(t\\,0.100)" in graph, start == 0)
                self.assertIn("[wide_src]trim", graph)
            else:
                self.assertNotIn(cover, layers)
                self.assertNotIn(poster, layers)


if __name__ == "__main__":
    unittest.main()
