#!/usr/bin/env python3
"""Render text overlay PNGs using Pillow (Linux replacement for render_text_overlays.swift).

Reads the same overlay_batch.json format as the Swift renderer and produces
identical transparent PNG outputs for ffmpeg compositing.

Usage: python3 render_overlays_pillow.py batch.json
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont

from wording_guard import placeholder_comment
from kc_layout import CAPTION_Y, COMMENT_BODY_TOP, COMMENT_Y, FOOTER_Y, MAIN_Y, TITLE_SAFE_TOP, reference_credit

# Colors
WHITE = (255, 255, 255, 255)
YELLOW = (255, 209, 51, 255)
BLACK = (0, 0, 0, 255)
MUTED = (184, 184, 184, 255)
SOFT_WHITE = (230, 230, 230, 255)
DEFAULT_DISCLAIMER = (
    "免责声明：本内容仅作观点与信息分享，不构成投资、保险、理财、股票、基金等建议，"
    "市场有风险，投资需谨慎；亦不构成任何证券或金融工具买卖的出价、征价或招揽。"
    "评级、目标价、估值、盈利预测等分析判断，不构成对具体证券/金融工具在具体价位、"
    "具体时点、具体市场表现的投资建议，亦不构成针对任何人的具体投资操作意见。"
    "请结合自身情况独立评估、审慎决策并自行承担风险；本账号不保证资料的准确性、"
    "可靠性、时效性及完整性，亦不构成任何合同或承诺的基础。"
)

FontSpec = Tuple[str, int]


FONT_PRESETS: dict[str, dict[str, list[FontSpec]]] = {
    # The TTC defaults to the JP face in many environments. Use SC explicitly.
    "noto-sc": {
        "bold": [
            ("/usr/share/fonts/opentype/noto/NotoSansCJKsc-Bold.otf", 0),
            ("/usr/share/fonts/noto/NotoSansCJKsc-Bold.otf", 0),
            ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 2),
            ("/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc", 2),
            ("/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc", 2),
            ("/System/Library/Fonts/PingFang.ttc", 0),
            ("/System/Library/Fonts/Hiragino Sans GB.ttc", 2),
            ("/System/Library/Fonts/STHeiti Medium.ttc", 1),
        ],
        "regular": [
            ("/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf", 0),
            ("/usr/share/fonts/noto/NotoSansCJKsc-Regular.otf", 0),
            ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 2),
            ("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc", 2),
            ("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", 2),
            ("/System/Library/Fonts/PingFang.ttc", 0),
            ("/System/Library/Fonts/Hiragino Sans GB.ttc", 0),
        ],
    },
    "noto-serif-sc": {
        "bold": [
            ("/usr/share/fonts/opentype/noto/NotoSerifCJKsc-Bold.otf", 0),
            ("/usr/share/fonts/noto/NotoSerifCJKsc-Bold.otf", 0),
            ("/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc", 2),
            ("/usr/share/fonts/noto-cjk/NotoSerifCJK-Bold.ttc", 2),
            ("/System/Library/Fonts/Supplemental/Songti.ttc", 1),
        ],
        "regular": [
            ("/usr/share/fonts/opentype/noto/NotoSerifCJKsc-Regular.otf", 0),
            ("/usr/share/fonts/noto/NotoSerifCJKsc-Regular.otf", 0),
            ("/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc", 2),
            ("/usr/share/fonts/noto-cjk/NotoSerifCJK-Regular.ttc", 2),
            ("/System/Library/Fonts/Supplemental/Songti.ttc", 6),
        ],
    },
    "wqy-zenhei": {
        "bold": [
            ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0),
            ("/usr/share/fonts/wenquanyi/wqy-zenhei/wqy-zenhei.ttc", 0),
        ],
        "regular": [
            ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0),
            ("/usr/share/fonts/wenquanyi/wqy-zenhei/wqy-zenhei.ttc", 0),
        ],
    },
    "wqy-microhei": {
        "bold": [
            ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", 0),
            ("/usr/share/fonts/wenquanyi/wqy-microhei/wqy-microhei.ttc", 0),
        ],
        "regular": [
            ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", 0),
            ("/usr/share/fonts/wenquanyi/wqy-microhei/wqy-microhei.ttc", 0),
        ],
    },
    "pingfang": {
        "bold": [
            ("/System/Library/Fonts/PingFang.ttc", 0),
            ("/System/Library/Fonts/Hiragino Sans GB.ttc", 2),
            ("/System/Library/Fonts/STHeiti Medium.ttc", 1),
        ],
        "regular": [
            ("/System/Library/Fonts/PingFang.ttc", 0),
            ("/System/Library/Fonts/Hiragino Sans GB.ttc", 0),
            ("/System/Library/Fonts/STHeiti Light.ttc", 0),
        ],
    },
    # Diagnostic preset for reproducing the previous Linux default behavior.
    "noto-jp": {
        "bold": [
            ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 0),
            ("/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc", 0),
            ("/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc", 0),
        ],
        "regular": [
            ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 0),
            ("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc", 0),
            ("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", 0),
        ],
    },
}

FONT_SPEC_CACHE: dict[bool, FontSpec] = {}


def font_preset() -> str:
    return os.environ.get("BBG_OVERLAY_FONT_PRESET", "noto-sc").strip().lower() or "noto-sc"


def custom_font_specs(bold: bool) -> list[FontSpec]:
    role = "BOLD" if bold else "REGULAR"
    path = os.environ.get(f"BBG_OVERLAY_FONT_{role}") or os.environ.get("BBG_OVERLAY_FONT")
    if not path:
        return []
    index = int(os.environ.get(f"BBG_OVERLAY_FONT_{role}_INDEX") or os.environ.get("BBG_OVERLAY_FONT_INDEX") or "0")
    return [(path, index)]


def preset_font_specs(bold: bool) -> list[FontSpec]:
    preset = font_preset()
    if preset not in FONT_PRESETS:
        raise SystemExit(f"Unknown BBG_OVERLAY_FONT_PRESET={preset!r}. Available: {', '.join(sorted(FONT_PRESETS))}")
    role = "bold" if bold else "regular"
    return custom_font_specs(bold) or FONT_PRESETS[preset][role]


def find_font(specs: List[FontSpec], bold: bool) -> FontSpec:
    for path, index in specs:
        if os.path.exists(path):
            return path, index
    # Last resort: try fc-match
    import subprocess
    try:
        family = "Noto Sans CJK SC:style=Bold" if bold else "Noto Sans CJK SC:style=Regular"
        result = subprocess.run(
            ["fc-match", "--format=%{file}", family],
            capture_output=True, text=True, check=True,
        )
        if result.stdout and os.path.exists(result.stdout):
            index = 2 if Path(result.stdout).name.startswith(("NotoSansCJK", "NotoSerifCJK")) and result.stdout.endswith(".ttc") else 0
            return result.stdout, index
    except (subprocess.CalledProcessError, FileNotFoundError):
        pass
    raise SystemExit(
        "No CJK font found. Install with: sudo apt-get install fonts-noto-cjk fonts-wqy-zenhei fonts-wqy-microhei"
    )


def get_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    if bold not in FONT_SPEC_CACHE:
        FONT_SPEC_CACHE[bold] = find_font(preset_font_specs(bold), bold)
        role = "bold" if bold else "regular"
        font_path, index = FONT_SPEC_CACHE[bold]
        print(f"Overlay font preset={font_preset()} role={role} path={font_path} index={index}", file=sys.stderr)
    font_path, index = FONT_SPEC_CACHE[bold]
    return ImageFont.truetype(font_path, size, index=index)


IndexedChar = Tuple[str, int]


def text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont) -> float:
    return float(draw.textlength(text, font=font))


def line_text(line: Sequence[IndexedChar]) -> str:
    return "".join(char for char, _ in line)


def line_width(draw: ImageDraw.ImageDraw, line: Sequence[IndexedChar], font: ImageFont.FreeTypeFont) -> float:
    return text_width(draw, line_text(line), font)


def trim_line(line: Sequence[IndexedChar]) -> list[IndexedChar]:
    result = list(line)
    while result and result[0][0].isspace():
        result.pop(0)
    while result and result[-1][0].isspace():
        result.pop()
    return result


def strip_leading_spaces(line: Sequence[IndexedChar]) -> list[IndexedChar]:
    result = list(line)
    while result and result[0][0].isspace():
        result.pop(0)
    return result


def tokenize_for_wrap(text: str) -> list[list[IndexedChar]]:
    """Split text into wrap units.

    English text wraps by word; CJK text wraps by character, matching
    AppKit's word-wrapping behavior closely enough for the vertical clips.
    """
    tokens: list[list[IndexedChar]] = []
    i = 0
    while i < len(text):
        char = text[i]
        if char.isspace():
            j = i + 1
            while j < len(text) and text[j].isspace():
                j += 1
            tokens.append([(text[k], k) for k in range(i, j)])
            i = j
        elif ord(char) < 128:
            j = i + 1
            while j < len(text) and ord(text[j]) < 128 and not text[j].isspace():
                j += 1
            tokens.append([(text[k], k) for k in range(i, j)])
            i = j
        elif tokens and char in "，。！？；：、）》」』】”’％":
            tokens[-1].append((char, i))
            i += 1
        else:
            tokens.append([(char, i)])
            i += 1
    return tokens


def append_wrapped_token(
    lines: list[list[IndexedChar]],
    line: list[IndexedChar],
    token: list[IndexedChar],
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont,
    max_width: int,
) -> list[IndexedChar]:
    candidate = line + token
    if line_width(draw, candidate, font) <= max_width:
        return candidate

    trimmed = trim_line(line)
    if trimmed:
        lines.append(trimmed)

    next_line = strip_leading_spaces(token)
    if not next_line:
        return []

    # Rare fallback for a long English token or URL-like string.
    while next_line and line_width(draw, next_line, font) > max_width:
        current: list[IndexedChar] = []
        remaining = next_line
        for idx, item in enumerate(next_line):
            probe = current + [item]
            if current and line_width(draw, probe, font) > max_width:
                lines.append(trim_line(current))
                remaining = next_line[idx:]
                break
            current = probe
        else:
            remaining = []
            if current:
                lines.append(trim_line(current))
        next_line = remaining

    return next_line


def wrap_text(
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
    draw: ImageDraw.ImageDraw,
) -> list[list[IndexedChar]]:
    lines: list[list[IndexedChar]] = []
    line: list[IndexedChar] = []
    for token in tokenize_for_wrap(text):
        line = append_wrapped_token(lines, line, token, draw, font, max_width)
    trimmed = trim_line(line)
    if trimmed:
        lines.append(trimmed)
    return lines


def measured_line_height(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
) -> int:
    bbox = draw.textbbox((0, 0), text or "国", font=font, anchor="lt")
    return max(1, int(bbox[3] - bbox[1]))


def measured_block_height(
    draw: ImageDraw.ImageDraw,
    lines: Sequence[Sequence[IndexedChar]],
    font: ImageFont.FreeTypeFont,
    line_spacing: int,
) -> int:
    if not lines:
        return 0
    heights = [measured_line_height(draw, line_text(line), font) for line in lines]
    return sum(heights) + line_spacing * (len(lines) - 1)


def clamp_lines_to_max(
    draw: ImageDraw.ImageDraw,
    lines: Sequence[Sequence[IndexedChar]],
    font: ImageFont.FreeTypeFont,
    max_width: int,
    max_lines: Optional[int],
) -> list[list[IndexedChar]]:
    if max_lines is None or len(lines) <= max_lines:
        return [list(line) for line in lines]
    if max_lines <= 0:
        return []

    clamped = [list(line) for line in lines[:max_lines]]
    ellipsis = [(".", -1), (".", -1), (".", -1)]
    last = trim_line(clamped[-1])
    while last and line_width(draw, last + ellipsis, font) > max_width:
        last.pop()
    clamped[-1] = last + ellipsis if last else ellipsis
    return clamped


def fitting_layout(
    text: str,
    max_width: int,
    max_height: int,
    max_size: int,
    min_size: int,
    bold: bool,
    line_spacing: int,
    max_lines: Optional[int] = None,
) -> tuple[ImageFont.FreeTypeFont, list[list[IndexedChar]]]:
    tmp = Image.new("RGBA", (1, 1))
    draw = ImageDraw.Draw(tmp)
    floor_size = min_size if max_lines is None else min(min_size, 28)
    for size in range(max_size, floor_size - 1, -2):
        font = get_font(size, bold)
        lines = wrap_text(text, font, max_width, draw)
        height = measured_block_height(draw, lines, font, line_spacing)
        if height <= max_height and (max_lines is None or len(lines) <= max_lines):
            return font, lines
    return font, clamp_lines_to_max(draw, lines, font, max_width, max_lines)


def highlighted_ranges(text: str, highlights: Optional[List[str]]) -> list[Tuple[int, int]]:
    ranges: list[Tuple[int, int]] = []
    if not highlights:
        return ranges
    lowered = text.casefold()
    for raw_phrase in highlights:
        phrase = raw_phrase.strip()
        if not phrase:
            continue
        needle = phrase.casefold()
        start = 0
        while True:
            idx = lowered.find(needle, start)
            if idx == -1:
                break
            ranges.append((idx, idx + len(phrase)))
            start = idx + len(phrase)
    return ranges


def is_highlighted(index: int, ranges: Sequence[Tuple[int, int]]) -> bool:
    return any(start <= index < end for start, end in ranges)


def draw_line_segments(
    draw: ImageDraw.ImageDraw,
    line: Sequence[IndexedChar],
    x: float,
    y: float,
    font: ImageFont.FreeTypeFont,
    base_color: Tuple[int, int, int, int],
    ranges: Sequence[Tuple[int, int]],
    highlight_color: Tuple[int, int, int, int],
) -> None:
    baseline = y - draw.textbbox((0, 0), line_text(line), font=font, anchor="ls")[1]
    segment: list[str] = []
    segment_color: Tuple[int, int, int, int] | None = None
    cursor = x

    def flush() -> None:
        nonlocal segment, segment_color, cursor
        if not segment or segment_color is None:
            return
        text = "".join(segment)
        draw.text((cursor, baseline), text, font=font, fill=segment_color, anchor="ls")
        cursor += text_width(draw, text, font)
        segment = []

    for char, original_index in line:
        color = highlight_color if is_highlighted(original_index, ranges) else base_color
        if segment_color is not None and color != segment_color:
            flush()
        segment_color = color
        segment.append(char)
    flush()


def draw_wrapped_text_with_highlights(
    img: Image.Image,
    text: str,
    x: int,
    y: int,
    max_width: int,
    max_height: int,
    max_font: int,
    min_font: int,
    color: Tuple[int, int, int, int] = WHITE,
    highlights: Optional[List[str]] = None,
    bold: bool = True,
    line_spacing: int = 4,
    max_lines: Optional[int] = None,
    valign: str = "top",
    centered: bool = False,
    highlight_color: Tuple[int, int, int, int] = YELLOW,
) -> int:
    """Draw a left-aligned block and return the bottom of its visible text."""
    if not text.strip():
        return y

    font, lines = fitting_layout(
        text=text,
        max_width=max_width,
        max_height=max_height,
        max_size=max_font,
        min_size=min_font,
        bold=bold,
        line_spacing=line_spacing,
        max_lines=max_lines,
    )
    draw = ImageDraw.Draw(img)
    ranges = highlighted_ranges(text, highlights)
    height = measured_block_height(draw, lines, font, line_spacing)
    free = max(0, max_height - height)
    offset = {"top": 0, "center": free // 2, "bottom": free}[valign]
    current_y = y + offset
    for line in lines:
        line_x = x + (max_width - line_width(draw, line, font)) / 2 if centered else x
        draw_line_segments(draw, line, line_x, current_y, font, color, ranges, highlight_color)
        current_y += measured_line_height(draw, line_text(line), font) + line_spacing
    return current_y - line_spacing


# Source badges belong in the footer. Keep quotations, actual news subjects
# and names such as 迈克尔·彭博 intact in the visible copy.
PROGRAM_NAME = (
    r"(?:彭博(?:社|财经|电视台?|智库)?(?:周末访谈|周末节目|周末秀|周末|中国秀|精选|访谈|独家|报道)?"
    r"|Bloomberg(?:\s+(?:This Weekend|The China Show|China Show|Weekend|Top Videos?|Top|TV|Television"
    r"|Intelligence|News|Interview|Exclusive|L\.?P\.?))?"
    r"|KC\s*桌面|观察重点|(?:The )?China Show|CNN(?:\s+(?:Business|News))?|ARK\s*Invest(?:\s+In The Know)?|In The Know)"
)
CREDIT_LABEL = r"(?:(?:(?:原片|节目|视频)?来源|参考资料)\s*[:：]\s*)?"
BRACKETED_CREDIT = r"[【\[]\s*" + PROGRAM_NAME + r"\s*[】\]]"
CREDIT_PREFIX = re.compile(
    r"^\s*" + CREDIT_LABEL + r"(?:" + BRACKETED_CREDIT + r"\s*[·•|｜／/：:—–-]?|"
    + PROGRAM_NAME + r"(?:\s*[|｜／/：:—–-]|\s*[·•]|$))\s*", re.IGNORECASE,
)
CREDIT_SUFFIX = re.compile(
    r"(?:\s*[|｜／/—–]?\s*" + BRACKETED_CREDIT
    + r"|(?:\s*[|｜／/—–]\s*|\s+[·•]\s+(?!(?:彭博|Bloomberg)\s*$))"
    + CREDIT_LABEL + PROGRAM_NAME + r")\s*$", re.IGNORECASE,
)
# Some plans attach the outlet directly to a guest's name, e.g. 彭博智库Tim.
BYLINE_SOURCE = re.compile(
    r"^(?:彭博(?:社|智库|电视台?)?\s*(?=(?:首席)?(?:记者|分析师|主持人|主播|编辑|策略师))"
    r"|彭博智库\s*(?=[A-Za-z])"
    r"|Bloomberg(?:\s+(?:Intelligence|TV|News))?\s+(?=(?:analyst|reporter|anchor|host)\b))", re.I,
)


def strip_program_credit(text: str) -> str:
    """Strip program labels from display copy without rewriting source metadata."""
    value = text.strip()
    # Archived speaker lines can stack a show label and a source badge.
    while (inner := CREDIT_SUFFIX.sub("", CREDIT_PREFIX.sub("", value)).strip()) != value:
        value = inner
    value = BYLINE_SOURCE.sub("", value).strip()
    # Preserve the reporting qualifier when moving publisher attribution
    # to the footer. Never run these edits on the bilingual transcript.
    value = re.sub(r"((?:^|[。！？，；])(?:据|根据)?)彭博(?:社)?(?=调查|报道|数据|统计|报告)", r"\1", value)
    value = re.sub(r"(^|[。！？，；])彭博智库(?=预计|认为|指出|特别关注|预测|分析|估计|称)", r"\1研究团队", value)
    return value


def cover_titles(title: str, lines: list[str], speaker: str = "") -> tuple[str, str]:
    # The first planned line can combine the show and the actual guest. Keep
    # the remaining identity even when the headline itself contains no name.
    byline = strip_program_credit(lines[0]) if len(lines) > 1 else ""
    headline = strip_program_credit(title)
    guest = strip_program_credit(speaker)
    if byline and headline.startswith(byline):
        tail = headline[len(byline):]
        # Archived plans also put an editorial hook before a colon. An
        # identified guest should keep the byline in that case.
        if guest.casefold().startswith(byline.casefold() + " ") and tail.startswith(("：", ":")):
            byline = guest
            headline = tail.lstrip(" ：:")
        elif guest and guest.casefold() not in byline.casefold():
            byline = ""
        elif tail[:1] in ("：", ":", "｜", "|", " ", "—"):
            headline = tail.lstrip(" ：:｜|—")
        elif tail:
            # A topical first line is already part of the complete headline.
            byline = ""
    if not headline or headline == byline:
        headline = " ".join(filter(None, (strip_program_credit(line) for line in lines[1:]))) or byline
    if headline == byline:
        byline = ""
    if speaker and not guest:
        # A publisher placeholder in a short news item does not identify a guest.
        byline = ""
    byline = byline or guest
    byline = re.sub(r"(?<=[\u3400-\u9fff])\s*·\s*(?=[\u3400-\u9fff])", "·", byline)
    return byline, headline or (strip_program_credit(lines[0]) if lines else "")


def cover_highlights(title: str, proposed: list[str]) -> list[str]:
    """Keep the headline predominantly white, with one or two verbatim accents."""
    from jieba.analyse import extract_tags
    from kc_highlights import noun_phrases

    limit = max(4, min(9, round(len(title) * 0.30)))
    selected = []
    for phrase in [*proposed, title]:
        if not isinstance(phrase, str) or not phrase or phrase not in title:
            continue
        terms = [phrase] if 2 <= len(phrase) <= 5 and not re.search(r"[，。：；！？,.?!]", phrase) else []
        nouns = noun_phrases(phrase)
        if phrase == title:
            terms.extend(nouns)
        terms += re.findall(r"\d+(?:[.–-]\d+)?(?:%|％|亿美元|亿元|万人|年)", phrase)
        terms += re.findall(r"(?:没|未|不等于)[^，。！？；、：\s]{2,4}$", phrase)
        terms += nouns
        terms += extract_tags(phrase, topK=5, allowPOS=("v", "a", "i"))
        for term in terms:
            if (not 2 <= len(term) <= 6 or term not in title or term.isdigit()
                    or any(term in old or old in term for old in selected)):
                continue
            colored = sum(len(word) * title.count(word) for word in (*selected, term))
            if colored <= limit:
                selected.append(term)
                break
        if len(selected) == 2:
            break
    return selected


def headline_layout(draw, title, highlights, column, room, gap):
    """Fit one to three balanced lines, keeping names, figures and clauses together."""
    from itertools import combinations
    from jieba import tokenize

    chars = [(ch, i) for i, ch in enumerate(title)]
    boundaries = {end for word, _, end in tokenize(title) if word not in {"不", "仅", "没", "与", "或", "和"}}
    for number in re.finditer(r"\d+(?:\.\d+)?(?:[%％]|万亿|亿元|万人|年|月|日|亿|万)", title):
        boundaries.difference_update(range(number.start() + 1, number.end()))
    breaks = [token[0][1] for token in tokenize_for_wrap(title)[1:]
              if token[0][1] in boundaries and title[token[0][1] - 1] not in "“‘（《"]
    ranges = highlighted_ranges(title, highlights)
    reference = get_font(100)
    widths = [0.0]
    for char in title:
        widths.append(widths[-1] + text_width(draw, char, reference))

    def penalty(cuts):
        points = (0, *cuts, len(title))
        lengths = [widths[b] - widths[a] for a, b in zip(points, points[1:])]
        split_terms = sum(any(a < cut < b for a, b in ranges) for cut in cuts)
        awkward = sum(title[cut - 1] not in "，、：。？；！,:;!?" for cut in cuts)
        return max(lengths) + 0.25 * (max(lengths) - min(lengths)) + 85 * split_terms + 110 * awkward

    choices = []
    for count in (1, 2, 3):
        cuts = min(combinations(breaks, count - 1), key=penalty, default=None)
        if cuts is None:
            continue
        points = (0, *cuts, len(title))
        lines = [trim_line(chars[a:b]) for a, b in zip(points, points[1:])]
        if not all(lines):
            continue
        # Measure actual ink at the chosen size. A small horizontal adjustment
        # keeps a complete phrase on one line without sacrificing headline height.
        longest = max(line_width(draw, line, reference) for line in lines)
        block = measured_block_height(draw, lines, reference, 0)
        size = min(138, int(100 * column / (0.90 * longest)) + 2,
                   int(100 * (room - gap * (count - 1)) / block) + 3)
        while size >= 12:
            face = get_font(size)
            height = measured_block_height(draw, lines, face, gap)
            scale = min(1.0, column / max(line_width(draw, line, face) for line in lines))
            if height <= room and scale >= 0.90:
                clause_breaks = sum(title[cut - 1] in "，：。？；！,:;!?" for cut in cuts)
                score = size * scale ** 0.5 - 5 * (count - 1) + 3 * clause_breaks
                choices.append((score, face, lines, height, scale))
                break
            size -= 1
    if choices:
        return max(choices, key=lambda choice: choice[0])[1:]
    face, lines = fitting_layout(title, column, room, 36, 8, True, gap)
    return face, lines, measured_block_height(draw, lines, face, gap), 1.0


def draw_cover_title(img: Image.Image, title: str, byline: str, highlights: list[str]) -> None:
    """Center the headline and guest beneath the phone's camera cutout."""
    if not title.strip():
        return
    column = img.width - 72
    draw = ImageDraw.Draw(img)
    by_font, by_lines = fitting_layout(byline, column, 54, 29, 15, False, 2, max_lines=2)
    by_height = measured_block_height(draw, by_lines, by_font, 2)
    guest_gap = 6 if by_lines else 0
    title_room = MAIN_Y - TITLE_SAFE_TOP - 8 - guest_gap - by_height
    line_gap = 4
    accents = cover_highlights(title, highlights)
    font, lines, height, horizontal_scale = headline_layout(draw, title, accents, column, title_room, line_gap)

    canvas = img
    if horizontal_scale < 1:
        canvas = Image.new("RGBA", (round(img.width / horizontal_scale), MAIN_Y))
    title_draw = ImageDraw.Draw(canvas)
    def centered_x(line, face, width):
        # Include side bearings and the unused half of full-width punctuation.
        # Centering glyph advances alone makes a question line lean left.
        mask, (offset, _) = face.getmask2(line_text(line), mode="L")
        bounds = mask.getbbox()
        if bounds is None:
            return width / 2
        return (width - bounds[0] - bounds[2]) / 2 - offset

    accents = highlighted_ranges(title, accents)
    y = TITLE_SAFE_TOP + (title_room - height) // 2
    for line in lines:
        draw_line_segments(title_draw, line, centered_x(line, font, canvas.width), y, font, WHITE, accents, YELLOW)
        y += measured_line_height(draw, line_text(line), font) + line_gap
    if canvas is not img:
        img.alpha_composite(canvas.resize((img.width, MAIN_Y), Image.Resampling.LANCZOS))
    y += guest_gap - line_gap
    for line in by_lines:
        draw_line_segments(draw, line, centered_x(line, by_font, img.width), y, by_font, SOFT_WHITE, [], SOFT_WHITE)
        y += measured_line_height(draw, line_text(line), by_font) + 2


