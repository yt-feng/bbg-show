#!/usr/bin/env python3
"""Select keynote guest speakers from a full Bloomberg show transcript."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from deepseek_api import DeepSeekAPIError, InvalidJSONResponse, request_deepseek_json


ANCHOR_OR_REPORTER_HINTS = {
    "yvonne man",
    "david ingles",
    "annabelle droulers",
    "stephen engle",
    "haidi stroud-watts",
    "paul allen",
    "anchor",
    "host",
    "reporter",
    "correspondent",
}


@dataclass
class Candidate:
    speaker: str
    context: str
    start: float
    end: float
    confidence: float
    importance: float
    reason: str

    @property
    def duration(self) -> float:
        return self.end - self.start


def format_time(seconds: float) -> str:
    minutes = int(seconds // 60)
    secs = seconds % 60
    return f"{minutes:02d}:{secs:05.2f}"


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def prompt_lines(segments: list[dict[str, Any]], start: float, end: float) -> str:
    lines: list[str] = []
    for seg in segments:
        seg_start = float(seg["start"])
        seg_end = float(seg["end"])
        if seg_end <= start or seg_start >= end:
            continue
        text = clean_text(str(seg.get("text", "")))
        if len(text) > 220:
            text = text[:217] + "..."
        lines.append(f"start={seg_start:.2f} end={seg_end:.2f} {text}")
    return "\n".join(lines)


def validate_candidates(result: dict[str, Any], start: float, end: float) -> None:
    """An invalid response must not mark an entire window as reviewed and empty."""
    if not isinstance(result.get("candidates"), list):
        raise InvalidJSONResponse("Expected a candidates list")
    for item in result["candidates"]:
        speaker = item.get("speaker") if isinstance(item, dict) else None
        if not isinstance(speaker, str) or clean_text(speaker).lower() in ("", "full name"):
            raise InvalidJSONResponse("Missing candidate name")
        for key in ("start", "end", "confidence", "importance"):
            value = item.get(key, 0.5) if key in ("confidence", "importance") else item.get(key)
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                raise InvalidJSONResponse(f"Expected a number for {key}") from None
            if isinstance(value, bool) or not math.isfinite(number):
                raise InvalidJSONResponse(f"Expected a finite number for {key}")
            if key in ("confidence", "importance") and not 0 <= number <= 1:
                raise InvalidJSONResponse(f"Expected {key} between 0 and 1")
        first, last = float(item["start"]), float(item["end"])
        if first < 0 or max(first, start) >= min(last, end):
            raise InvalidJSONResponse("Expected absolute times overlapping the transcript window")


def ask_deepseek(
    api_key: str, system_prompt: str, user_prompt: str, *, start: float, end: float, temperature: float,
) -> dict[str, Any]:
    try:
        return request_deepseek_json(
            api_key, system_prompt, user_prompt, temperature=temperature, stage="speakers",
            validate=lambda result: validate_candidates(result, start, end),
            json_retry_hints=(
                "The previous reply did not match the JSON format. Regenerate one compact object. "
                "Use numeric seconds copied from the transcript. Keep text short, avoid embedded "
                "quotation marks and separate all fields with commas.",
                "Return only the candidates object. For each entry use exactly speaker, context, "
                "start and end. Use a short role for context and decimal seconds for both times. "
                "Omit reason and scores. Return an empty list only if nobody qualifies.",
            ),
        )
    except DeepSeekAPIError as exc:
        raise SystemExit(str(exc)) from exc


def response_example(start: float, end: float) -> str:
    example = {"candidates": [{
        "speaker": "Full name", "context": "Role and organization",
        "start": round(start, 2), "end": round(end, 2),
        "confidence": 0.9, "importance": 0.8, "reason": "Brief selection rationale",
    }]}
    return (
        "Use absolute video seconds as JSON numbers. Copy start and end from the relevant "
        "transcript lines. Score confidence and importance from 0 to 1. Use real names only. Example format:\n" + json.dumps(example)
    )


def find_candidates_in_window(
    api_key: str,
    segments: list[dict[str, Any]],
    start: float,
    end: float,
) -> list[Candidate]:
    transcript = prompt_lines(segments, start, end)
    if not transcript:
        return []

    system_prompt = (
        "You are a Bloomberg TV segment producer. Identify substantive guest/keynote interview segments "
        "from an automatic transcript. Return strict JSON only."
    )
    user_prompt = f"""Transcript window in absolute seconds: {start:.2f} to {end:.2f}

