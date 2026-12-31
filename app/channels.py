"""Which YouTube channel a video belongs to.

A video, plan or pipeline run remembers its channel by YouTube's own id ("UC..."), so reconnecting an account keeps
working and a removed channel can never be swapped for another one.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import YouTubeChannel


def channel_for(db: Session, owner_id: int, ref: str = "") -> YouTubeChannel | None:
    """The channel `ref` names, or the first connected one when `ref` is empty. None when that channel is gone:
    publishing somewhere else instead would be worse than stopping."""
    query = select(YouTubeChannel).where(YouTubeChannel.owner_id == owner_id).order_by(YouTubeChannel.id.asc())
    if ref:
        query = query.where(YouTubeChannel.channel_id == ref)
    return db.execute(query).scalars().first()


def channel_ref(channel: YouTubeChannel | None) -> str:
    """What to store for `channel`. A channel still connecting has no real id yet."""
    return "" if channel is None or channel.channel_id.startswith("pending-") else channel.channel_id


def has_token(channel: YouTubeChannel | None) -> bool:
    return channel is not None and bool(channel.access_token_enc or channel.refresh_token_enc)
