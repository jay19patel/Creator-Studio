"""Tests for the provider chains, the Growth agent, the six-stage pipeline and their scheduler hooks."""

import datetime as dt
import json
import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("ENCRYPTION_KEY", "zL1uG8m8fQe2m9b8G8r1b6Y3hT0y2kqk3f9o4F3w7bQ=")
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_creator_studio.db")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.agents.growth as growth  # noqa: E402
import app.agents.pipeline as pipeline  # noqa: E402
import app.config as cfg  # noqa: E402
import app.llm as llm  # noqa: E402
import app.scheduler as scheduler  # noqa: E402
import app.tasks as tasks  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    ChannelStrategy,
    ContentAsset,
    ContentIdea,
    PipelineRun,
    PipelineStage,
    YouTubeVideo,
)
from app.providers import ProviderChainError, run_chain  # noqa: E402
from app.studio_engine import images, media_tools, narrator  # noqa: E402

client = TestClient(app)
NOW = dt.datetime(2026, 1, 10, 12, 0, tzinfo=dt.timezone.utc)


# ---------------------------------------------------------------- provider chains

def test_run_chain_falls_back_and_reports_provider():
    def boom():
        raise RuntimeError("down")

    assert run_chain("text", [("a", boom), ("b", lambda: 42)]) == (42, "b")
    with pytest.raises(ProviderChainError, match="a: down"):
        run_chain("text", [("a", boom)])
    with pytest.raises(ProviderChainError):
        run_chain("text", [])


