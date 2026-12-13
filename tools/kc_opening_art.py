"""KC editorial opener. The only source image is a short, unmoving first-frame inset."""
from __future__ import annotations

import math
import re
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from kc_layout import MAIN_Y, OUT_H as H, OUT_W as W
from render_overlays_pillow import FONT_PRESETS, find_font, headline_layout, line_text, wrap_text

SOURCE_BOX = (0, MAIN_Y, W, 1098)
FREEZE_BOX = (476, 392, 1016, 731)
HOLD, FADE_END = 1.10, 1.40
GOLD, TEAL, PAPER = "#ffcf48", "#7ddacd", "#fffaf0"
INK, SLATE, RULE, MUTED = "#08191c", "#103239", "#386063", "#acc1bf"
KINDS = {"banks": "跨行转账示意", "compare": "对照分析", "focus": "观察重点", "flow": "关键环节"}


@lru_cache(maxsize=2)
def _face(bold):
    return find_font(FONT_PRESETS["noto-sc"]["bold" if bold else "regular"], bold)


@lru_cache(maxsize=80)
def _font(size, bold=True):
    path, index = _face(bold)
    return ImageFont.truetype(path, size, index=index)


def _fit(words, width, size, bold=True):
    face = _font(size, bold)
    while face.getlength(words) > width and size > 10:
        size = max(10, min(size - 1, math.floor(size * width / face.getlength(words))))
        face = _font(size, bold)
    return face


def _label(draw, x, y, words, face, color=PAPER, anchor="m"):
    draw.text((x, y), words, font=face, fill=color, anchor=anchor + "m")


def _ease(p):
    p = min(1., max(0., p))
    return p*p*(3-2*p)


def _circle(draw, x, y, radius, color, width=0):
    options = {"outline": color, "width": width} if width else {"fill": color}
    draw.ellipse((x-radius, y-radius, x+radius, y+radius), **options)


def _account(draw, x, y, color):
    _circle(draw, x, y-15, 17, color)
    draw.pieslice((x-33, y+9, x+33, y+55), 180, 360, fill=color)


def _lens():
    """A magnifying glass scanning an abstract halftone pattern after the freeze."""
    img = Image.new("RGB", (540, 339), INK)
    d = ImageDraw.Draw(img)
    x, y = 235, 139
    for i in range(15, 538, 17):
        for j in range(9, 335, 17):
            distance = math.hypot(i-x, j-y)
            if distance > 135:
                _circle(d, i, j, 2, RULE)
    d.line((313, 221, 398, 306), fill=GOLD, width=30)
    _circle(d, 398, 306, 15, GOLD)
    _circle(d, x, y, 118, SLATE)
    _circle(d, x, y, 118, TEAL, 7)
    _circle(d, x, y, 100, RULE, 2)
    for i in range(-4, 5):
        for j in range(-4, 5):
            if i*i+j*j <= 18:
                _circle(d, x+i*21, y+j*21, 4, TEAL if abs(i+j) < 4 else RULE)
    _circle(d, x, y, 29, SLATE)
    _circle(d, x, y, 27, GOLD, 3)
    _circle(d, x, y, 10, GOLD)
    return img


@dataclass
class _Artwork:
    background: Image.Image
    freeze: Image.Image
    copy: dict
    captions: list[Image.Image]


