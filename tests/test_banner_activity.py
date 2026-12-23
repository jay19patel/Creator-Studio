"""Tests for the Banner studio, font assets, job progress / the activity dock, and the unified pipeline list."""

import datetime as dt
import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.job_control as jc
import app.routers.channel_profile as profile_router
from app import asset_library, banner_studio
from app.banner_generator import BUILTIN_FONTS, render_channel_banner_png
from app.main import app
from app.models import BackgroundJob, ContentAsset, PipelineRun, PipelineStage

client = TestClient(app)
FONT = BUILTIN_FONTS["inter-bold"][1]


@pytest.fixture()
def ws(env):
    client.post("/api/settings", json={"workspace_dir": str(env.tmp / "ws")})
    return env.tmp / "ws"


def _image(env, name="bg.png", size=(800, 450), color="navy"):
    from PIL import Image

    path = env.tmp / name
    Image.new("RGB", size, color).save(path)
    return path


def _upload(env, kind, path, tags=""):
    return asset_library.store_upload(env.db, env.user.id, kind=kind, filename=Path(path).name, stream=open(path, "rb"), tags=tags)


# ---------------------------------------------------------------- fonts + banner rendering

def test_font_assets_validate_the_file(env, ws):
    font = _upload(env, "font", FONT)
    assert font.kind == "font" and Path(font.file_path).suffix == ".ttf"
    with pytest.raises(asset_library.AssetUploadError, match="can't be read"):
        asset_library.store_upload(env.db, env.user.id, kind="font", filename="broken.ttf", stream=io.BytesIO(b"not a font"))
    assert not list((ws / "Assets" / "font").glob("*broken*"))


def test_banner_renders_with_library_background_logo_and_fonts(env, tmp_path):
    from PIL import Image

    out = render_channel_banner_png(title="My Channel", tagline="Tips every week", theme_key="emerald_dev", output_path=tmp_path / "b.png",
                                    background_path=_image(env), logo_path=_image(env, "logo.png", (300, 300), "red"),
                                    title_font=(BUILTIN_FONTS["serif"][1], None), tagline_font=(FONT, "Medium"))
    assert Image.open(out).size == (2560, 1440)
    preview = render_channel_banner_png(title="My Channel", tagline="", output_path=tmp_path / "p.jpg", preview=True)
    assert Image.open(preview).size == (1280, 720) and Image.open(preview).format == "JPEG"
    # A broken uploaded font falls back instead of failing the render.
    bad = tmp_path / "bad.ttf"
    bad.write_bytes(b"x")
    render_channel_banner_png(title="X", tagline="Y", output_path=tmp_path / "c.png", title_font=(bad, None))


def test_indic_text_switches_to_a_font_that_has_the_letters():
    from app.banner_generator import font_for_text

    hindi = font_for_text("हिंदी टिप्स", (FONT, "Bold"), 40)
    assert "Devanagari" in Path(hindi.path).name
    assert Path(font_for_text("Hello", (FONT, "Bold"), 40).path).name == FONT.name
    if "gujarati" in BUILTIN_FONTS:
        assert "Gujarati" in Path(font_for_text("નમસ્તે", None, 40).path).name


def test_banner_style_validation_and_auto_background_rotation(env, ws):
    ch = env.make_channel()
    img = _upload(env, "image", _image(env), tags="banner")
    font = _upload(env, "font", FONT)
    ok = banner_studio.validate_style(env.db, env.user.id, {"theme": "sunset_bold", "background": f"asset:{img.id}",
                                                           "logo_asset_id": img.id, "title_font": f"asset:{font.id}"})
    assert ok["tagline_font"] == "builtin:inter-medium"
    for bad in ({"theme": "pink"}, {"background": "asset:999999"}, {"background": "photo"}, {"title_font": "builtin:comic"},
                {"title_font": f"asset:{img.id}"}, {"logo_asset_id": 999999}):
        with pytest.raises(banner_studio.BannerStyleError):
            banner_studio.validate_style(env.db, env.user.id, bad)
    path, used = banner_studio.render(env.db, ch, style={**banner_studio.DEFAULT_STYLE, "background": "auto"}, title="T", tagline="", preview=True)
    assert used.id == img.id and path.is_file()
    opts = banner_studio.options(env.db, env.user.id)
    assert {"id": f"asset:{font.id}"}.items() <= next(f for f in opts["fonts"] if f["id"] == f"asset:{font.id}").items()
    assert len(opts["themes"]["tech_blue"]["colors"]) == 4 and opts["backgrounds"][0]["id"] == img.id


