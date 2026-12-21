"""Select a short English subject for the opening, without a second headline or API call."""
from __future__ import annotations

import re
from collections import Counter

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
