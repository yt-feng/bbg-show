from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import process_ark_videos as ark  # noqa: E402


class TikHubWorkflowTests(unittest.TestCase):
    def test_key_is_scoped_to_resolver_and_download_steps(self):
        callers = set()
        for path in (ROOT / ".github/workflows").glob("*.yml"):
            workflow = yaml.safe_load(path.read_text())
            self.assertNotIn("TIKHUB_API_KEY", workflow.get("env", {}))
            for job in workflow["jobs"].values():
                self.assertNotIn("TIKHUB_API_KEY", job.get("env", {}))
                for step in job.get("steps", []):
                    script = step.get("run", "")
                    env = step.get("env", {})
                    needs_key = any(name in script for name in (
                        "tools/download_bloomberg_video.py", "tools/process_top_videos.py",
                        "tools/process_ark_videos.py",
                    )) or (path.stem == "daily-china-show" and "tools/resolve_china_show_url.py" in script)
                    if not needs_key:
                        self.assertNotIn("TIKHUB_API_KEY", env, (path, step.get("name")))
                        continue
                    callers.add(path.stem)
                    self.assertEqual(env.get("TIKHUB_API_KEY"), "${{ secrets.TIKHUB_API_KEY }}", path)
                    self.assertNotIn("${{ inputs.url }}", script)
                    if path.stem in {"download-bloomberg", "cut-speaker", "extract-speaker", "render-speaker-full"}:
                        self.assertEqual(env.get("INPUT_URL"), "${{ inputs.url }}")
                        self.assertIn('--url "$INPUT_URL"', script)
        self.assertTrue({"daily-top-videos", "daily-china-show", "daily-ark-invest-videos"} <= callers)


class ArkTikHubTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.output = self.work / "video.mp4"
        self.args = argparse.Namespace(yt_dlp_proxy_mode="auto", yt_dlp_js_runtime="node", yt_dlp_pot_provider_url="")
        self.url = "https://www.youtube.com/watch?v=COmxq7bh-fM"
        self.failure = subprocess.CalledProcessError(1, ["yt-dlp"])
        self.backup = self.enterContext(mock.patch.object(ark.tikhub_youtube, "download"))
        self.enterContext(mock.patch.object(ark, "ytdlp_command", return_value=["yt-dlp"]))
        self.primary = self.enterContext(mock.patch.object(ark, "run", side_effect=self.failure))
        self.proxy = self.enterContext(mock.patch.object(ark, "working_proxy", return_value=None))

    def test_partial_retry_success_never_needs_tikhub(self):
        self.primary.side_effect = [self.failure, None]
        ark.download_video(self.url, self.output, self.work, self.args)
        self.proxy.assert_not_called()
        self.backup.assert_not_called()

    def test_exhausted_youtube_download_uses_same_video_id_once(self):
        self.backup.return_value = True
        ark.download_video(self.url, self.output, self.work, self.args)
        self.proxy.assert_called_once()
        self.backup.assert_called_once_with("COmxq7bh-fM", self.output)

    def test_failed_fallback_still_reports_download_failure(self):
        self.backup.return_value = False
        with self.assertRaisesRegex(RuntimeError, "download failed"):
            ark.download_video(self.url, self.output, self.work, self.args)
        self.backup.assert_called_once()

    def test_non_youtube_failure_never_uses_tikhub(self):
        with self.assertRaisesRegex(RuntimeError, "download failed"):
            ark.download_video("https://example.org/watch?v=COmxq7bh-fM", self.output, self.work, self.args)
        self.backup.assert_not_called()