def test_cloud_key_missing_and_text_chain_falls_back_to_local(monkeypatch):
    monkeypatch.setattr(llm, "get_settings", lambda: SimpleNamespace(
        llm_model="gpt-4o-mini", llm_fallback_model="ollama/local", openai_api_key="", anthropic_api_key="",
        gemini_api_key="", ollama_api_base="http://x"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert llm._cloud_key_missing("gpt-4o-mini") is True
    assert llm._cloud_key_missing("ollama/local") is False
    calls = []
    monkeypatch.setattr(llm, "_call", lambda m, *a: calls.append(m) or "hi")
    assert llm.complete_with_provider("p") == ("hi", "ollama/local")
    assert calls == ["ollama/local"]  # cloud model skipped: no key

    # With a key set, the cloud model goes first and a failure still degrades to Ollama.
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    calls.clear()

    def flaky(model, *a):
        calls.append(model)
        if model == "gpt-4o-mini":
            raise RuntimeError("rate limited")
        return "local reply"

    monkeypatch.setattr(llm, "_call", flaky)
    assert llm.complete_with_provider("p") == ("local reply", "ollama/local")
    assert calls == ["gpt-4o-mini", "ollama/local"]


def test_empty_model_reply_counts_as_failure(monkeypatch):
    import litellm

    monkeypatch.setattr(litellm, "completion", lambda **kw: {"choices": [{"message": {"content": ""}}]})
    with pytest.raises(RuntimeError, match="empty reply"):
        llm._call("gpt-4o-mini", "p", 10, 5)


def test_extract_json_handles_prose_and_fences():
    assert llm.extract_json('Sure!\n```json\n{"a": [1, 2]}\n```') == {"a": [1, 2]}
    assert llm.extract_json("ideas: [1, 2]") == [1, 2]
    with pytest.raises(ValueError):
        llm.extract_json("no json here")


def test_narration_uses_the_settings_voice_first_then_free_fallbacks(monkeypatch, tmp_path):
    s = SimpleNamespace(elevenlabs_api_key="e", elevenlabs_voice_id="v", openai_api_key="", voice_mode="single",
                        voice_en="elevenlabs", voice_hi="say:Lekha", voice_gu="gu-IN-NiranjanNeural")
    monkeypatch.setattr("app.config.get_settings", lambda: s)
    labels = [label for label, _ in narrator.narration_attempts("hello there friends")]
    assert labels[0] == "ElevenLabs" and labels[1] == "Microsoft Edge · en-US-AndrewMultilingualNeural"
    assert [l for l, _ in narrator.narration_attempts("aaj hum dekhenge ki ye kaise kaam karta hai")][0] == "macOS · Lekha"
    assert narrator.detect_voice("નમસ્તે મિત્રો આજે") == "gu-IN-NiranjanNeural"

    s.voice_mode = "per_line"
    first = narrator.narration_attempts("Hello there. નમસ્તે મિત્રો આજે.")[0][0]
    assert first.startswith("Per-line voices") and "gu: gu-IN-NiranjanNeural" in first and "en: elevenlabs" in first

    s.elevenlabs_api_key = ""  # chosen paid voice without a key: raises, so the chain moves on
    with pytest.raises(RuntimeError, match="ElevenLabs"):
        narrator.synth_for_voice("elevenlabs")("x")

    def attempts(_text, _voice=""):
        def bad(_t):
            raise RuntimeError("quota")
        return [("ElevenLabs", bad), ("Microsoft Edge · v", lambda t: (b"mp3", []))]

    monkeypatch.setattr(narrator, "narration_attempts", attempts)
    # the fake "narration" just calls its synth, so the failing first provider raises and the chain moves on
    monkeypatch.setattr(narrator, "_narrate_lines", lambda lines, out, ff, synth: [{"text": synth("x")[0]}])
    units, label = narrator.narrate_beats(["One."], tmp_path / "o.wav", ffmpeg_bin="ffmpeg")
    assert label == "Microsoft Edge · v" and units


def test_scene_image_falls_back_to_local_card(monkeypatch, tmp_path):
    from PIL import Image

    monkeypatch.setattr(images, "get_settings", lambda: SimpleNamespace(openai_api_key=""))
    out = tmp_path / "s.png"
    assert images.generate_scene_image("Risk management basics", out) == "Local card"
    assert Image.open(out).size == images.SIZE

    monkeypatch.setattr(images, "get_settings", lambda: SimpleNamespace(openai_api_key="k"))
    monkeypatch.setattr(images, "_openai_image", lambda *a: (_ for _ in ()).throw(RuntimeError("billing")))
    assert images.generate_scene_image("x", tmp_path / "t.png") == "Local card"


# ---------------------------------------------------------------- media helpers + task helpers

def test_silence_parsing_and_keep_segments():
    stderr = ("[silencedetect] silence_start: 0\n[silencedetect] silence_end: 1.5 | silence_duration: 1.5\n"
              "[silencedetect] silence_start: 5.0\n[silencedetect] silence_end: 6.0 | silence_duration: 1\n"
              "[silencedetect] silence_start: 9.0\nsize=N/A time=00:00:10.00 bitrate=N/A")
    silences, duration = media_tools.parse_silences(stderr)
    assert silences == [(0.0, 1.5), (5.0, 6.0), (9.0, None)] and duration == 10.0
    assert media_tools.keep_segments(silences, duration) == [(1.35, 5.15), (5.85, 9.15)]
    assert media_tools.keep_segments([], 4.0) == [(0.0, 4.0)]


def test_heuristic_window_prefers_dense_speech():
    segs = [{"start": float(i * 5), "end": float(i * 5 + 4), "text": "um" if i < 6 else "big " * 12 + "?"} for i in range(14)]
    start, end = media_tools.heuristic_window(segs)
    assert start >= 30 and end - start <= 45
    with pytest.raises(media_tools.MediaToolError):
        media_tools.heuristic_window([])


def test_caption_cues_group_words_and_shift_offset():
    words = [[f"w{i}", 10 + i * 0.5, 10.4 + i * 0.5] for i in range(6)]
    cues = media_tools.caption_cues([{"words": words}], offset=10.0, per=4)
    assert cues[0][2] == "W0 W1 W2 W3" and cues[0][0] == 0.0 and len(cues) == 2


def test_caption_png_fits_frame_width(tmp_path):
    from PIL import Image

    out = tmp_path / "c.png"
    media_tools._caption_png("THEY HAVE REALLY, REALLY,", out)
    bbox = Image.open(out).getchannel("A").getbbox()
    assert bbox and bbox[0] >= 0 and bbox[2] <= media_tools.FRAME_W - 40  # text stays inside the frame


def test_chunk_script_and_durations():
    chunks = tasks._chunk_script("One. Two. Three. Four. Five.")
    assert chunks == ["One. Two.", "Three. Four.", "Five."]
    units = [{"start": 0.0, "end": 1.0}, {"start": 1.2, "end": 2.0}, {"start": 2.5, "end": 3.0}, {"start": 3.2, "end": 4.0}, {"start": 4.5, "end": 5.0}]
    assert tasks._chunk_durations(chunks, units) == [2.5, 2.0, 0.95]


def test_extractive_summary_is_short_and_in_order():
    text = " ".join(f"Sentence number {i} says something useful." for i in range(60))
    out = tasks._extractive_summary(text, max_words=40)
    assert 0 < len(out.split()) <= 40 and out.startswith("Sentence number 0")


def test_render_pdf_writes_a_pdf(tmp_path):
    asset = SimpleNamespace(title="Pack", kind="pdf", source_type="script", youtube_visibility="private",
                            youtube_description="desc", youtube_tags="a,b", script_text="word " * 400, thumbnail_path="")
    out = tmp_path / "r.pdf"
    tasks._render_pdf(asset, out)
    assert out.read_bytes().startswith(b"%PDF")


def test_run_asset_task_marks_done_and_failed(env):
    asset = ContentAsset(owner_id=env.user.id, title="T-asset-task", kind="short", source_type="script", status="queued")
    env.db.add(asset)
    env.db.commit()
    tasks._run_asset_task("t", asset.id, lambda db, a: setattr(a, "output_path", "x"))
    env.db.refresh(asset)
    assert (asset.status, asset.output_path) == ("done", "x")

    def bad(db, a):
        raise ValueError("kaput")

    tasks._run_asset_task("t", asset.id, bad)
    env.db.refresh(asset)
    assert asset.status == "failed" and asset.error == "kaput"


def test_pdf_task_end_to_end(env, monkeypatch):
    monkeypatch.setattr(cfg, "_SETTINGS_CACHE", None)
    client.post("/api/settings", json={"workspace_dir": str(env.tmp / "ws")})
    asset = ContentAsset(owner_id=env.user.id, title="T-pdf", kind="pdf", source_type="script", script_text="hello", status="queued")
    env.db.add(asset)
    env.db.commit()
    tasks.task_generate_pdf_report(asset.id)
    env.db.refresh(asset)
    assert asset.status == "done" and Path(asset.output_path).read_bytes().startswith(b"%PDF")


# ---------------------------------------------------------------- Growth agent

def test_title_key_and_velocity_ranking():
    assert growth.title_key("  Nifty: 5 Rules!! ") == "nifty 5 rules"
    vids = [
        {"video_id": "old", "title": "old", "view_count": 100_000, "published_at": "2025-01-01T00:00:00Z"},
        {"video_id": "new", "title": "new", "view_count": 50_000, "published_at": "2026-01-08T12:00:00Z"},
    ]
    ranked = growth.top_by_velocity(vids, n=2, now=NOW)
    assert [v["video_id"] for v in ranked] == ["new", "old"] and ranked[0]["views_per_day"] == 25_000


def test_heuristic_patterns_counts_title_features():
    p = growth.heuristic_patterns(["5 Nifty Tricks", "How to trade options?", "5 Nifty Tricks Revealed [2026]"])
    assert any("contain a number" in x for x in p["title_patterns"])
    assert any("question" in x for x in p["title_patterns"])
    assert growth.heuristic_patterns([]) == {"title_patterns": [], "hook_phrasing": [], "packaging_notes": []}


def test_valid_ideas_enforces_labels_evidence_and_boundaries():
    scan = {"competitors": [{"top_videos": [{"title": "x"}]}]}
    own = {"top_videos": [], "keywords_missing_from_videos": []}
    raw = [
        {"title": "Good competitor idea", "evidence_label": "competitor-backed", "evidence_detail": "d", "score": 90},
        {"title": "Trend idea but no trends", "evidence_label": "trend-backed", "score": 80},  # empty pool
        {"title": "Own idea but no own data", "evidence_label": "own-channel-backed", "score": 70},
        {"title": "Invented label", "evidence_label": "vibes", "score": 60},
        {"title": "Get rich quick scheme", "evidence_label": "competitor-backed", "score": 50},  # boundary
        {"title": "Clamped", "evidence_label": "competitor-backed", "score": 999},
    ]
    out = growth._valid_ideas(raw, scan, [], own, "get rich quick, gambling", 10)
    assert [i["title"] for i in out] == ["Good competitor idea", "Clamped"] and out[1]["score"] == 100


def test_fallback_ideas_cover_every_pool_without_an_llm():
    scan = {"competitors": [{"title": "Rival", "top_videos": [{"title": "Rival hit", "views_per_day": 9000}]}]}
    own = {"top_videos": [{"title": "Mine", "views": 10}], "keywords_missing_from_videos": ["options"]}
    ideas = growth._fallback_ideas(scan, [{"title": "Budget day", "views": 5}], own, 6)
    assert {i["evidence_label"] for i in ideas} == set(growth.EVIDENCE_LABELS)
    assert ideas[0]["score"] > ideas[-1]["score"]


def test_generate_ideas_never_resuggests_rejected_or_made(env, monkeypatch):
    ch = env.make_channel()
    monkeypatch.setattr(growth, "scan_competitors", lambda *a, **k: {"competitors": [], "patterns": {}})
    monkeypatch.setattr(growth, "_trend_pool", lambda *a: [{"title": "Nifty weekly expiry", "views": 9, "channel": "c"},
                                                           {"title": "Crypto ETF news", "views": 8, "channel": "c"},
                                                           {"title": "Intraday gap-up setups", "views": 7, "channel": "c"}])
    monkeypatch.setattr(growth, "complete", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no llm")))
    first = growth.generate_ideas(env.db, ch, env.user, limit=5)
    assert first and all(i.evidence_label == "trend-backed" for i in first)

    growth.decide_idea(env.db, first[0], "rejected")
    first[1].status = "made"
    env.db.commit()
    again = growth.generate_ideas(env.db, ch, env.user, limit=5)
    open_titles = {i.title for i in again}
    assert first[0].title not in open_titles and first[1].title not in open_titles
    assert env.db.query(ContentIdea).filter_by(channel_id=ch.id).count() == len(first)  # nothing duplicated
    with pytest.raises(ValueError):
        growth.decide_idea(env.db, first[1], "approved")  # already made
    with pytest.raises(ValueError):
        growth.decide_idea(env.db, again[0], "maybe")


def test_what_worked_context_uses_decisions_and_lessons(env):
    ch = env.make_channel()
    env.db.add_all([ContentIdea(channel_id=ch.id, title="Liked", title_key="liked", evidence_label="trend-backed", status="approved"),
                    ContentIdea(channel_id=ch.id, title="Hated", title_key="hated", evidence_label="trend-backed", status="rejected")])
    asset = ContentAsset(owner_id=env.user.id, title="T-lesson", kind="short", source_type="script")
    env.db.add(asset)
    env.db.commit()
    env.db.add(PipelineRun(owner_id=env.user.id, asset_id=asset.id, lesson="Hook with a number.", performance="over"))
    env.db.commit()
    ctx = growth.strategy_context(env.db, ch)
    assert "Liked" in ctx and "Hated" in ctx and "Hook with a number." in ctx and "over vs channel average" in ctx


def test_save_strategy_resolves_competitors_and_caps_them(env, monkeypatch):
    ch = env.make_channel()
    monkeypatch.setattr(growth, "YouTubeService", lambda *a: SimpleNamespace(
        resolve_channel=lambda ref: {} if "missing" in ref else {"id": "UC" + "a" * 22, "title": "Rival"}))
    s = growth.save_strategy(env.db, ch, audience="traders", goals="grow", voice_tone="blunt", boundaries="x",
                             competitor_refs=["@rival", "https://youtube.com/@rival"])
    assert growth.get_competitors(s) == [{"id": "UC" + "a" * 22, "title": "Rival"}]  # deduped by resolved id
    with pytest.raises(ValueError, match="missing"):
        growth.save_strategy(env.db, ch, audience="", goals="", voice_tone="", boundaries="", competitor_refs=["@missing"])
    with pytest.raises(ValueError, match="at most"):
        growth.save_strategy(env.db, ch, audience="", goals="", voice_tone="", boundaries="", competitor_refs=list("abcdef"))


def test_strategy_and_suggest_topics_api(env, monkeypatch):
    ch = env.make_channel(focus_topics="nifty, options, intraday")
    assert client.get("/api/strategy").json()["onboarded"] is False
    res = client.put("/api/strategy", json={"channel_id": ch.id, "audience": "Indian retail traders", "goals": "10k subs",
                                            "voice_tone": "calm", "boundaries": "tips", "competitors": []})
    assert res.status_code == 200 and res.json()["onboarded"] is True
    got = client.get(f"/api/strategy?channel_id={ch.id}").json()
    assert got["strategy"]["audience"] == "Indian retail traders" and got["focus_topics"] == ["nifty", "options", "intraday"]

    seen = {}

    def fake_generate(db, channel, user, **kw):
        seen["limit"] = kw["limit"]
        idea = ContentIdea(channel_id=channel.id, title=f"Nifty idea {os.urandom(2).hex()}", title_key=os.urandom(4).hex(),
                           evidence_label="trend-backed", score=70)
        db.add(idea)
        db.commit()
        return [idea]

    monkeypatch.setattr(growth, "generate_ideas", fake_generate)
    out = client.post("/api/trends/suggest-topics", json={"channel_id": ch.id, "limit": 8}).json()
    assert out["generated"] is True and out["focus_topics"] == ["nifty", "options", "intraday"]
    assert out["ideas"][0]["evidence_label"] == "trend-backed" and seen["limit"] == 8
    assert client.post("/api/trends/suggest-topics", json={"channel_id": ch.id, "limit": 3}).status_code == 422

    idea_id = out["ideas"][0]["id"]
    assert client.post(f"/api/strategy/ideas/{idea_id}/decision", json={"status": "rejected"}).json()["idea"]["status"] == "rejected"
    assert idea_id not in [i["id"] for i in client.get(f"/api/strategy/ideas?channel_id={ch.id}").json()["ideas"]]
    assert client.post(f"/api/strategy/ideas/{idea_id}/decision", json={"status": "bogus"}).status_code == 400


# ---------------------------------------------------------------- Pipeline pure helpers

def test_publish_gate_needs_clear_copyright_approval_and_file(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    asset = SimpleNamespace(copyright_check=None, approved_at=None, output_path=str(video))
    assert "not run" in pipeline.publish_gate(asset)
    asset.copyright_check = SimpleNamespace(status="flagged")
    assert "flagged" in pipeline.publish_gate(asset)
    asset.copyright_check = SimpleNamespace(status="clear")
    assert "approved" in pipeline.publish_gate(asset)
    asset.approved_at = NOW
    assert pipeline.publish_gate(asset) is None
    asset.output_path = str(tmp_path / "gone.mp4")
    assert "missing" in pipeline.publish_gate(asset)


def test_compare_to_average_and_views_per_day():
    assert pipeline.compare_to_average(300, [100, 100]) == ("over", 100, 3.0)
    assert pipeline.compare_to_average(100, [100, 100])[0] == "on_par"
    assert pipeline.compare_to_average(50, [100, 100])[0] == "under"
    assert pipeline.compare_to_average(5, []) == ("", None, None)
    assert pipeline.compare_to_average(5, [0, 0]) == ("", 0.0, None)
    assert pipeline.views_per_day(1000, NOW - dt.timedelta(days=2), NOW) == 500
    assert pipeline.views_per_day(1000, NOW - dt.timedelta(hours=1), NOW) == 1000  # age floored at one day


def test_is_due_respects_status_and_timer():
    run = SimpleNamespace(status="ready", next_run_at=None)
    assert pipeline.is_due(run, NOW)
    run = SimpleNamespace(status="waiting", next_run_at=NOW + dt.timedelta(hours=1))
    assert not pipeline.is_due(run, NOW) and pipeline.is_due(run, NOW + dt.timedelta(hours=2))
    for status in ("running", "awaiting_approval", "blocked", "failed", "done"):
        assert not pipeline.is_due(SimpleNamespace(status=status, next_run_at=None), NOW)


# ---------------------------------------------------------------- Pipeline end to end (stages real, I/O faked)

class _Fakes:
    def __init__(self, tmp):
        self.tmp, self.uploads, self.enqueued = tmp, [], []


@pytest.fixture()
def fakes(env, monkeypatch):
    f = _Fakes(env.tmp)
    monkeypatch.setattr(pipeline, "enqueue", lambda fn, *a, **k: f.enqueued.append(a))
    monkeypatch.setattr(scheduler, "enqueue", lambda fn, *a, **k: f.enqueued.append(a))

    def llm(prompt, **kw):
        if "Plan a YouTube Short" in prompt:
            return '{"angle": "Show the risk", "hook": "Stop losing money", "key_points": ["a", "b"]}', "fake-model"
        if "Write the spoken script" in prompt:
            return "Stop losing money on options. Here is how. Cap risk per trade.", "fake-model"
        return "Hooks with a number beat the average. Repeat that next time.", "fake-model"

    monkeypatch.setattr(pipeline, "complete_with_provider", llm)

    def render(asset_id):
        db = SessionLocal()
        try:
            asset = db.get(ContentAsset, asset_id)
            out = f.tmp / f"{asset_id}.mp4"
            out.write_bytes(b"video")
            asset.output_path, asset.status = str(out), "done"
            db.commit()
        finally:
            db.close()

    monkeypatch.setattr(pipeline, "task_render_script_video", render)

    class FakeYT:
        def __init__(self, *a):
            pass

        def upload_video(self, path, **kw):
            f.uploads.append((str(path), kw["privacy_status"]))
            return "vid123"

    monkeypatch.setattr(pipeline, "YouTubeService", FakeYT)
    monkeypatch.setattr(pipeline, "task_sync_youtube_channel", lambda cid: None)
    return f


def _drive(db, run_id, limit=10):
    """Advance until the run holds or finishes (the real chain does this through the worker queue)."""
    for _ in range(limit):
        pipeline.advance_run(run_id)
        db.expire_all()
        run = db.get(PipelineRun, run_id)
        if run.status != "ready":
            return run
    raise AssertionError("run never settled")


def test_full_pipeline_gates_publish_behind_review_and_approval(env, fakes):
    ch = env.make_channel()
    idea = ContentIdea(channel_id=ch.id, title="T-Options risk rules", title_key="t options risk rules",
                       evidence_label="trend-backed", evidence_detail="trending", status="approved")
    env.db.add(idea)
    env.db.commit()
    run = pipeline.start_run(env.db, env.user.id, idea_id=idea.id)
    with pytest.raises(ValueError, match="already active"):
        pipeline.start_run(env.db, env.user.id, idea_id=idea.id)

    run = _drive(env.db, run.id)  # research -> script, then the user picks the format
    assert (run.stage, run.status) == (PipelineStage.production, "awaiting_choice")
    assert client.post(f"/api/director/{run.asset_id}/make").status_code == 400  # nothing is made before the choice
    assert client.post(f"/api/director/{run.asset_id}/choose", json={"format": "ai_video"}).status_code == 200
    assert client.post(f"/api/director/{run.asset_id}/make").status_code == 200
    run = _drive(env.db, run.id)  # production -> review
    assert (run.stage, run.status) == (PipelineStage.review, "awaiting_approval")
    asset = env.db.get(ContentAsset, run.asset_id)
    assert asset.copyright_check.status == "clear" and asset.approved_at is None
    assert fakes.uploads == []  # nothing published without a human
    ck = json.loads(run.checkpoint)
    assert ck["research"]["hook"] == "Stop losing money" and ck["providers"]["script"] == "fake-model"
    assert env.db.get(ContentIdea, idea.id).status == "made" and env.db.get(ContentIdea, idea.id).asset_id == asset.id

    pipeline.advance_run(run.id)  # a stray tick must not push it through
    env.db.expire_all()
    assert env.db.get(PipelineRun, run.id).status == "awaiting_approval" and fakes.uploads == []

    pipeline.approve_run(env.db, run, "Jay")
    run = _drive(env.db, run.id)  # publish -> learn (waits for +24h)
    assert (run.stage, run.status) == (PipelineStage.learn, "waiting") and fakes.uploads == [(asset.output_path, "private")]
    assert env.db.get(ContentAsset, asset.id).youtube_video_id == "vid123"
    assert env.db.get(ContentAsset, asset.id).approved_by == "Jay"
    due = json.loads(run.checkpoint)["learn"]["due"]
    assert [d["label"] for d in due] == ["24h", "7d"]

    # Learn: pretend 24h passed, with a channel baseline and the new video's synced stats.
    for i, views in enumerate((100, 100)):
        env.db.add(YouTubeVideo(channel_id=ch.id, video_id=f"old{i}", title="old", view_count=views,
                                published_at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=10 + i)))
    env.db.add(YouTubeVideo(channel_id=ch.id, video_id="vid123", title="new", view_count=5000,
                            published_at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)))
    run.next_run_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)
    ck = json.loads(run.checkpoint)
    ck["learn"]["due"][0]["at"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)).isoformat()
    run.checkpoint = json.dumps(ck)
    env.db.commit()
    assert scheduler_due_ids(env.db) == [run.id]
    run = _drive(env.db, run.id)
    assert run.performance == "over" and "Repeat that next time" in run.lesson
    assert (run.stage, run.status) == (PipelineStage.learn, "waiting")  # 7d check still pending

    ck = json.loads(run.checkpoint)
    ck["learn"]["due"][1]["at"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)).isoformat()
    run.checkpoint, run.next_run_at = json.dumps(ck), dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)
    env.db.commit()
    run = _drive(env.db, run.id)
    assert (run.stage, run.status) == (PipelineStage.done, "done")

    # The advisor and the next idea-ranking prompt both see the lesson.
    assert "Repeat that next time" in growth.what_worked_context(env.db, ch)
    from app.advisor_agent import _gather_studio_snapshot
    assert "Repeat that next time" in _gather_studio_snapshot(env.db, env.user.id)["latest_lesson"]


