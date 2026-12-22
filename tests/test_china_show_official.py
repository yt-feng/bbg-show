"""Offline checks for the official full-episode fallback."""
import json
from datetime import datetime
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import china_show_official as source


DAY = "2026-12-21"
ID = "ryVATe2W36o"
OTHER = "8N1jCqjiP14"
CHANNEL = "UCIALMKvObZNtJ6AmdCLP7Lg"
URL = f"https://www.youtube.com/watch?v={ID}"
TITLE = "US Senate Passes Chip Curbs as Nvidia Fallout Widens"
INTRO = '"Bloomberg: The China Show is your definitive source for news and analysis."'
DESCRIPTION = INTRO + "\r\nChapters:\r\n00:00:00 - The China Show opens\r\n00:03:17 - Markets"


def listing(*ids, channel=CHANNEL, owner=CHANNEL):
    return {
        "metadata": {"channelMetadataRenderer": {"externalId": channel}},
        "contents": [{"videoRenderer": {
            "ownerText": {"runs": [{"navigationEndpoint": {"browseEndpoint": {"browseId": owner}}}]},
            "videoId": video_id, "title": {"runs": [{"text": TITLE}]},
            "descriptionSnippet": {"runs": [{"text": INTRO}]},
        }} for video_id in ids],
    }


def player(vid=ID, published="2026-12-20T22:21:05-08:00", **fields):
    return {
        "playabilityStatus": {"status": "OK"},
        "videoDetails": {
            "channelId": CHANNEL, "videoId": vid, "title": TITLE, "shortDescription": DESCRIPTION,
            "lengthSeconds": "5594", "isLiveContent": False, **fields,
        },
        "microformat": {"playerMicroformatRenderer": {
            "publishDate": published, "externalChannelId": CHANNEL,
        }},
    }


def upload(video_id=ID, age="20 hours ago", duration="1:33:14"):
    return {"video_id": video_id, "title": TITLE, "published_time": age,
            "duration": duration, "is_live": False, "description": ""}


def details(video_id=ID, **fields):
    return {"video_id": video_id, "title": TITLE, "description": DESCRIPTION,
            "channel_id": CHANNEL, "publish_date": "2026-12-20T22:21:05-08:00",
            "length_seconds": 5594, "is_live_content": False, "is_unlisted": False,
            "is_private": False, "playability_status": "OK", **fields}


