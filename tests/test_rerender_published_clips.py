from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import rerender_published_clips as rebuild


class PublishedRebuildTests(unittest.TestCase):
    def test_retry_uses_only_live_artifacts_and_preserves_the_original_top_source(self):
        items = [{"identity": {"canonical_url": "https://example.org/one", "asset_id": "original"}}] * 6
        source = (items, {"1": "111", "2": "111"}, {4, 5, 6}, "oldhead")
        with (patch.object(rebuild, "prior_run", side_effect=[source, (items, {}, {2}, "firsthead")]),
              patch.object(rebuild, "inventory", return_value=items) as inventory,
              patch.object(rebuild, "verify_retry_input") as verify):
            got, reused = rebuild.retry_selection(Path("."), "org/repo", "222", "top-videos", "2026-12-01")
        self.assertEqual(got, items)
        self.assertEqual(reused, {"2": "111", "4": "222", "5": "222", "6": "222"})
        self.assertEqual([i for i in range(1, 7) if str(i) not in reused], [1, 3])
        self.assertEqual(inventory.call_args.kwargs["prior_assets"], {"https://example.org/one": "original"})
        self.assertEqual(verify.call_count, 2)

    def test_retry_blocks_foreign_workflow_and_changed_input_plan(self):
        run = {"repository": {"full_name": "org/repo"}, "head_repository": {"full_name": "org/repo"},
               "status": "completed", "path": ".github/workflows/different.yml", "head_branch": "main",
               "event": "workflow_dispatch", "display_title": "Rerender show for 2026-11-30"}
        with patch.object(rebuild, "gh", return_value=rebuild.json.dumps(run)) as api:
            with self.assertRaisesRegex(ValueError, "does not match"):
                rebuild.prior_run("org/repo", "123", "show", "2026-11-30")
            self.assertEqual(api.call_count, 1)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "highlight_plan.json").write_text("{}")
            items = [{"plan": "highlight_plan.json", "index": 1}]
            with patch.object(rebuild, "gh", return_value="different"):
                with self.assertRaisesRegex(ValueError, "input plan changed"):
                    rebuild.verify_retry_input(root, "org/repo", "archivedsha", items, items)
                with self.assertRaisesRegex(ValueError, "selection differs"):
                    rebuild.verify_retry_input(root, "org/repo", "archivedsha", items, [])

    def test_reused_artifact_does_not_override_current_render(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(rebuild, "gh") as gh:
            base = Path(tmp)
            (base / "kc-render-1").mkdir()
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                rebuild.download_reused({"1": "123"}, base, "org/repo")
            gh.assert_not_called()
            rebuild.download_reused({"2": "123"}, base, "org/repo")
            gh.assert_called_once_with("run", "download", "123", "-R", "org/repo",
                                       "-n", "kc-render-2", "-D", str(base / "kc-render-2"))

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
