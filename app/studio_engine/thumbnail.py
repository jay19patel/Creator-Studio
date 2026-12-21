"""Thumbnail & YouTube SEO metadata generation for rendered Shorts and scripts."""

from __future__ import annotations

import json
import logging
import re
import subprocess
import textwrap
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from app.banner_generator import _load_font
from app.config import get_settings
from app.llm import complete
from app.models import ContentAsset, YouTubeChannel

logger = logging.getLogger(__name__)

_STOPWORDS = frozenset(
    {
        "about",
        "after",
        "also",
        "always",
        "build",
        "could",
        "every",
        "first",
        "from",
        "have",
        "here",
        "into",
        "just",
        "make",
        "more",
        "most",
        "ready",
        "right",
        "should",
        "simple",
        "some",
        "straight",
        "that",
        "their",
        "there",
        "these",
        "this",
        "welcome",
        "what",
        "when",
        "where",
        "which",
        "with",
        "your",
    }
)


def _asset_thumb_path(asset: ContentAsset) -> Path:
    if asset.output_path:
        out_mp4 = Path(asset.output_path)
        if out_mp4.parent.exists():
            return out_mp4.parent / "thumbnail.jpg"
    slug = re.sub(r"[^a-z0-9]+", "-", (asset.title or "short").lower()).strip("-")[:48] or "short"
    folder = get_settings().workspace_path / ("Shorts" if asset.kind == "short" else "Videos") / f"{asset.id:04d}-{slug}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "thumbnail.jpg"


