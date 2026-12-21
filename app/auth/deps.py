from __future__ import annotations

import os
import secrets

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.config import get_settings
from app.database import get_db
from app.models import User

_PUBLIC_PATHS = frozenset({"/health", "/channel/connect", "/channel/callback"})


def verify_sidecar_token(request: Request) -> None:
    """Require the per-launch Electron bearer token whenever configured via env."""
    expected = os.environ.get("CREATOR_STUDIO_SIDECAR_TOKEN", "")
    if not expected or request.url.path in _PUBLIC_PATHS:
        return
    auth_header = request.headers.get("Authorization", "")
    provided = auth_header.removeprefix("Bearer ").strip() if auth_header.startswith("Bearer ") else ""
    if not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing sidecar token.")


def get_or_create_desktop_user(db: Session) -> User:
    """Return the primary local desktop user, creating one on first launch."""
    user = db.execute(select(User).order_by(User.id.asc())).scalars().first()
    if user is None:
        user = User(
            google_id="desktop-local",
            email="local@creator.studio",
            name="Creator Studio",
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    return user


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user_id = request.session.get("user_id")
    if user_id:
        user = db.get(User, user_id)
        if user is not None:
            return user
    if get_settings().desktop_local_mode:
        return get_or_create_desktop_user(db)
    raise HTTPException(status_code=401, detail="not authenticated")
