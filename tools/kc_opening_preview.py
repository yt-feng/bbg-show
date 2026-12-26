"""Preview the live cover on an archived, previously narrated KC interview."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import subprocess

from kc_cover_topic import cover_keywords, english_topic
from kc_layout import COVER_SECONDS
from kc_opening import DURATION_TAG
from kc_opening_art import cover_filter, render_cover
from verify_opening_preview import check_trim, poster_frame, probe, verify


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True)


def preview(source: Path, plan: Path, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    body = out.parent / "interview.mp4"
    movie, plate = out / "preview.mp4", out / "cover.png"
    if source.resolve() in (body.resolve(), movie.resolve()):
        raise ValueError("Use a separate output directory for the archived clip")
    receipt = out / "verification.json"
    receipt.unlink(missing_ok=True)
    clip = json.loads(plan.read_text(encoding="utf-8"))["clips"][0]
    topic = english_topic(clip)
    tag = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format_tags=comment",
        "-of", "default=nk=1:nw=1", source,
    ], text=True).strip()
    if not tag.startswith(DURATION_TAG):
        raise ValueError("Expected the opening duration on a previously narrated KC clip")
    offset = float(tag.removeprefix(DURATION_TAG))
    if not math.isfinite(offset) or offset <= 0:
        raise ValueError("Invalid opening duration")

    # The archived interview starts on a keyframe. Verify the cut against the
    # original before using it as the baseline for picture and sound checks.
    ffmpeg("-ss", str(offset), "-i", source, "-map_metadata", "-1", "-c", "copy", body)
    trim = check_trim(source, body, offset)
    render_cover(clip).save(plate)
    video, _ = probe(body)
    poster = out / "poster.png"
    seek, _ = poster_frame(body, float(video["duration"]))
    ffmpeg("-ss", str(seek), "-i", body, "-map", "0:v:0", "-frames:v", "1", "-update", "1", poster)
    # Keep the original PTS, including gaps at archive edit points. The
    # interview drives framesync and both still-image inputs repeat.
    overlay = cover_filter("0:v", "1:v", "v", COVER_SECONDS, poster="2:v")
    ffmpeg("-i", body, "-i", plate, "-i", poster, "-filter_complex", overlay,
           "-map", "[v]", "-map", "0:a:0", "-c:a", "copy",
           "-c:v", "libx264", "-crf", "15", "-preset", "veryfast",
           "-fps_mode", "passthrough", "-enc_time_base:v", video["time_base"],
           "-movflags", "+faststart", movie)
    ffmpeg("-i", movie, "-frames:v", "1", "-update", "1", out / "first.png")
    ffmpeg("-ss", str(COVER_SECONDS / 2), "-i", movie, "-frames:v", "1", "-update", "1", out / "live.png")
    report = {"topic": topic, "keywords": cover_keywords(clip), **trim, **verify(body, movie, plate)}
    receipt.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(preview(args.source, args.plan, args.out), ensure_ascii=False))
