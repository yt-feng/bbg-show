"""Exercise the actual request paths with a simulated clock and HTTP transport."""

from __future__ import annotations

from datetime import datetime
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import check_deepseek_balance as balance
import deepseek_api as api
import deepseek_usage as usage
import deepseek_window as window
import kc_commentary as kc


def instant(clock):
    return datetime.fromisoformat("2026-12-25T" + clock).replace(tzinfo=window.BEIJING)


class OffpeakTests(unittest.TestCase):
    def test_retry_checks_time_again_and_records_dispatch_even_for_bad_json(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                "GITHUB_ACTIONS": "true", "RUNNER_TEMP": tmp}, clear=True):
            times = [instant(t) for t in ("08:55", "09:03", "12:00")]
            replies = [io.BytesIO(json.dumps({"choices": [{"message": {"content": text}}],
                                               "usage": {"prompt_tokens": 11, "completion_tokens": 2,
                                                         "prompt_cache_hit_tokens": 5}}).encode())
                       for text in ('{"oops"', '{"ok":true}')]
            with patch.object(window, "datetime") as clock, patch.object(window.time, "sleep") as sleep, \
                    patch.object(window.urllib.request, "urlopen", side_effect=replies) as send:
                clock.now.side_effect = times
                self.assertEqual(api.request_deepseek_json("test", "system", "prompt",
                                                           attempts=2, retry_delays=(0,)), {"ok": True})
                self.assertEqual(send.call_count, 2)
                sleep.assert_called_once_with(900)
            records = [json.loads(line) for line in usage._job_file().read_text().splitlines()]
            self.assertEqual([e["at"] for e in records], [t.isoformat() for t in times[::2]])
            self.assertEqual([e["retry"] for e in records], [False, True])

    def test_search_retries_and_balance_never_bypass_the_gate(self):
        calls = []
        def send(request, *, timeout):
            calls.append((request.full_url, request.deepseek_started_at))
            if len(calls) == 1:
                raise HTTPError(request.full_url, 503, "busy", {}, None)
            return io.BytesIO(b'{"results":[],"is_available":true}')

        with patch.object(window, "datetime") as clock, patch.object(window.time, "sleep"), \
                patch.object(window.urllib.request, "urlopen", side_effect=send), \
                patch.object(kc, "record_search") as record:
            clock.now.side_effect = [instant(t) for t in ("13:58", "14:01", "18:00", "10:01", "12:00")]
            self.assertEqual(kc.search_sources("test", "example"), [])
            record.assert_called_once_with(started_at=instant("18:00"))
            self.assertEqual(balance.check_balance("test"), 0)
        self.assertEqual(calls, [(kc.SEARCH_URL, instant("13:58")), (kc.SEARCH_URL, instant("18:00")),
                                 ("https://api.deepseek.com/user/balance", instant("12:00"))])

    def test_long_request_close_to_peak_waits_for_a_full_window(self):
        with patch.object(window, "datetime") as clock, patch.object(window.time, "sleep") as sleep:
            clock.now.side_effect = [instant("13:56"), instant("18:00")]
            self.assertEqual(window.wait_for_offpeak(headroom_seconds=300), instant("18:00"))
            sleep.assert_called_once_with(900)

    def test_workflow_waits_outside_production_runner_and_queues_overlapping_slots(self):
        directory = ROOT / ".github/workflows"
        gate = yaml.safe_load((directory / "wait-for-deepseek.yml").read_text())
        self.assertEqual(gate["permissions"], {"contents": "read"})
        self.assertGreater(gate["jobs"]["wait"]["timeout-minutes"], 240)
        self.assertIn("tools/deepseek_window.py", gate["jobs"]["wait"]["steps"][-1]["run"])
        for filename, worker in (("daily-china-show", "daily-clips"), ("daily-ark-invest-videos", "ark-videos"),
                                 ("daily-top-videos", "scrape")):
            data = yaml.safe_load((directory / (filename + ".yml")).read_text())
            jobs = data["jobs"]
            self.assertEqual(data["concurrency"]["queue"], "max")
            self.assertFalse(data["concurrency"]["cancel-in-progress"])
            self.assertEqual(jobs["offpeak"]["uses"], "./.github/workflows/wait-for-deepseek.yml")
            self.assertNotIn("secrets", jobs["offpeak"])
            self.assertIn("offpeak", jobs[worker]["needs"])
            for job in jobs.values():
                if any("DEEPSEEK_API_KEY" in step.get("env", {}) for step in job.get("steps", [])):
                    self.assertEqual(job["timeout-minutes"], 360)
            if worker == "scrape":
                self.assertEqual(jobs["offpeak"]["needs"], "delivery")
                self.assertIn("!inputs.recover_run_id", jobs["offpeak"]["if"])
                self.assertIn("needs.offpeak.result == 'skipped' && inputs.recover_run_id != ''", jobs[worker]["if"])
                self.assertEqual(jobs["process"]["needs"], "scrape")