def render_static_overlay(job: dict) -> Image.Image:
    width, height = job["width"], job["height"]
    img = Image.new("RGBA", (width, height), BLACK)
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, MAIN_Y, width, CAPTION_Y - 1), fill=(0, 0, 0, 0))
    x = 60
    byline, title = cover_titles(job.get("title", ""), job.get("titleLines") or [], job.get("speaker") or "")
    title = re.sub(r"([？！?!])[:：]", r"\1", title)
    draw_cover_title(img, title, byline, job.get("titleHighlights") or [])
    draw_wrapped_text_with_highlights(
        img, job.get("cta") or "关注「KC桌面」，追踪国际热点", x, FOOTER_Y + 1,
        width - 2 * x, 54, 50, 30, color=SOFT_WHITE, max_lines=1, valign="center", centered=True,
    )
    disclaimer = job.get("disclaimer") or DEFAULT_DISCLAIMER
    credit = job.get("sourceCredit")
    opening = job.get("openingCredit") or ""
    if credit and credit not in disclaimer and reference_credit(credit) != opening:
        disclaimer += f"原片来源：{credit}。"
    references = [domain for domain in job.get("referenceDomains", []) if domain and domain not in disclaimer]
    if opening:
        # Start the grey block with the complete credit so it cannot wrap across lines.
        attribution = "、".join([opening, *dict.fromkeys(references)])
        if opening in disclaimer:
            disclaimer = disclaimer.replace(opening, attribution, 1)
        else:
            disclaimer = attribution + "。" + disclaimer
    elif references:
        disclaimer += "参考资料：" + "、".join(references) + "。"
    if not re.search(r"AI\s*(?:辅助)?生成", disclaimer, re.IGNORECASE):
        disclaimer += "部分内容及画面由AI辅助生成。"
    draw_wrapped_text_with_highlights(
        img, disclaimer, 50, FOOTER_Y + 63, width - 100,
        height - FOOTER_Y - 67, 15, 7, color=MUTED, bold=False, line_spacing=1,
    )
    return img