def _render_branded_thumbnail(
    asset: ContentAsset,
    target: Path,
    *,
    channel_name: str = "NJ Tech Studio",
) -> None:
    is_short = asset.kind == "short"
    width, height = (1080, 1920) if is_short else (1280, 720)
    dark = (asset.style or "").strip().lower() in ("sci_fi", "trading_breakdown")
    bg = (15, 23, 42) if dark else (243, 245, 252)
    fg = (248, 250, 252) if dark else (17, 24, 39)
    muted = (148, 163, 184) if dark else (90, 100, 118)
    accent = (59, 130, 246) if dark else (37, 99, 235)

    img = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(img)

    # Top accent bar + format pill
    draw.rectangle((0, 0, width, 18), fill=accent)
    pill_text = "YOUTUBE SHORT" if is_short else "YOUTUBE VIDEO"
    pill_font = _load_font(28 if is_short else 22)
    draw.rounded_rectangle((72, 96, 360 if is_short else 300, 148), radius=24, fill=accent)
    draw.text((216 if is_short else 186, 122), pill_text, font=pill_font, fill=(255, 255, 255), anchor="mm")

    # Main bold title
    title = (asset.title or "Creator Studio").strip()
    title_font = _load_font(84 if is_short else 68)
    wrapped = textwrap.wrap(title, width=16 if is_short else 24)[:4]
    line_h = 104 if is_short else 84
    start_y = (height - len(wrapped) * line_h) // 2
    for idx, line in enumerate(wrapped):
        draw.text((width // 2, start_y + idx * line_h), line, font=title_font, fill=fg, anchor="mm")

    # Footer channel branding
    footer_font = _load_font(34 if is_short else 26)
    draw.text((width // 2, height - 110), channel_name or "NJ Tech Studio", font=footer_font, fill=muted, anchor="mm")
    img.save(target, format="JPEG", quality=92)


def generate_asset_thumbnail(
    asset: ContentAsset,
    *,
    channel_name: str = "NJ Tech Studio",
    prefer_video_frame: bool = True,
) -> str:
    """Create or refresh `thumbnail.jpg` from the rendered video frame or branded Pillow card."""
    target = _asset_thumb_path(asset)
    ffmpeg_bin = get_settings().effective_ffmpeg_path
    video_path = Path(asset.output_path) if asset.output_path else None

    if prefer_video_frame and ffmpeg_bin and video_path and video_path.exists() and video_path.stat().st_size > 0:
        tmp_jpg = target.with_suffix(".tmp.jpg")
        res = subprocess.run(
            [
                ffmpeg_bin,
                "-v",
                "error",
                "-y",
                "-ss",
                "2.0",
                "-i",
                str(video_path),
                "-vframes",
                "1",
                "-q:v",
                "2",
                str(tmp_jpg),
            ],
            capture_output=True,
            timeout=30,
        )
        if res.returncode == 0 and tmp_jpg.exists() and tmp_jpg.stat().st_size > 0:
            tmp_jpg.replace(target)
            return str(target)
        tmp_jpg.unlink(missing_ok=True)

    _render_branded_thumbnail(asset, target, channel_name=channel_name)
    return str(target)


def _heuristic_metadata(asset: ContentAsset, channel: YouTubeChannel | None) -> dict[str, str]:
    title = (asset.title or "Creator Studio Short").strip()[:100]
    script_lines = [ln.strip() for ln in (asset.script_text or "").splitlines() if ln.strip()]
    summary = " ".join(script_lines[:3])[:320] if script_lines else title
    handle = (channel.handle or "@njtechstudio").strip() if channel else "@njtechstudio"

    raw_words = re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", f"{title} {asset.script_text or ''}".lower())
    tags: list[str] = []
    if asset.kind == "short":
        tags.append("shorts")
    for word in raw_words:
        if word in _STOPWORDS or word in tags:
            continue
        tags.append(word)
        if len(tags) >= 10:
            break
    if channel and channel.keywords:
        for kw in re.split(r"[,\s]+", channel.keywords):
            clean = kw.strip().strip('"').lower()
            if clean and clean not in tags and len(tags) < 14:
                tags.append(clean)

    hashtags = " ".join(f"#{t}" for t in tags[:5])
    description = (
        f"{summary}\n\n"
        f"Subscribe to {handle} for more practical videos.\n\n"
        f"{hashtags}"
    ).strip()
    return {
        "title": title,
        "description": description[:4800],
        "tags": ", ".join(tags)[:450],
    }


def generate_youtube_metadata(asset: ContentAsset, channel: YouTubeChannel | None = None) -> dict[str, str]:
    """Generate YouTube SEO title, description, and comma-separated tags for an asset."""
    fallback = _heuristic_metadata(asset, channel)
    if not get_settings().llm_model:
        return fallback

    prompt = (
        "Generate YouTube SEO metadata for this video.\n"
        "Return ONLY valid JSON: "
        '{"title": "catchy <=90 char title", "description": "2-4 line YouTube description with #hashtags", "tags": ["tag1", "tag2", ...]}.\n'
        f"Format: {'YouTube Short (9:16)' if asset.kind == 'short' else 'YouTube Video (16:9)'}\n"
        f"Channel: {channel.channel_title if channel else 'NJ Tech Studio'}\n"
        f"Current title: {asset.title}\n"
        f"Script:\n{(asset.script_text or '')[:1500]}"
    )
    try:
        raw = complete(prompt, max_tokens=450, timeout=30)
        start = raw.find("{")
        end = raw.rfind("}")
        if start == -1 or end <= start:
            return fallback
        data: dict[str, Any] = json.loads(raw[start : end + 1])
        title = str(data.get("title") or fallback["title"]).strip()[:100]
        description = str(data.get("description") or fallback["description"]).strip()[:4800]
        raw_tags = data.get("tags")
        if isinstance(raw_tags, list):
            tags_str = ", ".join(str(t).strip().lstrip("#") for t in raw_tags if str(t).strip())[:450]
        else:
            tags_str = str(raw_tags or fallback["tags"]).strip()[:450]
        return {
            "title": title or fallback["title"],
            "description": description or fallback["description"],
            "tags": tags_str or fallback["tags"],
        }
    except Exception:
        logger.warning("llm_youtube_metadata_failed_using_heuristic", exc_info=True)
        return fallback
