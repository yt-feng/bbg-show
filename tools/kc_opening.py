"""Select the live interview cover and the publisher credit for the body footer."""
from __future__ import annotations

import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kc_layout import CAPTION_Y, COMMENT_Y, COVER_SECONDS, MAIN_Y, reference_credit, source_publisher

SERIES = {"china", "weekend", "top-videos", "ark-invest", "speaker"}
DURATION_TAG = "kc-opening-v1="
SHANGHAI = ZoneInfo("Asia/Shanghai")


def midpoint_cover_enabled(now=None):
    return (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI).date() >= date(2026, 12, 27)


def active_series(now=None):
    """Choose once per render batch using the production day, not the broadcast date."""
    start = os.getenv("KC_OPENING_FROM")
    if not start or (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI).date() < date.fromisoformat(start):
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


def poster_time(duration, overlays, face_times=()):
    """Find a complete interview frame near the middle, between timed inserts."""
    middle = duration / 2
    start = COVER_SECONDS if duration > COVER_SECONDS + .5 else 0
    events = {start, duration}
    layers = []
    for _, a, b, y in overlays:
        if y in (MAIN_Y, CAPTION_Y, COMMENT_Y) and b > start and a < duration:
            events.update((max(start, a), min(duration, b)))
            layers.append((a, b, y))

    # Stay inside a stable cue. Reuse face observations from the regular
    # framing pass so selecting a representative shot needs no extra scan.
    choices = []
    edges = sorted(events)
    for a, b in zip(edges, edges[1:]):
        visible = {y for left, right, y in layers if left < b and right > a}
        if MAIN_Y in visible or b - a < .12:
            continue
        pad = min(.25, (b - a) / 3)
        nearest = max(a + pad, min(middle, b - pad))
        faces = [t for t in face_times if a + pad <= t <= b - pad]
        for t in [nearest, *faces]:
            distance = abs(middle - t)
            choices.append(((distance > duration * .22, -len(visible),
                             t not in faces, distance), t))
    # For a short clip entirely covered by inserts, the poster renderer
    # still uses only the underlying interview, captions and commentary.
    return min(choices)[1] if choices else middle
