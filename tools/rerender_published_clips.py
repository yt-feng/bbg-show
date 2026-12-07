#!/usr/bin/env python3
"""Rebuild published Bloomberg clips from their original source, selection and subtitle clock."""
from __future__ import annotations

import argparse
from collections import defaultdict
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import quote, urlsplit

from render_show_preview import acquire_source, encode_excerpt, rebase_plan, write_json
from editorial_names import apply_publication_names
from render_clips_linux import output_name, validate_video
from kc_commentary import add_kc_commentary, editorial_problem, subtitle_timeline
from kc_layout import LAYOUT_VERSION, COMMENT_BODY_TOP, COMMENT_Y, FOOTER_Y, MAIN_Y, OUT_W, OUT_H, TITLE_SAFE_TOP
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


def batch_clip_numbers(specification):
    if not specification:
        return None
    values = [value.strip() for value in specification.split(",")]
    if any(not re.fullmatch(r"[1-9][0-9]*", value) for value in values):
        raise ValueError("Use comma-separated positive inventory numbers for --clip-numbers")
    numbers = {int(value) for value in values}
    if len(numbers) != len(values):
        raise ValueError("Duplicate inventory number in --clip-numbers")
    return numbers


def inventory(root, kind, date, log=None, prior_assets=None, clip_numbers=None):
    base = root / ("rendered-clips/top-videos" if kind == "top-videos" else "rendered-clips") / date
    if kind == "ark-invest":
        base /= "ark-invest"
    if kind == "show":
        identity = read(base / "source_identity.json")
        if identity["show_date"] != date or identity["show_type"] not in ("china", "weekend"):
            raise ValueError("Published show identity and requested date differ")
    assets = top_assets(log.read_text()) if log else {}
    numbers = batch_clip_numbers(clip_numbers)
    items = []
    published_movies = set()
    batch_number = 0
    # Show folders also contain separately published ARK videos on some dates.
    paths = base.glob if kind == "show" else base.rglob
    for plan_path in sorted(paths("highlight_plan.json")):
        plan = read(plan_path)
        plan_numbers = range(batch_number + 1, batch_number + len(plan["clips"]) + 1)
        needed = numbers is None or not numbers.isdisjoint(plan_numbers)
        if needed and kind == "top-videos":
            meta = read(plan_path.with_name("video.json"))
            if meta["source"] != "bloomberg":
                raise ValueError("This replay requires a published Bloomberg source")
            url = meta["url"]
            asset_id = meta.get("asset_id") or (prior_assets or {}).get(url)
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
        if needed and kind == "ark-invest":
            meta = read(plan_path.with_name("video.json"))
            url = meta["url"]
            media = meta["source_media_url"]
            media_id = meta["wistia_id"]
            if (meta.get("source") != kind or meta.get("media_provider") != "wistia"
                    or url != plan["source_url"] or urlsplit(url).hostname not in {"ark-invest.com", "www.ark-invest.com"}
                    or not re.fullmatch(r"[a-z0-9]{10}", media_id)
                    or not re.fullmatch(r"https://(?:[a-z0-9-]+\.)?wistia\.(?:com|net)/deliveries/[a-f0-9]+\.(?:bin|mp4)", media)):
                raise ValueError("ARK archive does not contain a matching official Wistia source")
            identity = dict(asset_id=media_id, canonical_url=url, media_url=media, show_type=kind, show_date=date)
        for idx, clip in enumerate(plan["clips"], 1):
            name = clip.get("published_filename") or output_name(idx, clip)
            if Path(name).name != name or not name.endswith(".mp4"):
                raise ValueError("Invalid archived delivery filename")
            movie = plan_path.with_name(name)
            if not movie.is_file():
                raise ValueError(f"Published clip is missing: {name}")
            published_movies.add(movie)
            batch_number += 1
            if numbers is not None:
                if batch_number not in numbers:
                    continue
                print(f"Selected original inventory #{batch_number}: {movie.relative_to(root)}", file=sys.stderr)
            items.append(dict(plan=str(plan_path.relative_to(root)), movie=str(movie.relative_to(root)),
                              index=idx, identity=identity, layout_version=LAYOUT_VERSION))
    if numbers is not None and len(items) != len(numbers):
        raise ValueError(f"Clip number outside the published inventory of {batch_number} videos")
    if not items or len(published_movies) != batch_number or published_movies != set(paths("*.mp4")):
        raise ValueError("The archived plans must account for every published MP4")
    return items


