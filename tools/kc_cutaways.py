"""Prepare three-second editorial inserts in the interview window of long KC clips."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from kc_layout import MAIN_H, MAIN_Y, OUT_W
from render_overlays_pillow import fitting_layout, get_font, line_text

ASSET_DIR = Path(__file__).with_name("assets") / "kc_cutaways"
CINEMA_TERMS = ("影院", "电影院", "票房", "院线", "电影票", "box office", "theatrical", "cinema", "movie theater")
# The film visible on each of these screens features American football.
FOOTBALL_SCREENS = {
    "cinema": CINEMA_TERMS,
    "streaming": ("流媒体", "在家观影", "视频订阅", "streaming service", "streaming platform", "video subscription"),
}
AMERICAN_FOOTBALL = re.compile(r"美式橄榄球|美式足球|超级碗|\b(?:nfl|american football|super bowl|gridiron)\b", re.ASCII)
# These are original AI illustrations. Match the discussion at each insert,
# so a clip that changes subject can also change visual subjects.
TOPICS = {
    "chips": ("芯片", "晶圆", "半导体", "chipmaker", "semiconductor", "wafer"),
    "trade": ("港口", "海运", "集装箱", "航运", "关税", "出口货物", "tariff", "shipping", "freight"),
    "retail": ("零售", "超市", "购物", "消费者支出", "消费支出", "retail", "grocery", "consumer spending"),
    "energy": ("原油", "油价", "油轮", "炼油", "石油", "crude oil", "oil price", "tanker"),
    "housing": ("住房", "住宅", "楼市", "房租", "房地产", "房贷", "housing", "real estate", "apartment"),
    "rates": ("利率", "降息", "加息", "借贷", "融资成本", "贷款", "interest rate", "rate cut", "borrowing"),
    "projection": (*CINEMA_TERMS, "放映", "film projector"),
}


def insert_windows(duration: float) -> Iterator[tuple[int, int]]:
    for start in range(60, math.floor(duration) - 2, 10):
        yield start, start + 3


def photo_panel(path: Path, credit: str) -> Image.Image:
    with Image.open(path) as opened:
        panel = ImageOps.fit(ImageOps.exif_transpose(opened).convert("RGB"), (OUT_W, MAIN_H), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(panel, "RGBA")
    font = get_font(24, False)
    label_width = math.ceil(draw.textlength(credit, font=font))
    draw.rounded_rectangle((24, MAIN_H - 54, 50 + label_width, MAIN_H - 15), radius=6, fill=(8, 18, 27, 205))
    draw.text((37, MAIN_H - 35), credit, anchor="lm", fill="white", font=font)
    return panel


def excerpt_panel(text: str, label: str, index: int) -> Image.Image:
    # An editorial pull quote when a photo would be off topic. The text comes
    # from this passage, including its original units and qualifications.
    backgrounds = ("#183743", "#383145", "#313c39")
    panel = Image.new("RGB", (OUT_W, MAIN_H), backgrounds[index % len(backgrounds)])
    draw = ImageDraw.Draw(panel)
    for radius in range(95, 345, 26):
        draw.arc((OUT_W - radius, -radius, OUT_W + radius, radius), 90, 180, fill="#56656a", width=2)
    draw.line((60, 69, 111, 69), fill="#ffcb75", width=4)
    draw.text((130, 70), label, fill="#efca91", anchor="lm", font=get_font(26))
    font, lines = fitting_layout(text, OUT_W - 128, MAIN_H - 141, 62, 30, True, 9, max_lines=3)
    block = "\n".join(line_text(line) for line in lines)
    draw.multiline_text((62, MAIN_H // 2 + 16), block, fill="#f9f5e9", font=font, spacing=9, anchor="lm")
    return panel


def comparison_panel(left: str, right: str, relation: str) -> Image.Image:
    panel = Image.new("RGB", (OUT_W, MAIN_H), "#193746")
    draw = ImageDraw.Draw(panel)
    headings = {"对照": "KC 观点对照", "传导": "KC 传导分析", "观察": "KC 观察变量"}
    draw.text((52, 55), headings[relation], anchor="lm", fill="#f6c77e", font=get_font(26))
    draw.line((52, 94, OUT_W - 52, 94), fill="#71858b", width=1)
    for center, term in ((OUT_W // 4, left), (3 * OUT_W // 4, right)):
        font, lines = fitting_layout(term, OUT_W // 2 - 125, MAIN_H - 146, 66, 36, True, 8, max_lines=2)
        draw.multiline_text((center, MAIN_H // 2 + 26), "\n".join(line_text(line) for line in lines),
                            anchor="mm", align="center", spacing=8, font=font, fill="#faf3df")
    center = (OUT_W // 2, MAIN_H // 2 + 26)
    if relation == "传导":
        x, y = center
        draw.line((x - 26, y, x + 23, y), fill="#f6c77e", width=4)
        draw.line([(x + 11, y - 10), (x + 24, y), (x + 11, y + 10)], fill="#f6c77e", width=4)
    else:
        draw.line((center[0], 136, center[0], MAIN_H - 50), fill="#71858b", width=1)
    return panel


def analysis_panel(clip, card, subtitles, clean_text, index):
    body = clean_text(card.get("comment", "") or clip.get("comment", "")).removeprefix("KC评论：")
    pair = card.get("visual_pair") or {}
    left, right = (clean_text(str(pair.get(key, ""))) for key in ("left", "right"))
    relation = pair.get("relation")
    terms_in_body = all(2 <= len(term) <= 10 and term in body for term in (left, right))
    if relation in ("传导", "对照", "观察") and left != right and terms_in_body:
        return comparison_panel(left, right, relation)

    # For previous plans, juxtapose two terms from the passage without
    # inventing a causal relationship. Avoid one term merely repeating the other.
    terms = []
    highlights = list(card.get("comment_highlights", []))
    for subtitle in subtitles:
        highlights.extend(subtitle.get("zh_highlights", []))
    for highlight in highlights:
        term = clean_text(str(highlight))
        if 2 <= len(term) <= 12 and all(term not in prior and prior not in term for prior in terms):
            terms.append(term)
            if len(terms) == 2:
                return comparison_panel(*terms, "观察")

    if body:
        # Keep complete sentences, including qualifications following a comma.
        sentences = [part.strip() for part in re.split(r"(?<=[。！？])", body) if part.strip()]
        if sentences:
            return excerpt_panel(sentences[index % len(sentences)], "KC 观点摘录", index)
    topic = terms[0] if terms else clean_text(clip.get("title", ""))
    return excerpt_panel(topic, "本段话题", index) if topic else None


def render_cutaways(
    clip: dict[str, Any], clip_dir: Path, plan_dir: Path,
    passages: list[tuple[float, float, dict[str, Any]]], clean_text: Callable[[str], str],
) -> list[tuple[Path, float, float, int]]:
    """Return ordinary timed overlays. An explicit image path is relative to the plan."""
    duration = float(clip["end"]) - float(clip["start"])
    supplied = {float(item["start"]): item for item in clip.get("cutaway_images", [])}
    commentary = clip.get("kc_commentary") or {}
    cards = commentary.get("cards", [])
    last_shown = {}
    overlays = []
    for index, (start, end) in enumerate(insert_windows(duration)):
        explicit = supplied.get(start)
        if explicit:
            panel = photo_panel(plan_dir / explicit["path"], explicit.get("credit") or "编辑配图")
        else:
            # A subtitle can straddle the cut. Put the longest overlap first.
            candidates = sorted(
                ((min(end, b) - max(start, a), sub) for a, b, sub in passages if a < end and b > start),
                key=lambda item: item[0], reverse=True,
            )
            subtitles = [sub for _, sub in candidates]
            text = " ".join(f"{sub.get('zh', '')} {sub.get('en', '')}" for sub in subtitles).casefold()
            card = next((card for card in cards if card["start"] <= start + 1.5 < card["end"]), {})
            analysis = card.get("comment", "").casefold()
            title = clip.get("title", "").casefold()
            topics = TOPICS.copy()
            if AMERICAN_FOOTBALL.search(text) or AMERICAN_FOOTBALL.search(analysis):
                for screen, terms in FOOTBALL_SCREENS.items():
                    if any(term in text or term in analysis for term in terms):
                        topics[screen] = terms
            # Prefer local speech, then contemporaneous KC analysis and the clip title.
            scores = {
                topic: sum(4 * (term in text) + 2 * (term in analysis) + (term in title) for term in terms)
                for topic, terms in topics.items() if start - last_shown.get(topic, -60) >= 60
            }
            topic = max(scores, key=lambda name: (scores[name], name in FOOTBALL_SCREENS), default=None)
            if topic and scores[topic]:
                panel = photo_panel(ASSET_DIR / f"{topic}.jpg", "AI 生成示意图")
                last_shown[topic] = start
            else:
                panel = analysis_panel(clip, card, subtitles, clean_text, index)
                if panel is None:
                    continue
        path = clip_dir / f"cutaway_{start:04d}.png"
        panel.save(path)
        overlays.append((path, start, end, MAIN_Y))
    return overlays
