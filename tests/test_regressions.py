"""One test per bug found in the December 2026 audit, so none of them comes back quietly."""

import datetime as dt
import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from google.auth.exceptions import RefreshError
from starlette.exceptions import HTTPException

import app.config as cfg
import app.scheduler as scheduler
import app.tasks as tasks
import app.worker as worker
from app import asset_ops, job_control
from app.database import engine
from app.date_filters import local_date
from app.media_store import raw_recording
from app.models import BackgroundJob, ContentAsset, PipelineRun, PipelineStage, VideoStatsSnapshot, YouTubeVideo
from app.routers import script_video
from app.routers.channel import _new_views
from app.serializers import asset_to_dict
from app.youtube import service as youtube_service
from app.youtube.service import YouTubeService


def test_identical_queued_calls_run_once_but_can_be_queued_again():
    gate, ran = threading.Event(), []

    def block():
        gate.wait(5)

    def work(n):
        ran.append(n)

    blocker = worker.enqueue(block, heavy=True)  # fills the single render slot
    first, second, other = worker.enqueue(work, 1, heavy=True), worker.enqueue(work, 1, heavy=True), worker.enqueue(work, 2, heavy=True)
    gate.set()
    blocker.result(5), other.result(5)
    assert first is second and ran == [1, 2]
    worker.enqueue(work, 1, heavy=True).result(5)
    assert ran == [1, 2, 1]


def test_failed_sync_and_banner_wait_before_the_next_try(env, monkeypatch):
    cfg.update_user_settings({"google_client_id": "c", "google_client_secret": "s", "sync_interval_minutes": 60})
    monkeypatch.setattr(scheduler, "_last_attempt", {})
    monkeypatch.setattr(scheduler, "enqueue", lambda *_a, **_k: None)  # the run "fails": no date is ever updated
    ch = env.make_channel(banner_rotation_days=7)
    now = dt.datetime.now(dt.timezone.utc)

    def tries(run, *seconds):
        return [ch.id in run(now + dt.timedelta(seconds=s)) for s in seconds]

    assert tries(scheduler.run_due_channel_syncs, 0, 30, 3590, 3601) == [True, False, False, True]
    assert tries(scheduler.run_due_banner_refreshes, 0, 30, 6 * 3600 + 1) == [True, False, True]


def test_sync_leaves_the_database_writable_and_reports_real_progress(env, monkeypatch):
    other_writer, steps = [], []

    class FakeYouTube:
        def __init__(self, *_a):
            pass

        def fetch_my_channel(self):
            return {"id": channel.channel_id, "snippet": {"title": "T"}, "contentDetails": {"relatedPlaylists": {"uploads": "UU"}}}

        def fetch_channel_sections(self):
            return []

        def fetch_uploaded_video_ids(self, _playlist):
            return ["a", "b", "c", "d"]

        def fetch_video_stats(self, ids):
            return [{"id": i, "snippet": {"title": i}, "statistics": {"viewCount": "5", "commentCount": "1"}} for i in ids]

        def fetch_top_comments(self, video_id):
            conn = sqlite3.connect(engine.url.database, timeout=0.2)  # someone else saves while we wait on YouTube
            try:
                conn.execute("UPDATE users SET name = name")
                conn.commit()
                other_writer.append("ok")
            finally:
                conn.close()
            return [{"id": f"c-{video_id}", "author": "x", "text": "hi", "like_count": 1, "published_at": "2026-01-01T00:00:00Z"}]

    channel = env.make_channel()
    monkeypatch.setattr(tasks, "YouTubeService", FakeYouTube)
    monkeypatch.setattr(tasks, "fraction", lambda _done, step=None: steps.append(step))
    tasks.task_sync_youtube_channel(channel.id)
    env.db.expire_all()
    videos = env.db.query(YouTubeVideo).filter_by(channel_id=channel.id).all()
    assert other_writer == ["ok"] * 4
    assert steps[-1] == "Syncing videos 4/4"
    assert [(v.view_count, len(v.comments), len(v.snapshots)) for v in videos] == [(5, 1, 1)] * 4


