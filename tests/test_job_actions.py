"""Tests for job cancel/pause/restart/delete, My files delete, Content library delete and pipeline run actions."""

import datetime as dt
import subprocess
import threading
import time

import pytest
from fastapi.testclient import TestClient

import app.agents.pipeline as pipeline
import app.job_control as jc
import app.routers.jobs as jobs_router
import app.tasks as tasks
import app.worker as worker
from app.jobs import track_job
from app.main import app
from app.models import BackgroundJob, ContentAsset, PipelineRun, PipelineStage

client = TestClient(app)


def _wait(cond, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def _proc_state(pid):
    return subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


# ---------------------------------------------------------------- job_control

def test_cancel_kills_a_running_process_and_pause_freezes_it():
    out = {}

    def work():
        ctl, token = jc.attach(910001)
        try:
            jc.run_process(["sleep", "30"], timeout=60)
        except jc.JobCancelled:
            out["cancelled"] = True
        finally:
            jc.detach(910001, token)

    t = threading.Thread(target=work)
    t.start()
    assert _wait(lambda: jc.is_active(910001) and jc._controls[910001].procs)
    pid = next(iter(jc._controls[910001].procs)).pid

    assert jc.pause(910001) and _wait(lambda: _proc_state(pid).startswith("T"))  # SIGSTOP'd
    assert jc.resume(910001) and _wait(lambda: not _proc_state(pid).startswith("T"))
    assert jc.cancel(910001)
    t.join(8)
    assert out == {"cancelled": True} and not t.is_alive() and not jc.is_active(910001)
    assert jc.cancel(910001) is False  # nothing left to control


def test_run_process_timeout_kills_the_group():
    start = time.time()
    with pytest.raises(subprocess.TimeoutExpired):
        jc.run_process(["sleep", "30"], timeout=1)
    assert time.time() - start < 6
    res = jc.run_process(["echo", "hi"])
    assert res.returncode == 0 and res.stdout.strip() == "hi"


def test_checkpoint_blocks_while_paused_and_raises_after_cancel():
    def run_job(job_id, action):
        ready, go, state = threading.Event(), threading.Event(), {}

        def work():
            _ctl, token = jc.attach(job_id)
            ready.set()
            go.wait(5)
            try:
                jc.checkpoint()
                state["passed"] = True
            except jc.JobCancelled:
                state["cancelled"] = True
            finally:
                jc.detach(job_id, token)

        t = threading.Thread(target=work)
        t.start()
        assert ready.wait(5)
        jc.pause(job_id)
        go.set()
        time.sleep(1.0)
        assert t.is_alive() and not state  # held at the checkpoint while paused
        action(job_id)
        t.join(5)
        return state

    assert run_job(910002, jc.resume) == {"passed": True}
    assert run_job(910003, jc.cancel) == {"cancelled": True}  # a paused job still stops when cancelled


def test_track_job_records_cancelled_and_shares_control_with_nested_jobs(env):
    def work():
        db = worker_db()
        try:
            with track_job(db, task_name="t_outer", related_kind="x", related_id=1) as outer:
                state["outer"] = outer.id
                with track_job(db, task_name="t_inner", related_kind="x", related_id=2) as inner:
                    state["inner"] = inner.id
                    jc.run_process(["sleep", "30"], timeout=60)
        except jc.JobCancelled:
            state["raised"] = True
        finally:
            db.close()

    from app.database import SessionLocal as worker_db

    state = {}
    t = threading.Thread(target=work)
    t.start()
    assert _wait(lambda: "inner" in state and jc.is_active(state["inner"]) and jc._controls[state["inner"]].procs)
    assert jc._controls[state["outer"]] is jc._controls[state["inner"]]  # one click stops the whole chain
    assert jc.cancel(state["outer"])
    t.join(8)
    env.db.expire_all()
    assert state.get("raised") and env.db.get(BackgroundJob, state["outer"]).status == "cancelled"
    assert env.db.get(BackgroundJob, state["inner"]).status == "cancelled"


def test_asset_task_cancel_marks_asset_failed_with_a_plain_message(env):
    asset = ContentAsset(owner_id=env.user.id, title="T-cancel-me", kind="short", source_type="script", status="queued")
    env.db.add(asset)
    env.db.commit()

    def body(db, a):
        raise jc.JobCancelled("Cancelled by you.")

    tasks._run_asset_task("t_cancel", asset.id, body)
    env.db.expire_all()
    job = env.db.query(BackgroundJob).filter_by(task_name="t_cancel").order_by(BackgroundJob.id.desc()).first()
    assert job.status == "cancelled" and job.error == ""
    assert env.db.get(ContentAsset, asset.id).error == "Cancelled by you." and env.db.get(ContentAsset, asset.id).status == "failed"


# ---------------------------------------------------------------- Jobs API

def _job(env, status, task="t_job", kind="content_asset", rid=1):
    job = BackgroundJob(task_name=task, related_kind=kind, related_id=rid, status=status)
    env.db.add(job)
    env.db.commit()
    env.jobs.append(job.id)
    return job


def test_jobs_api_offers_the_right_controls_and_counts(env):
    running, paused, failed, cancelled = (_job(env, s) for s in ("running", "paused", "failed", "cancelled"))
    restartable = _job(env, "failed", task="render_script_video")
    body = client.get("/api/jobs?status=all&page_size=100").json()
    by_id = {j["id"]: j for j in body["jobs"]}
    assert by_id[running.id]["controls"] == ["pause", "cancel"] and by_id[paused.id]["controls"] == ["resume", "cancel"]
    assert by_id[failed.id]["controls"] == ["delete"] and by_id[restartable.id]["controls"] == ["restart", "delete"]
    assert body["job_counts"]["paused"] >= 1 and body["job_counts"]["running"] >= 2  # running includes paused
    assert {running.id, paused.id} <= {j["id"] for j in client.get("/api/jobs?status=running&page_size=100").json()["jobs"]}
    assert cancelled.id in {j["id"] for j in client.get("/api/jobs?status=failed_or_stub&page_size=100").json()["jobs"]}


def test_pause_resume_cancel_api_on_a_live_job(env):
    job = _job(env, "running")
    _ctl, token = jc.attach(job.id)
    try:
        assert client.post(f"/api/jobs/{job.id}/pause").json()["job"]["status"] == "paused"
        assert jc._controls[job.id].paused
        assert client.post(f"/api/jobs/{job.id}/pause").status_code == 409  # already paused
        assert client.post(f"/api/jobs/{job.id}/resume").json()["job"]["status"] == "running"
        assert client.post(f"/api/jobs/{job.id}/cancel").json()["job"]["status"] == "cancelled"
        assert jc._controls[job.id].cancelled.is_set()
    finally:
        jc.detach(job.id, token)


def test_stale_running_job_is_closed_out_instead_of_stuck(env):
    job = _job(env, "running")  # row says running, but no thread owns it (left over from a crash)
    res = client.post(f"/api/jobs/{job.id}/cancel")
    assert res.status_code == 409 and "already stopped" in res.json()["detail"]
    env.db.refresh(job)
    assert job.status == "cancelled" and job.finished_at is not None


def test_delete_and_clear_jobs_never_touch_active_ones(env):
    active_id, done_id, failed_id = (_job(env, s).id for s in ("running", "succeeded", "failed"))
    assert client.delete(f"/api/jobs/{active_id}").status_code == 409
    assert client.delete(f"/api/jobs/{done_id}").json() == {"ok": True}
    assert client.delete("/api/jobs/999999").status_code == 404
    assert client.delete("/api/jobs").json()["deleted"] >= 1
    env.db.expire_all()
    assert env.db.get(BackgroundJob, failed_id) is None and env.db.get(BackgroundJob, active_id) is not None


def test_restart_requeues_the_same_task_for_the_same_item(env, monkeypatch):
    queued = []
    monkeypatch.setattr(jobs_router, "enqueue", lambda fn, rid, heavy=False: queued.append((fn.__name__, rid, heavy)))
    asset = ContentAsset(owner_id=env.user.id, title="T-restart", kind="short", source_type="script", status="failed", error="boom")
    env.db.add(asset)
    env.db.commit()
    job = _job(env, "failed", task="render_script_video", rid=asset.id)

    assert client.post(f"/api/jobs/{job.id}/restart").json() == {"ok": True}
    assert queued == [("task_render_script_video", asset.id, True)]  # render goes to the heavy pool
    env.db.refresh(asset)
    assert asset.status == "queued" and asset.error == ""

    assert client.post(f"/api/jobs/{_job(env, 'failed', task='t_unknown').id}/restart").status_code == 409
    assert client.post(f"/api/jobs/{_job(env, 'running', task='render_script_video', rid=asset.id).id}/restart").status_code == 409
    gone = _job(env, "failed", task="generate_pdf_report", rid=987654)
    assert client.post(f"/api/jobs/{gone.id}/restart").status_code == 404  # its item was deleted


def test_restart_of_a_pipeline_stage_job_retries_the_failed_run(env, monkeypatch):
    monkeypatch.setattr(pipeline, "enqueue", lambda *a, **k: None)
    run = PipelineRun(owner_id=env.user.id, stage=PipelineStage.script, status="failed", error="boom")
    env.db.add(run)
    env.db.commit()
    job = _job(env, "failed", task="pipeline_script", kind="pipeline_run", rid=run.id)
    assert client.post(f"/api/jobs/{job.id}/restart").json() == {"ok": True}
    env.db.refresh(run)
    assert run.status == "ready" and run.stage == PipelineStage.script


# ---------------------------------------------------------------- My files delete

@pytest.fixture()
def workspace(env):
    ws = env.tmp / "ws"
    client.post("/api/settings", json={"workspace_dir": str(ws)})
    (ws / "Shorts").mkdir(parents=True)
    return ws


def _item(ws, name="0001-demo", size=100):
    folder = ws / "Shorts" / name
    folder.mkdir()
    (folder / "video.mp4").write_bytes(b"x" * size)
    (folder / "thumbnail.jpg").write_bytes(b"y")
    return folder


def test_delete_files_removes_the_folder_and_updates_the_library(env, workspace):
    folder = _item(workspace, size=500)
    asset = ContentAsset(owner_id=env.user.id, title="T-files", kind="short", source_type="script", status="done",
                         output_path=str(folder / "video.mp4"), thumbnail_path=str(folder / "thumbnail.jpg"))
    env.db.add(asset)
    env.db.commit()
    res = client.post("/api/files/delete", json={"paths": [str(folder)]}).json()
    assert res["deleted"] == 1 and res["freed_bytes"] == 501 and not folder.exists(), res
    env.db.refresh(asset)
    assert (asset.output_path, asset.thumbnail_path, asset.status) == ("", "", "draft")  # script kept, video gone


def test_delete_files_refuses_anything_outside_item_folders(env, workspace):
    outside = env.tmp / "precious"
    outside.mkdir()
    for bad in (outside, workspace, workspace / "Shorts", workspace / "Shorts" / "nope"):
        res = client.post("/api/files/delete", json={"paths": [str(bad)]}).json()
        assert res["deleted"] == 0 and res["results"][0]["ok"] is False
    assert outside.exists() and (workspace / "Shorts").exists()


def test_delete_files_skips_a_folder_that_is_being_made(env, workspace):
    folder = _item(workspace)
    asset = ContentAsset(owner_id=env.user.id, title="T-busy-files", kind="short", source_type="script", status="processing",
                         output_path=str(folder / "video.mp4"))
    env.db.add(asset)
    env.db.commit()
    _job(env, "running", task="render_script_video", rid=asset.id)
    res = client.post("/api/files/delete", json={"paths": [str(folder)]}).json()
    assert res["deleted"] == 0 and "right now" in res["results"][0]["error"] and folder.exists()


# ---------------------------------------------------------------- Content library

def _asset(env, title, **kw):
    asset = ContentAsset(owner_id=env.user.id, title=f"T-{title}", kind="short", source_type="script", status="done", **kw)
    env.db.add(asset)
    env.db.commit()
    return asset


def test_library_delete_keeps_files_unless_asked(env, workspace):
    keep, wipe = _item(workspace, "0001-keep"), _item(workspace, "0002-wipe", size=40)
    a = _asset(env, "keep", output_path=str(keep / "video.mp4"))
    b = _asset(env, "wipe", output_path=str(wipe / "video.mp4"), thumbnail_path=str(wipe / "thumbnail.jpg"))
    a_id, b_id = a.id, b.id
    assert client.post("/api/library/delete", json={"ids": [a_id]}).json()["deleted"] == 1
    assert keep.exists()
    res = client.post("/api/library/delete", json={"ids": [b_id], "delete_files": True}).json()
    assert res["deleted"] == 1 and res["freed_bytes"] == 41 and not wipe.exists()
    env.db.expire_all()
    assert env.db.get(ContentAsset, a_id) is None and env.db.get(ContentAsset, b_id) is None


def test_library_delete_blocks_busy_items_and_reports_why(env):
    running = _asset(env, "rendering")
    _job(env, "running", task="render_script_video", rid=running.id)
    in_run = _asset(env, "in-run")
    env.db.add(PipelineRun(owner_id=env.user.id, asset_id=in_run.id, stage=PipelineStage.learn, status="waiting"))
    env.db.commit()
    finished = _asset(env, "finished")
    env.db.add(PipelineRun(owner_id=env.user.id, asset_id=finished.id, stage=PipelineStage.done, status="done"))
    env.db.commit()

    res = client.post("/api/library/delete", json={"ids": [running.id, in_run.id, finished.id, 424242]}).json()
    by_id = {r["id"]: r for r in res["results"]}
    assert "Background jobs" in by_id[running.id]["error"] and "Pipeline run" in by_id[in_run.id]["error"]
    assert by_id[finished.id]["ok"] and by_id[424242]["error"] == "Item not found."
    assert client.delete(f"/api/scripts/{running.id}").status_code == 409  # the old single-delete route is guarded too


def test_library_retry_picks_the_task_for_the_item(env, monkeypatch):
    queued = []
    monkeypatch.setattr(worker, "enqueue", lambda fn, aid, heavy=False: queued.append((fn.__name__, heavy)))
    clip = _asset(env, "clip", source_url="https://youtube.com/watch?v=x")
    clip.source_type, clip.status, clip.error = "video_to_script", "failed", "x"
    env.db.commit()
    assert client.post(f"/api/library/{clip.id}/retry").json()["task"] == "task_extract_script_from_video"
    assert queued == [("task_extract_script_from_video", False)]
    env.db.refresh(clip)
    assert clip.status == "queued" and clip.error == ""
    old = _asset(env, "old", script_text="said in the video")
    old.source_type = "youtube_url_clip"  # the script it carries must not turn it into an AI video over its file
    env.db.commit()
    assert client.post(f"/api/library/{old.id}/retry").json()["task"] == "task_cut_shorts_from_youtube"
    empty = _asset(env, "empty")
    assert client.post(f"/api/library/{empty.id}/retry").status_code == 409  # no script, nothing to run
    facecam = _asset(env, "cam")
    facecam.source_type = "facecam_recording"
    env.db.commit()
    assert "no recording" in client.post(f"/api/library/{facecam.id}/retry").json()["detail"].lower()


# ---------------------------------------------------------------- Pipeline run actions

def test_pause_resume_and_delete_a_waiting_run(env, monkeypatch):
    queued = []
    monkeypatch.setattr(pipeline, "enqueue", lambda *a, **k: queued.append(a))
    run = PipelineRun(owner_id=env.user.id, stage=PipelineStage.learn, status="waiting",
                      next_run_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5))
    env.db.add(run)
    env.db.commit()
    assert client.post(f"/api/pipeline/{run.id}/pause").json()["run"]["status"] == "paused"
    assert not pipeline.is_due(run) and client.post(f"/api/pipeline/{run.id}/pause").status_code == 400
    assert client.post(f"/api/pipeline/{run.id}/resume").json()["run"]["status"] == "waiting"  # back to what it was
    assert client.post(f"/api/pipeline/{run.id}/cancel").status_code == 400  # nothing is running
    assert client.delete(f"/api/pipeline/{run.id}").json() == {"ok": True}
    assert client.delete(f"/api/pipeline/{run.id}").status_code == 404


def test_running_stage_can_be_paused_cancelled_but_not_deleted(env, monkeypatch):
    monkeypatch.setattr(pipeline, "enqueue", lambda *a, **k: None)
    run = PipelineRun(owner_id=env.user.id, stage=PipelineStage.production, status="running")
    env.db.add(run)
    env.db.commit()
    job = _job(env, "running", task="pipeline_production", kind="pipeline_run", rid=run.id)
    _ctl, token = jc.attach(job.id)
    try:
        assert client.delete(f"/api/pipeline/{run.id}").status_code == 400
        assert client.post(f"/api/pipeline/{run.id}/pause").json()["run"]["job_status"] == "paused"
        assert client.post(f"/api/pipeline/{run.id}/resume").json()["run"]["job_status"] == "running"
        client.post(f"/api/pipeline/{run.id}/cancel")
        assert jc._controls[job.id].cancelled.is_set()
    finally:
        jc.detach(job.id, token)
    env.db.expire_all()
    assert env.db.get(BackgroundJob, job.id).status == "cancelled"
