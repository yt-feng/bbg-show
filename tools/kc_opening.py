"""Select the live interview cover and the publisher credit for the body footer."""
from __future__ import annotations

import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kc_layout import reference_credit, source_publisher

SERIES = {"china", "weekend", "top-videos", "ark-invest", "speaker"}
DURATION_TAG = "kc-opening-v1="


def active_series(now=None):
    """Choose once per render batch using the production day, not the broadcast date."""
    start = os.getenv("KC_OPENING_FROM")
    zone = ZoneInfo("Asia/Shanghai")
    if not start or (now or datetime.now(zone)).astimezone(zone).date() < date.fromisoformat(start):
        return ""
    series = os.getenv("KC_OPENING_SERIES") or os.getenv("SHOW_TYPE") or "speaker"
    if series not in SERIES:
        raise ValueError("Invalid KC_OPENING_SERIES")
    return series


def configure(clip, series):
    publisher = clip.get("source_publisher") or source_publisher(os.getenv("KC_OPENING_URL"))
    if not publisher:
        if series in ("china", "weekend", "top-videos"):
            publisher = "彭博社"
        elif series == "ark-invest":
            publisher = "ARK Invest"
    return dict(clip, source_publisher=publisher, opening_series=series,
                opening_credit=reference_credit(publisher))