{transcript}

Task:
Identify non-anchor guest/keynote speakers interviewed in this window.

Include:
- CEOs, founders, economists, strategists, analysts, portfolio managers, policymakers, academics.
- The full interview exchange, including host questions directly attached to the guest answers.

Exclude:
- Bloomberg anchors, hosts, reporters, correspondents, market-board updates, headlines, weather/traffic, teasers, and transitions.
- Segments shorter than 60 seconds.

Return JSON:
{response_example(start, end)}

If there are no real guest/keynote interview segments, return {{"candidates": []}}.
"""
    result = ask_deepseek(api_key, system_prompt, user_prompt, start=start, end=end, temperature=0.2)
    return parse_candidate_items(result, start, end, allow_editorial=False)


def parse_candidate_items(
    result: dict[str, Any],
    start: float,
    end: float,
    *,
    allow_editorial: bool,
) -> list[Candidate]:
    candidates: list[Candidate] = []
    for item in result.get("candidates", []):
        try:
            speaker = clean_text(str(item["speaker"]))
            context = clean_text(str(item.get("context", "")))
            cand_start = max(start, float(item["start"]))
            cand_end = min(end, float(item["end"]))
            confidence = float(item.get("confidence", 0.5))
            importance = float(item.get("importance", 0.5))
            reason = clean_text(str(item.get("reason", "")))
        except (KeyError, TypeError, ValueError):
            continue
        if not speaker or cand_end - cand_start < 60:
            continue
        if not allow_editorial and is_anchor_or_reporter(speaker, context):
            continue
        candidates.append(Candidate(speaker, context, cand_start, cand_end, confidence, importance, reason))
    return candidates


def find_editorial_candidates_in_window(
    api_key: str,
    segments: list[dict[str, Any]],
    start: float,
    end: float,
) -> list[Candidate]:
    transcript = prompt_lines(segments, start, end)
    if not transcript:
        return []

    system_prompt = (
        "You are a senior Bloomberg Weekend editor. The strict external-guest pass found no usable "
        "speaker. Identify substantive, non-sensitive interview or expert-explainer blocks suitable "
        "for short-video highlights. Return strict JSON only."
    )
    user_prompt = f"""Transcript window in absolute seconds: {start:.2f} to {end:.2f}

{transcript}

Fallback task:
Identify up to two strong business, technology, health, science, consumer, culture, or markets segments.

You may include:
- A named external guest even when their formal title is unclear.
- A named Bloomberg specialist, correspondent, or host when they conduct, recap, or deliver a substantive interview/explainer with specific facts and analysis.
- A recorded interview package containing meaningful answers from a CEO, founder, executive, academic, or subject-matter expert.

Exclude:
- Headline reads, market boards, teasers, ads, transitions, generic studio banter, and segments shorter than 90 seconds.
- Sensitive geopolitics or military material, including Trump, Iran, Ukraine, active wars, missiles, weapons, armed forces, and military operations.

Use the principal named on-air expert, reporter, interviewer, or guest as `speaker`; never use a generic label such as "Bloomberg" or "Weekend segment".

Return JSON:
{response_example(start, end)}

