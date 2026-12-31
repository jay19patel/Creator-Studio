"""Clips from a long video, full 16:9 videos, news, YouTube Analytics and repeating plans."""

import datetime as dt
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import app.agents.pipeline as pipeline
import app.agents.planner as planner
import app.news as news
import app.routers.channel as channel_api
import app.routers.shorts as shorts_api
import app.tasks as tasks
from app.main import app
from app.models import ContentAsset, ContentPlan, PlanItem
from app.studio_engine import media_tools, topic_clips

client = TestClient(app)
UTC = dt.timezone.utc


def lines(n, seconds=10.0, words=20):
    return [{"start": i * seconds, "end": (i + 1) * seconds - 0.5, "text": "word " * words, "words": [["Hi", i * seconds, i * seconds + 1]]} for i in range(n)]


def test_topics_are_read_from_the_whole_transcript_and_trimmed(monkeypatch):
    def answer(prompt, **_k):
        found = [{"title": "Late topic", "score": 95, "keep": [[300, 303], [306, 306]]}] if "\n300 [" in prompt else []
        if "\n5 [" in prompt:
            found = [{"title": "Early topic", "score": 80, "keep": [[2, 25]]}, {"title": "Same again", "score": 70, "keep": [[3, 24]]},
                     {"title": "Weak", "score": 5, "keep": [[40, 45]]}, {"title": "Broken", "keep": "x"}, {"title": "Outside", "keep": [[9000, 9001]]}]
        return json.dumps({"topics": found})

    monkeypatch.setattr(topic_clips, "complete", answer)
    clips = topic_clips.by_topic(lines(400), seconds=60, count=2)
    assert [c["title"] for c in clips] == ["Early topic", "Late topic"]  # the best two, in video order
    early, late = clips[0]["spans"], clips[1]["spans"]
    assert late == [[3000.0, 3039.5], [3060.0, 3069.5]]  # one cut, where lines were left out
    assert early[0][0] == 20.0 and early[-1][1] == 259.5 and sum(b - a for a, b in early) <= 75  # hook and ending stay


def test_topics_without_an_ai_and_without_speech(monkeypatch):
    monkeypatch.setattr(topic_clips, "complete", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("offline")))
    quiet, busy = lines(12, words=2), lines(12, words=30)
    clips = topic_clips.by_topic(quiet[:6] + busy[6:], seconds=60, count=1)
    assert len(clips) == 1 and clips[0]["spans"][0][0] >= 50
    with pytest.raises(media_tools.MediaToolError):
        topic_clips.by_topic([], seconds=60)


def test_parts_by_length_and_by_chapter():
    assert [c["spans"][0] for c in topic_clips.by_length(1230, 600)] == [[0, 600], [600, 1230]]  # no 30 second rest
    assert len(topic_clips.by_length(1500, 600)) == 3
    with pytest.raises(media_tools.MediaToolError):
        topic_clips.by_length(100000, 60)
    banner = ("    Chapter #0:0: start 0.000000, end 65.500000\n      Metadata:\n        title           : Intro\n"
              "    Chapter #0:1: start 65.500000, end 90.000000\n")
    assert topic_clips.by_chapter(banner) == [{"title": "Intro", "spans": [[0.0, 65.5]]}, {"title": "", "spans": [[65.5, 90.0]]}]
    with pytest.raises(media_tools.MediaToolError):
        topic_clips.by_chapter("Duration: 00:01:00")


def test_captions_follow_the_joined_clip():
    cues = media_tools.joined_cues(lines(10), [[10.0, 19.5], [50.0, 59.5]])
    assert [round(c[0], 1) for c in cues] == [0.0, 9.5]


