"""Local AI (Ollama): detect it, list installed models, test the chosen model."""

from __future__ import annotations

import os
import shutil

import httpx
from fastapi import APIRouter, Depends

from app.auth.deps import get_current_user
from app.config import get_settings
from app.llm import complete
from app.models import User

router = APIRouter(prefix="/api/llm", tags=["llm"])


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
        "active_model": s.llm_model,
    }


@router.post("/test")
def test_model(user: User = Depends(get_current_user)):
    try:
        reply = complete("Reply with the single word: ready", max_tokens=10, timeout=90)
        return {"ok": True, "reply": reply}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:300]}
