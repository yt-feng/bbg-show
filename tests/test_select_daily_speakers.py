from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import deepseek_api  # noqa: E402
import select_daily_speakers as selector  # noqa: E402


class SelectDailySpeakersTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        root = Path(self.temp_dir.name)
        self.transcript = root / "transcript.json"
        self.output = root / "speakers.json"
        self.transcript.write_text(
            json.dumps(
                {
                    "segments": [
                        {
                            "start": 0.0,
                            "end": 120.0,
                            "text": "A substantive guest interview.",
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )

    def invoke_main(
        self,
        candidates: list[selector.Candidate],
        *extra_args: str,
        fallback_candidates: list[selector.Candidate] | None = None,
    ) -> None:
        argv = [
            "select_daily_speakers.py",
            "--transcript",
            str(self.transcript),
            "--show-date",
            "2026-05-10",
            "--out",
            str(self.output),
            *extra_args,
        ]
        with (
            patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test-key"}),
            patch.object(sys, "argv", argv),
            patch.object(selector, "find_candidates_in_window", return_value=candidates),
            patch.object(
                selector,
                "find_editorial_candidates_in_window",
                return_value=fallback_candidates or [],
            ),
        ):
            selector.main()

    def read_output(self) -> dict[str, object]:
        return json.loads(self.output.read_text(encoding="utf-8"))

    @staticmethod
    def reply(content, finish="stop"):
        return io.BytesIO(json.dumps({"choices": [{
            "finish_reason": finish, "message": {"content": content},
        }]}).encode())

    def test_malformed_window_retries_with_numeric_times_and_compact_json(self) -> None:
        segments = [{"start": 2520.25, "end": 2680.5, "text": "A guest interview."}]
        broken = '{"candidates":[{"speaker":"Private draft","start":42:00.25,"end":2680.5}]}'
        valid = '{"candidates":[{"speaker":"Jane Doe","context":"Analyst","start":2520.25,"end":2680.5}]}'
        with (
            patch.object(deepseek_api, "urlopen", side_effect=[
                self.reply(broken), self.reply('{"candidates":null}'), self.reply(valid)
            ]) as request,
            patch.object(deepseek_api.time, "sleep"),
        ):
            selected = selector.find_candidates_in_window("key", segments, 2520, 3240)
        self.assertEqual([(c.speaker, c.start, c.end) for c in selected], [("Jane Doe", 2520.25, 2680.5)])
        payloads = [json.loads(call.args[0].data) for call in request.call_args_list]
        prompts = [p["messages"][-1]["content"] for p in payloads]
        self.assertEqual(len(set(prompts)), 3)
        self.assertEqual([p["temperature"] for p in payloads], [0.2, 0.0, 0.0])
        self.assertIn("start=2520.25 end=2680.50", prompts[0])
        self.assertNotIn("42:00", prompts[0])
        self.assertNotIn("Private draft", "".join(prompts))
        self.assertIn("Omit reason and scores", prompts[2])

    def test_invalid_window_is_never_recorded_as_no_speakers(self) -> None:
        with (
            patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test-key"}),
            patch.object(sys, "argv", ["select_daily_speakers.py", "--transcript", str(self.transcript),
                                      "--out", str(self.output), "--show-date", "2026-12-16", "--allow-empty"]),
            patch.object(deepseek_api, "urlopen", side_effect=[
                self.reply('{"candidates":['), self.reply('{}'), self.reply('{"candidates":[]}', "length"),
            ]) as request,
            patch.object(deepseek_api.time, "sleep"),
            self.assertRaisesRegex(SystemExit, "DeepSeek API failed"),
        ):
            selector.main()
        self.assertEqual(request.call_count, 3)
        self.assertFalse(self.output.exists())

    def test_bad_candidate_fields_cannot_silently_disappear(self) -> None:
        good = {"speaker": "Jane Doe", "start": 5, "end": 110}
        selector.validate_candidates({"candidates": [good]}, 0, 120)
        for change in ({"speaker": ""}, {"start": "00:05"}, {"start": True}, {"end": 2},
                       {"speaker": "Full name"}, {"importance": 1e308},
                       {"end": None}, {"importance": "NaN"}, {"confidence": float("inf")}):
            with self.subTest(change=change), self.assertRaises(deepseek_api.InvalidJSONResponse):
                selector.validate_candidates({"candidates": [good, {**good, **change}]}, 0, 120)

    def test_timestamps_must_overlap_the_window_but_may_span_boundaries(self) -> None:
        item = {"speaker": "Jane Doe", "start": 20, "end": 150}
        with self.assertRaisesRegex(deepseek_api.InvalidJSONResponse, "absolute times"):
            selector.validate_candidates({"candidates": [item]}, 2520, 3240)
        selector.validate_candidates({"candidates": [item]}, 60, 120)

    def test_editorial_pass_distinguishes_an_invalid_reply_from_an_explicit_empty_list(self) -> None:
        with (
            patch.object(deepseek_api, "urlopen", side_effect=[
                self.reply("[]"), self.reply('{"candidates":[]}'),
            ]) as request,
            patch.object(deepseek_api.time, "sleep"),
        ):
            self.assertEqual(selector.find_editorial_candidates_in_window(
                "key", [{"start": 0, "end": 120, "text": "Headlines"}], 0, 120), [])
        self.assertEqual(request.call_count, 2)

    def test_empty_selection_is_strict_by_default(self) -> None:
        with self.assertRaisesRegex(SystemExit, "No keynote speakers selected"):
            self.invoke_main([])

        payload = self.read_output()
        self.assertEqual(payload["selection_status"], "no_eligible_speakers")
        self.assertEqual(payload["selection_mode"], "none")
        self.assertEqual(payload["speakers"], [])

    def test_allow_empty_returns_successfully(self) -> None:
        self.invoke_main([], "--allow-empty")

        payload = self.read_output()
        self.assertEqual(payload["selection_status"], "no_eligible_speakers")
        self.assertEqual(payload["speakers"], [])

    def test_selected_payload_has_selected_status(self) -> None:
        candidate = selector.Candidate(
            speaker="Jane Doe",
            context="Acme CEO",
            start=10.0,
            end=100.0,
            confidence=0.9,
            importance=0.8,
            reason="Substantive business interview",
        )

        self.invoke_main([candidate])

        payload = self.read_output()
        self.assertEqual(payload["selection_status"], "selected")
        self.assertEqual(payload["selection_mode"], "guest")
        self.assertEqual(len(payload["speakers"]), 1)

    def test_editorial_fallback_selects_substantive_reporter_segment(self) -> None:
        candidate = selector.Candidate(
            speaker="Ed Ludlow",
            context="Bloomberg technology correspondent explaining the SK Hynix interview",
            start=1200.0,
            end=1500.0,
            confidence=0.9,
            importance=0.8,
            reason="Substantive technology and company strategy segment",
        )

        self.invoke_main([], fallback_candidates=[candidate])

        payload = self.read_output()
        self.assertEqual(payload["selection_status"], "selected")
        self.assertEqual(payload["selection_mode"], "editorial_fallback")
        self.assertEqual(payload["speakers"][0]["speaker"], "Ed Ludlow")

    def test_sensitive_transition_does_not_remove_discovery_candidate(self) -> None:
        segments = [
            {
                "start": 0.0,
                "end": 15.0,
                "text": "A transition mentions President Trump before the interview.",
            },
            {
                "start": 15.0,
                "end": 120.0,
                "text": "Jane Doe discusses Acme's product strategy and earnings.",
            },
        ]
        deepseek_result = {
            "candidates": [
                {
                    "speaker": "Jane Doe",
                    "context": "Acme CEO",
                    "start": 0.0,
                    "end": 120.0,
                    "confidence": 0.9,
                    "importance": 0.8,
                    "reason": "Substantive business interview",
                }
            ]
        }

        with patch.object(selector, "ask_deepseek", return_value=deepseek_result) as ask:
            candidates = selector.find_candidates_in_window("test-key", segments, 0.0, 120.0)

        self.assertEqual([candidate.speaker for candidate in candidates], ["Jane Doe"])
        user_prompt = ask.call_args.args[2]
        self.assertNotIn("Any segment about sensitive geopolitics", user_prompt)

    def test_anchor_and_short_candidates_are_still_filtered(self) -> None:
        deepseek_result = {
            "candidates": [
                {
                    "speaker": "Yvonne Man",
                    "context": "Bloomberg host",
                    "start": 0.0,
                    "end": 120.0,
                },
                {
                    "speaker": "Short Guest",
                    "context": "Analyst",
                    "start": 0.0,
                    "end": 59.0,
                },
                {
                    "speaker": "Valid Guest",
                    "context": "Economist",
                    "start": 20.0,
                    "end": 100.0,
                },
            ]
        }
        segments = [{"start": 0.0, "end": 120.0, "text": "Interview transcript"}]

        with patch.object(selector, "ask_deepseek", return_value=deepseek_result):
            candidates = selector.find_candidates_in_window("test-key", segments, 0.0, 120.0)

        self.assertEqual([candidate.speaker for candidate in candidates], ["Valid Guest"])

    def test_bloomberg_mention_alone_does_not_make_external_guest_an_anchor(self) -> None:
        self.assertFalse(
            selector.is_anchor_or_reporter(
                "Jane Doe",
                "Acme CEO interviewed by Bloomberg Television",
            )
        )

    def test_max_speakers_must_be_positive(self) -> None:
        with self.assertRaisesRegex(SystemExit, "--max-speakers must be at least 1"):
            self.invoke_main([], "--max-speakers", "0")

        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
