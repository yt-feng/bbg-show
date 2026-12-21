"""Check the cover subject against real clip structures and non-topic labels."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from kc_cover_topic import _TOPICS, cover_keywords, english_topic


class CoverTopicTests(unittest.TestCase):
    def test_specific_headline_wins_over_finance_jargon_and_interview_asides(self):
        examples = [
            ("彭博嘉宾拒谈那个词：AI融资与回报成焦点，资本开支钱从哪来？", "AI Financing"),
            ("瑞银：AI资本开支对通胀影响温和", "AI Spending"),
            ("美参院芯片新规：ASML对华维修需美许可，众院会否快速跟进？", "Chip Exports"),
            ("半导体出口管制，G20会晤难回避", "Chip Exports"),
            ("纳斯达克CEO：2800家银行数据共享，如何围剿金融欺诈？", "Fraud Prevention"),
            ("消费者撑不住？先看支出结构", "Consumer Spending"),
            ("万事达卡首席：数据与叙事背离，消费者会撑不住吗？", "Consumer Spending"),
            ("消费者信心变化", "Consumer Confidence"),
            ("华尔街看多20%：中国权益资产反跌超20%", "China Equities"),
        ]
        for title, label in examples:
            with self.subTest(title=title):
                self.assertEqual(english_topic({"title": title, "speaker": "Bloomberg",
                                               "subtitles": [{"en": "What about inflation?"}]}), label)

    def test_title_lines_and_english_word_boundaries(self):
        self.assertEqual(english_topic({"title_lines": ["嘉宾", "PPI数据", "何时回落？"]}), "Producer Prices")
        self.assertEqual(english_topic({"title": "Retail sales"}), "Retail Sales")
        self.assertEqual(english_topic({"title": "Chair on the outlook in Spain"}), "")

    def test_subtitles_use_reviewed_text_and_repeated_subject(self):
        clip = {"title": "新的增长点在哪里？", "speaker": "Michelle Meyer", "subtitles": [
            {"zh": "反诈", "zh_filtered": "货币政策", "en": "Monetary policy."},
            {"zh": "他们计划兴建数据中心。"}, {"en": "The data center just opened."},
        ]}
        self.assertEqual(english_topic(clip), "Data Centers")
        self.assertEqual(english_topic({"subtitles": [clip["subtitles"][0]]}), "Monetary Policy")

    def test_empty_or_source_only_is_never_an_interview_headline(self):
        self.assertEqual(english_topic({"speaker_display": "万事达卡首席", "speaker": "Michelle Meyer"}),
                         "Michelle Meyer")
        for name in ("Bloomberg", "Bloomberg Top", "KC Desk", "Bloomberg This Weekend",
                     "ARK Invest", "China Show", "CNN Business", "Guest Speaker", "彭博智库", "A" * 24 + " III", None):
            with self.subTest(name=name):
                self.assertEqual(english_topic({"speaker": name, "subtitles": [None, {}]}), "")

    def test_topic_line_length_and_style(self):
        for label, _ in _TOPICS:
            with self.subTest(label=label):
                self.assertLessEqual(len(label), 26)
                self.assertRegex(label, r"^[A-Z][A-Za-z-]*(?: [A-Z][A-Za-z-]*){0,2}$")


class CoverKeywordTests(unittest.TestCase):
    def test_financing_interview_prefers_specific_evidence_from_reviewed_cards(self):
        clip = {
            "title": "彭博嘉宾拒谈那个词：AI融资与回报成焦点，资本开支钱从哪来？",
            "kc_commentary": {"cards": [
                {"comment": "AI创新周期仍早，但市场关注点已转向投入回报。",
                 "comment_highlights": ["投入回报", "项目回报"]},
            ]},
            "subtitles": [{"zh": "AI创新周期", "zh_highlights": ["创新周期"]}] * 3,
        }
        self.assertEqual(cover_keywords(clip), ("AI融资", "资本开支", "投入回报"))

    def test_only_use_current_subtitles_and_keep_compounds_together(self):
        clip = {
            "title_lines": ["瑞银首席经济学家", "AI资本开支与通胀关系"],
            "subtitles": [{"zh": "金融欺诈", "zh_filtered": "数据中心建设",
                           "zh_highlights": ["金融欺诈"]}, {"zh": "资本开支"}],
        }
        self.assertEqual(cover_keywords(clip), ("AI资本开支", "通胀", "数据中心"))
        self.assertEqual(cover_keywords({"title": "纳斯达克CEO：2800家银行数据共享，如何围剿金融欺诈？"}),
                         ("银行", "数据共享", "金融欺诈"))

    def test_use_editor_highlights_for_subjects_outside_finance(self):
        clip = {"title": "冰雪运动、雪场和装备", "title_highlights": ["冰雪运动", "雪场", "装备", "滑雪"]}
        self.assertEqual(cover_keywords(clip), ("冰雪运动", "雪场", "装备"))

    def test_avoid_unreviewed_title_wording_in_caption_fallback(self):
        clip = {"title": "资本开支", "subtitles": [{"zh": "投资回报、芯片出口、数据中心"}]}
        self.assertEqual(cover_keywords(clip), ("资本开支", "芯片出口", "数据中心"))

    def test_do_not_pad_sparse_evidence_or_show_credits(self):
        for clip in ({}, {"subtitles": [None, {}, {"en": "123"}]},
                     {"title": "彭博周末 KC 桌面 观察重点 参考资料：彭博",
                      "subtitles": [{"zh": "倒计时 1 2 3 KC 制图 AI 配音"}]}):
            self.assertEqual(cover_keywords(clip), ("", "", ""))
        self.assertEqual(cover_keywords({"title": "AI融资", "subtitles": [{"zh": "融资"}]}),
                         ("AI融资", "", ""))
