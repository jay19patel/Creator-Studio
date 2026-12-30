"""Director: format choice, default picks, looks that change, acting cues, and the facecam path."""

import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

import app.agents.pipeline as pipeline
import app.studio_engine.beat_builder as beat_builder
import app.tasks as tasks
from app.main import app
from app.models import ContentAsset, MediaAsset, PipelineRun, PipelineStage
from app.studio_engine import director, explainer, scene_plan

client = TestClient(app)
SCRIPT = "Most traders lose money fast. Look at this chart of the market. Is your stop loss set? Risk only 1 percent per trade. Follow for more."


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    def offline(*_a, **_k):
        raise RuntimeError("no model")

    monkeypatch.setattr(director, "complete", offline)
    monkeypatch.setattr(scene_plan, "complete", offline)
    monkeypatch.setattr(pipeline, "enqueue", lambda *_a, **_k: None)


@pytest.fixture()
def make(env):
    def add(title="T-direct", script=SCRIPT, **kw):
        asset = ContentAsset(owner_id=env.user.id, title=title, kind="short", source_type="script", script_text=script, status="draft", **kw)
        env.db.add(asset)
        env.db.commit()
        return asset

    env.db.query(ContentAsset).filter(ContentAsset.scene_media.like('%"look"%')).delete(synchronize_session=False)
    env.db.commit()
    return add


def _library(env, kind, name, tags="", rights=True):
    path = env.tmp / name
    path.write_bytes(b"x")
    media = MediaAsset(owner_id=env.user.id, kind=kind, title=name, tags=tags, file_path=str(path), size_bytes=1, rights_confirmed=rights)
    env.db.add(media)
    env.db.commit()
    return media


def test_rules_read_the_script_when_no_ai_answers():
    assert director.rule_analysis("", SCRIPT)["style"] == "trading_breakdown"
    assert director.rule_analysis("", SCRIPT)["recommended"] == "ai_video"
    assert director.rule_analysis("", "I lost my job. My family helped me. I started again.")["recommended"] == "facecam"


def test_ai_answers_are_checked(monkeypatch):
    monkeypatch.setattr(director, "complete", lambda *_a, **_k: '{"style": "made_up", "recommended": "hologram", "reason": "Because", "tone": "Calm"}')
    found = director.analyse("T", SCRIPT)
    assert (found["style"], found["recommended"], found["reason"], found["tone"]) == ("trading_breakdown", "ai_video", "Because", "Calm")


def test_tutorials_get_the_3d_look_and_everything_else_the_neon_marker(env, make):
    for style in director.SCRIPT_VIDEO_STYLES:
        asset = make(f"T-look {style}", style=style)
        director.prepare(env.db, asset)
        look = director.info(asset)["look"]
        assert look == ("iso_tutorial" if style == "tutorial" else "neon_marker") and style in director.LOOKS[look]["styles"]
    undirected = make("T-look none")
    assert director.look_for(env.db, undirected)["fx"] == "marker"


def test_every_style_has_several_looks_and_each_look_renders_css():
    for style in director.SCRIPT_VIDEO_STYLES:
        assert sum(style in v["styles"] for v in director.LOOKS.values()) >= 2, style
    assert len({explainer.look_css(v) for v in director.LOOKS.values()}) == len(director.LOOKS)
    assert explainer.look_css(None) == ""


def test_a_look_fx_reaches_the_page_and_scenes_carry_the_spoken_words(tmp_path):
    gsap = tmp_path / "gsap.min.js"
    gsap.write_text("//", encoding="utf-8")
    spec = {"theme": "dark", "topic": "t", "handle": "@h", "brand": "B", "end": 3.0, "scenes": []}
    for key, look in director.LOOKS.items():
        html = (explainer.write_project(spec, tmp_path / key, gsap, look=look) / "index.html").read_text(encoding="utf-8")
        fx = look.get("fx", "")
        assert ('class="t-dark f-short fx-' in html) == bool(fx) and (f'"fx": "{fx}"' in html) == bool(fx), key
    assert {v.get("fx") for v in director.LOOKS.values()} == {None, *explainer.FX}
    scene = explainer.video_scenes([{"title": "T"}], [None], [(0.0, 2.0, [["Hello", 0.1, 0.4], ["bad"]])], "t")[0]
    assert scene["say"] == [["Hello", 0.1, 0.4]]


