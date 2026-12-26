"""A live interview inset with synchronized captions and a three-branch topic diagram."""
from functools import lru_cache
import re

from PIL import Image, ImageDraw

from kc_cover_topic import cover_keywords, english_topic
from kc_layout import (
    CAPTION_H, CAPTION_Y, COVER_CAPTION_Y, COVER_H, COVER_W, COVER_X, COVER_Y,
    COVER_DIAGRAM_Y, LEGACY_COVER_X, LEGACY_COVER_Y, LEGACY_COVER_CAPTION_Y,
    LEGACY_COVER_H, LEGACY_COVER_W, MAIN_H, MAIN_Y, OUT_H, OUT_W, POSTER_SECONDS,
)
from render_overlays_pillow import BLACK, WHITE, YELLOW, get_font

COVER_FILE = "live_cover.png"
LEGACY_COVER_FILE = "legacy_cover.png"
POSTER_FILE = "interview_poster.png"
INK = (15, 14, 12, 255)
SLATE = (39, 36, 31, 255)
RULE = (159, 141, 100, 255)


def cover_filter(body: str, art: str, output: str, end: float, *, live=None, poster=None, legacy=False) -> str:
    """Keep the interview clock running underneath the short full-frame poster."""
    enabled = f"enable=lt(t\\,{end:.3f})"
    x, y, caption = COVER_X, COVER_Y, COVER_CAPTION_Y
    graph = f"[{body}]format=yuv420p,split[full][opening];[opening]trim=end={end:.3f}"
    if live:
        # Production frames the wide view directly from the original feed.
        graph += "[captions];"
    else:
        # Archived previews have only a finished 1080x768 interview window.
        height, w, h = 608, COVER_W, COVER_H
        if legacy:
            x, y, caption = LEGACY_COVER_X, LEGACY_COVER_Y, LEGACY_COVER_CAPTION_Y
            height, w, h = MAIN_H, LEGACY_COVER_W, LEGACY_COVER_H
        top = MAIN_Y + (MAIN_H - height) // 2
        graph += (f",split[shot][captions];[shot]crop={OUT_W}:{height}:0:{top},"
                  f"scale={w}:{h}:flags=lanczos[inset];")
        live = "inset"
    final = "with_captions" if poster else output
    graph += (
        f"[captions]crop={OUT_W}:{CAPTION_H}:0:{CAPTION_Y}[cue];"
        f"[full][{art}]overlay=0:0:{enabled}[composed];"
        f"[composed][{live}]overlay={x}:{y}:{enabled}[interview];"
        f"[interview][cue]overlay=0:{caption}:{enabled}[{final}]"
    )
    if poster:
        graph += f";[{final}][{poster}]overlay=0:0:enable=lt(t\\,{POSTER_SECONDS:.3f})[{output}]"
    return graph


def _circle(draw, x, y, radius, color, width=0):
    options = {"outline": color, "width": width} if width else {"fill": color}
    draw.ellipse((x-radius, y-radius, x+radius, y+radius), **options)


# A topic symbol and three branches show related ideas without implying
# weights, chronological order or a direction of change.
SUBJECTS = {
    "chip": r"半导体|芯片|晶圆|算力|数据中心|人工智能|(?<![A-Za-z])(?:AI|GPU|CPU)(?![A-Za-z])",
    "wallet": r"消费|开支|支出|刷卡|信用卡|购物|零售|支付|物价|通胀|收入|金融欺诈",
    "property": r"楼市|房租|住房|房贷|租房|地产|写字楼|房产|住宅|空置率|购房|租赁",
    "bank": r"利率|降息|加息|美联储|央行|借贷|银行|存款|贷款|信贷|债券|货币政策|参议院|白宫|国会",
    "factory": r"建厂|制造|投产|工厂|工业|产能|生产线|供应链",
    "globe": r"全球|贸易|国际|进出口|关税|出口|进口|海外|跨境|航运|邮轮|国际贸易|峰会|外交",
}


def _subject(*parts):
    for part in parts:
        for symbol, pattern in SUBJECTS.items():
            if re.search(pattern, part, re.I):
                return symbol
    return "document"


