#!/usr/bin/env python3
"""Resolve the Bloomberg show URL for a Beijing-date run."""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from china_show_official import find_official_episode
from china_show_segments import select_segment
from download_bloomberg_video import extract_url_bound_asset_ids
from top_video_sources import load_processed_source_keys
from trump_filter import is_trump_related
from weekend_processed_shows import (
    WeekendProcessedShowsError,
    load_processed_shows,
    processed_show_dates,
)


SHOW_CHINA = "china"
SHOW_WEEKEND = "weekend"
SHOW_AUTO = "auto"
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WEEKEND_BACKLOG = REPO_ROOT / "tools" / "bloomberg_weekend_backlog.json"
DEFAULT_RENDERED_ROOT = REPO_ROOT / "rendered-clips"
CHINA_SERIES_URL = "https://www.bloomberg.com/btv/series/the-china-show"
AFTERNOON_SCHEDULE_HOURS = {"15 5 * * 1-5": 5, "15 7 * * 1-5": 7}
UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
PROBE_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)


class ChinaShowNotPublished(SystemExit):
    """The series is readable but no episode is published for the date."""

    def __init__(self, message: str, listing: str = ""):
        super().__init__(message)
        self.listing = listing


def default_show_date() -> str:
    now_bj = datetime.now(ZoneInfo("Asia/Shanghai"))
    return (now_bj.date() - timedelta(days=1)).isoformat()


def current_weekday_show_date() -> str:
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    if today.weekday() >= 5:
        raise SystemExit("--current-weekday is only valid Monday through Friday in Asia/Shanghai")
    return today.isoformat()


