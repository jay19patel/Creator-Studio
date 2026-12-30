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
CLEAR = 0.75  # share of the line Whisper must understand; below it the line is read again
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


# How the everyday words are written, so a small local model can't misspell them (it writes "येह", "कहाणी", and
# "शोर" for "sure"). Words that sound different in Hindi and English (is, main, the) are left to the model.
_SPELLING = dict(pair.split("=") for pair in """
ki=की do=दो yeh=यह ye=ये woh=वह wo=वो hai=है hain=हैं tha=था thi=थी ho=हो hoga=होगा hogi=होगी hota=होता hoti=होती hote=होते hua=हुआ hui=हुई hue=हुए
hoon=हूँ hun=हूँ ka=का ke=के ko=को se=से me=में mein=में ne=ने par=पर pe=पे tak=तक aur=और ya=या to=तो toh=तो bhi=भी hi=ही na=ना nahi=नहीं
nahin=नहीं mat=मत bina=बिना sirf=सिर्फ bas=बस ab=अब abhi=अभी aaj=आज kal=कल phir=फिर fir=फिर jab=जब tab=तब kab=कब kabhi=कभी
hamesha=हमेशा pehle=पहले pehla=पहला pehli=पहली baad=बाद kya=क्या kyun=क्यों kyu=क्यों kyon=क्यों kyunki=क्योंकि kaise=कैसे kaisa=कैसा kaisi=कैसी
kaun=कौन kaunsa=कौनसा kahan=कहाँ yahan=यहाँ wahan=वहाँ yahi=यही wahi=वही kitna=कितना kitne=कितने kitni=कितनी kuch=कुछ koi=कोई sab=सब
sabse=सबसे bahut=बहुत zyada=ज़्यादा jyada=ज़्यादा thoda=थोड़ा bada=बड़ा badi=बड़ी bade=बड़े chhota=छोटा chota=छोटा chhoti=छोटी naya=नया nayi=नई naye=नए
accha=अच्छा achha=अच्छा sahi=सही galat=गलत galti=गलती zaroor=ज़रूर zaroori=ज़रूरी aap=आप aapka=आपका aapki=आपकी aapke=आपके aapko=आपको aapne=आपने
hum=हम hume=हमें humein=हमें humara=हमारा hamara=हमारा mera=मेरा meri=मेरी mere=मेरे mujhe=मुझे maine=मैंने apna=अपना apni=अपनी apne=अपने
isse=इससे usse=उससे iska=इसका iski=इसकी iske=इसके uska=उसका uski=उसकी uske=उसके isliye=इसलिए lekin=लेकिन agar=अगर jaise=जैसे aisi=ऐसी aisa=ऐसा aise=ऐसे
karo=करो karna=करना karne=करने karta=करता karti=करती karte=करते karke=करके kar=कर kiya=किया karenge=करेंगे dekho=देखो dekhna=देखना dekhenge=देखेंगे
seekho=सीखो seekha=सीखा seekhoge=सीखोगे seekhenge=सीखेंगे samjho=समझो batao=बताओ batati=बताती batata=बताता chahiye=चाहिए raha=रहा rahi=रही rahe=रहे
gaya=गया gayi=गई gaye=गए jata=जाता jaati=जाती jaata=जाता aata=आता aati=आती chalta=चलता chalti=चलती chalao=चलाओ kholo=खोलो banao=बनाओ rakho=रखो yaad=याद
milta=मिलता milti=मिलती milata=मिलाता kaam=काम naam=नाम baat=बात kahani=कहानी din=दिन paisa=पैसा paise=पैसे log=लोग dosto=दोस्तो doston=दोस्तों asal=असल asli=असली
step=स्टेप one=वन two=टू three=थ्री four=फोर five=फाइव six=सिक्स seven=सेवन ek=एक teen=तीन app=ऐप ai=एआई sure=श्योर percent=परसेंट photo=फोटो video=वीडियो
second=सेकंड minute=मिनट comment=कमेंट follow=फॉलो save=सेव code=कोड python=पाइथन install=इंस्टॉल terminal=टर्मिनल internet=इंटरनेट computer=कंप्यूटर mobile=मोबाइल
risk=रिस्क trading=ट्रेडिंग market=मार्केट loss=लॉस profit=प्रॉफिट demo=डेमो news=न्यूज़ free=फ्री simple=सिंपल formula=फॉर्मूला expert=एक्सपर्ट doctor=डॉक्टर
""".split())
_ROMAN = re.compile("[a-z]", re.I)
_WORD = re.compile(r"^(\W*)(.*?)(\W*)$", re.S)


