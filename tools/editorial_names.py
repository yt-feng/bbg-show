"""Apply source-confirmed Chinese publication names, including when title refinement falls back."""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


# ARK spells her name Cathie Wood. Common English ASR variants alone can name other people.
# https://www.ark-invest.com/our-team?show_author=11873
CANONICAL = re.compile(r"(?<![a-z])Cathie\s+Wood(?![a-z])", re.I)
ASR_NAME = r"(?<![a-z])(?:Cathie|Cathy|Kathy|Kathie)\s+Woods?(?![a-z])"
EN_NAME = re.compile(ASR_NAME, re.I)
ZH_NAME = re.compile(ASR_NAME + r"|(?:凯[茜西希蒂]|凯瑟琳)\s*[·•・]?\s*[伍沃]德(?:斯)?|木[头頭]姐|石头姐", re.I)
FUND = re.compile(r"\bARK(?:[ -]+Invest(?:ment)?|[KGFWQX])\b|方舟投资", re.I)
INTRO = re.compile(r"(?:my name is|I[’']m|I am|this is)\s+" + ASR_NAME, re.I)
# eBay's acquisition announcement spells the secondhand fashion marketplace Depop.
# https://ebay.q4cdn.com/610426115/files/doc_news/eBay-Completes-Acquisition-of-Depop-2026.pdf
DEPOP = re.compile(r"(?<![a-z0-9])d(?:e|[-‐‑– ]+)pop(?![a-z0-9])", re.I)
DEPOP_TOPIC = re.compile(r"acqui(?:re|sition)|second[- ]?hand|resale|fashion|收购|二手时尚", re.I)
ZH_FORMAL = "凯茜·伍德"
ZH_HEADLINE = "木头姐"


def replace_in_fields(record, keys, pattern, display_name):
    for key in keys:
        value = record.get(key)
        if isinstance(value, str):
            record[key] = pattern.sub(display_name, value)
        elif isinstance(value, list):
            record[key] = [pattern.sub(display_name, term) for term in value]


ARK_DECEMBER_URL = "https://www.ark-invest.com/videos/market-commentary/december-2026-in-the-know-cathie-wood"
@lru_cache(maxsize=1)
def reviewed_ark_captions():
    path = Path(__file__).parent / "editorial_overrides" / "2026-12-06-ark-cathie-captions.json"
    return json.loads(path.read_text(encoding="utf-8"))


def correct_ark_opening(clip, url):
    if url != ARK_DECEMBER_URL:
        return
    bundle = reviewed_ark_captions()
    rows = clip.get("subtitles") or []
    if len(rows) < 2 or bundle["source_url"] != url:
        return
    def cue_key(row):
        return row.get("start"), row.get("end"), row.get("en")
    if [cue_key(row) for row in rows[:2]] != [cue_key(row) for row in bundle["opening"]]:
        return
    edits = {cue_key(cue): cue for cue in bundle["opening"] + bundle["captions"]}
    for row in rows:
        cue = edits.get(cue_key(row))
        if cue:
            row.update(zh=cue["zh"], zh_highlights=cue["highlights"].copy())
            if "zh_filtered" in row:
                row["zh_filtered"] = cue["zh"]
    original = "本期节目把网络安全和加密生态的新增事件，当作担忧之墙上新添的砖块。这延续了用“担忧之墙”解释市场波动的框架，但把近期加密与网络安全事件归为新增压力，而非改变长期判断的变量。"
    revised = "木头姐提到，投资者原本就有不少顾虑，现在又要考虑网络安全和加密市场。两类消息都可能让买家暂时缩手。投资者要弄清的是，变化只在股价，还是也会影响公司的生意。"
    for card in (clip.get("kc_commentary") or {}).get("cards", []):
        if not card.get("evidence") and card.get("start") == 0 and card.get("comment", "").startswith(original):
            card["comment"] = card["comment"].replace(original, revised, 1)


def correct_card_names(clip, pattern, display_name):
    for card in (clip.get("kc_commentary") or {}).get("cards", []):
        text = card.get("comment", "")
        corrected = pattern.sub(display_name, text)
        # Keep exact cited text and its provenance. Only normalize outside citations.
        protected = [item[field] for item in card.get("evidence", []) for field in ("claim", "quote")
                     if item.get(field) and item[field] in text and pattern.search(item[field])]
        if protected:
            chunks = re.split("(" + "|".join(re.escape(part) for part in sorted(protected, key=len, reverse=True)) + ")", text)
            corrected = "".join(part if part in protected else pattern.sub(display_name, part) for part in chunks)
        if corrected != text:
            card["comment"] = corrected
            for i, term in enumerate(card.get("comment_highlights", [])):
                replacement = pattern.sub(display_name, term)
                if replacement in corrected:
                    card["comment_highlights"][i] = replacement
            pair = card.get("visual_pair")
            if isinstance(pair, dict):
                for key in ("left", "right"):
                    if isinstance(pair.get(key), str):
                        replacement = pattern.sub(display_name, pair[key])
                        if replacement in corrected:
                            pair[key] = replacement


