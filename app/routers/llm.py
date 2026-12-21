"""Local AI (Ollama): detect it, list installed models, download new ones, test the chosen model."""

from __future__ import annotations

import json
import os
import re
import shutil

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from app.auth.deps import get_current_user
from app.config import get_settings
from app.database import SessionLocal
from app.jobs import track_job
from app.llm import complete
from app.models import User
from app.worker import enqueue

router = APIRouter(prefix="/api/llm", tags=["llm"])

RECOMMENDED = [
    {"model": "qwen2.5:3b", "size": "1.9 GB", "note": "Fast and light. Best for 8 GB Macs."},
    {"model": "llama3.2:3b", "size": "2.0 GB", "note": "Balanced, good everyday writing."},
    {"model": "gemma2:2b", "size": "1.6 GB", "note": "Smallest. Lowest memory use."},
    {"model": "qwen2.5:7b", "size": "4.7 GB", "note": "Smarter scripts. Needs 16 GB RAM."},
]

# model -> {"percent": int, "status": str, "error": str}; only lives while the app runs.
_pulls: dict[str, dict] = {}


def _installed_app() -> bool:
    return bool(shutil.which("ollama")) or os.path.exists("/Applications/Ollama.app")


def _list_models(base: str) -> list[dict] | None:
    """Installed models, or None if Ollama isn't reachable."""
    try:
        r = httpx.get(f"{base}/api/tags", timeout=2)
        r.raise_for_status()
        return [
            {"name": m["name"], "size_gb": round(m.get("size", 0) / 1e9, 1)} for m in r.json().get("models", [])
        ]
    except Exception:
        return None


@router.get("/status")
def llm_status(user: User = Depends(get_current_user)):
    s = get_settings()
    models = _list_models(s.ollama_api_base)
    return {
        "base_url": s.ollama_api_base,
        "app_installed": _installed_app(),
        "running": models is not None,
        "models": models or [],
        "recommended": RECOMMENDED,
        "pulling": _pulls,
        "active_model": s.llm_model,
    }


class PullRequest(BaseModel):
    model: str


def _pull(model: str) -> None:
    base = get_settings().ollama_api_base
    progress = _pulls[model]
    db = SessionLocal()
    try:
        with track_job(db, task_name=f"download_model {model}", related_kind="llm") as job:
            try:
                with httpx.stream("POST", f"{base}/api/pull", json={"model": model, "stream": True}, timeout=None) as r:
                    r.raise_for_status()
                    for line in r.iter_lines():
                        if not line:
                            continue
                        event = json.loads(line)
                        if event.get("error"):
                            raise RuntimeError(event["error"])
                        progress["status"] = event.get("status", "")
                        if event.get("total"):
                            progress["percent"] = int(event.get("completed", 0) * 100 / event["total"])
                _pulls.pop(model, None)
            except Exception as exc:
                progress["error"] = str(exc)[:300] or "Download failed. Is Ollama running?"
                raise
    finally:
        db.close()


@router.post("/pull")
def pull_model(payload: PullRequest, user: User = Depends(get_current_user)):
    model = payload.model.strip()
    if not re.fullmatch(r"[\w.\-]+(/[\w.\-]+)*(:[\w.\-]+)?", model):
        raise HTTPException(status_code=400, detail="Invalid model name.")
    current = _pulls.get(model)
    if current and not current.get("error"):
        return {"ok": True}
    _pulls[model] = {"percent": 0, "status": "starting", "error": ""}
    enqueue(_pull, model)
    return {"ok": True}


@router.post("/test")
def test_model(user: User = Depends(get_current_user)):
    try:
        reply = complete("Reply with the single word: ready", max_tokens=10, timeout=90)
        return {"ok": True, "reply": reply}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:300]}
