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


class SubtitleReviewTests(unittest.TestCase):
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