If this window has no suitable non-sensitive substantive segment, return {{"candidates": []}}.
"""
    result = ask_deepseek(api_key, system_prompt, user_prompt, start=start, end=end, temperature=0.1)
    return parse_candidate_items(result, start, end, allow_editorial=True)


def is_anchor_or_reporter(speaker: str, context: str) -> bool:
    text = f"{speaker} {context}".lower()
    return any(hint in text for hint in ANCHOR_OR_REPORTER_HINTS)


def normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def consolidate(candidates: list[Candidate]) -> list[Candidate]:
    grouped: dict[str, Candidate] = {}
    for cand in sorted(candidates, key=lambda item: (normalize_name(item.speaker), item.start)):
        key = normalize_name(cand.speaker)
        if not key:
            continue
        existing = grouped.get(key)
        if existing is None:
            grouped[key] = cand
            continue
        if cand.start <= existing.end + 180:
            existing.start = min(existing.start, cand.start)
            existing.end = max(existing.end, cand.end)
            existing.confidence = max(existing.confidence, cand.confidence)
            existing.importance = max(existing.importance, cand.importance)
            if len(cand.context) > len(existing.context):
                existing.context = cand.context
            if cand.reason and cand.reason not in existing.reason:
                existing.reason = clean_text(f"{existing.reason}; {cand.reason}".strip("; "))
        elif score(cand) > score(existing):
            grouped[key] = cand
    return list(grouped.values())


def score(candidate: Candidate) -> float:
    duration_score = min(candidate.duration / 600.0, 1.0)
    return candidate.importance * 2.0 + candidate.confidence + duration_score


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transcript", type=Path, required=True)
    parser.add_argument("--show-date", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-speakers", type=int, default=3)
    parser.add_argument("--window-seconds", type=int, default=720)
    parser.add_argument("--overlap-seconds", type=int, default=90)
    parser.add_argument(
        "--allow-empty",
        action="store_true",
        help="Write an empty successful selection instead of exiting with an error.",
    )
    args = parser.parse_args()

    if args.max_speakers < 1:
        raise SystemExit("--max-speakers must be at least 1")

    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("DEEPSEEK_API_KEY is required")

    data = json.loads(args.transcript.read_text(encoding="utf-8"))
    segments = data.get("segments", [])
    if not segments:
        raise SystemExit("No transcript segments found")

    duration = max(float(seg["end"]) for seg in segments)
    candidates: list[Candidate] = []
    start = 0.0
    while start < duration:
        end = min(duration, start + args.window_seconds)
        print(f"Selecting speakers in {format_time(start)}-{format_time(end)}", flush=True)
        candidates.extend(find_candidates_in_window(api_key, segments, start, end))
        if end >= duration:
            break
        start = max(0.0, end - args.overlap_seconds)

    selected = sorted(consolidate(candidates), key=score, reverse=True)[: args.max_speakers]
    selection_mode = "guest"
    if not selected:
        print(
            "Strict guest selection returned no candidates; trying substantive editorial fallback",
            flush=True,
        )
        editorial_candidates: list[Candidate] = []
        start = 0.0
        while start < duration:
            end = min(duration, start + args.window_seconds)
            print(f"Fallback selection in {format_time(start)}-{format_time(end)}", flush=True)
            editorial_candidates.extend(
                find_editorial_candidates_in_window(api_key, segments, start, end)
            )
            if end >= duration:
                break
            start = max(0.0, end - args.overlap_seconds)
        selected = sorted(
            consolidate(editorial_candidates),
            key=score,
            reverse=True,
        )[: args.max_speakers]
        selection_mode = "editorial_fallback" if selected else "none"
    payload = {
        "show_date": args.show_date,
        "source_transcript": str(args.transcript),
        "max_speakers": args.max_speakers,
        "selection_status": "selected" if selected else "no_eligible_speakers",
        "selection_mode": selection_mode,
        "speakers": [
            {
                "speaker": item.speaker,
                "speaker_context": item.context,
                "segment_start": round(item.start, 2),
                "segment_end": round(item.end, 2),
                "duration": round(item.duration, 2),
                "confidence": item.confidence,
                "importance": item.importance,
                "score": round(score(item), 3),
                "reason": item.reason,
            }
            for item in selected
        ],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Selected {len(selected)} speaker(s): {args.out}", flush=True)
    for item in selected:
        print(f"  {item.speaker}: {format_time(item.start)}-{format_time(item.end)} {item.context}", flush=True)

    if not selected and not args.allow_empty:
        raise SystemExit("No keynote speakers selected")


if __name__ == "__main__":
    main()
