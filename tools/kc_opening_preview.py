"""Render one editorial opening against the locked Weekend interview. Preview only."""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import tempfile
import wave
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from kc_layout import MAIN_Y, OUT_W as W, OUT_H as H
from render_overlays_pillow import get_font

PHRASES = ("几笔看似无关的转账，", "可能都流向了", "同一个账户。")
GOLD = "#ffcf48"
PAPER = "#fffaf0"
TEAL = "#7ddacd"
INK = "#08191c"
font = lru_cache(maxsize=32)(get_font)


def run(*args):
    return subprocess.check_output([str(a) for a in args])


@lru_cache(maxsize=12)
def display(size):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "/System/Library/Fonts/Supplemental/Arial Bold.ttf"):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return font(size)


def label(draw, center, words, face, fill=PAPER, align="center"):
    left, top, right, bottom = draw.textbbox((0, 0), words, font=face)
    x, y = center
    offset = {"left": left, "center": (left+right)/2, "right": right}[align]
    draw.text((round(x-offset), round(y-(top+bottom)/2)), words, font=face, fill=fill)


def bank(draw, x, y, color):
    draw.polygon([(x-52, y-18), (x, y-45), (x+52, y-18)], fill=color)
    draw.ellipse((x-4, y-32, x+4, y-24), fill=INK)
    for offset in (-33, -11, 11, 33):
        draw.rectangle((x+offset-5, y-12, x+offset+5, y+25), fill=color)
    for dy, w in ((31, 45), (41, 53)):
        draw.line((x-w, y+dy, x+w, y+dy), fill=color, width=6)


