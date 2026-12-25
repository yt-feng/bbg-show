"""Report provider usage from a GitHub Actions job or combined gh run view --log output."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Iterable
from deepseek_window import BEIJING, next_offpeak

MARKER = "BBG_DEEPSEEK_USAGE_V1 "
STAGES = {
    "other", "speakers", "clip_selection", "topic_filter", "subtitles.translate", "subtitles.review",
    "title.initial", "title.query", "title.entities", "title.candidates", "title.judge", "title.repair",
    "kc.plan", "kc.facts", "kc.draft", "kc.review", "kc.repair", "kc.recover",
}
MODELS = {"other", "deepseek-v4-flash", "deepseek-flash", "deepseek-v4-pro"}
METRICS = ("input", "output", "cached", "reasoning")
# RMB per million tokens, off-peak (cache hit, cache miss, completion).
# https://api-docs.deepseek.com/zh-cn/quick_start/pricing/ on 2026-12-25.
OFF_PEAK = {"deepseek-v4-pro": (.15, 4.5, 13.5), "deepseek-flash": (.02, 1, 4),
            "deepseek-v4-flash": (.02, 1, 4)}
SEARCH_RMB = 5 / 1000


def _job_file() -> Path | None:
    root = Path(os.getenv("RUNNER_TEMP", ""))
    if os.getenv("GITHUB_ACTIONS") != "true" or not root.is_absolute():
        return None
    scope = [os.getenv(key, "") for key in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_JOB")]
    key = hashlib.sha256(json.dumps(scope).encode()).hexdigest()[:20]
    return root / f"bbg-deepseek-usage-{key}.jsonl"


def _append(*, started_at: datetime | None, **event) -> None:
    path = _job_file()
    if path is None:
        return
    event["at"] = (started_at or datetime.now(BEIJING)).astimezone(BEIJING).isoformat(timespec="seconds")
    line = json.dumps(event, separators=(",", ":")) + "\n"
    try:
        # One O_APPEND write per small event, even across planner subprocesses.
        with path.open("ab", buffering=0) as out:
            out.write(line.encode())
    except OSError:
        pass


def _count(value) -> int | None:
    return value if type(value) is int and 0 <= value < 10**9 else None


def record_usage(stage: str, model: str, usage: dict | None, *, retry: bool = False,
                 started_at: datetime | None = None) -> None:
    data = usage if isinstance(usage, dict) else {}
    details = data.get("completion_tokens_details")
    prompt, output = _count(data.get("prompt_tokens")), _count(data.get("completion_tokens"))
    cached = _count(data.get("prompt_cache_hit_tokens"))
    if cached is None and isinstance(data.get("prompt_tokens_details"), dict):
        cached = _count(data["prompt_tokens_details"].get("cached_tokens"))
    reasoning = _count(details.get("reasoning_tokens")) if isinstance(details, dict) else None
    _append(started_at=started_at, stage=stage if stage in STAGES else "other", model=model if model in MODELS else "other",
            retry=bool(retry), input=prompt, output=output,
            cached=cached if prompt is not None and cached is not None and cached <= prompt else None,
            reasoning=reasoning if output is not None and reasoning is not None and reasoning <= output else None)


def record_search(*, started_at: datetime | None = None) -> None:
    _append(started_at=started_at, stage="search", model="Search")


def _events(lines: Iterable[str], from_logs: bool):
    for line in lines:
        raw = line.partition(MARKER)[2] if from_logs else line
        if not raw or len(raw) > 512:
            continue
        try:
            event = json.loads(raw)
            at = datetime.fromisoformat(event["at"])
            if at.utcoffset() != BEIJING.utcoffset(at) or event["at"] != at.isoformat(timespec="seconds"):
                continue
            if event["stage"] == "search" and event["model"] == "Search":
                if set(event) != {"at", "stage", "model"}:
                    continue
            elif (set(event) != {"at", "stage", "model", "retry", *METRICS}
                  or event["stage"] not in STAGES or event["model"] not in MODELS
                  or type(event["retry"]) is not bool
                  or any(event[k] is not None and _count(event[k]) is None for k in METRICS)):
                continue
        except (KeyError, ValueError, TypeError, OverflowError):
            continue
        yield at, event


def estimated_rmb(event: dict, peak: bool) -> float | None:
    if event["stage"] == "search":
        return SEARCH_RMB
    rates = OFF_PEAK.get(event["model"])
    hits, prompt, output = event["cached"], event["input"], event["output"]
    if not rates or None in (hits, prompt, output) or hits > prompt:
        return None
    tokens_cost = hits * rates[0] + (prompt - hits) * rates[1] + output * rates[2]
    return tokens_cost * (2 if peak else 1) / 1_000_000


def _metrics(rows: list[dict]) -> str:
    def total(key: str) -> str:
        values = [row[key] for row in rows if row[key] is not None]
        if not values:
            return "—"
        return ("" if len(values) == len(rows) else "≥") + f"{sum(values):,}"

    unknown = sum(row["input"] is None or row["output"] is None for row in rows)
    return (f"{len(rows)} | {sum(row['retry'] for row in rows)} | {unknown} | "
            f"{total('input')} | {total('cached')} | {total('output')} | {total('reasoning')}")


def report(lines: Iterable[str], *, from_logs: bool = False) -> str:
    groups = defaultdict(list)
    chats = []
    timestamps = []
    for at, event in _events(lines, from_logs):
        if not from_logs:
            # Emit only in the summary step, even when a parent captured a worker's stdout.
            print(MARKER + json.dumps(event, separators=(",", ":")))
        peak = next_offpeak(at) > at
        timestamps.append(at)
        groups[(at.date(), "可能高峰" if peak else "谷", event["stage"], event["model"])].append(event)
        if event["stage"] != "search":
            chats.append(event)
    if not groups:
        return "### DeepSeek 用量\n\n未找到用量记录。\n"

    known = [row[k] for row in chats for k in ("input", "output") if row[k] is not None]
    total = ("≥" if len(known) < 2 * len(chats) else "") + f"{sum(known):,}" if known else "—"
    result = [
        "### DeepSeek 用量", "",
        f"北京时间 {min(timestamps):%Y-%m-%d %H:%M} 至 {max(timestamps):%Y-%m-%d %H:%M}。"
        f"对话共 {total} tokens，Search 成功 {len(timestamps) - len(chats)} 次。", "",
        "| 北京日期 | 时段 | 阶段 | 模型 | 响应 | 其中重试 | 计量不全 | 输入 | 其中缓存命中 | 输出 | 其中推理 | 估算元 |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    costs = []
    for (day, period, stage, model), rows in sorted(groups.items()):
        counts = _metrics(rows) if stage != "search" else f"{len(rows)} | — | — | — | — | — | —"
        amounts = [estimated_rmb(row, period == "可能高峰") for row in rows]
        price = "—" if None in amounts else f"{sum(amounts):.4f}"
        costs.extend(amounts)
        result.append(f"| {day} | {period} | {stage} | {model} | {counts} | {price} |")
    price = "—" if None in costs else f"{sum(costs):.4f}"
    result.extend([
        f"| 合计 | | 对话 | | {_metrics(chats)} | |", "",
        f"含 Search 的费用估算（元） {price}。采用 [2026-12-25 公开单价](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)，实际费用以账单为准。",
        "按请求发起的北京时间统计。周一至周五 09:00–12:00、14:00–18:00 为可能高峰，已排除已登记的法定节假日。",
        "缓存命中和推理已分别计入输入和输出。— 表示未知或不适用，≥ 表示仅部分响应有数据。"
        "Search 仅统计成功调用，单独计数。", "",
    ])
    return "\n".join(result)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-logs", action="store_true", help="Read combined Actions logs from stdin")
    if parser.parse_args().from_logs:
        print(report(sys.stdin, from_logs=True))
        return
    path = _job_file()
    try:
        lines = path.read_text(encoding="utf-8").splitlines() if path else []
    except (OSError, UnicodeError):
        lines = []
    summary = report(lines)
    print(summary)
    if path and os.getenv("GITHUB_STEP_SUMMARY"):
        try:
            with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as out:
                out.write(summary + "\n")
        except OSError:
            pass


if __name__ == "__main__":
    main()
