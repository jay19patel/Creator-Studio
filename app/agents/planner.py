"""Planner: turn one description ("Python tutorial, 1 week") into dated videos, then start each one's normal
pipeline run ahead of its publish time.

A plan only decides what to make and when. Everything after that (script, video, copyright check, approval, upload)
is the same PipelineRun as any other video. The plan's context travels in the run's checkpoint under "plan".
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import threading

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import news
from app.agents import growth
from app.agents.pipeline import retry_run, start_run
from app.channels import channel_for
from app.database import SessionLocal
from app.date_filters import as_utc, local_date
from app.jobs import track_job
from app.job_control import checkpoint, report
from app.llm import complete, extract_json
from app.models import ContentAsset, ContentPlan, PipelineRun, PipelineStage, PlanItem
from app.studio_engine import director
from app.tasks import _ActiveTaskRegistry

logger = logging.getLogger(__name__)

LANGUAGES = {
    "hinglish": "Hinglish: simple everyday Hindi written in English letters",
    "hi": "Hindi in Devanagari script",
    "gu": "Gujarati in Gujarati script",
    "en": "simple English",
}
MAX_VIDEOS = 62
_MIN_NOTICE = dt.timedelta(minutes=5)  # an upload needs a little time before YouTube can publish it
_writing = _ActiveTaskRegistry()
_start_lock = threading.Lock()


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


# ------------------------------------------------------------------ writing a plan

def slots(settings: dict) -> list[tuple[int, dt.datetime]]:
    """Every publish time as (week number from 0, UTC time). Times are this computer's local time."""
    start = dt.date.fromisoformat(settings["start_date"])
    times = sorted(dt.time.fromisoformat(t) for t in settings["times"])
    return [
        (n // 7, dt.datetime.combine(day, t).astimezone(dt.timezone.utc))
        for n in range(settings["days"])
        if (day := start + dt.timedelta(days=n)).weekday() in settings["weekdays"]
        for t in times
    ]


def create_plan(db: Session, owner_id: int, description: str, settings: dict) -> ContentPlan:
    times = slots(settings)
    if not times:
        raise ValueError("No video falls on the days you picked. Add more days.")
    if len(times) > MAX_VIDEOS:
        raise ValueError(f"This plan has {len(times)} videos. The most is {MAX_VIDEOS}.")
    if times[0][1] <= _now() + _MIN_NOTICE:
        raise ValueError("The first publish time has already passed. Pick a later time or start tomorrow.")
    plan = ContentPlan(owner_id=owner_id, title=description[:80], description=description, settings=json.dumps(settings))
    db.add(plan)
    db.commit()
    return plan


def _ask(prompt: str, max_tokens: int) -> dict:
    checkpoint()
    raw = complete(prompt, max_tokens=max_tokens, timeout=300)
    try:
        data = extract_json(raw)
    except ValueError:
        return {}  # small models sometimes break the JSON; the caller asks again or uses a default
    return data if isinstance(data, dict) else {}


def _write(db: Session, plan: ContentPlan) -> None:
    settings, times = json.loads(plan.settings), slots(json.loads(plan.settings))
    channel = channel_for(db, plan.owner_id, settings.get("channel", ""))
    about = (
        f"The creator wants: {plan.description}\nViewer level: {settings['level']}\n"
        f"Write titles and topics in {LANGUAGES[settings['language']]}.\n"
        f"{growth.strategy_context(db, channel) if channel else ''}"
    )
    old = [t for t in db.execute(
        select(PlanItem.title).join(ContentPlan)
        .where(ContentPlan.owner_id == plan.owner_id, ContentPlan.description == plan.description, ContentPlan.id != plan.id)
        .order_by(PlanItem.publish_at.desc())
    ).scalars()] if settings.get("continues") else []
    if old:
        about += f"\nThe series already has these videos, continue after them: {'; '.join(old[:20])}"
    strategy = growth.get_strategy(db, channel.id) if channel else None
    db.commit()  # the AI can take minutes; do not hold the database meanwhile
    if fresh := news.headlines(strategy):
        about += "\nNews of this week, use it only where it fits the series: " + "; ".join(n["title"] for n in fresh[:10])
    weeks = sorted({week for week, _at in times})
    outline = _ask(
        f"Plan a series of {len(times)} YouTube Shorts over {len(weeks)} week(s).\n{about}\n"
        "Go from basic to advanced so each week builds on the one before.\n"
        f'Reply with only JSON: {{"title": series name under 60 characters, "weeks": [exactly {len(weeks)} short week themes]}}.',
        60 + 40 * len(weeks),
    )
    themes = [str(t)[:120] for t in outline.get("weeks") or [] if isinstance(t, str)]
    themes += [""] * (len(weeks) - len(themes))
    videos: list[dict] = []
    seen: set[str] = {t.casefold() for t in old}
    for i, week in enumerate(weeks):
        report(10 + 85 * i // len(weeks), f"Planning week {i + 1} of {len(weeks)}")
        need = len(videos) + sum(w == week for w, _at in times)
        empty = 0
        while (missing := need - len(videos)) > 0 and empty < 3:  # small models often return too few, or repeat a title
            before = len(videos)
            reply = _ask(
                f"Plan the next {missing} YouTube Shorts of a series.\n{about}\n"
                f"All week themes: {'; '.join(t for t in themes if t) or 'none'}\nThis week: {themes[i] or 'continue the series'}\n"
                f"Already planned, never repeat: {'; '.join(v['title'] for v in videos) or 'nothing yet'}\n"
                "Each Short is under one minute, so it covers one small idea. Keep them in teaching order.\n"
                f'Reply with only JSON: {{"videos": [exactly {missing} of {{"title": under 80 characters, "points": [2-4 short topics to cover]}}]}}.',
                150 + 170 * missing,
            )
            for v in reply.get("videos") or []:
                title = " ".join(str(v.get("title") or "").split())[:200] if isinstance(v, dict) else ""
                key = title.casefold()
                if title and key not in seen and len(videos) < need:
                    seen.add(key)
                    points = v.get("points") if isinstance(v.get("points"), list) else []
                    videos.append({"title": title, "points": [str(p)[:200] for p in points][:4], "theme": themes[i]})
            empty = empty + 1 if len(videos) == before else 0
        if len(videos) < need:
            raise RuntimeError("The AI model did not give enough video topics. Try again, or pick a stronger model in Settings.")
    plan.items.clear()
    db.flush()
    in_week: dict[int, int] = {}
    for (week, at), v in zip(times, videos, strict=True):
        in_week[week] = in_week.get(week, 0) + 1
        fmt = "long_video" if in_week[week] <= settings.get("long_per_week", 0) else settings["format"]
        plan.items.append(PlanItem(title=v["title"], points=json.dumps(v["points"]), theme=v["theme"], format=fmt, publish_at=at))
    plan.title = str(outline.get("title") or plan.title)[:120]
    plan.status, plan.error = "active" if settings.get("continues") else "draft", ""  # a repeat was started once already
    db.commit()


def task_write_plan(plan_id: int) -> None:
    if not _writing.start(plan_id):
        return
    db = SessionLocal()
    try:
        plan = db.get(ContentPlan, plan_id)
        if plan is None or plan.status != "planning":
            return
        try:
            with track_job(db, task_name="write_plan", related_kind="content_plan", related_id=plan_id):
                _write(db, plan)
        except Exception as exc:
            logger.warning("plan_writing_failed", extra={"plan_id": plan_id}, exc_info=True)
            db.rollback()
            plan = db.get(ContentPlan, plan_id, populate_existing=True)
            if plan is not None:  # None: deleted while the AI was writing
                plan.status, plan.error = "failed", str(exc)[:500]
                db.commit()
    finally:
        db.close()
        _writing.finish(plan_id)


# ------------------------------------------------------------------ running a plan

def _context(plan: ContentPlan, item: PlanItem) -> dict:
    """What the pipeline needs to know so the script fits its place in the series."""
    settings = json.loads(plan.settings)
    videos = sorted(plan.items, key=lambda i: as_utc(i.publish_at))
    titles, at = [i.title for i in videos], videos.index(item)
    brief = [
        f"This is video {at + 1} of {len(titles)} in the series \"{plan.title}\" ({plan.description}).",
        f"Viewer level: {settings['level']}. Write the script in {LANGUAGES[settings['language']]}.",
    ]
    if at:
        brief.append(f"Earlier videos, do not teach them again: {'; '.join(titles[:at][-8:])}.")
    if at + 1 < len(titles):
        brief.append(f"The next video is: {titles[at + 1]}. The last sentence may tease it.")
    return {"item_id": item.id, "format": item.format, "points": json.loads(item.points), "brief": "\n".join(brief),
            "publish_at": as_utc(item.publish_at).isoformat()}


def start_item(db: Session, item: PlanItem) -> PipelineRun | None:
    """Start this video's pipeline run now. Does nothing if it was started before."""
    with _start_lock:  # the scheduler and a "Make now" click can arrive together
        db.refresh(item)
        if item.started_at is not None:
            return None
        return start_run(db, item.plan.owner_id, topic=item.title, plan_item=item, plan=_context(item.plan, item),
                         channel=json.loads(item.plan.settings).get("channel", ""))


def start_due_items(db: Session, now: dt.datetime) -> list[int]:
    """Start the videos of active plans whose making time has come. A video whose publish time passed while the
    app was closed is left alone: the user decides on a new time first."""
    started = []
    rows = db.execute(
        select(PlanItem).join(ContentPlan).where(ContentPlan.status == "active", PlanItem.started_at.is_(None))
        .order_by(PlanItem.publish_at)
    ).scalars().all()
    for item in rows:
        at = as_utc(item.publish_at)
        if at - dt.timedelta(days=json.loads(item.plan.settings)["lead_days"]) <= now < at and start_item(db, item):
            started.append(item.id)
    return started


def continue_plans(db: Session, now: dt.datetime) -> list[int]:
    """Plan the next round of running plans that repeat, early enough to make its first video in time. A plan
    remembers its next round, so each one is written once."""
    made = []
    for plan in db.execute(select(ContentPlan).where(ContentPlan.status == "active")).scalars().all():
        settings = json.loads(plan.settings)
        if not settings.get("repeat") or settings.get("next") or not plan.items:
            continue
        last = max(as_utc(i.publish_at) for i in plan.items)
        if last - dt.timedelta(days=settings["lead_days"] + 1) > now:
            continue
        start = max(dt.date.fromisoformat(settings["start_date"]) + dt.timedelta(days=settings["days"]), local_date(now) + dt.timedelta(days=1))
        following = ContentPlan(owner_id=plan.owner_id, title=plan.title, description=plan.description, status="planning",
                                settings=json.dumps({**settings, "start_date": start.isoformat(), "continues": plan.id}))
        db.add(following)
        db.flush()
        plan.settings = json.dumps({**settings, "next": following.id})
        db.commit()
        made.append(following.id)
    return made


def reschedule(db: Session, item: PlanItem, at: dt.datetime) -> None:
    at = as_utc(at)
    if at <= _now() + _MIN_NOTICE:
        raise ValueError("Pick a time at least 5 minutes from now.")
    run = item.run
    asset = db.get(ContentAsset, run.asset_id) if run and run.asset_id else None
    if asset is not None and asset.youtube_video_id:
        raise ValueError("This video is already on YouTube. Change its time in the Calendar.")
    item.publish_at = at
    if asset is not None:
        asset.scheduled_for = at
    elif run is not None:  # the script is not written yet: the run still carries the old time
        ck = json.loads(run.checkpoint or "{}")
        if run.status == "running":
            raise ValueError("The script is being written right now. Try again in a minute.")
        ck["plan"]["publish_at"] = at.isoformat()
        run.checkpoint = json.dumps(ck)
    db.commit()
    if asset is not None and asset.approved_at and run.stage == PipelineStage.review and run.status == "blocked":
        retry_run(db, run)  # it was approved and only waited for a new time


# ------------------------------------------------------------------ for the page

def _state(item: PlanItem, run: PipelineRun | None, asset: ContentAsset | None, at: dt.datetime, now: dt.datetime) -> str:
    """planned | late | removed | published | scheduled | record | approve | make | making | failed | blocked"""
    if item.started_at is None:
        return "planned" if at > now else "late"
    if asset is not None and asset.youtube_video_id:
        return "published" if at <= now else "scheduled"
    if run is None:
        return "removed"
    if run.status == "failed":
        return "failed"
    if run.status in ("blocked", "awaiting_approval") and asset is not None and not asset.output_path:
        return "record" if asset.source_type == "facecam_recording" else "make"  # the format was switched
    if run.status == "awaiting_approval":
        return "approve"
    if run.status == "blocked":
        return "late" if asset is not None and asset.approved_at and at <= now else "blocked"
    return "making"


def item_to_dict(db: Session, item: PlanItem) -> dict:
    run, now = item.run, _now()
    asset = db.get(ContentAsset, run.asset_id) if run and run.asset_id else None
    at = as_utc((asset.scheduled_for if asset else None) or item.publish_at)  # the Calendar can move it too
    return {
        "id": item.id, "title": asset.title if asset else item.title, "points": json.loads(item.points), "theme": item.theme,
        "format": (director.info(asset).get("format") if asset else "") or item.format,
        "publish_at": at.isoformat(), "date": local_date(at).isoformat(), "state": _state(item, run, asset, at, now), "late": at <= now,
        "stage": run.stage.value if run else "", "run_id": run.id if run else None, "asset_id": asset.id if asset else None,
        "reason": (run.error or json.loads(run.checkpoint or "{}").get("hold", "")) if run else "",
        "output_path": asset.output_path if asset else "", "thumbnail_path": asset.thumbnail_path if asset else "",
    }


def next_free_slot(plan: ContentPlan) -> dt.datetime:
    """The first allowed day after today and after the last video, at the plan's first time."""
    settings = json.loads(plan.settings)
    day = max([local_date(as_utc(i.publish_at)) for i in plan.items] + [dt.date.today()]) + dt.timedelta(days=1)
    return slots({**settings, "start_date": day.isoformat(), "days": 7})[0][1]


def plan_to_dict(db: Session, plan: ContentPlan) -> dict:
    items = [item_to_dict(db, i) for i in plan.items]
    states = [i["state"] for i in items]
    return {
        "id": plan.id, "title": plan.title, "description": plan.description, "status": plan.status, "error": plan.error,
        "settings": json.loads(plan.settings), "items": sorted(items, key=lambda i: i["publish_at"]),
        "next_free": next_free_slot(plan).isoformat(),
        "counts": {
            "all": len(items), "published": states.count("published"), "scheduled": states.count("scheduled"),
            "needs_you": sum(s in ("late", "record", "approve", "make", "failed", "blocked") for s in states) if plan.status != "draft" else 0,
        },
    }
