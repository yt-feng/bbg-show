"""Network-free tests for the YouTube download fallback."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import download_bloomberg_video as downloader
import tikhub_youtube as hub


ID = "ryVATe2W36o"
MEDIA = "https://r1.googlevideo.com/videoplayback?sig=private"


def track(tag):
    return {"itag": tag, "url": MEDIA, "content_length": "5"}


def info(**fields):
    return {"video_id": ID, "is_live": False, "length_seconds": "5594",
            "adaptive_formats": [track(140), track(136)], "formats": [track(18)], **fields}


def chunk(data, bounds):
    resp = io.BytesIO(data)
    resp.status = 206
    resp.headers = {"Content-Range": "bytes " + bounds}
    resp.geturl = lambda: MEDIA
    return resp


class TikHubTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.output = Path(tmp) / "out.mp4"
        self.enterContext(mock.patch.dict(os.environ, TIKHUB_API_KEY="test-only"))
        self.open = self.enterContext(mock.patch.object(hub._opener, "open"))

    def test_no_secret_invalid_id_or_unrelated_endpoint_has_no_calls(self):
        self.assertFalse(hub.download(ID + "!", self.output))
        self.assertFalse(hub.get_data("not_allowed"))
        with mock.patch.dict(os.environ, TIKHUB_API_KEY=""):
            self.assertFalse(hub.download(ID, self.output))
            self.assertFalse(hub.get_data("get_video_info_v2", video_id=ID))
        self.open.assert_not_called()

    def test_reject_foreign_id_live_bad_length_or_untrusted_url(self):
        for data in (info(video_id="different"), info(is_live=True), info(length_seconds=0),
                     info(adaptive_formats=[], formats=[dict(track(18), url="https://googlevideo.com.bad/")])):
            with mock.patch.object(hub, "get_data", return_value=data):
                self.assertFalse(hub.download(ID, self.output))
        self.open.assert_not_called()
        self.assertEqual(list(self.output.parent.iterdir()), [])

    def test_transient_api_error_uses_alternate_detail_endpoint_once(self):
        self.open.side_effect = [HTTPError("url", 400, "", {}, None),
                                 io.BytesIO(b'{"code":200,"data":{"video_id":"verified"}}')]
        with mock.patch.object(hub.time, "sleep"):
            result = hub.get_data("get_video_info_v2", video_id=ID)
        self.assertEqual(result, {"video_id": "verified"})
        self.assertEqual(self.open.call_args.args[0].full_url, hub._API + "get_video_info?video_id=" + ID)
        self.assertEqual(self.open.call_count, 2)
        self.open.side_effect = HTTPError("url", 401, "", {}, None)
        self.assertFalse(hub.get_data("get_video_info_v2", video_id=ID))
        self.assertEqual(self.open.call_count, 3)

    def test_no_api_redirect_or_cross_domain_media_redirect(self):
        redirects = hub._MediaRedirects()
        for src, dst in ((hub._API, MEDIA), (MEDIA, "https://example.com/video"), (MEDIA, "http://x.googlevideo.com/")):
            self.assertIsNone(redirects.redirect_request(Request(src), None, 302, "", {}, dst))
        self.assertIsNotNone(redirects.redirect_request(Request(MEDIA), None, 302, "", {}, MEDIA))

    def test_verified_muxed_media_in_ranges_without_forwarding_authorization(self):
        api = io.BytesIO(json.dumps({"code": 200, "data": info(adaptive_formats=[])}).encode())
        self.open.side_effect = [api, chunk(b"abc", "0-2/5"), chunk(b"de", "3-4/5")]
        with mock.patch.object(hub, "_CHUNK", 3), mock.patch.object(hub, "_validate") as validate:
            self.assertTrue(hub.download(ID, self.output))
        self.assertEqual(self.output.read_bytes(), b"abcde")
        self.assertEqual(validate.call_args.args[1], 5594)
        api_req, first, last = [c.args[0] for c in self.open.call_args_list]
        self.assertEqual(api_req.get_header("Authorization"), "Bearer test-only")
        self.assertFalse(first.has_header("Authorization"))
        self.assertFalse(last.has_header("Authorization"))
        self.assertEqual(last.get_header("Range"), "bytes=3-4")

    def test_separate_tracks_preferred_and_merged_before_atomic_replace(self):
        def merge(cmd, **kwargs):
            self.assertNotIn(MEDIA, cmd)
            Path(cmd[-1]).write_bytes(b"merged")
        def save(row, path):
            path.write_bytes(b"abcde")
        with (mock.patch.object(hub, "get_data", return_value=info()),
              mock.patch.object(hub, "_save_stream", side_effect=save) as calls,
              mock.patch.object(hub.subprocess, "run", side_effect=merge),
              mock.patch.object(hub, "_validate") as check):
            self.assertTrue(hub.download(ID, self.output))
        self.assertEqual([c.args[0]["itag"] for c in calls.call_args_list], [136, 140])
        self.assertEqual(self.output.read_bytes(), b"merged")
        check.assert_called_once()

    def test_wrong_range_or_probe_failure_preserves_prior_file(self):
        self.output.write_bytes(b"prior")
        for bounds in ("1-5/5", "0-4/5"):
            self.open.return_value = chunk(b"abcde", bounds)
            with (mock.patch.object(hub, "get_data", return_value=info(adaptive_formats=[])),
                  mock.patch.object(hub, "_validate", side_effect=ValueError(MEDIA)),
                  mock.patch("sys.stdout", new_callable=io.StringIO) as logs):
                self.assertFalse(hub.download(ID, self.output))
                self.assertNotIn(MEDIA, logs.getvalue())
            self.assertEqual(self.output.read_bytes(), b"prior")
            self.assertEqual(list(self.output.parent.iterdir()), [self.output])

    def test_probe_requires_both_tracks_at_expected_duration(self):
        video = {"codec_type": "video", "duration": "5593.9"}
        for length in (None, 30, 5594):
            tracks = [video]
            if length:
                tracks.append({"codec_type": "audio", "duration": str(length)})
            with mock.patch.object(hub.subprocess, "run", return_value=mock.Mock(stdout=json.dumps({"streams": tracks}))):
                if length == 5594:
                    hub._validate(self.output, 5594)
                else:
                    with self.assertRaises(ValueError):
                        hub._validate(self.output, 5594)

    def test_direct_precedes_tikhub_and_plan_never_contains_signed_url(self):
        work = self.output.parent / "work"
        url = "https://www.youtube.com/watch?v=" + ID
        args = ["--url", url, "--output", str(self.output), "--work-dir", str(work),
                "--no-strategy-cache", "--keep-tmp"]
        for mode in ("direct", "backup", "dry"):
            with (mock.patch.object(downloader, "run_ytdlp_page_downloader", return_value=mode == "direct") as direct,
                  mock.patch.object(downloader, "ensure_subscription") as other,
                  mock.patch.object(downloader, "verify_output"),
                  mock.patch.object(hub, "download", return_value=True) as backup):
                downloader.main(args + (["--dry-run"] if mode == "dry" else []))
                self.assertEqual(direct.call_count, int(mode != "dry"))
                self.assertEqual(backup.call_count, int(mode == "backup"))
                other.assert_not_called()
            plan = json.loads((work / "download_plan.json").read_text())
            self.assertEqual(plan["download_backend"], "tikhub" if mode == "backup" else "yt-dlp")
            self.assertEqual(plan["url"], url)
            self.assertNotIn("test-only", str(plan))
            self.assertNotIn(MEDIA, str(plan))