def test_one_long_video_becomes_separate_shorts(env, monkeypatch):
    src = env.tmp / "talk.mp4"
    src.write_bytes(b"x")
    monkeypatch.setattr(shorts_api, "enqueue", lambda *_a, **_k: None)
    body = client.post("/api/shorts", json={"file_path": str(src), "seconds": 60, "count": 3}).json()
    made, topics = [], [{"title": t, "spans": [[n * 100.0, n * 100.0 + 50]]} for n, t in enumerate("ABC")]

    def cut(_src, spans, _centres, _out):
        made.append(spans[0][0])
        if spans[0][0] == 100.0 and made.count(100.0) == 1:
            raise RuntimeError("bad clip")

    monkeypatch.setattr(tasks.media_tools, "transcribe", lambda _s: lines(30))
    monkeypatch.setattr(tasks.topic_clips, "by_topic", lambda *_a, **_k: topics)
    monkeypatch.setattr(tasks.matte, "centre_of", lambda _s, spans: [0.5] * len(spans))
    monkeypatch.setattr(tasks.media_tools, "cut_vertical", cut)
    monkeypatch.setattr(tasks.media_tools, "finish_vertical", lambda _v, out, _w, **_k: out.write_bytes(b"v"))
    monkeypatch.setattr(tasks, "_attach_thumbnail_and_metadata", lambda *_a: None)
    monkeypatch.setattr(tasks, "task_check_copyright", lambda _id: None)
    try:
        tasks.task_cut_shorts_from_youtube(body["asset"]["id"])
        rows = env.db.query(ContentAsset).filter(ContentAsset.clip.contains(str(src))).order_by(ContentAsset.id).all()
        assert [(r.title, r.status) for r in rows] == [("A", "done"), ("B", "failed"), ("C", "done")]
        tasks.task_cut_shorts_from_youtube(rows[1].id)  # again: only this one, at the same place
        env.db.expire_all()
        assert made == [0.0, 100.0, 200.0, 100.0] and rows[1].status == "done"
        assert env.db.query(ContentAsset).filter(ContentAsset.clip.contains(str(src))).count() == 3
    finally:
        env.db.query(ContentAsset).filter(ContentAsset.clip.contains(str(src))).delete()
        env.db.commit()


def test_hindi_captions_use_a_font_with_hindi_letters(tmp_path):
    media_tools._caption_png("क", tmp_path / "a.png")
    media_tools._caption_png("ख", tmp_path / "b.png")  # without the font both are the same empty box
    assert (tmp_path / "a.png").read_bytes() != (tmp_path / "b.png").read_bytes()


def test_shorts_api_checks_the_source():
    assert client.post("/api/shorts", json={}).status_code == 400
    assert client.post("/api/shorts", json={"file_path": "/etc/passwd"}).status_code == 400
    assert client.post("/api/shorts", json={"youtube_url": "https://youtu.be/x", "seconds": 600}).status_code == 400


def test_full_video_is_as_long_as_its_voice(env, monkeypatch):
    script = " ".join(f"This is sentence number {i}." for i in range(5))
    units = [{"start": i * 2.0, "end": i * 2.0 + 1.7, "words": [["Hi", i * 2.0, i * 2.0 + 1]]} for i in range(5)]
    scenes = []
    monkeypatch.setattr(tasks.narrator, "narrate_beats", lambda *_a, **_k: (units, "voice"))
    monkeypatch.setattr(tasks, "generate_scene_image", lambda _t, out, **_k: out.write_bytes(b"i"))
    monkeypatch.setattr(tasks.media_tools, "wide_scene", lambda _v, frames, cues, *_a: scenes.append((frames, len(cues))))
    monkeypatch.setattr(tasks.media_tools, "join_scenes", lambda *_a, **_k: None)
    asset = ContentAsset(id=990099, owner_id=env.user.id, title="Long", kind="long", script_text=script)
    tasks._make_long_video(env.db, asset, env.tmp, 2)
    assert abs(sum(f for f, _c in scenes) / 30 - 10.15) < 0.05 and all(c for _f, c in scenes)


def test_feeds_are_read_and_a_broken_one_is_skipped(monkeypatch):
    rss = b"<rss><channel><title>Feed</title><item><title>RBI  cuts rates</title><link>https://a.b/1</link><source>Mint</source></item></channel></rss>"
    atom = b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>New chip</title><link href="https://a.b/2"/></entry></feed>'
    assert news.parse(rss) == [{"title": "RBI cuts rates", "source": "Mint", "url": "https://a.b/1"}]
    assert news.parse(atom)[0]["url"] == "https://a.b/2"

    def fetch(url):
        if "bad" in url:
            raise OSError("offline")
        return news.parse(rss)

    monkeypatch.setattr(news, "_fetch", fetch)
    strategy = SimpleNamespace(niches='["stocks", "unknown"]', news_feeds='["https://bad.example/x", "https://ok.example/x"]')
    assert len(news.feeds_of(strategy)) == 3 and [h["title"] for h in news.headlines(strategy)] == ["RBI cuts rates"]