def render_comment_overlay(job: dict) -> Image.Image:
    width = job["width"]
    # Archived batches may still request a full-height comment with a following footer.
    # The static layer now owns all pixels below the comment band, even between cards.
    height = min(job["height"], round((FOOTER_Y - COMMENT_Y) * width / 1080))
    img = Image.new("RGBA", (width, height), BLACK)
    body = re.sub(r"^KC\s*(?:评论|点评)\s*[:：]\s*", "", job.get("comment", "").strip())
    body = strip_program_credit(body)
    if not body:
        return img
    if placeholder_comment(body):
        raise ValueError("KC commentary contains a signal placeholder; repair this window from its transcript")

    # Join archived hard breaks into the paragraph. Preserve the word boundary
    # when an English name or phrase was split across two source lines.
    body = re.sub(r"(?<=[A-Za-z0-9])\s*[\r\n]+\s*(?=[A-Za-z0-9])", " ", body)
    body = re.sub(r"\s*[\r\n]+\s*", "", body)
    draw = ImageDraw.Draw(img)
    scale = width / 1080
    x = round(62 * scale)
    column = width - 2 * x
    if height < 250 * scale:
        # Older render jobs allowed only a narrow strip for commentary.
        body = "KC评论：" + body
        top, bottom, size = round(10 * scale), height - round(10 * scale), round(30 * scale)
    else:
        draw.line((x, round(8 * scale), width - x, round(8 * scale)),
                  fill=(95, 95, 95, 255), width=max(1, round(2 * scale)))
        draw.text((x, round(17 * scale)), "KC 评论", fill=YELLOW,
                  font=get_font(max(1, round(30 * scale)), bold=False), anchor="lt")
        top, bottom, size = round(COMMENT_BODY_TOP * scale), height - round(18 * scale), round(36 * scale)

    # A short card keeps the same type as a full card. Historical overlength
    # copy shrinks as a whole, retaining every line and its emphasis.
    available_height = max(1, bottom - top)
    while True:
        font = get_font(max(1, size), bold=False)
        lines = wrap_text(body, font, column, draw)
        if not lines:
            return img
        boxes = [draw.textbbox((0, 0), line_text(line), font=font, anchor="ls") for line in lines]
        ascent = -min(box[1] for box in boxes)
        ink_height = ascent + max(box[3] for box in boxes)
        pitch = ink_height + round(size * 0.29)
        block_height = (len(lines) - 1) * pitch + ink_height
        if block_height <= available_height or size <= 1:
            break
        size = max(1, min(size - 1, int(size * (available_height / block_height) ** 0.5)))

    baseline = top + ascent
    ranges = highlighted_ranges(body, job.get("commentHighlights"))
    for line, box in zip(lines, boxes):
        draw_line_segments(draw, line, x, baseline + box[1], font, WHITE, ranges, YELLOW)
        baseline += pitch

    return img