def test_facecam_rerun_starts_from_the_raw_recording(env, monkeypatch):
    cfg.update_user_settings({"workspace_dir": str(env.tmp / "ws")})
    asset = ContentAsset(owner_id=env.user.id, title="T-cam", kind="short", source_type="facecam_recording", script_text="hi")
    env.db.add(asset)
    env.db.commit()
    raw = env.tmp / "ws" / "Recordings" / f"{asset.id:04d}-t-cam" / "recording.webm"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"raw")
    asset.output_path = str(raw)
    env.db.commit()

    sources = []
    mt = tasks.media_tools
    monkeypatch.setattr(mt, "ffmpeg_bin", lambda: "ffmpeg")
    monkeypatch.setattr(mt, "detect_speech_spans", lambda _src, _cuts: [(0, 1)])
    monkeypatch.setattr(mt, "trim_spans", lambda src, _spans, _out: sources.append(src))
    monkeypatch.setattr(mt, "transcribe", lambda _media, **_k: [])
    monkeypatch.setattr(tasks.facecam_neon, "compose", lambda *_a, **_k: None)
    monkeypatch.setattr(tasks.facecam_edit, "mix_audio", lambda _in, out, _work, **_k: Path(out).write_bytes(b"done"))
    monkeypatch.setattr(tasks, "_attach_thumbnail_and_metadata", lambda *_a: None)
    monkeypatch.setattr(worker, "enqueue", lambda fn, *a, **_k: fn(*a))
    tasks.task_process_facecam_recording(asset.id)
    env.db.expire_all()
    assert Path(asset.output_path).name == "video.mp4"
    asset_ops.rerun_asset(env.db, asset)
    assert sources == [raw, raw]

    raw.unlink()
    env.db.expire_all()
    with pytest.raises(asset_ops.AssetBusy):  # never fall back to the finished video
        asset_ops.rerun_asset(env.db, asset)
    assert raw_recording(asset.id, "") is None  # a draft must not pick up an old folder with the same number


def test_damaged_settings_file_is_kept(env):
    cfg.update_user_settings({"google_client_id": "keep-me"})
    path = cfg.get_settings().settings_file
    broken = path.read_text().rstrip()[:-1] + ",}"
    path.write_text(broken)
    cfg._SETTINGS_CACHE = None
    assert cfg.get_settings().google_client_id == ""
    kept = list(path.parent.glob("settings.json.damaged-*"))
    assert len(kept) == 1 and kept[0].read_text() == broken


