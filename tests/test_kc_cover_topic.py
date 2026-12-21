"""Check the cover subject against real clip structures and non-topic labels."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from kc_cover_topic import _TOPICS, english_topic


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