def scheduler_due_ids(db):
    return scheduler.run_due_pipeline_stages(now=dt.datetime.now(dt.timezone.utc))


def test_flagged_copyright_blocks_review_and_cannot_be_approved(env, fakes):
    env.make_channel()
    asset = ContentAsset(owner_id=env.user.id, title="T-full movie reupload", kind="short", source_type="script",
                         script_text="hello there", status="done")
    env.db.add(asset)
    env.db.commit()
    run = pipeline.start_run(env.db, env.user.id, asset_id=asset.id)
    run = _drive(env.db, run.id)
    assert (run.stage, run.status) == (PipelineStage.review, "blocked")
    assert "flagged" in json.loads(run.checkpoint)["hold"]
    with pytest.raises(ValueError, match="not waiting for approval"):
        pipeline.approve_run(env.db, run, "Jay")
    assert fakes.uploads == []


def test_failed_stage_is_recorded_and_retry_resumes_from_checkpoint(env, fakes, monkeypatch):
    env.make_channel()
    calls = {"n": 0}
    real = pipeline.complete_with_provider

    def flaky(prompt, **kw):
        if "Write the spoken script" in prompt:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("model offline")
        return real(prompt, **kw)

    monkeypatch.setattr(pipeline, "complete_with_provider", flaky)
    run = pipeline.start_run(env.db, env.user.id, topic="T-flaky topic")
    run = _drive(env.db, run.id)
    assert (run.stage, run.status) == (PipelineStage.script, "failed") and "model offline" in run.error
    assert "research" in json.loads(run.checkpoint)  # research output survived the failure

    researched = []
    monkeypatch.setattr(pipeline, "_research", lambda *a: researched.append(1))
    pipeline.HANDLERS[PipelineStage.research] = pipeline._research
    pipeline.retry_run(env.db, run)
    run = _drive(env.db, run.id)
    assert researched == [] and run.status == "awaiting_choice"  # did not redo research
    with pytest.raises(ValueError):
        pipeline.retry_run(env.db, run)


