"""Exercise the actual transcription decoder without downloading a model."""

import tempfile
import unittest
import wave
from pathlib import Path

from faster_whisper.audio import decode_audio


class AudioDecodeTests(unittest.TestCase):
    def test_decode_mono_pcm_from_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.wav"
            with wave.open(str(path), "wb") as audio:
                audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                audio.writeframes(b"\x00\x20" * 1600)

            samples = decode_audio(str(path), sampling_rate=16000)

        self.assertEqual(samples.shape, (1600,))
        self.assertAlmostEqual(float(samples.mean()), 0.25)
