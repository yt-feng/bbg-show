"""Offline checks for JianYing narration and the local Kokoro fallback."""
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kc_opening_voice as voice


LINE = "新厂投产之后，每辆车的成本还得看产能利用率。"
CLIENT = {
    "default_device_id": "offline-device",
    "default_iid": "offline-installation",
    "app_id": "offline-app",
    "app_key": "offline-key",
}
RATE = 24000


class OpeningVoiceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, KC_JIANYING_CLIENT=json.dumps(CLIENT)))
        self.connect = Mock()
        self.enterContext(patch.dict(sys.modules, websocket=SimpleNamespace(create_connection=self.connect)))
        self.decode = self.enterContext(patch.object(voice.subprocess, "check_output"))
        self.sleep = self.enterContext(patch.object(voice.time, "sleep"))
        self.engine = self.enterContext(patch.object(voice, "local_engine"))
        self.engine.return_value.generate.return_value = SimpleNamespace(
            samples=np.full(3 * RATE, 0.2, dtype=np.float32), sample_rate=RATE,
        )
        self.pcm = np.linspace(-0.5, 0.5, 3 * RATE, dtype="<f4")
        self.decode.return_value = self.pcm.tobytes()
        self.log = io.StringIO()
        self.enterContext(redirect_stdout(self.log))
        self.enterContext(redirect_stderr(self.log))

    def tearDown(self):
        for sensitive in (*CLIENT.values(), LINE, "wss://"):
            self.assertNotIn(sensitive, self.log.getvalue())

    def test_jianying_default_voice_with_original_speed_and_pitch(self):
        conn = self.connect.return_value
        conn.recv.side_effect = [b"OggS", b"audio", '{"event":"TaskFinished"}']
        samples, rate, speaker = voice.narrate(LINE)
        self.assertEqual((speaker, rate), ("BV001_fast_streaming", RATE))
        np.testing.assert_array_equal(samples, self.pcm)
        start, finish = [json.loads(c.args[0]) for c in conn.send.call_args_list]
        self.assertEqual((start["event"], finish["event"]), ("StartTask", "FinishTask"))
        self.assertEqual(json.loads(start["payload"]), {
            "text": LINE, "speaker": "BV001_fast_streaming",
            "audio_config": {"format": "ogg_opus", "sample_rate": RATE, "bit_rate": 64000},
        })
        self.assertEqual(self.decode.call_args.kwargs["input"], b"OggSaudio")
        self.assertNotIn("-af", self.decode.call_args.args[0])
        conn.close.assert_called_once()
        self.sleep.assert_not_called()
        self.engine.assert_not_called()

    def test_first_timeout_retries_jianying_before_fallback(self):
        conn = Mock()
        conn.recv.side_effect = [b"OggSdata", '{"event":"TaskFinished"}']
        self.connect.side_effect = [TimeoutError("wss://offline-device"), conn]
        samples, rate, speaker = voice.narrate(LINE)
        self.assertEqual((speaker, rate), ("BV001_fast_streaming", RATE))
        np.testing.assert_array_equal(samples, self.pcm)
        self.assertEqual(self.connect.call_count, 2)
        self.sleep.assert_called_once()
        self.engine.assert_not_called()

    def test_repeated_failure_uses_kokoro_without_logging_request(self):
        self.connect.side_effect = RuntimeError(f"wss://offline-device {CLIENT} {LINE}")
        samples, rate, speaker = voice.narrate(LINE)
        self.assertEqual((speaker, rate), ("kokoro-fallback", RATE))
        np.testing.assert_array_equal(samples, self.engine.return_value.generate.return_value.samples)
        self.assertEqual(self.connect.call_count, 2)
        self.engine.return_value.generate.assert_called_once_with(LINE, sid=47, speed=1.02)
        self.assertIn("::warning::", self.log.getvalue())

    def test_missing_configuration_skips_jianying(self):
        del os.environ["KC_JIANYING_CLIENT"]
        self.assertEqual(voice.narrate(LINE)[2], "kokoro-fallback")
        self.connect.assert_not_called()
        self.sleep.assert_not_called()
        self.engine.assert_called_once()

    def test_invalid_streams_are_closed_and_skipped_before_decoding(self):
        conn = self.connect.return_value
        conn.recv.side_effect = [b"invalid", '{"event":"TaskFinished"}', '{"event":"TaskFailed"}']
        self.assertEqual(voice.narrate(LINE)[2], "kokoro-fallback")
        self.assertEqual(conn.close.call_count, 2)
        self.decode.assert_not_called()

    def test_invalid_recordings_are_retried_then_replaced(self):
        for reason, recording in {
            "too short": self.pcm[:RATE],
            "too long": np.ones(13 * RATE),
            "silence": np.zeros(3 * RATE),
            "non-finite": np.full(3 * RATE, np.nan),
        }.items():
            with self.subTest(reason=reason), patch.object(voice, "jianying", return_value=(recording, RATE)) as tts:
                self.assertEqual(voice.narrate(LINE)[2], "kokoro-fallback")
                self.assertEqual(tts.call_args_list, [call(LINE, CLIENT)] * 2)


if __name__ == "__main__":
    unittest.main()
