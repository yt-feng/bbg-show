#!/usr/bin/env python3
"""Rebuild published Bloomberg clips from their original source, selection and subtitle clock."""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

from render_show_preview import acquire_source, rebase_plan, write_json
from render_clips_linux import output_name, validate_video
from kc_commentary import add_kc_commentary, editorial_problem
from kc_layout import COMMENT_Y, FOOTER_Y, OUT_W, OUT_H
from show_source_guard import parse_show_date, UUID_RE

TOOLS = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def top_assets(log):
    """Older Top Videos archives have the official asset ID only in the original download log."""
    ids, urls = defaultdict(set), defaultdict(set)
    for line in log.splitlines():
        match = re.match(r"Process Top Video (\d+)\t[^\t]+\t\S+ (.*)", line)
        if not match:
            continue
        index, message = int(match[1]), match[2].strip()
        if message.startswith("https://www.bloomberg.com/") and " " not in message:
            urls[index].add(message)
        asset = re.search(r"Fetching Bloomberg embed manifest for asset (\S+)", message)
        if asset and UUID_RE.fullmatch(asset[1]):
            ids[index].add(asset[1])
    return {i: (values.pop(), urls[i]) for i, values in ids.items() if len(values) == 1}


def inventory(root, kind, date, log=None):
    base = root / ("rendered-clips" if kind == "show" else "rendered-clips/top-videos") / date
    if kind == "show":
        identity = read(base / "source_identity.json")
        if identity["show_date"] != date or identity["show_type"] not in ("china", "weekend"):
            raise ValueError("Published show identity and requested date differ")
    assets = top_assets(log.read_text()) if log else {}
    items = []
    for plan_path in sorted(base.rglob("highlight_plan.json")):
        plan = read(plan_path)
        if kind == "top-videos":
            meta = read(plan_path.with_name("video.json"))
            if meta["source"] != "bloomberg":
                raise ValueError("This replay requires a published Bloomberg source")
            url = meta["url"]
            asset_id = meta.get("asset_id")
            if not asset_id:
                asset_id, urls = assets[int(meta["index"])]
                if url not in urls:
                    raise ValueError("Published Top Video URL differs from the originating job")
            if not UUID_RE.fullmatch(asset_id) or plan["source_url"] != url:
                raise ValueError("Invalid archived Top Video identity")
            published_date = re.search(r"/videos/(\d{4}-\d{2}-\d{2})/", url)
            if not published_date:
                raise ValueError("Archived Bloomberg URL does not identify a publication date")
            identity = dict(asset_id=asset_id, canonical_url=url, show_type=kind, show_date=published_date[1])
        for idx, clip in enumerate(plan["clips"], 1):
            name = output_name(idx, clip)
            movie = plan_path.with_name(name)
            if not movie.is_file():
                raise ValueError(f"Published clip is missing: {name}")
            items.append(dict(plan=str(plan_path.relative_to(root)), movie=str(movie.relative_to(root)),
                              index=idx, identity=identity))
    if not items or {item["movie"] for item in items} != {str(p.relative_to(root)) for p in base.rglob("*.mp4")}:
        raise ValueError("The archived plans must account for every published MP4")
    return items


def verify_audio(movie, source, duration):
    """Correlate original dialogue at two points against the published cut before replacing it."""
    import numpy as np

    rate = 2000
    def pcm(path, start, length):
        result = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(start), "-i", str(path),
                                 "-t", str(length), "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"],
                                check=True, capture_output=True, timeout=60)
        return np.frombuffer(result.stdout, dtype="<i2").astype(float)
    checks = []
    for t in (0.31 * duration, 0.69 * duration):
        a = pcm(movie, t, 2.5)
        b = pcm(source, t - 0.6, 3.7)
        a -= a.mean()
        if len(b) < len(a) or not len(a):
            raise ValueError("Original audio does not cover the archived clip")
        power = np.cumsum(np.r_[0, b*b])
        scores = np.correlate(b, a, "valid") / np.maximum(1, np.linalg.norm(a) *
                                                          np.sqrt(power[len(a):] - power[:-len(a)]))
        peak = int(np.argmax(scores))
        checks.append((round(float(scores[peak]), 3), round(peak / rate - 0.6, 3)))
    if min(q for q, _ in checks) < 0.45 or max(abs(lag) for _, lag in checks) > 0.22:
        raise ValueError(f"Published and original audio disagree (correlation, seconds): {checks}")
    return checks


def verify_comment_frames(movie, cards):
    """Check encoded body emphasis and the absolute positions of both footer lines on every card."""
    import numpy as np

    positions = []
    for card in cards:
        t = (card["start"] + card["end"]) / 2
        data = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(movie),
                               "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                              check=True, capture_output=True, timeout=60).stdout
        frame = np.frombuffer(data, dtype=np.uint8).reshape(OUT_H, OUT_W, 3)
        body = frame[COMMENT_Y+110:FOOTER_Y, 60:OUT_W-60].astype(np.int16)
        r, g, b = body.transpose(2, 0, 1)
        if np.count_nonzero((r > 145) & (g > 95) & (r-b > 82)) < 200:
            raise ValueError(f"Encoded KC body lacks highlighted text at {t:.2f}s")
        lines = []
        for top, end, threshold in ((FOOTER_Y, FOOTER_Y+63, 140), (FOOTER_Y+63, OUT_H, 65)):
            rows = np.flatnonzero((frame[top:end, 45:OUT_W-45].max(axis=2) > threshold).sum(axis=1) > 6)
            if not len(rows):
                raise ValueError(f"Missing encoded footer text at {t:.2f}s")
            lines.append(top + int(rows[0]))
        positions.append(lines)
    if np.ptp(positions, axis=0).max() > 1:
        raise ValueError(f"Footer text moved between commentary cards: {positions}")
    return positions


