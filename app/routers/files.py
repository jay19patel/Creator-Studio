from __future__ import annotations

from fastapi import APIRouter, Depends

from app.auth.deps import get_current_user
from app.media_store import list_workspace
from app.models import User

router = APIRouter(prefix="/api/files", tags=["files"])


@router.get("")
def workspace_files(user: User = Depends(get_current_user)):
    return list_workspace()
