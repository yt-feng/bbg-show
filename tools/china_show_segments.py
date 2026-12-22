"""Find a standalone interview in Bloomberg's public China Show archive."""

from __future__ import annotations

import json
import re
from datetime import date

from top_video_sources import source_key
from trump_filter import is_excluded_topic


SITE = "https://www.bloomberg.com"
SERIES = SITE + "/btv/series/the-china-show"
PUSH = re.compile(r"<script\b[^>]*>\s*self\.__next_f\.push\((.*?)\)\s*;?\s*</script>", re.S)
EXCLUDE = re.compile(
    r"\b(?:live(?:stream)?|replay|rerun|rebroadcast|first aired|originally aired|full (?:show|episode)|"
    r"news (?:brief|update)|headlines)\b", re.I,
)


def _archive(series_html: str):
    # React Flight records can span several pushes. Only decode JSON data rows.
    chunks = []
    for raw in PUSH.findall(series_html):
        payload = json.loads(raw)
        if isinstance(payload, list) and len(payload) == 2 and payload[0] == 1 and isinstance(payload[1], str):
            chunks.append(payload[1])
    for row in "".join(chunks).split("\n"):
        if not re.match(r"^[0-9a-f]+:\[", row) or '"the-china-show"' not in row:
            continue
        node = json.loads(row.partition(":")[2])
        if len(node) != 4 or node[0] != "$" or not isinstance(node[3], dict):
            continue
        for query in node[3].get("state", {}).get("queries", []):
            if query.get("queryKey") != ["series", "btv", "the-china-show"]:
                continue
            for page in query["state"]["data"]["pages"]:
                yield from page["items"]


def _interview(item: dict, day: date) -> tuple[int, str, str] | None:
    video, codes = item["video"], item["niCodes"]
    if (item["type"] != "video" or video["type"] != "video" or video["isContentGated"] is not False
            or item["hasEpisodeNiCodes"] is not False or video["showName"] != "The China Show"
            or item["series"]["url"] != SERIES or not isinstance(codes, list)
            or not {"FULLINTV", "VIDINT", "VIDTVTCS"}.issubset(codes)
            or {"VIDTVFULL", "LIVE", "REPLAY"}.intersection(codes)
            or video.get("isLive") or video.get("isReplay")):
        return None
    duration = video["duration"]
    if not isinstance(duration, int) or not 480_000 <= duration < 3_600_000:
        return None

    slug, url, asset = item["slug"], item["url"], video["id"]
    if (not re.fullmatch(rf"{day.isoformat()}/[a-z0-9-]+-video", slug)
            or url != f"{SITE}/news/videos/{slug}" or "/the-china-show-" in slug
            or not re.fullmatch(rf"{day:%b} {day.day}(?:st|nd|rd|th), {day.year}", item["publishedAt"])
            or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", asset)):
        return None
    manifest = f"{SITE}/media-manifest/videos/android/WiFi/{asset}.m3u8?idType=BMMP"
    if not any(stream.get("url") == manifest for stream in video["streams"]):
        return None
    headline, description = item["headline"], video["description"]
    if not headline.strip() or not re.search(r"\bBloomberg:\s*The China Show\b", description, re.I):
        return None
    text = " ".join((url, headline, description, item.get("dek", ""), video.get("webTitle", "")))
    if EXCLUDE.search(text) or is_excluded_topic(text):
        return None
    return duration, url, asset


def select_segment(series_html: str, show_date: str, processed: set[str]) -> tuple[str, str] | None:
    """Return the longest unprocessed, verified interview for the requested day."""
    try:
        day = date.fromisoformat(show_date)
        candidates = {}
        for item in _archive(series_html):
            try:
                match = _interview(item, day)
            except (AttributeError, KeyError, TypeError):
                continue
            if match is None:
                continue
            duration, url, asset = match
            if url in candidates and candidates[url] != (duration, asset):
                return None
            candidates[url] = (duration, asset)
        seen = {asset for url, (_, asset) in candidates.items() if source_key(url) in processed}
        best = max(((ms, url, asset) for url, (ms, asset) in candidates.items() if asset not in seen), default=None)
        return best[1:] if best else None
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return None