def test_resume_interrupted_runs_returns_running_to_ready(env):
    run = PipelineRun(owner_id=env.user.id, stage=PipelineStage.production, status="running", checkpoint="{}")
    env.db.add(run)
    env.db.commit()
    assert pipeline.resume_interrupted_runs(env.db) >= 1
    env.db.refresh(run)
    assert (run.stage, run.status) == (PipelineStage.production, "ready")


def test_pipeline_api_lists_starts_and_guards_approval(env, fakes):
    asset = ContentAsset(owner_id=env.user.id, title="T-api asset", kind="short", source_type="script", script_text="x", status="done")
    env.db.add(asset)
    env.db.commit()
    res = client.post("/api/pipeline", json={"asset_id": asset.id})
    assert res.status_code == 200
    rid = res.json()["run"]["id"]
    assert client.post("/api/pipeline", json={}).status_code == 400
    assert client.post(f"/api/pipeline/{rid}/approve").status_code == 400  # not at Review yet
    assert client.post("/api/pipeline/999999/approve").status_code == 404
    assert rid in [r["id"] for r in client.get("/api/pipeline").json()["runs"]]
    assert client.get(f"/api/pipeline/{rid}").json()["run"]["stage"] == "research"


# ---------------------------------------------------------------- scheduler + advisor