def test_banner_studio_api_preview_save_publish(env, ws, monkeypatch):
    ch = env.make_channel(handle="@mine")
    studio = client.get(f"/api/channel-profile/{ch.id}/banner-studio").json()
    assert studio["style"]["background"] == "gradient" and any(f["id"] == "builtin:serif" for f in studio["fonts"])
    res = client.post(f"/api/channel-profile/{ch.id}/banner-preview", json={"style": {"theme": "creator_red"}, "tagline": "Hi"})
    assert res.status_code == 200 and res.headers["content-type"] == "image/jpeg" and res.content[:2] == b"\xff\xd8"
    assert client.post(f"/api/channel-profile/{ch.id}/banner-preview", json={"style": {"theme": "pink"}}).status_code == 400
    assert client.put(f"/api/channel-profile/{ch.id}/banner-style", json={"style": {"title_font": "builtin:serif"}, "tagline": "Weekly"}).json()["ok"]
    env.db.refresh(ch)
    assert json.loads(ch.banner_style)["title_font"] == "builtin:serif" and ch.banner_tagline == "Weekly"

    uploads = []

    class FakeYT:
        def __init__(self, *a):
            pass

        def upload_channel_banner(self, path, mime):
            uploads.append((Path(path).suffix, mime))
            return "https://yt3.example/banner"

        def update_channel_branding(self, **kw):
            pass

    monkeypatch.setattr(profile_router, "YouTubeService", FakeYT)
    out = client.post(f"/api/channel-profile/{ch.id}/banner-publish", json={"style": {"theme": "emerald_dev"}}).json()
    assert out["ok"] and uploads == [(".png", "image/png")]
    env.db.refresh(ch)
    assert ch.banner_url == "https://yt3.example/banner" and json.loads(ch.banner_style)["theme"] == "emerald_dev"


def test_system_status_reports_indic_text_support(env):
    checks = {c["id"]: c for c in client.get("/api/system").json()["checks"]}
    assert checks["indic"]["status"] in ("ok", "warn") and "Hindi" in checks["indic"]["label"]


# ---------------------------------------------------------------- progress + activity dock

def test_report_span_fraction_are_monotonic_and_scoped():
    jc.report(50, "outside a job is a no-op")
    ctl, token = jc.attach(920001)
    try:
        jc.span(10, 30, "Voice-over")
        jc.fraction(0.5, "Voice-over 2/4")
        assert jc.snapshot(920001)["progress"] == 20 and jc.snapshot(920001)["step"] == "Voice-over 2/4"
        jc.fraction(0.0)  # a fallback provider restarting never moves the bar backwards
        assert jc.snapshot(920001)["progress"] == 20
        jc.span(30, 90, "Rendering")
        jc.fraction(2.0)
        assert jc.snapshot(920001)["progress"] == 90
    finally:
        jc.detach(920001, token)
    assert jc.snapshot(920001) is None


def test_active_jobs_show_progress_eta_and_hide_nested_duplicates(env):
    now = dt.datetime.now(dt.timezone.utc)
    for secs in (100, 120, 140):  # history: this task usually takes 120 s
        job = BackgroundJob(task_name="render_script_video", status="succeeded", started_at=now - dt.timedelta(hours=1),
                            finished_at=now - dt.timedelta(hours=1) + dt.timedelta(seconds=secs))
        env.db.add(job)
        env.db.commit()
        env.jobs.append(job.id)
    asset = ContentAsset(owner_id=env.user.id, title="T-dock", kind="short", source_type="script")
    env.db.add(asset)
    env.db.commit()
    outer = BackgroundJob(task_name="pipeline_production", related_kind="pipeline_run", related_id=None, status="running", started_at=now - dt.timedelta(seconds=40))
    inner = BackgroundJob(task_name="render_script_video", related_kind="content_asset", related_id=asset.id, status="running", started_at=now - dt.timedelta(seconds=30))
    lone = BackgroundJob(task_name="render_script_video", related_kind="content_asset", related_id=asset.id, status="paused", started_at=now - dt.timedelta(seconds=30))
    env.db.add_all([outer, inner, lone])
    env.db.commit()
    env.jobs.extend([outer.id, inner.id, lone.id])
    _ctl, t1 = jc.attach(outer.id)
    _ctl2, t2 = jc.attach(inner.id)  # nested: shares the outer control
    jc.span(35, 85, "Rendering animation")
    jc.fraction(0.5)
    try:
        body = client.get("/api/jobs/active").json()
    finally:
        jc.detach(inner.id, t2)
        jc.detach(outer.id, t1)
    by_id = {i["id"]: i for i in body["items"]}
    assert outer.id in by_id and inner.id not in by_id  # one row for the pipeline stage and its render
    o = by_id[outer.id]
    assert o["progress"] == 60 and o["step"] == "Rendering animation" and o["label"] == "Pipeline · Making the video"
    assert 20 <= o["eta_s"] <= 35  # 40 s for 60 % -> about 27 s left
    stale = by_id[lone.id]  # no live control: time-based estimate from the 120 s median
    assert stale["progress"] is None and stale["estimated_progress"] == pytest.approx(25, abs=2) and stale["eta_s"] == pytest.approx(90, abs=3)
    assert stale["related"] == {"title": "T-dock", "view": "script-detail", "id": asset.id}
    assert body["running"] >= 1 and body["paused"] >= 1 and isinstance(body["waiting"], int)


