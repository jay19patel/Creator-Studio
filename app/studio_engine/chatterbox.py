"""Chatterbox: natural local text-to-speech, in its own voice or cloned from the creator's recording.

The model runs in its own venv as chatterbox_server.py, started here on first use and stopped with the app.
Romanised Hinglish is rewritten in Devanagari first: Chatterbox's Hindi voice reads "कभी बिना रिस्क" clearly but
mangles "kabhi bina risk". Whisper listens to every line: a garbled take is made again, and the words get
timings from the real speech so captions and graphics land on them.
"""

from __future__ import annotations

import base64
import difflib
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import get_settings
from app.job_control import checkpoint
from app.llm import complete, extract_json

logger = logging.getLogger(__name__)

SERVER = Path(__file__).with_name("chatterbox_server.py")
LANGS = frozenset({"en", "hi"})  # of the app's languages, Chatterbox speaks these (no Gujarati)
STYLE = {"exaggeration": 0.62, "cfg_weight": 0.4}  # happy and warm like a teacher; lower cfg keeps the pace calm
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_lock = threading.Lock()
_proc: subprocess.Popen | None = None


class ChatterboxError(RuntimeError):
    """The voice server is not installed, did not start, or failed a line."""


def installed() -> bool:
    return (Path(get_settings().chatterbox_venv).expanduser() / "bin" / "python").is_file()


def _alive(url: str) -> bool:
    try:
        return httpx.get(f"{url}/health", timeout=2).is_success
    except httpx.HTTPError:
        return False


def ensure_server(timeout_s: float = 300) -> str:
    """The voice server's URL, starting it here when it isn't running (loading the model takes 20-60 s)."""
    global _proc
    s = get_settings()
    url = s.chatterbox_url.rstrip("/")
    if _alive(url):
        return url
    if urlparse(url).hostname not in ("127.0.0.1", "localhost"):
        raise ChatterboxError(f"The voice server at {url} is not answering.")
    if not installed():
        raise ChatterboxError("The natural voice is not installed yet. Run `make voice` once (about 3 GB).")
    with _lock:
        if _alive(url):
            return url
        if _proc is None or _proc.poll() is not None:
            log = (s.data_path / "chatterbox.log").open("ab")
            python = Path(s.chatterbox_venv).expanduser() / "bin" / "python"
            _proc = subprocess.Popen(
                [str(python), str(SERVER), "--port", str(urlparse(url).port or 8765), "--parent-pid", str(os.getpid())],
                stdout=log, stderr=log, start_new_session=True,
            )
        deadline = time.monotonic() + timeout_s
        while not _alive(url):
            checkpoint()
            if _proc.poll() is not None:
                raise ChatterboxError(f"The voice server stopped while starting. Details: {s.data_path / 'chatterbox.log'}")
            if time.monotonic() > deadline:
                raise ChatterboxError("The voice server took too long to start.")
            time.sleep(2)
    return url


def to_devanagari(line: str) -> str:
    """A romanised Hinglish line in Devanagari with the same words ("kabhi bina risk" -> "कभी बिना रिस्क").
    The line as it was when it already is Devanagari, no AI model answers, or the answer is not a faithful copy
    (a different number of words, or numbers changed: "Rs 500" must not be read out as "fifty")."""
    if _DEVANAGARI.search(line):
        return line
    try:
        raw = complete(
            "Write this Hinglish line in Devanagari script exactly as it is spoken. Do not translate, add or drop "
            "words. Write English words the way they sound (risk -> रिस्क, trading -> ट्रेडिंग, Python -> पाइथन). "
            'Keep numbers as digits. Reply with only JSON: {"text": "..."}\n\n' + line,
            max_tokens=300, timeout=90,
        )
        out = str((extract_json(raw) or {}).get("text") or "").strip()
    except Exception:
        logger.info("devanagari_unavailable_using_roman", exc_info=True)
        return line
    n_in, n_out = len(line.split()), len(out.split())
    if not _DEVANAGARI.search(out) or not 0.6 * n_in <= n_out <= 1.5 * n_in + 1 or _numbers(out) != _numbers(line):
        logger.info("devanagari_rejected", extra={"line": line[:60], "got": out[:60]})
        return line
    return out


def _numbers(text: str) -> list[str]:
    """The numbers in a line ("Rs 50,000" -> ["50000"]): a rewrite that drops or changes one is wrong."""
    return re.findall(r"\d+", text.translate(_DIGITS).replace(",", ""))


def _tokens(text: str) -> list[str]:
    return [t for t in ("".join(ch for ch in w.lower() if ch.isalnum()) for w in text.split()) if t]


def listen(wav: bytes, said: str, lang: str) -> tuple[float, list[list[Any]]]:
    """(how much of `said` Whisper heard, 0..1; its word timings). (1.0, []) when Whisper can't run."""
    from app.studio_engine import media_tools

    with tempfile.NamedTemporaryFile(suffix=".wav") as tmp:
        tmp.write(wav)
        tmp.flush()
        try:
            segments = media_tools.transcribe(Path(tmp.name), prompt=said, language=lang)
        except media_tools.MediaToolError:
            return 1.0, []
    heard = [w for s in segments for w in s["words"]]
    score = difflib.SequenceMatcher(None, _tokens(said), _tokens(" ".join(w[0] for w in heard)), autojunk=False).ratio()
    return score, heard


def synth(ref: Path | None = None):
    """`synth(text) -> (wav_bytes, word_spans)` in Chatterbox's own voice, or the voice of the `ref` recording."""
    from app.studio_engine.facecam_edit import align_to_script
    from app.studio_engine.narrator import _fallback_word_timings, detect_language

    ref_b64 = base64.b64encode(ref.read_bytes()).decode() if ref else ""

    def say(text: str) -> tuple[bytes, list[list[Any]]]:
        lang = detect_language(text)
        if lang not in LANGS:
            raise ChatterboxError("The natural voice can't speak Gujarati yet.")
        url = ensure_server()  # on the first line, so a voice that can't start falls back before anything runs
        said = to_devanagari(text) if lang == "hi" else text
        best: tuple[float, bytes, list[list[Any]]] | None = None
        for take in (0, 1, 2):  # a garbled take is made again with another seed
            r = httpx.post(f"{url}/speak", json={"lines": [said], "lang": lang, "take": take, "ref": ref_b64, **STYLE}, timeout=600)
            if not r.is_success:
                raise ChatterboxError(f"The voice server failed: {r.text[:200]}")
            wav = base64.b64decode(r.json()["wavs"][0])
            score, heard = listen(wav, said, lang)
            if best is None or score > best[0]:
                best = (score, wav, heard)
            if score >= 0.6:
                break
            logger.warning("chatterbox_take_unclear", extra={"take": take, "score": round(score, 2), "line": text[:60]})
        score, wav, heard = best
        if not heard:
            return wav, []
        if said == text:  # Whisper heard the same words the captions show
            return wav, align_to_script(heard, text)
        # Devanagari was spoken, the script's own words are shown: spread them over the real speech
        start, end = float(heard[0][1]), float(heard[-1][2])
        return wav, _fallback_word_timings(text, max(0.3, end - start), start)

    return say
