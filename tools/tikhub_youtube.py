"""Optional TikHub backup for public YouTube uploads. Keep signed URLs in memory."""
from __future__ import annotations

import http.client
import json
import math
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import time
import urllib.error
import urllib.parse
import urllib.request


_API = "https://api.tikhub.io/api/v1/youtube/web_v2/"
_ENDPOINTS = {"get_channel_videos", "get_video_info_v2", "get_video_streams_v2"}
_CHUNK = 8 * 1024 * 1024
_ERRORS = (OSError, http.client.HTTPException, ValueError, TypeError, OverflowError)


def _media_url(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url)
    return (parsed.scheme == "https" and parsed.username is None and parsed.port in (None, 443)
            and bool(re.fullmatch(r"[a-zA-Z0-9.-]+\.googlevideo\.com", parsed.hostname or "")))


class _MediaRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _media_url(req.full_url) and _media_url(newurl):
            return super().redirect_request(req, fp, code, msg, headers, newurl)
        return None


# The API never follows redirects. Only media requests may follow CDN redirects.
_opener = urllib.request.build_opener(_MediaRedirects())


def get_data(endpoint: str, **params: str) -> dict:
    key = os.environ.get("TIKHUB_API_KEY", "").strip()
    if not key or endpoint not in _ENDPOINTS:
        return {}
    # On a transient API error, the alternate public metadata API can still
    # return the complete episode fields. Never relax the caller's checks.
    alternate = "get_video_info" if endpoint == "get_video_info_v2" else endpoint
    for attempt, name in enumerate((endpoint, alternate)):
        try:
            url = _API + name + "?" + urllib.parse.urlencode(params)
            request = urllib.request.Request(url, headers={"User-Agent": "bbg-show/1.0",
                                                          "Accept": "application/json"})
            request.add_unredirected_header("Authorization", "Bearer " + key)
            with _opener.open(request, timeout=30) as response:
                payload = json.loads(response.read(8 * 1024 * 1024))
            if isinstance(payload, dict) and payload.get("code") == 200 and isinstance(payload.get("data"), dict):
                return payload["data"]
            return {}
        except _ERRORS as exc:
            # HTTP errors can include signed URLs. Never print the exception text.
            print(f"TikHub {name} unavailable ({getattr(exc, 'code', type(exc).__name__)})", flush=True)
            if attempt or getattr(exc, "code", 0) not in (0, 400, 408, 500, 502, 503, 504):
                break
            time.sleep(1)
    return {}


def _save_stream(stream: dict, target: Path) -> None:
    url = stream["url"]
    size = int(stream.get("content_length") or 0)
    if not _media_url(url) or not 0 < size <= 4 * 1024**3:
        raise ValueError("Invalid stream")
    with target.open("wb") as out:
        for offset in range(0, size, _CHUNK):
            end = min(offset + _CHUNK, size) - 1
            length = end - offset + 1
            for attempt in range(3):
                req = urllib.request.Request(url, headers={"Range": f"bytes={offset}-{end}"})
                try:
                    with _opener.open(req, timeout=60) as response:
                        if (response.status != 206 or
                                response.headers.get("Content-Range") != f"bytes {offset}-{end}/{size}"):
                            raise ValueError("Mismatched media range")
                        block = response.read(length + 1)
                        if len(block) != length:
                            raise OSError("Truncated media range")
                        url = response.geturl()
                    break
                except (OSError, http.client.HTTPException) as exc:
                    if attempt == 2 or getattr(exc, "code", 0) in (400, 401, 403, 404, 410):
                        raise
                    time.sleep(attempt + 1)
            out.write(block)


def _validate(path: Path, duration: float) -> None:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "json", str(path)],
        check=True, capture_output=True, timeout=60,
    )
    streams = json.loads(result.stdout)["streams"]
    for kind in ("video", "audio"):
        if not any(s.get("codec_type") == kind and abs(float(s.get("duration") or 0) - duration) <= 3
                   for s in streams):
            raise ValueError(f"Missing or incomplete {kind} stream")


def download(video_id: str, output: Path) -> bool:
    """Try one signed-stream request per fallback. Publish only a complete A/V file."""
    if not os.environ.get("TIKHUB_API_KEY") or not re.fullmatch(r"[a-zA-Z0-9_-]{11}", video_id):
        return False
    print(f"Trying TikHub for YouTube video {video_id}", flush=True)
    data = get_data("get_video_streams_v2", video_id=video_id)
    if data.get("video_id") != video_id or data.get("is_live") is not False:
        return False
    try:
        duration = float(data.get("length_seconds") or 0)
        if not math.isfinite(duration) or duration <= 0:
            return False
        tracks = {str(row.get("itag")): row for group in ("adaptive_formats", "formats")
                  for row in data.get(group) or [] if isinstance(row, dict) and isinstance(row.get("url"), str)
                  and row["url"] and row.get("content_length")}
        # H.264 video + AAC, then the muxed MP4 if separate tracks are unavailable.
        for ids in (("137", "140"), ("136", "140"), ("135", "140"), ("18",)):
            if not all(tag in tracks for tag in ids):
                continue
            output.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=output.parent) as root:
                source = Path(root) / "video"
                _save_stream(tracks[ids[0]], source)
                if len(ids) == 2:
                    audio = Path(root) / "audio"
                    _save_stream(tracks[ids[1]], audio)
                    merged = Path(root) / "merged.mp4"
                    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(source), "-i", str(audio),
                                    "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", str(merged)],
                                   check=True, capture_output=True, timeout=360)
                    source = merged
                _validate(source, duration)
                source.replace(output)
            print(f"TikHub verified video and audio ({duration:.0f}s, itags {'+'.join(ids)})", flush=True)
            return True
    except _ERRORS + (KeyError, subprocess.SubprocessError) as exc:
        print(f"TikHub stream unavailable ({getattr(exc, 'code', type(exc).__name__)})", flush=True)
    return False
