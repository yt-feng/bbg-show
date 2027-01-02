"""Private transfer checks with synthetic files and an in-memory store."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import batch_workspace as workspace
import validate_top_video_recovery as recovery


class MemoryStore:
    def __init__(self):
        self.root_parts = ["private"]
        self.data = {}

    def ensure_collection(self):
        pass

    def upload(self, path, parts):
        self.data[parts[-1]] = path.read_bytes()

    def _request(self, method, parts, *, accepted, data_factory=None, **kwargs):
        key = parts[-1]
        if method == "GET":
            return (200, {}, self.data[key]) if key in self.data else (404, {}, b"")
        if method == "PUT":
            self.data[key] = data_factory()
            return 201, {}, b""
        if method == "DELETE":
            self.data.pop(key, None)
            return 204, {}, b""
        raise AssertionError(method)

    def remote_sha256(self, parts):
        return hashlib.sha256(self.data[parts[-1]]).digest()

    def remote_size(self, parts):
        return len(self.data.get(parts[-1], b""))


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore()
        self.dest = MemoryStore()
        self.kind = next(iter(workspace.KIND_CATEGORIES))
        self.day = "2026-03-02"
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"GITHUB_RUN_ID": "123", "RUN_DATE": self.day,
                                                 "BATCH_WORKSPACE_ROOT": "store"}))
        self.enterContext(patch.object(workspace, "target", lambda root: self.store if root == "store" else self.dest))
        self.enterContext(patch.object(workspace.time, "sleep"))

    def invoke(self, mode, path, *args):
        with patch.object(sys, "argv", ["transfer", mode, str(path), *args]):
            workspace.main()

    def test_manifest_partial_results_recovery_and_private_history(self):
        manifest = self.base / "manifest.json"
        manifest.write_text('{"count": 2}')
        self.invoke("save", manifest)
        manifest.unlink()
        self.invoke("load", self.base)
        self.assertEqual(json.loads(manifest.read_text()), {"count": 2})

        part = self.base / "worker"
        (part / "01_sample").mkdir(parents=True)
        (part / "01_sample/clip.mp4").write_bytes(b"movie")
        (part / "summary_01.json").write_text("{}")
        self.invoke("save", part, "--index", "1")
        result = io.StringIO()
        with patch.object(sys, "stdout", result):
            self.invoke("inventory", self.base)
        self.assertEqual(result.getvalue().strip(), "video_indexes=[1]")
        output = self.base / "output"
        self.invoke("collect", output / self.day, "--count", "2")
        self.assertFalse((output / self.day / "summary_02.json").exists())
        self.dest.data["clip.mp4"] = b"movie"
        (output / "history.json").write_text('{"records": 1}')
        self.invoke("publish", output, "--kind", self.kind)
        restored = self.base / "restored"
        self.invoke("restore", restored)
        self.assertEqual(json.loads((restored / "history.json").read_text()), {"records": 1})
        self.assertFalse(list(restored.rglob("*.mp4")))
        self.invoke("restore", restored, "--kind", self.kind)
        self.assertEqual((restored / self.day / "01_sample/clip.mp4").read_bytes(), b"movie")

        self.dest.data["clip.mp4"] = b"other"
        with self.assertRaisesRegex(ValueError, "readback mismatch"):
            self.invoke("restore", restored, "--kind", self.kind)
        with self.assertRaisesRegex(ValueError, "readback mismatch"):
            self.invoke("publish", output, "--kind", self.kind)

    def test_recovery_requires_correct_date_and_unexpired_registration(self):
        manifest = self.base / "manifest.json"
        manifest.write_text('{"count": 1}')
        self.invoke("save", manifest)
        with self.assertRaisesRegex(ValueError, "Unavailable"):
            self.invoke("inventory", self.base, "--day", "2026-03-03")
        with patch.object(workspace.time, "time", return_value=10**10):
            with self.assertRaisesRegex(ValueError, "Unavailable"):
                self.invoke("inventory", self.base)
        with self.assertRaisesRegex(ValueError, "Missing recovery"):
            self.invoke("inventory", self.base)

    def test_reconcile_repairs_only_missing_or_truncated_exact_matches(self):
        worker = self.base / "worker"
        source = worker / "01_sample"
        source.mkdir(parents=True)
        (source / "video.json").write_text('{"index":1}')
        (source / "clip.mp4").write_bytes(b"original")
        (worker / "summary_01.json").write_text("{}")
        workspace.register(self.store, "123", self.day, 1, workspace.time.time())
        self.invoke("save", worker, "--index", "1")
        root = self.base / "history"
        (root / self.day).mkdir(parents=True)
        source.rename(root / self.day / "13_sample")
        self.dest.data.update({"clip.mp4": b"original", "other.mp4": b"unrelated"})
        self.invoke("publish", root, "--kind", self.kind)
        restored = self.base / "manual"
        for prefix in (None, b"orig"):
            if prefix is None:
                del self.dest.data["clip.mp4"]
            else:
                self.dest.data["clip.mp4"] = prefix
            self.invoke("reconcile", restored, "--kind", self.kind)
            self.assertEqual(self.dest.data, {"clip.mp4": b"original", "other.mp4": b"unrelated"})
        with patch.object(self.dest, "upload") as upload:
            self.invoke("reconcile", restored, "--kind", self.kind)
            self.dest.data["clip.mp4"] = b"edited"
            with self.assertRaisesRegex(ValueError, "readback mismatch"):
                self.invoke("reconcile", restored, "--kind", self.kind)
            upload.assert_not_called()
        del self.dest.data["clip.mp4"]
        with patch.object(workspace.time, "time", return_value=10**10):
            with self.assertRaisesRegex(ValueError, "No matching"):
                self.invoke("reconcile", restored, "--kind", self.kind)

    def test_only_registered_staging_files_expire(self):
        workspace.register(self.store, "123", self.day, 2, 10)
        old = workspace.batch_name("123", self.day, 1)
        kept = workspace.batch_name("999", self.day, 1)
        self.store.data.update({old: b"old", kept: b"foreign", workspace.STATE: b"history"})
        workspace.register(self.store, "224", self.day, 1, workspace.RETENTION + 11)
        self.assertNotIn(old, self.store.data)
        self.assertEqual(self.store.data[kept], b"foreign")
        self.assertEqual(self.store.data[workspace.STATE], b"history")

    def test_rejects_missing_invalid_and_cross_worker_files(self):
        with self.assertRaisesRegex(ValueError, "Missing"):
            self.invoke("load", self.base)
        for index, filename in [(1, "../outside"), (1, "/bad"), (1, "02_foreign/clip.mp4"),
                                (None, "not-metadata.mp4"), (0, "unexpected/item.json")]:
            with self.subTest(filename=filename):
                archive = io.BytesIO()
                with zipfile.ZipFile(archive, "w") as package:
                    package.writestr(filename, b"x")
                with self.assertRaises(ValueError):
                    workspace.unpack(archive.getvalue(), self.base, index=index)
        for run, day, part in [("../", self.day, 2), ("1", "2026-02-31", 1), ("1", self.day, 13)]:
            with self.assertRaises(ValueError):
                workspace.batch_name(run, day, part)

    def test_corrupt_put_fails_after_bounded_verification(self):
        with patch.object(self.store, "remote_sha256", return_value=b"bad") as check:
            with self.assertRaisesRegex(ValueError, "verification failed"):
                workspace.write(self.store, "item", b"sample")
            self.assertEqual(check.call_count, 4)

    def test_new_recovery_still_rejects_untrusted_revisions(self):
        source = {"full_name": "sample/project"}
        run = {"id": 1, "repository": source, "head_repository": source, "path": recovery.WORKFLOW_PATH,
               "head_branch": "main", "event": "schedule", "status": "completed"}
        args = ["recovery", "--repository", "sample/project", "--run-id", "1", "--run-date", self.day]
        for ref, outcome in [("main", 0), ("other", 1)]:
            output = io.StringIO()
            with (patch.object(sys, "argv", args), patch.object(sys, "stdout", output),
                  patch.object(sys, "stderr", io.StringIO()),
                  patch.object(recovery, "api_json", side_effect=[dict(run, head_branch=ref), {"artifacts": []}]),
                  patch.dict(os.environ, {"GH_TOKEN": "test"})):
                self.assertEqual(recovery.main(), outcome)
            self.assertEqual("legacy=false" in output.getvalue(), outcome == 0)

    def test_delivery_has_no_public_upload_or_unverified_success(self):
        path = ROOT / ".github/workflows/daily-top-videos.yml"
        workflow = yaml.safe_load(path.read_text())
        self.assertNotIn("actions/upload-artifact", path.read_text())
        self.assertEqual(workflow["permissions"]["contents"], "read")
        for job in workflow["jobs"].values():
            for step in job.get("steps", []):
                if "BATCH_WORKSPACE_ROOT" in step.get("env", {}):
                    self.assertIn("tools/batch_workspace.py", step["run"])
                    self.assertNotIn("DEEPSEEK_API_KEY", step["env"])
        steps = workflow["jobs"]["collect"]["steps"]
        sync = next(i for i, step in enumerate(steps) if "sync_rendered_clips_to_" in step.get("run", ""))
        self.assertFalse(steps[sync].get("continue-on-error", False))
        self.assertIn("batch_workspace.py publish", steps[sync+1]["run"])
