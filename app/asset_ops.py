"""Delete and re-run actions on a ContentAsset, shared by the Library, My files and Scripts pages.

Deleting never reaches YouTube: a video that was already uploaded stays on the channel.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from app.media_store import WorkspaceDeleteError, delete_item_folder, is_inside, item_folder, raw_recording
from app.models import BackgroundJob, ContentAsset, PipelineRun


class AssetBusy(ValueError):
    """The asset is being worked on right now, so it can't be deleted or re-run."""


_LIVE_RUN = ("done", "failed")  # a run in any other status still needs its asset


def busy_reason(db: Session, asset: ContentAsset) -> str:
    job = (
        db.query(BackgroundJob)
        .filter(BackgroundJob.related_kind == "content_asset", BackgroundJob.related_id == asset.id,
                BackgroundJob.status.in_(("running", "paused")))
        .first()
    )
    if job is not None:
        return f"It is being made right now ({job.task_name.replace('_', ' ')}). Cancel it in Background jobs first."
    if asset.clip and asset.status == "processing":  # the job is on the first clip of the same video
        return "It is being made right now with the other videos. Cancel it in Background jobs first."
    run = db.query(PipelineRun).filter(PipelineRun.asset_id == asset.id, PipelineRun.status.notin_(_LIVE_RUN)).first()
    if run is not None:
        return f"Pipeline run #{run.id} is still using it. Delete or finish that run first."
    return ""


def rendering_reason(db: Session, asset: ContentAsset) -> str:
    """Why a new render may not start now. A second one would undo the first. Unlike busy_reason, a run that waits
    for the user does not count: they may make the video again while reviewing it."""
    run = db.query(PipelineRun).filter(PipelineRun.asset_id == asset.id, PipelineRun.status.in_(("ready", "running", "paused"))).first()
    if run is not None or asset.status in ("queued", "processing"):
        return "This video is already being made. Wait for it to finish, or cancel it in Background jobs."
    return ""


def delete_asset(db: Session, asset: ContentAsset, *, delete_files: bool = False) -> int:
    """Remove the asset from the library (and, if asked, its folders on disk). Returns bytes freed."""
    if reason := busy_reason(db, asset):
        raise AssetBusy(reason)
    freed = 0
    if delete_files:
        folders = {Path(p).parent for p in (asset.output_path, asset.thumbnail_path) if p}
        for folder in folders:
            try:
                freed += delete_item_folder(item_folder(folder))
            except (WorkspaceDeleteError, FileNotFoundError):
                continue  # already gone, or not one of our folders: leave it alone
    db.delete(asset)
    db.commit()
    return freed


def forget_files_in(db: Session, folder: Path) -> int:
    """After a folder was deleted: clear the paths of assets that pointed into it. Returns how many."""
    n = 0
    for asset in db.query(ContentAsset).filter((ContentAsset.output_path != "") | (ContentAsset.thumbnail_path != "")):
        hit = False
        if is_inside(asset.output_path, folder):
            asset.output_path, hit = "", True
        if is_inside(asset.thumbnail_path, folder):
            asset.thumbnail_path, hit = "", True
        if hit:
            if asset.status == "done":
                asset.status = "draft"  # its video is gone; the script can be rendered again
            n += 1
    db.commit()
    return n


def rerun_asset(db: Session, asset: ContentAsset) -> str:
    """Queue the right task again for this asset. Returns the task name."""
    from app import tasks
    from app.worker import enqueue

    if reason := busy_reason(db, asset):
        raise AssetBusy(reason)
    if asset.kind == "pdf":
        task, heavy = tasks.task_generate_pdf_report, False
    elif asset.source_type == "youtube_url_clip":
        task, heavy = tasks.task_cut_shorts_from_youtube, True
    elif asset.source_type == "youtube_url_regenerate":
        task, heavy = tasks.task_regenerate_video, True
    elif asset.source_type == "facecam_recording":
        if raw_recording(asset.id, asset.output_path) is None:
            raise AssetBusy("There is no recording to start from. Record it in Facecam first.")
        task, heavy = tasks.task_process_facecam_recording, True
    elif asset.source_type == "video_to_script" and not (asset.script_text or "").strip():
        task, heavy = tasks.task_extract_script_from_video, False
    elif (asset.script_text or "").strip() and asset.kind in ("short", "long"):
        task, heavy = tasks.task_render_script_video, True
    else:
        raise AssetBusy("This item has nothing to re-run. Add a script first.")
    asset.status, asset.error = "queued", ""
    db.commit()
    enqueue(task, asset.id, heavy=heavy)
    return task.__name__
