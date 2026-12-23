"""Voice-following teleprompter: sound matching, pauses, and the cut list that reaches the edit."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.media_store import load_cuts
from app.models import ContentAsset
from app.routers import record
from app.studio_engine import media_tools, voice_track
from app.studio_engine.voice_track import RATE, Listener, align, sound_key

client = TestClient(app)


@pytest.mark.parametrize("a, b", [
    ("stop", "स्टॉप"), ("loss,", "लॉस"), ("hain?", "हैं"), ("nahi", "नहीं"), ("trader", "ट्रेडर"), ("market", "માર્કેટ"),
    ("phone", "फोन"), ("light", "लाइट"), ("percent", "परसेंट"),
])
def test_same_sound_in_two_scripts(a, b):
    assert sound_key(a) == sound_key(b) != ""


def test_align_forgives_mistakes_but_does_not_jump():
    keys = lambda text: [sound_key(w) for w in text.split()]  # noqa: E731
    script = keys("aaj hum stop loss ke baare me baat karenge aur ye bahut zaroori hai")
    assert align(keys("आज हम स्टॉप लॉस"), script) == [0, 1, 2, 3]
    assert align(keys("aaj hum bilkul stop loss"), script) == [0, 1, None, 2, 3]  # an extra word
    assert align(keys("aaj stop loss"), script) == [0, 2, 3]  # a missed word
    assert align(keys("aaj hum hai"), script)[:2] == [0, 1] and align(keys("aaj hum hai"), script)[2] is None
    assert align([], script) == [] and align(keys("aaj"), []) == [None]


class FakeRecognizer:
    """Plays back scripted answers: one per AcceptWaveform call, str = partial, list = finished utterance."""

    answers: list = []

    def __init__(self, *_a):
        self.left, self.now = list(self.answers), ""

    def SetWords(self, _on):
        pass

    def AcceptWaveform(self, _pcm):
        self.now = self.left.pop(0) if self.left else ""
        return isinstance(self.now, list)

    def PartialResult(self):
        return json.dumps({"partial": self.now})

    def Result(self):
        return json.dumps({"result": [{"word": w, "start": s, "end": e} for w, s, e in self.now]})

    def FinalResult(self):
        return json.dumps({"text": ""})


@pytest.fixture()
def listener(monkeypatch):
    import vosk

    monkeypatch.setattr(vosk, "KaldiRecognizer", FakeRecognizer)

    def make(lines, answers):
        monkeypatch.setattr(FakeRecognizer, "answers", answers)
        return Listener(None, lines)

    return make


def second(level=0):
    return level.to_bytes(2, "little", signed=True) * RATE


def test_words_turn_green_stop_with_the_voice_and_can_be_moved(listener):
    took = listener(["aaj hum stop loss", "phir milenge"], ["आज हम", "आज हम", "आज हम स्टॉप", "आज हम स्टॉप", "आज हम स्टॉप आज", ""])
    assert took.feed(second(9000), 0)["pos"] == 2
    assert took.feed(second(), 1) == {"pos": 2, "silent_s": 1.0}  # the reader paused: nothing moves
    assert took.feed(second(9000), 2)["pos"] == 3
    assert took.feed(second(), 3)["pos"] == 4  # one word left in the line and silence: the line is done
    assert took.feed(second(9000), 4, move_to=0)["pos"] == 1  # back to the start; words said before are ignored


def test_cuts_remove_noise_between_known_words_but_only_silence_when_words_are_missing(listener):
    first = [("आज", 1.0, 1.4), ("हम", 1.4, 1.8)]
    noisy_gap = [("स्टॉप", 4.0, 4.5), ("लॉस", 4.5, 5.0)]
    after_missing_words = [("मिलेंगे", 9.0, 9.5)]
    took = listener(["aaj hum stop loss", "phir se jaldi milenge"], [first, noisy_gap, after_missing_words])
    audio = [0, 9000, 9000, 9000, 9000, 9000, 0, 0, 9000, 9000]  # 5-6 s: speech the model missed
    took.feed(b"".join(second(x) for x in audio[:3]), 0)
    took.feed(b"".join(second(x) for x in audio[3:6]), 3)
    took.feed(b"".join(second(x) for x in audio[6:]), 6)
    assert [(c["start"], c["end"], c["after"]) for c in took.cuts()] == [
        (0.0, 1.0, ""), (1.8, 4.0, "aaj hum"), (6.0, 8.0, "hum stop loss"),
    ]


def test_dropped_audio_keeps_the_clock_and_an_unmatched_take_has_no_cuts(listener):
    took = listener(["aaj hum"], [])
    took.feed(second(), -0.5)
    assert took._samples == RATE // 2  # audio from before the recording is dropped
    took.feed(second(), 3)
    assert took._samples == 4 * RATE
    assert took.cuts() == []


def test_listen_api_and_approved_cuts_reach_the_edit(env, listener, monkeypatch):
    monkeypatch.setattr(voice_track, "load_model", lambda _lang: None)
    monkeypatch.setattr(record, "enqueue", lambda *_a, **_k: None)
    listener(["aaj hum"], [[("आज", 1.0, 1.4), ("हम", 1.4, 1.8)]])
    asset = ContentAsset(owner_id=env.user.id, title="T-voice", kind="short", source_type="facecam_recording",
                         script_text="aaj hum", status="draft")
    env.db.add(asset)
    env.db.commit()
    base = f"/api/record/{asset.id}"
    audio = {"content": second(9000) * 2 + second() * 2, "headers": {"Content-Type": "application/octet-stream"}}
    assert client.post(f"{base}/listen/start", json={"language": "xx"}).status_code == 422
    assert client.post(f"{base}/listen/start", json={"language": "hi"}).status_code == 200
    assert client.post(f"{base}/listen?at=nan", **audio).status_code == 400
    assert client.post(f"{base}/listen?at=0", **audio).json()["pos"] == 2
    cuts = client.post(f"{base}/listen/finish").json()["cuts"]
    assert [(c["start"], c["end"]) for c in cuts] == [(0.0, 1.0), (1.8, 4.0)]
    assert client.post(f"{base}/listen?at=1", **audio).status_code == 409  # the take is closed

    def upload(**data):
        asset.status = "draft"
        env.db.commit()
        res = client.post(f"{base}/upload", files={"video": ("r.webm", b"raw", "video/webm")}, data=data)
        env.db.expire_all()
        return res

    assert upload(cuts="[[1.8, -4]]").status_code == 422
    assert upload(cuts="[[1.8, 4.0], [0, 1]]").status_code == 200
    recording = Path(asset.output_path)
    assert load_cuts(recording) == [(0, 1), (1.8, 4.0)]
    ffmpeg_log = "silence_start: 5\nsilence_end: 6\ntime=00:00:08.00"
    monkeypatch.setattr(media_tools, "ffmpeg_bin", lambda: "ffmpeg")
    monkeypatch.setattr(media_tools, "run_process", lambda *_a, **_k: type("R", (), {"stderr": ffmpeg_log}))
    assert media_tools.detect_speech_spans(recording, load_cuts(recording)) == [(0.85, 1.95), (3.85, 8.0)]
    assert upload(cuts="[]").status_code == 200 and load_cuts(recording) == []  # every pause kept
    assert upload().status_code == 200 and load_cuts(recording) is None  # a phone video: silence detection again
    assert media_tools.detect_speech_spans(recording, None) == [(0.0, 5.15), (5.85, 8.0)]
