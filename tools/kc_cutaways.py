"""Plan editorial cutaways around speech boundaries in the KC interview window."""

from __future__ import annotations

import math
import os
import re
import subprocess
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageOps, ImageStat

from wording_guard import placeholder_comment
from kc_layout import MAIN_H, MAIN_Y, OUT_W
from render_overlays_pillow import draw_wrapped_text_with_highlights, get_font, strip_program_credit

ASSET_DIR = Path(__file__).with_name("assets") / "kc_cutaways"
CINEMA_TERMS = ("影院", "电影院", "票房", "院线", "电影票", "box office", "theatrical", "cinema", "movie theater")
# These images visibly depict American football, including the broadcast booth.
FOOTBALL_SCREENS = {
    "cinema": CINEMA_TERMS,
    "streaming": ("流媒体", "在家观影", "视频订阅", "点开一场 nfl 直播", "streaming service", "streaming platform", "video subscription"),
    "football_booth": ("解说员", "解说席", "体育解说", "broadcast booth", "sports broadcaster", "color commentator"),
}
FILM_CONTEXT = ("电影", "影院", "院线", "观影", "片方", "影迷", "大片", "新片", "这部片", "纪录片",
                "传记片", "续集", "排片", "上映", "试映", "theatrical", "movie", "film", "cinema")
FILM_IMAGES = {
    "box_office": ("售票", "买票", "票钱", "电影票", "这张票", "预售", "一笔票房", "票房分账", "票房收入", "buy a ticket", "ticket sales"),
    "home_catalogue": ("流媒体", "在家看", "在家观影", "上网开播", "视频订阅", "prime", "netflix",
                       "streaming service", "streaming platform", "video on demand"),
    "screen_booking": ("排片", "挑场次", "多少家影院", "加场", "定场次", "which theaters", "how many theaters"),
    "screen_test": ("观众测试", "测试观众", "试映", "test screening", "audience test"),
    "film_development": ("续集", "拍下一部", "剧本开发", "分镜设计", "sequel", "storyboard"),
    "release_window": ("发行窗口", "窗口期", "上映档期", "影院只早一周", "再等好几个月", "窗口同样缩短",
                       "theatrical window", "release window", "release schedule"),
}
AMERICAN_FOOTBALL = re.compile(r"美式橄榄球|美式足球|超级碗|\b(?:nfl|american football|super bowl|gridiron)\b", re.ASCII)
ETF_TERM = re.compile(r"(?<![a-z0-9])etfs?(?![a-z0-9])")
# These are original AI illustrations. Match the discussion at each insert,
# so a clip that changes subject can also change visual subjects.
TOPICS = {
    "chips": ("芯片", "晶圆", "半导体", "chipmaker", "semiconductor", "wafer"),
    "trade": ("港口", "海运", "集装箱", "航运", "关税", "出口货物", "tariff", "shipping", "freight"),
    # Bare “retail” can identify individual investors. The checkout photo
    # needs evidence of shopping, stores or consumer sales.
    "retail": ("零售门店", "零售商店", "零售额", "超市", "购物", "消费者支出", "消费支出",
               "retail store", "supermarket", "grocery", "consumer spending", "retail sales"),
    "energy": ("原油", "油价", "油轮", "炼油", "石油", "crude oil", "oil price", "tanker"),
    "housing": ("住房", "住宅", "楼市", "房租", "房地产", "房贷", "housing", "real estate", "apartment"),
    "rates": ("利率", "降息", "加息", "借贷", "融资成本", "贷款", "interest rate", "rate cut", "borrowing"),
    "datacenter": ("数据中心", "算力", "服务器机柜", "data center", "datacenter", "compute capacity"),
    "grid": ("电网", "输电", "变电站", "电力需求", "power grid", "electricity demand", "transmission line"),
    "factory": ("汽车制造", "生产线", "工业机器人", "汽车工厂", "assembly line", "industrial robot", "auto plant"),
    "markets": ("交易员", "交易台", "资产管理", "基金经理", "基金定投", "指数定投", "定投基金",
                "主权基金", "养老基金", "退休基金", "机构申购", "散户申赎", "机构投资者", "交易所交易基金",
                "零股交易", "定期定额", "一级市场", "二级市场",
                "trading desk", "asset manager", "fund manager", "sovereign fund", "sovereign wealth fund",
                "pension fund", "exchange-traded fund", "institutional investors", "retail investors"),
    "projection": (*CINEMA_TERMS, "放映", "film projector"),
    "rental": ("租到录像带", "录像带出租", "录像带租赁", "录像带店", "租碟", "租赁版", "video rental", "video store", "on rental"),
    "rewind": ("倒带", "录像带倒回", "rewind the tape", "rewind those tapes"),
    "returns": ("归还录像带", "还录像带", "百视达", "return the tape", "blockbuster video"),
}
TAPE_SCENES = {"rental", "returns", "rewind"}


