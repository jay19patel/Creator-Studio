"""Voice-following teleprompter: hears the reader offline (Vosk) while they record, finds which script word they
have reached, and lists the pauses the edit can cut.

The script may be Hinglish ("aaj hum") while the model answers in Devanagari ("आज हम"), so words are compared by
how they sound: both sides become a short consonant key.
"""

from __future__ import annotations

import array
import hashlib
import json
import re
import shutil
import sys
import tempfile
import threading
import unicodedata
import zipfile
from difflib import SequenceMatcher
from itertools import accumulate
from pathlib import Path

import httpx

from app.config import get_settings

RATE = 16000  # the page sends 16-bit mono PCM at this rate
MIN_PAUSE_S = 0.7  # same as detect_speech_spans
_FRAME = RATE // 20
_QUIET = 583  # -35 dB, same as detect_speech_spans
_MODEL_URL = "https://alphacephei.com/vosk/models/{}.zip"
MODELS = {  # language: (name, md5 from the Vosk model list)
    "hi": ("vosk-model-small-hi-0.22", "80f1265262c9a8a515f2707498e1b485"),
    "gu": ("vosk-model-small-gu-0.42", "4595a6f0cc0c88fee6eec7d80496fc10"),
    "en": ("vosk-model-small-en-in-0.4", "62fd085f33c8c5fc01a235030e2a1fe3"),
}

_model_lock = threading.Lock()
_loaded: tuple[str, object] | None = None  # only the last language stays in memory


class VoiceTrackError(RuntimeError):
    """Voice following can't start; the page falls back to the timer."""


# ---------- sound keys ----------
# Devanagari letters by offset from U+0900. Gujarati (U+0A80) uses the same offsets.
_INDIC = dict(zip(range(0x15, 0x3A), "k k g g n c c j j n t t d d n t t d d n n p f b b m y r r l l l v s s s h".split()))
_INDIC |= {0x02: "n", 0x01: "n", 0x58: "k", 0x59: "k", 0x5A: "g", 0x5B: "j", 0x5C: "r", 0x5D: "r", 0x5E: "f"}
_LATIN = [(re.compile(a), b) for a, b in (
    ("igh", "i"), ("tion|sion", "sn"), ("ph", "f"), ("sh", "s"), ("ch", "C"), ("c(?=[eiy])", "s"), ("ck|[cq]", "k"),
    ("C", "c"), ("x", "ks"), ("z", "j"), ("w", "v"), ("(?<=[kgtdbjc])h", ""),
    ("(?<=[ae])in$|oon$|yun$", "a"),  # a nasal ending, as in "hain", "hoon", "kyun"
)]


def sound_key(word: str) -> str:
    """Consonants only, e.g. "stop" and "स्टॉप" are both "stp". "#" is a number, "" is only punctuation."""
    text = unicodedata.normalize("NFC", word).lower()
    if any(ch.isdigit() for ch in text):
        return "#"
    out = ""
    for ch in text.rstrip(".,!?;:'\"()।").rstrip("\u0901\u0902\u0a81\u0a82"):  # a nasal ending is barely heard
        code = ord(ch)
        if 0x0900 <= code < 0x0980 or 0x0A80 <= code < 0x0B00:
            offset = code % 0x80
            # A nukta after ज / फ / ड changes little in speech, so it is ignored with the vowels.
            out += _INDIC.get(offset, "a" if 0x04 < offset < 0x15 or 0x3E <= offset < 0x4D else "")
        elif "a" <= ch <= "z":
            out += ch
    if not out:
        return ""
    for pattern, new in _LATIN:
        out = pattern.sub(new, out)
    key = out[0] + re.sub(r"[aeiouyh]", "", out[1:]) if out[0] not in "aeiou" else "a" + re.sub(r"[aeiouyh]", "", out)
    return re.sub(r"(.)\1+", r"\1", key)


def _similar(a: str, b: str) -> float:
    if "#" in (a, b):  # "50%" can be said in many ways
        return 0.5
    if a == b:
        return 1.0 if len(a) > 1 else 0.6
    if min(len(a), len(b)) < 2:
        return 0.0
    ratio = SequenceMatcher(None, a, b).ratio()
    return ratio * 0.9 if ratio >= 0.66 else 0.0


