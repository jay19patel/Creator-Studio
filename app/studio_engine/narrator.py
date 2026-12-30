"""Voiceover synthesis for Shorts: Chatterbox (natural, local, can be the creator's own voice) by default,
Microsoft Edge as the fallback, ElevenLabs / OpenAI with their keys."""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

from app.job_control import checkpoint, fraction

logger = logging.getLogger(__name__)

SAMPLE_RATE = 24000
PAUSE_SENTENCE_S = 0.24
PAUSE_SCENE_S = 0.45
# Every TTS line is cleaned the same way: no rumble, softer "s", an even level from line to line.
_CLEAN_VOICE = "highpass=f=70,deesser=i=0.35,acompressor=threshold=-18dB:ratio=2.5:attack=8:release=120:makeup=1.5"
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+|\n+")
_GUJARATI_RE = re.compile(r"[\u0A80-\u0AFF]")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_HINGLISH_WORDS_RE = re.compile(
    r"\b(hai|hain|kya|mein|nahi|nhi|karo|kardo|karna|aap|aapka|hum|humara|"
    r"batao|bataiye|raha|rahi|rahe|hua|hui|chahiye|theek|thik|accha|achha|"
    r"kaise|kaisa|kaun|kab|kitna|kyun|kyu|samjhe|bhejo|dekho|abhi|yeh|ye|aur|"
    r"aaj|kal|ki|ka|ke|ko|se|bhi|toh|tum|aapko|hamara|apna|apni|lekin|kyunki|sirf|bahut|zyada|"
    r"dekhenge|seekhenge|sikhenge|karenge|banayenge|samjhenge|doston|dosto|bhai|yaar|paisa|paise|"
    r"kabhi|mat|agar|phir|jab|tab|wala|wali|hota|hoti|hoga|chalo|dekhte|samjho|matlab)\b",
    re.I,
)

DEFAULT_VOICES: dict[str, str] = {"en": "chatterbox", "hi": "chatterbox", "gu": "gu-IN-DhwaniNeural"}
# Read the whole video when the chosen voice can't run (no Chatterbox install, no key, offline model).
EDGE_FALLBACK: dict[str, str] = {"en": "en-US-AndrewMultilingualNeural", "hi": "hi-IN-SwaraNeural", "gu": "gu-IN-DhwaniNeural"}


class VoiceSynthesisError(RuntimeError):
    """Raised when Edge TTS narration synthesis or decoding fails."""


def detect_language(text: str) -> str:
    """Detect 'gu', 'hi', or 'en' from script characters and common Hinglish cues."""
    if len(_GUJARATI_RE.findall(text)) >= 2:
        return "gu"
    if len(_DEVANAGARI_RE.findall(text)) >= 2 or len(_HINGLISH_WORDS_RE.findall(text)) >= 2:
        return "hi"
    return "en"


def voice_for_language(lang: str) -> str:
    """The voice chosen in Settings -> Voices for this language (falls back to the built-in default)."""
    from app.config import get_settings

    return (getattr(get_settings(), f"voice_{lang}", "") or "").strip() or DEFAULT_VOICES.get(lang, DEFAULT_VOICES["en"])


def detect_voice(text: str, requested_voice: str = "") -> str:
    """The voice for a whole script: the requested one, else the Settings voice for its main language."""
    candidate = requested_voice.strip()
    if candidate:
        return candidate
    return voice_for_language(detect_language(text))


def my_voice_sample(voice_id: str) -> Path:
    """The recording a local "My voice" is cloned from."""
    from app.config import get_settings

    return get_settings().data_path / "my_voices" / f"{voice_id}.wav"


def voice_label(voice: str) -> str:
    if voice == "chatterbox":
        return "Natural voice · Chatterbox"
    if voice.startswith(("elevenlabs:", "chatterbox:")):
        from app.config import get_settings

        name = next((v.get("name") for v in get_settings().my_voices if v.get("id") == voice[11:]), "")
        return f"Your voice · {name}" if name else voice.split(":")[0].title()
    if voice == "elevenlabs":
        return "ElevenLabs"
    if voice.startswith("openai:"):
        return f"OpenAI TTS · {voice.split(':', 1)[1]}"
    if voice.startswith("say:"):
        return f"macOS · {voice[4:]}"
    return f"Microsoft Edge · {voice}"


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
            communicate = edge_tts.Communicate(text=text, voice=voice, rate="+4%", pitch="+2Hz", boundary="WordBoundary")  # a touch brighter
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
                "-af",
                _CLEAN_VOICE,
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


