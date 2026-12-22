"""Verify full China Show episodes on Bloomberg Television's own YouTube channel."""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from download_bloomberg_video import BROWSER_UA
from scrape_top_videos import YOUTUBE_CHANNEL_ID
from show_source_guard import dates_in_text
from top_video_sources import canonical_source_url


SEARCH_URL = "https://www.youtube.com/@markets/search?query=The%20China%20Show"
MAX_WATCH_PAGES = 5
MAX_CHANNEL_PAGES = 3
MAX_CHANNEL_DETAILS = 8
METADATA_ERRORS = (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, IndexError,
                   AttributeError, RecursionError, OverflowError)
SHANGHAI = ZoneInfo("Asia/Shanghai")
SHOW = re.compile(r"\bThe China Show\b", re.I)
OPENING = re.compile(
    r"^\s*0{1,2}:00(?::00)?\s*[-–—:]\s*(?:Bloomberg:\s*)?The China Show opens\b", re.I | re.M
)
REPLAY = re.compile(r"\b(?:republish\w*|first aired|originally aired|rerun|rebroadcast|replay)\b", re.I)
LIVE_TITLE = re.compile(r"\b(?:live(?:stream)?|upcoming|premiere)\b", re.I)


def _page_data(url: str, name: str, timeout: int) -> dict:
    """Decode the public JSON assignment without evaluating page scripts."""
    result = subprocess.run(
        ["curl", "-fsS", "--proto", "=https", "--max-time", str(timeout),
         "--connect-timeout", str(min(5, timeout)), "--max-filesize", "8388608",
         "-A", BROWSER_UA, url],
        check=True, capture_output=True, timeout=timeout + 2,
    )
    source = result.stdout.decode("utf-8")
    marker = re.search(rf"\bvar\s+{name}\s*=\s*", source)
    if not marker:
        raise ValueError(f"No {name} on public page")
    payload, _ = json.JSONDecoder().raw_decode(source, marker.end())
    if not isinstance(payload, dict):
        raise ValueError(f"Unexpected {name} format")
    return payload


def _videos(node):
    if isinstance(node, dict):
        if isinstance(node.get("videoRenderer"), dict):
            yield node["videoRenderer"]
        else:
            for child in node.values():
                yield from _videos(child)
    elif isinstance(node, list):
        for child in node:
            yield from _videos(child)


def _dates_agree(text: str, target: date) -> bool:
    # Include abbreviated US titles and correction notes such as "Dec. 11, 2026".
    if dates_in_text(text) - {target.isoformat()}:
        return False
    for month, day, year in re.findall(r"(?<!\d)(\d{1,2})[/-](\d{1,2})[/-](\d{2})(?!\d)", text):
        if (int(month), int(day), 2000 + int(year)) != (target.month, target.day, target.year):
            return False
    for month, day, year in re.findall(
        r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),?\s+(20\d\d)\b",
        text, re.I,
    ):
        if (month.lower(), int(day), int(year)) != (target.strftime("%b").lower(), target.day, target.year):
            return False
    return True


def _relative_day(age: str, target: date) -> int:
    """Only prune clearly older (-1) or newer (+1) uploads. Never confirm a date here."""
    match = re.fullmatch(r"(\d+)\s*(min(?:ute)?s?|h(?:our)?s?|d(?:ay)?s?|w(?:eek)?s?|mo(?:nth)?s?|y(?:ear)?s?) ago",
                         age, re.I)
    if not match:
        return 0
    unit = {"min": 1/60, "h": 1, "d": 24, "w": 168, "mo": 672, "y": 8760}
    hours = next(n for prefix, n in unit.items() if match[2].lower().startswith(prefix))
    start = datetime.combine(target, time.min, SHANGHAI)
    elapsed = (datetime.now(SHANGHAI) - start).total_seconds() / 3600
    # The site rounds down the age. Allow an extra hour for stale listings.
    if int(match[1]) * hours > elapsed + 1:
        return -1
    return int((int(match[1]) + 1) * hours < elapsed - 25)


def _candidate_ids(listing: dict, target: date) -> set[str]:
    if listing["metadata"]["channelMetadataRenderer"]["externalId"] != YOUTUBE_CHANNEL_ID:
        return set()
    ids = set()
    for item in _videos(listing.get("contents")):
        video_id = item.get("videoId", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) or "upcomingEventData" in item:
            continue
        owner = item.get("ownerText", {}).get("runs", [])
        if not owner or owner[0]["navigationEndpoint"]["browseEndpoint"]["browseId"] != YOUTUBE_CHANNEL_ID:
            continue
        text = " ".join(run.get("text", "") for key in ("title", "descriptionSnippet")
                        for run in item.get(key, {}).get("runs", []))
        if not SHOW.search(text) or not _dates_agree(text, target):
            continue
        if not _relative_day(item.get("publishedTimeText", {}).get("simpleText", ""), target):
            ids.add(video_id)
    return ids


