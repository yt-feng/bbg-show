"""Prepend one narrated visual analysis without changing the timing of the interview."""
from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile
import wave
from datetime import date, datetime
from fractions import Fraction
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from kc_layout import OUT_W as W, OUT_H as H, reference_credit, source_publisher
from kc_opening_art import FADE_END, background, opening_frame
from kc_opening_copy import build_opening
from kc_opening_voice import narrate

SERIES = {"china": "彭博中国秀", "weekend": "彭博周末", "top-videos": "彭博精选",
          "ark-invest": "ARK Invest", "speaker": "人物访谈"}
DURATION_TAG = "kc-opening-v1="


def active_series(now=None):
    """Choose once per render batch using the production day, not the broadcast date."""
    start = os.getenv("KC_OPENING_FROM")
    zone = ZoneInfo("Asia/Shanghai")
    if not start or (now or datetime.now(zone)).astimezone(zone).date() < date.fromisoformat(start):
        return ""
    series = os.getenv("KC_OPENING_SERIES") or os.getenv("SHOW_TYPE") or "speaker"
    if series not in SERIES:
        raise ValueError("Invalid KC_OPENING_SERIES")
    return series


def configure(clip, series):
    publisher = clip.get("source_publisher") or source_publisher(os.getenv("KC_OPENING_URL"))
    if not publisher:
        if series in ("china", "weekend", "top-videos"):
            publisher = "彭博社"
        elif series == "ark-invest":
            publisher = "ARK Invest"
    return dict(clip, source_publisher=publisher, opening_series=series,
                opening_credit=reference_credit(publisher))


def opening_copy(clip):
    return dict(build_opening(clip), series=SERIES[clip["opening_series"]],
                credit=clip["opening_credit"], speaker=clip.get("speaker_display") or clip.get("speaker") or "")


def run(*args):
    return subprocess.check_output([str(a) for a in args], timeout=300)


def prepare_voice(samples, rate, dest, phrases):
    threshold = np.max(np.abs(samples)) * .012
    active = np.flatnonzero(np.abs(samples) > threshold)
    if not active.size:
        raise ValueError("Narration is silent")
    samples = samples[max(0, active[0]-round(rate*.042)):active[-1]+round(rate*.065)]
    samples = np.pad(samples, (0, round(rate*.095)))
    length = len(samples)/rate
    if not 1.8 < length < 12.5:
        raise ValueError(f"Unexpected narration length {length}")
    # Locate low-energy boundaries near the two phrase changes in one reading.
    energy = np.convolve(samples**2, np.ones(round(rate*.085))/round(rate*.085), mode="same")
    beats = []
    weights = [len(p.rstrip("。？")) for p in phrases]
    margin = min(.075, min(weights) / sum(weights) * .35)
    for i in (1, 2):
        expected = sum(weights[:i]) / sum(weights)
        a, b = (round(len(samples)*(expected+dt)) for dt in (-margin, margin))
        beats.append(round((a+int(np.argmin(energy[a:b])))/rate, 3))
    with wave.open(str(dest), "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        out.writeframes(np.asarray(np.clip(samples, -1, 1)*32766, dtype="<i2").tobytes())
    return length, beats


def write_intro(source, destination, frames, fps, timescale, beats, copy):
    base = background(source, copy)
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{W}x{H}", "-r", str(fps), "-i", "-", "-an",
           "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setsar=1",
           "-c:v", "libx264", "-profile:v", "high", "-preset", "fast",
           "-crf", "13", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
           "-video_track_timescale", str(timescale), str(destination)]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as process:
        with process.stdin:
            for i in range(frames):
                frame = opening_frame(base, float(i/fps), beats)
                process.stdin.write(frame.tobytes())
        if process.wait():
            raise RuntimeError("Could not encode the editorial opening")


def gain(path, filters):
    # Match the loudness of the Mandarin and English voices without compressing pauses.
    result = subprocess.run(["ffmpeg", "-v", "info", "-i", str(path), "-vn", "-af",
                             filters+",loudnorm=I=-18:TP=-1.5:LRA=11:print_format=json",
                             "-f", "null", "-"], check=True, timeout=300, stderr=subprocess.PIPE, text=True)
    stats = json.loads(result.stderr[result.stderr.rindex("{"):].split("}")[0]+"}")
    level = float(stats["input_i"])
    if not math.isfinite(level):
        raise ValueError("Audio contains no measurable speech")
    return f"{filters},volume={-18-level:.2f}dB,alimiter=limit=0.83:level=0:latency=1"


def video_stream(path):
    streams = json.loads(run("ffprobe", "-v", "error", "-show_streams", "-of", "json", path))["streams"]
    return next(s for s in streams if s["codec_type"] == "video")


def render(source: Path, output: Path, copy: dict, *, archived_fade=False):
    video = video_stream(source)
    fps = Fraction(video["r_frame_rate"])
    timescale = Fraction(video["time_base"]).denominator
    if (video["width"], video["height"], video["codec_name"]) != (W, H, "h264") or not 10 <= fps <= 120:
        raise ValueError("Expected a rendered 1080x1920 H.264 interview")
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        temp = Path(folder)
        voice = temp/"narration.wav"
        sentence = "".join(copy["phrases"])
        samples, rate, engine = narrate(sentence)
        length, beats = prepare_voice(samples, rate, voice, copy["phrases"])
        frames = math.ceil(length*fps)
        duration = float(frames/fps)
        print(f"Mandarin opening: {duration:.3f}s, {frames} frames, {copy['kind']}, "
              f"{copy['source']}, phrase boundaries {beats}", flush=True)
        write_intro(source, temp/"intro.mp4", frames, fps, timescale, beats, copy)
        # Both concat inputs must have the same track timescale even for 25 or 30 fps footage.
        run("ffmpeg", "-v", "error", "-i", source, "-map", "0:v", "-c:v", "copy",
            "-video_track_timescale", timescale, temp/"interview.mp4")
        playlist = temp/"join.ffconcat"
        playlist.write_text(f"ffconcat version 1.0\nfile intro.mp4\nduration {duration:.9f}\nfile interview.mp4\n")
        prep = "aresample=48000,aformat=channel_layouts=stereo"
        lead = gain(voice, prep)
        # Only the archived preview has a three-second fade on the first interview sentence.
        if archived_fade:
            prep += ",volume='if(lt(t,3),3/max(0.06,t+0.01),1)':eval=frame"
        body = gain(source, prep)
        graph = (f"[1:a]{lead},apad,atrim=end_sample={round(duration*48000)},asetpts=N/SR/TB[lead];"
                 f"[2:a]{body},atrim=end_sample={round(float(video['duration'])*48000)},asetpts=N/SR/TB[interview];"
                 "[lead][interview]concat=n=2:v=0:a=1[audio]")
        run("ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "1", "-i", playlist,
            "-i", voice, "-i", source, "-filter_complex", graph, "-map", "0:v", "-map", "[audio]",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-metadata", f"comment={DURATION_TAG}{duration:.6f}",
            "-video_track_timescale", timescale, "-movflags", "+faststart", output)
        final = video_stream(output)
        if (int(final["nb_frames"]) != int(video["nb_frames"]) + frames or
                abs(float(final["duration"]) - float(video["duration"]) - duration) > .1):
            raise ValueError("Opening and interview did not join on the original timeline")
        return {**copy, "voice": engine, "narration": sentence, "intro_frames": frames, "intro_seconds": duration,
                "freeze_end": FADE_END, "phrase_changes": beats, "body_frames": int(video["nb_frames"])}