def caption_layout(job, size):
    """Share the available height according to actual ink in each language."""
    draw = ImageDraw.Draw(Image.new("L", (1, 1)))
    blocks = []
    for key, points, color in (("zh", size, WHITE), ("en", round(size * 0.76), SOFT_WHITE)):
        text = job.get(key, "").strip()
        if not text:
            continue
        font = get_font(max(1, points), bold=True)
        lines = wrap_text(text, font, job["width"] - 124, draw)
        highlights = job.get(key + "Highlights")
        ranges = highlighted_ranges(text, highlights)
        if len(lines) == 2:
            # Prefer a balanced clause break over stranding the last few characters.
            cut = caption_break(text, highlights, key == "zh")
            if cut:
                chars = [(ch, i) for i, ch in enumerate(text)]
                pair = [trim_line(chars[:cut]), trim_line(chars[cut:])]
                if all(line_width(draw, line, font) <= job["width"] - 124 for line in pair):
                    lines = pair
        gap = max(1, round(points * 0.14))
        blocks.append((font, lines, ranges, color, gap))
    height = sum(measured_block_height(draw, lines, font, gap)
                 for font, lines, _, _, gap in blocks) + 14 * max(0, len(blocks) - 1)
    return blocks, height


def caption_break(text, highlights, chinese, target=0.5):
    """Prefer a clause near the middle. Keep words, numbers and highlights together."""
    if not text:
        return 0
    if chinese:
        from jieba import tokenize
        cuts = [end for _, _, end in tokenize(text)]
    else:
        cuts = [m.start() for m in re.finditer(r"\s+", text)]
    protected = highlighted_ranges(text, highlights)
    protected.extend(m.span() for m in re.finditer(r"[A-Za-z0-9]+(?:[.,:/-][A-Za-z0-9]+)*[%％]?", text))
    candidates = [i for i in cuts if 0.28 <= i / len(text) <= 0.72
                  and text[i:].lstrip() and text[i:].lstrip()[0] not in "，。！？；：、）》」』】”’％,.;:!?"
                  and text[:i].rstrip() and text[:i].rstrip()[-1] not in "（《「『“‘"
                  and not any(a < i < b for a, b in protected)]
    def score(i):
        last = text[:i].rstrip()[-1]
        bonus = 0.16 if last in "。！？.!?" else 0.11 if last in "，；：,;:" else 0
        return abs(i / len(text) - target) - bonus
    return min(candidates, key=score, default=0)


