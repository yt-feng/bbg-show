"""Choose a compact English subject and Chinese keywords from the clip itself."""
from __future__ import annotations

import re
from collections import Counter

from wording_guard import sanitize_zh_wording

# Ordered from specific to broad. Topics name the subject, never a prediction,
# metric, recommendation or direction that could contradict the original title.
_TOPICS = (
    ("Fraud Prevention", r"反诈|防骗|防诈|欺诈|诈骗|\bfraud\b"),
    ("Consumer Confidence", r"消费者信心|消费者情绪|消费信心|\bconsumer (?:confidence|sentiment)\b"),
    ("Consumer Spending", r"消费(?:者)?(?:开支|支出|占比|结构|会撑|复苏|需求)|消费降级|可选消费|消费力|支出结构|\bconsumer spending\b"),
    ("AI Financing", r"(?:\bai\b|人工智能).{0,12}(?:融资|筹资|资金来源|\bfinancing\b)|融资.{0,4}(?:\bai\b|人工智能)"),
    ("AI Spending", r"(?:\bai\b|人工智能).{0,10}(?:资本开支|支出|投入|开支|\bcapex\b)"),
    ("Chip Exports", r"(?:芯片|半导体).{0,10}(?:出口|对华.{0,6}许可|管制)|(?:出口|管制).{0,10}(?:芯片|半导体)|\bchip exports?\b"),
    ("Chip Orders", r"芯片(?:大单|订单)|\bchip orders?\b"),
    ("Consumer Prices", r"消费(?:者)?物价|居民消费价格|\bcpi\b"),
    ("Producer Prices", r"生产者价格|\bppi\b"),
    ("China Equities", r"(?:中国|内地)(?:权益资产|股市|市场股票|股票)|\bchinese (?:stocks|equities)\b"),
    ("Pharma Stocks", r"药企(?:权益资产|股)|医药股|\bpharma stocks\b"),
    ("Private Credit", r"私人信贷|私募信贷|\bprivate credit\b"),
    ("Data Centers", r"数据中心|\bdata cent(?:er|re)s?\b"),
    ("Cybersecurity", r"网络安全|网络攻击|\bcybersecurity\b"),
    ("Chip Industry", r"芯片|半导体|晶圆|\bsemiconductors?\b"),
    ("AI Adoption", r"(?:\bai\b|人工智能).{0,20}(?:采用|普及|落地)|(?:采用|普及).{0,6}(?:\bai\b|人工智能)"),
    ("AI Infrastructure", r"(?:\bai\b|人工智能).{0,14}(?:电力|基础设施|电网|机房)"),
    ("AI Strategy", r"(?:\bai\b|人工智能).{0,6}(?:转型|战略|策略|布局|配置)"),
    ("AI Rally", r"(?:\bai\b|人工智能)(?:反弹|行情反弹|板块反弹)"),
    ("Artificial Intelligence", r"人工智能|\bai\b"),
    ("Consumer Trends", r"消费者|消费市场|消费变化|消费习惯|消费升级"),
    ("Trade Policy", r"出口管制|禁售|关税|实体清单|贸易政策|\btariffs?\b"),
    ("Global Trade", r"国际贸易|全球贸易|进出口|\bglobal trade\b"),
    ("Interest Rates", r"利率|加息|降息|\b(?:interest rates?|rate cuts?)\b"),
    ("Inflation", r"通胀|通货膨胀|\binflation\b"),
    ("Monetary Policy", r"货币政策|美联储|央行|\b(?:federal reserve|monetary policy)\b"),
    ("Labor Market", r"就业|失业|劳动力|非农|\b(?:jobs report|labor market)\b"),
    ("Bond Market", r"债券|国债|债市|\bbond (?:market|yields?)\b"),
    ("Currency Markets", r"外汇|汇率|\bexchange rates?\b"),
    ("Oil Market", r"油价|原油|石油|\b(?:crude oil|oil prices?)\b"),
    ("Gold Market", r"金价|黄金|\bgold prices?\b"),
    ("Electric Vehicles", r"电动车|电动汽车|新能源车|\belectric vehicles?\b"),
    ("Power Grid", r"电网|输电|\bpower grid\b"),
    ("Real Estate", r"房产|地产|楼市|房租|写字楼|买房|租房|住房|住宅|\b(?:real estate|housing)\b"),
    ("Office Design", r"办公空间|办公室设计|办公室需求|\boffice design\b"),
    ("Urban Design", r"城市设计|体育场馆|城市规划|\burban design\b"),
    ("Hospital Design", r"医院设计|\bhospital design\b"),
    ("Airports", r"机场|航站楼|\bairports?\b"),
    ("Lab-Grown Diamonds", r"培育钻石|\blab[- ]grown diamonds?\b"),
    ("Cruise Industry", r"邮轮|游轮|\bcruise (?:industry|ships?|lines?)\b"),
    ("Box Office", r"票房|\bbox office\b"),
    ("Video Games", r"电子游戏|游戏行业|\b(?:game[- ]makers?|video games?)\b"),
    ("Retail Sales", r"零售|门店客流|\bretail sales\b"),
    ("Startups", r"创业|初创企业|\b(?:entrepreneurship|startups?)\b"),
    ("Corporate Governance", r"董事会|公司治理|继任计划|\bcorporate governance\b"),
    ("Earnings", r"财报|业绩|盈利|利润率|\bearnings\b"),
    ("Banking", r"银行|\bbanking\b"),
    ("Senate Leadership", r"参议院领袖|\bsenate leadership\b"),
    ("Party Primaries", r"初选|\bprimaries\b"),
    ("Elections", r"参选|竞选|大选|选举|\belections?\b"),
    ("Veto Power", r"否决案|否决权|\bveto\b"),
    ("Public Hearings", r"听证会|\bpublic hearings?\b"),
    ("Court Hearings", r"庭审|\bcourt hearings?\b"),
    ("Sentencing", r"获刑|量刑|\bsentencing\b"),
    ("Legal Proceedings", r"起诉|诉讼|刑事指控|\bindict(?:ed|ment)\b"),
    ("Diplomacy", r"外交关系|大使.{0,20}会晤|外交谈判|\bdiplomacy\b"),
    ("Economic Growth", r"经济增长|国内生产总值|\b(?:gdp|economic growth)\b"),
    ("Supply Chains", r"供应链|\bsupply chains?\b"),
    ("Manufacturing", r"制造业|工厂|投产|\bmanufacturing\b"),
    ("Equity Markets", r"股市|股票|权益资产|\bequity markets?\b"),
)
_PATTERNS = [(name, re.compile(pattern, re.I | re.ASCII)) for name, pattern in _TOPICS]
_SOURCE = re.compile(r"\b(?:Bloomberg|BBG|KC|CNN|ARK Invest|Weekend|China Show|Top Videos?|Interview|Guest|Unknown|Speaker|Host|Anchor|Reporter|Presenter|News)\b", re.I)
_NAME = re.compile(r"[A-Z][A-Za-z'-]+(?: [A-Z][A-Za-z'-]+){1,2}")


