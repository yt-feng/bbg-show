"""Restore only editorial JSON from a pinned, failed main-branch show run."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from zipfile import ZipFile

from show_source_guard import parse_show_date, transcript_is_same, validate_identity, write_json_atomic


def check_origin(artifact: dict, run: dict, repository: str, artifact_id: str, date: str) -> None:
    source = artifact["workflow_run"]
    if (str(artifact["id"]) != artifact_id or artifact.get("expired", True)
            or artifact["name"] != f"show-recovery-{date}-{run['id']}"
            or source["id"] != run["id"] or source["head_sha"] != run["head_sha"]
            or not re.fullmatch(r"sha256:[a-f0-9]{64}", artifact.get("digest") or "")):
        raise ValueError("Expected a pinned, unexpired show recovery artifact for the requested date")
    if (any(run[key]["full_name"] != repository for key in ("repository", "head_repository"))
            or run["path"] != ".github/workflows/daily-china-show.yml"
            or run["head_branch"] != "main" or source["head_branch"] != "main"
            or run["event"] not in ("schedule", "workflow_dispatch")
            or run["status"] != "completed" or run["conclusion"] != "failure"):
        raise ValueError("Only a failed daily show run on this repository's main branch can be recovered")


def restore(archive, digest: str, date: str, daily: Path) -> None:
    archive.seek(0)
    if "sha256:" + hashlib.file_digest(archive, "sha256").hexdigest() != digest:
        raise ValueError("Show recovery archive digest mismatch")
    with ZipFile(archive) as bundle:
        def read(name: str) -> dict:
            info = bundle.getinfo(f"work/daily/{name}.json")
            if info.file_size > 10_000_000:
                raise ValueError("Unexpectedly large show metadata")
            return json.loads(bundle.read(info))

        saved = validate_identity(read("source_identity"), require_transcript=True)
        plan = read("highlight_plan")
        speakers = read("speakers")
    current = validate_identity(json.loads((daily / "source_identity.json").read_bytes()), require_transcript=True)
    if (current["show_date"] != date or not current["asset_id"]
            or any(saved[key] != current[key] for key in ("show_date", "show_type", "canonical_url", "asset_id"))
            or abs(saved["duration"] - current["duration"]) > 1 or not transcript_is_same(current, saved)):
        raise ValueError("Saved plan does not match the downloaded show and transcript")
    if (plan["show_date"] != date or speakers["show_date"] != date
            or plan["planning_status"] != "planned" or not plan["clips"]
            or speakers["selection_status"] != "selected" or not speakers["speakers"]):
        raise ValueError("Expected a nonempty plan and speaker selection for this date")
    write_json_atomic(daily / "speakers.json", speakers)
    write_json_atomic(daily / "highlight_plan.json", plan)
    print(f"Restored {len(plan['clips'])} planned clips for {date}")


def github_get(path: str, archive=None):
    for attempt in range(3):
        if archive is not None:
            archive.seek(0)
            archive.truncate()
        try:
            response = subprocess.run(["gh", "api", path], stdout=archive if archive is not None else subprocess.PIPE,
                                      check=True, timeout=300 if archive is not None else 45)
            return None if archive is not None else json.loads(response.stdout)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if attempt == 2:
                raise
            time.sleep(2 ** (attempt + 1))


def main() -> None:
    date = parse_show_date(os.environ["SHOW_DATE_INPUT"], context="show_date")
    repository = os.environ["GITHUB_REPOSITORY"]
    artifact_id = os.environ["RECOVER_ARTIFACT_ID"]
    if (os.environ["GITHUB_REF"] != "refs/heads/main" or os.environ["REPAIR_FAILED_SPEAKERS"] != "false"
            or not re.fullmatch(r"[1-9][0-9]*", artifact_id)):
        raise ValueError("Use a numeric artifact ID on main, separately from speaker repair")
    url = f"repos/{repository}/actions/artifacts/{artifact_id}"
    artifact = github_get(url)
    run_id = int(artifact["workflow_run"]["id"])
    run = github_get(f"repos/{repository}/actions/runs/{run_id}")
    check_origin(artifact, run, repository, artifact_id, date)
    with tempfile.TemporaryFile() as archive:
        github_get(url + "/zip", archive)
        restore(archive, artifact["digest"], date, Path("work/daily"))


if __name__ == "__main__":
    main()
