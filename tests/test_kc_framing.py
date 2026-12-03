import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kc_framing as framing
from kc_framing import Shot, compose, framing_filter


class FramingTests(unittest.TestCase):
    def test_faces_are_stable_across_a_missed_sample_and_a_small_background_face(self):
        frames = [[(.23, .08), (.77, .08), (.51, .02)], [], [(.24, .08), (.76, .08)], [(.23, .08)]]
        shot = compose(3.7, frames, .54)
        self.assertEqual(shot.start, 3.7)
        self.assertAlmostEqual(shot.center, .245, places=2)
        self.assertAlmostEqual(shot.right, .755, places=2)
        self.assertIsNone(compose(0, [[(.39, .09), (.61, .09)]], .54).right)
        self.assertGreater(compose(0, [[(.80, .15)]], .54).center, .73)
        self.assertEqual(compose(0, [[]], .54), Shot(0))

    def test_bundled_model_matches_the_upstream_pointer(self):
        self.assertEqual(hashlib.sha256(framing.MODEL.read_bytes()).hexdigest(),
                         "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4")

    def test_legacy_installation_can_still_fill_the_window(self):
        with patch.dict(sys.modules, cv2=None):
            self.assertEqual(framing.analyse(Path("unused"), 0, 3), (Shot(0),))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_shot_boundary_uses_source_clock_between_periodic_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "two shots.mkv"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "color=white:s=320x180:r=10:d=2,drawbox=color=black:t=fill:enable='gte(t,1.1)'",
                            "-c:v", "ffv1", str(source)], check=True, timeout=15)
            rows = list(framing.samples(source, .5, 2, root))
            self.assertEqual([(round(t, 2), cut) for t, cut, _ in rows], [(0, False), (.6, True)])
            self.assertTrue(all(path.is_file() for _, _, path in rows))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_single_and_split_crops_fill_window_and_match_when_rendered_in_pieces(self):
        # Red and blue stand in for two distant speakers. A centered crop loses both.
        source = ("color=lime:s=320x100:r=4,drawbox=x=0:y=0:w=80:h=100:c=red:t=fill,"
                  "drawbox=x=240:y=0:w=80:h=100:c=blue:t=fill")
        shots = (Shot(0, .12), Shot(.5, .12, .88), Shot(1, .88))
        def render(offset, frames):
            graph = framing_filter(shots, 140, 100, offset=offset, duration=frames/4)
            return subprocess.check_output([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", source,
                "-filter_complex", "[0:v]" + graph + "[out]", "-map", "[out]",
                "-frames:v", str(frames), "-pix_fmt", "rgb24", "-f", "rawvideo", "-"
            ], timeout=15)
        whole = render(0, 6)
        self.assertEqual(whole, render(0, 1) + render(.25, 3) + render(1, 2))
        self.assertEqual(len(whole), 6 * 140 * 100 * 3)
        def pixel(frame, x, y):
            start = ((frame * 100 + y) * 140 + x) * 3
            return whole[start:start+3]
        for y in (0, 99):
            self.assertGreater(pixel(0, 30, y)[0], 220)
            self.assertGreater(pixel(2, 30, y)[0], 220)
            self.assertGreater(pixel(2, 110, y)[2], 220)
            self.assertGreater(pixel(5, 110, y)[2], 220)


if __name__ == "__main__":
    unittest.main()