def test_scheduler_enqueues_only_due_pipeline_runs(env, monkeypatch):
    queued = []
    monkeypatch.setattr(scheduler, "enqueue", lambda fn, rid, heavy=False: queued.append((rid, heavy)))
    now = dt.datetime.now(dt.timezone.utc)
    rows = [
        PipelineRun(owner_id=env.user.id, stage=PipelineStage.production, status="ready"),
        PipelineRun(owner_id=env.user.id, stage=PipelineStage.learn, status="waiting", next_run_at=now - dt.timedelta(minutes=1)),
        PipelineRun(owner_id=env.user.id, stage=PipelineStage.learn, status="waiting", next_run_at=now + dt.timedelta(hours=5)),
        PipelineRun(owner_id=env.user.id, stage=PipelineStage.review, status="awaiting_approval"),
        PipelineRun(owner_id=env.user.id, stage=PipelineStage.script, status="failed"),
    ]
    env.db.add_all(rows)
    env.db.commit()
    ids = scheduler.run_due_pipeline_stages(now=now)
    assert ids == [rows[0].id, rows[1].id]
    assert queued == [(rows[0].id, True), (rows[1].id, False)]  # production goes to the heavy pool


def test_scheduler_idea_refresh_interval_and_off_switch(env, monkeypatch):
    queued = []
    monkeypatch.setattr(scheduler, "enqueue", lambda fn, cid: queued.append(cid))
    now = dt.datetime.now(dt.timezone.utc)
    due, fresh, no_strategy = env.make_channel(), env.make_channel(), env.make_channel()
    env.db.add_all([
        ChannelStrategy(channel_id=due.id, audience="a", goals="g", ideas_refreshed_at=now - dt.timedelta(hours=7)),
        ChannelStrategy(channel_id=fresh.id, audience="a", goals="g", ideas_refreshed_at=now - dt.timedelta(hours=1)),
    ])
    env.db.commit()

    assert scheduler.run_due_idea_generation(now=now) == []  # default 0 = off
    assert client.post("/api/settings", json={"idea_refresh_minutes": 17}).status_code == 400
    assert client.post("/api/settings", json={"idea_refresh_minutes": 360}).json()["idea_refresh_minutes"] == 360
    ids = scheduler.run_due_idea_generation(now=now)
    assert due.id in ids and fresh.id not in ids and no_strategy.id not in ids


def test_advisor_snapshot_mentions_stage_top_idea_and_lesson(env):
    from app.advisor_agent import _build_smart_paragraph, _gather_studio_snapshot

    ch = env.make_channel()
    env.db.add(ContentIdea(channel_id=ch.id, title="T-Best idea", title_key="t best idea", evidence_label="competitor-backed", score=99))
    asset = ContentAsset(owner_id=env.user.id, title="T-adv", kind="short", source_type="script")
    env.db.add(asset)
    env.db.commit()
    env.db.add(PipelineRun(owner_id=env.user.id, asset_id=asset.id, stage=PipelineStage.review, status="awaiting_approval"))
    env.db.commit()
    snap = _gather_studio_snapshot(env.db, env.user.id)
    assert "review stage" in snap["pipeline_run"] and snap["top_idea"] == "T-Best idea (competitor-backed)"
    text = _build_smart_paragraph(snap)
    assert "review stage" in text and "T-Best idea" in text