def update_translated_anchors(clip, before):
    # Some archived cards quote the Chinese translation instead of the original English.
    # Re-anchor them to the very same cue when that specific translation changed.
    for card in (clip.get("kc_commentary") or {}).get("cards", []):
        anchor = card.get("spoken_anchor", "")
        if not re.search("[\u3400-\u9fff]", anchor):
            continue
        for old, row in zip(before, clip.get("subtitles", [])):
            if anchor not in old:
                continue
            zh = row.get("zh_filtered") or row.get("zh", "")
            if anchor in zh:
                continue
            start = row.get("relative_start", row.get("start", 0) - clip.get("start", 0))
            end = row.get("relative_end", row.get("end", 0) - clip.get("start", 0))
            if start < card["end"] and end > card["start"]:
                candidate = (zh if 6 <= len(zh.strip()) <= 120 else row.get("en") or zh).strip()[:120].strip()
                if len(candidate) >= 6:
                    card["spoken_anchor"] = candidate
                    break


def apply_publication_names(plan: dict) -> None:
    """Only change Chinese display copy. Keep source metadata, English cues and their times."""
    source_title = str(plan.get("source_title") or "")
    url = str(plan.get("source_url") or "")
    host = (urlsplit(url).hostname or "").lower()
    is_ark = host == "ark-invest.com" or host.endswith(".ark-invest.com")
    for clip in plan.get("clips", []):
        rows = clip.get("subtitles") or []
        before = [row.get("zh_filtered") or row.get("zh") or "" for row in rows]
        correct_ark_opening(clip, url)
        spoken = " ".join(str(row.get("en") or "") for row in rows)
        speaker = str(clip.get("speaker") or "")
        context = str(clip.get("speaker_context") or plan.get("speaker_context") or "")
        if (re.search(r"\beBay\b", " ".join((source_title, context, speaker, spoken)), re.I)
                and DEPOP.search(" ".join((source_title, spoken)))
                and DEPOP_TOPIC.search(" ".join((source_title, context, spoken)))):
            correct_card_names(clip, DEPOP, "Depop")
            replace_in_fields(clip, ("title", "title_lines", "title_highlights", "comment", "comment_highlights"),
                              DEPOP, "Depop")
            for row in rows:
                if DEPOP.search(str(row.get("en") or "")):
                    replace_in_fields(row, ("zh", "zh_filtered", "zh_highlights"), DEPOP, "Depop")
        official_subject = bool(CANONICAL.search(source_title))
        local_name = EN_NAME.search(spoken) or EN_NAME.search(speaker)
        institutional_context = is_ark or FUND.search(" ".join((source_title, context, spoken)))
        corroborated = institutional_context and (CANONICAL.search(spoken) or CANONICAL.search(context)
                                                  or (CANONICAL.fullmatch(speaker) and EN_NAME.search(spoken)))
        if not local_name or not (official_subject or corroborated):
            update_translated_anchors(clip, before)
            continue
        # ARK's feed supplies a default speaker field for some unrelated videos. A
        # verified episode title or a self-introduction is required to credit her.
        correct_card_names(clip, ZH_NAME, ZH_FORMAL)
        credits_speaker = EN_NAME.fullmatch(speaker) and (official_subject or INTRO.search(spoken))
        replace_in_fields(clip, ("title", "title_lines", "title_highlights"), ZH_NAME, ZH_HEADLINE)
        replace_in_fields(clip, ("comment", "comment_highlights"), ZH_NAME, ZH_FORMAL)
        if credits_speaker:
            lines = clip.get("title_lines") or []
            if len(lines) > 1:
                # The renderer uses the first planned line as the guest byline.
                if ZH_HEADLINE not in lines[0]:
                    lines[0] = f"{ZH_HEADLINE}｜{lines[0]}" if lines[0] else ZH_HEADLINE
            clip["speaker_display"] = ZH_HEADLINE
        for row in rows:
            english = str(row.get("en") or "")
            if not EN_NAME.search(english):
                continue
            for key in ("zh", "zh_filtered"):
                if isinstance(row.get(key), str):
                    zh = ZH_NAME.sub(ZH_FORMAL, row[key])
                    if INTRO.search(english):
                        zh = re.sub(r"(我(?:的名字是|叫|是))\s*(?:石头|木头)(?=[，。！？、,.!?\s]|$)", r"\1" + ZH_FORMAL, zh)
                    row[key] = zh
            if isinstance(row.get("zh_highlights"), list):
                zh = row.get("zh_filtered") or row.get("zh") or ""
                terms = [ZH_NAME.sub(ZH_FORMAL, term) for term in row["zh_highlights"]]
                row["zh_highlights"] = list(dict.fromkeys(term for term in terms if term and term in zh))
        update_translated_anchors(clip, before)
