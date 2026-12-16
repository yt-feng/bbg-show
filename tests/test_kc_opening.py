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
from verify_opening_preview import verify


class OpeningTests(unittest.TestCase):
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
            steps = [s for j in workflow["jobs"].values() for s in j["steps"]
                     if "KC_JIANYING_CLIENT" in s.get("env", {})]
            self.assertEqual(len(steps), 1)
            self.assertRegex(steps[0]["run"], r"(render_clips_linux|process_top_videos|process_ark_videos)\.py")
            env = steps[0]["env"]
            self.assertEqual(env["KC_OPENING_FROM"], "2026-12-14")
            self.assertEqual(env["KC_OPENING_SERIES"], series)
            for key in ["KC_JIANYING_CLIENT", "DEEPSEEK_API_KEY"]:
                self.assertEqual(env[key], "${{ secrets." + key + " }}")

    def test_speaker_is_not_a_source_label(self):
        for speaker, expected in (("Bloomberg", ""), ("【彭博周末】李明", "李明"),
                                  ("彭博智库Tim", "Tim"), ("Bloomberg interview", "")):
            with self.subTest(speaker=speaker), patch.object(opening, "build_opening", return_value={}):
                copy = opening.opening_copy(opening.configure({"speaker": speaker}, "weekend"))
                self.assertEqual(copy["speaker"], expected)
                self.assertNotIn("series", copy)

    def test_actual_publisher_credit_and_audio_filters(self):
        for series in ("china", "weekend", "top-videos"):
            self.assertEqual(opening.configure({}, series)["opening_credit"], "参考资料：彭博")
        self.assertEqual(opening.configure({}, "ark-invest")["opening_credit"], "参考资料：ARK Invest")
        self.assertEqual(opening.configure({"source_publisher": "CNN"}, "top-videos")["opening_credit"],
                         "参考资料：CNN")
        with patch.dict(os.environ, KC_OPENING_URL="https://www.bloomberg.com/videos/"):
            self.assertEqual(opening.configure({}, "speaker")["opening_credit"], "参考资料：彭博")
        self.assertIn("afade=t=in", renderer.build_audio_filter(20))
        self.assertNotIn("afade=t=in", renderer.build_filter_complex(20, [], has_opening=True))
        self.assertNotIn("afade=t=in", " ".join(renderer.build_audio_command(
            source=Path("in"), output=Path("out"), duration=20, clip={"start": 0, "opening_series": "china"})))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
    def test_one_encoded_opening_with_unchanged_interview_on_cached_retry(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source, saved = root / "source.mp4", root / "body.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25",
                        "-f", "lavfi", "-i", "anoisesrc=sample_rate=48000:seed=7", "-t", "7",
                        "-c:v", "libx264", "-c:a", "aac", str(source)], check=True)
        plan = root / "plan.json"
        clip = {"start": 0, "end": 7, "title": "新厂投产，利润还要等多久？", "title_highlights": ["新厂", "利润"],
                "subtitles": [{"start": 0, "end": 7, "zh": "新厂投产之后，产能利用率仍然影响每辆车的成本。",
                               "en": "Capacity utilization still affects the cost of each car."}]}
        plan.write_text(json.dumps({"show_date": "2025-01-01", "clips": [clip]}))
        argv = ["render_clips_linux.py", "--source", str(source), "--plan", str(plan),
                "--out-dir", str(root/"final"), "--work-dir", str(root/"work")]
        self.enterContext(patch.dict(os.environ, KC_OPENING_FROM="2025-01-02", KC_OPENING_SERIES="weekend",
                                     KC_REQUIRE_EDITORIAL="0", DEEPSEEK_API_KEY=""))
        self.enterContext(patch.object(sys, "argv", argv))
        encode = opening.render

        def inspect_body(path, *args):
            shutil.copyfile(path, saved)
            return encode(path, *args)

        tone = np.sin(np.arange(24000 * 3) * (2*np.pi*230/24000)) * .2
        with patch.object(opening, "narrate", return_value=(tone, 24000, "offline-test")) as voice, \
                patch.object(opening, "render", side_effect=inspect_body):
            renderer.main()
            renderer.main()
            voice.assert_called_once()
        info = json.loads((root / "work/clip_01/rendered-commentary.json").read_text())
        first = info["cutaways"][0]
        self.assertEqual((first["start"], first["kind"], first["opening"]["credit"]), (0, "opening", "参考资料：彭博"))
        movie, = (root / "final").glob("*.mp4")
        verify(saved, movie, first["opening"]["intro_frames"])
        renderer.validate_video(movie, 7, published=True)
        with self.assertRaises(renderer.RenderError):
            renderer.validate_video(movie, 7)


if __name__ == "__main__":
    unittest.main()
