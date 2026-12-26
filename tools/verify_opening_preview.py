#!/usr/bin/env python3
"""Verify a live cover against the interview on its original timeline."""
from __future__ import annotations

import argparse
from bisect import bisect_left
import json
from pathlib import Path
import subprocess

import numpy as np
from PIL import Image

from kc_layout import (
    CAPTION_Y, COMMENT_Y, COVER_CAPTION_Y, COVER_DIAGRAM_Y, COVER_H, COVER_SECONDS,
    COVER_W, COVER_X, COVER_Y, MAIN_Y, OUT_H, OUT_W, POSTER_SECONDS,
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def probe(path):
    info = subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", path])
    streams = {s["codec_type"]: s for s in json.loads(info)["streams"]}
    video, audio = streams["video"], streams["audio"]
    require((video["width"], video["height"]) == (OUT_W, OUT_H), "Expected a 1080x1920 interview")
    return video, audio


def decode(path, *args, offset=0):
    return subprocess.check_output(["ffmpeg", "-v", "error", "-nostdin", "-ss", str(offset),
                                    "-i", path, *args, "pipe:1"])


def check_trim(archive, interview, offset):
    """Check the lossless seek against an accurate decoded seek, including AAC priming."""
    def first(path, start):
        return decode(path, "-map", "0:v:0", "-frames:v", "1", "-f", "rawvideo", offset=start)

    def sound(path, start):
        pcm = decode(path, "-map", "0:a:0", "-t", str(COVER_SECONDS), "-ac", "1",
                     "-ar", "16000", "-f", "f32le", offset=start)
        return np.frombuffer(pcm, dtype="<f4")

    original = first(archive, offset)
    require(original and original == first(interview, 0), "Incorrect first interview frame")
    before, after = sound(archive, offset), sound(interview, 0)
    require(len(before) == len(after) > 0, "Missing interview sound at the cut")
    correlation = np.dot(before, after) / max(1e-10, np.linalg.norm(before) * np.linalg.norm(after))
    require(correlation > 0.98, "Interview audio is shifted or silent after the cut")
    return {"removed_seconds": offset, "first_frame_matches_archive": True,
            "trim_audio_correlation": round(float(correlation), 6)}


def timestamps(path):
    # Archive edits can leave VFR gaps even at the start of an interview.
    # Find the actual adjacent frames by presentation time, not nominal fps.
    raw = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-read_intervals", f"%+{COVER_SECONDS + 2}", "-show_frames",
        "-show_entries", "frame=best_effort_timestamp_time", "-of", "json", path,
    ])
    return [float(frame["best_effort_timestamp_time"]) for frame in json.loads(raw)["frames"]]


def pictures(path, indices):
    select = "+".join(f"eq(n\\,{i})" for i in indices)
    raw = decode(path, "-map", "0:v:0", "-vf", f"select={select},extractplanes=y",
                 "-fps_mode", "passthrough", "-frames:v", str(len(indices)), "-f", "rawvideo")
    frames = np.frombuffer(raw, dtype=np.uint8).reshape(-1, OUT_H, OUT_W)
    require(len(frames) == len(indices), "Missing sampled frames")
    return dict(zip(indices, frames))


def poster_frame(interview, duration):
    """Prefer the midpoint. Archived KC cards have a mostly solid background."""
    best = None
    for shift in (0, -1.7, 1.7, -3.4, 3.4):
        offset = round(duration / 2 + shift, 3)
        if not 0 < offset < duration:
            continue
        raw = decode(interview, "-map", "0:v:0", "-vf", "extractplanes=y",
                     "-frames:v", "1", "-f", "rawvideo", offset=offset)
        if not raw:
            continue
        frame = np.frombuffer(raw, dtype=np.uint8).reshape(OUT_H, OUT_W)
        window = frame[MAIN_Y:CAPTION_Y:4, ::4]
        contrast = np.mean(np.abs(window - np.median(window)) > 5)
        if best is None or contrast > best[0]:
            best = (contrast, offset, frame)
        if contrast > .5:
            break
    require(best is not None, "No frame available near the interview midpoint")
    return best[1], best[2]


def mean_error(a, b):
    return float(np.abs(a.astype(np.int16) - b).mean())


def audio_hash(path):
    # Hash every compressed audio packet, independent of the MP4 container.
    return decode(path, "-map", "0:a:0", "-c:a", "copy", "-f", "hash",
                  "-hash", "sha256").decode().strip().split("=")[1]


