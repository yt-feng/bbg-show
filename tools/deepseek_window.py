"""Wait for a DeepSeek off-peak request slot using Beijing wall time."""

from __future__ import annotations

import time
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


BEIJING = ZoneInfo("Asia/Shanghai")

# https://api-docs.deepseek.com/zh-cn/quick_start/pricing/
# Use the 13 national statutory holidays only. Extra bridge days on a weekday
# remain subject to peak hours. Unknown years use the ordinary weekday rule.
# https://xzfg.moj.gov.cn/front/law/detail?LawID=1737
# https://www.jinan.gov.cn/col/col118356/art/2026/art_5c0f206d9dc945faa30f68f8e811be7e.html
# https://www.shanghai.gov.cn/nw17239/20261114/ae2a0b85227b4109ab777dfc3b8c6638.html
STATUTORY_HOLIDAYS = {
    2026: {"01-01", "02-16", "02-17", "02-18", "02-19", "04-05", "05-01",
           "05-02", "06-19", "09-25", "10-01", "10-02", "10-03"},
    2027: {"01-01", "02-05", "02-06", "02-07", "02-08", "04-05", "05-01",
           "05-02", "06-09", "09-15", "10-01", "10-02", "10-03"},
}


def next_offpeak(now: datetime) -> datetime:
    """Return the first allowed Beijing time at or after an aware instant."""
    if now.utcoffset() is None:
        raise ValueError("DeepSeek scheduling requires a timezone-aware datetime")
    local = now.astimezone(BEIJING)
    if local.weekday() >= 5 or local.strftime("%m-%d") in STATUTORY_HOLIDAYS.get(local.year, ()):
        return local
    for start, end in ((9, 12), (14, 18)):
        if start <= local.hour < end:
            return local.replace(hour=end, minute=0, second=0, microsecond=0)
    return local


def wait_for_offpeak(*, headroom_seconds: float = 0) -> datetime:
    """Check again after every sleep, including a delayed wake in another peak."""
    while True:
        now = datetime.now(BEIJING)
        resume = next_offpeak(now)
        if resume == now and headroom_seconds:
            # Avoid starting a call in the final seconds of a window when
            # even its normal HTTP timeout would extend into a peak.
            deadline = now + timedelta(seconds=headroom_seconds)
            allowed = next_offpeak(deadline)
            if allowed > deadline:
                resume = allowed
        if resume <= now:
            return now
        print(f"Waiting for DeepSeek off-peak capacity until {resume:%Y-%m-%d %H:%M} Beijing time.", flush=True)
        time.sleep(min(900, (resume - now).total_seconds()))


def gated_urlopen(request: urllib.request.Request, *, timeout: float):
    """Start the HTTP timeout only after the request can be sent."""
    request.deepseek_started_at = wait_for_offpeak(headroom_seconds=timeout)
    return urllib.request.urlopen(request, timeout=timeout)


if __name__ == "__main__":
    ready = wait_for_offpeak()
    print(f"DeepSeek off-peak window open at {ready:%Y-%m-%d %H:%M:%S} Beijing time.", flush=True)