def insert_windows(duration: float, passages=()) -> Iterator[tuple[float, float]]:
    """Preserve the opening line and a closing beat. Snap to nearby subtitle cuts."""
    intervals = sorted((max(0.0, a), min(duration, b)) for a, b, _ in passages if b > max(a, 0))
    boundaries = sorted({time for interval in intervals for time in interval})

    def near_boundary(target, earliest, latest):
        candidates = boundaries[bisect_left(boundaries, earliest):bisect_right(boundaries, latest)]
        return min(candidates, key=lambda t: abs(t - target), default=target)

    start = min(6.0, max(3.4, intervals[0][1])) if intervals and intervals[0][0] <= 2 else 4.5
    lengths = (2.8, 2.6, 3.0)
    index = 0
    while start + 2.6 <= duration - 3.2:
        end = near_boundary(round(start + lengths[index % 3], 3), round(start + 2.6, 3), round(start + 3, 3))
        end = round(min(end, duration - 3.2), 3)
        yield start, end
        start = near_boundary(round(start + 5.5, 3), round(start + 5, 3), round(start + 6, 3))
        index += 1


def photo_panel(path: Path, credit: str = "") -> Image.Image:
    with Image.open(path) as opened:
        panel = ImageOps.fit(ImageOps.exif_transpose(opened).convert("RGB"), (OUT_W, MAIN_H), Image.Resampling.LANCZOS)
    # The shared footer carries the production disclosure. Retain independently
    # supplied photographer credits on licensed third-party material.
    if not credit or re.search(r"(?<![a-z])AI(?:GC)?(?![a-z])|人工智能", credit, re.I):
        return panel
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
    draw.line((60, 48, 109, 48), fill="#ffcb75", width=3)
    heading = "KC 观察" if label == "KC 观察" else "KC 观察 · " + label.removeprefix("KC ")
    draw.text((127, 48), heading, fill="#efca91", anchor="lm", font=get_font(34))
    draw_wrapped_text_with_highlights(panel, text, 60, 86, OUT_W - 120, MAIN_H - 135,
                                      76, 28, color="#f9f5e9", line_spacing=15, valign="center")
    return panel


