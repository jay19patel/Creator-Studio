"""Planner: dates, AI topics, starting videos on time, and the path to an approved, scheduled upload."""

import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

import app.agents.pipeline as pipeline
import app.scheduler as scheduler
from app.agents import planner
from app.database import SessionLocal
from app.main import app
from app.models import ContentAsset, ContentPlan, PipelineRun, PlanItem
from app.routers import planner as planner_api
from app.studio_engine import director, scene_plan

client = TestClient(app)
NOW = dt.datetime.now(dt.timezone.utc)
DAY = dt.timedelta(days=1)


@pytest.fixture()
def world(env, monkeypatch):
    """No real AI, rendering or YouTube. `prompts` and `uploads` show what was asked and sent."""
    prompts, uploads = [], []

    def offline(*_a, **_k):
        raise RuntimeError("no model")

    def topics(prompt, **_k):
        prompts.append(prompt)
        if "short week themes" in prompt:
            return '{"title": "Python Basics", "weeks": ["Start", "Loops"]}'
        n = len(prompts)  # two at a time and one repeat, like a small model
        return json.dumps({"videos": [{"title": f"Topic {n}a", "points": ["x"]}, {"title": f"topic {n}A"}, {"title": f"Topic {n}b", "points": ["y", "z"]}] * 2})

    def script(prompt, **_k):
        prompts.append(prompt)
        return ("Aaj hum variables seekhenge. Follow karo.", "fake") if "Write the spoken script" in prompt else ('{"angle": "a", "hook": "h", "key_points": ["other"]}', "fake")

    def render(asset_id):
        with SessionLocal() as db:
            asset = db.get(ContentAsset, asset_id)
            out = env.tmp / f"{asset_id}.mp4"
            out.write_bytes(b"video")
            asset.output_path, asset.status = str(out), "done"
            db.commit()

    class FakeYT:
        def __init__(self, *_a):
            pass

        def upload_video(self, _path, **kw):
            uploads.append((kw["privacy_status"], kw["publish_at"]))
            return "vid1"

    monkeypatch.setattr(planner, "complete", topics)
    monkeypatch.setattr(pipeline, "complete_with_provider", script)
    monkeypatch.setattr(director, "complete", offline)
    monkeypatch.setattr(scene_plan, "complete", offline)
    monkeypatch.setattr(pipeline, "task_render_script_video", render)
    monkeypatch.setattr(pipeline, "YouTubeService", FakeYT)
    for module in (pipeline, planner_api, scheduler):
        monkeypatch.setattr(module, "enqueue", lambda *_a, **_k: None)
    env.make_channel()
    env.prompts, env.uploads = prompts, uploads
    yield env
    env.db.rollback()
    for plan in env.db.query(ContentPlan).filter(ContentPlan.owner_id == env.user.id):
        for item in plan.items:
            if item.run and item.run.asset_id and (asset := env.db.get(ContentAsset, item.run.asset_id)):
                env.db.delete(asset)
        env.db.delete(plan)
    env.db.commit()


def add_plan(env, *offsets, status="active", fmt="ai_video", lead=1):
    settings = {"start_date": dt.date.today().isoformat(), "days": 7, "weekdays": list(range(7)), "times": ["19:00:00"],
                "format": fmt, "language": "hinglish", "level": "beginner", "lead_days": lead}
    plan = ContentPlan(owner_id=env.user.id, title="Python Basics", description="Python tutorial", settings=json.dumps(settings), status=status)
    plan.items = [PlanItem(title=f"Video {i + 1}", points='["naam", "value"]', format=fmt, publish_at=NOW + o) for i, o in enumerate(offsets)]
    env.db.add(plan)
    env.db.commit()
    return plan


def drive(env, item):
    for _ in range(8):
        env.db.expire_all()
        if item.run.status != "ready":
            return item.run
        pipeline.advance_run(item.run_id)
    raise AssertionError("the run never stopped")


def state(env, plan, n=0):
    return client.get(f"/api/plans/{plan.id}").json()["plan"]["items"][n]


def test_slots_follow_days_times_and_weeks():
    monday = {"start_date": "2030-01-07", "days": 14, "weekdays": [0, 6], "times": ["19:00:00", "09:30:00"]}
    got = [(week, at.astimezone().strftime("%d %H:%M")) for week, at in planner.slots(monday)]
    assert got == [(0, "07 09:30"), (0, "07 19:00"), (0, "13 09:30"), (0, "13 19:00"), (1, "14 09:30"), (1, "14 19:00"), (1, "20 09:30"), (1, "20 19:00")]


def test_create_writes_one_unique_topic_per_slot(world):
    start = (dt.date.today() + DAY).isoformat()
    res = client.post("/api/plans", json={"description": "Python tutorial", "start_date": start, "days": 10})
    plan_id = res.json()["plan"]["id"]
    assert res.json()["plan"]["status"] == "planning"
    planner.task_write_plan(plan_id)
    plan = client.get(f"/api/plans/{plan_id}").json()["plan"]
    titles = [i["title"].lower() for i in plan["items"]]
    assert (plan["status"], plan["title"], len(titles), len(set(titles))) == ("draft", "Python Basics", 10, 10)
    assert [i["theme"] for i in plan["items"]] == ["Start"] * 7 + ["Loops"] * 3
    assert scheduler.run_due_plans(NOW + 5 * DAY) == []  # a draft never starts by itself

    first = plan["items"][0]
    base = f"/api/plans/{plan_id}/items/{first['id']}"
    edited = client.patch(base, json={"title": " New ", "format": "facecam", "points": ["p"]}).json()["plan"]["items"][0]
    assert (edited["title"], edited["format"], edited["points"]) == ("New", "facecam", ["p"])
    assert client.patch(base, json={"publish_at": NOW.isoformat()}).status_code == 400
    assert len(client.delete(base).json()["plan"]["items"]) == 9


