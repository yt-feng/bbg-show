"""A live interview inset with synchronized captions and a three-branch topic diagram."""
from functools import lru_cache
import re

from PIL import Image, ImageDraw

from kc_cover_topic import cover_keywords, english_topic
from kc_layout import (
    CAPTION_H, CAPTION_Y, COVER_CAPTION_Y, COVER_H, COVER_W, COVER_X, COVER_Y,
    MAIN_H, MAIN_Y, OUT_H, OUT_W,
)
from render_overlays_pillow import BLACK, WHITE, YELLOW, get_font

COVER_FILE = "live_cover.png"
INK = (15, 14, 12, 255)
SLATE = (39, 36, 31, 255)
RULE = (159, 141, 100, 255)


def cover_filter(body: str, art: str, output: str, end: float) -> str:
    """Scale just the moving interview. Keep the title, PTS and subtitle pixels intact."""
    enabled = f"enable=lt(t\\,{end:.3f})"
    return (
        f"[{body}]format=yuv420p,split[full][opening];"
        f"[opening]trim=end={end:.3f},split[shot][captions];"
        f"[shot]crop={OUT_W}:{MAIN_H}:0:{MAIN_Y},scale={COVER_W}:{COVER_H}:flags=lanczos[inset];"
        f"[captions]crop={OUT_W}:{CAPTION_H}:0:{CAPTION_Y}[cue];"
        f"[full][{art}]overlay=0:0:{enabled}[composed];"
        f"[composed][inset]overlay={COVER_X}:{COVER_Y}:{enabled}[interview];"
        f"[interview][cue]overlay=0:{COVER_CAPTION_Y}:{enabled}[{output}]"
    )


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


def render_cover(clip: dict) -> Image.Image:
    """Keep the title visible and give the topic diagram the largest area."""
    labels = [word for word in cover_keywords(clip) if word]
    topic = english_topic(clip)
    plate = Image.new("RGBA", (OUT_W, OUT_H))
    draw = ImageDraw.Draw(plate)
    draw.rectangle((0, MAIN_Y, OUT_W, OUT_H), fill=BLACK)
    if topic:
        # The English phrase shares a row with the small interview on the right.
        _text(draw, topic, 62, COVER_Y + 90, COVER_X - 114, 90, WHITE)
        draw.rectangle((62, COVER_Y + 163, 185, COVER_Y + 168), fill=YELLOW)
    if not labels:
        return plate

    center = 1320
    size = 460
    icon = _symbol(_subject(clip.get("title") or "", *labels), size)
    plate.alpha_composite(icon, (22, center - size // 2))

    # All three terms and their connections are visible from frame zero.
    # Supersample the curves and leave the bottom clear for player controls.
    lines = Image.new("RGBA", (360, 1040))
    pen = ImageDraw.Draw(lines)
    for i, label in enumerate(labels):
        offset = round(238 * (i - (len(labels) - 1) / 2))
        curve = []
        for k in range(151):
            t = k / 150
            curve.append((24 + 2*k, round(520 + 2*offset*t*t*(3 - 2*t))))
        pen.line(curve, fill=RULE, width=9, joint="curve")
        _circle(pen, 324, 520 + 2*offset, 22, YELLOW)
        _text(draw, label, 672, center + offset, 350, 85, YELLOW if i == 1 else WHITE)
    _circle(pen, 24, 520, 20, YELLOW)
    plate.alpha_composite(lines.resize((180, 520), Image.Resampling.LANCZOS), (463, center - 260))
    return plate
