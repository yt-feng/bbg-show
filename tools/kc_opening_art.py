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


# A topic symbol and three branches show related ideas without implying
# weights, chronological order or a direction of change.
SUBJECTS = {
    "wallet": r"消费|开支|支出|刷卡|信用卡|购物|零售|支付|物价|通胀|收入",
    "chip": r"半导体|芯片|晶圆|算力|数据中心|人工智能|(?<![A-Za-z])(?:AI|GPU|CPU)(?![A-Za-z])",
    "property": r"楼市|房租|住房|房贷|租房|地产|写字楼|房产|住宅|空置率|购房|租赁",
    "bank": r"利率|降息|加息|美联储|央行|借贷|银行|存款|贷款|信贷|债券|货币政策",
    "factory": r"建厂|制造|投产|工厂|工业|产能|生产线|供应链",
    "globe": r"全球|贸易|国际|进出口|关税|出口|进口|海外|跨境|航运",
}


def _subject(*parts):
    for part in parts:
        for symbol, pattern in SUBJECTS.items():
            if re.search(pattern, part, re.I):
                return symbol
    return "document"


@lru_cache(maxsize=16)
def _symbol(subject, size):
    """Draw a topic illustration once, including at the smaller size used by flow charts."""
    icon = Image.new("RGBA", (640, 640))
    d = ImageDraw.Draw(icon)
    if subject == "wallet":
        # A card and a receipt tucked into a wallet.
        d.rounded_rectangle((47, 197, 559, 523), 44, fill=SLATE, outline=TEAL, width=15)
        d.polygon([(95, 220), (371, 67), (474, 256), (162, 351)], fill=TEAL)
        d.line((127, 255, 398, 107), fill=INK, width=27)
        d.rounded_rectangle((302, 105, 528, 348), 15, fill=PAPER)
        for y, stop in ((154, 479), (197, 435), (240, 465)):
            d.line((342, y, stop, y), fill=SLATE, width=14)
        d.rounded_rectangle((47, 273, 574, 554), 45, fill=SLATE, outline=TEAL, width=16)
        d.rounded_rectangle((383, 357, 599, 468), 54, fill=GOLD)
        _circle(d, 445, 412, 21, INK)
        d.line((102, 493, 245, 493), fill=TEAL, width=13)
    elif subject == "chip":
        for p in range(170, 500, 60):
            d.line((p, 43, p, 597), fill=TEAL, width=19)
            d.line((43, p, 597, p), fill=TEAL, width=19)
        d.rounded_rectangle((98, 98, 542, 542), 60, fill=SLATE, outline=TEAL, width=17)
        d.rounded_rectangle((183, 183, 457, 457), 16, fill=INK, outline=GOLD, width=14)
        for x, y, w, h in ((228, 228, 99, 99), (348, 228, 64, 99), (228, 348, 184, 64)):
            d.rectangle((x, y, x+w, y+h), fill=GOLD)
    elif subject == "property":
        for x, y in ((296, 62), (81, 237)):
            d.rectangle((x, y, x+263, 551), fill=SLATE, outline=TEAL, width=16)
            for row in range(y+49, 495, 77):
                for col in (x+49, x+115, x+181):
                    d.rectangle((col, row, col+33, row+36), fill=GOLD if (row+col)%3 else TEAL)
        d.line((36, 558, 604, 558), fill=PAPER, width=16)
    elif subject == "bank":
        d.polygon([(35, 210), (320, 50), (605, 210)], fill=TEAL)
        _circle(d, 320, 147, 30, INK)
        for x in range(133, 510, 124):
            d.rectangle((x-29, 248, x+29, 450), fill=PAPER)
        d.rectangle((86, 484, 554, 512), fill=TEAL)
        d.rectangle((36, 540, 604, 572), fill=GOLD)
    elif subject == "factory":
        d.rectangle((440, 92, 535, 382), fill=SLATE, outline=TEAL, width=16)
        d.line((440, 159, 535, 159), fill=GOLD, width=29)
        d.polygon([(52, 550), (52, 321), (233, 196), (233, 321), (414, 196),
                   (414, 322), (588, 322), (588, 550)], fill=SLATE, outline=TEAL, width=16)
        for x in (110, 231, 352, 473):
            d.rectangle((x, 399, x+57, 462), fill=GOLD)
    elif subject == "globe":
        _circle(d, 320, 320, 266, SLATE)
        _circle(d, 320, 320, 266, TEAL, 15)
        d.ellipse((189, 61, 451, 579), outline=TEAL, width=13)
        d.line((56, 320, 584, 320), fill=TEAL, width=13)
        for y in (183, 457):
            d.line((96, y, 544, y), fill=TEAL, width=13)
        for x, y in ((195, 320), (425, 183), (425, 457)):
            _circle(d, x, y, 32, GOLD)
    else:
        d.rounded_rectangle((83, 100, 481, 589), 28, fill=SLATE, outline=TEAL, width=14)
        d.rounded_rectangle((151, 44, 549, 529), 28, fill=INK, outline=PAPER, width=16)
        d.rectangle((213, 123, 327, 221), fill=GOLD)
        for y, stop in ((278, 481), (346, 481), (414, 388)):
            d.line((213, y, stop, y), fill=TEAL, width=18)
    return icon.resize((size, size), Image.Resampling.LANCZOS)


def _flow(graphic, d, labels, t, beats, active):
    xs, ys = (340, 637, 340), (302, 800, 1298)
    for i in range(2):
        path = [(round(xs[i]+(xs[i+1]-xs[i])*_ease(k/249)), ys[i]+2*k) for k in range(250)]
        start = (0, beats[0])[i]
        _track(d, path, (t-start) / max(.2, beats[i]-start))
    for i, (x, y) in enumerate(zip(xs, ys)):
        fg = GOLD if active == i else TEAL
        _circle(d, x, y, 135, INK)
        _circle(d, x, y, 135, fg, 8)
        icon = _symbol(_subject(labels[i]), 194)
        graphic.paste(icon, (x-97, y-97), icon)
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


@lru_cache(maxsize=3)
def _branch(y):
    return [(800+2*k, round(780+(y-780)*_ease(k/200))) for k in range(201)]


def _focus(graphic, d, copy, t, beats, active):
    labels = copy["labels"]
    symbol = _symbol(_subject(copy["headline"], *labels, copy["detail"]), 680)
    graphic.paste(symbol, (124, 440), symbol)
    # All terms are visible immediately. Light travels along the connection
    # to the term being explained, with no counter or circular progress dial.
    starts = (0, *beats, beats[-1]+1.25)
    progress = (t-starts[active])/max(.2, starts[active+1]-starts[active])
    rows = (292, 780, 1268)
    for i, y in enumerate(rows):
        if i != active:
            d.line(_branch(y), fill=RULE, width=9, joint="curve")
        _circle(d, 1200, y, 19, TEAL)
        _label(d, 1280, y, labels[i], _fit(labels[i], 747, 129), GOLD if i == active else PAPER, "l")
    _track(d, _branch(rows[active]), progress)
    _circle(d, 800, 780, 22, GOLD)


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
    kind = base.copy["kind"]
    if kind == "focus":
        _focus(graphic, draw, base.copy, t, beats, active)
    elif kind == "flow":
        _flow(graphic, draw, base.copy["labels"], t, beats, active)
    else:
        chart = {"banks": _banks, "compare": _compare}[kind]
        chart(draw, base.copy["labels"], t, beats, active)
    canvas.paste(graphic.resize((W, 780), Image.Resampling.BOX), (0, 770))
    return canvas
