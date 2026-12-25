from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

import trump_filter  # noqa: E402
from trump_filter import excluded_topic_match  # noqa: E402


class SensitiveTopicFilterTests(unittest.TestCase):
    def test_military_service_and_weapons_terms_are_excluded(self) -> None:
        samples = (
            "Navy Pushes to Rebuild Industrial Base",
            "The Pentagon reviews weapons and munitions capacity",
            "Air Force procurement update",
            "海军与国防工业最新进展",
        )
        for sample in samples:
            with self.subTest(sample=sample):
                self.assertTrue(excluded_topic_match(sample))

    def test_ordinary_business_topics_remain_eligible(self) -> None:
        self.assertEqual(excluded_topic_match("Apple and OpenAI compete for AI talent"), "")


class TopicFilterCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.dict(os.environ, {
            "GITHUB_ACTIONS": "true", "RUNNER_TEMP": temp.name,
            "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_JOB": "process",
        }, clear=True))
        self.enterContext(patch.object(trump_filter, "AI_CACHE", {}))
        self.request = self.enterContext(patch.object(trump_filter, "request_deepseek_json"))
        self.request.return_value = {"exclude": False, "confidence": 0.94, "reason": "private excerpt"}

    def test_subprocess_reuses_verdict_without_storing_model_text(self) -> None:
        trump_filter.ask_deepseek_filter("private excerpt", "secret")
        path, = self.root.rglob("*.json")
        self.assertEqual(json.loads(path.read_text()), {"exclude": False, "confidence": 0.94})
        self.assertRegex(path.name, r"^[0-9a-f]{64}\.json$")
        subprocess.run([sys.executable, "-B", "-c", """
from unittest.mock import patch
import trump_filter
with patch.object(trump_filter, "request_deepseek_json") as request:
    result = trump_filter.ask_deepseek_filter("private excerpt", "secret")
    request.assert_not_called()
    assert result["exclude"] is False and result["confidence"] == 0.94
"""], cwd=TOOLS, check=True)
        self.request.assert_called_once()
        self.assertEqual(self.request.call_args.kwargs["stage"], "topic_filter")

    def test_model_input_or_job_changes_force_new_decision(self) -> None:
        trump_filter.ask_deepseek_filter("A", "secret")
        trump_filter.ask_deepseek_filter("B", "secret")
        for name in ("DEEPSEEK_MODEL", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_JOB"):
            with self.subTest(name=name), patch.dict(os.environ, {name: "changed"}):
                trump_filter.ask_deepseek_filter("A", "secret")
        self.assertEqual(self.request.call_count, 6)
        self.assertNotEqual(trump_filter._filter_cache_key("original", "A"),
                            trump_filter._filter_cache_key("changed", "A"))

    def test_failures_and_invalid_responses_are_never_reused(self) -> None:
        self.request.side_effect = [
            trump_filter.DeepSeekAPIError("temporary"),
            {},
            {"exclude": "no", "confidence": 0.93, "reason": "unexpected type"},
            {"exclude": False, "confidence": float("nan"), "reason": "invalid"},
            {"exclude": False, "confidence": 2, "reason": "out of range"},
            {"exclude": False, "confidence": 0.9, "reason": ""},
            {"exclude": True, "confidence": 0.8, "reason": "excluded"},
        ]
        for _ in range(6):
            trump_filter.ask_deepseek_filter("text", "secret")
            self.assertEqual(list(self.root.iterdir()), [])
        self.assertTrue(trump_filter.semantic_excluded_topic_decision("text", api_key="secret")["exclude"])
        trump_filter.AI_CACHE.clear()
        self.assertTrue(trump_filter.semantic_excluded_topic_decision("text", api_key="secret")["exclude"])
        self.assertEqual(self.request.call_count, 7)

    def test_corrupt_or_unavailable_cache_does_not_bypass_checks(self) -> None:
        trump_filter.ask_deepseek_filter("text", "secret")
        path, = self.root.rglob("*.json")
        for content in ("{", '{"exclude": 1, "confidence": 0.99}'):
            path.write_text(content)
            trump_filter.AI_CACHE.clear()
            self.assertFalse(trump_filter.ask_deepseek_filter("text", "secret")["exclude"])
        with patch.dict(os.environ, {"RUNNER_TEMP": str(path)}):
            trump_filter.AI_CACHE.clear()
            self.assertFalse(trump_filter.ask_deepseek_filter("text", "secret")["exclude"])
        self.assertEqual(self.request.call_count, 4)

    def test_local_and_incomplete_jobs_use_memory_only_and_keep_keyword_filter(self) -> None:
        self.assertTrue(trump_filter.is_excluded_topic("military", use_ai=True))
        self.request.assert_not_called()
        for name in ("GITHUB_ACTIONS", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_JOB", "RUNNER_TEMP"):
            with self.subTest(name=name), patch.dict(os.environ, {name: ""}):
                trump_filter.ask_deepseek_filter(name, "secret")
                trump_filter.ask_deepseek_filter(name, "secret")
        self.assertEqual(self.request.call_count, 5)
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
