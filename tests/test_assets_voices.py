"""Tests for the Asset library, scene plans + overlays, voices/previews and starter samples."""

import io
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

import app.tasks as tasks
from app import asset_library
from app.main import app
from app.models import ContentAsset, MediaAsset
from app.studio_engine import media_tools, narrator, scene_plan, voices

client = TestClient(app)


@pytest.fixture()
def ws(env):
    folder = env.tmp / "ws"
    client.post("/api/settings", json={"workspace_dir": str(folder)})
    return folder


def _media(env, kind, tags="", title="t", path=None, **kw):
    path = path or (env.tmp / f"{kind}-{title}.bin")
    Path(path).write_bytes(b"x")
    a = MediaAsset(owner_id=env.user.id, kind=kind, title=title, tags=tags, file_path=str(path), **kw)
    env.db.add(a)
    env.db.commit()
    return a


def _script(env, text, **kw):
    a = ContentAsset(owner_id=env.user.id, title="T-scenes", kind="short", source_type=kw.pop("source_type", "script"),
                     script_text=text, status="draft", **kw)
    env.db.add(a)
    env.db.commit()
    return a


# ---------------------------------------------------------------- Asset library

def test_store_upload_validates_and_saves_under_the_workspace(env, ws):
    a = asset_library.store_upload(env.db, env.user.id, kind="image", filename="My Chart.PNG", stream=io.BytesIO(b"png"),
                                   tags="Chart, Nifty ,, ")
    assert Path(a.file_path).parent == ws.resolve() / "Assets" / "image" and Path(a.file_path).read_bytes() == b"png"
    assert a.title == "My Chart" and a.tags == "chart, nifty" and a.size_bytes == 3
    for kind, name, data, msg in (("image", "x.mp3", b"1", "must be one of"), ("music", "x.mp3", b"", "empty"),
                                  ("poster", "x.png", b"1", "Unknown")):
        with pytest.raises(asset_library.AssetUploadError, match=msg):
            asset_library.store_upload(env.db, env.user.id, kind=kind, filename=name, stream=io.BytesIO(data))
    assert not list((ws / "Assets" / "music").glob(".*part"))  # no half-written files left behind


def test_pick_prefers_tag_matches_then_rotates_least_used(env):
    a = _media(env, "music", tags="calm, lofi", title="a")
    b = _media(env, "music", tags="energetic", title="b")
    c = _media(env, "music", tags="", title="c")
    assert asset_library.pick(env.db, env.user.id, "music", "an energetic upbeat video").id == b.id
    picked = []
    for _ in range(3):
        p = asset_library.pick(env.db, env.user.id, "music", "")
        picked.append(p.id)
        asset_library.mark_used(env.db, [p])
    assert sorted(picked) == sorted([a.id, b.id, c.id])  # every track used once before any repeats
    assert asset_library.pick(env.db, env.user.id, "music", "nothing matches", require_match=True) is None
    Path(c.file_path).unlink()
    assert c.id not in {asset_library.pick(env.db, env.user.id, "music", "").id for _ in range(3)}  # missing files skipped


def test_match_score_counts_words_and_phrases():
    assert asset_library.match_score("chart, stop loss, nifty", "Set your stop loss below the Nifty chart") == 4
    assert asset_library.match_score("", "anything") == 0


def test_assets_api_upload_list_update_delete(env, ws):
    res = client.post("/api/assets", data={"kind": "broll", "tags": "city, traffic"},
                      files={"file": ("street.mp4", b"\x00\x00\x00\x18ftypmp42", "video/mp4")})
    assert res.status_code == 200, res.text
    aid = res.json()["asset"]["id"]
    assert client.post("/api/assets", data={"kind": "broll"}, files={"file": ("x.txt", b"1", "text/plain")}).status_code == 400
    listing = client.get("/api/assets?kind=broll&q=traffic").json()
    assert [a["id"] for a in listing["assets"]] == [aid] and listing["counts"]["broll"] >= 1 and "music" in listing["kinds"]
    upd = client.patch(f"/api/assets/{aid}", json={"rights_confirmed": True, "tags": "City, Night"}).json()["asset"]
    assert upd["rights_confirmed"] is True and upd["tags"] == "city, night"
    path = Path(upd["file_path"])
    assert client.delete(f"/api/assets/{aid}").json() == {"ok": True} and not path.exists()
    assert client.delete(f"/api/assets/{aid}").status_code == 404