def comparison_panel(left: str, right: str, relation: str) -> Image.Image:
    panel = Image.new("RGB", (OUT_W, MAIN_H), "#193746")
    draw = ImageDraw.Draw(panel)
    headings = {"对照": "KC 观察 · 观点对照", "传导": "KC 观察 · 传导分析", "观察": "KC 观察 · 变量"}
    draw.text((52, 48), headings[relation], anchor="lm", fill="#f6c77e", font=get_font(34))
    draw.line((52, 82, OUT_W - 52, 82), fill="#71858b", width=1)
    for x, term in ((52, left), (OUT_W // 2 + 55, right)):
        draw_wrapped_text_with_highlights(panel, term, x, 100, OUT_W // 2 - 107, MAIN_H - 144,
                                          70, 24, color="#faf3df", line_spacing=5, valign="center", centered=True)
    center = (OUT_W // 2, (MAIN_H + 46) // 2)
    if relation == "传导":
        x, y = center
        draw.line((x - 26, y, x + 23, y), fill="#f6c77e", width=4)
        draw.line([(x + 11, y - 10), (x + 24, y), (x + 11, y + 10)], fill="#f6c77e", width=4)
    else:
        draw.line((center[0], 77, center[0], MAIN_H - 27), fill="#71858b", width=1)
    return panel


NUMBER = r"[+−-]?[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?"
METRIC = re.compile(
    r"(?:不超过|不低于|超过|突破|至少|接近|约|近)?(?:(?:[0-9]{4}年)?[0-9]{1,2}月[0-9]{1,2}日|"
    + NUMBER + r"(?:[%％]?\s*[-–—~～至到]\s*" + NUMBER + r")?"
    + r"(?:%|％|个百分点|个基点|(?:万亿|亿|兆|万)(?:新台币|美元|港元|元|人|户|股)?|倍|周|个月|天|秒)"
    + r"|[一两三四五六七八九十]{1,3}(?:成|周|个月|天|倍|秒))"
)


def metric_panel(number: str, context: str, label: str) -> Image.Image:
    panel = Image.new("RGB", (OUT_W, MAIN_H), "#e9dfc6")
    draw = ImageDraw.Draw(panel)
    draw.text((50, 48), "KC 观察 · " + label.removeprefix("KC 观察中的"), font=get_font(34), fill="#6f5433", anchor="lm")
    draw.line((50, 82, OUT_W - 50, 82), fill="#ad9974", width=1)
    draw.line((400, 112, 400, MAIN_H - 45), fill="#ad9974", width=1)
    for text, x, width, max_size in ((number, 40, 334, 82), (context, 425, 606, 56)):
        draw_wrapped_text_with_highlights(panel, text, x, 99, width, MAIN_H - 144, max_size, 24,
                                          color="#2b382f", line_spacing=5, valign="center", centered=True,
                                          max_lines=1 if text == number else None)
    return panel


CONDITION = re.compile(r"^(?:若|假如|如果|倘若|一旦|只要|除非|当.+时|只有)")
CONTINUATION = re.compile(r"^(?:则|才|就|说明|意味着|那才|才能|因此|所以|否则|而是|而不是|另一|一边|另一手|要不然|那么|还是|而非|以及|再反过来|再等|更早|这些|这两类)")
JUDGMENT = re.compile(r"决定|交给|要看|得看|值不值|取决于|能否|能留住|更容易|更可能|要的是|可以|变成|变为|成为|转向|改变|要过|未必|难以|不再|不是|并非|无法|不会|才会|需要|比.{1,8}更|比.{1,8}低|比.{1,8}高|要等|还得等|缩短|压到|压缩|影响|冲击|门槛|分流|更看|超过|突破|接近")
SPOKEN_PAIR = re.compile(r"(?:一边|一手)(?:是|通过)?([^，。；、]{2,10})[，、](?:另?一边|另一手)(?:是|通过)?([^，。；！？]{2,10})(?=[，。；！？]|$)")
CHOICE_PAIR = re.compile(r"(?:分清|辨别|判断|区分|究竟)是([^，。；！？]{2,10}?)还是([^，。；！？]{2,10})(?=[，。；！？]|$)")
FORMULA = re.compile(r"(?<![a-zA-Z])([a-zA-Z])\s*(乘以|除以|加上|减去|[×÷+−])\s*([a-zA-Z])\s*"
                     r"(?:等于|=)\s*([a-zA-Z])\s*[，,:：]\s*([^。！？；]{4,26})(?=[。！？；]|$)")
CHECK = re.compile(r"(?:我会|我们会|可以|要|值得)(?:看|核对|对照|比较|检验|观察)")
QUESTION_WORD = re.compile(r"是否|能否|有没有|有多少|占多少|会不会|值不值|要不要|该不该")


def editorial_excerpts(body):
    """Pull complete observations and questions; keep conditions with their conclusions."""
    for quote in re.findall(r'“([^”]{5,24})”', body):
        if re.search(r"值不值|会不会|能不能|有没有|要不要|该不该", quote):
            yield quote.rstrip("？?") + "？", "KC 提问"
    for sentence in re.findall(r"[^。！？；!?;]+[。！？；!?;]?", body):
        sentence = sentence.strip()
        phrase = sentence.rstrip("。；;")
        if (re.search(r"(?:必然|肯定|一定|必定)(?:会|能|导致|决定)", phrase)
                and not re.search(r"不代表|不意味着|并非|未必|不能断定", phrase)):
            continue
        parts = re.split(r"[，：]", phrase)
        if phrase.endswith(("？", "?")) and 6 <= len(phrase) <= 34:
            yield phrase, "KC 提问"
            continue
        for i, part in enumerate(parts):
            following = parts[i + 1] if i + 1 < len(parts) else ""
            if i and part.startswith(("以及", "还有")) and CHECK.search(phrase) and QUESTION_WORD.search(part):
                question = part[2:].strip()
                if 8 <= len(question) <= 30:
                    yield question + "？", "KC 提问"
            explicit_contrast = following.startswith(("与", "和", "跟")) and re.search(r"两种|两回事|不同", following)
            if CONDITION.match(part) or explicit_contrast or following.startswith(("而是", "而不是", "而非", "意味着", "因此")):
                if following and not CONDITION.match(following):
                    claim = part + "，" + following
                    limit = 36
                    if CONDITION.match(part):
                        # A comma may separate two premises before the actual "then" clause.
                        for end in range(i + 1, len(parts)):
                            clause = parts[end].strip()
                            if CONDITION.match(clause):
                                break
                            if re.match(r"^(?:则|那么|那[就更才这“「]|就(?:说明|意味着|会|能|得)|才(?:会|能)|"
                                        r"这(?:就|才)(?:说明|意味着)|因此|所以|意味着|说明)", clause):
                                if end > i + 1:
                                    claim = "，".join(parts[i:end + 1])
                                    limit = 48
                                break
                    if 10 <= len(claim) <= limit:
                        yield claim, "KC 判断"
            elif (not CONTINUATION.match(part) and not (i and CONDITION.match(parts[i - 1]))
                  and 9 <= len(part) <= 30):
                if CHECK.match(part) and re.search(r"比例|人数|占比|认知度|份额|时长|次数|是否|能否|有没有|走向|变化", part):
                    yield part, "KC 验证线索"
                elif JUDGMENT.search(part) or re.search(r"不(?:等于|代表|意味着)|成了.{2,12}(?:指标|依据|门槛|条件)", part):
                    yield part, "KC 观察"


def analysis_panel(card, subtitles, clean_text, index, shown, start, *, full_sentences=True):
    body = strip_program_credit(clean_text(card.get("comment", "")).removeprefix("KC评论："))
    pair = card.get("visual_pair") or {}
    left, right = (strip_program_credit(clean_text(str(pair.get(key, "")))) for key in ("left", "right"))
    relation = pair.get("relation")
    choices = []
    linked = any(left in sentence and right in sentence and re.search(
        r"观察|比较|对照|跟踪|分清|确认|对比|比起|取决于|推动|影响|决定|传导|导致|带动|变成|转向|而非|而是|是否|若", sentence)
        for sentence in re.split(r"[。！？；]", body))
    if (relation in ("传导", "对照", "观察") and left not in right and right not in left
            and all(2 <= len(term) <= 10 for term in (left, right)) and linked):
        choices.append((comparison_panel, (left, right, relation)))

    # A measured value stays alongside the complete clause that supplied it.
    # This also keeps attribution, units and qualifiers visible.
    # Only the editorial graphics use these copies. The original bilingual
    # captions remain verbatim in their own overlay.
    spoken = [strip_program_credit(clean_text(sub.get("zh_filtered") or sub.get("zh", ""))) for sub in subtitles]
    # An equation is useful alongside the speaker's own explanation of its
    # variables. Keep that explanation and any conditional wording intact.
    operators = {"乘以": "×", "除以": "÷", "加上": "+", "减去": "−"}
    for source in spoken:
        for a, op, b, result, context in FORMULA.findall(source):
            if a in context and b in context:
                formula = f"{a} {operators.get(op, op)} {b} = {result}"
                choices.append((metric_panel, (formula, context, "发言中的关系式")))
    metrics = []
    for content, label in [(body, "KC 观察中的数字")] + [(line, "发言中的数字") for line in spoken]:
        for sentence in re.split(r"[。！？；]", content):
            clauses = [part.strip() for part in re.split(r"[，：]", sentence)]
            for i, clause in enumerate(clauses):
                match = METRIC.search(clause)
                if (match and 4 <= len(clause) <= 32 and not CONDITION.match(clause)
                        and not (i and CONDITION.match(clauses[i - 1]))
                        and not CONTINUATION.match(clause) and not clause.endswith(("的人", "的观众", "的时候"))):
                    context = clause
                    if match.start() == 0 and re.match(r"(?:以|之)?[前后起]", clause[match.end():]):
                        if not i or len(clauses[i - 1] + clause) > 31:
                            continue
                        context = clauses[i - 1] + "，" + clause
                    metrics.append((metric_panel, (match.group(), context, label)))
    if index % 2:
        choices[:0] = metrics
    else:
        choices.extend(metrics)

    for content in [*spoken, body]:
        for match_rule in (SPOKEN_PAIR, CHOICE_PAIR):
            for match in match_rule.finditer(content):
                choices.append((comparison_panel, (*match.groups(), "对照")))
    # Rank verbatim editorial observations against the current spoken subject.
    # A pair of isolated caption highlights cannot establish a relationship.
    caption = " ".join(spoken)
    excerpts = list(editorial_excerpts(body))
    # Keep the writer's qualifications and attribution verbatim. A short
    # reviewed fact can stand alone even when it contains no numeric metric.
    for evidence in card.get("evidence") or []:
        if not isinstance(evidence, dict) or not evidence.get("source_id") or not evidence.get("quote"):
            continue
        claim = clean_text(evidence.get("claim") or "").strip().rstrip("。")
        if 8 <= len(claim) <= 36 and re.search(r"(?:^|[。！？；])" + re.escape(claim) + r"(?=$|[，。！？；])", body):
            excerpts.append((claim, "事件背景"))
    excerpts.sort(key=lambda item: (
        sum(item[0][i:i + 2] in caption for i in range(len(item[0]) - 1)),
        item[1] == "KC 提问", -abs(len(item[0]) - 17),
    ), reverse=True)
    choices.extend((excerpt_panel, item) for item in excerpts)
    # Reviewed sentences keep their qualifications and can illustrate subjects
    # outside the photo library. Do not synthesize claims from isolated keywords.
    prose = [(body, "KC 观察")] + [(line, "访谈摘录") for line in spoken]
    for source, label in (prose if full_sentences else []):
        for phrase in re.findall(r"[^。！？!?；;]+[。！？!?]", source):
            phrase = phrase.strip()
            if (12 <= len(phrase) <= 48 and not CONTINUATION.match(phrase)
                    and not placeholder_comment(phrase)
                    and not (CONDITION.match(phrase) and "，" not in phrase)):
                choices.append((excerpt_panel, (phrase, label)))
    # A neutral keyword card names the subjects spoken together in one cue.
    # Only use actual highlights from that same source. Do not imply causation.
    if full_sentences:
        highlighted = [(line, sub.get("zh_highlights") or []) for line, sub in zip(spoken, subtitles)]
        highlighted.append((body, card.get("comment_highlights") or []))
        for source, highlights in highlighted:
            terms = list(dict.fromkeys(strip_program_credit(clean_text(term)) for term in highlights if isinstance(term, str)))
            for sentence in re.split(r"[。！？；!?;]", source):
                local = [term for term in terms if 2 <= len(term) <= 12 and term in sentence]
                if len(local) >= 2:
                    choices.append((excerpt_panel, ("  ·  ".join(local[:2]), "本段关键词")))
    for draw, args in choices:
        content = args[1] if draw is metric_panel else "".join(args[:2]) if draw is comparison_panel else args[0]
        key = re.sub(r"[\W_]+", "", content).casefold()
        if not any(start - time < 60 and (prior in key or key in prior) for prior, time in shown.items()):
            shown[key] = start
            return draw(*args, index) if draw is excerpt_panel else draw(*args)
    return None


def scheduled_cutaways(duration, passages, authored):
    windows = list(insert_windows(duration, passages))
    if not windows:
        return []
    slots = {int(item["slot"]): item for item in authored if "slot" in item}
    # Existing plans can pin exact times. Give those cues room on both sides
    # and leave the remaining slots available for automatic editorial inserts.
    pinned = []
    for item in authored:
        if "slot" in item or "start" not in item:
            continue
        start = float(item["start"])
        end = start + 3
        if start >= windows[0][0] and end <= duration - 3.2:
            pinned.append((start, end, item))
    scheduled = list(pinned)
    for slot, (start, end) in enumerate(windows, 1):
        if all(start >= b + 1.4 or end + 1.4 <= a for a, b, _ in pinned):
            scheduled.append((start, end, slots.get(slot)))
    return sorted(scheduled, key=lambda cue: cue[0])


def render_cutaways(
    clip: dict[str, Any], clip_dir: Path, plan_dir: Path,
    passages: list[tuple[float, float, dict[str, Any]]], clean_text: Callable[[str], str],
) -> list[tuple[Path, float, float, int]]:
    """Return ordinary timed overlays. An explicit image path is relative to the plan."""
    duration = float(clip["end"]) - float(clip["start"])
    scheduled = scheduled_cutaways(duration, passages, clip.get("cutaway_images", []))
    commentary = clip.get("kc_commentary") or {}
    cards = commentary.get("cards", [])
    legacy_comments = {
        str(item.get("subtitle_index", item.get("index"))): item
        for item in clip.get("subtitle_comments", [])
        if isinstance(item, dict) and not placeholder_comment(str(item.get("comment") or ""))
    } if not commentary and not clip.get("kc_editorial_required") else {}
    last_shown = {}
    overlays = []
    seen_graphics = {}
    photos_since_graphic = graphics_count = 0
    for index, (start, end, explicit) in enumerate(scheduled):
        kind = "image"
        if explicit:
            panel = photo_panel(plan_dir / explicit["path"], explicit.get("credit") or "")
            photos_since_graphic += 1
        else:
            # A subtitle can straddle the cut. Put the longest overlap first.
            candidates = sorted(
                ((min(end, b) - max(start, a), sub, a, b) for a, b, sub in passages if a < end and b > start),
                key=lambda item: item[0], reverse=True,
            )
            subtitles = [item[1] for item in candidates]
            primary = subtitles[0] if subtitles else {}
            text = f"{primary.get('zh', '')} {primary.get('en', '')}".casefold()
            midpoint = (start + end) / 2
            card = next((card for card in cards if card["start"] <= midpoint < card["end"]), None)
            if card is None:
                card = next((legacy_comments[str(sub["index"])] for sub in subtitles
                             if "index" in sub and str(sub["index"]) in legacy_comments), {})
            analysis = card.get("comment", "").casefold()
            topics = TOPICS.copy()
            if any(term in text or term in analysis for term in FILM_CONTEXT):
                topics.update(FILM_IMAGES)
            if AMERICAN_FOOTBALL.search(text) or AMERICAN_FOOTBALL.search(analysis):
                for screen, terms in FOOTBALL_SCREENS.items():
                    if any(term in text or term in analysis for term in terms):
                        topics[screen] = terms
            spoken = {topic: sum(term in text for term in terms) for topic, terms in topics.items()}
            context = {topic: sum(term in analysis for term in terms) for topic, terms in topics.items()}
            # Match ETF/ETFs in bilingual captions without matching “Netflix”.
            spoken["markets"] += bool(ETF_TERM.search(text))
            context["markets"] += bool(ETF_TERM.search(analysis))
            available = [name for name in topics if start - last_shown.get(name, -60) >= 60]
            local_matches = {name for name in topics if spoken[name]}
            if local_matches:
                choices = [name for name in available if name in local_matches]
                if not choices and local_matches & TAPE_SCENES:
                    choices = [name for name in available if name in TAPE_SCENES]
            else:
                choices = [name for name in available if context[name]]
            distances = {}
            if len(choices) > 1 and local_matches:
                # One archived subtitle may span two shots and two subjects.
                # Break ties by their order within that same spoken sentence.
                _, _, first, last = candidates[0]
                progress = (midpoint - first) / (last - first)
                lines = [primary.get(language, "").casefold() for language in ("zh", "en")]
                for name in choices:
                    distances[name] = min((
                        abs(progress - (line.index(term) + len(term) / 2) / len(line))
                        for line in lines for term in topics[name] if term in line
                    ), default=1)
            topic = max(choices, key=lambda name: (
                spoken[name], -distances.get(name, 0), context[name], name in FOOTBALL_SCREENS,
            ), default=None)
            panel = None
            # Alternate two photographs and one photograph between graphics.
            # The interview returns between all scheduled windows, including
            # consecutive numeric or editorial graphics.
            if not topic or photos_since_graphic >= (2 if graphics_count % 2 == 0 else 1):
                if local_matches:
                    panel = analysis_panel({}, [primary], clean_text, index, seen_graphics, start, full_sentences=False)
                if panel is None:
                    panel = analysis_panel(card, subtitles, clean_text, index, seen_graphics, start)
            if panel is not None:
                kind = "card"
                photos_since_graphic = 0
                graphics_count += 1
            elif topic:
                panel = photo_panel(ASSET_DIR / f"{topic}.jpg")
                last_shown[topic] = start
                photos_since_graphic += 1
            else:
                continue
        path = clip_dir / f"cutaway_{index + 1:04d}_{kind}.png"
        panel.save(path)
        overlays.append((path, start, end, MAIN_Y))
    return overlays


def verify_cutaways(movie: Path, layers: list[tuple[Path, float, float, int]]) -> list[dict]:
    """Compare the encoded interview window to its planned panel at selected midpoints."""
    entries = [{"start": start, "end": end, "kind": path.stem.split("_")[-1]} for path, start, end, _ in layers]
    if not layers:
        return entries
    size = (135, 96)
    for index in sorted({0, len(layers) // 2, len(layers) - 1}):
        path, start, end, y = layers[index]
        if y != MAIN_Y:
            raise ValueError("Cutaway verification must sample the interview window")
        with Image.open(path) as panel:
            if panel.size != (OUT_W, MAIN_H):
                raise ValueError(f"Cutaway {path.name} does not cover the full interview window")
            expected = panel.convert("RGB").resize(size, Image.Resampling.BOX)
        encoded = subprocess.check_output(
            ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{(start + end) / 2:.3f}", "-i", str(movie),
             "-frames:v", "1", "-vf", f"crop={OUT_W}:{MAIN_H}:0:{MAIN_Y},scale={size[0]}:{size[1]}:flags=area",
             "-threads", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], timeout=45,
        )
        actual = Image.frombytes("RGB", size, encoded)
        diff = ImageChops.difference(actual, expected)
        mean_error = sum(ImageStat.Stat(diff).mean) / 3
        # On flat-colour topic cards the text occupies little of the frame.
        # Measure contrasting details too, so a blank card cannot pass.
        grey = expected.convert("L")
        background = ImageStat.Stat(grey).median[0]
        ink = grey.point(lambda value: 255 if abs(value - background) > 35 else 0)
        if ink.histogram()[-1] >= 30:
            detail_error = sum(ImageStat.Stat(diff, mask=ink).mean) / 3
        else:
            detail_error = mean_error
        if mean_error > 11 or detail_error > 24:
            raise ValueError(f"Encoded cutaway differs at {(start+end)/2:.2f}s ({mean_error:.1f}, detail {detail_error:.1f})")
        entries[index].update(mean_error=round(mean_error, 2), detail_error=round(detail_error, 2))
    if os.getenv("KC_CUTAWAY_PREVIEW") == "1":
        chosen = next((item for item in entries if item["kind"] == "card"), entries[0])
        times = (entries[0]["start"] / 2, (chosen["start"] + chosen["end"]) / 2)
        width, height = 360, 640
        preview = Image.new("RGB", (2 * width + 4, height), "#666666")
        for column, timestamp in enumerate(times):
            pixels = subprocess.check_output(
                ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{timestamp:.3f}", "-i", str(movie),
                 "-frames:v", "1", "-vf", f"scale={width}:{height}:flags=area", "-threads", "1",
                 "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], timeout=45,
            )
            preview.paste(Image.frombytes("RGB", (width, height), pixels), (column * (width + 4), 0))
        preview.save(layers[0][0].parent / "cutaway-preview.jpg", quality=88)
    return entries