def _fallback_word_timings(text: str, duration_s: float, start_s: float = 0.0) -> list[list[Any]]:
    """Spread the words over the speech by length: "backtesting" takes longer to say than "ko"."""
    tokens = [tok for tok in text.split() if tok.strip()]
    if not tokens:
        return []
    total = sum(len(tok) + 2 for tok in tokens)
    out, cursor = [], start_s
    for tok in tokens:
        end = cursor + duration_s * (len(tok) + 2) / total
        out.append([tok, round(cursor, 3), round(end, 3)])
        cursor = end
    return out


def script_words(text: str, spans: list[list[Any]]) -> list[list[Any]]:
    """The script's own words with the timing of the spoken ones (which may be in another script, or without
    punctuation): one to one when the counts match, else spread over the real speech by length."""
    timed = [[tok, a + (b - a) * k / len(toks), a + (b - a) * (k + 1) / len(toks)]
             for w, a, b in spans for toks in [str(w).split()] for k, tok in enumerate(toks)]
    shown = text.split()
    if not timed or not shown:
        return []
    if len(timed) == len(shown):
        return [[w, round(a, 3), round(b, 3)] for w, (_t, a, b) in zip(shown, timed)]
    return _fallback_word_timings(text, max(0.3, timed[-1][2] - timed[0][1]), timed[0][1])


def _synth_edge(voice: str):
    def synth(text: str) -> tuple[bytes, list[list[Any]]]:
        from app.studio_engine.chatterbox import to_devanagari

        said = to_devanagari(text) if voice.startswith("hi-") else text  # the Hindi voices mangle romanised words
        audio, words = asyncio.run(_synthesize_edge_with_words(said, voice))
        return audio, script_words(text, words)

    return synth


def _synth_elevenlabs(api_key: str, voice_id: str):
    previous = [""]  # the line read before: with it each line continues the tone instead of restarting flat

    def synth(text: str) -> tuple[bytes, list[list[Any]]]:
        import httpx

        if detect_language(text) == "gu":  # multilingual_v2 has no Gujarati; v3 does
            body: dict[str, Any] = {"text": text, "model_id": "eleven_v3"}
        else:
            body = {
                "text": text,
                "model_id": "eleven_multilingual_v2",
                # less stable + some style = a happier, livelier read; high similarity = closer to a cloned voice
                "voice_settings": {"stability": 0.4, "similarity_boost": 0.85, "style": 0.3, "use_speaker_boost": True},
            }
            if previous[0]:
                body["previous_text"] = previous[0]
        r = httpx.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
            headers={"xi-api-key": api_key, "accept": "audio/mpeg"},
            json=body,
            timeout=60,
        )
        r.raise_for_status()
        previous[0] = text
        return r.content, []  # no word timings: _fallback_word_timings spreads them by length

    return synth


def _synth_openai(api_key: str, voice: str = "alloy"):
    def synth(text: str) -> tuple[bytes, list[list[Any]]]:
        import httpx

        r = httpx.post(
            "https://api.openai.com/v1/audio/speech",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"model": "gpt-4o-mini-tts", "voice": voice, "input": text, "response_format": "mp3",
                  "instructions": "Talk like a happy teacher on YouTube explaining to a friend: smiling, warm, "
                                  "clear and relaxed, natural pace with small pauses. Not like an announcer."},
            timeout=60,
        )
        r.raise_for_status()
        return r.content, []

    return synth


def _synth_macos_say(text: str, voice: str = "") -> tuple[bytes, list[list[Any]]]:
    """Offline macOS system voice (also the last resort). AIFF bytes: ffmpeg sniffs the real format when decoding."""
    with tempfile.TemporaryDirectory(prefix="cs-say-") as tmp:
        out = Path(tmp) / "line.aiff"
        subprocess.run(["say", *(["-v", voice] if voice else []), "-o", str(out), text], check=True, capture_output=True, timeout=60)
        return out.read_bytes(), []


