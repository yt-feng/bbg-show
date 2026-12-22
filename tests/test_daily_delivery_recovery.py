from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import resolve_china_show_url as resolver
import scrape_top_videos as scraper
import collect_top_video_outputs as collector


def candidate(index):
    return {"url": f"https://www.bloomberg.com/news/videos/2026-11-02/story-{index}-video",
            "title": f"Story {index}", "slug": f"story_{index}", "source": "bloomberg"}


class DailyDeliveryRecoveryTests(unittest.TestCase):
    def test_show_workflow_only_skips_nonempty_published_show_clips(self):
        workflow = (ROOT / ".github/workflows/daily-china-show.yml").read_text()
        step = workflow.split("- name: Check existing rendered show clips", 1)[1].split("\n      - name:", 1)[0]
        script = textwrap.dedent(step.split("run: |\n", 1)[1])
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            ark = output / "ark-invest"
            ark.mkdir(parents=True)
            (ark / "delivered.mp4").write_bytes(b"ARK video")
            (output / "partial.mp4").touch()
            result_file = Path(tmp) / "result"
            env = {**os.environ, "REPAIR_FAILED_SPEAKERS": "false", "SKIP_SHOW": "false",
                   "OUTPUT_DIR": str(output), "GITHUB_OUTPUT": str(result_file)}
            subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(result_file.read_text(), "skip=false\n")
            result_file.unlink()
            (output / "delivered.mp4").write_bytes(b"China Show video")
            subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(result_file.read_text(), "skip=true\n")

    def test_early_check_only_starts_empty_day_and_regular_slots_refill_partial_deliveries(self):
        workflow = (ROOT / ".github/workflows/daily-top-videos.yml").read_text()
        script = textwrap.dedent(re.search(r'python - <<\'PY\' >> "\$GITHUB_OUTPUT"\n(.*?)\n          PY', workflow, re.S).group(1))
        with tempfile.TemporaryDirectory() as tmp:
            today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
            output = Path(tmp) / "rendered-clips/top-videos" / today
            output.mkdir(parents=True)
            (output / "empty.mp4").touch()
            for slot in ("37 18 * * *", "0 22 * * *", "30 5 * * *"):
                self.assertIn(f'- cron: "{slot}"', workflow)
            self.assertIn("github.event.schedule == '37 18 * * *'", workflow)
            for count, scheduled, early, expected in [
                (0, "true", "true", "true"), (0, "true", "false", "true"),
                (1, "true", "true", "false"), (2, "true", "false", "true"),
                (4, "true", "false", "true"), (5, "true", "false", "false"),
                (5, "false", "false", "true"),
            ]:
                for i in range(count):
                    (output / f"{i}.mp4").write_bytes(b"movie")
                env = {**os.environ, "IS_SCHEDULED": scheduled, "EARLY_CHECK": early, "RUN_DATE_INPUT": "",
                       "GITHUB_STEP_SUMMARY": str(Path(tmp) / "report")}
                result = subprocess.run([sys.executable, "-c", script], cwd=tmp, env=env,
                                        capture_output=True, text=True, check=True)
                self.assertEqual(result.stdout.splitlines(), [f"run_date={today}", f"needed={expected}"])

    def test_collection_keeps_history_without_fetching_archived_video_blobs(self):
        import yaml

        workflow = yaml.safe_load((ROOT / ".github/workflows/daily-top-videos.yml").read_text())
        steps = workflow["jobs"]["collect"]["steps"]
        checkout = next(step["with"] for step in steps if step.get("uses", "").startswith("actions/checkout@"))
        self.assertEqual(checkout["fetch-depth"], 0)
        self.assertEqual(checkout["filter"], "blob:none")
        self.assertTrue(any("--backfill-git-history" in step.get("run", "") for step in steps))

    def test_refill_passes_over_terminal_skips_but_retries_downloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dated = root / "2026-11-01"
            dated.mkdir()
            recent = [
                dict(candidate(1), status="skipped", skip_reason="sensitive_topic"),
                dict(candidate(2), status="skipped", skip_reason="duplicate_content"),
                dict(candidate(3), status="success"),
                dict(candidate(4), status="failed"),
            ]
            summary = dated / "summary.json"
            summary.write_text(json.dumps({"videos": recent}))
            out = root / "manifest.json"
            argv = ["scraper", "--semantic-prefilter", "--prefer-bloomberg", "--youtube-backup-videos", "3",
                    "--processed-sources", str(root / "ledger.json"), "--history-root", str(root), "--out", str(out)]
            with (patch.object(sys, "argv", argv), patch.object(scraper, "fetch_youtube_feed") as youtube,
                  patch.object(scraper, "scrape", return_value=("brp", [candidate(i) for i in range(1, 20)])),
                  patch.object(scraper, "excluded_topic_decision", return_value={"exclude": False})):
                scraper.main()
                youtube.assert_not_called()
            self.assertEqual(json.loads(out.read_text())["videos"], [candidate(i) for i in range(4, 16)])
            summary.unlink()
            self.assertEqual(scraper.load_processed_source_keys(root / "ledger.json", root), set())

    def test_multiple_refills_append_without_overwriting_an_earlier_matrix_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "2026-11-02"
            previous = Path(tmp) / "previous"
            for batch in range(3):
                if output.exists():
                    output.rename(previous)
                movie = output / "01_story"
                movie.mkdir(parents=True)
                (movie / "clip.mp4").write_bytes(bytes([batch]))
                (movie / "video.json").write_text('{"index": 1}')
                videos = [dict(candidate(batch), index=1, status="success", output_dir=str(movie)),
                          dict(candidate(10+batch), index=2, status="skipped", skip_reason="sensitive_topic")]
                summary = dict(run_date=output.name, videos=videos, **collector.summary_counts(videos))
                (output / "summary.json").write_text(json.dumps(summary))
                (output / "top_videos.json").write_text(json.dumps(dict(count=2, videos=[candidate(batch), candidate(10+batch)])))
                for item in videos:
                    (output / f"summary_{item['index']:02d}.json").write_text(json.dumps({"videos": [item]}))
                collector.merge_previous_delivery(output, previous)
            result = json.loads((output / "summary.json").read_text())
            manifest = json.loads((output / "top_videos.json").read_text())
            self.assertEqual((result["succeeded"], result["skipped"], result["rendered_mp4_count"]), (3, 3, 3))
            self.assertEqual([v["index"] for v in result["videos"]], list(range(1, 7)))
            self.assertEqual([v["url"] for v in result["videos"]], [v["url"] for v in manifest["videos"]])
            self.assertEqual((manifest["count"], len(manifest["batches"])), (6, 3))
            for batch, index in enumerate((1, 3, 5)):
                item = json.loads((output / f"summary_{index:02d}.json").read_text())["videos"][0]
                self.assertEqual(item, result["videos"][index-1])
                self.assertEqual((Path(item["output_dir"]) / "clip.mp4").read_bytes(), bytes([batch]))
            output.rename(previous)
            output.mkdir()
            skipped = [dict(candidate(99), index=1, status="skipped", skip_reason="no_speech")]
            summary = dict(run_date=output.name, videos=skipped, **collector.summary_counts(skipped))
            (output / "summary.json").write_text(json.dumps(summary))
            (output / "top_videos.json").write_text(json.dumps(dict(count=1, videos=[candidate(99)])))
            collector.merge_previous_delivery(output, previous)
            merged = json.loads((output / "summary.json").read_text())
            self.assertEqual((merged["rendered_mp4_count"], merged["skipped"]), (3, 4))
            self.assertEqual(merged["videos"][-1]["skip_reason"], "no_speech")

    def test_final_delivery_check_fails_on_zero_mp4(self):
        workflow = (ROOT / ".github/workflows/daily-top-videos.yml").read_text()
        script = textwrap.dedent(workflow.split("- name: Require a delivered video\n        run: |\n", 1)[1])
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            output.mkdir()
            env = {**os.environ, "OUTPUT_DIR": str(output), "RUN_DATE": "2026-11-02", "GITHUB_STEP_SUMMARY": str(Path(tmp) / "summary")}
            empty = subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True)
            self.assertEqual(empty.returncode, 1)
            (output / "delivered.mp4").touch()
            delivered = subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True)
            self.assertEqual(delivered.returncode, 0)

    def test_rejected_first_nine_are_replaced_from_later_candidates(self):
        items = [candidate(i) for i in range(18)]
        decisions = [{"exclude": True, "reason": "excluded subject"}] * 9 + [{"exclude": False}] * 9
        with patch.object(scraper, "excluded_topic_decision", side_effect=decisions) as classify:
            selected, rejected = scraper.select_eligible_candidates(items, 9, use_ai=True)
        self.assertEqual(selected, items[9:])
        self.assertEqual(len(rejected), 9)
        self.assertEqual(classify.call_count, 18)
        self.assertTrue(classify.call_args.kwargs["use_ai"])

    def test_selection_stops_at_quota_and_deduplicates_candidates(self):
        items = [candidate(1), candidate(1), candidate(2), candidate(3)]
        with patch.object(scraper, "excluded_topic_decision", return_value={"exclude": False}) as classify:
            selected, _ = scraper.select_eligible_candidates(items, 2, use_ai=True)
        self.assertEqual(selected, [candidate(1), candidate(2)])
        self.assertEqual(classify.call_count, 2)

    def test_main_expands_pool_and_keeps_empty_batch_diagnostics_when_backup_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "manifest.json"
            argv = ["scraper", "--semantic-prefilter", "--youtube-backup-videos", "3", "--out", str(out)]
            with (patch.object(sys, "argv", argv),
                  patch.object(scraper, "load_processed_source_keys", return_value=set()),
                  patch.object(scraper, "scrape", return_value=("brp", [candidate(1)])) as scrape,
                  patch.object(scraper, "excluded_topic_decision", return_value={"exclude": True, "reason": "excluded subject"}),
                  patch.object(scraper, "fetch_youtube_feed", side_effect=OSError("HTTP 404"))):
                scraper.main()
            payload = json.loads(out.read_text())
        self.assertEqual(scrape.call_args.args[2], 54)
        self.assertEqual(payload["count"], 0)
        self.assertEqual(payload["selection_status"], "no_eligible_videos")
        self.assertEqual(payload["candidate_count"], 1)
        self.assertEqual(len(payload["prefilter_rejected"]), 1)
        self.assertIn("404", payload["youtube_backup_error"])

    def test_http_fetch_never_starts_a_browser_or_proxy(self):
        with (patch.object(scraper, "fetch_text_direct", side_effect=scraper.FetchError("HTTP 503")),
              patch.object(scraper, "fetch_text_proxy") as proxy,
              patch.object(scraper, "extract_links_with_headless_chrome") as chrome):
            with self.assertRaises(SystemExit):
                scraper.scrape(scraper.DEFAULT_URL, scraper.TOP_VIDEOS_XPATH, 9, "http", 0, 4, Path("unused"))
        proxy.assert_not_called()
        chrome.assert_not_called()

    def run_resolver(self, args):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "show.json"
            with patch.object(sys, "argv", ["resolver", *args, "--metadata", str(out)]), patch.dict(os.environ, {"GITHUB_ENV": ""}):
                resolver.main()
            return json.loads(out.read_text())

    def test_monday_afternoon_selects_monday_china_instead_of_sunday_weekend(self):
        url = "https://www.bloomberg.com/news/videos/2026-11-02/the-china-show-11-02-2026-video"
        with (patch.object(resolver, "default_show_date", return_value="2026-11-01"),
              patch.object(resolver, "current_weekday_show_date", return_value="2026-11-02"),
              patch.object(resolver, "resolve_china_url", return_value=url) as lookup,
              patch.object(resolver, "choose_weekend_backlog_item") as weekend):
            result = self.run_resolver(["--current-weekday"])
        self.assertEqual(result["SHOW_DATE"], "2026-11-02")
        self.assertEqual(result["SHOW_TYPE"], "china")
        self.assertEqual(result["SHOW_RESOLUTION_SOURCE"], "current-weekday")
        lookup.assert_called_once_with("2026-11-02", 12)
        weekend.assert_not_called()

    def test_afternoon_source_not_published_does_not_fall_back_to_yesterday(self):
        with (patch.object(resolver, "current_weekday_show_date", return_value="2026-11-02"),
              patch.object(resolver, "resolve_china_url", side_effect=SystemExit("not published"))):
            with self.assertRaisesRegex(SystemExit, "not published"):
                self.run_resolver(["--current-weekday"])

    def test_delayed_friday_catch_up_uses_friday_and_reuses_existing_clips(self):
        with tempfile.TemporaryDirectory() as tmp:
            rendered = Path(tmp)
            friday = rendered / "2026-11-27"
            friday.mkdir()
            (friday / "clip.mp4").write_bytes(b"existing")
            with patch.object(resolver, "resolve_china_url") as lookup:
                result = self.run_resolver([
                    "--current-weekday", "--weekday-schedule", "15 7 * * 1-5",
                    "--run-created-at", "2026-11-27T17:27:51Z", "--rendered-root", str(rendered),
                ])
            lookup.assert_not_called()
        self.assertEqual(result["SHOW_DATE"], "2026-11-27")
        self.assertEqual(result["SHOW_TYPE"], "china")
        self.assertEqual(result["SHOW_STATUS"], "already-rendered")

    def test_scheduled_weekday_before_and_at_the_monday_slot(self):
        for created, expected in [
            ("2026-11-28T02:30:00Z", "2026-11-27"),
            ("2026-11-30T05:14:59Z", "2026-11-27"),
            ("2026-11-30T05:15:00Z", "2026-11-30"),
        ]:
            with self.subTest(created=created):
                self.assertEqual(resolver.scheduled_weekday_show_date("15 5 * * 1-5", created), expected)

    def test_current_weekday_does_not_override_manual_settings(self):
        with self.assertRaisesRegex(SystemExit, "explicit show settings"):
            self.run_resolver(["--current-weekday", "--show-date", "2026-10-30"])

    def test_weekday_clock_uses_beijing_and_rejects_saturday(self):
        with patch.object(resolver, "datetime") as clock:
            clock.now.return_value = datetime(2026, 11, 2, 13, 15)
            self.assertEqual(resolver.current_weekday_show_date(), "2026-11-02")
            self.assertEqual(str(clock.now.call_args.args[0]), "Asia/Shanghai")
            clock.now.return_value = datetime(2026, 11, 7, 13, 15)
            with self.assertRaises(SystemExit):
                resolver.current_weekday_show_date()


if __name__ == "__main__":
    unittest.main()