def caption_pages(job, start, end):
    """Keep the original cue clock. Page dense pairs only when both have a readable break."""
    minimum = 1.7
    if end - start >= 2 * minimum and caption_layout(job, 44)[1] > job["height"] - 20:
        english = job.get("en", "")
        cut = caption_break(english, job.get("enHighlights"), False)
        fraction = cut / len(english) if cut else 0.5
        cuts = {"en": cut, "zh": caption_break(job.get("zh", ""), job.get("zhHighlights"), True, fraction)}
        if any(cuts.values()) and all(cuts[k] or not job.get(k) for k in cuts):
            spoken = "en" if cuts["en"] else "zh"
            change = start + (end - start) * cuts[spoken] / len(job[spoken])
            change = max(start + minimum, min(end - minimum, change))
            left = {k: job.get(k, "")[:i].strip() for k, i in cuts.items()}
            right = {k: job.get(k, "")[i:].strip() for k, i in cuts.items()}
            yield from caption_pages({**job, **left}, start, change)
            yield from caption_pages({**job, **right}, change, end)
            return
    yield job, start, end


def render_subtitle_overlay(job: dict) -> Image.Image:
    width, height = job["width"], job["height"]
    img = Image.new("RGBA", (width, height), BLACK)
    draw = ImageDraw.Draw(img)
    for size in range(50, 0, -1):
        blocks, used = caption_layout(job, size)
        if used <= height - 20:
            break
    y = (height - used) // 2
    for index, (font, lines, ranges, color, gap) in enumerate(blocks):
        if index:
            y += 14
        for line in lines:
            draw_line_segments(draw, line, 62, y, font, color, ranges, YELLOW)
            y += measured_line_height(draw, line_text(line), font) + gap
        y -= gap
    return img


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: render_overlays_pillow.py <batch.json>")

    batch_path = Path(sys.argv[1])
    data = json.loads(batch_path.read_text(encoding="utf-8"))
    jobs = data.get("jobs", [])

    for job in jobs:
        kind = job.get("kind", "")
        output_path = Path(job["output"])
        output_path.parent.mkdir(parents=True, exist_ok=True)

        if kind == "static":
            img = render_static_overlay(job)
        elif kind == "subtitle":
            img = render_subtitle_overlay(job)
        elif kind == "comment":
            img = render_comment_overlay(job)
        else:
            print(f"Unknown job kind: {kind}", file=sys.stderr)
            continue

        img.save(str(output_path), "PNG")
        print(f"  Wrote: {output_path}", flush=True)


if __name__ == "__main__":
    main()
