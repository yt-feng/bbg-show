#!/usr/bin/env python3
"""Render one archived show plan against the corresponding original Bloomberg asset."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urljoin, urlsplit

import requests
from PIL import Image, ImageChops, ImageStat

from download_bloomberg_video import BROWSER_UA, hls_urls_from_manifest, parse_playlist_variants
from kc_commentary import COMMENTARY_VERSION, add_kc_commentary, fill_saved_comment_highlights
from kc_cutaways import ASSET_DIR, photo_panel, scheduled_cutaways
from kc_layout import MAIN_H, MAIN_Y, OUT_W
from subtitle_review import official_captions, review_show_subtitles
from render_clips_linux import output_name, relative_times, validate_video
from show_source_guard import UUID_RE, canonical_url, parse_show_date, validate_manifest

TOOLS = Path(__file__).resolve().parent


class SourceError(RuntimeError):
    """Safe to print without exposing signed media URLs."""


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def probe(path):
    result = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                             "stream=codec_type,codec_name,width,height,duration:format=duration,start_time",
                             "-of", "json", str(path)], capture_output=True, check=True, timeout=60)
    return json.loads(result.stdout)


def read_selection(metadata, show_date, show_type, index, headline=""):
    show, identity, archive = [json.loads((metadata / name).read_text(encoding="utf-8"))
                               for name in ("show.json", "source_identity.json", "highlight_plan.json")]
    if any(value != show_date for value in (identity["show_date"], show["SHOW_DATE"], archive.get("show_date"))):
        raise ValueError("Archive metadata does not match the requested show date")
    if show_type != identity["show_type"] or show_type != show["SHOW_TYPE"]:
        raise ValueError("Archive metadata does not match the requested show type")
    url = canonical_url(identity["canonical_url"])
    if url != canonical_url(show["SHOW_URL"]) or not UUID_RE.fullmatch(identity["asset_id"]):
        raise ValueError("Archived source URL or asset identity is inconsistent")
    if not 1 <= index <= len(archive["clips"]):
        raise ValueError(f"Clip index {index} outside the archived plan (1–{len(archive['clips'])})")
    clip = deepcopy(archive["clips"][index - 1])
    for key in ("kc_commentary", "cutaway_images", "comment", "subtitle_comments"):
        clip.pop(key, None)
    if headline.strip():
        headline = headline.strip()
        highlights = [term for term in clip.get("title_highlights", []) if isinstance(term, str) and term and term in headline]
        questions = re.split(r"[，,。！？!?；;]", headline.rstrip("？?"))
        if not highlights and headline.endswith(("？", "?")) and len(questions) > 1 and questions[-1].strip():
            highlights = [questions[-1].strip()]
        clip.update(title=headline, title_lines=[clip.get("speaker", ""), headline], title_highlights=highlights)
    start, end = float(clip["start"]), float(clip["end"])
    if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
        raise ValueError("Archived clip has invalid source times")
    public_url = urlsplit(url)._replace(query="", fragment="").geturl()
    clip.update(source_url=public_url, source_publisher="彭博社")
    return {"show_date": show_date, "show_type": show_type, "source_url": public_url, "clips": [clip]}, identity


def get(url, timeout=25):
    # Only the hostname and status go to stdout/stderr. Bloomberg CDN links
    # can contain short-lived query credentials.
    host = urlsplit(url).hostname
    if urlsplit(url).scheme != "https" or not host:
        raise SourceError("Expected an HTTPS source from the Bloomberg manifest")
    detail = "request failed"
    for attempt in range(3):
        try:
            response = requests.get(url, headers={"User-Agent": BROWSER_UA, "Referer": "https://www.bloomberg.com/"},
                                    timeout=(10, timeout))
            if response.ok:
                return response
            detail = f"HTTP {response.status_code}"
            if response.status_code < 500 and response.status_code != 429:
                break
        except requests.RequestException as exc:
            detail = type(exc).__name__
        if attempt < 2:
            time.sleep(attempt + 1)
    raise SourceError(f"{host}: {detail}")


def segments_for_clip(playlist, base, start, end):
    if any(tag in playlist for tag in ("#EXT-X-MAP:", "#EXT-X-KEY:", "#EXT-X-BYTERANGE:")):
        raise SourceError("The HLS packaging requires the original MP4 fallback")
    if "#EXT-X-ENDLIST" not in playlist:
        raise SourceError("The HLS source is not a complete on-demand program")
    segments = []
    cursor = 0.0
    duration = None
    discontinuity = False
    for raw in playlist.splitlines():
        line = raw.strip()
        if line.startswith("#EXTINF:"):
            duration = float(line.split(":", 1)[1].split(",", 1)[0])
        elif line == "#EXT-X-DISCONTINUITY":
            discontinuity = True
        elif duration is not None and line and not line.startswith("#"):
            segments.append((cursor, duration, urljoin(base, line), discontinuity))
            cursor += duration
            duration = None
            discontinuity = False
    selected = [i for i, (a, length, _, _) in enumerate(segments) if a < end + 0.2 and a + length > start]
    if not selected or cursor + 0.1 < end:
        raise SourceError("Archived interval outside the official HLS timeline")
    return segments[max(0, selected[0] - 1):selected[-1] + 2], cursor


def program_offset(first_segment, window_segment, nominal_offset, segment_length):
    # EXTINF can be rounded to integer seconds. TS uses the same 90 kHz
    # presentation clock throughout a continuous program. Subtract its real
    # first timestamp before mapping the archived full-show edit to this window.
    beginning = float(probe(first_segment)["format"]["start_time"])
    window = float(probe(window_segment)["format"]["start_time"])
    actual = (window - beginning) % (2**33 / 90000)
    if abs(actual - nominal_offset) > segment_length:
        raise SourceError("HLS timestamps differ from the archived program timeline by more than a segment")
    return actual


def encode_excerpt(source, target, offset, duration, *, remote=False, expected_height=1080):
    options = ["-rw_timeout", "20000000", "-user_agent", BROWSER_UA, "-ss", f"{offset:.4f}"] if remote else []
    command = ["ffmpeg", "-v", "error", "-nostdin", "-y", *options, "-i", str(source)]
    if not remote:
        command += ["-ss", f"{offset:.4f}"]
    command += ["-t", f"{duration:.4f}", "-map", "0:v:0", "-map", "0:a:0",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-threads", "2",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(target)]
    try:
        result = subprocess.run(command, capture_output=True, timeout=max(150, duration * 3 + 60))
    except subprocess.TimeoutExpired:
        raise SourceError("Original media extraction timed out") from None
    if result.returncode:
        raise SourceError(f"Original media extraction failed (ffmpeg {result.returncode})")
    media = probe(target)
    video = next((s for s in media["streams"] if s["codec_type"] == "video"), {})
    audio = next((s for s in media["streams"] if s["codec_type"] == "audio"), {})
    if not audio or not video.get("width") or not video.get("height"):
        raise SourceError("Official rendition must contain both video and audio")
    if expected_height is not None:
        expected_width = 1920 if expected_height == 1080 else 1280
        if (video["width"], video["height"]) != (expected_width, expected_height):
            raise SourceError(f"Official rendition must contain {expected_height}p video and an audio track")
    if any(abs(float(s["duration"]) - duration) > 0.35 for s in (video, audio)):
        raise SourceError("The decoded original does not cover the whole archived interval")
    return media


def extract_hls(master_url, start, end, work, height=1080):
    response = get(master_url)
    if "#EXT-X-KEY:" in response.text:
        raise SourceError("Encrypted HLS rendition")
    variants = parse_playlist_variants(response.text, response.url)
    choices = sorted((v for v in variants if v.height == height),
                     key=lambda v: v.bandwidth, reverse=True)
    if not choices:
        raise SourceError(f"No {height}p HLS rendition in this master")
    for variant in choices:
        try:
            media = get(variant.url) if variant.source_kind != "media" else response
            if "#EXT-X-DISCONTINUITY" in media.text:
                raise SourceError("Discontinuous HLS timebase needs the original MP4 timeline")
            selected, whole_duration = segments_for_clip(media.text, media.url, start, end)
            opening = segments_for_clip(media.text, media.url, 0, 0.001)[0][0]
            def download(pair):
                idx, segment = pair
                path = work / f"part_{idx:04}.ts"
                path.write_bytes(get(segment[2]).content)
                return path.name
            with ThreadPoolExecutor(max_workers=5) as pool:
                names = list(pool.map(download, enumerate(selected)))
            first = work / names[0]
            if selected[0][0] > 0:
                first = work / "program-first.ts"
                first.write_bytes(get(opening[2]).content)
            window_start = program_offset(first, work / names[0], selected[0][0], selected[0][1])
            if window_start > start:
                raise SourceError("Original HLS window starts after the requested cut")
            lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-PLAYLIST-TYPE:VOD",
                     f"#EXT-X-TARGETDURATION:{math.ceil(max(s[1] for s in selected))}"]
            for (_, length, _, discontinuity), name in zip(selected, names):
                if discontinuity:
                    lines.append("#EXT-X-DISCONTINUITY")
                lines.extend([f"#EXTINF:{length:.6f},", name])
            local = work / "original-window.m3u8"
            local.write_text("\n".join([*lines, "#EXT-X-ENDLIST", ""]), encoding="utf-8")
            probe_data = encode_excerpt(local, work / "source.mp4", start - window_start, end - start, expected_height=height)
            return {"transport": "official_hls", "cdn_host": urlsplit(variant.url).hostname,
                    "playlist_duration": round(whole_duration, 3), "playlist_window_start": round(selected[0][0], 3),
                    "window_start": round(window_start, 4), "timebase": "source_pts",
                    "segment_count": len(selected), "excerpt_probe": probe_data}
        except SourceError as exc:
            print(f"HLS rendition unavailable: {exc}", flush=True)
    raise SourceError("No usable original HD rendition in this HLS master")


def acquire_source(identity, start, end, work):
    asset = identity["asset_id"]
    url = f"https://www.bloomberg.com/media-manifest/embed?id={asset}&variant=LOOP&streamType=HD"
    manifest = get(url).json()
    if asset.casefold() != str(manifest.get("id", "")).casefold():
        raise SourceError("Official manifest asset differs from the archived program")
    issue = validate_manifest(manifest, identity["show_date"], identity["show_type"])
    if issue:
        raise SourceError("Official manifest date or program differs from the archive")
    # The caption URI may be signed. Only store parsed text inside the temporary work directory.
    captions = official_captions(manifest)
    if captions:
        write_json(work / "english-captions.json", captions)
    # Related stories and advertisement URLs elsewhere in the response must
    # never become input candidates for this clip.
    streams = {k: manifest.get(k) or [] for k in ("streams", "secureStreams")}
    for height in (1080, 720):
        for master in hls_urls_from_manifest(streams):
            try:
                return extract_hls(master, start, end, work, height)
            except SourceError as exc:
                print(f"Official HLS candidate unavailable: {exc}", flush=True)
        for media_url in (manifest.get("downloadURLs") or {}).values():
            if not isinstance(media_url, str) or urlsplit(media_url).scheme != "https":
                continue
            try:
                # Top Videos also publishes native portrait footage. Keep its original
                # geometry; the full-length studio shows use the archived HD framing.
                expected = None if identity["show_type"] == "top-videos" else height
                info = encode_excerpt(media_url, work / "source.mp4", start, end - start, remote=True, expected_height=expected)
                return {"transport": "official_mp4", "cdn_host": urlsplit(media_url).hostname,
                        "excerpt_probe": info}
            except SourceError as exc:
                print(f"Official MP4 candidate unavailable: {exc}", flush=True)
    raise SourceError("None of the original HD streams could supply the archived interval")


def rebase_plan(plan):
    local = deepcopy(plan)
    clip = local["clips"][0]
    for sub in clip.get("subtitles", []):
        start, end = relative_times(clip, sub)
        sub.update(start=start, end=end, relative_start=start, relative_end=end)
    clip["end"] = round(float(clip["end"]) - float(clip["start"]), 4)
    clip["start"] = 0.0
    return local


def audit_cutaways(movie, render_dir, clip):
    passages = [(*relative_times(clip, sub), sub) for sub in clip.get("subtitles", [])]
    slots = scheduled_cutaways(clip["end"] - clip["start"], passages, [])
    photos = {hashlib.sha256(photo_panel(path).tobytes()).digest(): path.name for path in ASSET_DIR.glob("*.jpg")}
    results = []
    for number, (start, end, _) in enumerate(slots, 1):
        path = render_dir / f"cutaway_{number:04d}.png"
        if not path.exists():
            continue
        with Image.open(path) as overlay:
            overlay = overlay.convert("RGB")
            filename = photos.get(hashlib.sha256(overlay.tobytes()).digest())
            expected = overlay.resize((90, 24), Image.Resampling.BOX)
        frame = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{(start+end)/2:.3f}",
                                "-i", str(movie), "-frames:v", "1", "-vf", f"crop={OUT_W}:{MAIN_H}:0:{MAIN_Y}",
                                "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], check=True, capture_output=True, timeout=45)
        actual = Image.frombytes("RGB", (OUT_W, MAIN_H), frame.stdout).resize(expected.size, Image.Resampling.BOX)
        difference = sum(ImageStat.Stat(ImageChops.difference(actual, expected)).mean) / 3
        if difference > 10:
            raise ValueError(f"Cutaway {number} differs from its encoded midpoint (mean error {difference:.2f}/255)")
        entry = {"start": start, "end": end, "type": "original_image" if filename else "commentary_graphic",
                 "rendered_frame_mean_absolute_error_0_255": round(difference, 2)}
        if filename:
            entry["asset"] = filename
        results.append(entry)
    return results


def reuse_reviewed_copy(plan, identity, directory, index):
    """Keep the approved clip and clock fixed while testing a new layout."""
    receipt = json.loads((directory / "receipt.json").read_text(encoding="utf-8"))
    previous = json.loads((directory / "highlight_plan.json").read_text(encoding="utf-8"))
    clip = plan["clips"][0]
    if (receipt.get("asset_id") != identity["asset_id"] or receipt.get("archive_clip_index") != index
            or previous.get("show_date") != plan["show_date"] or len(previous["clips"]) != 1):
        raise ValueError("The reviewed preview must belong to the selected show and source clip")
    old = previous["clips"][0]
    def cue_clock(items):
        return [(s.get("index"), s.get("start"), s.get("end"), s.get("relative_start"),
                 s.get("relative_end"), s.get("en")) for s in items]
    if (any(old.get(key) != clip.get(key) for key in ("start", "end", "speaker"))
            or cue_clock(old["subtitles"]) != cue_clock(clip["subtitles"])):
        raise ValueError("The reviewed preview has a different interview interval or English cue clock")
    clip["subtitle_review"] = old["subtitle_review"]
    clip["kc_commentary"] = old["kc_commentary"]
    for dest, source in zip(clip["subtitles"], old["subtitles"]):
        for key in ("zh", "zh_filtered", "zh_highlights"):
            if key in source:
                dest[key] = source[key]
    return receipt["rendered_mp4_sha256"]


def run(args):
    if not args.reviewed_preview and not os.environ.get("DEEPSEEK_API_KEY", "").strip():
        raise ValueError("DEEPSEEK_API_KEY is required to generate fresh KC commentary")
    date = parse_show_date(args.show_date, context="--show-date")
    metadata = args.metadata_dir or Path("rendered-clips") / date
    plan, identity = read_selection(metadata, date, args.show_type, args.clip_index, args.headline)
    clip = plan["clips"][0]
    args.work_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.work_dir, prefix="preview-") as tmp:
        work = Path(tmp)
        source = acquire_source(identity, clip["start"], clip["end"], work)
        previous_fingerprint = None
        if args.reviewed_preview:
            previous_fingerprint = reuse_reviewed_copy(plan, identity, args.reviewed_preview, args.clip_index)
            fill_saved_comment_highlights(plan)
        else:
            captions = work / "english-captions.json"
            review_show_subtitles(plan, json.loads(captions.read_text(encoding="utf-8")) if captions.is_file() else [])
            add_kc_commentary(plan)
        subtitle_review = clip.get("subtitle_review") or {}
        if subtitle_review.get("status") != "reviewed":
            raise ValueError("The published-show preview requires a completed Chinese subtitle review")
        commentary = clip.get("kc_commentary") or {}
        if (not commentary.get("cards") or commentary.get("status") != "ready"
                or commentary.get("search_status") != "retrieved"
                or (not previous_fingerprint and commentary.get("version") != COMMENTARY_VERSION)):
            raise ValueError("Preview needs complete fresh commentary, successful web retrieval and the current commentary version")
        local = rebase_plan(plan)
        local_plan = work / "render-plan.json"
        write_json(local_plan, local)
        render_dir = work / "overlays"
        video_dir = work / "rendered"
        subprocess.run([sys.executable, str(TOOLS / "render_clips_linux.py"), "--source", str(work / "source.mp4"),
                        "--plan", str(local_plan), "--work-dir", str(render_dir), "--out-dir", str(video_dir),
                        "--threads", str(args.threads)], check=True)
        movie = video_dir / output_name(1, clip)
        validate_video(movie, clip["end"] - clip["start"])
        cutaways = audit_cutaways(movie, render_dir / "clip_01", local["clips"][0])
        receipt = {"show_date": date, "show_type": args.show_type, "archive_clip_index": args.clip_index,
                   "archive_plan_sha256": hashlib.sha256((metadata / "highlight_plan.json").read_bytes()).hexdigest(),
                   "code_sha": os.environ.get("GITHUB_SHA"), "archive_sha": os.environ.get("PREVIEW_ARCHIVE_SHA"),
                   "headline_override": bool(args.headline.strip()), "title": clip["title"], "speaker": clip.get("speaker"),
                   "source_url": plan["source_url"], "asset_id": identity["asset_id"],
                   "source_start": clip["start"], "source_end": clip["end"], "source": source,
                   "commentary_status": commentary.get("status"), "search_status": commentary.get("search_status"),
                   "subtitle_review": subtitle_review, "replayed_preview_sha256": previous_fingerprint,
                   "commentary_version": commentary.get("version"), "pages_reviewed": commentary.get("pages_reviewed", 0),
                   "facts_used": commentary.get("facts_used", 0),
                   "commentary_cards": len(commentary["cards"]), "cutaways": cutaways, "output_probe": probe(movie),
                   "rendered_mp4_sha256": hashlib.sha256(movie.read_bytes()).hexdigest()}
        args.out_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(movie, args.out_dir / "preview.mp4")
        write_json(args.out_dir / "highlight_plan.json", plan)
        write_json(args.out_dir / "receipt.json", receipt)
        print(f"Verified {len(cutaways)} composited cutaways in {args.out_dir / 'preview.mp4'}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--show-date", required=True)
    parser.add_argument("--show-type", required=True, choices=("china", "weekend"))
    parser.add_argument("--clip-index", required=True, type=int)
    parser.add_argument("--headline", default="")
    parser.add_argument("--reviewed-preview", type=Path, help="Reuse reviewed copy and subtitles from a previous preview")
    parser.add_argument("--metadata-dir", type=Path)
    parser.add_argument("--work-dir", type=Path, default=Path("work/show-preview"))
    parser.add_argument("--out-dir", type=Path, default=Path("work/preview-artifact"))
    parser.add_argument("--threads", type=int, default=2)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
