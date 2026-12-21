"""Thin wrapper around the YouTube Data API v3, used to pull a connected
channel's own video list with view/like/comment stats.

What the API gives us, and the one thing it doesn't:
  - channels().list(mine=True)   -> id, title, description, stats (subs,
    total views, video count), the "uploads" playlist id
  - playlistItems().list         -> every uploaded video's id, in order
  - videos().list(part="snippet,statistics,contentDetails")
      snippet: title, description, publishedAt, thumbnails, tags, categoryId
      statistics: viewCount, likeCount, commentCount, favoriteCount
      contentDetails: duration (ISO 8601, e.g. "PT1M30S"), definition, caption
  - YouTube removed public dislike counts in Dec 2021 — the API has no
    dislikeCount field for anyone, including the video's own owner. If you
    need that number, the only place it still shows is the YouTube Studio UI,
    not any API.
  - Per-video traffic-source/retention/revenue data needs the separate
    YouTube Analytics API (youtubeAnalytics/v2, reports.query) — not pulled
    here yet; see the TODO in task_sync_youtube_channel if you want it. That
    API is also the only place a channel owner can still see dislikes.
  - commentThreads().list -> top-level comments: author, text, like count,
    published time. Comments disabled/restricted on a video isn't an error,
    just an empty result (see fetch_top_comments).
"""

from __future__ import annotations

import datetime as dt
import re

from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from sqlalchemy.orm import Session

from app.auth.crypto import decrypt, encrypt
from app.config import get_settings
from app.models import YouTubeChannel

CHANNEL_SCOPES = [
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]


YOUTUBE_STUDIO_BASE_URL = "https://studio.youtube.com/"


def extract_channel_thumbnail(channel_info: dict) -> str:
    """Return the best available avatar URL from a YouTube channels().list item."""
    thumbnails = channel_info.get("snippet", {}).get("thumbnails", {})
    if not isinstance(thumbnails, dict):
        return ""
    for size in ("medium", "high", "default"):
        entry = thumbnails.get(size)
        if isinstance(entry, dict) and entry.get("url"):
            return str(entry["url"])
    return ""


def build_youtube_studio_url(channel_id: str) -> str:
    """Build the official YouTube Studio URL for a linked channel."""
    cleaned_id = (channel_id or "").strip()
    if not cleaned_id or cleaned_id.startswith("pending-"):
        return YOUTUBE_STUDIO_BASE_URL
    return f"https://studio.youtube.com/channel/{cleaned_id}"


def _credentials_for(channel: YouTubeChannel) -> Credentials:
    s = get_settings()
    return Credentials(
        token=decrypt(channel.access_token_enc),
        refresh_token=decrypt(channel.refresh_token_enc),
        token_uri="https://oauth2.googleapis.com/token",
        client_id=s.google_client_id,
        client_secret=s.google_client_secret,
        scopes=CHANNEL_SCOPES,
    )


def parse_duration(iso_duration: str) -> int:
    """'PT1M30S' -> 90. Minimal ISO-8601 duration parser (hours/min/sec only,
    which is all videos().list ever returns)."""
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso_duration or "")
    if not m:
        return 0
    h, mi, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mi * 60 + s


class YouTubeService:
    def __init__(self, channel: YouTubeChannel, db: Session):
        self.channel = channel
        self.db = db
        creds = _credentials_for(channel)
        if not creds.valid:
            creds.refresh(GoogleAuthRequest())
            channel.access_token_enc = encrypt(creds.token)
            channel.token_expiry = creds.expiry.replace(tzinfo=dt.timezone.utc) if creds.expiry else None
            db.commit()
        self._client = build("youtube", "v3", credentials=creds, cache_discovery=False)

    def fetch_my_channel(self) -> dict:
        """channels().list(mine=True) for the authenticated channel's id,
        title, and its uploads-playlist id (needed to list videos)."""
        resp = (
            self._client.channels()
            .list(part="snippet,statistics,contentDetails", mine=True)
            .execute()
        )
        items = resp.get("items", [])
        return items[0] if items else {}

    def fetch_uploaded_video_ids(self, uploads_playlist_id: str, max_videos: int = 200) -> list[str]:
        ids: list[str] = []
        page_token = None
        while len(ids) < max_videos:
            resp = (
                self._client.playlistItems()
                .list(
                    part="contentDetails",
                    playlistId=uploads_playlist_id,
                    maxResults=50,
                    pageToken=page_token,
                )
                .execute()
            )
            ids += [item["contentDetails"]["videoId"] for item in resp.get("items", [])]
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return ids[:max_videos]

    def fetch_video_stats(self, video_ids: list[str]) -> list[dict]:
        """Batches of 50 — videos().list's max `id` count per call."""
        out: list[dict] = []
        for i in range(0, len(video_ids), 50):
            batch = video_ids[i : i + 50]
            resp = (
                self._client.videos()
                .list(part="snippet,statistics,contentDetails", id=",".join(batch))
                .execute()
            )
            out += resp.get("items", [])
        return out

    def fetch_top_comments(self, video_id: str, max_results: int = 20) -> list[dict]:
        """Top-level comments, most-relevant first. Returns [] (not an error)
        when a video has comments disabled or is region/age restricted — that
        is a normal state, not a failure worth surfacing as job-failed.
        """
        try:
            resp = (
                self._client.commentThreads()
                .list(part="snippet", videoId=video_id, order="relevance", maxResults=max_results, textFormat="plainText")
                .execute()
            )
        except HttpError as exc:
            if exc.resp.status in (403, 404):
                return []
            raise
        out = []
        for item in resp.get("items", []):
            top = item["snippet"]["topLevelComment"]["snippet"]
            out.append(
                {
                    "id": item["snippet"]["topLevelComment"]["id"],
                    "author": top.get("authorDisplayName", ""),
                    "text": top.get("textDisplay", ""),
                    "like_count": top.get("likeCount", 0),
                    "published_at": top.get("publishedAt", ""),
                }
            )
        return out