def background(movie):
    frame = run("ffmpeg", "-v", "error", "-i", movie, "-frames:v", "1",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
    source = Image.frombytes("RGB", (W, H), frame)
    base = Image.new("RGB", (W, H), INK)
    # Keep the guest in the same coordinates as frame zero of the interview.
    # Feather just the edges and cover the cut-off original lower third.
    guest = source.crop((0, MAIN_Y, W, 1098))
    y, x = np.ogrid[MAIN_Y:1098, :W]
    opacity = (np.clip((1098-y)/142, 0, 1) * np.clip((y-MAIN_Y)/85, 0, 1)
               * np.clip((x+125)/605, .19, 1))
    base.paste(guest, (0, MAIN_Y), Image.fromarray(np.uint8(opacity*255)))
    draw = ImageDraw.Draw(base)
    for xi in (64, 83, 102):
        draw.polygon([(xi, 206), (xi+12, 165), (xi+24, 165), (xi+12, 206)], fill=GOLD)
    label(draw, (146, 185), "KC 桌面", font(42), align="left")
    label(draw, (1012, 185), "彭博周末  /  金融观察", font(31, False), TEAL, "right")
    draw.line((64, 236, 1016, 236), fill="#375557", width=2)
    headline = "家银行如何联手反诈？"
    digits = "2,800"
    dfont = display(99)
    hfont = font(66)
    space = 18
    width = draw.textlength(digits, font=dfont) + space + draw.textlength(headline, font=hfont)
    start = round((W-width)/2)
    label(draw, (start, 333), digits, dfont, GOLD, "left")
    label(draw, (start+draw.textlength(digits, font=dfont)+space, 332), headline, hfont, PAPER, "left")
    draw.rectangle((66, 853, 128, 860), fill=GOLD)
    label(draw, (65, 914), "纳斯达克 CEO", font(41), align="left")
    label(draw, (65, 974), "Adena Friedman", display(34), "#d7e8e5", "left")
    for y in range(1110, 1524, 25):
        for x in range(65, 1020, 25):
            draw.ellipse((x-1, y-1, x+1, y+1), fill="#244043")
    draw.line((64, 1553, 1016, 1553), fill="#375557", width=2)
    label(draw, (540, 1829), "跨行转账示意    /    KC 制图    /    AI 配音", font(27, False), "#95afae")
    return base


def ease(p):
    p = min(1, max(0, p))
    return p*p*(3-2*p)


def opening_frame(base, t, beats):
    canvas = base.copy()
    draw = ImageDraw.Draw(canvas)
    # Three schematic senders. The original still and the complete diagram are
    # present from frame 0. Only the flow and the spoken emphasis change.
    center = 540
    # Supersample the moving lines, so the diagonals stay smooth on a phone.
    flow = Image.new("RGBA", (W*3, 180*3))
    pen = ImageDraw.Draw(flow)
    for index, (x, name) in enumerate(((196, "甲银行"), (540, "乙银行"), (884, "丙银行"))):
        launch = (0, beats[0]-.27, beats[0]+.12)[index]
        elapsed = t-launch
        shade = GOLD if elapsed >= 0 else TEAL
        bank(draw, x, 1145, shade)
        label(draw, (x, 1238), name, font(37), shade)
        end_x = center + (index-1)*96
        path = [(round(3*(x+(end_x-x)*ease(k/200))), round(3*(23+139*k/200))) for k in range(201)]
        pen.line(path, fill="#4c797a", width=15, joint="curve")
        if elapsed >= 0:
            p = min(200, int(200*(elapsed+.10)/max(.62, beats[1]-launch)))
            pen.line(path[:p+1], fill=GOLD, width=18, joint="curve")
            px, py = path[p]
            pen.ellipse((px-48, py-48, px+48, py+48), fill="#705935")
            pen.ellipse((px-27, py-27, px+27, py+27), fill=GOLD)
    flow = flow.resize((W, 180), Image.Resampling.LANCZOS)
    canvas.paste(flow, (0, 1265), flow)
    arrived = t >= beats[1]-.08
    shade = GOLD if arrived else TEAL
    draw.rounded_rectangle((331, 1424, 749, 1515), radius=45, fill=shade if arrived else INK,
                           outline=shade, width=3)
    fg = INK if arrived else shade
    draw.ellipse((388, 1445, 412, 1469), fill=fg)
    draw.pieslice((377, 1474, 423, 1507), 180, 360, fill=fg)
    label(draw, (566, 1469), "同一收款账户", font(41), fg)
    current = int(t >= beats[0]) + int(t >= beats[1])
    subfont = font(68)
    label(draw, (540, 1630), PHRASES[0], subfont, GOLD if current == 0 else PAPER)
    origin = (W-draw.textlength("".join(PHRASES[1:]), font=subfont))/2
    for i in (1, 2):
        draw.text((origin, 1719), PHRASES[i], font=subfont, fill=GOLD if current == i else PAPER, anchor="lm")
        origin += draw.textlength(PHRASES[i], font=subfont)
    return canvas


def synthesize(model_dir):
    import sherpa_onnx as so
    model = so.OfflineTtsKokoroModelConfig(
        model=str(model_dir / "model.onnx"), voices=str(model_dir / "voices.bin"),
        tokens=str(model_dir / "tokens.txt"), data_dir=str(model_dir / "espeak-ng-data"),
        lexicon=f"{model_dir}/lexicon-us-en.txt,{model_dir}/lexicon-zh.txt",
    )
    config = so.OfflineTtsConfig(model=so.OfflineTtsModelConfig(kokoro=model, num_threads=2))
    if not config.validate():
        raise ValueError("Check the Kokoro Mandarin model and lexicon")
    voice = so.OfflineTts(config).generate("".join(PHRASES), sid=47, speed=1.02)
    return np.asarray(voice.samples, dtype=np.float32), voice.sample_rate


def prepare_voice(samples, rate, dest):
    threshold = np.max(np.abs(samples)) * .012
    active = np.flatnonzero(np.abs(samples) > threshold)
    if not active.size:
        raise ValueError("Narration is silent")
    samples = samples[max(0, active[0]-round(rate*.042)):active[-1]+round(rate*.065)]
    samples = np.pad(samples, (0, round(rate*.095)))
    length = len(samples)/rate
    if not 2.4 < length < 8.5:
        raise ValueError(f"Unexpected narration length {length}")
    # Locate low-energy boundaries near the two phrase changes in one reading.
    energy = np.convolve(samples**2, np.ones(round(rate*.085))/round(rate*.085), mode="same")
    beats = []
    for expected in (.438, .724):
        a, b = (round(len(samples)*(expected+dt)) for dt in (-.079, .079))
        beats.append(round((a+int(np.argmin(energy[a:b])))/rate, 3))
    with wave.open(str(dest), "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        out.writeframes(np.asarray(np.clip(samples, -1, 1)*32766, dtype="<i2").tobytes())
    return length, beats


def write_intro(source, destination, frames, fps, beats):
    base = background(source)
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{W}x{H}", "-r", str(fps), "-i", "-", "-an",
           "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setsar=1",
           "-c:v", "libx264", "-profile:v", "high", "-level:v", "4.0", "-preset", "fast",
           "-crf", "13", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
           "-video_track_timescale", str(fps.numerator), str(destination)]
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
                             "-f", "null", "-"], check=True, stderr=subprocess.PIPE, text=True)
    stats = json.loads(result.stderr[result.stderr.rindex("{"):].split("}")[0]+"}")
    level = float(stats["input_i"])
    if not math.isfinite(level):
        raise ValueError("Audio contains no measurable speech")
    return f"{filters},volume={-18-level:.2f}dB,alimiter=limit=0.83:level=0:latency=1"