def test_real_render_steps_report_progress(env, monkeypatch, tmp_path):
    """narrate_beats moves the dock through its voice-over span line by line."""
    from app.studio_engine import narrator

    seen = []
    monkeypatch.setattr(narrator, "_decode_mp3_to_pcm24k", lambda b, w, f: b"\x00\x00" * 2400)
    monkeypatch.setattr(narrator, "fraction", lambda f, step=None: seen.append(step))
    narrator._narrate_lines([("One.", 0.1), ("Two.", 0.1), ("Three.", 0.1)], tmp_path / "o.wav", "ffmpeg", lambda t: (b"x", []))
    assert seen == ["Recording voice-over 1/3", "Recording voice-over 2/3", "Recording voice-over 3/3"]


# ---------------------------------------------------------------- unified pipeline list

def test_pipeline_items_put_manual_and_ai_videos_on_one_stage_scale(env, tmp_path):
    draft = ContentAsset(owner_id=env.user.id, title="T-draft", kind="short", source_type="script", script_text="x", status="draft")
    video = tmp_path / "v.mp4"
    video.write_bytes(b"1")
    ready = ContentAsset(owner_id=env.user.id, title="T-review", kind="short", source_type="script", status="done", output_path=str(video))
    auto = ContentAsset(owner_id=env.user.id, title="T-auto", kind="short", source_type="script", status="done")
    env.db.add_all([draft, ready, auto])
    env.db.commit()
    env.db.add_all([PipelineRun(owner_id=env.user.id, asset_id=auto.id, stage=PipelineStage.review, status="awaiting_approval"),
                    PipelineRun(owner_id=env.user.id, asset_id=None, stage=PipelineStage.research, status="running", checkpoint='{"topic": "T-topic"}')])
    env.db.commit()
    body = client.get("/api/pipeline/items").json()
    items = {i["title"]: i for i in body["items"]}
    assert (items["T-draft"]["stage"], items["T-draft"]["status"], items["T-draft"]["mode"]) == ("script", "draft", "manual")
    assert (items["T-review"]["stage"], items["T-review"]["status"], items["T-review"]["needs_you"]) == ("review", "needs_review", True)
    assert (items["T-auto"]["stage"], items["T-auto"]["status"], items["T-auto"]["mode"]) == ("review", "awaiting_approval", "auto")
    assert items["T-topic"]["asset_id"] is None and items["T-topic"]["stage"] == "research"
    assert body["counts"]["needs_you"] >= 2 and body["counts"]["drafts"] >= 1


def test_script_detail_includes_the_pipeline_run_brief(env):
    asset = ContentAsset(owner_id=env.user.id, title="T-brief", kind="short", source_type="script", script_text="x")
    env.db.add(asset)
    env.db.commit()
    assert client.get(f"/api/scripts/{asset.id}").json()["run"] is None
    env.db.add(PipelineRun(owner_id=env.user.id, asset_id=asset.id, stage=PipelineStage.learn, status="waiting", lesson="Hooks work.",
                           checkpoint=json.dumps({"research": {"topic": "T", "hook": "Stop"}, "learn": {"due": [{"label": "24h", "done": True}]}})))
    env.db.commit()
    run = client.get(f"/api/scripts/{asset.id}").json()["run"]
    assert run["research"]["hook"] == "Stop" and run["learn"]["due"][0]["label"] == "24h" and run["lesson"] == "Hooks work."


def test_silent_step_creeps_forward_with_time_but_never_finishes_on_its_own(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(jc.time, "monotonic", lambda: clock[0])
    _ctl, token = jc.attach(920002)
    try:
        jc.span(35, 85, "Rendering animation", expected_s=50)
        assert jc.snapshot(920002)["progress"] == 35
        clock[0] += 25
        assert jc.snapshot(920002)["progress"] == 60  # half the expected time -> half the step
        clock[0] += 500
        assert jc.snapshot(920002)["progress"] == pytest.approx(82.5)  # capped at 95 % of the step
        jc.span(85, 90, "Adding files")
        assert jc.snapshot(920002)["progress"] == 85
    finally:
        jc.detach(920002, token)