def gh(*args):
    return subprocess.check_output(["gh", *args], text=True).strip()


def prior_run(repo, run_id, kind, date):
    if not re.fullmatch(r"[1-9][0-9]*", str(run_id)):
        raise ValueError("Retry requires a numeric GitHub Actions run ID")
    data = json.loads(gh("api", f"repos/{repo}/actions/runs/{run_id}"))
    if not (data["repository"]["full_name"] == data["head_repository"]["full_name"] == repo
            and data["event"] == "workflow_dispatch" and data["head_branch"] == "main"
            and data["status"] == "completed"
            and data["path"] == ".github/workflows/rerender-published-clips.yml"
            and data["display_title"] == f"Rerender {kind} for {date}"):
        raise ValueError("Previous run does not match the requested repository, workflow, collection and date")
    with tempfile.TemporaryDirectory() as tmp:
        gh("run", "download", str(run_id), "-R", repo, "-n", "kc-selection", "-D", tmp)
        old = read(Path(tmp) / "inventory.json")
        lineage = Path(tmp) / "reused.json"
        reused = read(lineage) if lineage.is_file() else {}
    names = gh("api", "--paginate", f"repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100",
               "--jq", ".artifacts[] | select(.expired == false) | .name").splitlines()
    available = {i for i in range(1, len(old) + 1) if f"kc-render-{i}" in names}
    return old, reused, available, data["head_sha"]


def publication_clip(plan, index):
    original = plan["clips"][index - 1]
    single = dict(plan, clips=[deepcopy(original)])
    apply_publication_names(single)
    updated = single["clips"][0]
    if output_name(index, original) != output_name(index, updated):
        updated["published_filename"] = original.get("published_filename") or output_name(index, original)
    return updated


def check_published_plan(original, current, indices, name):
    # Reproduce display-name corrections from the selected source. Other edits
    # outside the published commentary invalidate this selection.
    expected = dict(original, clips=list(original.get("clips", [])))
    for index in indices:
        if not 1 <= index <= min(len(expected["clips"]), len(current.get("clips", []))):
            raise ValueError(f"Published input plan changed since the original selection: {name}")
        clip = current["clips"][index - 1]
        if clip.get("kc_editorial_required") is True and clip.get("kc_commentary"):
            expected["clips"][index - 1] = dict(
                publication_clip(original, index) if clip != original["clips"][index - 1] else clip,
                kc_editorial_required=True, kc_commentary=clip["kc_commentary"]
            )
    if expected != current:
        raise ValueError(f"Published input plan changed since the original selection: {name}")


def verify_retry_input(root, repo, sha, items, previous, reused=()):
    # Historical inventories identify the source even when their frames are stale.
    def selection(rows):
        return [{k: v for k, v in row.items() if k != "layout_version"} for row in rows]

    if selection(previous) != selection(items):
        raise ValueError("Prior selection differs from the original paths, clip indices or source identities")
    for name in sorted({row["plan"] for row in items}):
        endpoint = f"repos/{repo}/contents/{quote(name)}?ref={sha}"
        old_hash = gh("api", endpoint, "--jq", ".sha")
        current = subprocess.check_output(["git", "hash-object", "--", str(root / name)], text=True).strip()
        if current == old_hash:
            continue
        indices = [row["index"] for n, row in enumerate(items, 1)
                   if row["plan"] == name and str(n) in reused]
        if not indices:
            raise ValueError(f"Published input plan changed since the original selection: {name}. "
                             "Start a fresh selection to rebuild from the current published plan.")
        original = json.loads(gh("api", endpoint, "-H", "Accept: application/vnd.github.raw+json"))
        check_published_plan(original, read(root / name), indices, name)