class ChinaShowOfficialTests(unittest.TestCase):
    def setUp(self):
        clock = self.enterContext(patch.object(source, "datetime", wraps=datetime))
        clock.now.return_value = datetime(2026, 12, 22, 10, tzinfo=source.SHANGHAI)
        self.enterContext(patch.dict(os.environ, TIKHUB_API_KEY=""))
        self.api = self.enterContext(patch("tikhub_youtube.get_data", return_value={}))

    def resolve(self, watch, search=None, day=DAY):
        pages = [listing(ID) if search is None else search, watch]
        with patch.object(source, "_page_data", side_effect=pages):
            return source.find_official_episode(day)

    def test_current_episode_without_show_in_title_uses_shanghai_publish_time(self):
        def page(name, payload):
            html = f'<script>var {name} = {json.dumps(payload)}; extra();</script>'
            return subprocess.CompletedProcess([], 0, stdout=html.encode())

        pages = [page("ytInitialData", listing(ID, ID)), page("ytInitialPlayerResponse", player())]
        with patch.object(subprocess, "run", side_effect=pages) as fetch:
            self.assertEqual(source.find_official_episode(DAY), URL)
        self.assertEqual([c.args[0][-1] for c in fetch.call_args_list], [source.SEARCH_URL, URL])
        self.assertTrue(all(c.kwargs["timeout"] <= 14 for c in fetch.call_args_list))
        self.assertEqual(self.resolve(player(), day="2026-12-22"), "")
        self.assertEqual(self.resolve(player(published="2026-12-21T16:00:00Z")), "")
        self.assertEqual(self.resolve(player(published="2026-12-21T15:59:59Z")), URL)

    def test_channel_and_video_are_verified_on_both_pages(self):
        for search in [listing(ID, channel="other"), listing(ID, owner="other"), listing("../redirect")]:
            self.assertEqual(self.resolve(player(), search), "")
        conflicting = player()
        conflicting["microformat"]["playerMicroformatRenderer"]["externalChannelId"] = "other"
        for watch in [player(vid=OTHER), player(channelId="other"), conflicting]:
            self.assertEqual(self.resolve(watch), "")

    def test_reject_clips_other_shows_live_and_scheduled_broadcasts(self):
        for fields in [
            {"lengthSeconds": "3599"}, {"lengthSeconds": "invalid"}, {"isLive": True},
            {"isLiveContent": True}, {"isUpcoming": True}, {"isPrivate": True},
            {"title": "LIVE: The China Show"}, {"title": "The China Show livestream"},
            {"shortDescription": INTRO}, {"shortDescription": "Daybreak Europe\n00:00 - The China Show opens"},
            {"shortDescription": INTRO + "\n00:10:00 - The China Show opens"},
        ]:
            with self.subTest(fields=fields):
                self.assertEqual(self.resolve(player(**fields)), "")
        watch = player()
        watch["playabilityStatus"]["status"] = "LIVE_STREAM_OFFLINE"
        self.assertEqual(self.resolve(watch), "")
        self.assertEqual(self.resolve(player(published="2026-12-22T07:20:00Z"), day="2026-12-22"), "")

    def test_reject_conflicting_dates_and_republished_corrections(self):
        for date_text in ["2026-12-18", "12/18/2026", "12/18/26", "Dec. 18, 2026", "December 18, 2026"]:
            self.assertEqual(self.resolve(player(title="The China Show | " + date_text)), "")
        self.assertEqual(self.resolve(player(shortDescription=DESCRIPTION + "\nOriginally aired on Friday")), "")
        self.assertEqual(self.resolve(player(title="The China Show | 12/21/2026",
                                             shortDescription="Chapters:\n00:00 - Bloomberg: The China Show opens")), URL)

    def test_ambiguity_is_not_resolved_by_search_order_or_a_probe_limit(self):
        pages = [listing(ID, OTHER), player(OTHER), player()]
        with patch.object(source, "_page_data", side_effect=pages):
            self.assertEqual(source.find_official_episode(DAY), "")
        pages = [listing(ID, OTHER), player(OTHER, "2026-12-17T22:38:45-08:00"), player()]
        with patch.object(source, "_page_data", side_effect=pages):
            self.assertEqual(source.find_official_episode(DAY), URL)
        extra = [f"{index:011}" for index in range(source.MAX_WATCH_PAGES)]
        with patch.object(source, "_page_data", return_value=listing(ID, *extra)) as fetch:
            self.assertEqual(source.find_official_episode(DAY), "")
            fetch.assert_called_once()

    def test_no_result_on_missing_unzoned_or_bad_metadata(self):
        for watch in [player(published="2026-12-21"), player(published="2026-12-21T08:12:00"),
                      {}, None, subprocess.TimeoutExpired("curl", 1)]:
            self.assertEqual(self.resolve(watch), "")
        for data in [b"consent page", b"var ytInitialData = {", b"var ytInitialData = null;"]:
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=data)):
                self.assertEqual(source.find_official_episode(DAY), "")
        self.api.assert_not_called()

    def test_login_prompt_needs_only_the_known_upload_details(self):
        os.environ["TIKHUB_API_KEY"] = "offline"
        self.assertEqual(self.resolve(player()), URL)
        self.api.assert_not_called()
        self.api.return_value = details()
        self.assertEqual(self.resolve({"playabilityStatus": {"status": "LOGIN_REQUIRED"}}), URL)
        self.api.assert_called_once_with("get_video_info_v2", video_id=ID)

    def test_missing_channel_search_uses_paged_uploads_and_exact_details(self):
        os.environ["TIKHUB_API_KEY"] = "offline"
        for listing_problem in [listing(), {}, subprocess.TimeoutExpired("curl", 2)]:
            self.api.reset_mock()
            self.api.side_effect = [
                {"channel": {"id": CHANNEL}, "videos": [
                    upload(OTHER, "4 hours ago"), upload(OTHER, "19 hours ago", "4:35"),
                    dict(upload(OTHER), is_live=True)], "continuation_token": "next"},
                {"videos": [upload(), upload(), upload(OTHER, "2 days ago")],
                 "continuation_token": "older"},
                details(),
            ]
            self.assertEqual(self.resolve(None, search=listing_problem), URL)
            self.assertEqual(self.api.call_args_list, [
                call("get_channel_videos", channel_id=CHANNEL, language_code="en-US"),
                call("get_channel_videos", channel_id=CHANNEL, language_code="en-US", continuation_token="next"),
                call("get_video_info_v2", video_id=ID),
            ])

    def test_channel_metadata_cannot_weaken_episode_checks(self):
        os.environ["TIKHUB_API_KEY"] = "offline"
        page = {"channel": {"id": CHANNEL}, "videos": [upload()]}
        for bad in [
            details(OTHER), details(channel_id="other"), details(publish_date="2026-12-21"),
            details(publish_date="2026-12-21T20:15:00Z"), details(length_seconds=3599),
            details(description=INTRO), details(description=DESCRIPTION + "\nRepublishing full episode"),
            details(title="The China Show 12/18/26"), details(is_live_content=True),
            details(is_unlisted=True), details(is_private=True), details(playability_status="ERROR"), {},
        ]:
            self.api.side_effect = [page, bad]
            self.assertEqual(self.resolve(None, search={}), "")
        self.api.side_effect = [dict(page, channel={"id": "wrong"})]
        self.assertEqual(self.resolve(None, search={}), "")

    def test_stop_on_incomplete_or_ambiguous_uploads(self):
        os.environ["TIKHUB_API_KEY"] = "offline"
        page = {"channel": {"id": CHANNEL}, "videos": [upload(OTHER), upload()]}
        for data in [
            [page, details(OTHER), details()], [page, details(OTHER), {}],
            [dict(page, videos=[upload(f"{n:011}") for n in range(source.MAX_CHANNEL_DETAILS+1)])],
            [dict(page, continuation_token=str(n)) for n in range(source.MAX_CHANNEL_PAGES)],
        ]:
            self.api.side_effect = data
            self.assertEqual(self.resolve(None, search={}), "")


if __name__ == "__main__":
    unittest.main()