@lru_cache(maxsize=16)
def _symbol(subject, size):
    """Draw the original topic pictograms in the headline palette."""
    icon = Image.new("RGBA", (640, 640))
    d = ImageDraw.Draw(icon)
    if subject == "wallet":
        # A card and a receipt tucked into a wallet.
        d.rounded_rectangle((47, 197, 559, 523), 44, fill=SLATE, outline=WHITE, width=15)
        d.polygon([(95, 220), (371, 67), (474, 256), (162, 351)], fill=WHITE)
        d.line((127, 255, 398, 107), fill=INK, width=27)
        d.rounded_rectangle((302, 105, 528, 348), 15, fill=WHITE)
        for y, stop in ((154, 479), (197, 435), (240, 465)):
            d.line((342, y, stop, y), fill=SLATE, width=14)
        d.rounded_rectangle((47, 273, 574, 554), 45, fill=SLATE, outline=WHITE, width=16)
        d.rounded_rectangle((383, 357, 599, 468), 54, fill=YELLOW)
        _circle(d, 445, 412, 21, INK)
        d.line((102, 493, 245, 493), fill=WHITE, width=13)
    elif subject == "chip":
        for p in range(170, 500, 60):
            d.line((p, 43, p, 597), fill=WHITE, width=19)
            d.line((43, p, 597, p), fill=WHITE, width=19)
        d.rounded_rectangle((98, 98, 542, 542), 60, fill=SLATE, outline=WHITE, width=17)
        d.rounded_rectangle((183, 183, 457, 457), 16, fill=INK, outline=YELLOW, width=14)
        for x, y, w, h in ((228, 228, 99, 99), (348, 228, 64, 99), (228, 348, 184, 64)):
            d.rectangle((x, y, x+w, y+h), fill=YELLOW)
    elif subject == "property":
        for x, y in ((296, 62), (81, 237)):
            d.rectangle((x, y, x+263, 551), fill=SLATE, outline=WHITE, width=16)
            for row in range(y+49, 495, 77):
                for col in (x+49, x+115, x+181):
                    d.rectangle((col, row, col+33, row+36), fill=YELLOW if (row+col)%3 else WHITE)
        d.line((36, 558, 604, 558), fill=WHITE, width=16)
    elif subject == "bank":
        d.polygon([(35, 210), (320, 50), (605, 210)], fill=WHITE)
        _circle(d, 320, 147, 30, INK)
        for x in range(133, 510, 124):
            d.rectangle((x-29, 248, x+29, 450), fill=WHITE)
        d.rectangle((86, 484, 554, 512), fill=WHITE)
        d.rectangle((36, 540, 604, 572), fill=YELLOW)
    elif subject == "factory":
        d.rectangle((440, 92, 535, 382), fill=SLATE, outline=WHITE, width=16)
        d.line((440, 159, 535, 159), fill=YELLOW, width=29)
        d.polygon([(52, 550), (52, 321), (233, 196), (233, 321), (414, 196),
                   (414, 322), (588, 322), (588, 550)], fill=SLATE, outline=WHITE, width=16)
        for x in (110, 231, 352, 473):
            d.rectangle((x, 399, x+57, 462), fill=YELLOW)
    elif subject == "globe":
        _circle(d, 320, 320, 266, SLATE)
        _circle(d, 320, 320, 266, WHITE, 15)
        d.ellipse((189, 61, 451, 579), outline=WHITE, width=13)
        d.line((56, 320, 584, 320), fill=WHITE, width=13)
        for y in (183, 457):
            d.line((96, y, 544, y), fill=WHITE, width=13)
        for x, y in ((195, 320), (425, 183), (425, 457)):
            _circle(d, x, y, 32, YELLOW)
    else:
        d.rounded_rectangle((83, 100, 481, 589), 28, fill=SLATE, outline=WHITE, width=14)
        d.rounded_rectangle((151, 44, 549, 529), 28, fill=INK, outline=WHITE, width=16)
        d.rectangle((213, 123, 327, 221), fill=YELLOW)
        for y, stop in ((278, 481), (346, 481), (414, 388)):
            d.line((213, y, stop, y), fill=WHITE, width=18)
    return icon.resize((size, size), Image.Resampling.LANCZOS)


def _text(draw, text, x, y, width, size, color):
    face = get_font(size)
    if face.getlength(text) > width:
        face = get_font(int(size * width / face.getlength(text)))
    left, top, _, bottom = face.getbbox(text)
    draw.text((x-left, round(y - (top + bottom) / 2)), text, font=face, fill=color)


def render_cover(clip: dict, *, legacy: bool = False) -> Image.Image:
    """Leave the title transparent and reserve the picture and caption bands for live video."""
    labels = [word for word in cover_keywords(clip) if word]
    topic = english_topic(clip)
    plate = Image.new("RGBA", (OUT_W, OUT_H))
    draw = ImageDraw.Draw(plate)
    draw.rectangle((0, MAIN_Y, OUT_W, OUT_H), fill=BLACK)
    if legacy:
        if topic:
            _text(draw, topic, 62, LEGACY_COVER_Y + 90, LEGACY_COVER_X - 114, 90, WHITE)
            draw.rectangle((62, LEGACY_COVER_Y + 163, 185, LEGACY_COVER_Y + 168), fill=YELLOW)
        center, size, icon_x = 1320, 460, 22
        pitch, half_height, line_x, label_x = 238, 260, 463, 672
    else:
        if topic:
            # The English subject now has its own row above the wider shot.
            row_y = (MAIN_Y + COVER_Y) // 2
            draw.rectangle((COVER_X, row_y - 19, COVER_X + 5, row_y + 19), fill=YELLOW)
            _text(draw, topic, COVER_X + 22, row_y, COVER_W - 44, 42, WHITE)
        # Fit the pictogram and all branches between subtitles and player controls.
        center = (COVER_DIAGRAM_Y + OUT_H - 280) // 2
        size, icon_x = 336, 58
        pitch, half_height, line_x, label_x = 114, 132, 388, 584
    if not labels:
        return plate

    icon = _symbol(_subject(clip.get("title") or "", *labels), size)
    plate.alpha_composite(icon, (icon_x, center - size // 2))

    # Supersample curves and markers together at twice their final size.
    mid = 2 * half_height
    lines = Image.new("RGBA", (360, 2 * mid))
    pen = ImageDraw.Draw(lines)
    for i, label in enumerate(labels):
        offset = round(pitch * (i - (len(labels) - 1) / 2))
        curve = []
        for k in range(151):
            t = k / 150
            curve.append((24 + 2*k, round(mid + 2*offset*t*t*(3 - 2*t))))
        pen.line(curve, fill=RULE, width=9, joint="curve")
        _circle(pen, 324, mid + 2*offset, 22, YELLOW)
        _text(draw, label, label_x, center + offset, OUT_W - 58 - label_x,
              85, YELLOW if i == 1 else WHITE)
    _circle(pen, 24, mid, 20, YELLOW)
    plate.alpha_composite(lines.resize((180, mid), Image.Resampling.LANCZOS), (line_x, center - half_height))
    return plate
