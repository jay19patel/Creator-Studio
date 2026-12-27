"""Voice catalogue + one-line previews for Settings -> Voices, and the per-sentence language/voice plan
shown on the Script page (how a Hindi / Gujarati / English mixed script will be read out)."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
from pathlib import Path

import httpx

from app.config import get_settings, update_user_settings
from app.studio_engine import narrator

# Only Gujarati keeps a Microsoft voice: Chatterbox reads English and Hindi far more naturally, but not Gujarati.
EDGE_VOICES: list[tuple[str, str, str]] = [  # (ShortName, label, language)
    ("gu-IN-NiranjanNeural", "Niranjan · Gujarati · male", "gu"),
    ("gu-IN-DhwaniNeural", "Dhwani · Gujarati · female", "gu"),
]
_CHATTERBOX_LANGS = ["en", "hi"]
LANGUAGES = {"en": "English", "hi": "Hindi / Hinglish", "gu": "Gujarati"}
SAMPLES: dict[str, dict[str, str]] = {
    "en": {"label": "English", "lang": "en", "text": "Hi! This is how I will read your English scripts."},
    "hi": {"label": "Hindi", "lang": "hi", "text": "नमस्ते! आपकी हिंदी स्क्रिप्ट मैं ऐसे पढ़ूँगी।"},
    "hinglish": {"label": "Hinglish", "lang": "hi", "text": "Aaj hum dekhenge ki trading me risk kaise manage karte hain."},
    "gu": {"label": "Gujarati", "lang": "gu", "text": "નમસ્તે! તમારી ગુજરાતી સ્ક્રિપ્ટ હું આ રીતે વાંચીશ."},
    "mix": {"label": "Gujarati + English", "lang": "gu", "text": "આજે આપણે stop-loss કેવી રીતે set કરવો તે શીખીશું."},
}
def catalogue() -> list[dict]:
    s = get_settings()
    voices = [{"id": "chatterbox", "label": "Natural voice", "lang": "any", "langs": _CHATTERBOX_LANGS,
               "provider": "Chatterbox · free, on this Mac"}]
    voices += [{"id": f"chatterbox:{v['id']}", "label": f"{v.get('name') or 'My voice'} · your voice", "lang": "any",
                "langs": _CHATTERBOX_LANGS, "provider": "Your voice · Chatterbox", "mine": True}
               for v in s.my_voices if v.get("engine") == "chatterbox"]
    voices += [{"id": vid, "label": label, "lang": lang, "provider": "Microsoft Edge · free"} for vid, label, lang in EDGE_VOICES]
    if s.elevenlabs_api_key:
        voices += [{"id": f"elevenlabs:{v['id']}", "label": f"{v.get('name') or 'My voice'} · your voice", "lang": "any",
                    "provider": "Your voice · ElevenLabs", "mine": True} for v in s.my_voices if v.get("engine") != "chatterbox"]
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


def _ffmpeg() -> str:
    return get_settings().effective_ffmpeg_path or "ffmpeg"


def add_local_voice(name: str, audio: bytes) -> dict:
    """Keep the user's recording as a Chatterbox voice: nothing leaves this Mac. The sample is cleaned (rumble,
    hiss, level) because Chatterbox copies the room along with the voice."""
    folder = get_settings().data_path / "my_voices"
    folder.mkdir(parents=True, exist_ok=True)
    voice = {"id": f"cb-{hashlib.sha1(audio).hexdigest()[:12]}", "name": name, "engine": "chatterbox"}
    with tempfile.TemporaryDirectory(prefix="cs-myvoice-") as tmp:
        raw = Path(tmp) / "raw"
        raw.write_bytes(audio)
        subprocess.run([_ffmpeg(), "-v", "error", "-y", "-i", str(raw), "-t", "60",
                        "-af", "highpass=f=70,afftdn=nf=-25,silenceremove=start_periods=1:start_threshold=-45dB,loudnorm=I=-18",
                        "-ac", "1", "-ar", "24000", str(narrator.my_voice_sample(voice["id"]))],
                       check=True, capture_output=True, timeout=120)
    s = get_settings()
    update_user_settings({"my_voices": [*[v for v in s.my_voices if v.get("id") != voice["id"]], voice]})
    return voice


def add_my_voice(name: str, audio: bytes) -> dict:
    """Make a My voice from the user's recording: a local Chatterbox voice, or an ElevenLabs instant clone when
    their key is set and Chatterbox is not installed. Raises on failure."""
    from app.studio_engine import chatterbox

    s = get_settings()
    if chatterbox.installed() or not s.elevenlabs_api_key:
        return add_local_voice(name, audio)
    folder = s.data_path / "my_voices"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cs-myvoice-") as tmp:
        raw, mp3 = Path(tmp) / "raw", Path(tmp) / "sample.mp3"
        raw.write_bytes(audio)
        ffmpeg = s.effective_ffmpeg_path or "ffmpeg"
        subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(raw), "-ac", "1", "-b:a", "192k", str(mp3)],
                       check=True, capture_output=True, timeout=120)
        r = httpx.post("https://api.elevenlabs.io/v1/voices/add", headers={"xi-api-key": s.elevenlabs_api_key},
                       data={"name": name}, files={"files": ("sample.mp3", mp3.read_bytes(), "audio/mpeg")}, timeout=120)
        if not r.is_success:
            raise RuntimeError(f"ElevenLabs said: {r.text[:300]}")
        voice = {"id": r.json()["voice_id"], "name": name}
        shutil.copyfile(mp3, folder / f"{voice['id']}.mp3")
    update_user_settings({"my_voices": [*s.my_voices, voice]})
    return voice


def delete_my_voice(voice_id: str) -> None:
    """Remove a My voice (and its ElevenLabs copy); languages that used it go back to the built-in voice."""
    s = get_settings()
    local = any(v.get("id") == voice_id and v.get("engine") == "chatterbox" for v in s.my_voices)
    if not local:
        try:
            httpx.delete(f"https://api.elevenlabs.io/v1/voices/{voice_id}", headers={"xi-api-key": s.elevenlabs_api_key}, timeout=30)
        except httpx.HTTPError:
            pass  # removed here anyway; it can still be deleted on elevenlabs.io
    updates: dict = {"my_voices": [v for v in s.my_voices if v.get("id") != voice_id]}
    updates |= {f"voice_{lang}": narrator.DEFAULT_VOICES[lang] for lang in LANGUAGES
                if getattr(s, f"voice_{lang}") in (f"elevenlabs:{voice_id}", f"chatterbox:{voice_id}")}
    update_user_settings(updates)
    (s.data_path / "my_voices" / f"{voice_id}.mp3").unlink(missing_ok=True)
    narrator.my_voice_sample(voice_id).unlink(missing_ok=True)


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