def test_choosing_ai_video_preselects_library_files_and_keeps_user_picks(env, make):
    chart = _library(env, "image", "chart.png", "chart, market")
    music = _library(env, "music", "calm.mp3", rights=False)
    asset = make()
    client.post(f"/api/director/{asset.id}/prepare")
    data = client.post(f"/api/director/{asset.id}/choose", json={"format": "ai_video"}).json()
    assert data["brief"]["format"] == "ai_video" and data["brief"]["music_id"] == music.id and not data["brief"]["music_rights_ok"]
    env.db.expire_all()
    assert chart.id in [s["asset_id"] for s in json.loads(asset.scene_media)["scenes"]]

    # The user's changes survive reading the script again.
    client.patch(f"/api/director/{asset.id}", json={"music_id": 0, "look": "night_blue"})
    brief = client.post(f"/api/director/{asset.id}/prepare").json()["brief"]
    assert (brief["music_id"], brief["look"], brief["format"]) == (0, "night_blue", "ai_video")
    env.db.expire_all()
    assert tasks._library_audio(env.db, asset, "music") is None  # "No music" is respected by the render
    assert client.patch(f"/api/director/{asset.id}", json={"look": "nope"}).status_code == 400
    assert client.patch(f"/api/director/{asset.id}", json={"music_id": chart.id}).status_code == 400


def test_music_without_rights_stops_at_the_copyright_check(env, make):
    music = _library(env, "music", "hit.mp3", rights=False)
    asset = make()
    director.choose(env.db, asset, "ai_video")
    video = env.tmp / "v.mp4"
    video.write_bytes(b"v")
    asset.output_path = str(video)
    env.db.commit()
    tasks.task_check_copyright(asset.id)
    env.db.expire_all()
    assert asset.copyright_check.status == "flagged" and "hit.mp3" in asset.copyright_check.details
    music.rights_confirmed = True
    env.db.commit()
    tasks.task_check_copyright(asset.id)
    env.db.expire_all()
    assert asset.copyright_check.status == "clear"


def test_facecam_gets_a_cue_per_line_and_the_upload_continues_the_run(env, make, monkeypatch):
    asset = make()
    run = pipeline.start_run(env.db, env.user.id, asset_id=asset.id)
    run.stage, run.status, run.checkpoint = PipelineStage.production, "awaiting_choice", json.dumps({"ask_format": True})
    env.db.commit()
    assert client.post(f"/api/director/{asset.id}/choose", json={"format": "facecam"}).status_code == 200
    lines = client.get(f"/api/record/{asset.id}").json()["lines"]
    assert [l["text"] for l in lines] == scene_plan.script_lines(SCRIPT)
    assert "pause" in lines[2]["voice"] and "number" in lines[3]["pose"] and all(l["pose"] and l["voice"] for l in lines)

    def edit(asset_id):
        env.db.expire_all()
        out = env.tmp / "done.mp4"
        out.write_bytes(b"v")
        asset.output_path, asset.status = str(out), "done"
        env.db.commit()

    monkeypatch.setattr(pipeline, "task_process_facecam_recording", edit)
    res = client.post(f"/api/record/{asset.id}/upload", files={"video": ("phone.mp4", b"raw", "video/mp4")})
    assert res.status_code == 200
    for _ in range(2):  # production, review
        pipeline.advance_run(run.id)
    env.db.expire_all()
    assert env.db.query(PipelineRun).filter_by(asset_id=asset.id).count() == 1  # same run, not a second one
    assert (run.stage, run.status) == (PipelineStage.review, "awaiting_approval")


def test_making_again_needs_a_new_approval(env, make):
    asset = make()
    director.choose(env.db, asset, "ai_video")
    run = pipeline.make_video(env.db, asset)
    with pytest.raises(ValueError, match="already being made"):
        pipeline.make_video(env.db, asset)
    run.stage, run.status, asset.approved_at = PipelineStage.review, "awaiting_approval", dt.datetime.now(dt.timezone.utc)
    env.db.commit()
    assert pipeline.make_video(env.db, asset).id == run.id
    assert (run.stage, run.status, asset.approved_at) == (PipelineStage.production, "ready", None)
    run.stage, run.status = PipelineStage.learn, "waiting"
    env.db.commit()
    with pytest.raises(ValueError, match="published"):
        pipeline.make_video(env.db, asset)


def test_switching_format_drops_the_old_video_and_busy_videos_are_locked(env, make):
    asset = make(output_path="/x/video.mp4")
    director.choose(env.db, asset, "facecam")
    assert (asset.source_type, asset.output_path) == ("facecam_recording", "")
    asset.status = "processing"
    env.db.commit()
    assert client.post(f"/api/director/{asset.id}/choose", json={"format": "ai_video"}).status_code == 409


