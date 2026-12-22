"""Offline fixtures for Bloomberg's public series archive."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from china_show_segments import select_segment
from top_video_sources import source_key


DAY = "2026-12-21"
SITE = "https://www.bloomberg.com"
ASSET = "34c609a4-c632-42de-a1b5-56a865a8fdb8"
OTHER = "5ebe6b51-6df8-46fa-9cbc-47614eeed2a9"


def story(name="imax", asset=ASSET, duration=798530):
    slug = f"{DAY}/{name}-video"
    return {
        "slug": slug, "url": f"{SITE}/news/videos/{slug}", "publishedAt": "Dec 21st, 2026",
        "headline": "IMAX CEO on the box office", "type": "video", "hasEpisodeNiCodes": False,
        "series": {"url": f"{SITE}/btv/series/the-china-show"},
        "niCodes": ["FULLINTV", "VIDINT", "VIDTVTCS"],
        "video": {
            "type": "video", "duration": duration, "showName": "The China Show",
            "description": 'The CEO speaks exclusively on "Bloomberg: The China Show."',
            "id": asset, "isContentGated": False,
            "streams": [{"url": f"{SITE}/media-manifest/videos/android/WiFi/{asset}.m3u8?idType=BMMP"}],
        },
    }


def archive(*items, series="the-china-show"):
    query = {"queryKey": ["series", "btv", series], "state": {"data": {"pages": [{"items": items}]}}}
    props = {"state": {"queries": [query]}}
    row = "44:" + json.dumps(["$", "$L4c", None, props]) + "\n"
    return "".join(
        f'<script nonce="a">self.__next_f.push({json.dumps([1, chunk])})</script>'
        for chunk in (row[:173], row[173:])
    )


class ChinaShowSegmentsTest(unittest.TestCase):
    def test_longest_unprocessed_interview(self):
        a, b = story(), story("other", OTHER, 480000)
        page = archive(a, b)
        self.assertEqual(select_segment(page, DAY, set()), (a["url"], ASSET))
        processed = {source_key(a["url"] + "?tracking=1")}
        self.assertEqual(select_segment(page, DAY, processed), (b["url"], OTHER))
        self.assertIsNone(select_segment(page, DAY, processed | {source_key(b["url"])}))
        self.assertIsNone(select_segment(archive(a, story("alias")), DAY, processed))
        self.assertIsNone(select_segment(archive(a, story(asset=OTHER)), DAY, set()))

    def test_untrusted_stories(self):
        for updates in (
            {"publishedAt": "Dec 20th, 2026"}, {"url": story()["url"] + "?x=1"},
            {"url": story()["url"].replace("www.bloomberg.com", "example.org")},
            {"series": None}, {"type": "article"}, {"hasEpisodeNiCodes": True},
            {"niCodes": ["VIDTVTCS"]}, {"headline": "Full Episode"}, {"headline": "Live"},
            {"headline": "Market replay"}, {"dek": "Military spending"}, {"headline": "Trump speaks"},
        ):
            with self.subTest(updates=updates):
                self.assertIsNone(select_segment(archive({**story(), **updates}), DAY, set()))

    def test_unverified_or_wrong_video(self):
        for updates in (
            {"duration": 479999}, {"duration": 5590000}, {"duration": "798530"},
            {"id": OTHER}, {"streams": []}, {"isContentGated": True}, {"isLive": True},
            {"description": "An unrelated report"}, {"showName": "The Asia Trade"},
            {"description": "Originally aired on Bloomberg: The China Show."},
        ):
            with self.subTest(updates=updates):
                item = story()
                item["video"].update(updates)
                self.assertIsNone(select_segment(archive(item), DAY, set()))

    def test_malformed_missing_or_wrong_archive(self):
        for page in ("", archive(story(), series="other"), archive({}), archive(story("the-china-show-12-21")),
                     "<script>self.__next_f.push(not_json())</script>", json.dumps(story())):
            self.assertIsNone(select_segment(page, DAY, set()))
        self.assertIsNone(select_segment(archive(story()), "2026-12-20", set()))
        self.assertIsNone(select_segment(archive(story()), "bad-date", set()))
        for key in story()["video"]:
            item = story()
            del item["video"][key]
            self.assertIsNone(select_segment(archive(item), DAY, set()), key)