_SKIP_SCRIPT, _SKIP_HEARD = 0.35, 0.05


def align(heard: list[str], script: list[str]) -> list[int | None]:
    """For each heard key, the index of the script key it matches (or None). Order is kept. Skipping script words
    costs, so one common word like "hai" can't pull the reader several words ahead."""
    n, m = len(heard), min(len(script), len(heard) + 15)
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    step = [[""] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        for j in range(m + 1):
            options = []
            if j:
                options.append((best[i][j - 1] - (_SKIP_SCRIPT if script[j - 1] else 0), "script"))
            if i:
                options.append((best[i - 1][j] - _SKIP_HEARD, "heard"))
            if i and j and (score := _similar(heard[i - 1], script[j - 1])):
                options.append((best[i - 1][j - 1] + score, "match"))
            if options:
                best[i][j], step[i][j] = max(options, key=lambda o: o[0])
    out: list[int | None] = [None] * n
    i, j = n, max(range(m + 1), key=lambda col: best[n][col])
    while i or j:
        if step[i][j] == "match":
            i, j = i - 1, j - 1
            out[i] = j
        elif step[i][j] == "heard":
            i -= 1
        else:
            j -= 1
    return out


# ---------- models ----------
def _download(name: str, md5: str, home: Path) -> None:
    home.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=home, prefix=".download-") as tmp:
        archive, digest = Path(tmp) / "model.zip", hashlib.md5(usedforsecurity=False)
        with httpx.stream("GET", _MODEL_URL.format(name), timeout=30, follow_redirects=True) as res, archive.open("wb") as out:
            res.raise_for_status()
            for chunk in res.iter_bytes():
                out.write(chunk)
                digest.update(chunk)
        if digest.hexdigest() != md5:
            raise VoiceTrackError("The voice model did not download correctly. Try again.")
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(tmp)
        shutil.move(Path(tmp) / name, home / name)  # last step, so a half download is never used


def load_model(lang: str):
    """The Vosk model for `lang`; downloads it (36-103 MB) the first time."""
    global _loaded
    try:
        import vosk
    except ImportError as exc:
        raise VoiceTrackError("Voice following is not installed (pip install vosk).") from exc
    name, md5 = MODELS[lang]
    with _model_lock:
        if _loaded is None or _loaded[0] != lang:
            home = get_settings().data_path / "voice-models"
            try:
                if not (home / name).is_dir():
                    _download(name, md5, home)
                vosk.SetLogLevel(-1)
                _loaded = (lang, vosk.Model(str(home / name)))
            except (httpx.HTTPError, OSError, zipfile.BadZipFile) as exc:
                raise VoiceTrackError("Could not download the voice model. Check your internet connection.") from exc
            except VoiceTrackError:
                raise
            except Exception as exc:  # vosk raises a bare Exception
                raise VoiceTrackError(f"The voice model in {home / name} is damaged. Delete that folder and try again.") from exc
        return _loaded[1]


