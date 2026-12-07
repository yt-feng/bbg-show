import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import render_show_preview as preview


class ShowPreviewTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.date = "2026-11-29"
        self.url = "https://www.bloomberg.com/news/videos/2026-11-29/show"
        self.identity = {"show_date": self.date, "show_type": "weekend", "canonical_url": self.url,
                         "asset_id": "8d858cc1-d8f8-4b0c-b145-06ef9f13b131"}
        self.clip = {"start": 86.3, "end": 106.3, "title": "Archive headline", "speaker": "Guest Name",
                     "title_lines": ["旧署名", "旧标题"], "cutaway_images": [{"path": "/private/local.jpg"}],
                     "kc_commentary": {"status": "ready", "cards": [{"comment": "old local text"}]},
                     "subtitle_comments": [{"comment": "legacy"}],
                     "subtitles": [{"start": 90.5, "end": 100.8, "zh": "同期访谈", "en": "Interview"}]}
        preview.write_json(self.dir / "show.json", {"SHOW_DATE": self.date, "SHOW_URL": self.url, "SHOW_TYPE": "weekend"})
        preview.write_json(self.dir / "source_identity.json", self.identity)
        preview.write_json(self.dir / "highlight_plan.json", {"show_date": self.date, "clips": [self.clip]})

    def test_archived_source_selection_clean_copy_and_optional_headline(self):
        plan, identity = preview.read_selection(self.dir, self.date, "weekend", 1, "新的观察？")
        clip = plan["clips"][0]
        self.assertEqual(identity["asset_id"], self.identity["asset_id"])
        self.assertEqual(clip["title_lines"], ["Guest Name", "新的观察？"])
        self.assertEqual(clip["title_highlights"], [])
        self.assertEqual(clip["source_url"], self.url)
        self.assertFalse({"kc_commentary", "cutaway_images", "subtitle_comments"} & clip.keys())
        original, _ = preview.read_selection(self.dir, self.date, "weekend", 1)
        self.assertEqual(original["clips"][0]["title"], "Archive headline")
        with self.assertRaisesRegex(ValueError, "show type"):
            preview.read_selection(self.dir, self.date, "china", 1)
        with self.assertRaisesRegex(ValueError, "index"):
            preview.read_selection(self.dir, self.date, "weekend", 2)

    def test_layout_replay_reuses_only_reviewed_copy_on_the_same_clock(self):
        plan, identity = preview.read_selection(self.dir, self.date, "weekend", 1)
        reviewed = json.loads(json.dumps(plan))
        old = reviewed["clips"][0]
        old["subtitle_review"] = {"status": "reviewed"}
        old["kc_commentary"] = {"status": "ready", "cards": [{"comment": "原有评论"}]}
        old["subtitles"][0]["zh"] = "校对后的译文"
        old["cutaway_images"] = [{"path": "previous-only.jpg"}]
        preview.write_json(self.dir / "receipt.json", {"asset_id": identity["asset_id"], "archive_clip_index": 1,
                                                     "rendered_mp4_sha256": "fingerprint"})
        preview.write_json(self.dir / "highlight_plan.json", reviewed)
        self.assertEqual(preview.reuse_reviewed_copy(plan, identity, self.dir, 1), "fingerprint")
        self.assertEqual(plan["clips"][0]["subtitles"][0]["zh"], "校对后的译文")
        self.assertNotIn("cutaway_images", plan["clips"][0])
        old["subtitles"][0]["start"] += 1
        preview.write_json(self.dir / "highlight_plan.json", reviewed)
        with self.assertRaisesRegex(ValueError, "cue clock"):
            preview.reuse_reviewed_copy(plan, identity, self.dir, 1)

    def test_replay_renders_reviewed_older_version_without_deepseek(self):
        reviewed_dir = self.dir / "reviewed"
        reviewed_dir.mkdir()
        plan, _ = preview.read_selection(self.dir, self.date, "weekend", 1)
        clip = plan["clips"][0]
        old_version = preview.COMMENTARY_VERSION - 1
        original = "院线窗口缩短，家庭观众可以比较整家的电影票价与在家等待的成本。"
        clip["subtitle_review"] = {"status": "reviewed"}
        clip["subtitles"][0]["zh"] = "已经校对过的原字幕"
        clip["kc_commentary"] = {"version": old_version, "status": "ready", "search_status": "retrieved",
                                 "cards": [{"start": 0, "end": 20, "comment": original}]}
        preview.write_json(reviewed_dir / "highlight_plan.json", plan)
        preview.write_json(reviewed_dir / "receipt.json", {"asset_id": self.identity["asset_id"],
                           "archive_clip_index": 1, "rendered_mp4_sha256": "previous-render"})
        args = SimpleNamespace(show_date=self.date, show_type="weekend", clip_index=1, headline="", threads=1,
                               metadata_dir=self.dir, reviewed_preview=reviewed_dir,
                               work_dir=self.dir / "work", out_dir=self.dir / "output")

        def render(command, *, check):
            self.assertTrue(check)
            self.assertEqual(Path(command[1]).name, "render_clips_linux.py")
            rendered = json.loads(Path(command[command.index("--plan") + 1]).read_text())["clips"][0]
            self.assertEqual(rendered["kc_commentary"]["cards"][0]["comment"], original)
            self.assertEqual(rendered["subtitles"][0]["zh"], "已经校对过的原字幕")
            destination = Path(command[command.index("--out-dir") + 1])
            destination.mkdir()
            (destination / preview.output_name(1, rendered)).write_bytes(b"rendered fixture")
            metadata = Path(command[command.index("--work-dir") + 1]) / "clip_01" / "rendered-commentary.json"
            metadata.parent.mkdir(parents=True)
            preview.write_json(metadata, {"cutaways": [{"start": 4.5, "end": 7.3, "mean_error": 1.5}]})

        with (patch.dict(preview.os.environ, {"DEEPSEEK_API_KEY": ""}),
              patch.object(preview, "acquire_source", return_value={}),
              patch.object(preview, "review_show_subtitles") as review,
              patch.object(preview, "add_kc_commentary") as generate,
              patch.object(preview.subprocess, "run", side_effect=render) as renderer,
              patch.object(preview, "validate_video"),
              patch.object(preview, "probe", return_value={})):
            preview.run(args)
        review.assert_not_called()
        generate.assert_not_called()
        renderer.assert_called_once()
        receipt = json.loads((args.out_dir / "receipt.json").read_text())
        self.assertEqual(receipt["layout_version"], preview.LAYOUT_VERSION)
        self.assertEqual(receipt["commentary_version"], old_version)
        self.assertEqual(receipt["replayed_preview_sha256"], "previous-render")
        self.assertEqual(receipt["cutaways"], [{"start": 4.5, "end": 7.3, "mean_error": 1.5}])

    def test_render_time_rebase_preserves_source_times_in_the_delivered_plan(self):
        plan, _ = preview.read_selection(self.dir, self.date, "weekend", 1)
        rebased = preview.rebase_plan(plan)["clips"][0]
        self.assertEqual((rebased["start"], rebased["end"]), (0, 20))
        cue = rebased["subtitles"][0]
        self.assertAlmostEqual(cue["relative_start"], 4.2)
        self.assertAlmostEqual(cue["end"], 14.5)
        self.assertEqual(plan["clips"][0]["subtitles"][0]["start"], 90.5)

    def test_selected_hls_media_retains_preroll_and_source_timing(self):
        text = "#EXTM3U\n" + "".join(f"#EXTINF:10.1,\nseg{i}.ts\n" for i in range(10)) + "#EXT-X-ENDLIST"
        items, actual_end = preview.segments_for_clip(text, "https://media.example.test/ep/hd.m3u8", 42, 61.5)
        self.assertEqual(len(items), 5)
        self.assertAlmostEqual(items[0][0], 30.3)
        self.assertEqual(items[0][2], "https://media.example.test/ep/seg3.ts")
        self.assertAlmostEqual(actual_end, 101)
        with self.assertRaisesRegex(preview.SourceError, "outside"):
            preview.segments_for_clip(text, self.url, 98, 103)
        with self.assertRaisesRegex(preview.SourceError, "on-demand"):
            preview.segments_for_clip(text.replace("#EXT-X-ENDLIST", ""), self.url, 40, 41)

    def test_real_transport_timestamps_override_rounded_playlist_time(self):
        with patch.object(preview, "probe", side_effect=[
            {"format": {"start_time": "2.0"}}, {"format": {"start_time": "592.6"}},
        ]):
            self.assertAlmostEqual(preview.program_offset("start", "window", 591, 10), 590.6)

    def test_require_the_archived_asset_and_strip_temporary_urls_from_receipt(self):
        manifest = {"id": self.identity["asset_id"], "title": "Holiday Box Office",
                    "streams": [{"url": self.url + "/master.m3u8?token=private-value"}],
                    "downloadURLs": {"15000": "https://cdn.example.test/file.mp4?token=private-value"}}
        response = Mock()
        response.json.return_value = manifest
        with patch.object(preview, "get", return_value=response), patch.object(
            preview, "extract_hls", side_effect=preview.SourceError("unavailable"),
        ), patch.object(preview, "encode_excerpt", return_value={"streams": []}) as encode:
            result = preview.acquire_source(self.identity, 86.3, 106.3, self.dir)
            self.assertEqual(result["transport"], "official_mp4")
            self.assertNotIn("private-value", json.dumps(result))
            self.assertEqual(encode.call_args.args[2:], (86.3, 20))
            manifest["id"] = "different"
            with self.assertRaisesRegex(preview.SourceError, "differs"):
                preview.acquire_source(self.identity, 86.3, 106.3, self.dir)


if __name__ == "__main__":
    unittest.main()
