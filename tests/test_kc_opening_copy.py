"""Opening copy tests run offline, including the hosted generation path."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kc_opening_copy as opening


CLIP = {
    "title": "新厂投产，利润还要等多久？",
    "title_highlights": ["新厂", "利润"],
    "subtitles": [{"zh": "旧版译文", "zh_filtered": "海外建厂后，运输成本和本地用工都有变化。"}],
    "kc_commentary": {"cards": [
        {"comment": "新厂投产之后，产能利用率仍然影响每辆车的成本。海外建厂缩短运输距离，但增加了固定成本。",
         "comment_highlights": ["产能利用率", "运输距离", "固定成本"]},
    ]},
}
COPY = {
    "headline": "海外建厂能省多少钱？",
    "phrases": ["新厂投产之后，", "每辆车的成本", "还得看产能利用率。"],
    "kind": "compare",
    "labels": ["运输成本", "固定成本", "利润"],
    "detail": "运输距离缩短，固定成本却增加了",
}


class OpeningCopyTests(unittest.TestCase):
    def check_layout(self, result):
        self.assertTrue(1 <= len(result["headline"]) <= 17)
        self.assertTrue(1 <= len(result["detail"]) <= 22)
        self.assertEqual(len(set(result["labels"])), 3)
        self.assertTrue(all(2 <= len(w) <= 7 for w in result["labels"]))
        one, two, three = result["phrases"]
        self.assertLessEqual(len(one), 14)
        self.assertLessEqual(len(two+three), 15)
        self.assertTrue(opening._can_speak(one+two+three))

    @patch.dict(os.environ, DEEPSEEK_API_KEY="test")
    def test_only_reviewed_copy_is_included(self):
        with patch.object(opening, "request_deepseek_json", return_value=COPY) as call:
            result = opening.build_opening(CLIP)
        self.assertEqual(result, dict(COPY, source="deepseek"))
        self.check_layout(result)
        prompt = json.loads(call.call_args.args[2])
        self.assertIn(CLIP["subtitles"][0]["zh_filtered"], prompt)
        self.assertNotIn("旧版译文", prompt)

    @patch.dict(os.environ, DEEPSEEK_API_KEY="")
    def test_badges_and_attributions_cannot_enter_offline_copy(self):
        headline = "新厂运输成本下降12%"
        reported = "据彭博社调查，新厂运输成本下降12%。"
        sentence = "新厂投产之后，产能利用率仍然影响每辆车的成本。"
        for title in ("【彭博周末】" + headline, headline + " | Bloomberg This Weekend"):
            clip = {"title": title, "title_highlights": ["彭博", "运输成本"],
                    "subtitles": [{"zh": reported + "受访者在彭博节目中谈到新厂。" + sentence,
                                   "zh_highlights": ["彭博节目", "产能利用率"]}]}
            before = json.dumps(clip)
            lines, terms = opening._material(clip)
            self.assertEqual(lines, [headline, "据调查，新厂运输成本下降12%。" + sentence])
            self.assertEqual(terms, ["运输成本", "产能利用率"])
            result = opening.build_opening(clip)
            self.check_layout(result)
            self.assertEqual(result["headline"], headline)
            self.assertNotRegex(str(result), r"彭博|周末|Bloomberg|Weekend")
            self.assertEqual(json.dumps(clip), before)

    @patch.dict(os.environ, DEEPSEEK_API_KEY="test")
    def test_draft_cannot_reintroduce_source_in_any_opening_field(self):
        clip = dict(CLIP, title="彭博智库Tim：" + CLIP["title"], speaker="Tim Craighead")
        self.assertEqual(opening._material(clip), opening._material(CLIP))
        for bad in (
            {"headline": "【彭博周末】海外建厂能省多少钱？"},
            {"detail": "bLoOmBeRg称运输距离缩短"},
            {"labels": ["运输成本", "彭博", "利润"]},
            {"phrases": ["据彭", "博报道，新厂投产后", "每辆车成本会变。"]},
        ):
            with self.subTest(bad=bad), patch.object(opening, "request_deepseek_json",
                                                      return_value=dict(COPY, **bad)) as api:
                result = opening.build_opening(clip)
                self.assertEqual(result["source"], "reviewed_copy")
                self.assertNotRegex(str(result), r"彭博|周末|(?i:bloomberg)")
                for call in api.call_args_list:
                    self.assertNotIn("彭博", call.args[2])

    @patch.dict(os.environ, DEEPSEEK_API_KEY="test")
    def test_rejects_ungrounded_or_unusable_copy(self):
        for bad in (
            {"kind": "banks"}, {"phrases": "无效"}, {"labels": ["运输成本", "固定成本", "固定成本"]},
            {"labels": ["运输成本", "固定成本", "氢能"]}, {"kind": "flow"},
            {"headline": "新厂成本减少一半，产量增加500%"},
            {"headline": "新厂成本增加一倍"}, {"detail": "新厂高温导致库存积压"},
            {"detail": "新厂成本\n增加之后"},
            {"detail": "新厂固定成本增加三倍"}, {"detail": "新厂用于生产无人机"},
            {"phrases": ["新厂投产之后，", "每辆车的成本", "降低了100元。"]},
            {"phrases": ["新厂投产之后，", "每辆车的成本", "都会变。真好吗？"]},
            {"phrases": ["新厂投产之后，", "每辆车的成本", "就要看跨行合作。"]},
        ):
            with self.subTest(bad=bad), patch.object(opening, "request_deepseek_json",
                                                      return_value=dict(COPY, **bad)):
                result = opening.build_opening(CLIP)
                self.assertEqual(result["source"], "reviewed_copy")
                self.check_layout(result)

    @patch.dict(os.environ, DEEPSEEK_API_KEY="test")
    def test_one_revision_when_draft_cannot_be_used(self):
        with patch.object(opening, "request_deepseek_json", side_effect=[{}, COPY]) as api:
            self.assertEqual(opening.build_opening(CLIP)["source"], "deepseek")
        self.assertEqual(api.call_count, 2)

    def test_flow_requires_three_points_in_order_in_the_same_line(self):
        lines, _ = opening._material(CLIP)
        result = opening._review(dict(COPY, kind="flow", labels=["建厂", "运输距离", "固定成本"]), lines)
        self.assertEqual(result["kind"], "flow")
        self.assertIsNone(opening._review(dict(result, labels=result["labels"][::-1]), lines))

    @patch.dict(os.environ, DEEPSEEK_API_KEY="")
    def test_missing_key_uses_clip_content_without_an_external_request(self):
        with patch.object(opening, "request_deepseek_json") as api:
            output = opening.build_opening(CLIP)
            api.assert_not_called()
        self.assertEqual(output["source"], "reviewed_copy")
        self.assertEqual(output["kind"], "focus")
        self.assertIn("".join(output["phrases"]), CLIP["kc_commentary"]["cards"][0]["comment"])
        self.check_layout(output)

    @patch.dict(os.environ, DEEPSEEK_API_KEY="test")
    def test_unavailable_api_does_not_reuse_another_story_or_make_up_numbers(self):
        ark = {"title": "半导体芯片需求", "title_highlights": ["半导体", "芯片", "需求"],
               "subtitles": [{"zh": "晶圆厂产能逐步恢复。", "zh_highlights": ["晶圆厂", "产能"]}]}
        with patch.object(opening, "request_deepseek_json", side_effect=opening.DeepSeekAPIError()):
            result = opening.build_opening(ark)
        self.check_layout(result)
        self.assertIn("芯片", str(result))
        self.assertNotRegex(str(result), r"新厂|固定成本|银行|\d")

    @patch.dict(os.environ, DEEPSEEK_API_KEY="")
    def test_opening_is_understandable_without_preceding_commentary(self):
        clip = {"title": "AI跑太快，物理世界跟得上吗？", "title_highlights": ["AI", "物理世界"],
                "subtitles": [{"zh": "若同类问题反复出现，则需重新评估人工智能介入的净收益。",
                               "zh_highlights": ["同类问题", "净收益"]}]}
        result = opening.build_opening(clip)
        self.check_layout(result)
        self.assertEqual("".join(result["phrases"]), "人工智能跑太快，物理世界跟得上吗？")
        self.assertNotIn("同类问题", str(result))
        self.assertNotEqual(result["headline"], clip["title"])

    @patch.dict(os.environ, DEEPSEEK_API_KEY="")
    def test_no_source_does_not_produce_generic_voiceover(self):
        with self.assertRaises(ValueError):
            opening.build_opening({"title": "盯住运费这个信号"})


if __name__ == "__main__":
    unittest.main()
