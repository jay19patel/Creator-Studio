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
  - Watch time, traffic sources and subscribers won or lost per day come from
    the separate YouTube Analytics API (see fetch_analytics). The user has to
    enable that API in the same Google Cloud project.
  - commentThreads().list -> top-level comments: author, text, like count,
    published time. Comments disabled/restricted on a video isn't an error,
    just an empty result (see fetch_top_comments).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import random
import re
import time
from pathlib import Path

from google.auth.transport.requests import Request as GoogleAuthRequest
from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload
from sqlalchemy.orm import Session

from app.auth.crypto import decrypt, encrypt
from app.config import get_settings
from app.models import YouTubeChannel

CHANNEL_SCOPES = [
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]


class YouTubePermissionError(Exception):
    """The stored Google sign-in has expired or lacks the permission: the user has to reconnect."""


SHORT_MAX_SECONDS = 180  # YouTube allows Shorts up to 3 minutes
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


def normalize_video_item(item: dict) -> dict:
    """Normalize a YouTube videos().list item for Trending & Search views."""
    video_id = str(item.get("id") or "")
    snippet = item.get("snippet", {})
    stats = item.get("statistics", {})
    content = item.get("contentDetails", {})
    thumbs = snippet.get("thumbnails", {})
    thumb_url = ""
    for size in ("medium", "high", "default"):
        entry = thumbs.get(size)
        if isinstance(entry, dict) and entry.get("url"):
            thumb_url = str(entry["url"])
            break
    duration_seconds = parse_duration(content.get("duration", ""))
    return {
        "video_id": video_id,
        "title": snippet.get("title", ""),
        "description": (snippet.get("description") or "")[:400],
        "channel_title": snippet.get("channelTitle", ""),
        "thumbnail_url": thumb_url,
        "published_at": snippet.get("publishedAt", ""),
        "duration_seconds": duration_seconds,
        "is_short": 0 < duration_seconds <= SHORT_MAX_SECONDS,
        "view_count": int(stats.get("viewCount", 0) or 0),
        "like_count": int(stats.get("likeCount", 0) or 0),
        "comment_count": int(stats.get("commentCount", 0) or 0),
        "tags": list(snippet.get("tags") or [])[:8],
        "watch_url": f"https://www.youtube.com/watch?v={video_id}" if video_id else "",
    }


def normalize_banner_url(url: str) -> str:
    """Ensure a YouTube brandingSettings banner URL uses HTTPS and renders cleanly."""
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith("//"):
        cleaned = f"https:{cleaned}"
    elif cleaned.startswith("http://"):
        cleaned = "https://" + cleaned[len("http://"):]
    # YouTube returns yt3/lh3 bannerExternalUrl without a size suffix; adding w2120 serves a crisp banner.
    if ("googleusercontent.com/" in cleaned or "yt3.ggpht.com/" in cleaned) and "=w" not in cleaned and "=s" not in cleaned:
        cleaned = f"{cleaned}=w2120-fcrop64=1,00005a57ffffa5a8-k-c0xffffffff-no-nd-rj"
    return cleaned


