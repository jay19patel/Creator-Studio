"""Neural voiceover synthesis for Shorts using edge-tts with exact word timestamps."""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SAMPLE_RATE = 24000
PAUSE_SENTENCE_S = 0.24
PAUSE_SCENE_S = 0.45
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+|\n+")
_GUJARATI_RE = re.compile(r"[\u0A80-\u0AFF]")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_HINGLISH_WORDS_RE = re.compile(
    r"\b(hai|hain|kya|mein|nahi|nhi|karo|kardo|karna|aap|aapka|hum|humara|"
    r"batao|bataiye|raha|rahi|rahe|hua|hui|chahiye|theek|thik|accha|achha|"
    r"kaise|kaisa|kaun|kab|kitna|kyun|kyu|samjhe|bhejo|dekho|abhi|yeh|ye|aur)\b",
    re.I,
)

DEFAULT_VOICES: dict[str, str] = {
    "en": "en-US-AndrewMultilingualNeural",
    "hi": "hi-IN-SwaraNeural",
    "gu": "gu-IN-DhwaniNeural",
}


class VoiceSynthesisError(RuntimeError):
    """Raised when Edge TTS narration synthesis or decoding fails."""


def detect_language(text: str) -> str:
    """Detect 'gu', 'hi', or 'en' from script characters and common Hinglish cues."""
    if len(_GUJARATI_RE.findall(text)) >= 2:
        return "gu"
    if len(_DEVANAGARI_RE.findall(text)) >= 2 or len(_HINGLISH_WORDS_RE.findall(text)) >= 2:
        return "hi"
    return "en"


def detect_voice(text: str, requested_voice: str = "") -> str:
    """Pick a matching Microsoft Edge Neural voice for English, Hindi/Hinglish, or Gujarati."""
    candidate = requested_voice.strip()
    if candidate:
        return candidate
    return DEFAULT_VOICES[detect_language(text)]


def split_sentences(voiceovers: list[str]) -> list[tuple[str, float]]:
    """Split each beat's narration into `(sentence, pause_after_seconds)` pairs."""
    out: list[tuple[str, float]] = []
    for text in voiceovers:
        parts = [part.strip() for part in SENTENCE_SPLIT_RE.split(text or "") if re.search(r"\w", part)]
        if not parts:
            continue
        out.extend((part, PAUSE_SENTENCE_S) for part in parts)
        out[-1] = (out[-1][0], PAUSE_SCENE_S)
    return out


async def _synthesize_edge_with_words(text: str, voice: str, *, retries: int = 3) -> tuple[bytes, list[list[Any]]]:
    import edge_tts

    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            communicate = edge_tts.Communicate(text=text, voice=voice, boundary="WordBoundary")
            audio_chunks: list[bytes] = []
            words: list[list[Any]] = []
            async for chunk in communicate.stream():
                ctype = chunk.get("type")
                if ctype == "audio":
                    data = chunk.get("data")
                    if isinstance(data, (bytes, bytearray)):
                        audio_chunks.append(bytes(data))
                elif ctype == "WordBoundary":
                    raw_word = str(chunk.get("text") or "").strip()
                    offset_s = float(chunk.get("offset") or 0) / 10_000_000.0
                    dur_s = float(chunk.get("duration") or 0) / 10_000_000.0
                    if raw_word:
                        words.append([raw_word, round(offset_s, 3), round(offset_s + dur_s, 3)])
            audio = b"".join(audio_chunks)
            if audio:
                return audio, words
            last_exc = VoiceSynthesisError("Edge TTS returned empty audio.")
        except Exception as exc:
            last_exc = exc
        if attempt + 1 < retries:
            await asyncio.sleep(0.5 * (attempt + 1))
    raise VoiceSynthesisError(f"Edge TTS failed after {retries} attempts: {last_exc}") from last_exc


def _decode_mp3_to_pcm24k(mp3_bytes: bytes, work_dir: Path, ffmpeg_bin: str) -> bytes:
    mp3_path = work_dir / "line.mp3"
    wav_path = work_dir / "line.wav"
    mp3_path.write_bytes(mp3_bytes)
    try:
        subprocess.run(
            [
                ffmpeg_bin,
                "-v",
                "error",
                "-y",
                "-i",
                str(mp3_path),
                "-ac",
                "1",
                "-ar",
                str(SAMPLE_RATE),
                "-sample_fmt",
                "s16",
                str(wav_path),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
    except subprocess.CalledProcessError as exc:
        raise VoiceSynthesisError(f"FFmpeg could not decode Edge TTS audio: {exc.stderr.decode(errors='ignore')}") from exc
    with wave.open(str(wav_path), "rb") as reader:
        return reader.readframes(reader.getnframes())


def _fallback_word_timings(text: str, duration_s: float) -> list[list[Any]]:
    tokens = [tok for tok in text.split() if tok.strip()]
    if not tokens:
        return []
    step = duration_s / len(tokens)
    return [[tok, round(idx * step, 3), round((idx + 1) * step, 3)] for idx, tok in enumerate(tokens)]


def narrate_beats(
    voiceovers: list[str],
    out_wav: Path,
    *,
    ffmpeg_bin: str,
    requested_voice: str = "",
) -> tuple[list[dict[str, Any]], str]:
    """Synthesize beat voiceovers into `out_wav` and return per-sentence timed units."""
    lines = split_sentences(voiceovers)
    if not lines:
        raise VoiceSynthesisError("The script has nothing to speak.")

    chosen_voice = detect_voice(" ".join(text for text, _ in lines), requested_voice)
    units: list[dict[str, Any]] = []
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cursor = 0.0

    with tempfile.TemporaryDirectory(prefix="cs-tts-") as tmp_dir:
        work = Path(tmp_dir)
        with wave.open(str(out_wav), "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(SAMPLE_RATE)
            for text, pause_s in lines:
                mp3_bytes, word_spans = asyncio.run(_synthesize_edge_with_words(text, chosen_voice))
                pcm_frames = _decode_mp3_to_pcm24k(mp3_bytes, work, ffmpeg_bin)
                duration_s = len(pcm_frames) / 2.0 / SAMPLE_RATE
                writer.writeframes(pcm_frames + (b"\x00\x00" * int(pause_s * SAMPLE_RATE)))
                spans = word_spans or _fallback_word_timings(text, duration_s)
                units.append(
                    {
                        "text": text,
                        "start": round(cursor, 3),
                        "end": round(cursor + duration_s, 3),
                        "words": [[w, round(cursor + a, 3), round(cursor + b, 3)] for w, a, b in spans],
                    }
                )
                cursor += duration_s + pause_s

    logger.info("edge_tts_narration_ready", extra={"voice": chosen_voice, "sentences": len(units), "duration_s": round(cursor, 2)})
    return units, f"Microsoft Edge · {chosen_voice}"