def test_format_switched_on_the_script_page_wins_and_planning_again_keeps_the_video(env, make):
    asset = make()
    director.choose(env.db, asset, "ai_video")
    assert client.patch(f"/api/scripts/{asset.id}", json={"source_type": "facecam_recording"}).status_code == 200
    asset.output_path, asset.status = "/x/facecam.mp4", "done"
    env.db.commit()
    assert client.get(f"/api/director/{asset.id}").json()["brief"]["format"] == "facecam"
    assert client.post(f"/api/director/{asset.id}/prepare").status_code == 200  # "Save script and plan again"
    env.db.expire_all()
    assert (asset.source_type, asset.output_path) == ("facecam_recording", "/x/facecam.mp4")
    assert client.post(f"/api/director/{asset.id}/make").status_code == 400  # facecam is made from a recording


def test_ai_graphics_change_but_spoken_words_do_not(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(beat_builder, "get_settings", lambda: SimpleNamespace(llm_model="ollama/x"))
    reply = {"beats": [{"say": "CHANGED", "title": "New *title*", "visual": {"type": t, "lines": ["a", "b"]}, "mood": "sky"} for t in ("words", "flow")]}
    monkeypatch.setattr(beat_builder, "complete", lambda *_a, **_k: json.dumps(reply))
    _topic, beats = beat_builder.build_short_beats("Demo", "First line here. Second line here.")
    assert [b["say"] for b in beats] == ["First line here.", "Second line here."]
    assert [b["visual"]["type"] for b in beats] == ["words", "flow"]


def test_visual_lines_sent_as_objects_are_not_printed_as_code():
    beats = beat_builder._sanitize_beats([{"say": "Stop losing money.", "visual": {"type": "messages", "lines": [
        {"title": "ALERT", "sub": "STOP LOSING REAL MONEY TODAY", "badge": "WARNING"}]}}])
    assert beats[0]["visual"]["lines"] == ["ALERT | STOP LOSING REAL MONEY TODAY | WARNING"]
    starred = beat_builder._sanitize_beats([{"say": "x", "visual": {"type": "menu", "lines": ["*Status*: fast", "* Row two"]}}])
    assert starred[0]["visual"]["lines"] == ["Status: fast", "* Row two"]


def test_a_big_number_that_is_never_spoken_is_dropped(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(beat_builder, "get_settings", lambda: SimpleNamespace(llm_model="ollama/x"))
    reply = {"beats": [{"title": "t", "visual": {"type": "number", "lines": [n, "label"]}} for n in ("1!", "90%")]}
    monkeypatch.setattr(beat_builder, "complete", lambda *_a, **_k: json.dumps(reply))
    _topic, beats = beat_builder.build_short_beats("Demo", "Crops can be saved early. AI is 90 percent sure.")
    assert beats[0]["visual"]["type"] != "number" and beats[1]["visual"]["lines"][0] == "90%"


def test_script_form_saves_a_draft_for_the_director(env):
    body = client.post("/api/scripts", json={"script_text": SCRIPT, "create_as": "director"}).json()
    asset = env.db.get(ContentAsset, body["asset"]["id"])
    assert body["next_view"] == "director" and (asset.status, asset.style) == ("draft", "")
    env.db.delete(asset)
    env.db.commit()


def test_without_ai_two_videos_do_not_share_a_layout():
    lines = ["Plan the whole day early", "Write every single trade down", "Close the screen at noon", "Read your notes at night", "Rest well before the open"]
    layouts = {tuple(b["visual"]["type"] for b in beat_builder._build_beats_heuristic(t, ". ".join(lines) + ".", "explainer")) for t in ("Alpha", "Bravo", "Charlie", "Delta")}
    assert len(layouts) >= 2
    assert all(len(set(layout)) >= 3 for layout in layouts)


def test_facecam_topic_waits_for_the_recording_only(env, monkeypatch):
    monkeypatch.setattr(pipeline, "enqueue", lambda *_a, **_k: None)
    monkeypatch.setattr("app.studio_engine.director.complete", lambda *_a, **_k: "")
    monkeypatch.setattr("app.studio_engine.scene_plan.complete", lambda *_a, **_k: "")
    body = {"script_text": "Risk one percent. Then stop.", "title": "T-own", "create_as": "director"}
    asset_id = client.post("/api/scripts", json=body).json()["asset"]["id"]
    run = pipeline.start_run(env.db, env.user.id, asset_id=asset_id, fmt="facecam")
    for _ in range(3):
        pipeline.advance_run(run.id)
    env.db.expire_all()
    assert (run.stage, run.status) == (PipelineStage.production, "blocked") and "Record" in json.loads(run.checkpoint)["hold"]
    assert env.db.get(ContentAsset, asset_id).source_type == "facecam_recording"
    res = client.post("/api/scripts", json={**body, "title": "T-ai", "format": "ai_video"}).json()
    assert res["next_view"] == "pipeline"