def select_show_clips(items, kind, specification):
    if not specification:
        return items
    if kind != "show" or not re.fullmatch(r"[1-9][0-9]*(?:,[1-9][0-9]*)*", specification):
        raise ValueError("Use comma-separated positive clip numbers from the published show")
    numbers = [int(value) for value in specification.split(",")]
    selected = [row for row in items if row["index"] in numbers]
    if len(set(numbers)) != len(numbers) or sorted(row["index"] for row in selected) != sorted(numbers):
        raise ValueError("Missing, ambiguous or duplicate published clip number")
    return selected


def retry_selection(root, repo, run_id, kind, date, log=None, show_clips=None, clip_numbers=None):
    old, inherited, direct, sha = prior_run(repo, run_id, kind, date)
    assets = {r["identity"]["canonical_url"]: r["identity"]["asset_id"] for r in old}
    items = inventory(root, kind, date, log, prior_assets=assets if not log else None, clip_numbers=clip_numbers)
    items = select_show_clips(items, kind, show_clips)
    selections = [(sha, old)]
    sources = {str(i): str(run_id) for i in direct if old[i - 1].get("layout_version") == LAYOUT_VERSION}
    # If a retry itself failed, reuse still-available results directly from
    # the earlier validated runs. Expired results go back onto the matrix.
    for origin in sorted(set(inherited.values())):
        prior, _, available, head = prior_run(repo, origin, kind, date)
        selections.append((head, prior))
        for i in available:
            if inherited.get(str(i)) == origin and prior[i - 1].get("layout_version") == LAYOUT_VERSION:
                sources.setdefault(str(i), origin)
    for head, previous in selections:
        verify_retry_input(root, repo, head, items, previous, sources)
    return items, sources


def download_reused(mapping, directory, repo):
    for key, origin in mapping.items():
        if not all(re.fullmatch(r"[1-9][0-9]*", str(n)) for n in (key, origin)):
            raise ValueError("Invalid reused artifact reference")
        destination = directory / f"kc-render-{key}"
        if destination.exists():
            raise ValueError(f"Duplicate render artifact: {destination.name}")
        gh("run", "download", str(origin), "-R", repo, "-n", destination.name, "-D", str(destination))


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
    """Check the phone title clearance, body emphasis, and both footer lines on each encoded card."""
    import numpy as np

    positions = []
    title_rows = []
    for card in cards:
        t = (card["start"] + card["end"]) / 2
        data = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(movie),
                               "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                              check=True, capture_output=True, timeout=60).stdout
        frame = np.frombuffer(data, dtype=np.uint8).reshape(OUT_H, OUT_W, 3)
        # Ignore faint codec ringing in black pixels, but reject any readable ink in the safe area.
        if np.any(frame[:TITLE_SAFE_TOP] > 48):
            raise ValueError(f"Encoded top margin is not clear at {t:.2f}s")
        title = frame[TITLE_SAFE_TOP:MAIN_Y, :, :2].min(axis=2)
        rows = np.flatnonzero((title > 128).sum(axis=1) >= 8)
        if not len(rows):
            raise ValueError(f"Missing encoded headline below the phone safe area at {t:.2f}s")
        title_rows.append(TITLE_SAFE_TOP + int(rows[0]))
        body = frame[COMMENT_Y + COMMENT_BODY_TOP:FOOTER_Y, 60:OUT_W-60].astype(np.int16)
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
    print(f"KC_HEADLINE_VERIFIED safe_top={TITLE_SAFE_TOP} first_ink_y={min(title_rows)} frames={len(title_rows)}",
          flush=True)
    return positions