def _captions(phrases):
    first, second, last = phrases
    face = min((_fit(line, 966, 68) for line in (first, second+last)), key=lambda f: f.size)
    for active in range(3):
        layer = Image.new("RGB", (W, 204), INK)
        d = ImageDraw.Draw(layer)
        _label(d, W//2, 57, first, face, GOLD if active == 0 else PAPER)
        left = (W-face.getlength(second+last))/2
        _label(d, left, 146, second, face, GOLD if active == 1 else PAPER, "l")
        _label(d, left+face.getlength(second), 146, last, face, GOLD if active == 2 else PAPER, "l")
        yield layer


def _detail_lines(draw, detail, keywords):
    """Reuse the interview's phrase-aware balancing. Fit the result to the inset rail."""
    try:
        _, lines, _, _ = headline_layout(draw, detail, keywords, 381, 148, 8)
    except ImportError:
        # The isolated graphics preview does not require the production tokenizer.
        for size in range(48, 23, -2):
            lines = wrap_text(detail, _font(size), 381, draw)
            if len(lines) <= 3:
                break
    return [line_text(line) for line in lines]


def background(movie: Path, copy: dict) -> _Artwork:
    frame = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(movie), "-frames:v", "1",
                                     "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
    source = Image.frombytes("RGB", (W, H), frame).crop(SOURCE_BOX)
    inset = source.resize((540, 339), Image.Resampling.LANCZOS)
    page = Image.new("RGB", (W, H), INK)
    d = ImageDraw.Draw(page)
    for x in (64, 83, 102):
        d.polygon([(x, 206), (x+12, 165), (x+24, 165), (x+12, 206)], fill=GOLD)
    _label(d, 146, 185, "KC 桌面", _font(42), PAPER, "l")
    series = copy["series"]
    _label(d, 1016, 185, series, _fit(series, 540, 35), TEAL, "r")
    d.line((64, 236, 1016, 236), fill=RULE, width=2)
    headline = copy["headline"]
    title_face = _fit(headline, 958, 80)
    left = (W-title_face.getlength(headline))/2
    for part in re.split(r"([0-9]+(?:[.,][0-9]+)*[%％]?)", headline):
        if part:
            _label(d, left, 309, part, title_face, GOLD if part[0].isdigit() else PAPER, "l")
            left += title_face.getlength(part)

    # The editorial explanation stays put during the inset's dissolve.
    page.paste(_lens(), FREEZE_BOX)
    d.rectangle((64, 417, 73, 449), fill=GOLD)
    _label(d, 94, 432, KINDS[copy["kind"]], _font(34), GOLD, "l")
    lines = _detail_lines(d, copy["detail"], copy["labels"])
    face = min((_fit(line, 381, 48) for line in lines), key=lambda f: f.size)
    for i, line in enumerate(lines):
        _label(d, 64, 559+(i-(len(lines)-1)/2)*60, line, face, PAPER, "l")
    speaker = copy.get("speaker") or ""
    if speaker:
        _label(d, 64, 694, speaker, _fit(speaker, 381, 30, False), MUTED, "l")

    d.line((64, 769, 1016, 769), fill=RULE, width=2)
    d.line((64, 1553, 1016, 1553), fill=RULE, width=2)
    credit = "    /    ".join(filter(None, ("KC 制图", "AI 配音", copy["credit"])))
    _label(d, 540, 1830, credit, _fit(credit, 950, 29, False), "#aab4b5")
    return _Artwork(page, inset, copy, list(_captions(copy["phrases"])))


def _track(draw, path, progress):
    """Move a single point along a path, tracing the portion already travelled."""
    draw.line(path, fill=RULE, width=9, joint="curve")
    if progress < 0:
        return
    end = round((len(path)-1)*_ease(progress))
    draw.line(path[:end+1], fill=GOLD, width=11, joint="curve")
    x, y = path[end]
    _circle(draw, x, y, 38, "#6d582e")
    _circle(draw, x, y, 20, GOLD)


def _banks(d, labels, t, beats, active):
    for i, x in enumerate((390, 1080, 1770)):
        start = (0., beats[0]*.58, beats[0])[i]
        color = GOLD if t >= start else TEAL
        d.polygon([(x-153, 246), (x, 160), (x+153, 246)], fill=color)
        _circle(d, x, 211, 13, INK)
        for offset in (-96, -32, 32, 96):
            d.rectangle((x+offset-15, 264, x+offset+15, 369), fill=color)
        for y, w in ((390, 130), (422, 151)):
            d.line((x-w, y, x+w, y), fill=color, width=18)
        _label(d, x, 541, labels[i], _font(107), color)
        path = [(round(x+(1080+(i-1)*210-x)*_ease(k/300)), 660+2*k) for k in range(301)]
        _track(d, path, (t-start+.09) / max(.2, beats[1]-start))
    arrived = active == 2
    d.rounded_rectangle((574, 1256, 1586, 1480), 112, fill=GOLD if arrived else INK,
                        outline=GOLD if arrived else TEAL, width=8)
    fg = INK if arrived else TEAL
    _account(d, 728, 1368, fg)
    _label(d, 1146, 1368, "同一收款账户", _font(104), fg)


def _flow(d, labels, t, beats, active):
    xs, ys = (340, 637, 340), (302, 800, 1298)
    for i in range(2):
        path = [(round(xs[i]+(xs[i+1]-xs[i])*_ease(k/249)), ys[i]+2*k) for k in range(250)]
        start = (0, beats[0])[i]
        _track(d, path, (t-start) / max(.2, beats[i]-start))
    for i, (x, y) in enumerate(zip(xs, ys)):
        fg = GOLD if active == i else TEAL
        _circle(d, x, y, 135, INK)
        _circle(d, x, y, 135, fg, 8)
        _label(d, x, y, f"{i+1:02d}", _font(116), fg)
        d.line((x+150, y, 883, y), fill=fg, width=6)
        d.polygon([(884, y), (847, y-21), (847, y+21)], fill=fg)
        _label(d, 964, y, labels[i], _fit(labels[i], 1080, 148), GOLD if i == active else PAPER, "l")


def _compare(d, labels, t, beats, active):
    # The balance is level. No company or item is assigned an invented value.
    for i, x in enumerate((568, 1592)):
        fg = GOLD if active == i else TEAL
        _label(d, x, 275, "AB"[i], _font(129), fg)
        _label(d, x, 498, labels[i], _fit(labels[i], 866, 133), PAPER)
        d.line((x-431, 640, x+431, 640), fill=fg, width=10)
        d.line((x, 640, x, 891), fill=fg, width=8)
        _circle(d, x, 891, 24, fg)
    fg = GOLD if active == 2 else TEAL
    d.line((568, 891, 1592, 891), fill=fg, width=10)
    for start, end in ((568, 1080), (1592, 1080)):
        path = [(round(start+(end-start)*k/150), 891) for k in range(151)]
        _track(d, path, t/beats[1])
    d.polygon([(1080, 896), (934, 1123), (1226, 1123)], fill=fg)
    _label(d, 1080, 1330, labels[2], _fit(labels[2], 1820, 147), fg)


def _focus(d, labels, t, beats, active):
    # Equal segments identify the three themes, without implying relative sizes.
    ring = (164, 362, 1040, 1238)
    for i, (y, angle) in enumerate(zip((312, 800, 1288), (-207, -87, 33))):
        fg = GOLD if active == i else TEAL
        d.arc(ring, angle, angle+111, fill=fg, width=46 if active == i else 14)
        d.line((1160, y, 1264, y), fill=fg, width=8)
        _label(d, 1320, y, labels[i], _fit(labels[i], 730, 126), fg if i == active else PAPER, "l")
    _circle(d, 602, 800, 356, RULE, 4)
    _label(d, 602, 800, f"{active+1:02d}", _font(256), GOLD)
    starts = (0, beats[0], beats[1], beats[1]+1.25)
    progress = (t-starts[active])/max(.2, starts[active+1]-starts[active])
    theta = math.radians(-207+120*active+111*_ease(progress))
    _circle(d, round(602+356*math.cos(theta)), round(800+356*math.sin(theta)), 25, GOLD)


def opening_frame(base: _Artwork, t: float, beats: list[float]) -> Image.Image:
    canvas = base.background.copy()
    if t < FADE_END:
        weight = 1-_ease((t-HOLD)/(FADE_END-HOLD))
        inset = base.freeze if t <= HOLD else Image.blend(canvas.crop(FREEZE_BOX), base.freeze, weight)
        canvas.paste(inset, FREEZE_BOX)
    active = int(t >= beats[0]) + int(t >= beats[1])
    canvas.paste(base.captions[active], (0, 1573))

    # Two-times supersampling keeps diagonals and thin arcs clear after encoding.
    graphic = Image.new("RGB", (2*W, 1560), INK)
    draw = ImageDraw.Draw(graphic)
    for y in range(48, 1540, 60):
        for x in range(128, 2050, 60):
            _circle(draw, x, y, 3, "#214144")
    chart = {"banks": _banks, "focus": _focus, "compare": _compare, "flow": _flow}[base.copy["kind"]]
    chart(draw, base.copy["labels"], t, beats, active)
    canvas.paste(graphic.resize((W, 780), Image.Resampling.BOX), (0, 770))
    return canvas