def english_topic(clip: dict) -> str:
    """Use the actual headline first, then recurring evidence from the interview."""
    lines = clip.get("title_lines")
    split_title = " ".join(s for s in lines if isinstance(s, str)) if isinstance(lines, (tuple, list)) else ""
    for title in (clip.get("title"), split_title):
        if isinstance(title, str):
            for label, pattern in _PATTERNS:
                if pattern.search(title):
                    return label

    counts = Counter()
    for cue in clip.get("subtitles") or []:
        if not isinstance(cue, dict):
            continue
        text = f"{cue.get('zh_filtered') or cue.get('zh') or ''} {cue.get('en') or ''}"
        for label, pattern in _PATTERNS:
            if pattern.search(text):
                counts[label] += 1
    if counts:
        # Break ties by specificity, not by which speaker happened to go first.
        return max((name for name, _ in _PATTERNS), key=counts.__getitem__)

    for key in ("speaker_display", "speaker"):
        name = str(clip.get(key) or "").strip()
        if len(name) <= 26 and _NAME.fullmatch(name) and not _SOURCE.search(name):
            return name
    return ""


# Keep financial compounds together. In particular, a tokenizer may split
# 资本开支 into a noun and a verb, or treat 通胀 as an abbreviation.
_COMPOUNDS = re.compile(
    r"(?<![A-Za-z])AI(?:资本开支|融资|投资|转型|反弹|配置|芯片|红利|工具|模型|应用|算力)"
    r"|(?:资本|消费|研发|家庭|企业)(?:开支|支出)|(?:投入|项目|投资|资本)回报|融资成本"
    r"|(?:核心|服务|PCE)?通胀(?:展望|压力)?|(?:能源|原油|食品|住房)价格|美联储|货币政策"
    r"|(?:GDP|全球|经济|营收|利润)增长|金融条件|潜在增速|消费者信心|零售额|消费需求"
    r"|(?:中国|亚洲|印度)?权益资产|(?:净利|毛利|利润|收益|失业|通胀|利)率|盈利预期|政策刺激"
    r"|(?:芯片|半导体)(?:大单|订单|出口|管制|新规|制造设备)|出口管制|维修许可|实体清单|国家安全"
    r"|数据中心|人工智能|基础设施|网络安全|网络攻击|网络风险|算力需求|创新周期"
    r"|数据共享|金融欺诈|欺诈|公私合作|金融科技|公司治理|行为风险|继任计划|应急预案"
    r"|银行|消费者|小企业|董事会|药企|电力|水泥|钢铁|焦点公司|催化剂|盈利|科技咨询|电动汽车"
    r"|行业经验|启动资金|战略调整|全球扩张|本土竞争|市场纪律|(?:银行|公司|企业)贷款"
    r"|政府收入|合同制造|年轻客群|票房纪录|(?:天然|培育)钻石|陆地度假|邮轮行业"
    r"|高频会晤|实质协议|接触渠道|党内竞争|参议院领袖|候选人|初选|否决案|参选|共和党|白宫"
    r"|外交政策|国会投票|峰会|副总统|州级审判|终身监禁|手游|主机游戏|游戏商"
)
_SKIP = set("""
    观察 重点 桌面 标题 来源 资料 参考 制图 配音 备注 说明 节目 记者 主持人 分析师 嘉宾 智库
    首席 博士 官员 先生 女士 经理 主席 总裁 经济学家 采访 周末 视频 今天 明天 观点 倒计时
    全球 世界 国家 公司 企业 行业 业务 市场 战略 核心 关键 焦点 影响 基本 方面 看法 关系
    关注 叙事 背后 变化 结果 情况 问题 数据 研究 过程 信息 帮助 事情 时间 时候 原因 实际 标准
    顶级 话题 解读 解析 概念 平台 今日 嘉宾主持 小结 解说 内容 重点观察 看点 关键点
""".split())


