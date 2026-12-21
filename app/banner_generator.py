"""Headless 2560x1440 YouTube channel banner generator powered by Pillow.

Used by the scheduled background job (`task_refresh_channel_banner`) to keep
a channel's banner visually fresh while preserving consistent brand identity
and keeping all text strictly inside YouTube's 1546x423 mobile/desktop safe zone.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from app.config import get_settings

logger = logging.getLogger(__name__)

BANNER_WIDTH = 2560
BANNER_HEIGHT = 1440
SAFE_WIDTH = 1546
SAFE_HEIGHT = 423

ALLOWED_BANNER_ROTATION_DAYS: tuple[int, ...] = (0, 7, 15, 30, 60, 90)

BANNER_THEMES: dict[str, dict[str, Any]] = {
    "tech_blue": {
        "label": "Tech Blue",
        "bg1": (15, 23, 42),
        "bg2": (29, 78, 216),
        "bg3": (14, 165, 233),
        "accent": (245, 158, 11),
        "text": (255, 255, 255),
        "sub": (219, 234, 254),
    },
    "midnight_neon": {
        "label": "Midnight Neon",
        "bg1": (9, 13, 26),
        "bg2": (49, 46, 129),
        "bg3": (124, 58, 237),
        "accent": (34, 211, 238),
        "text": (255, 255, 255),
        "sub": (224, 231, 255),
    },
    "creator_red": {
        "label": "Creator Red",
        "bg1": (20, 20, 24),
        "bg2": (127, 29, 29),
        "bg3": (229, 50, 45),
        "accent": (251, 191, 36),
        "text": (255, 255, 255),
        "sub": (254, 226, 226),
    },
    "emerald_dev": {
        "label": "Emerald Dev",
        "bg1": (6, 32, 26),
        "bg2": (6, 95, 70),
        "bg3": (20, 184, 166),
        "accent": (163, 230, 53),
        "text": (255, 255, 255),
        "sub": (209, 250, 229),
    },
    "sunset_bold": {
        "label": "Sunset Bold",
        "bg1": (30, 27, 75),
        "bg2": (157, 23, 77),
        "bg3": (249, 115, 22),
        "accent": (253, 224, 71),
        "text": (255, 255, 255),
        "sub": (255, 237, 213),
    },
}

THEME_ORDER: list[str] = list(BANNER_THEMES.keys())

_FONT_CANDIDATES: tuple[str, ...] = (
    "/System/Library/Fonts/SFNS.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)


def pick_next_theme(current_index: int, forced_theme: str = "") -> tuple[str, int]:
    """Select the next rotated banner theme key and its index."""
    if forced_theme and forced_theme in BANNER_THEMES:
        idx = THEME_ORDER.index(forced_theme)
        return forced_theme, idx
    next_idx = (int(current_index or 0) + 1) % len(THEME_ORDER)
    return THEME_ORDER[next_idx], next_idx


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in _FONT_CANDIDATES:
        path = Path(candidate)
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _lerp_color(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def _build_diagonal_gradient(theme: dict[str, Any]) -> Image.Image:
    # Build at small resolution and upscale with BICUBIC for instant, silky-smooth output.
    sw, sh = 160, 90
    small = Image.new("RGB", (sw, sh))
    pixels = small.load()
    c1, c2, c3 = theme["bg1"], theme["bg2"], theme["bg3"]
    denom = float((sw - 1) + (sh - 1))
    for y in range(sh):
        for x in range(sw):
            t = (x + y) / denom
            if t < 0.55:
                pixels[x, y] = _lerp_color(c1, c2, t / 0.55)
            else:
                pixels[x, y] = _lerp_color(c2, c3, (t - 0.55) / 0.45)
    return small.resize((BANNER_WIDTH, BANNER_HEIGHT), Image.Resampling.BICUBIC).convert("RGBA")


def _slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", (value or "channel").lower()).strip("-")
    return cleaned[:40] or "channel"


def _fit_title_font(draw: ImageDraw.ImageDraw, text: str, max_width: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    size = 112
    while size >= 56:
        font = _load_font(size)
        bbox = draw.textbbox((0, 0), text, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            return font
        size -= 6
    return _load_font(56)


def render_channel_banner_png(
    *,
    title: str,
    tagline: str,
    handle: str = "",
    theme_key: str = "tech_blue",
    output_path: Path | None = None,
) -> Path:
    """Render a crisp 2560x1440 YouTube banner PNG and return its file path."""
    theme = BANNER_THEMES.get(theme_key, BANNER_THEMES["tech_blue"])
    img = _build_diagonal_gradient(theme)
    overlay = Image.new("RGBA", (BANNER_WIDTH, BANNER_HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # Decorative soft translucent circles near edges (outside mobile center focus)
    accent = theme["accent"]
    draw.ellipse((120, -40, 820, 660), fill=(*theme["bg3"], 70))
    draw.ellipse((BANNER_WIDTH - 780, BANNER_HEIGHT - 640, BANNER_WIDTH - 80, BANNER_HEIGHT + 60), fill=(*accent, 58))
    draw.ellipse((60, 520, 520, 980), outline=(255, 255, 255, 36), width=6)
    draw.ellipse((BANNER_WIDTH - 540, 420, BANNER_WIDTH - 10, 950), outline=(255, 255, 255, 36), width=6)

    # Subtle dot pattern outside the safe area
    safe_x = (BANNER_WIDTH - SAFE_WIDTH) // 2
    safe_y = (BANNER_HEIGHT - SAFE_HEIGHT) // 2
    for gx in range(120, BANNER_WIDTH - 80, 84):
        for gy in range(120, BANNER_HEIGHT - 80, 84):
            if safe_x - 40 <= gx <= safe_x + SAFE_WIDTH + 40 and safe_y - 40 <= gy <= safe_y + SAFE_HEIGHT + 40:
                continue
            draw.ellipse((gx - 3, gy - 3, gx + 3, gy + 3), fill=(255, 255, 255, 24))

    # Translucent dark glass panel strictly inside YouTube's 1546x423 safe box
    card_box = (safe_x + 28, safe_y + 24, safe_x + SAFE_WIDTH - 28, safe_y + SAFE_HEIGHT - 24)
    draw.rounded_rectangle(card_box, radius=36, fill=(9, 13, 26, 92), outline=(255, 255, 255, 58), width=3)

    # Centered title, accent rule, tagline, and @handle
    display_title = (title or "CREATOR STUDIO").strip().upper()[:42]
    title_font = _fit_title_font(draw, display_title, SAFE_WIDTH - 180)
    cx = BANNER_WIDTH // 2
    cy = BANNER_HEIGHT // 2

    # Soft shadow behind title for crisp legibility
    draw.text((cx, cy - 64), display_title, font=title_font, fill=(0, 0, 0, 120), anchor="mm")
    draw.text((cx, cy - 68), display_title, font=title_font, fill=(*theme["text"], 255), anchor="mm")

    # Accent divider bar
    draw.rounded_rectangle((cx - 95, cy + 8, cx + 95, cy + 17), radius=5, fill=(*accent, 255))

    # Tagline
    display_tagline = (tagline or "Tutorials • AI Tools • Coding Shorts").strip()[:64]
    tag_font = _load_font(42)
    draw.text((cx, cy + 72), display_tagline, font=tag_font, fill=(*theme["sub"], 255), anchor="mm")

    # Optional handle
    clean_handle = (handle or "").strip()
    if clean_handle:
        handle_text = clean_handle if clean_handle.startswith("@") else f"@{clean_handle}"
        handle_font = _load_font(32)
        draw.text((cx, cy + 132), handle_text, font=handle_font, fill=(*accent, 255), anchor="mm")

    composed = Image.alpha_composite(img, overlay).convert("RGB")

    if output_path is None:
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
        banners_dir = get_settings().workspace_path / "Banners"
        banners_dir.mkdir(parents=True, exist_ok=True)
        output_path = banners_dir / f"{_slugify(title)}-{theme_key}-{stamp}.png"
    else:
        output_path.parent.mkdir(parents=True, exist_ok=True)

    composed.save(output_path, format="PNG", optimize=True)
    logger.info("banner_png_rendered", extra={"path": str(output_path), "theme": theme_key})
    return output_path
