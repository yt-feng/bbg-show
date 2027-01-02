"""Exchange bounded batch files over private WebDAV. Never log paths or payloads."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import time
import zipfile
from datetime import date
from pathlib import Path

from sync_rendered_clips_to_jianguoyun import (
    DEFAULT_REMOTE_ROOT, KIND_CATEGORIES, JianguoyunSyncError, WebDavTarget,
    assign_remote_names, discover_mp4_files, require_env, sha256_bytes,
)

LIMIT = 256 * 1024 * 1024
RETENTION = 7 * 86400
STATE = "history-v1.zip"
RECEIPT = "_verified.json"


class WorkspaceError(ValueError):
    """Fixed messages that are safe in a job log."""


def target(root: str) -> WebDavTarget:
    return WebDavTarget(require_env("JIANGUOYUN_WEBDAV_URL"),
                        require_env("JIANGUOYUN_WEBDAV_USERNAME"),
                        require_env("JIANGUOYUN_WEBDAV_PASSWORD"), root)


def read(store, name, *, optional=False):
    status, _, data = store._request("GET", [*store.root_parts, name],
                                     accepted={200, 404}, timeout=900, max_bytes=LIMIT,
                                     headers={"Cache-Control": "no-cache", "Accept-Encoding": "identity"})
    if status == 404:
        if optional:
            return None
        raise WorkspaceError("Missing private batch data")
    return data


def verify_upload(store, name, digest):
    for delay in (0, 1, 2, 4):
        if delay:
            time.sleep(delay)
        if store.remote_sha256([name]) == digest:
            return
    raise WorkspaceError("Private file verification failed")


def write(store, name, data):
    if not data or len(data) > LIMIT:
        raise WorkspaceError("Invalid private file size")
    store._request("PUT", [*store.root_parts, name], accepted={200, 201, 204},
                   headers={"Content-Type": "application/octet-stream"},
                   data_factory=lambda: data, timeout=900)
    verify_upload(store, name, hashlib.sha256(data).digest())


def batch_name(run, day, index):
    if (not re.fullmatch("[1-9][0-9]*", run) or date.fromisoformat(day).isoformat() != day
            or not 0 <= index <= 12):
        raise WorkspaceError("Invalid batch identifier")
    return f"batch-{run}-{day}-{index}.zip"


def pack(root, files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        total = 0
        for path in files:
            total += path.stat().st_size
            if total > LIMIT or path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
                raise WorkspaceError("Invalid workspace input")
            method = zipfile.ZIP_DEFLATED if path.suffix == ".json" else zipfile.ZIP_STORED
            archive.write(path, path.relative_to(root), compress_type=method)
    return buffer.getvalue()


def unpack(data, root, *, index=None):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(i.file_size for i in archive.infolist()) > LIMIT:
            raise WorkspaceError("Oversized batch")
        seen = set()
        for entry in archive.infolist():
            name = entry.filename
            relative = Path(name)
            if (name in seen or name != relative.as_posix() or relative.is_absolute()
                    or ".." in relative.parts or "\\" in name or entry.is_dir()
                    or not (root / relative).resolve().is_relative_to(root.resolve())):
                raise WorkspaceError("Invalid archive path")
            if index is None:
                if relative.suffix != ".json":
                    raise WorkspaceError("Unexpected history file")
            elif index == 0:
                if len(relative.parts) != 1 or relative.suffix != ".json":
                    raise WorkspaceError("Invalid manifest")
            elif not (name == f"summary_{index:02d}.json" or (
                    relative.parts[0].startswith(f"{index:02d}_")
                    and relative.suffix in {".json", ".mp4", ".cms"})):
                raise WorkspaceError("Mismatched worker file")
            seen.add(name)
            out = root / relative
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(archive.read(entry))
        if not seen or (index and f"summary_{index:02d}.json" not in seen):
            raise WorkspaceError("Incomplete worker output")


def register(store, run, day, count, now):
    # Only expire objects listed by this component. No delivery or directory deletions.
    registry = "transfers-v1.json"
    records = json.loads(read(store, registry, optional=True) or b"{}")
    for key, record in list(records.items()):
        if now - record["time"] > RETENTION:
            batch_name(key, record["day"], record["count"])
            for index in range(record["count"] + 1):
                name = batch_name(key, record["day"], index)
                store._request("DELETE", [*store.root_parts, name], accepted={200, 204, 404})
            del records[key]
    records[run] = {"day": day, "time": now, "count": count}
    write(store, registry, json.dumps(records).encode())


def save_history(store, root, day, destination):
    folder = root / day
    names = assign_remote_names(discover_mp4_files(folder))
    receipt = {}
    for path, name in names.items():
        with path.open("rb") as handle:
            digest = sha256_bytes(handle)
        if destination.remote_sha256([name]) != digest:
            raise WorkspaceError("Delivery readback mismatch")
        receipt[path.relative_to(folder).as_posix()] = [name, digest.hex()]
    (folder / RECEIPT).write_text(json.dumps(receipt), encoding="utf-8")
    write(store, STATE, pack(root, root.rglob("*.json")))
    print(f"Verified {len(receipt)} delivered files by SHA-256 and saved private history.")


def recover_file(store, day, out, digest):
    """Find a retained worker copy even after a same-day refill renumbered folders."""
    metadata = out.with_name("video.json")
    if metadata.is_file():
        index = int(json.loads(metadata.read_bytes())["index"])
    else:
        index = int(out.parent.name.split("_", 1)[0])
    records = json.loads(read(store, "transfers-v1.json", optional=True) or b"{}")
    for run, record in reversed(records.items()):
        if (record["day"] != day or time.time() - record["time"] > RETENTION
                or not 1 <= index <= record["count"]):
            continue
        staged = read(store, batch_name(run, day, index), optional=True)
        if not staged:
            continue
        with zipfile.ZipFile(io.BytesIO(staged)) as archive:
            for member in archive.infolist():
                if Path(member.filename).name == out.name and 0 < member.file_size <= LIMIT:
                    data = archive.read(member)
                    if hashlib.sha256(data).hexdigest() == digest:
                        return data
    raise WorkspaceError("No matching retained copy for the verified delivery")


def hydrate(folder, destination, store, *, reconcile=False):
    receipt = folder / RECEIPT
    if not receipt.is_file():
        return
    records = json.loads(receipt.read_bytes())
    repaired = 0
    for relative, (name, digest) in records.items():
        out = folder / relative
        if (out.suffix != ".mp4" or Path(relative).is_absolute() or ".." in Path(relative).parts
                or not out.resolve().is_relative_to(folder.resolve())
                or Path(name).name != name or not name.endswith(".mp4")
                or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise WorkspaceError("Invalid delivery reference")
        data = read(destination, name, optional=True)
        if data is None or hashlib.sha256(data).hexdigest() != digest:
            original = recover_file(store, folder.name, out, digest)
            if data and not original.startswith(data):
                raise WorkspaceError("Previous delivery readback mismatch")
            data = original
        elif reconcile:
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        if reconcile:
            destination.ensure_collection()
            destination.upload(out, [name])
            verify_upload(destination, name, bytes.fromhex(digest))
            repaired += 1
    if reconcile:
        print(f"Verified {len(records)} files by SHA-256. Repaired {repaired}.")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["restore", "publish", "save", "load", "collect", "inventory", "reconcile"])
    p.add_argument("path", type=Path)
    p.add_argument("--run", default=os.environ.get("GITHUB_RUN_ID", ""))
    p.add_argument("--day", default=os.environ.get("RUN_DATE", ""))
    p.add_argument("--index", type=int, default=0)
    p.add_argument("--count", type=int, default=0)
    p.add_argument("--kind", choices=KIND_CATEGORIES)
    args = p.parse_args()
    store = target(require_env("BATCH_WORKSPACE_ROOT"))
    root = args.path
    if args.mode in {"restore", "reconcile"}:
        data = read(store, STATE, optional=True)
        if data is not None:
            unpack(data, root)
        if not args.kind and args.mode == "restore":
            return
    name = batch_name(args.run, args.day, args.index)
    if args.kind:
        dest = target(DEFAULT_REMOTE_ROOT)
        dest.root_parts.extend([args.day, KIND_CATEGORIES[args.kind]])
        if args.mode in {"restore", "reconcile"}:
            return hydrate(root / args.day, dest, store, reconcile=args.mode == "reconcile")
        if args.mode == "publish":
            return save_history(store, root, args.day, dest)
    if args.mode == "save":
        if args.index:
            data = pack(root, (f for f in root.rglob("*") if f.is_file()))
        else:
            store.ensure_collection()
            count = int(json.loads(root.read_bytes())["count"])
            batch_name(args.run, args.day, count)
            register(store, args.run, args.day, count, time.time())
            data = pack(root.parent, [root])
        return write(store, name, data)
    if args.mode == "load":
        return unpack(read(store, name), root, index=0)
    if args.mode == "inventory":
        registry = json.loads(read(store, "transfers-v1.json"))
        item = registry[args.run]
        if item["day"] != args.day or time.time() - item["time"] > RETENTION:
            raise WorkspaceError("Unavailable recovery source")
        indexes = [i for i in range(1, item["count"] + 1)
                   if store.remote_size([batch_name(args.run, args.day, i)])]
        if not indexes or not store.remote_size([name]):
            raise WorkspaceError("Missing recovery data")
        print("video_indexes=" + json.dumps(indexes))
        return
    if args.mode == "collect":
        for i in range(1, args.count + 1):
            data = read(store, batch_name(args.run, args.day, i), optional=True)
            if data is not None:
                unpack(data, root, index=i)
        return
    raise WorkspaceError("Invalid workspace operation")


if __name__ == "__main__":
    try:
        main()
    except WorkspaceError as exc:
        sys.exit(str(exc))
    except Exception as exc:
        diagnostic = re.search(r"HTTP [0-9]{3}", str(exc)) if isinstance(exc, JianguoyunSyncError) else None
        code = diagnostic[0] if diagnostic else type(exc).__name__
        sys.exit(f"Private batch operation failed ({code}).")
