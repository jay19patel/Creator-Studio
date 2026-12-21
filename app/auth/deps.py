from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.config import get_settings
from app.database import get_db
from app.models import User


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
