from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch


ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import resolve_china_show_url as resolver  # noqa: E402
import show_source_guard as guard  # noqa: E402


ASSET = "cacc4912-f00c-4162-899e-4c45e5a96234"
OTHER_ASSET = "713a855b-425c-4b47-9f9b-9a228e35fda2"
DAY = "2026-10-26"
LONG_URL = "https://www.bloomberg.com/news/videos/2026-10-26/the-china-show-10-26-2026-video"
SHORT_URL = "https://www.bloomberg.com/news/videos/2026-10-26/the-china-show-10-26-26-video"
NEXT_URL = "https://www.bloomberg.com/news/videos/2026-10-27/the-china-show-12-27-26-video"


def episode_page(url: str, asset: str = ASSET) -> str:
    return (
        f'<meta name="parsely-link" content="{url}"/>'
        '<meta name="parsely-pub-date" content="Oct 26th, 2026"/>'
        f'<meta name="parsely-post-id" content="{asset}"/>'
    )


class ChinaShowResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.output = contextlib.redirect_stdout(io.StringIO())
        self.output.__enter__()
        self.addCleanup(self.output.__exit__, None, None, None)

    def test_series_uses_published_date_even_when_slug_month_is_wrong(self) -> None:
        # The live October 27 episode is published with a December-looking slug.
        listing = f'<a href="{SHORT_URL}">Previous</a><a href="{NEXT_URL}">Current</a>'
        with patch.object(resolver, "fetch_show_page", return_value=listing) as fetch:
            self.assertEqual(resolver.resolve_china_url("2026-10-27"), NEXT_URL)
        fetch.assert_called_once_with(resolver.CHINA_SERIES_URL, 12)

    def test_series_deduplicates_html_and_escaped_nextjs_links(self) -> None:
        path = SHORT_URL.removeprefix("https://www.bloomberg.com")
        listing = (
            f'<a href="{path}?source=archive&amp;view=all">Show</a>'
            + json.dumps({"url": SHORT_URL}).replace("/", "\\/")
            + json.dumps({"url": SHORT_URL}).replace("/", "\\u002F")
            + f'<a href="{NEXT_URL}">Next</a>'
        )
        self.assertEqual(resolver.china_episode_urls(listing, DAY), [SHORT_URL])

    def test_series_does_not_turn_longer_slug_or_other_show_into_match(self) -> None:
        listing = (
            f'<a href="{SHORT_URL}-trailer">Trailer</a>'
            '<a href="/news/videos/2026-10-26/bloomberg-this-weekend-10-26-26-video">Weekend</a>'
            f'<a href="{NEXT_URL}">Next day</a>'
        )
        self.assertEqual(resolver.china_episode_urls(listing, DAY), [])

    def test_two_distinct_same_day_series_urls_require_explicit_selection(self) -> None:
        listing = f'<a href="{LONG_URL}">One</a><a href="{SHORT_URL}">Two</a>'
        with patch.object(resolver, "fetch_show_page", return_value=listing) as fetch:
            with self.assertRaisesRegex(SystemExit, "Multiple China Show URLs"):
                resolver.resolve_china_url(DAY)
        fetch.assert_called_once()

    def test_missing_series_episode_falls_back_to_verified_full_year_url(self) -> None:
        with patch.object(
            resolver, "fetch_show_page", side_effect=[f'<a href="{NEXT_URL}">Next</a>', episode_page(LONG_URL)]
        ) as fetch:
            self.assertEqual(resolver.resolve_china_url(DAY), LONG_URL)
        self.assertEqual(fetch.call_args_list, [call(resolver.CHINA_SERIES_URL, 12), call(LONG_URL, 12)])

    def test_full_year_404_falls_back_to_verified_short_year_url(self) -> None:
        with patch.object(
            resolver, "fetch_show_page", side_effect=["", RuntimeError("HTTP 404"), episode_page(SHORT_URL)]
        ) as fetch:
            self.assertEqual(resolver.resolve_china_url(DAY), SHORT_URL)
        self.assertEqual(fetch.call_args_list[-2:], [call(LONG_URL, 12), call(SHORT_URL, 12)])

    def test_series_timeout_still_checks_known_episode_urls(self) -> None:
        with patch.object(
            resolver,
            "fetch_show_page",
            side_effect=[subprocess.TimeoutExpired("curl", 12), episode_page(LONG_URL)],
        ):
            self.assertEqual(resolver.resolve_china_url(DAY), LONG_URL)

    def test_http_200_with_only_recommended_assets_is_not_an_episode(self) -> None:
        recommendations = json.dumps({"currentVideo": {"assetId": ASSET}, "recommended": [{"assetId": OTHER_ASSET}]})
        with patch.object(resolver, "fetch_show_page", side_effect=["", recommendations, recommendations]):
            with self.assertRaisesRegex(SystemExit, "No verified China Show URL"):
                resolver.resolve_china_url(DAY)

    def test_stale_http_200_page_bound_to_another_day_is_rejected(self) -> None:
        stale = episode_page(NEXT_URL, OTHER_ASSET)
        with patch.object(resolver, "fetch_show_page", side_effect=["", stale, stale]):
            with self.assertRaisesRegex(SystemExit, "No verified China Show URL"):
                resolver.resolve_china_url(DAY)

    def test_multiple_assets_bound_to_candidate_are_rejected(self) -> None:
        ambiguous = json.dumps({"items": [{"url": LONG_URL, "assetId": ASSET}, {"url": LONG_URL, "assetId": OTHER_ASSET}]})
        with patch.object(resolver, "fetch_show_page", side_effect=["", ambiguous, RuntimeError("HTTP 404")]):
            with self.assertRaisesRegex(SystemExit, "No verified China Show URL"):
                resolver.resolve_china_url(DAY)

    def test_no_published_episode_never_returns_a_neighbouring_date(self) -> None:
        with patch.object(
            resolver,
            "fetch_show_page",
            side_effect=[f'<a href="{NEXT_URL}">Next day</a>', RuntimeError("HTTP 404"), RuntimeError("HTTP 404")],
        ):
            with self.assertRaisesRegex(SystemExit, DAY):
                resolver.resolve_china_url(DAY)

    def test_series_missing_episode_checks_zero_padded_day_slug(self) -> None:
        padded = "https://www.bloomberg.com/news/videos/2026-11-04/the-china-show-11-04-2026-video"
        with patch.object(
            resolver, "fetch_show_page",
            side_effect=["", RuntimeError("HTTP 404"), RuntimeError("HTTP 404"), episode_page(padded)],
        ) as fetch:
            self.assertEqual(resolver.resolve_china_url("2026-11-04"), padded)
        self.assertEqual(fetch.call_args_list[-1], call(padded, 12))

    def test_missing_episode_requires_readable_series_and_all_candidates_missing(self) -> None:
        listing = f'<a href="{NEXT_URL}">Next episode</a>'
        with patch.object(resolver, "fetch_show_page", side_effect=[listing, RuntimeError("HTTP 404"), RuntimeError("HTTP 410")]):
            with self.assertRaises(resolver.ChinaShowNotPublished):
                resolver.resolve_china_url(DAY)
        for responses in [
            [RuntimeError("HTTP 503"), RuntimeError("HTTP 404"), RuntimeError("HTTP 404")],
            ["", RuntimeError("HTTP 404"), RuntimeError("HTTP 404")],
            ["", RuntimeError("HTTP 404"), RuntimeError("HTTP 503")],
            ["", episode_page(NEXT_URL), RuntimeError("HTTP 404")],
        ]:
            with self.subTest(responses=responses), patch.object(resolver, "fetch_show_page", side_effect=responses):
                try:
                    resolver.resolve_china_url(DAY)
                except resolver.ChinaShowNotPublished:
                    self.fail("An unavailable or stale source must remain an error")
                except SystemExit:
                    pass
                else:
                    self.fail("An unavailable or stale source must remain an error")

    def run_main(self, arguments: list[str]) -> dict[str, str]:
        with tempfile.TemporaryDirectory() as directory:
            metadata = Path(directory) / "show.json"
            with patch.object(sys, "argv", ["resolve_china_show_url.py", *arguments, "--metadata", str(metadata)]):
                with patch.dict(os.environ, {"GITHUB_ENV": ""}):
                    resolver.main()
            return json.loads(metadata.read_text())

    def test_explicit_url_bypasses_discovery_and_preserves_metadata(self) -> None:
        with patch.object(resolver, "fetch_show_page", side_effect=AssertionError("must not fetch")):
            result = self.run_main(["--show-date", DAY, "--url", SHORT_URL])
        self.assertEqual(result["SHOW_URL"], SHORT_URL)
        self.assertEqual(result["SHOW_DATE"], DAY)
        self.assertEqual(result["SHOW_TYPE"], "china")
        self.assertEqual(result["SHOW_RESOLUTION_SOURCE"], "explicit")

    def test_explicit_show_date_uses_discovery_and_requested_timeout(self) -> None:
        with patch.object(resolver, "fetch_show_page", return_value=f'<a href="{SHORT_URL}">Show</a>') as fetch:
            result = self.run_main(["--show-date", DAY, "--china-probe-timeout", "7"])
        self.assertEqual(result["SHOW_URL"], SHORT_URL)
        self.assertEqual(result["OUTPUT_DIR"], "rendered-clips/2026-10-26")
        fetch.assert_called_once_with(resolver.CHINA_SERIES_URL, 7)

    def test_scheduled_site_gap_uses_only_a_verified_full_episode(self) -> None:
        day = "2026-12-21"
        official = "https://www.youtube.com/watch?v=ryVATe2W36o"
        with (
            patch.object(resolver, "fetch_show_page", side_effect=[
                f'<a href="{LONG_URL}">Earlier episode</a>', RuntimeError("HTTP 404"), RuntimeError("HTTP 404")]),
            patch.object(resolver, "find_official_episode", return_value=official) as fallback,
        ):
            result = self.run_main(["--show-date", day, "--allow-unpublished", "--china-probe-timeout", "8"])
        fallback.assert_called_once_with(day, 8)
        self.assertEqual(result["SHOW_URL"], official)
        self.assertEqual(result["SHOW_TYPE"], "china")
        self.assertEqual(result["SHOW_RESOLUTION_SOURCE"], "bloomberg-television-youtube")
        self.assertEqual(result["OUTPUT_DIR"], "rendered-clips/" + day)
        self.assertEqual(result["SHOW_STATUS"], "ready")
        self.assertEqual(result["SKIP_SHOW"], "false")

    def test_missing_full_broadcast_keeps_verified_interview_for_download_failure(self):
        interview = f"https://www.bloomberg.com/news/videos/{DAY}/market-outlook-interview-video"
        for youtube in ["", "https://www.youtube.com/watch?v=ryVATe2W36o"]:
            with (self.subTest(youtube=youtube),
                  patch.object(resolver, "fetch_show_page", side_effect=[
                      f'<a href="{NEXT_URL}">Next episode</a>', RuntimeError("HTTP 404"),
                      RuntimeError("HTTP 404"), episode_page(interview)]),
                  patch.object(resolver, "default_show_date", return_value=DAY),
                  patch.object(resolver, "find_official_episode", return_value=youtube),
                  patch.object(resolver, "select_segment", return_value=(interview, ASSET))):
                result = self.run_main(["--show-date", DAY])
            self.assertEqual(result["SHOW_URL"], youtube or interview)
            self.assertEqual(result["SHOW_INTERVIEW_URL"], interview)
            self.assertEqual(result["SHOW_INTERVIEW_ASSET"], ASSET)
            self.assertEqual(result["SHOW_RESOLUTION_SOURCE"],
                             "bloomberg-television-youtube" if youtube else "bloomberg-interview")
            if youtube:
                with tempfile.TemporaryDirectory() as tmp:
                    meta, env = Path(tmp) / "show.json", Path(tmp) / "env"
                    meta.write_text(json.dumps(result))
                    resolver.activate_interview(meta, env)
                    updated = json.loads(meta.read_text())
                    self.assertEqual(updated["SHOW_URL"], interview)
                    self.assertEqual(updated["SHOW_RESOLUTION_SOURCE"], "bloomberg-interview")
                    self.assertIn(f"SHOW_URL={interview}\n", env.read_text())
                    with self.assertRaises(SystemExit):
                        resolver.activate_interview(meta, env)
            else:
                plan = {"url": interview, "asset_id": ASSET}
                self.assertEqual(guard.build_identity(result, plan, {}, None)["asset_id"], ASSET)
                for wrong in [dict(plan, asset_id=OTHER_ASSET), dict(plan, url=SHORT_URL)]:
                    with self.assertRaises(guard.SourceGuardError):
                        guard.build_identity(result, wrong, {}, None)

    def test_interview_rejects_current_day_and_changed_asset(self):
        with (patch.object(resolver, "default_show_date", return_value=DAY),
              patch.object(resolver, "select_segment", return_value=(LONG_URL, ASSET)) as pick,
              patch.object(resolver, "fetch_show_page", return_value=episode_page(LONG_URL, OTHER_ASSET))):
            self.assertIsNone(resolver.verified_interview("archive", "2026-10-27", Path("none"), 5))
            pick.assert_not_called()
            self.assertIsNone(resolver.verified_interview("archive", DAY, Path("none"), 5))

    def test_scheduled_site_match_never_queries_fallback(self) -> None:
        with (patch.object(resolver, "fetch_show_page", return_value=f'<a href="{SHORT_URL}">Episode</a>'),
              patch.object(resolver, "find_official_episode") as fallback):
            result = self.run_main(["--show-date", DAY, "--allow-unpublished"])
        self.assertEqual(result["SHOW_URL"], SHORT_URL)
        fallback.assert_not_called()

    def test_scheduled_unpublished_episode_writes_pending_metadata_without_old_show(self) -> None:
        # Reproduce November 4: healthy series lists November 3, all four day
        # and year variants return 404. A later scheduled run must try again.
        for timing in [[], ["--current-weekday"]]:
            with (
                self.subTest(timing=timing),
                patch.object(resolver, "default_show_date", return_value="2026-11-04"),
                patch.object(resolver, "current_weekday_show_date", return_value="2026-11-04"),
                patch.object(resolver, "has_rendered_china_clips", return_value=False),
                patch.object(resolver, "find_official_episode", return_value=""),
                patch.object(resolver, "fetch_show_page", side_effect=[f'<a href="{SHORT_URL}">Old episode</a>'] + [RuntimeError("curl: (22) The requested URL returned error: 404")] * 4),
            ):
                result = self.run_main([*timing, "--allow-unpublished"])
            self.assertEqual(result["SHOW_DATE"], "2026-11-04")
            self.assertEqual(result["SHOW_URL"], "")
            self.assertEqual(result["SKIP_SHOW"], "true")
            self.assertEqual(result["SHOW_STATUS"], "pending-publication")
            self.assertIn("No clips were generated", result["SHOW_SKIP_REASON"])

    def test_manual_unpublished_episode_still_fails(self) -> None:
        listing = f'<a href="{NEXT_URL}">Next episode</a>'
        with (patch.object(resolver, "fetch_show_page", side_effect=[listing, RuntimeError("HTTP 404"), RuntimeError("HTTP 404")]),
              patch.object(resolver, "find_official_episode", return_value="")):
            with self.assertRaises(resolver.ChinaShowNotPublished):
                self.run_main(["--show-date", DAY])

    def test_allow_unpublished_does_not_hide_outages_or_ambiguous_episodes(self) -> None:
        for responses in [
            [RuntimeError("HTTP 503"), RuntimeError("HTTP 404"), RuntimeError("HTTP 404")],
            [f'<a href="{LONG_URL}">One</a><a href="{SHORT_URL}">Two</a>'],
            ["", episode_page(NEXT_URL), RuntimeError("HTTP 404")],
        ]:
            with (self.subTest(responses=responses),
                  patch.object(resolver, "fetch_show_page", side_effect=responses),
                  patch.object(resolver, "find_official_episode") as fallback):
                with self.assertRaises(SystemExit):
                    self.run_main(["--show-date", DAY, "--allow-unpublished"])
                fallback.assert_not_called()

    def test_automatic_duplicate_does_not_need_remote_episode_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            clips = Path(directory) / DAY
            clips.mkdir()
            (clips / "delivered.mp4").write_bytes(b"rendered")
            with (
                patch.object(resolver, "default_show_date", return_value=DAY),
                patch.object(resolver, "fetch_show_page", side_effect=AssertionError("must not fetch")),
            ):
                result = self.run_main(["--rendered-root", directory])
        self.assertEqual(result["SHOW_STATUS"], "already-rendered")
        self.assertEqual(result["SKIP_SHOW"], "true")

    def test_explicit_repair_still_resolves_source_when_clips_exist(self) -> None:
        with (
            patch.object(resolver, "has_rendered_china_clips", return_value=True),
            patch.object(resolver, "fetch_show_page", return_value=f'<a href="{SHORT_URL}">Episode</a>') as fetch,
        ):
            result = self.run_main(["--show-date", DAY])
        self.assertEqual(result["SKIP_SHOW"], "false")
        self.assertEqual(result["SHOW_URL"], SHORT_URL)
        fetch.assert_called_once()

    def test_ark_clips_and_empty_partial_files_do_not_skip_china_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            clips = Path(directory) / DAY
            ark = clips / "ark-invest"
            ark.mkdir(parents=True)
            (ark / "delivered.mp4").write_bytes(b"ARK video")
            (clips / "partial.mp4").touch()
            with (
                patch.object(resolver, "default_show_date", return_value=DAY),
                patch.object(resolver, "fetch_show_page", return_value=f'<a href="{SHORT_URL}">Episode</a>') as fetch,
            ):
                result = self.run_main(["--rendered-root", directory])
        self.assertEqual(result["SKIP_SHOW"], "false")
        fetch.assert_called_once()

    def test_weekend_explicit_date_keeps_existing_url_without_china_lookup(self) -> None:
        with patch.object(resolver, "fetch_show_page", side_effect=AssertionError("must not fetch")):
            result = self.run_main(["--show-date", "2026-10-25"])
        self.assertEqual(result["SHOW_TYPE"], "weekend")
        self.assertEqual(result["SHOW_URL"], "https://www.bloomberg.com/news/videos/2026-10-25/bloomberg-this-weekend-10-25-2026-video")
        self.assertEqual(result["SKIP_SHOW"], "false")

    def test_auto_weekend_selection_still_uses_existing_backlog(self) -> None:
        with (
            patch.object(resolver, "default_show_date", return_value="2026-10-25"),
            patch.object(resolver, "load_processed_shows", return_value={"schema_version": 1, "shows": []}),
            patch.object(resolver, "choose_weekend_backlog_item", return_value={"date": "2026-10-18", "source": "weekend-backlog"}) as choose,
            patch.object(resolver, "fetch_show_page", side_effect=AssertionError("must not fetch")),
        ):
            result = self.run_main([])
        self.assertEqual(result["SHOW_DATE"], "2026-10-18")
        self.assertEqual(result["SHOW_RESOLUTION_SOURCE"], "weekend-backlog")
        self.assertEqual(result["SHOW_URL"], "https://www.bloomberg.com/news/videos/2026-10-18/bloomberg-this-weekend-10-18-2026-video")
        choose.assert_called_once()


if __name__ == "__main__":
    unittest.main()