# ---------------------------------------------------------------- scene plans

def test_rule_needs_marks_only_lines_that_name_something_visual():
    lines = ["Open the dashboard and look at the chart.", "Never risk more than one percent.", "The city market is busy."]
    needs = [n["need"] for n in scene_plan.rule_needs(lines, facecam=False)]
    assert needs == ["image", "none", "broll"]
    assert all(n["need"] != "face" for n in scene_plan.rule_needs(["I honestly think my way works."], facecam=True))


def test_locate_finds_each_line_in_order_including_devanagari():
    words = [["Set", 0.0, 0.3], ["your", 0.3, 0.5], ["stop", 0.5, 0.8], ["loss", 0.8, 1.0], ["first.", 1.0, 1.3],
             ["Set", 3.0, 3.3], ["your", 3.3, 3.5], ["target", 3.5, 3.9], ["नमस्ते", 5.0, 5.6], ["मित्रों", 5.6, 6.2]]
    assert scene_plan.locate("Set your stop loss first.", words) == (0.0, 1.5)
    assert scene_plan.locate("Set your target", words, start_from=1.3)[0] == 3.0  # not the earlier "Set your"
    assert scene_plan.locate("नमस्ते मित्रों", words)[0] == 5.0
    assert scene_plan.locate("completely different words", words) is None
    media = [{"text": "Set your stop loss first.", "path": "a"}, {"text": "not spoken", "path": "b"}, {"text": "Set your target", "path": "c"}]
    assert [m["path"] for m in scene_plan.timed_overlays(media, words)] == ["a", "c"]


def test_build_plan_auto_matches_by_tags_and_keeps_manual_choices(env):
    chart = _media(env, "image", tags="chart, dashboard", title="chart")
    asset = _script(env, "Open the dashboard and look at the chart. Never risk more than one percent.")
    plan = scene_plan.build_plan(env.db, asset, use_ai=False)
    assert plan["planned_by"] == "rules" and plan["scenes"][0]["asset_id"] == chart.id and plan["scenes"][1]["need"] == "none"

    plan["scenes"][1].update(need="image", asset_id=chart.id, manual=True)
    asset.scene_media = json.dumps(plan)
    env.db.commit()
    again = scene_plan.build_plan(env.db, asset, use_ai=False, keep=scene_plan.load_plan(asset))
    assert again["scenes"][1]["manual"] and again["scenes"][1]["asset_id"] == chart.id

    asset.script_text += " New line."
    env.db.commit()
    assert scene_plan.load_plan(asset)["stale"] is True


def test_describe_lists_missing_files_and_unconfirmed_rights(env):
    img = _media(env, "image", tags="chart", title="chart", rights_confirmed=False)
    asset = _script(env, "Look at the chart. The city market is busy.")
    info = scene_plan.describe(env.db, scene_plan.build_plan(env.db, asset, use_ai=False))
    assert info["attached"] == 1 and info["rights_pending"] == [{"index": 0, "asset_id": img.id, "title": "chart"}]
    assert [m["need"] for m in info["missing"]] == ["broll"]


def test_ai_plan_used_when_the_model_answers(env, monkeypatch):
    monkeypatch.setattr(scene_plan, "complete", lambda *a, **k: '[{"need": "broll", "hint": "trader at desk"}, {"need": "face", "hint": "me"}]')
    asset = _script(env, "Trading is hard. I learnt it the slow way.")
    plan = scene_plan.build_plan(env.db, asset)
    assert plan["planned_by"] == "ai" and [s["need"] for s in plan["scenes"]] == ["broll", "face"]
    face = _script(env, "Trading is hard. I learnt it the slow way.", source_type="facecam_recording")
    assert [s["need"] for s in scene_plan.build_plan(env.db, face)["scenes"]] == ["broll", "none"]  # no face cutaway on facecam


def test_scenes_api_plan_attach_detach(env):
    asset = _script(env, "Look at the chart here. Keep it simple.")
    clip = _media(env, "broll", tags="", title="clip")
    first = client.get(f"/api/scripts/{asset.id}/scenes").json()
    assert first["scenes"][0]["need"] == "image" and first["missing"][0]["index"] == 0
    res = client.put(f"/api/scripts/{asset.id}/scenes/1", json={"asset_id": clip.id}).json()
    assert res["scenes"][1]["need"] == "broll" and res["scenes"][1]["asset"]["id"] == clip.id and res["scenes"][1]["manual"]
    res = client.put(f"/api/scripts/{asset.id}/scenes/1", json={"clear_asset": True, "need": "none"}).json()
    assert res["scenes"][1]["asset"] is None
    assert client.put(f"/api/scripts/{asset.id}/scenes/9", json={"need": "image"}).status_code == 404
    assert client.put(f"/api/scripts/{asset.id}/scenes/0", json={"need": "poster"}).status_code == 400


