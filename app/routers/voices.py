"""Settings -> Voices: the voice list, one-line previews, and how a script's lines will be voiced."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from app.auth.deps import get_current_user
from app.config import get_settings
from app.models import User
from app.studio_engine import voices

router = APIRouter(prefix="/api/voices", tags=["voices"])

MAX_SAMPLE_BYTES = 30 * 1024 * 1024  # a few minutes of browser audio is far below this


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
        "can_clone": True,  # locally with Chatterbox (installed on first use), or on ElevenLabs
    }


@router.post("/mine")
def add_my_voice(name: str = Form(...), sample: UploadFile = File(...), user: User = Depends(get_current_user)):
    """Make a voice from the user's own recording (Settings -> Voices -> My voice)."""
    name = name.strip()[:60]
    if not name:
        raise HTTPException(status_code=400, detail="Give your voice a name.")
    audio = sample.file.read(MAX_SAMPLE_BYTES + 1)
    if not audio:
        raise HTTPException(status_code=400, detail="The recording is empty.")
    if len(audio) > MAX_SAMPLE_BYTES:
        raise HTTPException(status_code=413, detail="The recording is too long. Two minutes is enough.")
    try:
        voice = voices.add_my_voice(name, audio)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not make your voice: {str(exc)[:300]}") from exc
    return {"voice": voice}


@router.delete("/mine/{voice_id}")
def delete_my_voice(voice_id: str, user: User = Depends(get_current_user)):
    if not any(v.get("id") == voice_id for v in get_settings().my_voices):
        raise HTTPException(status_code=404, detail="No such voice.")
    voices.delete_my_voice(voice_id)
    return {"ok": True}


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