def cover_keywords(clip: dict) -> tuple[str, str, str]:
    """Return three verbatim, non-overlapping topics. Leave unsupported slots empty."""
    def strings(values):
        if isinstance(values, (tuple, list)):
            return [s.strip() for s in values if isinstance(s, str) and s.strip()]
        return []

    title = clip.get("title")
    heads = ([title] if isinstance(title, str) else []) + strings(clip.get("title_lines"))
    highlights = strings(clip.get("title_highlights")) + strings(clip.get("highlights"))
    body = []
    commentary = clip.get("kc_commentary")
    cards = commentary.get("cards") if isinstance(commentary, dict) else clip.get("cards")
    for rows, field, marks in ((cards, "comment", "comment_highlights"),
                               (clip.get("subtitles"), "zh", "zh_highlights")):
        for row in rows or ():
            if not isinstance(row, dict):
                continue
            line = (row.get("zh_filtered") if field == "zh" else None) or row.get(field)
            if isinstance(line, str):
                body.append(line)
                highlights.extend(s for s in strings(row.get(marks)) if s in line)

    # Never join separate lines into a new keyword, or reuse a speaker byline.
    heads = [re.sub(r"^.{1,28}(?:智库\w*|博士|CEO|首席|官员|分析师|经济学家)[：:]", "", s)
             for s in heads]
    headline = "\n".join(heads)
    text = "\n".join(heads + body)
    selected = []

    def repeats(word):
        for prev in selected:
            if word in prev or prev in word:
                return True
            if (word == "人工智能" and "AI" in prev) or (prev == "人工智能" and "AI" in word):
                return True
            if word[-3:] == prev[-3:] or (word.endswith("管制") and prev.endswith("管制")):
                return True
        return False

    def choose(terms):
        for word in terms:
            if len(selected) == 3:
                return
            if (not re.fullmatch(r"[a-zA-Z\u3400-\u9fff]{2,8}", word)
                    or not re.search(r"[\u3400-\u9fff]", word) or word in _SKIP
                    or re.search(r"彭博|参考资料|观察重点|倒计时|配音|制图|KC|BBG|Bloomberg", word, re.I)
                    # Prefer another verbatim term over rewording the source on the cover.
                    or repeats(word) or sanitize_zh_wording(word, for_title=True) != word):
                continue
            selected.append(word)

    choose(_COMPOUNDS.findall(headline))
    if len(selected) < 3:
        candidates = dict.fromkeys(_COMPOUNDS.findall(text))
        choose(sorted(candidates, key=lambda w: (w[-2:] in headline, w in highlights,
                                                 min(4, text.count(w))), reverse=True))
    if len(selected) < 3:
        choose(re.findall(r"回报|融资|芯片|半导体|电网|利率|物价|降息|加息|黄金|债券|股市|楼市", headline))
    if len(selected) < 3:
        # Unfamiliar subjects can still use the editor's exact noun phrases.
        from jieba import posseg

        nouns = [w for w in highlights if 2 <= len(w) <= 8 and w in text and all(
            tag.startswith("n") or tag in {"eng", "vn", "j"} for _, tag in posseg.cut(w, HMM=False))]
        choose(sorted(nouns, key=lambda w: (any(w in h for h in heads), text.count(w)), reverse=True))
    if len(selected) < 3:
        words = Counter(w for w, tag in posseg.cut(text, HMM=False) if tag.startswith("n"))
        choose(sorted(words, key=lambda w: (any(w in h for h in heads), words[w]), reverse=True))
    return tuple((selected + ["", "", ""])[:3])
