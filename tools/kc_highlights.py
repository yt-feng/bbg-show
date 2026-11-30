"""Select a few visible, verbatim phrases for emphasis in a KC paragraph."""

from __future__ import annotations

import re

CLAUSE = re.compile(r"[。！？；，、：‘’“”「」【】()（）\n!?;,:]+")
# Used only when model- or subtitle-selected terms fail to match the final wording.
def noun_phrases(text):
    from jieba import posseg
    from jieba.analyse import extract_tags
    candidates = []
    keywords = set(extract_tags(text, topK=25, allowPOS=("n", "nz", "vn", "eng")))

    for clause in CLAUSE.split(text):
        tokens = list(posseg.cut(clause, HMM=False))
        for i, (word, tag) in enumerate(tokens):
            if not (tag.startswith("n") or tag in {"vn", "eng", "i"}):
                continue
            if word in keywords:
                candidates.append(word)
            if i:
                before, before_tag = tokens[i - 1]
                if (before in keywords and before_tag.startswith("n") or before_tag == "eng") and (word in keywords or tag.startswith("n")):
                    phrase = before + word
                    if 3 <= len(phrase) <= 9:
                        candidates.append(phrase)
    return candidates


FILLER = {"一个", "一种", "时候", "人们", "情况", "事情", "东西", "时间", "问题", "做法",
          "这个", "一方", "方式", "原因", "可能", "方面", "近日", "之间", "结果", "相比", "一段行情", "任何一方", "另一方", "一部分", "时另一方", "实质进展", "持平", "时候", "我会"}



def choose_comment_highlights(text: str, proposed=(), hints=()) -> list[str]:
    """Use exact text, prefer editorial choices and spread accents through the paragraph."""
    if not text.strip():
        return []
    limit = 3 if len(text) >= 100 else (2 if len(text) >= 20 else 1)
    chosen = []
    spans = []

    def select(pool):
        candidates = {}
        for item in pool:
            if not isinstance(item, str):
                continue
            word = item.strip(" ，。；：、！？·")
            if not (2 <= len(word) <= 14) or word in FILLER or not re.search(r"[\w\u3400-\u9fff]", word):
                continue
            if CLAUSE.search(word) or word.isdigit() or word.startswith(("任何", "时另一", "若某")):
                continue
            start = text.find(word)
            if start >= 0:
                candidates.setdefault(word, (start, start + len(word)))
        while candidates and len(chosen) < limit:
            def rank(word):
                start, end = candidates[word]
                middle = (start + end) / 2
                distance = min((abs(middle - (a + b) / 2) for a, b in spans), default=0)
                return min(distance, len(text) * .22), -abs(len(word) - 5), distance
            word = max(candidates, key=rank)
            start, end = candidates.pop(word)
            # Do not color adjacent words as one block or repeat part of an existing phrase.
            if any(start < b + 2 and a < end + 2 for a, b in spans) or any(word in w or w in word for w in chosen):
                continue
            chosen.append(word)
            spans.append((start, end))

    select(proposed if isinstance(proposed, (list, tuple)) else ())
    select(hints if isinstance(hints, (list, tuple)) else ())
    if len(chosen) < limit:
        select(re.findall(r"(?:净(?:申购|赎回|流入|流出)|[一二]级市场|[持仓股]{1,2}市值占比|主权基金|"
                          r"独家窗口期|首周票房|首周上座率|新增订户|付费会员|续订率|完播率|"
                          r"(?:超过|接近|约)?[0-9]+(?:\.[0-9]+)?(?:%|％|万人|亿元|兆元|万亿))", text))
    if len(chosen) < limit:
        select(noun_phrases(text))
    if len(chosen) < limit:
        select(CLAUSE.split(text))
    return [word for _, word in sorted(zip(spans, chosen))]