def test_attached_media_is_full_frame_for_facecam_and_face_clips(env):
    face = _media(env, "face", title="me")
    img = _media(env, "image", title="pic")
    for source_type, expected in (("script", [True, False]), ("facecam_recording", [True, True])):
        asset = _script(env, "Line one here. Line two here.", source_type=source_type)
        asset.scene_media = json.dumps({"script_hash": scene_plan.script_hash(asset.script_text), "scenes": [
            {"text": "Line one here.", "need": "face", "hint": "", "asset_id": face.id},
            {"text": "Line two here.", "need": "image", "hint": "", "asset_id": img.id}]})
        env.db.commit()
        media = scene_plan.attached_media(env.db, asset)
        assert [m["full"] for m in media] == expected and [m["media"] for m in media] == ["video", "image"]


def test_copyright_check_flags_files_without_confirmed_rights(env):
    video = env.tmp / "v.mp4"
    video.write_bytes(b"x" * 10)
    img = _media(env, "image", tags="chart", title="Borrowed chart")
    asset = _script(env, "Look at the chart.", output_path=str(video))
    scene_plan.build_plan(env.db, asset, use_ai=False)
    tasks.task_check_copyright(asset.id)
    env.db.expire_all()
    check = env.db.get(ContentAsset, asset.id).copyright_check
    assert check.status == "flagged" and "Borrowed chart" in check.details
    img.rights_confirmed = True
    env.db.commit()
    tasks.task_check_copyright(asset.id)
    env.db.expire_all()
    assert env.db.get(ContentAsset, asset.id).copyright_check.status == "clear"


