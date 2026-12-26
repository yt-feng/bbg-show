#!/usr/bin/env python3
"""Render vertical bilingual highlight clips on Linux using Pillow overlays + ffmpeg.

Port of vid_cut/render_highlight_clips.py for GitHub Actions (Linux).
Uses render_overlays_pillow.py instead of Swift, libx264 instead of VideoToolbox.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kc_cutaways import render_cutaways, verify_cutaways
from kc_highlights import choose_comment_highlights
from kc_opening import DURATION_TAG, active_series, configure, midpoint_cover_enabled, poster_time
from kc_opening_art import COVER_FILE, LEGACY_COVER_FILE, POSTER_FILE, cover_filter, render_cover
from render_overlays_pillow import caption_pages
from kc_commentary import editorial_problem, editorial_required
from kc_framing import analyse, framing_filter, framing_mode
from kc_layout import (  # noqa: E402
    COVER_ART_Y, COVER_H, COVER_SECONDS, COVER_W, LAYOUT_VERSION, POSTER_SECONDS,
    CAPTION_H, CAPTION_W, CAPTION_Y, COMMENT_H, COMMENT_W, COMMENT_Y,
    MAIN_H, MAIN_Y, OUT_H, OUT_W, PANEL_Y, source_publisher,
)
from trump_filter import is_trump_related  # noqa: E402
from wording_guard import placeholder_comment, sanitize_zh_wording  # noqa: E402


MAIN_DEDUPE_FILTER = "eq=brightness=0.006:contrast=1.018:saturation=1.012:gamma=1.002,unsharp=5:5:0.12"
AUDIO_DEDUPE_FILTER = (
    "highpass=f=72,lowpass=f=18500,"
    "acompressor=threshold=-20dB:ratio=1.08:attack=12:release=160,"
    "equalizer=f=3200:t=q:w=1.2:g=0.25,volume=1.012"
)
CHUNKED_SUBTITLE_THRESHOLD = 24
CHUNKED_SUBTITLES_PER_PIECE = 8
MIN_PIECE_SECONDS = 0.001
# Seeking a fresh source input for a sub-frame interval can leave ffmpeg's
# overlay framesync waiting forever. Keep a few frames per seek at normal
# source frame rates; merge short intervals instead of dropping their overlays.
MIN_RENDER_PIECE_SECONDS = 0.1
TimedOverlay = tuple[Path, float, float, int]
SENSITIVE_ZH_TERMS = [
    "投资",
    "革命",
]
PARAPHRASE_ZH_TERMS = [
    ("投资者", "市场参与者"),
    ("投资主题", "主线"),
    ("中国股票", "中国市场"),
    ("中国股", "中国市场"),
    ("A 股", "内地市场"),
    ("A股", "内地市场"),
    ("港股", "香港市场"),
    ("美股", "美国市场"),
    ("零股交易", "不足一手的交易"),
    ("零股", "零散份额"),
    ("持股市值", "持仓市值"),
    ("持股占比", "持仓占比"),
    ("股市", "市场"),
    ("股票", "权益资产"),
    ("个股", "单家公司"),
    ("股", "权益"),
]


class RenderError(RuntimeError):
    """A render stage failed or produced an incomplete video."""


class RenderTimeoutError(RenderError):
    """A subprocess did not finish within either bounded attempt."""


def stage_timeout(duration: float) -> int:
    if not math.isfinite(duration) or duration <= 0:
        raise RenderError(f"Invalid clip duration: {duration}")
    # Normal cloud renders take about 2-3 times the media duration. Leave room
    # for slower runners while bounding a stalled ffmpeg invocation.
    return max(180, math.ceil(120 + duration * 6))


def run_render_command(
    command: list[str],
    *,
    stage: str,
    duration: float,
    outputs: tuple[Path, ...] = (),
    timeout: int | None = None,
    capture_output: bool = False,
) -> subprocess.CompletedProcess:
    limit = timeout if timeout is not None else stage_timeout(duration)
    for attempt in (1, 2):
        for path in outputs:
            path.unlink(missing_ok=True)
        started = time.monotonic()
        print(f"RENDER_STAGE_START stage={stage} attempt={attempt}/2 timeout={limit}s", flush=True)
        try:
            result = subprocess.run(
                command, check=True, timeout=limit,
                capture_output=capture_output, text=capture_output,
            )
        except subprocess.TimeoutExpired as exc:
            for path in outputs:
                path.unlink(missing_ok=True)
            print(f"RENDER_STAGE_TIMEOUT stage={stage} attempt={attempt}/2", flush=True)
            if attempt == 2:
                raise RenderTimeoutError(f"{stage} timed out twice after {limit}s per attempt") from exc
        except BaseException as exc:
            for path in outputs:
                path.unlink(missing_ok=True)
            print(f"RENDER_STAGE_FAILED stage={stage} error={type(exc).__name__}", flush=True)
            raise
        else:
            print(f"RENDER_STAGE_DONE stage={stage} elapsed={time.monotonic() - started:.1f}s", flush=True)
            return result
    raise AssertionError("unreachable render retry state")


def validate_video(path: Path, duration: float, *, published=False) -> None:
    """Require readable audio/video packets and the planned duration before publishing."""
    stage_timeout(duration)
    if not path.is_file() or path.stat().st_size == 0:
        raise RenderError(f"Missing or empty rendered video: {path}")
    result = run_render_command(
        [
            "ffprobe", "-v", "error", "-count_packets",
            "-show_entries", "format=duration:format_tags=comment:stream=codec_type,duration,width,height,nb_read_packets",
            "-of", "json", str(path),
        ],
        stage=f"validate {path.name}", duration=duration,
        timeout=max(60, math.ceil(duration)), capture_output=True,
    )
    try:
        payload = json.loads(result.stdout)
        if published:
            # A speaker repair retains the original MP4, including any existing
            # opener. The archived plan stays on the source interview clock.
            tag = payload.get("format", {}).get("tags", {}).get("comment", "")
            if tag.startswith(DURATION_TAG):
                offset = float(tag.split("=", 1)[1])
                if not 1.8 < offset < 13:
                    raise ValueError("invalid opening duration")
                duration += offset
        streams = payload["streams"]
        video = next(item for item in streams if item.get("codec_type") == "video")
        audio = next(item for item in streams if item.get("codec_type") == "audio")
        if result.stderr.strip():
            raise ValueError("ffprobe reported unreadable media packets")
        if (int(video["width"]), int(video["height"])) != (OUT_W, OUT_H):
            raise ValueError("unexpected video dimensions")
        tolerance = max(0.5, duration * 0.01)
        for stream in (video, audio):
            actual = float(stream.get("duration", payload["format"]["duration"]))
            if not math.isfinite(actual) or abs(actual - duration) > tolerance:
                raise ValueError(f"{stream['codec_type']} duration {actual} does not match {duration}")
            if int(stream["nb_read_packets"]) < 1:
                raise ValueError(f"no readable {stream['codec_type']} packets")
    except (ValueError, TypeError, KeyError, StopIteration) as exc:
        raise RenderError(f"Incomplete rendered video {path.name}: {exc}") from exc


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Source video MP4")
    parser.add_argument("--plan", type=Path, required=True, help="highlight_plan.json")
    parser.add_argument("--out-dir", type=Path, default=Path("clips_final"))
    parser.add_argument("--work-dir", type=Path, default=Path("work/render"))
    parser.add_argument("--only", help="Render specific clip indexes (e.g. 1,2 or 1-3)")
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--append-after", type=Path, help="Preserve the published prefix of a speaker repair plan")
    args = parser.parse_args()

    if not args.source.exists():
        raise SystemExit(f"Source video not found: {args.source}")
    if not args.plan.exists():
        raise SystemExit(f"Plan not found: {args.plan}")

    payload = json.loads(args.plan.read_text(encoding="utf-8"))
    clips = payload.get("clips", [])
    if not clips:
        raise SystemExit("No clips in plan")

    selected = parse_only(args.only, len(clips))
    if args.append_after:
        previous = json.loads(args.append_after.read_text(encoding="utf-8"))["clips"]
        if args.only or args.force or not previous or clips[:len(previous)] != previous:
            raise RenderError("Speaker repair must append to the exact published plan")
        for index, retained in enumerate(previous, 1):
            validate_video(args.out_dir / output_name(index, retained), duration_of(retained), published=True)
        selected = [index for index in selected if index > len(previous)]
        if not selected:
            print("Speaker repair retained all published clips and added no new clips.")
            return
    args.out_dir.mkdir(parents=True, exist_ok=True)
    args.work_dir.mkdir(parents=True, exist_ok=True)

    renderer = Path(__file__).with_name("render_overlays_pillow.py")
    if not renderer.exists():
        raise SystemExit(f"Pillow renderer not found: {renderer}")

    plan_publisher = payload.get("source_publisher") or source_publisher(payload.get("source_url"))
    renderable = []
    skipped_sensitive_topic = 0
    for one_based in selected:
        clip = clips[one_based - 1]
        if not clip.get("source_publisher"):
            publisher = source_publisher(clip["source_url"]) if clip.get("source_url") else plan_publisher
            clip = dict(clip, source_publisher=publisher)
        if is_trump_related(clip):
            skipped_sensitive_topic += 1
            print(f"[{one_based}/{len(clips)}] Skipping sensitive-topic clip: {clip.get('title', '')}", flush=True)
            continue
        if editorial_required(clip) or clip.get("kc_commentary"):
            problem = editorial_problem(clip)
            if problem:
                raise RenderError(f"Clip {one_based} needs complete KC commentary: {problem}. "
                                  f"Repair the plan with tools/kc_commentary.py --plan {args.plan}")
        renderable.append((one_based, clip))

    series = active_series()
    wide_opening = midpoint_cover_enabled()
    mode = framing_mode()
    rendered_count = 0
    for one_based, clip in renderable:
        if series:
            clip = configure(clip, series)
            clip["wide_opening"] = wide_opening
        output = args.out_dir / output_name(one_based, clip)
        clip_dir = args.work_dir / f"clip_{one_based:02d}"
        receipt = clip_dir / "rendered-commentary.json"
        plan_sha = hashlib.sha256(json.dumps(clip, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        if output.exists() and not args.force:
            try:
                validate_video(output, duration_of(clip), published=True)
            except RenderTimeoutError:
                # A slow probe does not prove that an existing published file is bad.
                raise
            except (RenderError, subprocess.CalledProcessError) as exc:
                print(f"[{one_based}/{len(clips)}] Removing incomplete output before rendering: {output} ({exc})", flush=True)
                output.unlink()
            else:
                # Even clips without captions contain layout-dependent frames.
                try:
                    prior = json.loads(receipt.read_text())
                except (FileNotFoundError, ValueError):
                    prior = {}
                if (isinstance(prior, dict) and prior.get("layout_version") == LAYOUT_VERSION
                        and prior.get("framing_mode") == mode and prior.get("plan_sha256") == plan_sha):
                    with output.open("rb") as stream:
                        matches = hashlib.file_digest(stream, "sha256").hexdigest() == prior.get("mp4_sha256")
                    if matches:
                        print(f"[{one_based}/{len(clips)}] Reusing verified render: {output}", flush=True)
                        rendered_count += 1
                        continue

        clip_dir.mkdir(parents=True, exist_ok=True)

        # Generate overlay PNGs
        static_png, timed_overlays = render_overlay_images(renderer, clip_dir, clip, args.plan.parent)

        duration = duration_of(clip)
        subtitle_count = sum(1 for item in timed_overlays if item[3] == CAPTION_Y)
        comment_count = sum(1 for item in timed_overlays if item[3] == COMMENT_Y)
        cutaways = [item for item in timed_overlays if item[3] == MAIN_Y]
        if duration >= 20 and (clip.get("kc_commentary") or {}).get("cards") and not cutaways:
            raise RenderError("No editorial inserts were produced for the interview window")
        print(
            f"[{one_based}/{len(clips)}] Rendering: {clip.get('title', '')} "
            f"({duration:.1f}s, {subtitle_count} subtitles, {comment_count} comments, {len(cutaways)} cutaways)",
            flush=True,
        )

        # Composite with ffmpeg
        verified = render_clip(
            source=args.source,
            clip=clip,
            static_png=static_png,
            timed_overlays=timed_overlays,
            output=output,
            threads=args.threads,
        )
        if verified:
            samples = [round((item["start"] + item["end"]) / 2, 2) for item in verified if "mean_error" in item]
            print(f"Encoded interview cutaways matched at {samples} seconds", flush=True)
        with output.open("rb") as stream:
            movie_sha = hashlib.file_digest(stream, "sha256").hexdigest()
        receipt.write_text(json.dumps({"layout_version": LAYOUT_VERSION, "framing_mode": mode,
                                       "plan_sha256": plan_sha, "mp4_sha256": movie_sha, "cutaways": verified}))
        print(f"[{one_based}/{len(clips)}] Wrote: {output}", flush=True)
        rendered_count += 1

    if rendered_count < 1:
        if skipped_sensitive_topic:
            raise SystemExit("No non-sensitive-topic clips to render")
        raise SystemExit("No clips rendered")

    print(f"\nDone. {rendered_count} clips rendered to {args.out_dir}", flush=True)


def parse_only(value: str | None, total: int) -> list[int]:
    if not value:
        return list(range(1, total + 1))
    indexes: set[int] = set()
    for part in value.split(","):
        part = part.strip()
        if "-" in part:
            left, right = part.split("-", 1)
            indexes.update(range(int(left), int(right) + 1))
        elif part:
            indexes.add(int(part))
    result = sorted(indexes)
    for idx in result:
        if idx < 1 or idx > total:
            raise SystemExit(f"--only index out of range: {idx}; plan has {total} clip(s)")
    return result


def render_overlay_images(
    renderer: Path,
    clip_dir: Path,
    clip: dict[str, Any],
    plan_dir: Path | None = None,
) -> tuple[Path, list[TimedOverlay]]:
    """Generate overlay PNGs using the Pillow renderer."""
    static_png = clip_dir / "static.png"
    title = safe_title_text(str(clip.get("title", "")))
    title_lines = [safe_title_text(line) for line in title_lines_for_clip(clip)]
    title_body = "".join(title_lines) or title
    title_highlights = [
        highlight
        for item in clip.get("title_highlights", [])
        if (highlight := safe_title_text(str(item))) and (highlight in title_body or highlight in title)
    ]
    commentary = clip.get("kc_commentary") or {}
    cards = commentary.get("cards", [])
    used_sources = {ref.get("source_id") for card in cards for ref in card.get("evidence", [])}
    domains = []
    for source in commentary.get("sources", []):
        if source.get("id") in used_sources:
            domain = urlsplit(source.get("url", "")).hostname
            if domain and domain not in domains:
                domains.append(domain)
    jobs: list[dict[str, Any]] = [
        {
            "kind": "static",
            "output": str(static_png),
            "width": OUT_W,
            "height": OUT_H,
            "title": title,
            "titleLines": title_lines,
            "speaker": clean_display_text(str(clip.get("speaker_display") or clip.get("speaker") or "")),
            "sourceCredit": clip.get("source_publisher") or source_publisher(clip.get("source_url")),
            "openingCredit": clip.get("opening_credit", ""),
            "referenceDomains": domains,
            "titleHighlights": title_highlights,
            "cta": "关注「KC桌面」，追踪国际热点",
        }
    ]

    timed_overlays: list[TimedOverlay] = []
    passages = []
    # Legacy caption-only plans can carry explicitly authored per-cue notes.
    # Never use those notes to patch a gap in an editorial plan.
    comment_by_index = {} if commentary or editorial_required(clip) else subtitle_comment_map(clip)
    for fallback_index, subtitle in enumerate(clip.get("subtitles", []), start=1):
        start, end = relative_times(clip, subtitle)
        if end <= start:
            continue
        passages.append((start, end, subtitle))
        index = subtitle_index(subtitle, fallback_index)
        zh_source = subtitle.get("zh_filtered") or subtitle.get("zh", "")
        zh = safe_zh_text(str(zh_source))
        zh_highlights = [
            highlight
            for item in subtitle.get("zh_highlights", [])
            if (highlight := safe_zh_text(str(item))) and highlight in zh
        ]
        cue = {
            "kind": "subtitle",
            "width": CAPTION_W,
            "height": CAPTION_H,
            "zh": zh,
            "en": clean_display_text(str(subtitle.get("en", ""))),
            "zhHighlights": zh_highlights,
            "enHighlights": subtitle.get("en_highlights", []),
        }
        for page, (job, a, b) in enumerate(caption_pages(cue, start, end), 1):
            suffix = f"_{page}" if page > 1 else ""
            png = clip_dir / f"sub_{index:03d}{suffix}.png"
            jobs.append({**job, "output": str(png)})
            timed_overlays.append((png, a, b, CAPTION_Y))

        if index in comment_by_index:
            comment, comment_highlights = comment_by_index[index]
            comment_png = clip_dir / f"comment_{index:03d}.png"
            jobs.append({
                "kind": "comment",
                "output": str(comment_png),
                "width": COMMENT_W,
                "height": COMMENT_H,
                "comment": comment,
                "commentHighlights": choose_comment_highlights(comment, comment_highlights, zh_highlights),
            })
            timed_overlays.append((comment_png, start, end, COMMENT_Y))

    for number, card in enumerate(cards, 1):
        body = safe_zh_text(str(card["comment"]))
        highlights = [safe_zh_text(h) for h in card.get("comment_highlights", []) if isinstance(h, str)]
        hints = [safe_zh_text(h) for a, b, sub in passages if a < card["end"] and b > card["start"]
                 for h in sub.get("zh_highlights", []) if isinstance(h, str)]
        pair = card.get("visual_pair") or {}
        hints.extend(safe_zh_text(pair[k]) for k in ("left", "right") if isinstance(pair.get(k), str))
        png = clip_dir / f"kc_{number:03d}.png"
        jobs.append({
            "kind": "comment", "output": str(png),
            "width": COMMENT_W, "height": COMMENT_H, "comment": body,
            "commentHighlights": choose_comment_highlights(body, highlights, hints),
        })
        timed_overlays.append((png, float(card["start"]), float(card["end"]), COMMENT_Y))

    batch_path = clip_dir / "overlay_batch.json"
    batch_path.write_text(json.dumps({"jobs": jobs}, ensure_ascii=False, indent=2), encoding="utf-8")
    run_render_command(
        [sys.executable, str(renderer), str(batch_path)],
        stage=f"PNG overlays {clip_dir.name}", duration=duration_of(clip),
        outputs=tuple(Path(job["output"]) for job in jobs),
        timeout=max(120, math.ceil(duration_of(clip) * 2)),
    )
    cutaways = render_cutaways(clip, clip_dir, plan_dir or clip_dir, passages, safe_zh_text)
    if duration_of(clip) >= 20 and commentary.get("status") == "ready" and not cutaways:
        raise RenderError("The finished commentary has no corresponding interview-window cutaways")
    timed_overlays.extend(cutaways)
    if clip.get("opening_series"):
        # Composite the cover last so it can reuse the same shot and timed captions.
        legacy = not clip.get("wide_opening")
        cover = clip_dir / (LEGACY_COVER_FILE if legacy else COVER_FILE)
        render_cover(clip, legacy=legacy).save(cover)
        timed_overlays.append((cover, 0.0, min(COVER_SECONDS, duration_of(clip)), COVER_ART_Y))
    return static_png, timed_overlays


def subtitle_index(subtitle: dict[str, Any], fallback: int) -> int:
    try:
        return int(subtitle.get("index", fallback))
    except (TypeError, ValueError):
        return fallback


def subtitle_comment_map(clip: dict[str, Any]) -> dict[int, tuple[str, list[str]]]:
    raw_items = clip.get("subtitle_comments", [])
    if not isinstance(raw_items, list):
        return {}

    mapped: dict[int, tuple[str, list[str]]] = {}
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("subtitle_index", item.get("index", 0)))
        except (TypeError, ValueError):
            continue
        source = str(item.get("comment") or "")
        if placeholder_comment(source):
            continue
        comment = normalize_kc_comment(source, body_max_chars=110)
        if not comment or placeholder_comment(comment):
            continue
        highlights = item.get("comment_highlights", item.get("highlights", []))
        if not isinstance(highlights, list):
            highlights = []
        safe_comment = safe_zh_text(comment)
        safe_highlights = [
            highlight
            for raw in highlights
            if (highlight := safe_zh_text(str(raw))) and highlight in safe_comment
        ]
        mapped[idx] = (safe_comment, safe_highlights)
    return mapped


def normalize_kc_comment(comment: str, body_max_chars: int) -> str:
    value = safe_zh_text(comment)
    value = re.sub(r"\s+", "", value).strip(" ，,。；;、｜|-")
    if not value:
        return ""
    if not value.startswith("KC评论："):
        value = "KC评论：" + value.removeprefix("KC评论:").removeprefix("KC点评：").removeprefix("点评：")
    prefix = "KC评论："
    body = value[len(prefix):] if value.startswith(prefix) else value
    if len(body) > body_max_chars:
        value = prefix + truncate_comment_body(body, body_max_chars)
    return value


def truncate_comment_body(body: str, max_chars: int) -> str:
    body = body.strip(" ，,。；;、｜|-")
    if len(body) <= max_chars:
        return body
    clipped = body[:max_chars].rstrip(" ，,。；;、｜|-")
    min_keep = max(8, max_chars // 2)
    for marker in ("，", "；", "。", "、", ",", ";"):
        idx = clipped.rfind(marker)
        if idx >= min_keep:
            return clipped[:idx].rstrip(" ，,。；;、｜|-")
    return clipped


def relative_times(clip: dict[str, Any], subtitle: dict[str, Any]) -> tuple[float, float]:
    if "relative_start" in subtitle and "relative_end" in subtitle:
        start = float(subtitle["relative_start"])
        end = float(subtitle["relative_end"])
    else:
        start = float(subtitle["start"]) - float(clip["start"])
        end = float(subtitle["end"]) - float(clip["start"])
    duration = duration_of(clip)
    return max(0.0, start), min(duration, end)


def render_clip(
    *,
    source: Path,
    clip: dict[str, Any],
    static_png: Path,
    timed_overlays: list[TimedOverlay],
    output: Path,
    threads: int,
) -> list[dict]:
    temporary_output = output.with_name(f".{output.stem}.rendering{output.suffix}")
    temporary_output.unlink(missing_ok=True)
    try:
        _render_clip_to_file(
            source=source, clip=clip, static_png=static_png,
            timed_overlays=timed_overlays, output=temporary_output, threads=threads,
        )
        validate_video(temporary_output, duration_of(clip))
        layers = [item for item in timed_overlays if item[3] == MAIN_Y]
        verified = verify_cutaways(temporary_output, layers)
        temporary_output.replace(output)
        return verified
    finally:
        temporary_output.unlink(missing_ok=True)


def _render_clip_to_file(
    *,
    source: Path,
    clip: dict[str, Any],
    static_png: Path,
    timed_overlays: list[TimedOverlay],
    output: Path,
    threads: int,
) -> None:
    # Decide once on the original clip clock, independent of subtitle boundaries.
    face_times = []
    shots = analyse(source, float(clip["start"]), float(clip["end"]), aspect=OUT_W / MAIN_H,
                    retained_height=0.68 if is_bloomberg_source(clip) else 0.75, face_times=face_times)
    chunked = len(timed_overlays) > CHUNKED_SUBTITLE_THRESHOLD
    if clip.get("wide_opening") and clip.get("opening_series"):
        # Render just one regular programme frame with the same source seek,
        # face framing, subtitle and commentary layers as the body.
        stamp = poster_time(duration_of(clip), timed_overlays, face_times)
        layers = [layer for layer in timed_overlays
                  if layer[3] in (CAPTION_Y, COMMENT_Y) and layer[1] <= stamp < layer[2]]
        poster = static_png.parent / POSTER_FILE
        command = build_video_piece_command(
            source=source, clip=clip, static_png=static_png, timed_overlays=layers,
            piece_start=stamp, piece_duration=.5, output=poster, threads=threads,
            shots=shots, still=True,
        )
        run_render_command(command, stage=f"interview poster at {stamp:.3f}s",
                           duration=.5, outputs=(poster,))
        timed_overlays = [*timed_overlays, (poster, 0.0, POSTER_SECONDS, COVER_ART_Y)]
    if chunked:
        print(
            f"  Using chunked renderer for {len(timed_overlays)} timed overlays",
            flush=True,
        )
        render_clip_chunked(
            shots=shots,
            source=source,
            clip=clip,
            static_png=static_png,
            timed_overlays=timed_overlays,
            output=output,
            threads=threads,
        )
        return

    command = build_ffmpeg_command(
        shots=shots,
        source=source,
        clip=clip,
        static_png=static_png,
        timed_overlays=timed_overlays,
        output=output,
        threads=threads,
    )
    run_render_command(
        command, stage=f"video {output.name}", duration=duration_of(clip), outputs=(output,),
    )


def render_clip_chunked(
    *,
    source: Path,
    clip: dict[str, Any],
    static_png: Path,
    timed_overlays: list[TimedOverlay],
    output: Path,
    threads: int,
    shots=(),
) -> None:
    duration = duration_of(clip)
    piece_dir = static_png.parent / "pieces"
    piece_dir.mkdir(parents=True, exist_ok=True)
    pieces = build_render_pieces(duration, timed_overlays)

    segments: list[tuple[Path, float]] = []
    for idx, (start, end, piece_overlays) in enumerate(pieces, start=1):
        piece_duration = end - start
        if piece_duration < MIN_PIECE_SECONDS:
            continue
        segment_path = piece_dir / f"part_{idx:04d}.mp4"
        command = build_video_piece_command(
            shots=shots,
            source=source,
            clip=clip,
            static_png=static_png,
            timed_overlays=piece_overlays,
            piece_start=start,
            piece_duration=piece_duration,
            output=segment_path,
            threads=threads,
        )
        print(
            f"    part {idx:04d}: {start:.2f}-{end:.2f}s "
            f"{len(piece_overlays)} timed overlays",
            flush=True,
        )
        run_render_command(
            command, stage=f"video {static_png.parent.name} part {idx:04d}",
            duration=piece_duration, outputs=(segment_path,),
        )
        segments.append((segment_path, piece_duration))

    if not segments:
        raise SystemExit("Chunked renderer produced no video segments")

    concat_list = piece_dir / "concat.txt"
    concat_video = piece_dir / "video_concat.mp4"
    audio_path = piece_dir / "audio.m4a"
    concat_list.write_text(
        "ffconcat version 1.0\n"
        + "".join(
            f"file '{ffconcat_escape(path.resolve())}'\nduration {seconds:.6f}\n"
            for path, seconds in segments
        ),
        encoding="utf-8",
    )

    run_render_command([
        "ffmpeg",
        "-hide_banner", "-y", "-nostdin", "-loglevel", "error", "-nostats",
        "-f", "concat", "-safe", "0", "-i", str(concat_list),
        "-c", "copy",
        str(concat_video),
    ], stage=f"concat {static_png.parent.name}", duration=duration, outputs=(concat_video,))

    run_render_command(build_audio_command(
        source=source,
        clip=clip,
        duration=duration,
        output=audio_path,
    ), stage=f"audio {static_png.parent.name}", duration=duration, outputs=(audio_path,))

    run_render_command([
        "ffmpeg",
        "-hide_banner", "-y", "-nostdin", "-loglevel", "error", "-nostats",
        "-i", str(concat_video),
        "-i", str(audio_path),
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "copy",
        "-c:a", "copy",
        "-movflags", "+faststart",
        str(output),
    ], stage=f"mux {static_png.parent.name}", duration=duration, outputs=(output,))


def build_render_pieces(
    duration: float,
    timed_overlays: list[TimedOverlay],
) -> list[tuple[float, float, list[TimedOverlay]]]:
    overlays: list[TimedOverlay] = []
    # The cover is a top layer, independent of cue grouping. Sorting it with
    # the cues would put later commentary over it and move chunk boundaries.
    cover = [item for item in timed_overlays if item[3] == COVER_ART_Y]
    cues = (item for item in timed_overlays if item[3] != COVER_ART_Y)
    for png, raw_start, raw_end, y in sorted(cues, key=lambda item: (item[1], item[2], item[3])):
        start = max(0.0, min(duration, raw_start))
        end = max(0.0, min(duration, raw_end))
        if end > start:
            overlays.append((png, start, end, y))

    boundaries = {0.0, duration}
    for offset in range(CHUNKED_SUBTITLES_PER_PIECE, len(overlays), CHUNKED_SUBTITLES_PER_PIECE):
        boundaries.add(overlays[offset][1])
    overlays.extend(cover)
    ordered = sorted(boundaries)
    intervals: list[tuple[float, float]] = []
    for start, end in zip(ordered, ordered[1:]):
        if intervals and (
            end - start < MIN_RENDER_PIECE_SECONDS - 1e-9
            or intervals[-1][1] - intervals[-1][0] < MIN_RENDER_PIECE_SECONDS - 1e-9
        ):
            intervals[-1] = (intervals[-1][0], end)
        else:
            intervals.append((start, end))

    # Commentary can span several subtitle groups. Each piece must
    # keep every layer visible there, even when its input started in an earlier group.
    return [
        (start, end, [overlay for overlay in overlays if overlay[1] < end and overlay[2] > start])
        for start, end in intervals
    ]


def image_inputs(static_png: Path, timed_overlays: list[TimedOverlay], duration: float) -> list[str]:
    args = []
    for png in [static_png, *(layer[0] for layer in timed_overlays)]:
        # A single PNG repeats through overlay framesync. Avoid decoding the
        # full-frame poster on every frame of a potentially long interview.
        if png.name != POSTER_FILE:
            args.extend(["-loop", "1", "-framerate", "30000/1001", "-t", f"{duration:.3f}"])
        args.extend(["-i", str(png)])
    return args


def build_video_piece_command(
    *,
    source: Path,
    clip: dict[str, Any],
    static_png: Path,
    timed_overlays: list[TimedOverlay],
    piece_start: float,
    piece_duration: float,
    output: Path,
    threads: int,
    shots=(),
    still: bool = False,
) -> list[str]:
    encoding = ["-frames:v", "1", "-threads", str(threads), "-update", "1"] if still else [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-threads", str(threads), "-pix_fmt", "yuv420p", "-movflags", "+faststart",
    ]
    return [
        "ffmpeg",
        "-hide_banner", "-y", "-nostdin", "-loglevel", "error", "-nostats",
        "-filter_threads", str(threads),
        "-filter_complex_threads", str(threads),
        "-ss", f"{float(clip['start']) + piece_start:.3f}",
        "-t", f"{piece_duration:.3f}",
        "-i", str(source),
        *image_inputs(static_png, timed_overlays, piece_duration),
        "-filter_complex", build_video_piece_filter(
            piece_start=piece_start,
            piece_duration=piece_duration,
            timed_overlays=timed_overlays,
            bloomberg_source=is_bloomberg_source(clip), shots=shots,
        ),
        "-map", "[vout]",
        "-an",
        *encoding,
        str(output),
    ]


def is_bloomberg_source(clip: dict[str, Any]) -> bool:
    publisher = clip.get("source_publisher") or source_publisher(clip.get("source_url"))
    return publisher in ("彭博社", "Bloomberg")


def base_video_filter(*, bloomberg_source: bool = False, shots=(), offset=0.0, duration=None,
                      opening_end=0.0) -> str:
    # Fill the interview window with widescreen footage, removing the TV
    # chyron from the bottom. Keep more of the person in narrower sources.
    crop_height = (
        f"if(gte(iw/ih\\,1.6)\\,min(ih*0.75\\,iw*{MAIN_H}/{OUT_W})\\,ih*0.75)"
    )
    if bloomberg_source:
        crop_height = "if(gte(iw/ih\\,1.6)\\,ih*0.68\\,ih*0.75)"
    # The widescreen Bloomberg corner bug ends at row 114 on its 1080p feed.
    # Round upward to a chroma-aligned row for other copies of that format.
    top = "if(gte(iw/ih\\,1.6)\\,2*ceil(ih*116/1080/2)\\,0)" if bloomberg_source else "0"
    wide = ""
    if opening_end:
        # Share source decoding and the TV graphics crop. Fit the wider live
        # window before the body crop so faces retain their original proportions.
        fit = framing_filter(shots, COVER_W, COVER_H, offset=offset, duration=opening_end, prefix="intro")
        wide = (f"split[body_src][wide_src];[wide_src]trim=end={opening_end:.3f},"
                f"{fit},{MAIN_DEDUPE_FILTER},format=yuv420p[wide];[body_src]")
    return (
        "[0:v]setpts=PTS-STARTPTS,"
        f"crop=iw:max(2\\,trunc({crop_height}/2)*2):0:{top},"
        f"{wide}"
        f"{framing_filter(shots, OUT_W, MAIN_H, offset=offset, duration=duration)},"
        f"{MAIN_DEDUPE_FILTER},pad={OUT_W}:{OUT_H}:0:{MAIN_Y}:color=black[base];"
        "[base][1:v]overlay=0:0:format=auto[v1]"
    )


def build_video_piece_filter(
    *,
    piece_start: float,
    piece_duration: float,
    timed_overlays: list[TimedOverlay],
    bloomberg_source: bool = False, shots=(),
) -> str:
    opening_end = 0.0
    poster = None
    for idx, (path, start, end, y) in enumerate(timed_overlays, start=2):
        if y != COVER_ART_Y or start >= piece_start + piece_duration or end <= piece_start:
            continue
        if path.name == COVER_FILE:
            opening_end = min(piece_duration, end - piece_start)
        elif path.name == POSTER_FILE:
            poster = f"{idx}:v"
    parts = [base_video_filter(bloomberg_source=bloomberg_source, shots=shots,
                               offset=piece_start, duration=piece_duration, opening_end=opening_end)]

    previous = "v1"
    for input_idx, (path, start, end, y) in enumerate(timed_overlays, start=2):
        local_start = max(0.0, start - piece_start)
        local_end = min(piece_duration, end - piece_start)
        if local_end <= local_start or path.name == POSTER_FILE:
            continue
        label = f"v{input_idx}"
        if y == COVER_ART_Y:
            parts.append(cover_filter(previous, f"{input_idx}:v", label, local_end,
                                      live="wide" if opening_end else None,
                                      poster=poster, legacy=path.name == LEGACY_COVER_FILE))
        else:
            expr = f"between(t\\,{local_start:.3f}\\,{local_end:.3f})"
            parts.append(f"[{previous}][{input_idx}:v]overlay=0:{y}:format=auto:enable={expr}[{label}]")
        previous = label

    parts.append(f"[{previous}]format=yuv420p[vout]")
    return ";".join(parts)


def build_ffmpeg_command(
    *,
    source: Path,
    clip: dict[str, Any],
    static_png: Path,
    timed_overlays: list[TimedOverlay],
    output: Path,
    threads: int,
    shots=(),
) -> list[str]:
    duration = duration_of(clip)
    filter_complex = build_filter_complex(
        duration, timed_overlays, bloomberg_source=is_bloomberg_source(clip), shots=shots,
    )
    return [
        "ffmpeg",
        "-hide_banner", "-y", "-nostdin", "-loglevel", "error", "-nostats",
        "-filter_threads", str(threads),
        "-filter_complex_threads", str(threads),
        "-ss", f"{float(clip['start']):.3f}",
        "-t", f"{duration:.3f}",
        "-i", str(source),
        *image_inputs(static_png, timed_overlays, duration),
        "-filter_complex", filter_complex,
        "-map", "[vout]",
        "-map", "[aout]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-threads", str(threads), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
        "-movflags", "+faststart",
        "-shortest",
        str(output),
    ]


def build_filter_complex(
    duration: float, timed_overlays: list[TimedOverlay], *, bloomberg_source: bool = False, shots=(),
) -> str:
    video = build_video_piece_filter(
        piece_start=0.0, piece_duration=duration, timed_overlays=timed_overlays,
        bloomberg_source=bloomberg_source, shots=shots,
    )
    return f"{video};[0:a]asetpts=PTS-STARTPTS,{build_audio_filter(duration)}[aout]"


def build_audio_command(
    *,
    source: Path,
    clip: dict[str, Any],
    duration: float,
    output: Path,
) -> list[str]:
    return [
        "ffmpeg",
        "-hide_banner", "-y", "-nostdin", "-loglevel", "error", "-nostats",
        "-ss", f"{float(clip['start']):.3f}",
        "-t", f"{duration:.3f}",
        "-i", str(source),
        "-vn",
        "-af", f"asetpts=PTS-STARTPTS,{build_audio_filter(duration)}",
        "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
        str(output),
    ]


def build_audio_filter(duration: float) -> str:
    fade_out_start = max(0.0, duration - 5.0)
    fade_out_duration = min(5.0, duration)
    return (
        f"{AUDIO_DEDUPE_FILTER},"
        f"afade=t=out:st={fade_out_start:.3f}:d={fade_out_duration:.3f}"
    )


def ffconcat_escape(path: Path) -> str:
    return str(path).replace("\\", "\\\\").replace("'", "\\'")


def title_lines_for_clip(clip: dict[str, Any]) -> list[str]:
    lines = clip.get("title_lines")
    if isinstance(lines, list) and len(lines) >= 3:
        cleaned = [
            clean_display_text(str(item))
            for item in lines[:3]
        ]
        if all(cleaned):
            return cleaned
    if isinstance(lines, list) and len(lines) >= 2:
        cleaned = [clean_display_text(str(item)) for item in lines[:2]]
        if all(cleaned):
            return cleaned

    title = clean_display_text(str(clip.get("title", "")))
    if "：" in title:
        left, right = title.split("：", 1)
        return [left.strip(), *split_title_topic(right.strip())]
    if ":" in title:
        left, right = title.split(":", 1)
        return [left.strip(), *split_title_topic(right.strip())]
    return [title, ""]


def split_title_topic(topic: str) -> list[str]:
    topic = clean_display_text(topic)
    if len(topic) <= 9:
        return [topic, ""]

    if topic.startswith("市场已提前定价"):
        return ["市场已提前定价", topic.removeprefix("市场已提前定价").strip()]

    candidates = []
    for marker in ["预期", "央行", "回调后", "估值", "可能是", "已提前", "城市更新", "房价"]:
        idx = topic.find(marker)
        if idx > 0:
            candidates.append(idx + len(marker))

    if candidates:
        split_at = min(candidates, key=lambda pos: abs(pos - len(topic) / 2))
    else:
        split_at = len(topic) // 2
        for pos in range(max(4, split_at - 4), min(len(topic) - 3, split_at + 5)):
            left = topic[:pos]
            right = topic[pos:]
            if not left.endswith(("的", "是", "和", "与")) and not right.startswith(("的", "是", "和", "与")):
                split_at = pos
                break

    return [topic[:split_at].strip(), topic[split_at:].strip()]


def output_name(index: int, clip: dict[str, Any]) -> str:
    title = safe_title_text(str(clip.get("title", f"clip_{index:02d}")))
    title = title.replace("：", "_").replace(":", "_")
    title = title.replace("（", "(").replace("）", ")")
    title = re.sub(r"\((\d+)/(\d+)\)", r"_\1-\2", title)
    title = re.sub(r"[\\/:*?\"<>|]", "_", title)
    title = re.sub(r"\s+", "_", title).strip("._ ")
    title = re.sub(r"_+", "_", title)
    return f"{index:02d}_{title}.mp4"


def duration_of(clip: dict[str, Any]) -> float:
    return float(clip["end"]) - float(clip["start"])


def filter_sensitive_zh(text: str) -> str:
    for term in sorted(SENSITIVE_ZH_TERMS, key=len, reverse=True):
        text = text.replace(term, "**")
    return text


def paraphrase_sensitive_zh(text: str) -> str:
    for old, new in PARAPHRASE_ZH_TERMS:
        text = text.replace(old, new)
    return sanitize_zh_wording(text)


def safe_zh_text(text: str) -> str:
    return filter_sensitive_zh(paraphrase_sensitive_zh(clean_display_text(text)))


def safe_title_text(text: str) -> str:
    return sanitize_zh_wording(clean_display_text(text), for_title=True)


def clean_display_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    fixes = {
        "straighter hummus": "Strait of Hormuz",
        "street of Ramuz": "Strait of Hormuz",
        "strait of hummus": "Strait of Hormuz",
        "Richard Minman": "Richard Koo",
    }
    for bad, good in fixes.items():
        text = re.sub(re.escape(bad), good, text, flags=re.IGNORECASE)
    return text


if __name__ == "__main__":
    main()
