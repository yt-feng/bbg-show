from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import rerender_published_clips as rebuild


class PublishedRebuildTests(unittest.TestCase):
    def test_original_url_and_asset_must_come_from_same_top_job(self):
        asset = "12345678-1234-4000-8000-123456789abc"
        url = "https://www.bloomberg.com/news/videos/2026-11-30/test-video"
        entries = [f"Process Top Video 1\tRun\t2026-12-01Z {url}",
                   f"Process Top Video 1\tRun\t2026-12-01Z Fetching Bloomberg embed manifest for asset {asset}",
                   "Process Top Video 2\tRun\t2026-12-01Z https://www.bloomberg.com/unrelated"]
        self.assertEqual(rebuild.top_assets("\n".join(entries)), {1: (asset, {url})})
        entries.append(entries[1].replace("78-1234", "79-1234"))
        self.assertEqual(rebuild.top_assets("\n".join(entries)), {})

    def test_partial_batch_or_changed_original_cannot_replace_any_archived_movie(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root / "highlight_plan.json"
            plan = {"clips": [{"title": "a"}, {"title": "b"}]}
            rebuild.write_json(path, plan)
            items = []
            for i in (1, 2):
                movie = root / f"{i}.mp4"
                movie.write_bytes(b"old")
                row = dict(plan=str(path), movie=str(movie), index=i)
                items.append(row)
                out = root / f"kc-render-{i}"
                out.mkdir()
                (out/"clip.mp4").write_bytes(b"new")
                rebuild.write_json(out/"commentary.json", {"status": "ready", "cards": [i]})
                rebuild.write_json(out/"receipt.json", dict(**row, original_mp4=rebuild.digest(movie),
                                   original_plan=rebuild.digest(path), new_mp4=rebuild.digest(out/"clip.mp4")))
            (root/"2.mp4").write_bytes(b"late change")
            with self.assertRaisesRegex(ValueError, "changed"):
                rebuild.collect(items, root)
            self.assertEqual((root/"1.mp4").read_bytes(), b"old")
            self.assertEqual(rebuild.read(path), plan)
            (root/"2.mp4").write_bytes(b"old")
            rebuild.collect(items, root)
            self.assertEqual((root/"1.mp4").read_bytes(), b"new")
            clips = rebuild.read(path)["clips"]
            self.assertEqual([x["kc_commentary"]["cards"] for x in clips], [[1], [2]])
            self.assertTrue(all(c["kc_editorial_required"] for c in clips))
            rebuild.collect(items, root)  # rerun the publish job after a cloud sync error
            self.assertEqual(rebuild.read(path)["clips"], clips)