def test_analytics_totals_and_clear_error(env, monkeypatch):
    channel = env.make_channel()
    day = {"views": 10, "estimatedMinutesWatched": 5, "averageViewDuration": 30, "subscribersGained": 3, "subscribersLost": 1}
    data = {"daily": [{"day": "2026-12-01", **day}, {"day": "2026-12-02", **day}],
            "traffic": [{"insightTrafficSourceType": "YT_SEARCH", "views": 20, "estimatedMinutesWatched": 10}],
            "top": [{"video": "abc", "views": 20, "estimatedMinutesWatched": 10, "averageViewDuration": 30, "subscribersGained": 6}]}
    monkeypatch.setattr(channel_api, "YouTubeService", lambda *_a: SimpleNamespace(fetch_analytics=lambda *_d: data))
    body = client.get(f"/api/channel/{channel.id}/analytics?days=28").json()
    assert body["totals"] == {"views": 20, "watch_minutes": 10, "average_view_seconds": 30, "subscribers_gained": 6, "subscribers_lost": 2}
    assert body["traffic"][0]["source"] == "YouTube search" and body["daily"][0]["subscribers"] == 2

    def refuse(*_d):
        raise RuntimeError("accessNotConfigured")

    monkeypatch.setattr(channel_api, "YouTubeService", lambda *_a: SimpleNamespace(fetch_analytics=refuse))
    res = client.get(f"/api/channel/{channel.id}/analytics?days=90")
    assert res.status_code == 502 and "Turn on the YouTube Analytics API" in res.json()["detail"]


@pytest.fixture
def plan(env):
    now = dt.datetime.now(UTC)
    settings = {"start_date": dt.date.today().isoformat(), "days": 7, "weekdays": list(range(7)), "times": ["19:00:00"], "format": "ai_video",
                "language": "en", "level": "beginner", "lead_days": 1, "repeat": True, "long_per_week": 2, "auto_publish": True}
    row = ContentPlan(owner_id=env.user.id, title="P", description="repeat test plan", settings=json.dumps(settings), status="active")
    row.items = [PlanItem(title="Old one", publish_at=now + dt.timedelta(days=n)) for n in range(7)]
    env.db.add(row)
    env.db.commit()
    yield row
    env.db.rollback()
    for p in env.db.query(ContentPlan).filter_by(description="repeat test plan"):
        env.db.delete(p)
    env.db.commit()


def test_a_repeating_plan_writes_its_next_round_once(env, plan, monkeypatch):
    now = dt.datetime.now(UTC)
    assert planner.continue_plans(env.db, now) == []  # too early
    [next_id] = planner.continue_plans(env.db, now + dt.timedelta(days=5))
    assert planner.continue_plans(env.db, now + dt.timedelta(days=5)) == []

    titles = iter(["Old one", *(f"New {n}" for n in range(50))])
    monkeypatch.setattr(planner, "complete", lambda prompt, **_k: json.dumps(
        {"title": "x", "weeks": ["w"]} if "Plan a series" in prompt else {"videos": [{"title": next(titles), "points": ["a"]} for _ in range(7)]}))
    planner.task_write_plan(next_id)
    env.db.expire_all()
    following = env.db.get(ContentPlan, next_id)
    assert following.status == "active" and len(following.items) == 7
    assert "Old one" not in [i.title for i in following.items]
    assert [i.format for i in following.items].count("long_video") == 2


def test_auto_publish_only_while_the_plan_runs(env, plan):
    ck = {"plan": {"item_id": plan.items[0].id}}
    assert pipeline._auto_publish(env.db, ck) and not pipeline._auto_publish(env.db, {})
    plan.status = "paused"
    assert not pipeline._auto_publish(env.db, ck)
    plan.status = "active"
    plan.settings = json.dumps({**json.loads(plan.settings), "auto_publish": False})
    assert not pipeline._auto_publish(env.db, ck)
