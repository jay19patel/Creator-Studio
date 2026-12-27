"""Standalone Chatterbox (MIT) local TTS & voice-cloning server, shared with the Hello-Guys project.

It runs in its own venv (torch is far too heavy for the app's sidecar); app/studio_engine/chatterbox.py starts
it on first use and talks to it over HTTP. Never imported by the app.

Usage:
    <chatterbox-venv>/bin/python app/studio_engine/chatterbox_server.py [--port 8765] [--parent-pid PID]

Optional env:
    CHATTERBOX_API_KEY=<secret>  Require Bearer auth on POST /speak (recommended for ngrok)
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import io
import json
import logging
import os
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

# The app's own chatterbox.py sits beside this file and would shadow the chatterbox package.
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != Path(__file__).resolve().parent]

import torch
import torchaudio

parser = argparse.ArgumentParser()
parser.add_argument("--host", default="127.0.0.1")
parser.add_argument("--port", type=int, default=8765)
parser.add_argument("--parent-pid", type=int, default=0, help="exit when this process is gone (the app)")
args = parser.parse_args()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

device = (
    "cuda"
    if torch.cuda.is_available()
    else "mps"
    if torch.backends.mps.is_available()
    else "cpu"
)
_orig_load = torch.load
torch.load = lambda *a, **kw: _orig_load(*a, **{**kw, "map_location": torch.device(device)})

from chatterbox.mtl_tts import ChatterboxMultilingualTTS  # noqa: E402

model = ChatterboxMultilingualTTS.from_pretrained(device=device)
DEFAULT_CONDS = model.conds
STYLE = {"exaggeration": 0.4, "cfg_weight": 0.5}
SEED = 1234
CACHE = Path.home() / ".cache" / "hello-guys-chatterbox"
CACHE.mkdir(parents=True, exist_ok=True)
VOICES: dict[str, Any] = {}
TOKENS_PER_S = 25
LIMIT_VERSION = 2
cap = {"tokens": 1000}
_inference = model.t3.inference


def _capped(*a: Any, **kw: Any) -> Any:
    limit = min(kw.get("max_new_tokens") or 1000, cap["tokens"])
    return _inference(*a, **{**kw, "max_new_tokens": limit})


model.t3.inference = _capped
logging.info("Chatterbox ready on %s, listening on http://%s:%d", device, args.host, args.port)


def use_voice(ref: bytes, exaggeration: float) -> str:
    """Prepare or fetch cached speaker conditioning embeddings for `ref` WAV."""
    if not ref:
        model.conds = DEFAULT_CONDS
        return ""
    vid = hashlib.sha256(ref + str(exaggeration).encode()).hexdigest()[:16]
    if vid not in VOICES:
        with tempfile.NamedTemporaryFile(suffix=".wav") as tmp_file:
            tmp_file.write(ref)
            tmp_file.flush()
            model.prepare_conditionals(tmp_file.name, exaggeration=exaggeration)
        VOICES[vid] = model.conds
        logging.info("prepared voice clone %s", vid)
    model.conds = VOICES[vid]
    return vid


def say(text: str, lang: str, take: int, style: dict[str, float]) -> torch.Tensor:
    """Synthesize one sentence and retry cooler temperatures if Chatterbox babbles."""
    limit = 2.5 + len(text) / 5
    best: tuple[torch.Tensor, float] | None = None
    cap["tokens"] = int(TOKENS_PER_S * limit * 1.3)
    for temperature in (0.6, 0.5, 0.4):
        torch.manual_seed(SEED + take)
        wav = model.generate(text, language_id=lang, temperature=temperature, **style)
        seconds = wav.shape[-1] / model.sr
        if best is None or seconds < best[1]:
            best = (wav, seconds)
        if seconds <= limit:
            break
        logging.warning("%.1fs for %d chars (limit %.1fs), retrying", seconds, len(text), limit)
    if best is None:
        raise RuntimeError("Chatterbox generated empty waveform")
    return best[0]


class SpeakHandler(BaseHTTPRequestHandler):
    """Minimal HTTP handler exposing /health and POST /speak."""

    def do_GET(self) -> None:
        """Respond cleanly to / or /health probes."""
        if self.path not in ("/", "/health"):
            self._reply(404, {"error": "GET / or /health"})
            return
        self._reply(200, {"ok": True, "device": device})

    def do_POST(self) -> None:
        """Synthesize WAV audio for a list of lines with optional reference WAV clone."""
        expected_key = (os.environ.get("CHATTERBOX_API_KEY") or "").strip()
        if expected_key:
            auth = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
            if not auth or not hmac.compare_digest(auth, expected_key):
                self._reply(401, {"error": "Invalid or missing Chatterbox API key."})
                return
        if self.path != "/speak":
            self._reply(404, {"error": "POST /speak"})
            return
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            lines = [str(x) for x in body["lines"]]
            lang = str(body.get("lang", "en"))
            take = int(body.get("take", 0))
            ref = base64.b64decode(body.get("ref") or "")
            style = {k: min(2.0, max(0.0, float(body.get(k, v)))) for k, v in STYLE.items()}
        except (ValueError, KeyError, TypeError) as exc:
            self._reply(400, {"error": f"bad request: {exc}"})
            return

        vid = use_voice(ref, style["exaggeration"])
        wavs: list[str] = []
        for idx, text in enumerate(lines):
            cache_key = json.dumps([text, lang, take, SEED, style, vid, LIMIT_VERSION])
            hit = CACHE / f"{hashlib.sha256(cache_key.encode()).hexdigest()}.wav"
            cached = hit.exists()
            if cached:
                raw = hit.read_bytes()
            else:
                buf = io.BytesIO()
                torchaudio.save(
                    buf,
                    say(text, lang, take, style).cpu(),
                    model.sr,
                    format="wav",
                    encoding="PCM_S",
                    bits_per_sample=16,
                )
                raw = buf.getvalue()
                hit.write_bytes(raw)
            wavs.append(base64.b64encode(raw).decode())
            logging.info("line %d/%d %s", idx + 1, len(lines), "cache" if cached else "done")
        self._reply(200, {"wavs": wavs})

    def _reply(self, code: int, data: dict[str, Any]) -> None:
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def _exit_with_parent() -> None:
    """The model holds gigabytes of memory: never outlive the app that started it."""
    import threading
    import time

    def watch() -> None:
        while True:
            time.sleep(5)
            try:
                os.kill(args.parent_pid, 0)
            except OSError:
                os._exit(0)

    threading.Thread(target=watch, daemon=True).start()


if args.parent_pid:
    _exit_with_parent()
HTTPServer((args.host, args.port), SpeakHandler).serve_forever()
