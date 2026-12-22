"""Settings -> Voices: the voice list, one-line previews, and how a script's lines will be voiced."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from app.auth.deps import get_current_user
from app.config import get_settings
from app.models import User
from app.studio_engine import voices

router = APIRouter(prefix="/api/voices", tags=["voices"])


class PreviewPayload(BaseModel):
    voice: str
    sample: str = "en"


class PlanPayload(BaseModel):
    text: str


@router.get("")
def list_voices(user: User = Depends(get_current_user)):
    s = get_settings()
    return {
        "voices": voices.catalogue(),
        "samples": voices.SAMPLES,
        "languages": voices.LANGUAGES,
        "selected": {"en": s.voice_en, "hi": s.voice_hi, "gu": s.voice_gu, "mode": s.voice_mode},
    }


@router.post("/preview")
def preview_voice(payload: PreviewPayload, user: User = Depends(get_current_user)):
    """Speak one sample line in a voice and return it as MP3."""
    if payload.sample not in voices.SAMPLES:
        raise HTTPException(status_code=400, detail="Unknown sample line.")
    if not voices.is_known_voice(payload.voice):
        raise HTTPException(status_code=400, detail="Unknown voice.")
    try:
        path = voices.preview(payload.voice, payload.sample)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not play this voice: {str(exc)[:200]}") from exc
    return FileResponse(path, media_type="audio/mpeg")


@router.post("/plan")
def plan(payload: PlanPayload, user: User = Depends(get_current_user)):
    return voices.voice_plan(payload.text[:20000])
