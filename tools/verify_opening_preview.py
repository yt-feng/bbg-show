#!/usr/bin/env python3
"""Check the encoded KC opening and its transition back to the published clip."""
from __future__ import annotations

import argparse
import json
import math
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image

from kc_opening_art import FADE_END, FREEZE_BOX, H, HOLD, SOURCE_BOX, W, _lens

RATE = 8000  # Downmix for speech correlation only.


def require(condition, message):
    if not condition:
        raise ValueError(message)


def probe(path):
    info = subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)])
    streams = {s["codec_type"]: s for s in json.loads(info)["streams"]}
    video, audio = streams["video"], streams["audio"]
    require((video["width"], video["height"]) == (W, H), f"Expected a {W}x{H} movie")
    return video, audio


def decode(path, *args):
    return subprocess.check_output(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), *args, "pipe:1"])


def pictures(path, indices):
    indices = sorted(set(indices))
    select = "+".join(f"eq(n\\,{i})" for i in indices)
    raw = decode(path, "-map", "0:v:0", "-vf", f"select={select},extractplanes=y",
                 "-vsync", "0", "-frames:v", str(len(indices)), "-f", "rawvideo")
    frames = np.frombuffer(raw, dtype=np.uint8).reshape(-1, H, W)
    require(len(frames) == len(indices), "Missing sampled frames")
    return dict(zip(indices, frames))


def mean_error(a, b):
    return float(np.abs(a.astype(np.int16) - b).mean())


def speech(path):
    raw = decode(path, "-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-f", "f32le")
    return np.frombuffer(raw, dtype="<f4")


def compare_audio(source, preview, offset):
    # Pick a strong speech window in the second half. AAC priming can shift a
    # decoded waveform slightly, so compare at its best nearby sample offset.
    width = min(2 * RATE, len(source) // 4)
    radius = RATE // 20
    require(width > radius, "Source audio too short for comparison")
    starts = range(len(source) // 2, len(source) - width - radius + 1, width // 2)
    start = max(starts, key=lambda i: np.linalg.norm(source[i:i + width]))
    ref = source[start:start + width]
    pos = offset + start
    window = preview[pos - radius:pos + width + radius]
    require(len(window) == width + 2 * radius, "Missing original audio after the opening")
    corr = np.correlate(window, ref, mode="valid")
    i = int(np.argmax(corr))
    score = float(corr[i] / max(1e-10, np.linalg.norm(ref) * np.linalg.norm(window[i:i + width])))
    require(score > 0.8, f"Original audio changed or shifted by over 50 ms (correlation {score:.3f})")
    return round(score, 4), round((i - radius) * 1000 / RATE, 2)


def verify(source: Path, preview: Path, frames: int):
    require(frames >= 3, "Expected at least three opening frames")
    v0, a0 = probe(source)
    v1, a1 = probe(preview)
    count = int(v0["nb_frames"])
    require(int(v1["nb_frames"]) == count + frames, "Frame count differs from original plus opening")
    require((int(a1["sample_rate"]), a1["channels"]) == (48000, 2), "Expected 48 kHz stereo")
    fps = Fraction(v0["r_frame_rate"])
    require(fps > 0, "Missing source frame rate")
    seconds = float(frames / fps)
    hold = math.floor(HOLD * fps)
    gone = math.ceil(FADE_END * fps)
    require(0 < hold < gone < frames, "Opening too short to verify the freeze and dissolve")
    for original, output in ((v0, v1), (a0, a1)):
        delta = float(output["duration"]) - float(original["duration"])
        require(abs(delta - seconds) < 0.12, "Track duration differs from original plus opening")

    later = count * 2 // 3
    old = pictures(source, [0, later])
    new = pictures(preview, [0, hold, gone, frames // 2, frames - 1, frames, frames + later])
    # Check the encoded frame as well as the drawing code. A publisher badge
    # or credit strip must never reappear during a caption change.
    for index in (0, hold, gone, frames // 2, frames - 1):
        require(new[index][140:219, 500:1040].max() < 70, "Unexpected opening series label")
        require(new[index][1798:1900].max() < 70, "Unexpected opening footer")
    body = [mean_error(old[i], new[frames + i]) for i in (0, later)]
    require(max(body) < 1, "Interview frames changed at the handoff or later in the clip")
    x0, y0, x1, y1 = FREEZE_BOX
    portrait = np.s_[y0:y1, x0:x1]
    # Inputs can use BT.601 or BT.709. Match the actual RGB to limited-range
    # BT.709 conversion used for the inset before comparing the Y planes.
    rgb = decode(source, "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo")
    scaled = Image.frombytes("RGB", (W, H), rgb).crop(SOURCE_BOX).resize((x1-x0, y1-y0), Image.Resampling.LANCZOS)
    def luma(image):
        return 16 + (219 / 255) * (np.asarray(image) @ [0.2126, 0.7152, 0.0722])
    still = mean_error(luma(scaled), new[0][portrait])
    frozen = mean_error(new[0][portrait], new[hold][portrait])
    # Match the actual replacement rather than accepting a blank screen or a cut to a different guest.
    # The intro encoder uses limited-range BT.709, and pictures() returns its Y plane.
    lens = luma(_lens())
    replaced = max(mean_error(new[i][portrait], lens) for i in (gone, frames - 1))
    require(still < 8, "Opening inset differs from the scaled first interview frame")
    require(frozen < 4, "The portrait moved before the dissolve")
    require(replaced < 5, "The original portrait was not replaced by the editorial graphic")

    graphic = np.s_[780:1540, 60:1020]
    changed = mean_error(old[0][graphic], new[0][graphic])
    require(changed > 3 and np.mean(new[0][graphic] > 125) > .005, "Opening artwork missing on frame zero")
    # Count visibly changed pixels so ordinary inter-frame compression does not look like animation.
    diffs = [np.abs(new[0][graphic].astype(np.int16) - new[i][graphic])
             for i in (hold, frames // 2, frames - 1)]
    animation = max(diff.mean() for diff in diffs)
    require(max(np.mean(diff > 30) for diff in diffs) > .0005, "Opening graphic did not change")

    original, output = speech(source), speech(preview)
    level = 10 * np.log10(max(1e-12, np.mean(output[:round(seconds * RATE)] ** 2)))
    require(level > -45, "Opening narration is silent or too quiet")
    source_lag = float(a0.get("start_time", 0)) - float(v0.get("start_time", 0))
    preview_lag = float(a1.get("start_time", 0)) - float(v1.get("start_time", 0))
    offset = round((seconds + source_lag - preview_lag) * RATE)
    correlation, shift = compare_audio(original, output, offset)
    return {"opening_frames": frames, "opening_seconds": round(seconds, 4),
            "opening_dbfs": round(float(level), 1), "portrait_mae": round(still, 3),
            "freeze_mae": round(frozen, 3), "replacement_mae": round(replaced, 3),
            "artwork_mae": round(changed, 3), "animation_mae": round(float(animation), 3),
            "body_mae": [round(x, 3) for x in body], "audio_correlation": correlation,
            "audio_shift_ms": shift}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--preview", type=Path, required=True)
    parser.add_argument("--frames", type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.source, args.preview, args.frames), sort_keys=True))