def apply_channel_profile_info(
    channel: YouTubeChannel,
    info: dict,
    sections: list[dict] | None = None,
) -> None:
    """Copy YouTube channels().list + channelSections().list fields onto a YouTubeChannel row."""
    snippet = info.get("snippet", {})
    branding_channel = info.get("brandingSettings", {}).get("channel", {})
    branding_image = info.get("brandingSettings", {}).get("image", {})
    stats = info.get("statistics", {})

    if info.get("id"):
        channel.channel_id = str(info["id"])
    channel.channel_title = snippet.get("title") or branding_channel.get("title") or channel.channel_title
    channel.thumbnail_url = extract_channel_thumbnail(info) or channel.thumbnail_url
    channel.handle = snippet.get("customUrl") or channel.handle
    channel.description = branding_channel.get("description", snippet.get("description", channel.description))
    channel.keywords = branding_channel.get("keywords", channel.keywords)
    raw_banner = branding_image.get("bannerExternalUrl") or branding_image.get("bannerImageUrl") or ""
    if raw_banner:
        channel.banner_url = normalize_banner_url(raw_banner)
    channel.default_language = branding_channel.get("defaultLanguage", snippet.get("defaultLanguage", channel.default_language))
    channel.country = branding_channel.get("country", snippet.get("country", channel.country))
    channel.subscriber_count = int(stats.get("subscriberCount", channel.subscriber_count) or 0)
    channel.channel_view_count = int(stats.get("viewCount", channel.channel_view_count) or 0)
    channel.channel_video_count = int(stats.get("videoCount", channel.channel_video_count) or 0)
    if sections is not None:
        normalized_sections = [
            {
                "id": str(s.get("id") or ""),
                "type": str(s.get("snippet", {}).get("type") or ""),
                "title": str(s.get("snippet", {}).get("title") or ""),
                "position": int(s.get("snippet", {}).get("position") or 0),
                "playlists": list(s.get("contentDetails", {}).get("playlists") or []),
                "channels": list(s.get("contentDetails", {}).get("channels") or []),
            }
            for s in sections
        ]
        normalized_sections.sort(key=lambda r: r["position"])
        channel.sections_json = json.dumps(normalized_sections)
    channel.profile_synced_at = dt.datetime.now(dt.timezone.utc)


def _is_insufficient_scope(exc: HttpError) -> bool:
    if exc.resp.status != 403:
        return False
    body = (exc.content or b"").decode("utf-8", errors="ignore").lower()
    return any(
        marker in body
        for marker in (
            "insufficientpermissions",
            "insufficient authentication scopes",
            "access_token_scope_insufficient",
            "request had insufficient authentication",
        )
    )


def _extract_http_error_message(exc: HttpError) -> str:
    raw = (exc.content or b"").decode("utf-8", errors="ignore")
    try:
        data = json.loads(raw)
        err = data.get("error", {})
        if isinstance(err, dict):
            msg = str(err.get("message") or "").strip()
            if msg:
                return msg
    except ValueError:
        pass
    return str(exc)


def _credentials_for(channel: YouTubeChannel) -> Credentials:
    s = get_settings()
    return Credentials(
        token=decrypt(channel.access_token_enc),
        refresh_token=decrypt(channel.refresh_token_enc),
        token_uri="https://oauth2.googleapis.com/token",
        client_id=s.google_client_id,
        client_secret=s.google_client_secret,
        scopes=CHANNEL_SCOPES,
        expiry=channel.token_expiry.replace(tzinfo=None) if channel.token_expiry else None,  # google-auth wants naive UTC
    )


logger = logging.getLogger(__name__)
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def _signed_out(exc: RefreshError) -> Exception:
    """Google ended the sign-in (invalid_grant): only the user can fix that. A network problem stays what it is."""
    if "invalid_grant" not in str(exc):
        return exc
    return YouTubePermissionError("Your YouTube sign-in has expired. Press Reconnect YouTube and sign in again.")


