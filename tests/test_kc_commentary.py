import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kc_commentary as kc


class KCCommentaryTests(unittest.TestCase):
    def test_alignment_with_absolute_and_relative_subtitle_times(self):
        clip = {"start": 90, "end": 127, "subtitles": [
            {"start": 90, "end": 110, "en": "first"},
            {"relative_start": 20, "relative_end": 37, "zh": "第二句"},
        ]}
        windows = kc.commentary_windows(clip)
        self.assertEqual([(w["start"], w["end"], w["dialogue"]) for w in windows],
                         [(0, 20, "first"), (20, 37, "第二句")])

    def test_missing_or_fabricated_citation_is_rejected(self):
        window = [{"index": 1, "start": 0, "end": 18}]
        analysis = "对本来就打算等会员上线的观众来说，影院如果要卖出这张票，就得给他们一个今天就出门的理由。"
        source = {"id": "S1", "passage": "The film streams on November 18."}
        extractions = {"facts": [
            {"excerpt_id": "S2.1", "window_index": 1, "zh": "这部电影十一月十八日上线"},
            {"excerpt_id": "S1.1", "window_index": 9, "zh": "这部电影十一月十九日上线"},
            {"excerpt_id": "S1.1", "window_index": 1, "zh": "这部电影十一月十八日上线"},
        ]}
        with patch.object(kc, "request_deepseek_json", return_value=extractions):
            facts = kc.verified_facts("abc", "电影", window, [source])
        self.assertEqual(len(facts), 1)
        item = {"index": 1, "observation": "不应覆盖来源", "analysis": analysis}
        card = kc.validate_cards({"cards": [item]}, window, facts)[0]
        self.assertEqual(card["evidence"][0]["quote"], source["passage"])
        self.assertTrue(card["comment"].startswith("这部电影十一月十八日上线。"))
        self.assertIn(card["evidence"][0]["claim"], card["comment"])

    def test_search_failure_can_produce_transcript_only_cards(self):
        clip = {"title": "院线窗口期", "start": 300, "end": 318,
                "subtitles": [{"start": 300, "end": 318, "en": "The release window has shrunk."}]}
        response = {"cards": [{"index": 1, "observation": "等一部片在家上线，以前可能要花几个月。",
                               "analysis": "要是等待时间缩短，原本犹豫要不要出门的一家人，就有理由把票钱留给更想看的下一部片。", "evidence": []}]}
        with patch.object(kc, "search_sources", side_effect=TimeoutError), patch.object(
                kc, "request_deepseek_json", side_effect=[{"query": "cinema window"}, response, response]):
            result = kc.write_commentary("abc", {}, clip)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["search_status"], "unavailable")
        self.assertEqual(result["sources"], [])
        self.assertEqual(result["cards"][0]["end"], 18)


if __name__ == "__main__":
    unittest.main()