_ENDINGS = {"a": "ाआ", "e": "ेएै", "i": "िीइई", "o": "ोओौ", "u": "ुूउऊ"}


def _sounds_like(word: str, out: str) -> bool:
    """Whether Devanagari `out` reads as the roman `word`: the same consonants, and no other vowel at the end
    ("patte" is not "पत्ती"; a silent English "e", as in phone, is fine)."""
    from app.studio_engine.voice_track import _similar, sound_key

    if not _DEVANAGARI.search(out) or re.search("[a-z]", out, re.I) or not _similar(sound_key(word), sound_key(out)):
        return False
    last, wanted = out.rstrip(".,!?;:।\"')")[-1:], _ENDINGS.get(word[-1:].lower())
    return wanted is None or last in wanted or last not in "".join(_ENDINGS.values())


def _spell(word: str, out: str = "") -> str:
    """One word in Devanagari: the fixed spelling, else the model's `out` when it sounds like the word, else the word
    as it was. Numbers are never changed."""
    before, core, after = _WORD.match(word).groups()
    if fixed := _SPELLING.get(core.lower()):
        return before + fixed + after.replace(".", "।")
    if any(ch.isdigit() for ch in core):
        return out if out and _numbers(out) == _numbers(core) else word
    return out if core and out and _sounds_like(core, out) else word


def _ask(prompt: str) -> Any:
    for _ in range(2):  # a line takes about 5 s; a local model that hangs is asked again instead of waited for
        try:
            return extract_json(complete(prompt, max_tokens=600, timeout=25))
        except Exception:
            logger.info("devanagari_model_failed", exc_info=True)
    return None


def to_devanagari(line: str) -> str:
    """A romanised Hinglish line in Devanagari with the same words ("kabhi bina risk" -> "कभी बिना रिस्क"). Each
    word is checked by its sound, so one bad word never spoils the line. Without an AI model the everyday words are
    still written; the line stays as it was when it already is Devanagari or the model changed its words or numbers."""
    if _DEVANAGARI.search(line):
        return line
    words = line.split()
    spelled = [_spell(w) for w in words]
    if not any(map(_ROMAN.search, spelled)):
        return " ".join(spelled)
    how = ("in correct Hindi spelling, English words the way they sound (risk -> रिस्क, trading -> ट्रेडिंग, launch -> लॉन्च). "
           "Leave no Latin letters. ")
    data = _ask("Write this Hinglish line in Devanagari script exactly as it is spoken, " + how + "Do not translate, add, drop, "
                'join or split words. Keep numbers as digits. Reply with only JSON: {"text": "..."}\n\n' + line)
    out = str(data.get("text") or "").split() if isinstance(data, dict) else []
    if len(out) == len(words):
        spelled = [_spell(w, o) for w, o in zip(words, out)]
    elif out and _numbers(line) != _numbers(" ".join(out)):
        logger.info("devanagari_rejected", extra={"line": line[:60], "got": " ".join(out)[:60]})
        return line
    left = list(dict.fromkeys(m[2] for w in spelled if _ROMAN.search(w) and (m := _WORD.match(w))))
    if left and data is not None:  # only the words that went wrong, one by one
        data = _ask("Write each of these spoken Hinglish words in Devanagari, " + how + f"The sentence was: {line}\n"
                    'Reply with only JSON, one entry per word: {"word": "देवनागरी"}\n\nWords: ' + ", ".join(left))
        fixes = {str(k).lower(): v for k, v in data.items()} if isinstance(data, dict) else {}
        for k, w in enumerate(spelled):
            before, core, after = _WORD.match(w).groups()
            if _ROMAN.search(w) and _sounds_like(core, fix := str(fixes.get(core.lower()) or "").strip()) and " " not in fix:
                spelled[k] = before + fix + after.replace(".", "।")
    return " ".join(spelled)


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
    from app.studio_engine.narrator import detect_language, script_words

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
            if score >= CLEAR:
                break
            logger.warning("chatterbox_take_unclear", extra={"take": take, "score": round(score, 2), "line": text[:60]})
        score, wav, heard = best
        if not heard:
            return wav, []
        # Devanagari was spoken, the script's own words are shown
        return wav, script_words(text, align_to_script(heard, said))

    return say