def latest_slot_date(run_created_at: str, *, hour: int, minute: int, weekdays: tuple[int, ...]) -> date:
    """Resolve the most recent matching UTC slot even if the runner starts a day later."""
    try:
        created = datetime.strptime(run_created_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise SystemExit("Invalid GitHub workflow creation time") from None
    slot = created.replace(hour=hour, minute=minute, second=0)
    if slot > created:
        slot -= timedelta(days=1)
    while slot.weekday() not in weekdays:
        slot -= timedelta(days=1)
    return slot.astimezone(ZoneInfo("Asia/Shanghai")).date()


def scheduled_weekday_show_date(schedule: str, run_created_at: str) -> str:
    hour = AFTERNOON_SCHEDULE_HOURS.get(schedule)
    if hour is None:
        raise SystemExit("Unrecognized China Show afternoon schedule")
    return latest_slot_date(run_created_at, hour=hour, minute=15, weekdays=(0, 1, 2, 3, 4)).isoformat()


def scheduled_weekend_show_date(run_created_at: str) -> str:
    delivery_date = latest_slot_date(run_created_at, hour=1, minute=17, weekdays=(6, 0))
    return (delivery_date - timedelta(days=1)).isoformat()


def resolve_show_type(show_date: str, show_type: str, url: str = "") -> str:
    requested = show_type.strip().lower() or SHOW_AUTO
    if requested not in {SHOW_AUTO, SHOW_CHINA, SHOW_WEEKEND}:
        raise SystemExit(f"Unknown show type: {show_type!r}. Expected auto, china, or weekend.")

    if requested != SHOW_AUTO:
        return requested

    lowered_url = url.lower()
    if "bloomberg-this-weekend" in lowered_url:
        return SHOW_WEEKEND
    if "the-china-show" in lowered_url:
        return SHOW_CHINA

    weekday = datetime.strptime(show_date, "%Y-%m-%d").date().weekday()
    return SHOW_WEEKEND if weekday >= 5 else SHOW_CHINA


def build_china_url(show_date: str) -> str:
    year_s, month_s, day_s = show_date.split("-")
    year = int(year_s)
    month = int(month_s)
    day = int(day_s)
    return (
        f"https://www.bloomberg.com/news/videos/{show_date}/"
        f"the-china-show-{month}-{day}-{year}-video"
    )


def build_weekend_url(show_date: str) -> str:
    year_s, month_s, day_s = show_date.split("-")
    year = int(year_s)
    month = int(month_s)
    return (
        f"https://www.bloomberg.com/news/videos/{show_date}/"
        f"bloomberg-this-weekend-{month}-{day_s}-{year}-video"
    )


def build_url(show_date: str, show_type: str) -> str:
    if show_type == SHOW_WEEKEND:
        return build_weekend_url(show_date)
    return build_china_url(show_date)


def bloomberg_brp_url(url: str) -> str:
    parsed = urlsplit(url)
    return parsed._replace(scheme="https", netloc="brp-prod-bcc.bloomberg.com").geturl()


def fetch_show_page(url: str, timeout: int) -> str:
    """Fetch public episode metadata with bounded retries and no browser setup."""
    timeout = max(3, timeout)
    proc = subprocess.run(
        [
            "curl", "-sS", "--fail", "--location",
            "--max-time", str(timeout), "--connect-timeout", str(min(timeout, 5)),
            "--retry", "1", "--retry-delay", "1",
            "-A", PROBE_UA,
            bloomberg_brp_url(url),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=2 * timeout + 5,
    )
    if proc.returncode:
        raise RuntimeError((proc.stderr or f"curl exited {proc.returncode}").strip())
    return proc.stdout


def china_episode_urls(content: str, show_date: str) -> list[str]:
    """Read published paths, including Bloomberg's nonstandard slug dates.

    The publication-date directory is authoritative. The slug can use a short
    year or even a different month, as on 2026-10-27.
    """
    parse_date(show_date)
    normalized = html.unescape(content).replace("\\/", "/")
    normalized = normalized.replace("\\u002F", "/").replace("\\u002f", "/")
    pattern = rf"/news/videos/{re.escape(show_date)}/the-china-show-[a-zA-Z0-9-]+-video(?=[\s\"'<>?#\\\\]|$)"
    paths = dict.fromkeys(re.findall(pattern, normalized))
    return [f"https://www.bloomberg.com{path}" for path in paths]


def resolve_china_url(show_date: str, timeout: int = 12) -> str:
    """Prefer the official series listing; never guess a neighbouring episode."""
    series_available = False
    try:
        content = fetch_show_page(CHINA_SERIES_URL, timeout)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"China Show series lookup unavailable: {exc}", flush=True)
    else:
        # An empty response or challenge page cannot prove non-publication.
        listing = content
        series_available = bool(re.search(r"the-china-show-[a-zA-Z0-9-]+-video", content))
        urls = china_episode_urls(content, show_date)
        if len(urls) == 1:
            print(f"China Show {show_date}: resolved from official series", flush=True)
            return urls[0]
        if len(urls) > 1:
            raise SystemExit(f"Multiple China Show URLs published for {show_date}; use --url to select an episode.")
        print(f"China Show {show_date}: not present in current series listing; checking date URLs", flush=True)

    long_url = build_china_url(show_date)
    day = parse_date(show_date)
    year = day.year
    short_url = long_url.removesuffix(f"{year}-video") + f"{year % 100:02d}-video"
    # Recent episodes also use zero-padded days (for example 11-03-2026).
    padded_url = (
        f"https://www.bloomberg.com/news/videos/{show_date}/"
        f"the-china-show-{day.month}-{day.day:02d}-{year}-video"
    )
    padded_short_url = padded_url.removesuffix(f"{year}-video") + f"{year % 100:02d}-video"
    candidates = list(dict.fromkeys((long_url, short_url, padded_url, padded_short_url)))
    unpublished_candidates = 0
    for url in candidates:
        try:
            content = fetch_show_page(url, timeout)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            print(f"China Show candidate {url}: {exc}", flush=True)
            if re.search(r"\b(?:HTTP(?: Error)?\s+|error:\s*)(?:404|410)\b", str(exc), re.IGNORECASE):
                unpublished_candidates += 1
            continue
        # HTTP 200 alone can expose only recommendations or a stale player.
        if len(extract_url_bound_asset_ids({"html": content}, url)) == 1:
            return url
        print(f"China Show candidate {url}: no unique video bound to this URL", flush=True)
    message = f"No verified China Show URL found for {show_date}; retry after publication or provide --url."
    if series_available and unpublished_candidates == len(candidates):
        raise ChinaShowNotPublished(message, listing)
    raise SystemExit(message)


def verified_interview(listing: str, day: str, root: Path, timeout: int) -> tuple[str, str] | None:
    """A prior day's official interview can rescue a missing episode after publication closes."""
    if day > default_show_date():
        return None
    top = root / "top-videos"
    try:
        processed = load_processed_source_keys(top / "processed_sources.json", top)
        segment = select_segment(listing, day, processed)
        if segment:
            url, asset = segment
            content = fetch_show_page(url, timeout)
            if extract_url_bound_asset_ids({"html": content}, url) == [asset]:
                return segment
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
        print("Official interview could not be verified.", flush=True)
    return None


def parse_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def load_weekend_backlog(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []

    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        raw_items = raw.get("videos", [])
    elif isinstance(raw, list):
        raw_items = raw
    else:
        raise SystemExit(f"Unsupported weekend backlog format in {path}")

    items: list[dict[str, str]] = []
    for entry in raw_items:
        if isinstance(entry, str):
            item = {"date": entry}
        elif isinstance(entry, dict):
            item = {str(key): str(value) for key, value in entry.items() if value is not None}
        else:
            raise SystemExit(f"Unsupported weekend backlog entry in {path}: {entry!r}")

        date_value = item.get("date", "").strip()
        if not date_value:
            raise SystemExit(f"Weekend backlog entry missing date in {path}: {entry!r}")
        parse_date(date_value)
        item["date"] = date_value
        items.append(item)

    items.sort(key=lambda item: item["date"])
    return items


def has_rendered_mp4(rendered_root: Path, show_date: str) -> bool:
    # ARK outputs share the date directory but live under ark-invest/.
    return any(path.is_file() and path.stat().st_size > 0 for path in (rendered_root / show_date).glob("*.mp4"))


def has_rendered_china_clips(rendered_root: Path, show_date: str) -> bool:
    return has_rendered_mp4(rendered_root, show_date)


def probe_weekend_url(show_date: str, timeout: int) -> tuple[bool, str]:
    url = build_weekend_url(show_date)
    brp_url = bloomberg_brp_url(url)
    curl_cmd = [
        "curl",
        "-sS",
        "--fail",
        "--location",
        "--max-time",
        str(max(3, timeout)),
        "--connect-timeout",
        str(max(2, min(timeout, 5))),
        "-A",
        PROBE_UA,
        "-H",
        "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        brp_url,
    ]
    curl_error = ""
    try:
        proc = subprocess.run(
            curl_cmd,
            check=False,
            capture_output=True,
            text=True,
            timeout=max(8, timeout + 5),
        )
        if proc.returncode == 0:
            return classify_weekend_probe_content(proc.stdout)
        curl_error = (proc.stderr or proc.stdout or f"curl exited {proc.returncode}").strip()
        permanent_status = re.search(r"\b(?:HTTP Error |error:\s*)(404|410)\b", curl_error, re.IGNORECASE)
        if permanent_status:
            return False, f"HTTP {permanent_status.group(1)}"
        return False, curl_error or f"curl exited {proc.returncode}"
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)


def classify_weekend_probe_content(content: str, status: int = 200) -> tuple[bool, str]:
    if status >= 400:
        return False, f"HTTP {status}"
    if "bloomberg-this-weekend" not in content.lower():
        return False, "not a Bloomberg Weekend page"
    if not UUID_RE.search(content) and "media-manifest" not in content and ".m3u8" not in content:
        return False, "no video asset marker"
    return True, "available"


def permanent_weekend_probe_failure(reason: str) -> bool:
    return bool(re.search(r"\bHTTP\s+(?:404|410)\b", reason, flags=re.IGNORECASE))


def iter_older_weekend_items(start_date: date, days: int, seen_dates: set[str]) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    current = start_date
    earliest = start_date - timedelta(days=max(0, days))
    while current >= earliest:
        show_date = current.isoformat()
        if current.weekday() >= 5 and show_date not in seen_dates:
            items.append(
                {
                    "date": show_date,
                    "title": f"Bloomberg This Weekend {current.month}/{current.day:02d}/{current.year}",
                    "source": "weekend-history",
                }
            )
        current -= timedelta(days=1)
    return items


def weekend_candidate_items(
    backlog_path: Path,
    cutoff_date: str,
    history_days: int,
    excluded_dates: set[str] | None = None,
) -> list[dict[str, str]]:
    cutoff = parse_date(cutoff_date)
    excluded_dates = excluded_dates or set()
    backlog = [
        item
        for item in load_weekend_backlog(backlog_path)
        if (
            parse_date(item["date"]) <= cutoff
            and item["date"] not in excluded_dates
            and not is_trump_related(item)
        )
    ]
    for item in backlog:
        item.setdefault("source", "weekend-backlog")

    seen_dates = {item["date"] for item in backlog} | excluded_dates
    if backlog:
        oldest = min(parse_date(item["date"]) for item in backlog)
        history_start = oldest - timedelta(days=1)
    else:
        history_start = cutoff

    return backlog + iter_older_weekend_items(history_start, history_days, seen_dates)


def choose_weekend_backlog_item(
    backlog_path: Path,
    rendered_root: Path,
    cutoff_date: str,
    history_days: int,
    probe_timeout: int,
    probe_availability: bool,
    max_history_probes: int,
    processed_dates: set[str] | None = None,
    current_only: bool = False,
) -> dict[str, str] | None:
    processed_dates = processed_dates or set()
    current_date = parse_date(cutoff_date)
    current_show_date = current_date.isoformat()

    if current_show_date in processed_dates:
        print(f"Skipping Weekend current candidate {current_show_date}: terminal state already recorded", flush=True)
    elif has_rendered_mp4(rendered_root, current_show_date):
        print(f"Skipping Weekend current candidate {current_show_date}: rendered MP4 already exists", flush=True)
    else:
        current_item = {
            "date": current_show_date,
            "title": f"Bloomberg This Weekend {current_date.month}/{current_date.day:02d}/{current_date.year}",
            "source": "weekend-current",
        }
        if not probe_availability:
            return current_item
        available, reason = probe_weekend_url(current_show_date, probe_timeout)
        print(f"Weekend current candidate {current_show_date}: {reason}", flush=True)
        if available or (current_only and not permanent_weekend_probe_failure(reason)):
            return current_item

    if current_only:
        return None

    history_probes = 0
    for item in weekend_candidate_items(
        backlog_path,
        cutoff_date,
        history_days,
        excluded_dates={current_show_date},
    ):
        if item["date"] in processed_dates:
            print(f"Skipping Weekend candidate {item['date']}: terminal state already recorded", flush=True)
            continue
        if has_rendered_mp4(rendered_root, item["date"]):
            print(f"Skipping Weekend candidate {item['date']}: rendered MP4 already exists", flush=True)
            continue
        source = item.get("source")
        if probe_availability and source == "weekend-backlog":
            available, reason = probe_weekend_url(item["date"], probe_timeout)
            print(f"Weekend configured backlog candidate {item['date']}: {reason}", flush=True)
            if available:
                return item
            if permanent_weekend_probe_failure(reason):
                print(
                    f"Skipping Weekend configured backlog candidate {item['date']}: permanently unavailable",
                    flush=True,
                )
                continue
            print(
                f"Weekend configured backlog probe for {item['date']} was inconclusive; "
                "letting the full downloader verify it.",
                flush=True,
            )
            return item

        if probe_availability and source == "weekend-history":
            if history_probes >= max_history_probes:
                print(f"Weekend history probe cap reached ({max_history_probes}); stopping scan.", flush=True)
                break
            history_probes += 1
            available, reason = probe_weekend_url(item["date"], probe_timeout)
            print(f"Weekend candidate {item['date']}: {reason}", flush=True)
            if not available:
                continue
        return item
    return None


def append_env(path: Path, values: dict[str, str]) -> None:
    with path.open("a", encoding="utf-8") as fh:
        for key, value in values.items():
            fh.write(f"{key}={value}\n")


def activate_interview(metadata: Path, github_env: Path) -> None:
    values = json.loads(metadata.read_text(encoding="utf-8"))
    day = parse_date(values["SHOW_DATE"]).isoformat()
    url = values.get("SHOW_INTERVIEW_URL", "")
    if (values.get("SHOW_TYPE") != SHOW_CHINA or values.get("SHOW_RESOLUTION_SOURCE") != "bloomberg-television-youtube"
            or not re.fullmatch(rf"https://www\.bloomberg\.com/news/videos/{day}/[a-z0-9-]+-video", url)
            or not UUID_RE.fullmatch(values.get("SHOW_INTERVIEW_ASSET", ""))):
        raise SystemExit("No verified Bloomberg interview for this broadcast")
    updates = {"SHOW_URL": url, "SHOW_RESOLUTION_SOURCE": "bloomberg-interview"}
    values.update(updates)
    metadata.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")
    append_env(github_env, updates)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--show-date", default="", help="YYYY-MM-DD. Defaults to yesterday in Asia/Shanghai.")
    parser.add_argument("--current-weekday", action="store_true", help="Afternoon catch-up: resolve today's China Show in Asia/Shanghai.")
    parser.add_argument("--weekend-catch-up", action="store_true", help="09:17 Beijing catch-up: check only the Weekend episode due for delivery.")
    parser.add_argument("--weekday-schedule", default="", help="GitHub cron for an afternoon catch-up.")
    parser.add_argument("--run-created-at", default="", help="UTC creation time of the original scheduled GitHub run.")
    parser.add_argument(
        "--show-type",
        choices=[SHOW_AUTO, SHOW_CHINA, SHOW_WEEKEND],
        default=SHOW_AUTO,
        help="auto chooses China Show on Mon-Fri show dates and Bloomberg Weekend on Sat-Sun show dates.",
    )
    parser.add_argument("--url", default="", help="Override Bloomberg video URL.")
    parser.add_argument("--activate-interview", action="store_true", help="Use the verified interview when the full upload fails.")
    parser.add_argument("--china-probe-timeout", type=int, default=12, help="Seconds per China Show metadata request.")
    parser.add_argument(
        "--allow-unpublished", action="store_true",
        help="Scheduled polling: record an unpublished episode as pending for a later run.",
    )
    parser.add_argument(
        "--weekend-backlog",
        type=Path,
        default=DEFAULT_WEEKEND_BACKLOG,
        help="JSON list of Bloomberg Weekend dates to drain from oldest unrendered date.",
    )
    parser.add_argument(
        "--rendered-root",
        type=Path,
        default=DEFAULT_RENDERED_ROOT,
        help="Rendered clips root used to skip already processed backlog dates.",
    )
    parser.add_argument(
        "--weekend-processed-shows",
        type=Path,
        default=None,
        help=(
            "Strict terminal-state ledger for Weekend shows. "
            "Defaults to <rendered-root>/weekend/processed_shows.json."
        ),
    )
    parser.add_argument(
        "--weekend-history-days",
        type=int,
        default=730,
        help="After configured backlog dates are done, scan this many older days for Weekend shows.",
    )
    parser.add_argument(
        "--weekend-probe-timeout",
        type=int,
        default=8,
        help="Seconds per quick BRP availability probe for generated older Weekend candidates.",
    )
    parser.add_argument(
        "--weekend-max-history-probes",
        type=int,
        default=24,
        help="Maximum generated older Weekend dates to probe after configured backlog dates are done.",
    )
    parser.add_argument(
        "--no-weekend-availability-probe",
        action="store_true",
        help="Disable quick BRP availability probes for auto Weekend selection.",
    )
    parser.add_argument("--github-env", type=Path, default=None)
    parser.add_argument("--metadata", type=Path, default=None)
    args = parser.parse_args()

    if args.activate_interview:
        if not args.metadata or not args.github_env:
            parser.error("--activate-interview requires --metadata and --github-env")
        activate_interview(args.metadata, args.github_env)
        return

    explicit_show_date = bool(args.show_date.strip())
    explicit_url = bool(args.url.strip())
    if args.current_weekday and (explicit_show_date or explicit_url or args.show_type != SHOW_AUTO):
        raise SystemExit("--current-weekday cannot be combined with explicit show settings")
    if args.weekend_catch_up:
        if args.current_weekday or args.weekday_schedule or explicit_show_date or explicit_url or args.show_type != SHOW_AUTO:
            parser.error("--weekend-catch-up cannot be combined with other show settings")
        if not args.run_created_at:
            parser.error("--weekend-catch-up requires the run creation time")
        fallback_show_date = scheduled_weekend_show_date(args.run_created_at)
    elif args.weekday_schedule or args.run_created_at:
        if not (args.current_weekday and args.weekday_schedule and args.run_created_at):
            parser.error("Scheduled weekday selection requires the afternoon cron and the run creation time")
        fallback_show_date = scheduled_weekday_show_date(args.weekday_schedule, args.run_created_at)
    elif args.current_weekday:
        fallback_show_date = current_weekday_show_date()
    else:
        fallback_show_date = default_show_date()
    show_date = args.show_date.strip() or fallback_show_date
    show_type = resolve_show_type(show_date, args.show_type, args.url)
    resolution_source = "explicit" if explicit_show_date or explicit_url else "default"
    if args.current_weekday:
        resolution_source = "current-weekday"
    backlog_title = ""
    backlog_duration = ""
    skip_show = False
    segment = None
    skip_reason = ""
    show_status = "ready"

    if (
        show_type == SHOW_CHINA
        and not explicit_show_date
        and not explicit_url
        and has_rendered_china_clips(args.rendered_root, show_date)
    ):
        skip_show = True
        show_status = "already-rendered"
        skip_reason = f"Rendered clips already exist for {show_date}; skipping duplicate run."

    if show_type == SHOW_WEEKEND and not explicit_show_date and not explicit_url:
        processed_shows_path = (
            args.weekend_processed_shows
            if args.weekend_processed_shows is not None
            else args.rendered_root / "weekend" / "processed_shows.json"
        )
        try:
            weekend_ledger = load_processed_shows(processed_shows_path)
        except WeekendProcessedShowsError as exc:
            raise SystemExit(str(exc)) from exc
        processed_dates = processed_show_dates(weekend_ledger)
        backlog_item = choose_weekend_backlog_item(
            args.weekend_backlog,
            args.rendered_root,
            cutoff_date=fallback_show_date,
            history_days=args.weekend_history_days,
            probe_timeout=args.weekend_probe_timeout,
            probe_availability=not args.no_weekend_availability_probe,
            max_history_probes=args.weekend_max_history_probes,
            processed_dates=processed_dates,
            current_only=args.weekend_catch_up,
        )
        if backlog_item:
            show_date = backlog_item["date"]
            resolution_source = backlog_item.get("source", "weekend-backlog")
            backlog_title = backlog_item.get("title", "")
            backlog_duration = backlog_item.get("duration", "")
        elif args.weekend_catch_up:
            skip_show = True
            if show_date in processed_dates or has_rendered_mp4(args.rendered_root, show_date):
                show_status = "already-processed"
                skip_reason = f"Bloomberg Weekend {show_date} has already been processed."
            else:
                show_status = "pending-publication"
                skip_reason = f"Bloomberg Weekend {show_date} is not available yet."
        else:
            skip_show = True
            show_status = "no-available-weekend"
            skip_reason = (
                "No unprocessed available Bloomberg Weekend show was found in the current date, "
                "configured backlog, or older weekend scan."
            )

    if explicit_url:
        url = args.url.strip()
    elif show_type == SHOW_CHINA and not skip_show:
        try:
            url = resolve_china_url(show_date, args.china_probe_timeout)
        except ChinaShowNotPublished as exc:
            # A readable series with only 404/410 candidates may still have a
            # complete, same-date broadcast on Bloomberg Television's channel.
            # Never use this path for a network error or ambiguous Bloomberg asset.
            url = find_official_episode(show_date, args.china_probe_timeout)
            segment = verified_interview(exc.listing, show_date, args.rendered_root, args.china_probe_timeout)
            if url:
                resolution_source = "bloomberg-television-youtube"
                print(f"China Show {show_date}: verified full episode on Bloomberg Television", flush=True)
            elif segment:
                url = segment[0]
                resolution_source = "bloomberg-interview"
                print(f"China Show {show_date}: using a verified interview from the official series", flush=True)
            elif not args.allow_unpublished:
                raise
            else:
                skip_show = True
                show_status = "pending-publication"
                skip_reason = f"{exc} No clips were generated; the next scheduled run will check again."
    else:
        url = build_url(show_date, show_type)
    output_dir = f"rendered-clips/{show_date}"

    values = {
        "SHOW_DATE": show_date,
        "SHOW_TYPE": show_type,
        "SHOW_URL": url,
        "OUTPUT_DIR": output_dir,
        "SHOW_RESOLUTION_SOURCE": resolution_source,
        "SKIP_SHOW": "true" if skip_show else "false",
        "SHOW_STATUS": show_status,
    }
    if backlog_title:
        values["SHOW_BACKLOG_TITLE"] = backlog_title
    if segment:
        values["SHOW_INTERVIEW_URL"], values["SHOW_INTERVIEW_ASSET"] = segment
    if backlog_duration:
        values["SHOW_BACKLOG_DURATION"] = backlog_duration
    if skip_reason:
        values["SHOW_SKIP_REASON"] = skip_reason

    print(f"SHOW_DATE={show_date}", flush=True)
    print(f"SHOW_TYPE={show_type}", flush=True)
    print(f"SHOW_URL={url}", flush=True)
    print(f"OUTPUT_DIR={output_dir}", flush=True)
    print(f"SHOW_RESOLUTION_SOURCE={resolution_source}", flush=True)
    print(f"SKIP_SHOW={'true' if skip_show else 'false'}", flush=True)
    print(f"SHOW_STATUS={show_status}", flush=True)
    if backlog_title:
        print(f"SHOW_BACKLOG_TITLE={backlog_title}", flush=True)
    if backlog_duration:
        print(f"SHOW_BACKLOG_DURATION={backlog_duration}", flush=True)
    if skip_reason:
        print(f"SHOW_SKIP_REASON={skip_reason}", flush=True)

    if args.github_env:
        append_env(args.github_env, values)
    elif os.environ.get("GITHUB_ENV"):
        append_env(Path(os.environ["GITHUB_ENV"]), values)

    if args.metadata:
        args.metadata.parent.mkdir(parents=True, exist_ok=True)
        args.metadata.write_text(json.dumps(values, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