# ---------- one take ----------
class Listener:
    """Follows one take. `feed` gets the microphone audio in order; `cuts` closes the take."""

    def __init__(self, model, lines: list[str]):
        import vosk

        self.words = [w for line in lines for w in line.split()]
        self._line_ends = set(accumulate(len(line.split()) for line in lines))
        self.keys = [sound_key(w) for w in self.words]
        self.pos = 0  # script words already said
        self._base = 0  # where the current utterance started
        self._ignore = 0  # words of this utterance said before the reader moved the prompter by hand
        self._partial = ""
        self._samples = 0
        self._last_word_at = 0  # sample count when the heard text last changed
        self._levels: list[int] = []  # loudest sample of each 50 ms
        self._tail = array.array("h")
        self._heard: list[tuple[float, float, int | None]] = []  # start, end, script index
        self._lock = threading.Lock()
        self._rec = vosk.KaldiRecognizer(model, RATE)
        self._rec.SetWords(True)

    def feed(self, pcm: bytes, at_s: float, move_to: int | None = None) -> dict:
        """`at_s` is the recording time of the first sample: audio the page dropped is filled with silence, so
        the cut times always match the video."""
        with self._lock:
            if move_to is not None:
                self._base = self.pos = max(0, min(len(self.words), move_to))
                self._ignore = len(self._partial.split())
            drift = round(at_s * RATE) - self._samples
            if drift < -_FRAME:
                pcm = pcm[-drift * 2:]
            elif drift > _FRAME:
                self._listen(bytes(drift * 2))
            self._listen(pcm)
            silent = (self._samples - self._last_word_at) / RATE
            if silent >= MIN_PAUSE_S and self.pos and self.pos not in self._line_ends and self.pos + 1 in self._line_ends:
                self.pos += 1  # stopped with one word left: it was said, but not heard well
            return {"pos": self.pos, "silent_s": round(silent, 2)}

    def _listen(self, pcm: bytes) -> None:
        if not pcm:
            return
        self._samples += len(pcm) // 2
        samples = array.array("h", pcm)
        if sys.byteorder == "big":
            samples.byteswap()
        self._tail.extend(samples)
        whole = len(self._tail) - len(self._tail) % _FRAME
        for i in range(0, whole, _FRAME):
            frame = self._tail[i : i + _FRAME]
            self._levels.append(max(max(frame), -min(frame)))
        del self._tail[:whole]
        if self._rec.AcceptWaveform(pcm):
            self._close_utterance(json.loads(self._rec.Result()))
            return
        partial = json.loads(self._rec.PartialResult())["partial"]
        if partial != self._partial:
            self._partial, self._last_word_at = partial, self._samples
            self._advance(partial.split()[self._ignore:])

    def _advance(self, heard: list[str]) -> list[int | None]:
        found = [None if i is None else i + self._base for i in align([sound_key(w) for w in heard], self.keys[self._base:])]
        last = max((i for i in found if i is not None), default=-1)
        self.pos = max(self.pos, last + 1)  # never un-green a word when the model changes its mind
        while self.pos < len(self.keys) and not self.keys[self.pos]:
            self.pos += 1  # a lone dash or emoji is not spoken
        return found

    def _close_utterance(self, result: dict) -> None:
        words = result.get("result", [])
        found = [None] * min(self._ignore, len(words)) + self._advance([w["word"] for w in words[self._ignore:]])
        self._heard += [(w["start"], w["end"], i) for w, i in zip(words, found)]
        self._base, self._ignore, self._partial = self.pos, 0, ""

    def _quiet_run(self, start: float, end: float) -> tuple[float, float]:
        """The longest quiet stretch between two times."""
        best, run = (0, 0), None
        first, last = int(start * 20), min(len(self._levels), int(end * 20))
        for i in range(first, last + 1):
            if i < last and self._levels[i] < _QUIET:
                run = i if run is None else run
            elif run is not None:
                best, run = max(best, (run, i), key=lambda r: r[1] - r[0]), None
        return best[0] / 20, best[1] / 20

    def cuts(self) -> list[dict]:
        """Close the take and list what the edit can remove. Between two neighbouring script words the whole gap
        goes, even with a cough or a fan in it. If script words are missing around the gap, the model may have
        missed real speech, so only true silence goes."""
        with self._lock:
            self._close_utterance(json.loads(self._rec.FinalResult()))
            if not any(i is not None for _s, _e, i in self._heard):
                return []  # nothing matched the script: let the normal silence detection edit this take
            total = self._samples / RATE
            marks = [(0.0, 0.0, -1), *self._heard, (total, total, len(self.words))]
            out = []
            for (_s, start, before), (end, _e, after) in zip(marks, marks[1:]):
                if end - start < MIN_PAUSE_S:
                    continue
                if before is None or after is None or any(self.keys[before + 1 : after]) or after <= before:
                    start, end = self._quiet_run(start, end)
                    if end - start < MIN_PAUSE_S:
                        continue
                said = [i for _s, e, i in self._heard if i is not None and e <= start + 0.01]
                out.append({"start": round(start, 2), "end": round(end, 2),
                            "after": " ".join(self.words[max(0, said[-1] - 2) : said[-1] + 1]) if said else ""})
            return out
