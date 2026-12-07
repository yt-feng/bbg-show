from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import rerender_published_clips as rebuild


class PublishedRebuildTests(unittest.TestCase):
    def test_rebuild_uses_archived_ark_source_and_keeps_show_namespace(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "rendered-clips/2026-12-06"
            ark = base / "ark-invest/01_program"
            ark.mkdir(parents=True)
            url = "https://www.ark-invest.com/videos/cathie-wood"
            meta = dict(source="ark-invest", media_provider="wistia", url=url, wistia_id="6dth35ysyj",
                        source_media_url="https://embed-ssl.wistia.com/deliveries/ab12.bin")
            rebuild.write_json(ark / "video.json", meta)
            rebuild.write_json(ark / "highlight_plan.json", {"source_url": url, "clips": [{"title": "ARK"}]})
            (ark / "01_ARK.mp4").write_bytes(b"archive")
            rebuild.write_json(base / "source_identity.json", dict(show_date="2026-12-06", show_type="weekend"))
            rebuild.write_json(base / "highlight_plan.json", {"clips": [{"title": "show"}]})
            (base / "01_show.mp4").write_bytes(b"archive")
            self.assertEqual(len(rebuild.inventory(root, "show", "2026-12-06")), 1)
            items = rebuild.inventory(root, "ark-invest", "2026-12-06")
            self.assertEqual([item["identity"]["asset_id"] for item in items], ["6dth35ysyj"])
            rebuild.write_json(ark / "video.json", dict(meta, source_media_url="https://other.example/clip"))
            with self.assertRaisesRegex(ValueError, "Wistia source"):
                rebuild.inventory(root, "ark-invest", "2026-12-06")

    def test_source_name_correction_preserves_the_original_delivery_filename_on_retry(self):
        original = {"clips": [{"title": "eBay 收购 D-Pop", "speaker": "eBay CEO",
                               "subtitles": [{"en": "eBay acquired D-Pop for resale.", "zh": "eBay 收购 D-Pop。"}]}]}
        updated = rebuild.publication_clip(original, 1)
        self.assertIn("Depop", updated["title"])
        self.assertEqual(updated["published_filename"], rebuild.output_name(1, original["clips"][0]))
        self.assertIn("D-Pop", updated["subtitles"][0]["en"])
        published = dict(updated, kc_editorial_required=True, kc_commentary={"status": "ready"})
        rebuild.check_published_plan(original, {"clips": [published]}, [1], "plan")
        with self.assertRaisesRegex(ValueError, "changed"):
            rebuild.check_published_plan(original, {"clips": [dict(published, title="unrelated")]}, [1], "plan")

    def test_reviewed_show_commentary_is_bound_to_source_and_subtitle_clock(self):
        row = {"identity": {"asset_id": "asset", "show_date": "2026-11-30", "show_type": "china"},
               "index": 8, "plan": "rendered-clips/2026-11-30/highlight_plan.json"}
        clip = {"start": 10, "end": 40, "subtitles": [{"start": 10, "end": 20, "en": "original wording"}]}
        with tempfile.TemporaryDirectory() as temp, patch.object(rebuild, "TOOLS", Path(temp)):
            self.assertIsNone(rebuild.reviewed_show_commentary(row, clip))
            corrections = Path(temp) / "editorial_overrides"
            corrections.mkdir()
            encoded = b'[[0.0,10.0,"original wording"]]'
            commentary = {"status": "ready", "cards": []}
            record = dict(plan=row["plan"], index=8, start=10, end=40, source_date="2026-11-30",
                          asset_id="asset", transcript_sha256=rebuild.hashlib.sha256(encoded).hexdigest(),
                          kc_commentary=commentary)
            rebuild.write_json(corrections / "2026-11-30-show-08.json", record)
            with self.assertRaisesRegex(ValueError, "editorial checks"):
                rebuild.reviewed_show_commentary(row, clip)
            with patch.object(rebuild, "editorial_problem", return_value="") as check:
                self.assertEqual(rebuild.reviewed_show_commentary(row, clip), commentary)
                check.assert_called_once_with(clip, commentary)
                clip["subtitles"][0]["start"] += 0.1
                with self.assertRaisesRegex(ValueError, "does not match"):
                    rebuild.reviewed_show_commentary(row, clip)

    def test_retry_uses_only_live_artifacts_and_preserves_the_original_top_source(self):
        items = [{"layout_version": rebuild.LAYOUT_VERSION,
                  "identity": {"canonical_url": "https://example.org/one", "asset_id": "original"}}] * 6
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

    def test_direct_and_inherited_legacy_frames_are_rebuilt_from_the_original_selection(self):
        identity = {"canonical_url": "show", "asset_id": "original"}
        old = [dict(plan="plan.json", index=i, identity=identity) for i in (1, 2)]
        earlier = [dict(row, layout_version="previous") for row in old]
        current = [dict(row, layout_version=rebuild.LAYOUT_VERSION) for row in old]
        with (patch.object(rebuild, "prior_run", side_effect=[
                  (old, {"2": "111"}, {1}, "oldhead"), (earlier, {}, {2}, "firsthead")]),
              patch.object(rebuild, "inventory", return_value=current),
              patch.object(rebuild, "gh", return_value="same-plan"),
              patch.object(subprocess, "check_output", return_value="same-plan")):
            self.assertEqual(rebuild.retry_selection(Path("."), "org/repo", "222", "show", "2026-11-29"),
                             (current, {}))
        with self.assertRaisesRegex(ValueError, "layout"):
            rebuild.render(old[0], None, None)

    def test_partial_show_rebuild_preserves_published_indices(self):
        items = [{"index": index, "movie": f"{index}.mp4"} for index in range(1, 16)]
        selected = rebuild.select_show_clips(items, "show", "1,10,11,12,13,14,15")
        self.assertEqual([row["movie"] for row in selected], [f"{n}.mp4" for n in [1,10,11,12,13,14,15]])
        for value in ["1,1", "0", "16", "2,"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                rebuild.select_show_clips(items, "show", value)
        with self.assertRaises(ValueError):
            rebuild.select_show_clips(items, "top-videos", "1")

    def test_clip_numbers_use_ordered_original_top_paths_and_preserve_dense_matrix_on_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            day = "2026-12-07"
            base = root / "rendered-clips" / "top-videos" / day
            # Daily candidate numbers can have gaps and every independent plan starts at clip 1.
            for candidate in (1, 3, 8, 9):
                folder = base / f"{candidate:02d}_video"
                folder.mkdir(parents=True)
                url = f"https://www.bloomberg.com/videos/{day}/clip-{candidate}"
                meta = dict(source="bloomberg", index=candidate, url=url, asset_id=f"01234567-1234-1234-1234-{candidate:012d}")
                rebuild.write_json(folder / "video.json", meta)
                clip = {"title": f"title {candidate}", "published_filename": f"01_original-{candidate}.mp4"}
                rebuild.write_json(folder / "highlight_plan.json", {"source_url": url, "clips": [clip]})
                (folder / clip["published_filename"]).write_bytes(bytes([candidate]))
            original = rebuild.inventory(root, "top-videos", day)
            selected = rebuild.inventory(root, "top-videos", day, clip_numbers="4, 2")
            self.assertEqual(selected, [original[1], original[3]])
            self.assertEqual([Path(r["movie"]).name for r in selected], ["01_original-3.mp4", "01_original-9.mp4"])
            for invalid in ("5", "1, 2,2", "0", "2,", "x"):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    rebuild.inventory(root, "top-videos", day, clip_numbers=invalid)

            # Legacy archives often only record asset IDs in the daily download log.
            # A scoped retry receives prior IDs for its two clips, not for every other article.
            for meta_file in base.glob("*/video.json"):
                meta = rebuild.read(meta_file)
                del meta["asset_id"]
                rebuild.write_json(meta_file, meta)
            with (patch.object(rebuild, "prior_run", return_value=(selected, {}, {2}, "head")),
                  patch.object(rebuild, "gh", return_value="same"),
                  patch.object(subprocess, "check_output", return_value="same")):
                items, reused = rebuild.retry_selection(root, "org/repo", "123", "top-videos", day, clip_numbers="2,4")
                self.assertEqual(items, selected)
                self.assertEqual(reused, {"2": "123"})
            # Even when the same artifact ordinals (1 and 2) exist, their source selection must match.
            with (patch.object(rebuild, "prior_run", side_effect=[
                    (selected, {"1": "100"}, set(), "head"), ([original[0], original[2]], {}, {1}, "older")]),
                  patch.object(rebuild, "gh", return_value="same"),
                  patch.object(subprocess, "check_output", return_value="same")):
                with self.assertRaisesRegex(ValueError, "Prior selection differs"):
                    rebuild.retry_selection(root, "org/repo", "123", "top-videos", day, clip_numbers="2,4")

    def test_conflicting_workflow_clip_filters_are_rejected_before_opening_the_archive(self):
        result = subprocess.run([sys.executable, str(Path(rebuild.__file__)), "inventory", "show", "2026-12-07",
                                 "--out", "unused.json", "--clip-numbers", "1", "--show-clips", "1"],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("not allowed with argument", result.stderr)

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

    def test_retry_after_publication_only_accepts_selected_receipted_commentary(self):
        original = {"clips": [{"title": "unselected"}, {"title": "selected", "start": 15}]}
        rows = [{"plan": "plan.json", "index": 2, "layout_version": rebuild.LAYOUT_VERSION, "identity": {"canonical_url": "show", "asset_id": "a"}}]
        published = dict(original["clips"][1], kc_editorial_required=True, kc_commentary={"status": "ready"})
        current = {"clips": [original["clips"][0], published]}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rebuild.write_json(root / "plan.json", current)
            # The newest retry inherited the original rendering from an earlier run.
            latest = (rows, {"1": "111"}, set(), "after")
            earlier = (rows, {}, {1}, "before")
            with (patch.object(rebuild, "prior_run", side_effect=[latest, earlier]),
                  patch.object(rebuild, "inventory", return_value=rows),
                  patch.object(rebuild, "gh", side_effect=["new", "old", json.dumps(original)]),
                  patch.object(subprocess, "check_output", return_value="new")):
                items, reused = rebuild.retry_selection(root, "owner/repo", "222", "show", "2026-11-29")
            self.assertEqual(items, rows)
            self.assertEqual(reused, {"1": "111"})
            with patch.object(rebuild, "gh", return_value="different"):
                with self.assertRaisesRegex(ValueError, "input plan changed"):
                    rebuild.verify_retry_input(root, "owner/repo", "before", rows, rows, {})
            for changed in (
                {"clips": [{"title": "changed"}, published]},
                {"clips": [original["clips"][0], dict(published, start=17)]},
                dict(current, speaker="new speaker"),
            ):
                rebuild.write_json(root / "plan.json", changed)
                with patch.object(rebuild, "gh", side_effect=["old", json.dumps(original)]):
                    with self.assertRaisesRegex(ValueError, "input plan changed"):
                        rebuild.verify_retry_input(root, "owner/repo", "before", rows, rows, {"1": "111"})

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
            spoken = "票息收入不能抵消所有价格损失。"
            body = "收益率走高时，旧券的卖出价格会下跌。持有至到期和提前卖出得到的回报可能不同。"
            plan = {"clips": [{"title": name, "start": 0, "end": 7,
                               "subtitles": [{"start": 0, "end": 7, "zh": spoken}]} for name in ("a", "b")]}
            card = {"start": 0, "end": 7, "comment": body, "spoken_anchor": spoken,
                    "comment_highlights": ["收益率", "旧券"]}
            rebuild.write_json(path, plan)
            items = []
            for i in (1, 2):
                movie = root / f"{i}.mp4"
                movie.write_bytes(b"old")
                row = dict(plan=str(path), movie=str(movie), index=i, layout_version=rebuild.LAYOUT_VERSION)
                items.append(row)
                out = root / f"kc-render-{i}"
                out.mkdir()
                (out/"clip.mp4").write_bytes(b"new")
                rebuild.write_json(out/"commentary.json", {"status": "ready", "cards": [card]})
                rebuild.write_json(out/"receipt.json", dict(**row, original_mp4=rebuild.digest(movie),
                                   original_plan=rebuild.digest(path), new_mp4=rebuild.digest(out/"clip.mp4")))
            (root/"2.mp4").write_bytes(b"late change")
            with self.assertRaisesRegex(ValueError, "changed"):
                rebuild.collect(items, root)
            self.assertEqual((root/"1.mp4").read_bytes(), b"old")
            self.assertEqual(rebuild.read(path), plan)
            (root/"2.mp4").write_bytes(b"old")
            receipt_path = root / "kc-render-2" / "receipt.json"
            receipt = rebuild.read(receipt_path)
            stale = dict(receipt)
            del stale["layout_version"]
            for old in (stale, dict(stale, layout_version="previous")):
                rebuild.write_json(receipt_path, old)
                with self.assertRaisesRegex(ValueError, "layout"):
                    rebuild.collect(items, root)
                self.assertEqual((root/"1.mp4").read_bytes(), b"old")
                self.assertEqual(rebuild.read(path), plan)
            rebuild.write_json(receipt_path, receipt)
            commentary_path = root / "kc-render-2" / "commentary.json"
            original = rebuild.read(commentary_path)
            bad = dict(card, comment="收益率上行会让旧券卖价下降。接下来看美债市场这个信号。")
            rebuild.write_json(commentary_path, {"status": "ready", "cards": [bad]})
            with self.assertRaisesRegex(ValueError, "Archived commentary needs repair"):
                rebuild.collect(items, root)
            self.assertEqual((root/"1.mp4").read_bytes(), b"old")
            rebuild.write_json(commentary_path, original)
            rebuild.collect(items, root)
            self.assertEqual((root/"1.mp4").read_bytes(), b"new")
            clips = rebuild.read(path)["clips"]
            self.assertEqual([x["kc_commentary"]["cards"] for x in clips], [[card], [card]])
            self.assertTrue(all(c["kc_editorial_required"] for c in clips))
            with patch.object(subprocess, "check_output", return_value=json.dumps(plan)):
                rebuild.collect(items, root, selection_ref="original")
                changed = rebuild.read(path)
                changed["clips"][0]["title"] = "edited after selection"
                rebuild.write_json(path, changed)
                with self.assertRaisesRegex(ValueError, "input plan changed"):
                    rebuild.collect(items, root, selection_ref="original")
                rebuild.write_json(path, dict(plan, clips=clips))
            self.assertEqual(rebuild.read(path)["clips"], clips)

    @unittest.skipUnless(shutil.which("jq"), "the GitHub runner uses jq to build its artifact map")
    def test_publish_downloads_every_receipt_under_its_clip_number(self):
        workflow = Path(__file__).resolve().parents[1] / ".github/workflows/rerender-published-clips.yml"
        map_command = next(line.strip() for line in workflow.read_text().splitlines()
                           if line.rstrip().endswith("> work/artifact-runs.json"))
        for current in ([], [3], [1, 3, 6], list(range(1, 7))):
            with self.subTest(current=current), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                work = root / "work"
                work.mkdir()
                # A zero-render retry can inherit clips from different earlier runs.
                prior = {str(i): ("222" if i == 3 else "111") for i in range(1, 7) if i not in current}
                rebuild.write_json(work / "reused.json", prior)
                subprocess.run(["bash", "-ec", map_command], cwd=root, check=True,
                               env={**os.environ, "GITHUB_RUN_ID": "333", "RENDERED_CLIPS": json.dumps(current)})
                def extract(command, action, run, repo_flag, repo, name_flag, name, dest_flag, dest):
                    self.assertEqual((command, action, repo_flag, repo, name_flag, dest_flag),
                                     ("run", "download", "-R", "org/repo", "-n", "-D"))
                    self.assertEqual(Path(dest).name, name)
                    Path(dest).mkdir(parents=True)
                    (Path(dest) / "receipt.json").write_text(run)

                with patch.object(rebuild, "gh", side_effect=extract):
                    rebuild.download_reused(rebuild.read(work / "artifact-runs.json"), work / "results", "org/repo")
                for i in range(1, 7):
                    receipt = work / "results" / f"kc-render-{i}" / "receipt.json"
                    self.assertEqual(receipt.read_text(), "333" if i in current else prior[str(i)])
