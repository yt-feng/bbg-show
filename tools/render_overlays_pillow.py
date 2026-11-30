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

from kc_layout import CAPTION_Y, COMMENT_Y, FOOTER_Y, MAIN_Y

# Colors
WHITE = (255, 255, 255, 255)
YELLOW = (255, 209, 51, 255)
INK = (16, 30, 40, 255)
PAPER = (248, 244, 233, 255)
WARM_ACCENT = (140, 62, 34, 255)
MUTED = (170, 191, 202, 255)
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
        draw_line_segments(draw, line, x, current_y, font, color, ranges, highlight_color)
        current_y += measured_line_height(draw, line_text(line), font) + line_spacing
    return current_y - line_spacing


def render_static_overlay(job: dict) -> Image.Image:
    width, height = job["width"], job["height"]
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, width, MAIN_Y - 1), fill=INK)
    draw.rectangle((0, CAPTION_Y, width, COMMENT_Y - 1), fill=INK)
    draw.rectangle((0, COMMENT_Y, width, FOOTER_Y - 1), fill=PAPER)
    draw.rectangle((0, FOOTER_Y, width, height), fill=INK)

    title = job.get("title", "").strip()
    lines = [line.strip() for line in (job.get("titleLines") or []) if line.strip()]
    x, column = 60, width - 120
    highlights = job.get("titleHighlights") or []
    if len(lines) > 1:
        draw_wrapped_text_with_highlights(
            img, lines[0], x, 18, column, 34, 32, 22,
            color=(231, 196, 130, 255), max_lines=1, valign="center",
        )
        draw_wrapped_text_with_highlights(
            img, " ".join(lines[1:]), x, 59, column, MAIN_Y - 72, 58, 24,
            highlights=highlights, max_lines=2, valign="center",
        )
    else:
        draw_wrapped_text_with_highlights(
            img, title or "".join(lines), x, 16, column, MAIN_Y - 32, 60, 24,
            highlights=highlights, max_lines=2, valign="center",
        )

    footer_text = (212, 222, 226, 255)
    draw_wrapped_text_with_highlights(
        img, job.get("watermark", "KC桌面"), x, FOOTER_Y + 8, 170, 27, 24, 18,
        color=WHITE, max_lines=1,
    )
    draw_wrapped_text_with_highlights(
        img, job.get("cta", "关注「KC桌面」，追踪国际热点"), x + 170, FOOTER_Y + 10,
        column - 170, 24, 20, 16, color=footer_text, bold=False, max_lines=1,
    )
    source = job.get("sourceCredit", "")
    credit = f"原片来源：{source}。" if source else ""
    disclaimer = job.get("disclaimer", DEFAULT_DISCLAIMER + credit + "部分内容由AI辅助生成。")
    draw_wrapped_text_with_highlights(
        img, disclaimer, x, FOOTER_Y + 38, column,
        height - FOOTER_Y - 42, 12, 8, color=MUTED, bold=False, line_spacing=2,
    )
    return img


def render_comment_overlay(job: dict) -> Image.Image:
    width, height = job["width"], job["height"]
    img = Image.new("RGBA", (width, height), PAPER)
    body = re.sub(r"^KC\s*(?:评论|点评)\s*[:：]\s*", "", job.get("comment", "").strip())
    if not body:
        return img

    # Saved overlay batches can still request the original 112-pixel strip.
    if height < 250:
        draw_wrapped_text_with_highlights(
            img, "KC评论：" + body, 54, 10, width - 108, height - 20, 30, 18,
            color=INK, highlights=job.get("commentHighlights"), highlight_color=WARM_ACCENT,
            valign="center", max_lines=3,
        )
        return img

    x, column = 64, width - 128
    draw = ImageDraw.Draw(img)
    draw.rectangle((x, 58, x + 66, 64), fill=WARM_ACCENT)
    draw_wrapped_text_with_highlights(
        img, "KC 评论", x, 88, column, 55, 43, 36, color=WARM_ACCENT,
    )

    # Lead with the first complete thought, then set the explanation below it.
    # A single-sentence legacy comment remains readable as a standalone lead.
    first_sentence = re.match(r"(.{6,52}?[。！？；])(.{6,})$", body)
    lead, detail = first_sentence.groups() if first_sentence else (body, "")
    highlights = job.get("commentHighlights") or []
    source = str(job.get("sourceLabel") or "").strip()
    body_bottom = height - (115 if source else 56)
    top = 185
    lead_height = 350 if detail else body_bottom - top
    bottom = draw_wrapped_text_with_highlights(
        img, lead, x, top, column, lead_height, 62, 30,
        color=INK, highlights=highlights, highlight_color=WARM_ACCENT, line_spacing=18,
    )
    if detail:
        top = bottom + 38
        draw_wrapped_text_with_highlights(
            img, detail, x, top, column, body_bottom - top, 50, 28, color=INK,
            bold=False, highlights=highlights, highlight_color=WARM_ACCENT, line_spacing=15,
        )
    if source:
        draw.line((x, height - 90, width - x, height - 90), fill=(201, 194, 180, 255), width=2)
        draw_wrapped_text_with_highlights(
            img, "参考资料  " + source, x, height - 67, column, 35, 26, 18,
            color=(89, 84, 73, 255), bold=False, max_lines=1,
        )
    return img


def render_subtitle_overlay(job: dict) -> Image.Image:
    width, height = job["width"], job["height"]
    img = Image.new("RGBA", (width, height), INK)
    x, column = 62, width - 124
    zh, en = job.get("zh", ""), job.get("en", "")
    if zh and en:
        # Anchor around a common separator so short translations stay paired.
        split = height // 2
        draw_wrapped_text_with_highlights(
            img, zh, x, 22, column, split - 46, 46, 22, valign="bottom",
            line_spacing=8, highlights=job.get("zhHighlights"),
        )
        ImageDraw.Draw(img).rectangle((x, split - 2, x + 55, split + 1), fill=MUTED)
        draw_wrapped_text_with_highlights(
            img, en, x, split + 23, column, height - split - 43, 38, 20,
            color=(212, 223, 229, 255), bold=False, line_spacing=7, highlights=job.get("enHighlights"),
        )
    else:
        draw_wrapped_text_with_highlights(
            img, zh or en, x, 26, column, height - 52, 46 if zh else 38, 20,
            highlights=job.get("zhHighlights" if zh else "enHighlights"), valign="center",
        )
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
