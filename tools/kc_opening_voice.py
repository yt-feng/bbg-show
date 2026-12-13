"""Mandarin narration for KC openings. Only the single approved line is sent to TTS."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import time
from functools import lru_cache
from urllib.parse import urlencode
from uuid import uuid4

import numpy as np

SPEAKER = "BV001_fast_streaming"
KOKORO = "kokoro-multi-lang-v1_0"
SHA256 = "60703707bc05ccd48d60e1eb723f38b07d6e474795a0b6a588d7220400e0f7a4"


def jianying(text, client, speaker=SPEAKER):
    import websocket
    endpoint = "wss://sami.bytedance.com/internal/api/v2/ws?"
    params = {"device_id": client["default_device_id"], "iid": client["default_iid"]}
    agent = ("JianyingPro/5.9.0.11632 (Windows 10.0.19045; "
             f"app_id:{client['app_id']}; device_id:{params['device_id']})")
    task = "ai_gen_" + uuid4().hex[:8]
    common = {"appkey": client["app_key"], "namespace": "TTS"}
    payload = {"text": text, "speaker": speaker,
               "audio_config": {"format": "ogg_opus", "sample_rate": 24000, "bit_rate": 64000}}
    start = dict(common, event="StartTask", app_id=client["app_id"], task_id=task,
                 message_id=f"{task}_0", payload=json.dumps(payload, ensure_ascii=False))
    conn = websocket.create_connection(endpoint+urlencode(params), header=[f"User-Agent: {agent}"], timeout=12)
    audio = bytearray()
    try:
        conn.send(json.dumps(start, ensure_ascii=False))
        conn.send(json.dumps(dict(common, event="FinishTask")))
        deadline = time.monotonic() + 20
        while True:
            chunk = conn.recv()
            if not chunk or time.monotonic() > deadline:
                raise TimeoutError("Incomplete JianYing response")
            if isinstance(chunk, bytes):
                audio.extend(chunk)
                if len(audio) > 2_000_000:
                    raise ValueError("Unexpected narration size")
                continue
            event = json.loads(chunk).get("event")
            if event == "TaskFailed":
                raise RuntimeError("JianYing rejected the narration")
            if event == "TaskFinished":
                break
    finally:
        conn.close()
    if not audio.startswith(b"OggS"):
        raise ValueError("Expected an Ogg recording")
    pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-f", "ogg", "-i", "pipe:0",
                                   "-ac", "1", "-ar", "24000", "-f", "f32le", "pipe:1"],
                                  input=audio, timeout=15)
    return np.frombuffer(pcm, dtype="<f4"), 24000


@lru_cache(maxsize=1)
def local_engine():
    import sherpa_onnx as so
    root = Path(os.getenv("RUNNER_TEMP") or tempfile.gettempdir())
    directory = root / KOKORO
    if not (directory / ".ready").is_file():
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            archive = Path(tmp) / "model.tar.bz2"
            subprocess.run(["curl", "-fsSL", "--retry", "2", "--max-time", "180",
                            f"https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/{KOKORO}.tar.bz2",
                            "-o", str(archive)], check=True, timeout=400)
            with archive.open("rb") as handle:
                if hashlib.file_digest(handle, "sha256").hexdigest() != SHA256:
                    raise ValueError("Unexpected fallback voice checksum")
            with tarfile.open(archive) as bundle:
                bundle.extractall(tmp, filter="data")
            (Path(tmp) / KOKORO).rename(directory)
            (directory / ".ready").touch()
    model = so.OfflineTtsKokoroModelConfig(
        model=str(directory / "model.onnx"), voices=str(directory / "voices.bin"),
        tokens=str(directory / "tokens.txt"), data_dir=str(directory / "espeak-ng-data"),
        lexicon=f"{directory}/lexicon-us-en.txt,{directory}/lexicon-zh.txt",
    )
    config = so.OfflineTtsConfig(model=so.OfflineTtsModelConfig(kokoro=model, num_threads=2))
    if not config.validate():
        raise ValueError("Check the Kokoro Mandarin model and lexicon")
    return so.OfflineTts(config)


def narrate(text):
    client = os.environ.get("KC_JIANYING_CLIENT")
    if client:
        for attempt in range(2):
            try:
                samples, rate = jianying(text, json.loads(client))
                if not 1.8 < len(samples)/rate < 12 or not np.isfinite(samples).all() or np.max(np.abs(samples)) < .01:
                    raise ValueError("Invalid recording")
                print(f"KC opening narration: JianYing {SPEAKER}", flush=True)
                return samples, rate, SPEAKER
            except Exception as exc:
                # Network libraries may put the endpoint and client details into their errors.
                print(f"JianYing attempt {attempt+1} failed ({type(exc).__name__})", flush=True)
                if attempt == 0:
                    time.sleep(1)
    print("::warning::JianYing unavailable. Using the local Kokoro fallback.", flush=True)
    voice = local_engine().generate(text, sid=47, speed=1.02)
    return np.asarray(voice.samples, dtype=np.float32), voice.sample_rate, "kokoro-fallback"
