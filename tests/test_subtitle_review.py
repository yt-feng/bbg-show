from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import subtitle_review as review
from editorial_names import ARK_DECEMBER_URL, reviewed_ark_captions, apply_publication_names


class SubtitleReviewTests(unittest.TestCase):
    def test_publisher_identity_corrects_the_ark_cover_and_intro_even_on_planner_fallback(self):
        clip = {"speaker": "Cathie Wood", "title": "石头姐：如何看待AI？",
                "title_lines": ["方舟观点聚焦市场担忧", "凯西·伍德解析情绪"], "title_highlights": ["石头姐"],
                "subtitles": [{"start": 0, "end": 3, "en": "Greetings, everyone. My name is Kathy Wood.",
                               "zh": "大家好，我是Kathy Wood。", "zh_filtered": "大家好，我是石头。", "zh_highlights": ["Kathy Wood"]},
                              {"en": "We use wood and stone.", "zh": "我们使用木头和石头。"}]}
        plan = {"source_title": "In The Know | Cathie Wood", "source_url": "https://www.ark-invest.com/videos/",
                "clips": [clip]}
        apply_publication_names(plan)
        self.assertEqual((clip["title"], clip["title_lines"], clip["title_highlights"]),
                         ("木头姐：如何看待AI？", ["木头姐｜方舟观点聚焦市场担忧", "木头姐解析情绪"], ["木头姐"]))
        self.assertEqual(clip["speaker_display"], "木头姐")
        self.assertEqual(clip["speaker"], "Cathie Wood")
        intro, other = clip["subtitles"]
        self.assertEqual(intro["en"], "Greetings, everyone. My name is Kathy Wood.")
        self.assertEqual((intro["zh"], intro["zh_filtered"], intro["zh_highlights"]),
                         ("大家好，我是凯茜·伍德。", "大家好，我是凯茜·伍德。", ["凯茜·伍德"]))
        self.assertEqual(other["zh"], "我们使用木头和石头。")
        saved = deepcopy(plan)
        apply_publication_names(plan)
        self.assertEqual(plan, saved)

    def test_another_cathy_woods_or_ark_feed_default_speaker_cannot_establish_identity(self):
        for clip in ({"speaker": "Cathy Woods", "title": "Cathy Woods做客",
                      "subtitles": [{"en": "My name is Cathy Woods.", "zh": "我是Cathy Woods。"}]},
                     {"speaker": "Cathie Wood", "title": "Frank谈AI",
                      "subtitles": [{"en": "I'm Frank Downing.", "zh": "我是Frank Downing。"}]}):
            plan = {"source_title": "Frank on technology", "source_url": "https://example.org/", "clips": [clip]}
            original = deepcopy(plan)
            apply_publication_names(plan)
            self.assertEqual(plan, original)

    def test_depop_is_scoped_to_ebays_marketplace_and_the_original_audio_is_preserved(self):
        clip = {"speaker_context": "President and CEO of eBay", "title": "收购D-Pop",
                "title_lines": ["eBay CEO", "收购D-Pop"], "title_highlights": ["D-Pop"],
                "subtitles": [{"en": "We acquired D-Pop for its fashion community.", "zh": "我们收购了D-Pop。"}]}
        plan = {"clips": [clip]}
        other = deepcopy(clip)
        other["speaker_context"] = "Music producer"
        apply_publication_names(plan)
        self.assertEqual(clip["title"], "收购Depop")
        self.assertEqual(clip["title_lines"][1], "收购Depop")
        self.assertEqual(clip["title_highlights"], ["Depop"])
        self.assertEqual(clip["subtitles"][0]["zh"], "我们收购了Depop。")
        self.assertIn("D-Pop", clip["subtitles"][0]["en"])
        apply_publication_names({"clips": [other]})
        self.assertIn("D-Pop", other["title"])

    def test_reviewed_ark_idiom_requires_both_original_cues_at_the_exact_times_and_url(self):
        opening = reviewed_ark_captions()["opening"]
        rows = [dict(start=cue["start"], end=cue["end"], en=cue["en"], zh=z) for cue, z in
                zip(opening, ["我们担忧之墙的砖块又多了几块。", "网络安全和加密生态系统。"])]
        card = {"start": 0, "end": 32, "spoken_anchor": rows[0]["zh"], "comment": "独立判断。"}
        plan = {"source_url": ARK_DECEMBER_URL, "clips": [{"start": 0, "subtitles": rows,
                                                          "kc_commentary": {"cards": [card]}}]}
        for field, value in (("start", 0.17), ("en", "Physical bricks support a wall.")):
            altered = deepcopy(plan)
            altered["clips"][0]["subtitles"][0][field] = value
            before = deepcopy(altered)
            apply_publication_names(altered)
            self.assertEqual(altered, before)
        other = dict(deepcopy(plan), source_url="https://www.ark-invest.com/another-episode")
        original = deepcopy(other)
        apply_publication_names(other)
        self.assertEqual(other, original)
        apply_publication_names(plan)
        self.assertEqual(rows[0]["zh"], opening[0]["zh"])
        self.assertEqual(rows[1]["zh"], opening[1]["zh"])
        self.assertEqual(card["spoken_anchor"], rows[0]["zh"])
        self.assertEqual(rows[0]["en"], opening[0]["en"])

    def test_source_name_corrections_preserve_quoted_claim_and_english_anchor_on_existing_cards(self):
        text = "官方引文沿用D-Pop。收购D-Pop使二手服装业务更受关注。"
        evidence = [{"source_id": "S1", "quote": "The D-Pop name in the original.", "claim": "官方引文沿用D-Pop"}]
        card = {"start": 0, "end": 20, "comment": text, "spoken_anchor": "We acquired D-Pop",
                "comment_highlights": ["收购D-Pop", "二手服装"], "visual_pair": {"left": "收购D-Pop", "right": "二手服装"},
                "evidence": deepcopy(evidence)}
        clip = {"speaker_context": "CEO of eBay", "subtitles": [{"start": 0, "end": 20, "en": "We acquired D-Pop."}],
                "kc_commentary": {"cards": [card]}}
        apply_publication_names({"clips": [clip]})
        self.assertEqual(card["comment"], "官方引文沿用D-Pop。收购Depop使二手服装业务更受关注。")
        self.assertEqual(card["evidence"], evidence)
        self.assertEqual(card["spoken_anchor"], "We acquired D-Pop")
        self.assertEqual(card["comment_highlights"], ["收购Depop", "二手服装"])
        self.assertEqual(card["visual_pair"]["left"], "收购Depop")

    def setUp(self):
        self.env = patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.rows = [
            {"index": 13, "start": 100, "end": 104, "en": "They went to the site after calling.",
             "zh": "他们到现场后打了电话。", "zh_filtered": "他们到现场后打了电话。",
             "zh_highlights": ["到现场"], "en_highlights": ["calling"]},
            {"index": 14, "start": 104, "end": 109, "en": "The door was open.", "zh": "门开着。"},
        ]
        self.clip = {"start": 100, "end": 109, "subtitles": deepcopy(self.rows)}
        self.edits = [{"row": 1, "zh": "他们先打电话，再赶到现场。", "zh_highlights": ["先打电话", "不存在"],
                       "quote": "after the call"}]

    def test_proofreads_in_context_and_changes_only_chinese_fields(self):
        cc = [(2, 6, "An unrelated interview"), (101, 103, "They arrived after the call.")]
        with patch.object(review, "request_deepseek_json", return_value={"edits": self.edits}) as model:
            review.review_show_subtitles({"clips": [self.clip]}, cc)
        model.assert_called_once()
        self.assertTrue(model.call_args.kwargs["thinking"])
        inputs = json.loads(model.call_args.args[2])
        self.assertEqual(inputs["english_and_chinese"][0]["official_lines"], ["They arrived after the call."])
        self.assertEqual(len(inputs["english_and_chinese"]), 2)
        self.assertEqual(inputs["english_and_chinese"][1]["official_lines"], [])
        changed, original = self.clip["subtitles"]
        self.assertEqual(changed, {**self.rows[0], "zh": self.edits[0]["zh"], "zh_filtered": self.edits[0]["zh"],
                                   "zh_highlights": ["先打电话"]})
        self.assertEqual(original, self.rows[1])
        self.assertEqual(self.clip["subtitle_review"]["changed_indices"], [13])

    def test_bad_responses_and_api_failure_preserve_the_entire_original_subtitle_set(self):
        for output in ({"edits": [self.edits[0], {"row": 99}]}, {"edits": "oops"}, None):
            with self.subTest(output=output), patch.object(
                review, "request_deepseek_json", return_value=output,
                side_effect=review.DeepSeekAPIError("unavailable") if output is None else None,
            ):
                review.review_show_subtitles({"clips": [self.clip]}, [(101, 103, "They arrived after the call.")])
                self.assertEqual(self.clip["subtitles"], self.rows)
                self.assertEqual(self.clip["subtitle_review"]["status"], "unavailable")

    def test_clean_rows_and_unsupported_revisions_stay_intact(self):
        for edits in ([], self.edits):
            with self.subTest(edits=edits), patch.object(review, "request_deepseek_json", return_value={"edits": edits}):
                review.review_show_subtitles({"clips": [self.clip]}, [])
                self.assertEqual(self.clip["subtitles"], self.rows)
                self.assertEqual(self.clip["subtitle_review"]["changed_indices"], [])
                self.assertEqual(self.clip["subtitle_review"]["status"], "unavailable" if edits else "reviewed")

    def test_no_captions_omits_repeated_metadata_but_keeps_evidence_and_review_model(self):
        plan = {"source_title": "Source headline", "speaker_context": "Source headline", "clips": [self.clip]}
        with patch.object(review, "request_deepseek_json", return_value={"edits": []}) as model:
            review.review_show_subtitles(plan, [])
        inputs = json.loads(model.call_args.args[2])
        self.assertEqual(model.call_args.kwargs["stage"], "subtitles.review")
        self.assertEqual(model.call_args.kwargs["model"], "deepseek-v4-pro")
        self.assertEqual(inputs["source_title"], "Source headline")
        self.assertNotIn("context", inputs)
        self.assertNotIn("official_lines", inputs["english_and_chinese"][0])
        self.assertEqual(inputs["english_and_chinese"][1]["en"], self.rows[1]["en"])

    def test_quote_can_span_timed_lines_and_use_different_punctuation(self):
        edit = {**self.edits[0], "quote": "wasn't their call"}
        cues = [(100, 102, "It wasn’t"), (102, 104, "their call!")]
        with patch.object(review, "request_deepseek_json", return_value={"edits": [edit]}):
            review.review_show_subtitles({"clips": [self.clip]}, cues)
        self.assertEqual(self.clip["subtitle_review"]["changed_indices"], [13])

    def test_official_caption_timing_and_asset_match(self):
        xml = (b'<tt xmlns="http://www.w3.org/ns/ttml"><body><div><p begin="00:01:40.500" end="103s">'
               b'They arrived<br/>after the call.</p></div></body></tt>')
        self.assertEqual(review.parse_caption_track(xml), [(100.5, 103.0, "They arrived after the call.")])
        with tempfile.TemporaryDirectory() as d, patch.object(review, "official_captions", return_value=["ok"]) as fetch:
            work = Path(d)
            for sub in ("daily", "download"):
                (work / sub).mkdir()
            manifest = work / "download/embed_manifest.json"
            manifest.write_text('{"id":"other"}')
            (work / "daily/source_identity.json").write_text('{"asset_id":"correct"}')
            transcript = work / "daily/transcript.json"
            self.assertEqual(review.daily_captions(transcript), [])
            fetch.assert_not_called()
            manifest.write_text('{"id":"correct"}')
            self.assertEqual(review.daily_captions(transcript), ["ok"])