def _episode_matches(title: str, description: str, published_at: str, target: date) -> bool:
    published = datetime.fromisoformat(published_at)
    if (published.tzinfo is None or published.astimezone(SHANGHAI).date() != target
            or published > datetime.now(SHANGHAI)):
        return False
    text = title + "\n" + description
    return bool(
        not LIVE_TITLE.search(title) and (SHOW.search(title) or SHOW.search(description.partition("\n")[0]))
        and OPENING.search(description) and not REPLAY.search(text) and _dates_agree(text, target)
    )


def _metadata(endpoint: str, **params: str) -> dict:
    if not os.getenv("TIKHUB_API_KEY", "").strip():
        raise ValueError("Optional channel metadata unavailable")
    from tikhub_youtube import get_data

    return get_data(endpoint, **params)


def _channel_ids(target: date) -> set[str]:
    """Scan recent public uploads. Headlines may omit the show and descriptions can be empty."""
    params = {"channel_id": YOUTUBE_CHANNEL_ID, "language_code": "en-US"}
    ids = set()
    seen = set()
    for page in range(MAX_CHANNEL_PAGES):
        data = _metadata("get_channel_videos", **params)
        # Only the initial response is guaranteed to carry channel metadata.
        if (not page or "channel" in data) and data["channel"]["id"] != YOUTUBE_CHANNEL_ID:
            return set()
        videos = data["videos"]
        for video in videos:
            video_id = video.get("video_id", "")
            if (re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) and not video.get("is_live")
                    and re.fullmatch(r"0*[1-9]\d*:[0-5]\d:[0-5]\d", video.get("duration") or "")
                    and not _relative_day(video.get("published_time", ""), target)):
                ids.add(video_id)
                if len(ids) > MAX_CHANNEL_DETAILS:
                    return set()
        token = data.get("continuation_token")
        if not token or (videos and _relative_day(videos[-1].get("published_time", ""), target) < 0):
            return ids
        if token in seen or not videos:
            return set()
        seen.add(token)
        params["continuation_token"] = token
    return set()  # An unfinished day cannot establish a unique upload.


def _channel_matches(video_id: str, target: date) -> bool:
    data = _metadata("get_video_info_v2", video_id=video_id)
    return (data["video_id"] == video_id and data["channel_id"] == YOUTUBE_CHANNEL_ID
            and data["playability_status"] == "OK" and int(data["length_seconds"]) >= 3600
            and all(data[k] is False for k in ("is_live_content", "is_private", "is_unlisted"))
            and _episode_matches(data["title"], data["description"], data["publish_date"], target))


def _watch_matches(video_id: str, target: date, timeout: int) -> bool:
    try:
        url = canonical_source_url("", video_id)
        player = _page_data(url, "ytInitialPlayerResponse", timeout)
        status = player["playabilityStatus"]["status"]
        if status == "LIVE_STREAM_OFFLINE":
            return False
        if status == "OK":
            video = player["videoDetails"]
            micro = player["microformat"]["playerMicroformatRenderer"]
            return (video["videoId"] == video_id and video["channelId"] == YOUTUBE_CHANNEL_ID
                    and micro["externalChannelId"] == YOUTUBE_CHANNEL_ID and not micro.get("liveBroadcastDetails")
                    and not any(video.get(k) for k in ("isLive", "isLiveContent", "isUpcoming", "isPrivate", "isUnlisted"))
                    and int(video["lengthSeconds"]) >= 3600
                    and _episode_matches(video["title"], video["shortDescription"], micro["publishDate"], target))
    except METADATA_ERRORS:
        pass
    return _channel_matches(video_id, target)


def find_official_episode(show_date: str, timeout: int = 12) -> str:
    """Return a single verified watch URL, otherwise keep the episode pending."""
    try:
        target = date.fromisoformat(show_date)
        timeout = max(1, min(12, timeout))
        try:
            listing = _page_data(SEARCH_URL, "ytInitialData", timeout)
            ids = _candidate_ids(listing, target)
        except METADATA_ERRORS:
            ids = set()
        if len(ids) > MAX_WATCH_PAGES:
            return ""
        direct = bool(ids)
        found = ""
        for video_id in sorted(ids or _channel_ids(target)):
            matches = _watch_matches(video_id, target, timeout) if direct else _channel_matches(video_id, target)
            if matches:
                if found:
                    return ""
                found = canonical_source_url("", video_id)
        return found
    except METADATA_ERRORS:
        # Unavailable or malformed metadata cannot rule out a second match.
        return ""