def verify(interview: Path, preview: Path, cover: Path):
    v0, a0 = probe(interview)
    v1, a1 = probe(preview)
    require(v0["nb_frames"] == v1["nb_frames"], "Interview frame count changed")
    for original, output in ((v0, v1), (a0, a1)):
        for key in ("duration", "start_time"):
            require(abs(float(original[key]) - float(output[key])) < 0.002, f"Changed track {key}")
    digest = audio_hash(interview)
    require(audio_hash(preview) == digest, "Preview did not copy the original interview soundtrack")

    times = timestamps(interview)
    live = bisect_left(times, POSTER_SECONDS)
    switch = bisect_left(times, COVER_SECONDS)
    require(0 < live < switch < len(times) and times[0] == 0, "Missing frames around the cover transition")
    indices = sorted({*range(live), live, (live + switch) // 2, switch - 1, switch,
                      min(len(times) - 1, bisect_left(times, COVER_SECONDS + 1))})
    end = indices[-1] + 1
    require(times[:end] == timestamps(preview)[:end], "Frame timing changed around the cover")
    old, new = pictures(interview, indices), pictures(preview, indices)
    poster_time, poster = poster_frame(interview, float(v0["duration"]))
    before = [i for i in indices if live <= i < switch]
    after = [i for i in indices if i >= switch]
    with Image.open(cover) as image:
        require(image.size == (OUT_W, OUT_H), "Incorrect cover dimensions")
        # Compare the PNG to limited-range luma in the encoded video.
        expected = 16 + np.asarray(image.convert("L"), dtype=np.float32) * (219 / 255)

    # Independently reproduce the opening's fit on the corresponding source
    # frames. The English line and margins come from the full-size plate.
    def scaled_video(frame):
        # The archived interview window is 1080x768. Match the central
        # chroma-aligned 1080x608 crop used by the preview renderer.
        top = (MAIN_Y + CAPTION_Y - 608) // 2
        window = Image.fromarray(frame[top:top + 608])
        return np.asarray(window.resize((COVER_W, COVER_H), Image.Resampling.LANCZOS))

    right, bottom = COVER_X + COVER_W, COVER_Y + COVER_H
    window = np.s_[COVER_Y:bottom, COVER_X:right]
    english = np.s_[MAIN_Y:COVER_Y, :]
    margins = (np.s_[COVER_Y:bottom, :COVER_X],
               np.s_[COVER_Y:bottom, right:],
               np.s_[bottom:COVER_CAPTION_Y, :])
    diagram = slice(COVER_DIAGRAM_Y, OUT_H)
    errors = {
        "poster": max(mean_error(new[i], poster) for i in range(live)),
        "title": max(mean_error(new[i][:MAIN_Y], old[i][:MAIN_Y]) for i in indices if i >= live),
        "cover_video": max(mean_error(new[i][window], scaled_video(old[i])) for i in before),
        "cover_english": max(mean_error(new[i][english], expected[english]) for i in before),
        "cover_margins": max(mean_error(new[i][side], expected[side]) for i in before for side in margins),
        "cover_captions": max(mean_error(new[i][COVER_CAPTION_Y:COVER_DIAGRAM_Y],
                                         old[i][CAPTION_Y:COMMENT_Y]) for i in before),
        "cover": max(mean_error(new[i][diagram], expected[diagram]) for i in before),
    }
    for name, region in (("video", slice(MAIN_Y, CAPTION_Y)),
                         ("captions", slice(CAPTION_Y, COMMENT_Y)),
                         ("restored_panel", slice(COMMENT_Y, OUT_H))):
        errors[name] = max(mean_error(new[i][region], old[i][region]) for i in after)
    for name, error in errors.items():
        require(error < 3, f"Incorrect {name} content or position (luma MAE {error:.3f})")
    require(mean_error(new[switch - 1][diagram], new[switch][diagram]) > 3,
            "Missing visible cover transition")
    return {"poster_seconds": POSTER_SECONDS, "poster_frames": live, "poster_source_seek": poster_time,
            "first_live_pts": times[live], "cover_seconds": COVER_SECONDS, "cover_frames": switch - live,
            "cover_video": {"x": COVER_X, "y": COVER_Y, "width": COVER_W, "height": COVER_H},
            "cover_caption_y": COVER_CAPTION_Y, "cover_diagram_y": COVER_DIAGRAM_Y,
            "last_cover_pts": times[switch - 1], "first_body_panel_pts": times[switch],
            "sampled_pts": [times[i] for i in indices],
            "max_luma_mae": {name: round(value, 3) for name, value in errors.items()},
            "interview_audio_sha256": digest, "audio_identical": True,
            "duration": float(v1["duration"]), "frames": int(v1["nb_frames"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Interview with legacy narration removed")
    parser.add_argument("--preview", type=Path, required=True)
    parser.add_argument("--cover", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.source, args.preview, args.cover), sort_keys=True))
