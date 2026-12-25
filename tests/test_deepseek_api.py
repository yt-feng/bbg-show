from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError


TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import deepseek_api
import deepseek_usage


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.body = json.dumps(payload).encode("utf-8")

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None

    def read(self) -> bytes:
        return self.body


def response_with_content(payload: dict) -> FakeResponse:
    return FakeResponse(
        {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(payload, ensure_ascii=False),
                    }
                }
            ]
        }
    )


class DeepSeekAPITests(unittest.TestCase):
    def test_v4_flash_non_thinking_payload_uses_chat_completions(self) -> None:
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(
                deepseek_api,
                "urlopen",
                return_value=response_with_content({"clips": []}),
            ) as mocked_urlopen,
        ):
            result = deepseek_api.request_deepseek_json(
                "secret",
                "system",
                "user",
                temperature=0.2,
                attempts=1,
            )

        self.assertEqual(result, {"clips": []})
        request = mocked_urlopen.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, "https://api.deepseek.com/chat/completions")
        self.assertEqual(payload["model"], "deepseek-v4-flash")
        self.assertEqual(payload["thinking"], {"type": "disabled"})
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["temperature"], 0.2)

    def test_model_can_be_overridden(self) -> None:
        with patch.dict(os.environ, {"DEEPSEEK_MODEL": "deepseek-v4-pro"}):
            payload = deepseek_api.build_json_chat_payload(
                "system",
                "user",
                temperature=0.1,
            )
        self.assertEqual(payload["model"], "deepseek-v4-pro")

    def test_non_retryable_http_error_includes_response_body(self) -> None:
        error = HTTPError(
            deepseek_api.DEEPSEEK_URL,
            400,
            "Bad Request",
            hdrs=None,
            fp=io.BytesIO(b'{"error":{"message":"Model Not Exist"}}'),
        )
        with (
            patch.object(deepseek_api, "urlopen", side_effect=error) as mocked_urlopen,
            patch.object(deepseek_api.time, "sleep") as mocked_sleep,
            self.assertRaises(deepseek_api.DeepSeekAPIError) as raised,
        ):
            deepseek_api.request_deepseek_json(
                "secret",
                "system",
                "user",
                attempts=3,
            )

        self.assertIn("HTTP 400: Bad Request", str(raised.exception))
        self.assertIn("Model Not Exist", str(raised.exception))
        self.assertEqual(mocked_urlopen.call_count, 1)
        mocked_sleep.assert_not_called()

    def test_retryable_server_error_retries_then_returns_json(self) -> None:
        error = HTTPError(
            deepseek_api.DEEPSEEK_URL,
            503,
            "Service Unavailable",
            hdrs=None,
            fp=io.BytesIO(b'{"error":{"message":"try again"}}'),
        )
        with (
            patch.object(
                deepseek_api,
                "urlopen",
                side_effect=[error, response_with_content({"ok": True})],
            ) as mocked_urlopen,
            patch.object(deepseek_api.time, "sleep") as mocked_sleep,
        ):
            result = deepseek_api.request_deepseek_json(
                "secret",
                "system",
                "user",
                attempts=2,
                retry_delays=(0,),
            )

        self.assertEqual(result, {"ok": True})
        self.assertEqual(mocked_urlopen.call_count, 2)
        mocked_sleep.assert_not_called()


class DeepSeekUsageTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.summary = self.root / "summary.md"
        self.enterContext(patch.dict(os.environ, {
            "GITHUB_ACTIONS": "true", "RUNNER_TEMP": temp.name, "GITHUB_RUN_ID": "123",
            "GITHUB_JOB": "process", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_STEP_SUMMARY": str(self.summary),
        }, clear=True))

    def test_invalid_reply_and_retry_metered_without_prompt_or_response(self) -> None:
        response = FakeResponse({
            "choices": [{"message": {"content": "private response"}}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 59, "prompt_cache_hit_tokens": 400,
                      "completion_tokens_details": {"reasoning_tokens": 15}, "other": "private extra"},
        })
        with patch.object(deepseek_api, "urlopen", side_effect=[response, response_with_content({"ok": True})]):
            deepseek_api.request_deepseek_json("private key", "private system", "private prompt",
                                               stage="kc.review", model="deepseek-v4-pro", retry_delays=(0,))
        deepseek_usage.record_search()
        path, = self.root.glob("*.jsonl")
        self.assertNotIn("private", path.read_text())
        command = [sys.executable, "-B", str(TOOLS_DIR / "deepseek_usage.py")]
        log = subprocess.check_output(command, text=True)
        summary = self.summary.read_text()
        self.assertIn("kc.review | deepseek-v4-pro | 2 | 1 | 1 | ≥1,000 | ≥400 | ≥59 | ≥15", summary)
        self.assertIn("≥1,059 tokens，Search 成功 1 次", summary)
        self.assertNotIn(deepseek_usage.MARKER, summary)
        self.assertIn(summary.strip(), log)
        logs = "\n".join(f"job\tstep\ttimestamp {line}" for line in log.splitlines()) + "\n"
        combined = subprocess.check_output(command + ["--from-logs"], input=logs * 2, text=True)
        self.assertIn("≥2,118 tokens，Search 成功 2 次", combined)
        self.assertNotIn(deepseek_usage.MARKER, combined)

    def test_time_buckets_and_untrusted_logs(self) -> None:
        def row(time, **extra):
            return deepseek_usage.MARKER + json.dumps({
                "at": time + ":00+08:00", "stage": "speakers", "model": "deepseek-v4-flash",
                "input": 2, "output": 1, "cached": None, "reasoning": 0, "retry": False, **extra})

        lines = [row("2026-12-25T" + hm) for hm in ("08:59", "09:00", "12:00", "14:00", "18:00")]
        lines += [row("2026-12-26T10:00"), row("2026-12-25T10:00", stage="::error::private"),
                  row("2026-12-25T10:00", model="[private](url)"), row("2026-12-25T10:00", input=True),
                  row("2026-12-25T10:00", input=-1), row("2026-12-25T10:00", extra="private"),
                  deepseek_usage.MARKER + "{", deepseek_usage.MARKER + "[]", "private output"]
        report = deepseek_usage.report(lines, from_logs=True)
        self.assertIn("2026-12-25 | 可能高峰 | speakers | deepseek-v4-flash | 2", report)
        self.assertIn("2026-12-25 | 谷 | speakers | deepseek-v4-flash | 3", report)
        self.assertIn("2026-12-26 | 谷 | speakers | deepseek-v4-flash | 1", report)
        self.assertIn("18 tokens", report)
        self.assertNotIn("private", report)

    def test_estimate_uses_cache_rate_and_counts_reasoning_and_search_only_once(self) -> None:
        event = dict(stage="kc.review", model="deepseek-v4-pro", input=2_000_000,
                     cached=1_000_000, output=1_000_000, reasoning=500_000)
        self.assertAlmostEqual(deepseek_usage.estimated_rmb(event, False), 18.15)
        self.assertAlmostEqual(deepseek_usage.estimated_rmb(event, True), 36.30)
        for name in ("deepseek-v4-flash", "deepseek-flash"):
            self.assertAlmostEqual(deepseek_usage.estimated_rmb(dict(event, model=name), False), 5.02)
        self.assertIsNone(deepseek_usage.estimated_rmb(dict(event, cached=None), False))
        self.assertIsNone(deepseek_usage.estimated_rmb(dict(event, model="other"), True))
        self.assertAlmostEqual(deepseek_usage.estimated_rmb({"stage": "search"}, True), .005)

    def test_concurrent_writes_and_unknown_usage(self) -> None:
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda _: deepseek_usage.record_usage("private", "private", None), range(100)))
        path, = self.root.glob("*.jsonl")
        lines = path.read_text().splitlines()
        self.assertEqual(len(lines), 100)
        self.assertNotIn("private", path.read_text())
        report = deepseek_usage.report([deepseek_usage.MARKER + line for line in lines], from_logs=True)
        self.assertIn("100 | 0 | 100 | — | — | — | —", report)
        self.assertIn("共 — tokens", report)

    def test_no_local_writes_and_unavailable_runner_storage_is_nonfatal(self) -> None:
        with patch.dict(os.environ, {"GITHUB_ACTIONS": ""}):
            deepseek_usage.record_search()
        with patch.dict(os.environ, {"RUNNER_TEMP": str(self.root / "missing")}):
            deepseek_usage.record_usage("speakers", "deepseek-flash", {})
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