def render(row, work, dest):
    work.mkdir(parents=True, exist_ok=True)
    plan_path, movie = Path(row["plan"]), Path(row["movie"])
    plan = read(plan_path)
    clip = plan["clips"][row["index"] - 1]
    plan["clips"] = [clip]
    plan.setdefault("source_url", row["identity"]["canonical_url"])
    plan.setdefault("show_date", row["identity"]["show_date"])
    clip["kc_editorial_required"] = True
    # Normal production uses the same enrichment function. Keep the published title and cue times.
    add_kc_commentary(plan)
    comment = clip["kc_commentary"]
    problem = editorial_problem(clip)
    if problem:
        raise ValueError(f"Fresh commentary could not cover the published clip: {problem}")
    acquire_source(row["identity"], clip["start"], clip["end"], work)
    duration = clip["end"] - clip["start"]
    checks = verify_audio(movie, work / "source.mp4", duration)
    local_plan = work / "plan.json"
    write_json(local_plan, rebase_plan(plan))
    subprocess.run([sys.executable, str(TOOLS / "render_clips_linux.py"), "--source", str(work / "source.mp4"),
                    "--plan", str(local_plan), "--out-dir", str(work / "out"), "--work-dir", str(work / "overlays"),
                    "--threads", "2"], check=True)
    result = work / "out" / output_name(1, clip)
    validate_video(result, duration)
    footer_positions = verify_comment_frames(result, comment["cards"])
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(result, dest / "clip.mp4")
    write_json(dest / "commentary.json", comment)
    write_json(dest / "receipt.json", dict(**row, original_mp4=digest(movie), original_plan=digest(plan_path),
                                          new_mp4=digest(result), audio_checks=checks, footer_positions=footer_positions,
                                          cards=len(comment["cards"])))


def collect(items, source):
    # All jobs must succeed and still correspond to these exact published files.
    plans = {}
    moves = []
    original_hashes = {}
    for number, row in enumerate(items, 1):
        artifact = source / f"kc-render-{number}"
        receipt = read(artifact / "receipt.json")
        plan_path, movie = Path(row["plan"]), Path(row["movie"])
        if any(receipt.get(k) != v for k, v in row.items()) or receipt["new_mp4"] != digest(artifact / "clip.mp4"):
            raise ValueError(f"Render artifact changed: {movie}")
        if plan_path not in plans:
            plans[plan_path] = read(plan_path)
            original_hashes[plan_path] = digest(plan_path)
        clip = plans[plan_path]["clips"][row["index"] - 1]
        commentary = read(artifact / "commentary.json")
        actual = digest(movie)
        if actual == receipt["new_mp4"] and clip.get("kc_editorial_required") and clip.get("kc_commentary") == commentary:
            continue  # Retry after publication succeeded but delivery was interrupted.
        if actual != receipt["original_mp4"] or original_hashes[plan_path] != receipt["original_plan"]:
            raise ValueError(f"Published selection changed: {movie}")
        clip["kc_editorial_required"] = True
        clip["kc_commentary"] = commentary
        moves.append((artifact / "clip.mp4", movie))
    for src, dst in moves:
        shutil.copyfile(src, dst)
    for path in {dst.with_name("highlight_plan.json") for _, dst in moves}:
        write_json(path, plans[path])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="stage", required=True)
    make = sub.add_parser("inventory")
    make.add_argument("kind", choices=["show", "top-videos"])
    make.add_argument("date")
    make.add_argument("--top-log", type=Path)
    make.add_argument("--out", required=True, type=Path)
    job = sub.add_parser("render")
    job.add_argument("inventory", type=Path)
    job.add_argument("number", type=int)
    job.add_argument("--work", type=Path, required=True)
    job.add_argument("--out", type=Path, required=True)
    commit = sub.add_parser("collect")
    commit.add_argument("inventory", type=Path)
    commit.add_argument("--artifacts", type=Path, required=True)
    args = parser.parse_args()
    if args.stage == "inventory":
        date = parse_show_date(args.date, context="source date")
        items = inventory(Path("."), args.kind, date, args.top_log)
        write_json(args.out, items)
        print(json.dumps(list(range(1, len(items) + 1))))
    elif args.stage == "render":
        items = read(args.inventory)
        if not 1 <= args.number <= len(items):
            raise ValueError("Clip index is outside the archived batch")
        render(items[args.number-1], args.work, args.out)
    else:
        collect(read(args.inventory), args.artifacts)


if __name__ == "__main__":
    main()
