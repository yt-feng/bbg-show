#!/usr/bin/env python3
"""Check the encoded KC opening and its transition back to the published clip."""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import numpy as np

FPS = 30000 / 1001
RATE = 8000  # Downmix for speech correlation only.


def require(condition, message):
    if not condition:
        raise ValueError(message)


def probe(path):
    info = subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)])
    streams = {s["codec_type"]: s for s in json.loads(info)["streams"]}
    video, audio = streams["video"], streams["audio"]
    require((video["width"], video["height"]) == (1080, 1920), "Expected a 1080x1920 movie")
    return video, audio


def decode(path, *args):
    return subprocess.check_output(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), *args, "pipe:1"])


def pictures(path, indices):
    indices = sorted(set(indices))
    select = "+".join(f"eq(n\\,{i})" for i in indices)
    raw = decode(path, "-map", "0:v:0", "-vf", f"select={select},extractplanes=y",
                 "-vsync", "0", "-frames:v", str(len(indices)), "-f", "rawvideo")
    frames = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 1920, 1080)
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
    seconds = frames / FPS
    for original, output in ((v0, v1), (a0, a1)):
        delta = float(output["duration"]) - float(original["duration"])
        require(abs(delta - seconds) < 0.12, "Track duration differs from original plus opening")

    later = count * 2 // 3
    old = pictures(source, [0, later])
    new = pictures(preview, [0, frames // 2, frames - 1, frames, frames + later])
    body = [mean_error(old[i], new[frames + i]) for i in (0, later)]
    require(max(body) < 1, "Interview frames changed at the handoff or later in the clip")
    portrait = np.s_[580:820, 480:740]
    graphic = np.s_[1100:1510, 60:1010]
    still = mean_error(old[0][portrait], new[0][portrait])
    frozen = max(mean_error(new[0][portrait], new[i][portrait]) for i in (frames // 2, frames - 1))
    changed = mean_error(old[0][graphic], new[0][graphic])
    animation = max(mean_error(new[0][graphic], new[i][graphic]) for i in (frames // 2, frames - 1))
    require(still < 8, "Opening portrait differs from the first interview frame")
    require(frozen < 4, "The portrait moved during the introduction")
    require(changed > 3, "Opening artwork missing on frame zero")
    require(animation > 0.08, "Opening graphic did not change")

    original, output = speech(source), speech(preview)
    level = 10 * np.log10(max(1e-12, np.mean(output[:round(seconds * RATE)] ** 2)))
    require(level > -45, "Opening narration is silent or too quiet")
    source_lag = float(a0.get("start_time", 0)) - float(v0.get("start_time", 0))
    preview_lag = float(a1.get("start_time", 0)) - float(v1.get("start_time", 0))
    offset = round((seconds + source_lag - preview_lag) * RATE)
    correlation, shift = compare_audio(original, output, offset)
    return {"opening_frames": frames, "opening_seconds": round(seconds, 4),
            "opening_dbfs": round(float(level), 1), "portrait_mae": round(still, 3),
            "freeze_mae": round(frozen, 3),
            "artwork_mae": round(changed, 3), "animation_mae": round(animation, 3),
            "body_mae": [round(x, 3) for x in body], "audio_correlation": correlation,
            "audio_shift_ms": shift}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--preview", type=Path, required=True)
    parser.add_argument("--frames", type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.source, args.preview, args.frames), sort_keys=True))