def render(source, target, model_dir, test_voice=None):
    streams = json.loads(run("ffprobe", "-v", "error", "-show_streams", "-of", "json", source))["streams"]
    video = next(s for s in streams if s["codec_type"] == "video")
    fps = Fraction(video["r_frame_rate"])
    if (video["width"], video["height"], video["codec_name"], fps) != (W, H, "h264", Fraction(30000, 1001)):
        raise ValueError("This preview expects the archived 1080p Weekend interview")
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        temp = Path(folder)
        voice = temp/"narration.wav"
        if test_voice:
            with wave.open(str(test_voice), "rb") as audio:
                samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2") / 32768.
                rate = audio.getframerate()
        else:
            samples, rate = synthesize(model_dir)
        length, beats = prepare_voice(samples, rate, voice)
        frames = math.ceil(length*fps)
        duration = float(frames/fps)
        print(f"Mandarin opening: {duration:.3f}s, {frames} frames, phrase boundaries {beats}", flush=True)
        write_intro(source, temp/"intro.mp4", frames, fps, beats)
        # Stream-copy original pictures, including original timed inserts, on the original timebase.
        run("ffmpeg", "-v", "error", "-i", source, "-map", "0:v", "-c:v", "copy", temp/"interview.mp4")
        playlist = temp/"join.ffconcat"
        playlist.write_text(f"ffconcat version 1.0\nfile intro.mp4\nduration {duration:.9f}\nfile interview.mp4\n")
        prep = "aresample=48000,aformat=channel_layouts=stereo"
        lead = gain(voice, prep)
        # The published interview uses a linear fade from zero for the first 3 s.
        body = gain(source, prep+",volume='if(lt(t,3),3/max(0.06,t+0.01),1)':eval=frame")
        graph = (f"[1:a]{lead},apad,atrim=end_sample={round(duration*48000)},asetpts=N/SR/TB[lead];"
                 f"[2:a]{body},atrim=end_sample={round(float(video['duration'])*48000)},asetpts=N/SR/TB[interview];"
                 "[lead][interview]concat=n=2:v=0:a=1[audio]")
        output = target/"preview.mp4"
        run("ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "1", "-i", playlist,
            "-i", voice, "-i", source, "-filter_complex", graph, "-map", "0:v", "-map", "[audio]",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-video_track_timescale", str(fps.numerator), "-movflags", "+faststart", output)
        receipt = {"narration": "".join(PHRASES), "intro_frames": frames, "intro_seconds": duration,
                   "phrase_changes": beats, "body_frames": int(video["nb_frames"])}
        (target/"opening.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2)+"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    render(args.source, args.out, args.model_dir)