def test_bad_plans_and_ai_failures_are_explained(world, monkeypatch):
    good = {"description": "Python tutorial", "start_date": (dt.date.today() + DAY).isoformat()}
    assert client.post("/api/plans", json={**good, "start_date": "2020-01-01"}).status_code == 400
    assert client.post("/api/plans", json={**good, "days": 62, "times": ["09:00", "19:00"]}).status_code == 400
    assert client.post("/api/plans", json={**good, "days": 1, "weekdays": [(dt.date.today() + 3 * DAY).weekday()]}).status_code == 400
    assert client.post("/api/plans", json={**good, "weekdays": []}).status_code == 422
    monkeypatch.setattr(planner, "complete", lambda *_a, **_k: '{"videos": []}')
    plan_id = client.post("/api/plans", json=good).json()["plan"]["id"]
    planner.task_write_plan(plan_id)
    plan = client.get(f"/api/plans/{plan_id}").json()["plan"]
    assert plan["status"] == "failed" and "enough video topics" in plan["error"]
    assert client.post(f"/api/plans/{plan_id}/rewrite").json()["plan"]["status"] == "planning"


def test_only_due_videos_start_and_only_once(world):
    plan = add_plan(world, -DAY, DAY / 2, 3 * DAY)
    late, due, later = plan.items
    assert scheduler.run_due_plans(NOW) == [due.id]
    assert scheduler.run_due_plans(NOW) == []
    assert planner.start_item(world.db, due) is None
    assert [state(world, plan, n)["state"] for n in range(3)] == ["late", "making", "planned"]
    client.patch(f"/api/plans/{plan.id}", json={"status": "paused"})
    assert scheduler.run_due_plans(NOW + 2 * DAY + DAY / 2) == []
    client.delete(f"/api/pipeline/{due.run_id}")
    assert state(world, plan, 1)["state"] == "removed"  # and it is not made again


def test_planned_video_is_made_approved_and_scheduled(world):
    plan = add_plan(world, DAY / 2, 3 * DAY)
    item = plan.items[0]
    scheduler.run_due_plans(NOW)
    assert drive(world, item).status == "awaiting_approval"
    script_prompt = next(p for p in world.prompts if "Write the spoken script" in p)
    assert all(t in script_prompt for t in ("video 1 of 2", "Hinglish", "naam; value", "Video 2"))
    assert state(world, plan)["state"] == "approve" and world.uploads == []
    asset = world.db.get(ContentAsset, item.run.asset_id)
    assert asset.scheduled_for == item.publish_at

    # Not happy with the AI video: switch to facecam, then back, before approving.
    assert client.post(f"/api/director/{asset.id}/choose", json={"format": "facecam"}).status_code == 200
    now = state(world, plan)
    assert (now["state"], now["format"]) == ("record", "facecam")
    assert client.post(f"/api/director/{asset.id}/choose", json={"format": "ai_video"}).status_code == 200
    assert state(world, plan)["state"] == "make"
    assert client.post(f"/api/director/{asset.id}/make").status_code == 200
    assert drive(world, item).status == "awaiting_approval"

    assert client.post(f"/api/pipeline/{item.run_id}/approve").status_code == 200
    drive(world, item)
    assert world.uploads == [("private", item.publish_at)]
    assert state(world, plan)["state"] == "scheduled"
    assert client.patch(f"/api/plans/{plan.id}/items/{item.id}", json={"publish_at": (NOW + 5 * DAY).isoformat()}).status_code == 400


def test_facecam_plan_waits_for_the_recording(world):
    plan = add_plan(world, DAY / 2, fmt="facecam")
    scheduler.run_due_plans(NOW)
    drive(world, plan.items[0])
    now = state(world, plan)
    assert (now["state"], now["format"]) == ("record", "facecam")


def test_late_approval_never_publishes_until_a_new_time_is_picked(world):
    plan = add_plan(world, DAY / 2)
    item = plan.items[0]
    scheduler.run_due_plans(NOW)
    drive(world, item)
    asset = world.db.get(ContentAsset, item.run.asset_id)
    asset.scheduled_for = item.publish_at = NOW - DAY
    world.db.commit()
    client.post(f"/api/pipeline/{item.run_id}/approve")
    assert drive(world, item).status == "blocked"
    assert state(world, plan)["state"] == "late" and world.uploads == []
    new = NOW + 2 * DAY
    assert client.patch(f"/api/plans/{plan.id}/items/{item.id}", json={"publish_at": new.isoformat()}).status_code == 200
    drive(world, item)
    assert world.uploads == [("private", new)]


def test_new_time_before_the_script_exists_reaches_the_run(world):
    plan = add_plan(world, DAY / 2)
    item = plan.items[0]
    scheduler.run_due_plans(NOW)
    new = NOW + 2 * DAY
    client.patch(f"/api/plans/{plan.id}/items/{item.id}", json={"publish_at": new.isoformat()})
    drive(world, item)
    assert world.db.get(ContentAsset, item.run.asset_id).scheduled_for == new


def test_deleting_a_plan_keeps_its_started_videos(world):
    plan = add_plan(world, DAY / 2, 3 * DAY)
    scheduler.run_due_plans(NOW)
    run_id = plan.items[0].run_id
    assert client.delete(f"/api/plans/{plan.id}").status_code == 200
    world.db.expire_all()
    assert world.db.get(PipelineRun, run_id) is not None