def synth_for_voice(voice: str):
    """A `synth(text) -> (audio_bytes, word_spans)` for any voice id: "chatterbox", "chatterbox:<id>" (a local
    My voice), an Edge ShortName, "say:<Name>", "elevenlabs", "elevenlabs:<voice_id>" (an ElevenLabs My voice) or
    "openai:<voice>". A voice that can't run raises on the first line, so the chain falls back."""
    from app.config import get_settings

    s = get_settings()

    def missing(name: str):
        def fail(_text: str):
            raise RuntimeError(f"{name} key is not set in Settings.")
        return fail

    def missing_sample(_text: str):
        raise RuntimeError("The recording of this voice is gone. Record My voice again in Settings.")

    if voice == "chatterbox" or voice.startswith("chatterbox:"):
        from app.studio_engine import chatterbox

        ref = my_voice_sample(voice[11:]) if voice.startswith("chatterbox:") else None
        if ref is not None and not ref.is_file():
            return missing_sample
        return chatterbox.synth(ref)
    if voice == "elevenlabs" or voice.startswith("elevenlabs:"):
        voice_id = voice.partition(":")[2] or s.elevenlabs_voice_id
        return _synth_elevenlabs(s.elevenlabs_api_key, voice_id) if s.elevenlabs_api_key else missing("ElevenLabs")
    if voice.startswith("openai:"):
        return _synth_openai(s.openai_api_key, voice.split(":", 1)[1]) if s.openai_api_key else missing("OpenAI")
    if voice.startswith("say:"):
        return lambda text: _synth_macos_say(text, voice[4:])
    return _synth_edge(voice)


def _narrate_lines(lines: list[tuple[str, float]], out_wav: Path, ffmpeg_bin: str, synth) -> list[dict[str, Any]]:
    """Run `synth(text) -> (mp3_bytes, word_spans)` over every line into one wav + timed units."""
    units: list[dict[str, Any]] = []
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cursor = 0.0
    with tempfile.TemporaryDirectory(prefix="cs-tts-") as tmp_dir:
        work = Path(tmp_dir)
        with wave.open(str(out_wav), "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(SAMPLE_RATE)
            for i, (text, pause_s) in enumerate(lines):
                checkpoint()
                fraction(i / len(lines), f"Recording voice-over {i + 1}/{len(lines)}")
                mp3_bytes, word_spans = synth(text)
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
    return units


def narration_attempts(text: str, requested_voice: str = "") -> list[tuple[str, Any]]:
    """Provider order: the voice chosen in Settings (Chatterbox by default; ElevenLabs/OpenAI only with their key),
    then the free Edge voice for the script's language, then the offline macOS voice.

    voice_mode "per_line" gives each sentence the Settings voice of its own language, for mixed
    Hindi / Gujarati / English scripts. The whole narration still falls back together.
    """
    from app.config import get_settings

    attempts: list[tuple[str, Any]] = []
    if not requested_voice and get_settings().voice_mode == "per_line":
        langs = sorted({detect_language(t) for t, _ in split_sentences([text])})
        label = "Per-line voices · " + ", ".join(f"{lang}: {voice_for_language(lang)}" for lang in langs)
        attempts.append((label, lambda t: synth_for_voice(voice_for_language(detect_language(t)))(t)))
    else:
        voice = detect_voice(text, requested_voice)
        attempts.append((voice_label(voice), synth_for_voice(voice)))
    fallback = EDGE_FALLBACK[detect_language(text)]
    attempts.append((voice_label(fallback), _synth_edge(fallback)))
    if shutil.which("say"):
        attempts.append(("macOS system voice", _synth_macos_say))
    seen: set[str] = set()
    return [a for a in attempts if not (a[0] in seen or seen.add(a[0]))]


def narrate_beats(
    voiceovers: list[str],
    out_wav: Path,
    *,
    ffmpeg_bin: str,
    requested_voice: str = "",
) -> tuple[list[dict[str, Any]], str]:
    """Synthesize beat voiceovers into `out_wav` and return per-sentence timed units plus
    the provider label that actually ran. A whole narration falls back together so the
    voice never changes mid-video.
    """
    from app.providers import ProviderChainError, run_chain

    lines = split_sentences(voiceovers)
    if not lines:
        raise VoiceSynthesisError("The script has nothing to speak.")

    spoken = " ".join(text for text, _ in lines)
    attempts = [
        (label, lambda synth=synth: _narrate_lines(lines, out_wav, ffmpeg_bin, synth))
        for label, synth in narration_attempts(spoken, requested_voice)
    ]
    try:
        units, label = run_chain("narration", attempts)
    except ProviderChainError as exc:
        raise VoiceSynthesisError(str(exc)) from exc
    logger.info("narration_ready", extra={"provider": label, "sentences": len(units)})
    return units, label
