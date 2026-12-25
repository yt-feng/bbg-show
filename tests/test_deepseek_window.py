from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import call, patch
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import deepseek_window as window


def beijing(day: str, clock: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=window.BEIJING)


class DeepSeekWindowTests(unittest.TestCase):
    def test_weekday_boundaries_from_utc(self):
        for start, expected in (
            ("08:59:59.999999", "08:59:59.999999"), ("09:00", "12:00"),
            ("11:59:59.999999", "12:00"), ("12:00", "12:00"),
            ("13:59:59.999999", "13:59:59.999999"), ("14:00", "18:00"),
            ("17:59:59.999999", "18:00"), ("18:00", "18:00"),
        ):
            with self.subTest(start=start):
                now = beijing("2026-12-25", start).astimezone(timezone.utc)
                result = window.next_offpeak(now)
                self.assertEqual(result, beijing("2026-12-25", expected))
                self.assertEqual(result.tzinfo, window.BEIJING)

    def test_weekends_and_statutory_holidays(self):
        for day in ("2026-12-26", "2026-12-27", "2026-02-16", "2026-09-25",
                    "2027-01-01", "2027-02-08", "2027-06-09", "2027-09-15"):
            with self.subTest(day=day):
                now = beijing(day, "15:30")
                self.assertEqual(window.next_offpeak(now), now)

    def test_extra_bridge_days_and_unlisted_years_use_weekday_limits(self):
        for day in ("2026-02-20", "2027-10-04", "2028-01-03"):
            with self.subTest(day=day):
                self.assertEqual(window.next_offpeak(beijing(day, "10:15")), beijing(day, "12:00"))
        with self.assertRaises(ValueError):
            window.next_offpeak(datetime(2026, 12, 25, 10))

    def test_wait_rechecks_early_and_late_wakes_including_second_peak(self):
        times = [beijing("2026-12-25", t) for t in ("11:59:54", "11:59:59.5", "14:05", "18:02")]
        with patch.object(window, "datetime") as clock, patch.object(window.time, "sleep") as sleep, \
                redirect_stdout(io.StringIO()) as output:
            clock.now.side_effect = times
            self.assertEqual(window.wait_for_offpeak(), times[-1])
        self.assertEqual(sleep.call_args_list, [call(6), call(.5), call(900)])
        self.assertIn("2026-12-25 12:00 Beijing time", output.getvalue())
        self.assertIn("2026-12-25 18:00 Beijing time", output.getvalue())

    def test_offpeak_does_not_sleep(self):
        with patch.object(window, "datetime") as clock, patch.object(window.time, "sleep") as sleep:
            clock.now.return_value = beijing("2026-12-25", "12:01")
            self.assertEqual(window.wait_for_offpeak(), clock.now.return_value)
            sleep.assert_not_called()

    def test_every_open_waits_before_starting_the_http_timeout(self):
        request = Request("https://example.invalid/path", headers={"Authorization": "private"})
        timeline = [beijing("2026-12-25", t) for t in ("08:59", "09:01", "12:00")]
        events = []
        with patch.object(window, "datetime") as clock, patch.object(window.time, "sleep") as sleep, \
                patch.object(window.urllib.request, "urlopen") as send, redirect_stdout(io.StringIO()) as output:
            clock.now.side_effect = timeline
            sleep.side_effect = lambda seconds: events.append("sleep")
            send.side_effect = lambda req, *, timeout: events.append(req.deepseek_started_at)
            window.gated_urlopen(request, timeout=10)
            window.gated_urlopen(request, timeout=10)
        self.assertEqual(events, [timeline[0], "sleep", timeline[2]])
        self.assertEqual(send.call_args_list, [call(request, timeout=10)] * 2)
        self.assertEqual(request.header_items(), [("Authorization", "private")])
        self.assertNotIn("private", output.getvalue())
        self.assertNotIn("example.invalid", output.getvalue())