def reviewed_show_commentary(row, clip):
    """Use an archived editorial correction only for the exact interview and cue clock it reviewed."""
    identity = row["identity"]
    if identity["show_type"] not in ("china", "weekend"):
        return None
    date = identity["show_date"]
    path = TOOLS / "editorial_overrides" / f"{date}-show-{row['index']:02d}.json"
    if not path.is_file():
        return None
    reviewed = read(path)
    timeline = json.dumps(subtitle_timeline(clip), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    expected = dict(plan=row["plan"], index=row["index"], asset_id=identity["asset_id"],
                    source_date=date, start=clip["start"], end=clip["end"],
                    transcript_sha256=hashlib.sha256(timeline).hexdigest())
    if any(reviewed.get(key) != value for key, value in expected.items()):
        raise ValueError(f"Reviewed commentary does not match the archived interview: {path.name}")
    commentary = reviewed["kc_commentary"]
    problem = editorial_problem(clip, commentary)
    if problem:
        raise ValueError(f"Reviewed commentary failed editorial checks: {problem}")
    return commentary


def require_current_layout(row):
    if row.get("layout_version") != LAYOUT_VERSION:
        raise ValueError("Stale or unversioned render layout. Start a new selection to rebuild the clip.")


def render(row, work, dest):
    require_current_layout(row)
    work.mkdir(parents=True, exist_ok=True)
    plan_path, movie = Path(row["plan"]), Path(row["movie"])
    plan = read(plan_path)
    clip = publication_clip(plan, row["index"])
    plan["clips"] = [clip]
    plan.setdefault("source_url", row["identity"]["canonical_url"])
    plan.setdefault("show_date", row["identity"]["show_date"])
    clip["kc_editorial_required"] = True
    reviewed = reviewed_show_commentary(row, clip)
    if reviewed is None:
        add_kc_commentary(plan)
    else:
        clip["kc_commentary"] = reviewed
        print(f"Applied reviewed commentary for {row['movie']}", flush=True)
    comment = clip["kc_commentary"]
    problem = editorial_problem(clip)
    if problem:
        raise ValueError(f"Fresh commentary could not cover the published clip: {problem}")
    duration = clip["end"] - clip["start"]
    if row["identity"]["show_type"] == "ark-invest":
        encode_excerpt(row["identity"]["media_url"], work / "source.mp4", clip["start"], duration,
                       remote=True, expected_height=None)
    else:
        acquire_source(row["identity"], clip["start"], clip["end"], work)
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
    production = read(work / "overlays" / "clip_01" / "rendered-commentary.json")
    cutaways = production["cutaways"]
    cards_shown = sum(item["kind"] == "card" for item in cutaways)
    print(f"Published cutaways: {len(cutaways)} in {duration:.2f}s "
          f"cards={cards_shown} photos={len(cutaways) - cards_shown}", flush=True)
    write_json(dest / "commentary.json", comment)
    write_json(dest / "receipt.json", dict(**row, original_mp4=digest(movie), original_plan=digest(plan_path),
                                          new_mp4=digest(result), audio_checks=checks, footer_positions=footer_positions,
                                          cards=len(comment["cards"]), cutaways=cutaways))


def collect(items, source, selection_ref=None):
    # All jobs must succeed and still correspond to these exact published files.
    plans = {}
    moves = []
    original_hashes = {}
    for number, row in enumerate(items, 1):
        artifact = source / f"kc-render-{number}"
        receipt = read(artifact / "receipt.json")
        require_current_layout(row)
        require_current_layout(receipt)
        plan_path, movie = Path(row["plan"]), Path(row["movie"])
        if any(receipt.get(k) != v for k, v in row.items()) or receipt["new_mp4"] != digest(artifact / "clip.mp4"):
            raise ValueError(f"Render artifact changed: {movie}")
        if plan_path not in plans:
            plans[plan_path] = read(plan_path)
            original_hashes[plan_path] = digest(plan_path)
            if selection_ref:
                selected_plan = json.loads(subprocess.check_output(
                    ["git", "show", f"{selection_ref}:{plan_path}"]
                ))
                indices = [item["index"] for item in items if item["plan"] == row["plan"]]
                check_published_plan(selected_plan, plans[plan_path], indices, plan_path)
        archived = plans[plan_path]["clips"][row["index"] - 1]
        clip = publication_clip(plans[plan_path], row["index"])
        commentary = read(artifact / "commentary.json")
        # Retried batches may contain artifacts made by an older renderer.
        problem = editorial_problem(dict(clip, kc_editorial_required=True), commentary)
        if problem:
            raise ValueError(f"Archived commentary needs repair for {movie}: {problem}")
        actual = digest(movie)
        if actual == receipt["new_mp4"] and archived == clip and clip.get("kc_editorial_required") and clip.get("kc_commentary") == commentary:
            continue  # Retry after publication succeeded but delivery was interrupted.
        if actual != receipt["original_mp4"] or original_hashes[plan_path] != receipt["original_plan"]:
            raise ValueError(f"Published selection changed: {movie}")
        clip["kc_editorial_required"] = True
        clip["kc_commentary"] = commentary
        plans[plan_path]["clips"][row["index"] - 1] = clip
        moves.append((artifact / "clip.mp4", movie))
    for src, dst in moves:
        shutil.copyfile(src, dst)
    for path in {dst.with_name("highlight_plan.json") for _, dst in moves}:
        write_json(path, plans[path])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="stage", required=True)
    make = sub.add_parser("inventory")
    make.add_argument("kind", choices=["show", "top-videos", "ark-invest"])
    make.add_argument("date")
    make.add_argument("--top-log", type=Path)
    make.add_argument("--out", required=True, type=Path)
    selection = make.add_mutually_exclusive_group()
    selection.add_argument("--show-clips")
    selection.add_argument("--clip-numbers", help="Comma-separated 1-based positions in the full published inventory")
    make.add_argument("--retry-from-run")
    make.add_argument("--repo")
    make.add_argument("--reused-out", type=Path)
    reuse = sub.add_parser("download-reused")
    reuse.add_argument("mapping", type=Path)
    reuse.add_argument("--artifacts", type=Path, required=True)
    reuse.add_argument("--repo", required=True)
    job = sub.add_parser("render")
    job.add_argument("inventory", type=Path)
    job.add_argument("number", type=int)
    job.add_argument("--work", type=Path, required=True)
    job.add_argument("--out", type=Path, required=True)
    commit = sub.add_parser("collect")
    commit.add_argument("inventory", type=Path)
    commit.add_argument("--selection-ref")
    commit.add_argument("--artifacts", type=Path, required=True)
    args = parser.parse_args()
    if args.stage == "inventory":
        date = parse_show_date(args.date, context="source date")
        reused = {}
        if args.retry_from_run:
            if not args.repo or not args.reused_out:
                parser.error("--retry-from-run requires --repo and --reused-out")
            items, reused = retry_selection(Path("."), args.repo, args.retry_from_run, args.kind, date, args.top_log, args.show_clips, args.clip_numbers)
        else:
            items = inventory(Path("."), args.kind, date, args.top_log, clip_numbers=args.clip_numbers)
            items = select_show_clips(items, args.kind, args.show_clips)
        write_json(args.out, items)
        if args.reused_out:
            write_json(args.reused_out, reused)
        print(json.dumps([n for n in range(1, len(items) + 1) if str(n) not in reused]))
    elif args.stage == "download-reused":
        download_reused(read(args.mapping), args.artifacts, args.repo)
    elif args.stage == "render":
        items = read(args.inventory)
        if not 1 <= args.number <= len(items):
            raise ValueError("Clip index is outside the archived batch")
        render(items[args.number-1], args.work, args.out)
    else:
        collect(read(args.inventory), args.artifacts, args.selection_ref)


if __name__ == "__main__":
    main()