def test_cancelled_render_is_cancelled_and_a_finished_one_is_checked(env, monkeypatch):
    import app.studio_engine as engine_pkg

    def add(title):
        asset = ContentAsset(owner_id=env.user.id, title=title, kind="short", source_type="script", script_text="hi")
        env.db.add(asset)
        env.db.commit()
        return asset

    def cancel(*_a, **_k):
        raise job_control.JobCancelled("Cancelled by you.")

    stopped, finished = add("T-stopped"), add("T-finished")
    monkeypatch.setattr(engine_pkg, "render_short_video", cancel)
    tasks.task_render_script_video(stopped.id)
    video = env.tmp / "video.mp4"
    video.write_bytes(b"v")
    monkeypatch.setattr(engine_pkg, "render_short_video", lambda *_a, **_k: {"output_path": str(video)})
    tasks.task_render_script_video(finished.id)
    env.db.expire_all()
    job = env.db.query(BackgroundJob).filter_by(task_name="render_script_video", related_id=stopped.id).order_by(BackgroundJob.id.desc()).first()
    assert job.status == "cancelled"
    assert finished.status == "done" and finished.copyright_check.status == "clear"


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs tzset")
def test_calendar_days_follow_the_computer_time_zone(monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Kolkata")
    time.tzset()
    try:
        assert local_date(dt.datetime(2026, 12, 23, 20, 30, tzinfo=dt.timezone.utc)) == dt.date(2026, 12, 24)  # 02:00 in India
    finally:
        monkeypatch.undo()
        time.tzset()


def test_thumbnail_failure_never_loses_the_uploaded_video_id(tmp_path):
    video, thumb = tmp_path / "v.mp4", tmp_path / "t.jpg"
    video.write_bytes(b"v")
    thumb.write_bytes(b"t")

    def set_thumbnail(**_k):
        raise TimeoutError("network gone")

    insert = SimpleNamespace(next_chunk=lambda num_retries: (None, {"id": "VID"}))
    svc = object.__new__(YouTubeService)
    svc._client = SimpleNamespace(
        videos=lambda: SimpleNamespace(insert=lambda **_k: insert), thumbnails=lambda: SimpleNamespace(set=set_thumbnail)
    )
    assert svc.upload_video(video, title="t", thumbnail_path=thumb) == "VID"


def test_dates_leave_the_database_with_their_time_zone(env):
    asset = ContentAsset(owner_id=env.user.id, title="T-tz", kind="short", source_type="script")
    asset.scheduled_for = dt.datetime(2099, 1, 2, 9, 0, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
    env.db.add(asset)
    env.db.commit()
    env.db.expire_all()
    assert asset_to_dict(asset)["scheduled_for"] == "2099-01-02T03:30:00+00:00"  # the page needs the offset


def test_a_video_already_uploading_is_not_uploaded_twice(env, monkeypatch):
    video = env.tmp / "v.mp4"
    video.write_bytes(b"v")
    env.make_channel()
    asset = ContentAsset(owner_id=env.user.id, title="T-up", kind="short", source_type="script", output_path=str(video),
                         thumbnail_path=str(video), youtube_description="d", youtube_tags="t")
    env.db.add(asset)
    env.db.commit()
    second = []

    class FakeYouTube:
        def __init__(self, *_a):
            pass

        def upload_video(self, *_a, **_k):
            with pytest.raises(HTTPException) as err:  # the user clicks again while the first upload runs
                script_video.upload_script_to_youtube(asset.id, None, env.user, env.db)
            second.append(err.value.status_code)
            return "VID"

    monkeypatch.setattr(script_video, "YouTubeService", FakeYouTube)
    assert script_video.upload_script_to_youtube(asset.id, None, env.user, env.db)["youtube_video_id"] == "VID"
    assert second == [409] and not tasks.uploads.is_active(asset.id)


def test_installed_audio_library_works_with_faster_whisper(tmp_path):
    import wave

    from faster_whisper.audio import decode_audio

    with wave.open(str(tmp_path / "a.wav"), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(b"\0\0" * 16000)
    assert len(decode_audio(str(tmp_path / "a.wav"))) == 16000


def test_a_second_render_is_refused_while_the_first_one_runs(env):
    asset = ContentAsset(owner_id=env.user.id, title="T-double", kind="short", source_type="script", script_text="Hello there.", status="done")
    env.db.add(asset)
    env.db.commit()
    assert asset_ops.rendering_reason(env.db, asset) == ""
    run = PipelineRun(owner_id=env.user.id, asset_id=asset.id, stage=PipelineStage.review, status="awaiting_approval")
    env.db.add(run)
    env.db.commit()
    assert asset_ops.rendering_reason(env.db, asset) == ""  # making it again while reviewing is allowed
    run.status = "running"
    env.db.commit()
    with pytest.raises(HTTPException) as refused:
        script_video.queue_script_ai_render(asset.id, env.user, env.db)
    assert refused.value.status_code == 409
    run.status, asset.status = "done", "queued"
    env.db.commit()
    assert "already being made" in asset_ops.rendering_reason(env.db, asset)


def test_expired_sign_in_is_remembered_and_stops_the_automatic_syncs(env, monkeypatch):
    cfg.update_user_settings({"google_client_id": "c", "google_client_secret": "s", "sync_interval_minutes": 60})
    monkeypatch.setattr(scheduler, "_last_attempt", {})
    monkeypatch.setattr(scheduler, "enqueue", lambda *_a, **_k: None)

    class Creds:
        valid, token, expiry, error = False, "new", None, RefreshError("invalid_grant: Token has been expired or revoked.")

        def refresh(self, _request):
            if self.error:
                raise self.error

    creds = Creds()
    monkeypatch.setattr(youtube_service, "_credentials_for", lambda _channel: creds)
    monkeypatch.setattr(youtube_service, "build", lambda *_a, **_k: None)
    ch = env.make_channel()
    with pytest.raises(youtube_service.YouTubePermissionError):
        YouTubeService(ch, env.db)
    assert ch.signin_expired and ch.id not in scheduler.run_due_channel_syncs()
    creds.error = None
    YouTubeService(ch, env.db)
    assert not ch.signin_expired and ch.id in scheduler.run_due_channel_syncs()


def test_a_full_disk_stops_a_render_before_it_starts(monkeypatch):
    monkeypatch.setattr(tasks.shutil, "disk_usage", lambda _p: SimpleNamespace(free=1e9))
    with pytest.raises(RuntimeError, match="1.0 GB free"):
        tasks._need_disk_space()


def test_new_views_count_only_what_was_gained_since_the_last_sync(env):
    ch = env.make_channel()
    day = lambda n: dt.date(2026, 12, n)  # noqa: E731
    at = lambda n: dt.datetime(2026, 12, n, tzinfo=dt.timezone.utc)  # noqa: E731
    old, late, fresh = (
        YouTubeVideo(channel_id=ch.id, video_id=f"nv{i}", title="t", published_at=published)
        for i, published in enumerate([at(1), at(1), at(3)])
    )
    env.db.add_all([old, late, fresh])
    env.db.flush()
    for video, n, views in [
        (old, 1, 1000), (old, 2, 1010), (old, 5, 1040), (old, 6, 1035),  # no sync on 3 and 4; views taken back on 6
        (late, 5, 900),  # an old video first seen on 5: its past views are not a gain
        (fresh, 5, 7), (fresh, 6, 9),  # published after the previous sync: all its views are new
    ]:
        env.db.add(VideoStatsSnapshot(video_id=video.id, snapshot_date=day(n), view_count=views))
    env.db.commit()
    expected = [
        {"date": "2026-12-02", "views": 10, "days": 1},
        {"date": "2026-12-05", "views": 37, "days": 3},
        {"date": "2026-12-06", "views": 2, "days": 1},
    ]
    assert _new_views(ch.id, None, env.db) == expected
    assert _new_views(ch.id, at(5), env.db) == expected[1:]  # the day before the range is still the starting point
def test_long_script_is_spoken_completely():
    from app.studio_engine.beat_builder import _build_beats_heuristic

    script = " ".join(f"Word{i} is one more thing to say here." for i in range(80))
    beats = _build_beats_heuristic("Title", script, "explainer")
    assert " ".join(b["say"] for b in beats).split() == script.split()
    assert max(len(b["say"]) for b in beats) <= 360


def test_cancel_does_not_start_the_next_provider():
    from app.providers import run_chain

    started = []

    def cancelled():
        raise job_control.JobCancelled("Cancelled by you.")

    with pytest.raises(job_control.JobCancelled):
        run_chain("voice", [("first", cancelled), ("second", lambda: started.append(1))])
    assert started == []


def test_making_a_video_again_needs_a_new_approval(env):
    asset = ContentAsset(owner_id=env.user.id, title="T-again", kind="short", source_type="script", status="done",
                         approved_at=dt.datetime.now(dt.timezone.utc), approved_by="Me")
    env.db.add(asset)
    env.db.commit()
    tasks._run_asset_task("t_render", asset.id, lambda _db, _asset: None)
    env.db.expire_all()
    assert asset.approved_at is None and asset.approved_by == ""


def test_a_video_being_made_again_cannot_be_approved(env):
    from app.agents.pipeline import approve_run

    asset = ContentAsset(owner_id=env.user.id, title="T-busy", kind="short", source_type="script", status="processing")
    env.db.add(asset)
    env.db.flush()
    run = PipelineRun(owner_id=env.user.id, asset_id=asset.id, stage=PipelineStage.review, status="awaiting_approval", checkpoint="{}")
    env.db.add(run)
    env.db.commit()
    with pytest.raises(ValueError, match="new version"):
        approve_run(env.db, run, "Me")


def test_upload_goes_to_the_chosen_channel_and_never_twice_by_accident(env, monkeypatch):
    video = env.tmp / "v.mp4"
    video.write_bytes(b"v")
    env.make_channel()
    chosen, used = env.make_channel(), []
    asset = ContentAsset(owner_id=env.user.id, title="T-channel", kind="short", source_type="script", output_path=str(video),
                         thumbnail_path=str(video), youtube_description="d", youtube_tags="t", target_channel=chosen.channel_id)
    env.db.add(asset)
    env.db.commit()

    class FakeYouTube:
        def __init__(self, channel, _db):
            used.append(channel.channel_id)

        def upload_video(self, *_a, **_k):
            return "VID"

    monkeypatch.setattr(script_video, "YouTubeService", FakeYouTube)
    script_video.upload_script_to_youtube(asset.id, None, env.user, env.db)
    with pytest.raises(HTTPException) as err:
        script_video.upload_script_to_youtube(asset.id, None, env.user, env.db)
    assert err.value.status_code == 409 and used == [chosen.channel_id]


def test_a_saved_key_can_be_removed(env, monkeypatch):
    from app.routers.settings import SettingsUpdate, write_settings

    monkeypatch.setenv("GEMINI_API_KEY", "")
    write_settings(SettingsUpdate(gemini_api_key="abc"), env.user)
    assert cfg.get_settings().gemini_api_key == "abc"
    assert write_settings(SettingsUpdate(clear_secrets=["gemini_api_key"]), env.user)["has_gemini_key"] is False


def test_a_link_can_not_be_read_as_a_yt_dlp_option(tmp_path):
    from app.studio_engine.media_tools import MediaToolError, download_media

    with pytest.raises(MediaToolError):
        download_media("--exec=anything", tmp_path)
