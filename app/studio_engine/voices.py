"""Voice catalogue + one-line previews for Settings -> Voices, and the per-sentence language/voice plan
shown on the Script page (how a Hindi / Gujarati / English mixed script will be read out)."""

from __future__ import annotations

import functools
import hashlib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from app.config import get_settings
from app.studio_engine import narrator

EDGE_VOICES: list[tuple[str, str, str]] = [  # (ShortName, label, language)
    ("en-US-AndrewMultilingualNeural", "Andrew · multilingual · male", "en"),
    ("en-US-AvaMultilingualNeural", "Ava · multilingual · female", "en"),
    ("en-US-BrianMultilingualNeural", "Brian · multilingual · male", "en"),
    ("en-US-EmmaMultilingualNeural", "Emma · multilingual · female", "en"),
    ("en-IN-PrabhatNeural", "Prabhat · Indian English · male", "en"),
    ("en-IN-NeerjaNeural", "Neerja · Indian English · female", "en"),
    ("hi-IN-MadhurNeural", "Madhur · Hindi · male", "hi"),
    ("hi-IN-SwaraNeural", "Swara · Hindi · female", "hi"),
    ("gu-IN-NiranjanNeural", "Niranjan · Gujarati · male", "gu"),
    ("gu-IN-DhwaniNeural", "Dhwani · Gujarati · female", "gu"),
]
LANGUAGES = {"en": "English", "hi": "Hindi / Hinglish", "gu": "Gujarati"}
SAMPLES: dict[str, dict[str, str]] = {
    "en": {"label": "English", "lang": "en", "text": "Hi! This is how I will read your English scripts."},
    "hi": {"label": "Hindi", "lang": "hi", "text": "नमस्ते! आपकी हिंदी स्क्रिप्ट मैं ऐसे पढ़ूँगी।"},
    "hinglish": {"label": "Hinglish", "lang": "hi", "text": "Aaj hum dekhenge ki trading me risk kaise manage karte hain."},
    "gu": {"label": "Gujarati", "lang": "gu", "text": "નમસ્તે! તમારી ગુજરાતી સ્ક્રિપ્ટ હું આ રીતે વાંચીશ."},
    "mix": {"label": "Gujarati + English", "lang": "gu", "text": "આજે આપણે stop-loss કેવી રીતે set કરવો તે શીખીશું."},
}
_SAY_LANG = {"en_IN": "en", "hi_IN": "hi", "gu_IN": "gu"}


@functools.lru_cache(maxsize=1)
def _say_voices() -> tuple[tuple[str, str], ...]:
    """Indian-language macOS voices installed on this Mac: ((name, lang), ...)."""
    if not shutil.which("say"):
        return ()
    out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=10).stdout
    found = []
    for line in out.splitlines():
        m = re.match(r"^(.+?)\s{2,}([a-z]{2}_[A-Z]{2})\s", line)
        if m and m.group(2) in _SAY_LANG:
            found.append((m.group(1).strip(), _SAY_LANG[m.group(2)]))
    return tuple(found)


def catalogue() -> list[dict]:
    s = get_settings()
    voices = [{"id": vid, "label": label, "lang": lang, "provider": "Microsoft Edge · free"} for vid, label, lang in EDGE_VOICES]
    voices += [{"id": f"say:{name}", "label": f"{name} · macOS (offline)", "lang": lang, "provider": "macOS · free, offline"}
               for name, lang in _say_voices()]
    if s.elevenlabs_api_key:
        voices.append({"id": "elevenlabs", "label": "ElevenLabs (your voice ID)", "lang": "any", "provider": "ElevenLabs · paid"})
    if s.openai_api_key:
        voices.append({"id": "openai:alloy", "label": "OpenAI alloy", "lang": "any", "provider": "OpenAI · paid"})
    return voices


def is_known_voice(voice: str) -> bool:
    return any(v["id"] == voice for v in catalogue())


def preview(voice: str, sample: str) -> Path:
    """MP3 of one sample line in `voice` (cached, so a second play is instant). Raises on failure."""
    text = SAMPLES[sample]["text"]
    folder = get_settings().data_path / "voice_previews"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (hashlib.sha1(f"{voice}|{text}".encode()).hexdigest()[:16] + ".mp3")
    if target.is_file() and target.stat().st_size > 0:
        return target
    audio, _words = narrator.synth_for_voice(voice)(text)
    with tempfile.TemporaryDirectory(prefix="cs-preview-") as tmp:
        raw = Path(tmp) / "raw"
        raw.write_bytes(audio)
        ffmpeg = get_settings().effective_ffmpeg_path or "ffmpeg"
        subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(raw), "-ac", "1", "-b:a", "96k", str(target)],
                       check=True, capture_output=True, timeout=60)
    return target


def voice_plan(text: str) -> dict:
    """Which language each sentence is detected as and which voice will read it."""
    s = get_settings()
    lines = [t for t, _ in narrator.split_sentences([text or ""])]
    main = narrator.detect_language(text or "")
    single = narrator.detect_voice(text or "")
    out = []
    for line in lines:
        lang = narrator.detect_language(line)
        voice = narrator.voice_for_language(lang) if s.voice_mode == "per_line" else single
        out.append({"text": line, "lang": lang, "lang_label": LANGUAGES[lang], "voice": voice, "voice_label": narrator.voice_label(voice)})
    return {"mode": s.voice_mode, "main_lang": main, "main_lang_label": LANGUAGES[main], "lines": out,
            "languages": sorted({line["lang"] for line in out})}