def test_overlay_media_composites_files_without_changing_length(tmp_path):
    ff = "ffmpeg"
    base, clip, img, out = tmp_path / "base.mp4", tmp_path / "clip.mp4", tmp_path / "img.png", tmp_path / "out.mp4"
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=1080x1920:d=3:r=30", "-c:v", "libx264", "-preset", "ultrafast", str(base)], check=True)
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=1:r=30", "-c:v", "libx264", "-preset", "ultrafast", str(clip)], check=True)
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=400x300", "-frames:v", "1", str(img)], check=True)
    media_tools.overlay_media(base, [{"path": str(img), "media": "image", "start": 0.2, "end": 1.2},
                                     {"path": str(clip), "media": "video", "start": 1.5, "end": 2.9, "full": True}], out)
    from app.studio_engine.renderer import probe_duration_seconds

    assert abs(probe_duration_seconds(out) - 3.0) < 0.2
    # A frame at 0.7s shows the red image inside MEDIA_BOX, and the black base outside it.
    px = subprocess.run([ff, "-v", "error", "-ss", "0.7", "-i", str(out), "-frames:v", "1", "-vf", "crop=2:2:540:1100",
                         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    corner = subprocess.run([ff, "-v", "error", "-ss", "0.7", "-i", str(out), "-frames:v", "1", "-vf", "crop=2:2:10:10",
                             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    assert px[0] > 180 and px[1] < 80 and corner[0] < 40


def test_library_audio_rotates_and_is_none_when_empty(env):
    asset = _script(env, "calm explainer")
    assert tasks._library_audio(env.db, asset, "music") is None  # no bundled fallback any more
    a, b = _media(env, "music", title="a"), _media(env, "music", title="b")
    got = {tasks._library_audio(env.db, asset, "music").name for _ in range(2)}
    assert got == {Path(a.file_path).name, Path(b.file_path).name}


# ---------------------------------------------------------------- voices

def test_voice_catalogue_and_settings_validation(env):
    ids = {v["id"] for v in client.get("/api/voices").json()["voices"]}
    assert {"chatterbox", "gu-IN-DhwaniNeural", "gu-IN-NiranjanNeural"} <= ids  # English and Hindi are read by Chatterbox
    assert client.post("/api/settings", json={"voice_gu": "gu-IN-NiranjanNeural", "voice_mode": "per_line"}).json()["voice_gu"] == "gu-IN-NiranjanNeural"
    assert client.post("/api/settings", json={"voice_hi": "made-up-voice"}).status_code == 400
    assert client.post("/api/settings", json={"voice_mode": "random"}).status_code == 400


def test_voice_plan_shows_each_line_language_and_voice(env):
    client.post("/api/settings", json={"voice_en": "chatterbox", "voice_gu": "gu-IN-NiranjanNeural", "voice_mode": "per_line"})
    plan = client.post("/api/voices/plan", json={"text": "આજે આપણે શીખીશું. This line is English. Aaj hum trading seekhenge."}).json()
    assert [(l["lang"], l["voice"]) for l in plan["lines"]] == [("gu", "gu-IN-NiranjanNeural"), ("en", "chatterbox"), ("hi", plan["lines"][2]["voice"])]
    client.post("/api/settings", json={"voice_mode": "single"})
    single = client.post("/api/voices/plan", json={"text": "This line is English. Aaj hum trading seekhenge."}).json()
    assert len({l["voice"] for l in single["lines"]}) == 1


def test_voice_preview_is_cached_and_errors_are_readable(env, monkeypatch, tmp_path):
    calls = []
    wav = tmp_path / "tone.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=d=0.3", str(wav)], check=True)

    def fake(voice):
        def synth(text):
            calls.append((voice, text))
            return wav.read_bytes(), []
        return synth

    monkeypatch.setattr(narrator, "synth_for_voice", fake)
    for _ in range(2):
        res = client.post("/api/voices/preview", json={"voice": "chatterbox", "sample": "hinglish"})
        assert res.status_code == 200 and res.headers["content-type"] == "audio/mpeg" and len(res.content) > 100
    assert calls == [("chatterbox", voices.SAMPLES["hinglish"]["text"])]  # second play came from the cache
    assert client.post("/api/voices/preview", json={"voice": "nope", "sample": "en"}).status_code == 400
    assert client.post("/api/voices/preview", json={"voice": "chatterbox", "sample": "zz"}).status_code == 400

    def broken(voice):
        return lambda text: (_ for _ in ()).throw(RuntimeError("service closed the connection"))

    monkeypatch.setattr(narrator, "synth_for_voice", broken)
    res = client.post("/api/voices/preview", json={"voice": "gu-IN-DhwaniNeural", "sample": "gu"})
    assert res.status_code == 502 and "service closed" in res.json()["detail"]


def test_my_voice_is_recorded_cloned_and_removed(env, monkeypatch, tmp_path):
    take = tmp_path / "me.webm"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=d=1", "-c:a", "libopus", str(take)], check=True)
    upload = {"data": {"name": " Jay "}, "files": {"sample": ("me.webm", take.read_bytes(), "audio/webm")}}
    from app.studio_engine import chatterbox

    monkeypatch.setattr(chatterbox, "installed", lambda: False)
    local = client.post("/api/voices/mine", **upload).json()["voice"]  # no ElevenLabs key: kept on this Mac for Chatterbox
    assert local["engine"] == "chatterbox" and local["name"] == "Jay" and narrator.my_voice_sample(local["id"]).stat().st_size > 0
    assert client.delete(f"/api/voices/mine/{local['id']}").status_code == 200

    monkeypatch.setenv("ELEVENLABS_API_KEY", "xi-test")  # the settings save copies the key here; undone after the test
    client.post("/api/settings", json={"elevenlabs_api_key": "xi-test"})
    sent = []
    monkeypatch.setattr(httpx, "post", lambda url, **kw: sent.append((url, kw)) or httpx.Response(200, json={"voice_id": "abc123"}, request=httpx.Request("POST", url)))
    monkeypatch.setattr(httpx, "delete", lambda url, **kw: sent.append((url, kw)))
    res = client.post("/api/voices/mine", **upload)
    assert res.status_code == 200 and res.json()["voice"] == {"id": "abc123", "name": "Jay"}
    url, kw = sent[0]
    assert url.endswith("/v1/voices/add") and kw["data"] == {"name": "Jay"} and kw["files"]["files"][2] == "audio/mpeg"
    assert (env.tmp / "my_voices" / "abc123.mp3").stat().st_size > 0

    assert "elevenlabs:abc123" in {x["id"] for x in client.get("/api/voices").json()["voices"]}
    assert client.post("/api/settings", json={"voice_en": "elevenlabs:abc123", "voice_hi": "elevenlabs:abc123"}).status_code == 200
    assert narrator.voice_label("elevenlabs:abc123") == "Your voice · Jay"

    assert client.delete("/api/voices/mine/nope").status_code == 404
    assert client.delete("/api/voices/mine/abc123").status_code == 200
    assert sent[-1][0].endswith("/v1/voices/abc123")
    s = client.get("/api/settings").json()
    assert (s["voice_en"], s["voice_hi"]) == (narrator.DEFAULT_VOICES["en"], narrator.DEFAULT_VOICES["hi"])
    assert not (env.tmp / "my_voices" / "abc123.mp3").exists()


def test_elevenlabs_lines_carry_tone_and_gujarati_uses_v3(monkeypatch):
    bodies = []
    monkeypatch.setattr(httpx, "post", lambda url, **kw: bodies.append(kw["json"]) or httpx.Response(200, content=b"mp3", request=httpx.Request("POST", url)))
    synth = narrator._synth_elevenlabs("k", "v")
    for line in ("Aaj hum trading seekhenge.", "Stop loss ko kabhi mat hatao.", "આજે આપણે શીખીશું."):
        synth(line)
    assert "previous_text" not in bodies[0] and bodies[1]["previous_text"] == "Aaj hum trading seekhenge."
    assert bodies[2]["model_id"] == "eleven_v3" and "previous_text" not in bodies[2]


def test_hinglish_lines_are_detected_as_hindi():
    for line in ("Aaj hum trading seekhenge.", "Stop loss ko kabhi mat hatao.", "Doston, ye system aapka kaam aasaan karta hai."):
        assert narrator.detect_language(line) == "hi", line
    assert narrator.detect_language("Is it a good idea to buy?") == "en"


# ---------------------------------------------------------------- samples

def test_samples_create_editable_scripts(env):
    samples = client.get("/api/scripts/samples").json()["samples"]
    assert {s["key"] for s in samples} == {"intro", "english_tip", "gujarati_mix"}
    created = client.post("/api/scripts/samples/gujarati_mix").json()["script"]
    assert created["status"] == "draft" and "Stop-loss" in created["script_text"]
    assert client.post("/api/scripts/samples/nope").status_code == 404
    env.track(env.db.get(ContentAsset, created["id"]))


def test_per_line_beats_keep_one_beat_per_sentence_when_the_llm_fails(monkeypatch):
    from app.studio_engine import beat_builder

    monkeypatch.setattr(beat_builder, "get_settings", lambda: SimpleNamespace(llm_model="ollama/x"))
    monkeypatch.setattr(beat_builder, "complete", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("model offline")))
    script = "Line one is here. Line two is here. Line three is here. Line four is here. Line five is here. Line six. Line seven. Line eight."
    _topic, beats = beat_builder.build_short_beats("Demo", script)
    assert [b["say"] for b in beats][1:3] == ["Line two is here.", "Line three is here."] and len(beats) == 8


def test_devanagari_rewrite_that_changes_a_number_is_rejected(monkeypatch):
    from app.studio_engine import chatterbox

    line = "Rs 50,000 ka 1% hota hai Rs 500."
    monkeypatch.setattr(chatterbox, "complete", lambda *_a, **_k: '{"text": "आरएस फिफ्टी कांश ० का वन प्रतिशत होता है आरएस फिफ्टी।"}')
    assert chatterbox.to_devanagari(line) == line  # the voice reads the roman line, numbers intact
    monkeypatch.setattr(chatterbox, "complete", lambda *_a, **_k: '{"text": "आरएस ५०,००० का 1% होता है आरएस 500।"}')
    assert chatterbox.to_devanagari(line) == "आरएस ५०,००० का 1% होता है आरएस 500।"


def test_devanagari_checks_every_word_by_sound(monkeypatch):
    from app.studio_engine import chatterbox

    replies = iter(['{"text": "येह पत्ती कितना शोर है, कहाणी"}', '{"patte": "पत्ते"}'])
    monkeypatch.setattr(chatterbox, "complete", lambda *_a, **_k: next(replies))
    assert chatterbox.to_devanagari("Yeh patte kitna sure hai, kahani") == "यह पत्ते कितना श्योर है, कहानी"
    monkeypatch.setattr(chatterbox, "complete", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("offline")))
    assert chatterbox.to_devanagari("Yeh app kaise kaam karti hai.") == "यह ऐप कैसे काम करती है।"  # no model needed