def _execute_with_retry(request, *, attempts: int = 3):
    """Execute a googleapiclient request with exponential backoff on transient HTTP errors."""
    last_exc: Exception | None = None
    for idx in range(attempts):
        try:
            return request.execute()
        except RefreshError as exc:
            raise _signed_out(exc) from exc
        except HttpError as exc:
            status = getattr(exc.resp, "status", None)
            if status not in _RETRYABLE_STATUS_CODES or idx + 1 >= attempts:
                raise
            last_exc = exc
            delay = min(8.0, (0.6 * (2 ** idx)) + random.uniform(0.0, 0.3))
            logger.warning("youtube_api_retry", extra={"status": status, "attempt": idx + 1, "delay_s": round(delay, 2)})
            time.sleep(delay)
    raise last_exc or RuntimeError("YouTube API request failed after retries.")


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
            try:
                creds.refresh(GoogleAuthRequest())
            except RefreshError as exc:
                error = _signed_out(exc)
                if isinstance(error, YouTubePermissionError):
                    channel.signin_expired = True
                    db.commit()
                raise error from exc
            channel.signin_expired = False
            channel.access_token_enc = encrypt(creds.token)
            channel.token_expiry = creds.expiry.replace(tzinfo=dt.timezone.utc) if creds.expiry else None
            db.commit()
        self._creds = creds
        self._client = build("youtube", "v3", credentials=creds, cache_discovery=False)

    def fetch_my_channel(self) -> dict:
        """Fetch the authenticated channel's snippet, brandingSettings, stats, and uploads id."""
        resp = _execute_with_retry(
            self._client.channels().list(part="snippet,brandingSettings,statistics,contentDetails", mine=True)
        )
        items = resp.get("items", [])
        return items[0] if items else {}

    def fetch_analytics(self, start: dt.date, end: dt.date) -> dict:
        """{"daily", "traffic", "top"}: rows of the YouTube Analytics API for this channel, as dicts keyed by column."""
        client = build("youtubeAnalytics", "v2", credentials=self._creds, cache_discovery=False)

        def rows(metrics: str, **kwargs) -> list[dict]:
            resp = _execute_with_retry(client.reports().query(
                ids="channel==MINE", startDate=start.isoformat(), endDate=end.isoformat(), metrics=metrics, **kwargs))
            names = [h["name"] for h in resp.get("columnHeaders", [])]
            return [dict(zip(names, row)) for row in resp.get("rows", [])]

        return {
            "daily": rows("views,estimatedMinutesWatched,averageViewDuration,subscribersGained,subscribersLost", dimensions="day", sort="day"),
            "traffic": rows("views,estimatedMinutesWatched", dimensions="insightTrafficSourceType", sort="-views"),
            "top": rows("views,estimatedMinutesWatched,averageViewDuration,subscribersGained", dimensions="video", sort="-views", maxResults=10),
        }

    def resolve_channel(self, ref: str) -> dict:
        """Look up any public channel from a `UC...` id, `@handle`, or a youtube.com URL containing one.
        Returns `{"id", "title"}`, or `{}` when nothing matches."""
        ref = (ref or "").strip()
        match = re.search(r"(UC[\w-]{22})", ref) or re.search(r"(@[\w.\-]+)", ref)
        token = match.group(1) if match else ref
        kwargs = {"id": token} if token.startswith("UC") else {"forHandle": token if token.startswith("@") else f"@{token}"}
        resp = _execute_with_retry(self._client.channels().list(part="snippet", **kwargs))
        items = resp.get("items", [])
        return {"id": items[0]["id"], "title": items[0]["snippet"].get("title", "")} if items else {}

    def fetch_recent_channel_videos(self, channel_id: str, max_videos: int = 30) -> list[dict]:
        """Normalized recent uploads of any public channel. Reads its uploads playlist ("UU" + id[2:]),
        ~2 quota units, instead of search().list at 100."""
        ids = self.fetch_uploaded_video_ids("UU" + channel_id[2:], max_videos=max_videos)
        return [normalize_video_item(item) for item in self.fetch_video_stats(ids)] if ids else []

    def fetch_channel_sections(self) -> list[dict]:
        """Fetch homepage shelf sections configured on the authenticated channel."""
        try:
            resp = _execute_with_retry(
                self._client.channelSections().list(part="snippet,contentDetails", mine=True)
            )
            return list(resp.get("items", []))
        except HttpError as exc:
            if exc.resp.status in (403, 404):
                return []
            raise

    def fetch_trending_videos(
        self,
        region_code: str = "IN",
        max_results: int = 24,
        video_category_id: str = "",
    ) -> list[dict]:
        """Fetch most-popular trending videos for a region from YouTube Data API."""
        kwargs: dict = {
            "part": "snippet,statistics,contentDetails",
            "chart": "mostPopular",
            "maxResults": max(1, min(int(max_results), 50)),
        }
        if region_code and region_code.upper() != "GLOBAL":
            kwargs["regionCode"] = region_code.upper()
        if video_category_id:
            kwargs["videoCategoryId"] = video_category_id
        resp = _execute_with_retry(self._client.videos().list(**kwargs))
        return [normalize_video_item(item) for item in resp.get("items", [])]

    def search_videos(
        self,
        query: str,
        order: str = "viewCount",
        video_duration: str = "any",
        region_code: str = "IN",
        max_results: int = 24,
    ) -> list[dict]:
        """Search YouTube videos and enrich with statistics & duration."""
        search_kwargs: dict = {
            "part": "id",
            "q": query,
            "type": "video",
            "order": order if order in ("viewCount", "relevance", "date", "rating") else "viewCount",
            "maxResults": max(1, min(int(max_results), 50)),
        }
        if video_duration in ("short", "medium", "long"):
            search_kwargs["videoDuration"] = video_duration
        if region_code and region_code.upper() != "GLOBAL":
            search_kwargs["regionCode"] = region_code.upper()
        search_resp = _execute_with_retry(self._client.search().list(**search_kwargs))
        video_ids = [
            item["id"]["videoId"]
            for item in search_resp.get("items", [])
            if item.get("id", {}).get("videoId")
        ]
        if not video_ids:
            return []
        return [normalize_video_item(item) for item in self.fetch_video_stats(video_ids)]

    def upload_channel_banner(self, file_path: Path, mime_type: str) -> str:
        """Upload a channel banner image and return the YouTube-hosted banner URL."""
        media = MediaFileUpload(str(file_path), mimetype=mime_type, resumable=False)
        try:
            resp = self._client.channelBanners().insert(body={}, media_body=media).execute()
        except HttpError as exc:
            if _is_insufficient_scope(exc):
                raise YouTubePermissionError(
                    "Missing YouTube edit permission. Reconnect your channel once to grant edit access."
                ) from exc
            raise RuntimeError(_extract_http_error_message(exc)) from exc
        url = str(resp.get("url") or "")
        if not url:
            raise RuntimeError("YouTube did not return a banner URL after upload.")
        return url

    def upload_video(
        self,
        file_path: Path,
        *,
        title: str,
        description: str = "",
        tags: list[str] | None = None,
        privacy_status: str = "private",
        publish_at: dt.datetime | None = None,
        thumbnail_path: Path | None = None,
    ) -> str:
        """Upload a video to YouTube via videos().insert, optionally scheduled via publishAt."""
        privacy = privacy_status if privacy_status in ("private", "unlisted", "public") else "private"
        clean_tags = [t.strip() for t in (tags or []) if t.strip()][:20]
        status_body: dict = {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        }
        if publish_at is not None:
            # YouTube requires privacyStatus='private' when scheduling publishAt.
            utc_dt = publish_at.astimezone(dt.timezone.utc)
            status_body["privacyStatus"] = "private"
            status_body["publishAt"] = utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

        body: dict = {
            "snippet": {
                "title": (title or "Creator Studio Video").strip()[:100],
                "description": (description or "").strip()[:5000],
                "categoryId": get_settings().youtube_category_id,
            },
            "status": status_body,
        }
        if clean_tags:
            body["snippet"]["tags"] = clean_tags

        media = MediaFileUpload(str(file_path), mimetype="video/mp4", resumable=True, chunksize=4 * 1024 * 1024)
        try:
            request = self._client.videos().insert(part="snippet,status", body=body, media_body=media)
            resp = None
            while resp is None:
                _status, resp = request.next_chunk(num_retries=5)
        except HttpError as exc:
            if _is_insufficient_scope(exc):
                raise YouTubePermissionError(
                    "Missing YouTube upload permission. Reconnect your channel once in Settings."
                ) from exc
            raise RuntimeError(_extract_http_error_message(exc)) from exc

        video_id = str((resp or {}).get("id") or "")
        if not video_id:
            raise RuntimeError("YouTube did not return a video ID after upload.")

        if thumbnail_path and thumbnail_path.exists() and thumbnail_path.stat().st_size > 0:
            try:
                thumb_media = MediaFileUpload(str(thumbnail_path), mimetype="image/jpeg", resumable=False)
                self._client.thumbnails().set(videoId=video_id, media_body=thumb_media).execute()
            except Exception:
                # Phone verification missing, timeout...: the video is already live, so losing its ID here would
                # make the next try upload it twice.
                logger.warning("youtube_thumbnail_attach_failed", extra={"video_id": video_id}, exc_info=True)
        return video_id

    def schedule_existing_video(self, video_id: str, publish_at: dt.datetime | None) -> None:
        """Schedule an already-uploaded private YouTube video using videos().update(publishAt).
        `None` cancels the schedule: the video stays on the channel as private."""
        status: dict = {"privacyStatus": "private", "selfDeclaredMadeForKids": False}
        if publish_at is not None:
            status["publishAt"] = publish_at.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            self._client.videos().update(
                part="status",
                body={
                    "id": video_id,
                    "status": status,
                },
            ).execute()
        except HttpError as exc:
            if _is_insufficient_scope(exc):
                raise YouTubePermissionError(
                    "Missing YouTube edit permission. Reconnect your channel once in Settings."
                ) from exc
            raise RuntimeError(_extract_http_error_message(exc)) from exc

    def update_channel_branding(
        self,
        *,
        description: str | None = None,
        keywords: str | None = None,
        title: str | None = None,
        default_language: str | None = None,
        country: str | None = None,
        banner_url: str | None = None,
    ) -> dict:
        """Update channel brandingSettings on YouTube while preserving untouched fields."""
        current = self.fetch_my_channel()
        if not current:
            raise RuntimeError("YouTube returned no channel for these credentials.")
        branding = dict(current.get("brandingSettings") or {})
        ch_settings = dict(branding.get("channel") or {})
        img_settings = dict(branding.get("image") or {})

        current_title = str(current.get("snippet", {}).get("title") or ch_settings.get("title") or "")
        if description is not None:
            ch_settings["description"] = description
        if keywords is not None:
            ch_settings["keywords"] = keywords
        # Only include title if the user actually changed it; YouTube restricts unchanged/protected renames.
        if title is not None and title.strip() and title.strip() != current_title.strip():
            ch_settings["title"] = title.strip()
        if default_language is not None:
            ch_settings["defaultLanguage"] = default_language
        if country is not None:
            ch_settings["country"] = country.upper() if country else ""
        if banner_url is not None:
            img_settings["bannerExternalUrl"] = banner_url

        branding["channel"] = ch_settings
        if img_settings:
            branding["image"] = img_settings

        try:
            resp = (
                self._client.channels()
                .update(part="brandingSettings", body={"id": current["id"], "brandingSettings": branding})
                .execute()
            )
            return resp
        except HttpError as exc:
            if _is_insufficient_scope(exc):
                raise YouTubePermissionError(
                    "Missing YouTube edit permission. Reconnect your channel once to grant edit access."
                ) from exc
            raise RuntimeError(_extract_http_error_message(exc)) from exc

    def fetch_uploaded_video_ids(self, uploads_playlist_id: str, max_videos: int = 200) -> list[str]:
        ids: list[str] = []
        page_token = None
        while len(ids) < max_videos:
            resp = _execute_with_retry(
                self._client.playlistItems().list(
                    part="contentDetails",
                    playlistId=uploads_playlist_id,
                    maxResults=50,
                    pageToken=page_token,
                )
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
            resp = _execute_with_retry(
                self._client.videos().list(part="snippet,statistics,contentDetails", id=",".join(batch))
            )
            out += resp.get("items", [])
        return out

    def fetch_top_comments(self, video_id: str, max_results: int = 20) -> list[dict]:
        """Top-level comments, most-relevant first. Returns [] (not an error)
        when a video has comments disabled or is region/age restricted — that
        is a normal state, not a failure worth surfacing as job-failed.
        """
        try:
            resp = _execute_with_retry(
                self._client.commentThreads().list(
                    part="snippet", videoId=video_id, order="relevance", maxResults=max_results, textFormat="plainText"
                )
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
