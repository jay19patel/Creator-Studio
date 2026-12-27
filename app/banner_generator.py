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

_FONT_DIR = Path(__file__).resolve().parent / "studio_engine" / "explainer" / "fonts"
_GUJARATI_SYSTEM_FONT = Path("/System/Library/Fonts/Supplemental/Gujarati Sangam MN.ttc")

# id -> (label, file, variable-font weight name or None). Bundled under the SIL Open Font Licence.
BUILTIN_FONTS: dict[str, tuple[str, Path, str | None]] = {
    "inter-black": ("Inter Tight · Black", _FONT_DIR / "InterTight.ttf", "Black"),
    "inter-bold": ("Inter Tight · Bold", _FONT_DIR / "InterTight.ttf", "Bold"),
    "inter-medium": ("Inter Tight · Medium", _FONT_DIR / "InterTight.ttf", "Medium"),
    "serif": ("Instrument Serif", _FONT_DIR / "InstrumentSerif-Regular.ttf", None),
    "serif-italic": ("Instrument Serif · Italic", _FONT_DIR / "InstrumentSerif-Italic.ttf", None),
    "mono": ("JetBrains Mono · Bold", _FONT_DIR / "JetBrainsMono-Variable.ttf", "Bold"),
    "devanagari": ("Noto Sans Devanagari · Bold (Hindi)", _FONT_DIR / "NotoSansDevanagari.ttf", "Bold"),
    "anton": ("Anton · tall condensed", _FONT_DIR / "Anton-Regular.ttf", None),
    "kalam": ("Kalam · Bold handwritten", _FONT_DIR / "Kalam-Bold.ttf", None),
}
if _GUJARATI_SYSTEM_FONT.exists():
    BUILTIN_FONTS["gujarati"] = ("Gujarati Sangam (macOS)", _GUJARATI_SYSTEM_FONT, None)

_FONT_CANDIDATES: tuple[str, ...] = (
    "/System/Library/Fonts/SFNS.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_GUJARATI = re.compile(r"[\u0A80-\u0AFF]")


def load_font_file(path: str | Path, size: int, weight: str | None = None) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(path), size=size)
    if weight:
        try:
            font.set_variation_by_name(weight)
        except (OSError, ValueError):
            pass  # static font or unknown weight: use it as is
    return font


def font_for_text(text: str, choice: tuple[str | Path, str | None] | None, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """The chosen font, swapped for a Hindi / Gujarati one when the text is in that script and needs it."""
    if _GUJARATI.search(text or "") and "gujarati" in BUILTIN_FONTS:
        _label, path, weight = BUILTIN_FONTS["gujarati"]
        return load_font_file(path, size, weight)
    if _DEVANAGARI.search(text or "") and (choice is None or "Devanagari" not in str(choice[0])):
        _label, path, weight = BUILTIN_FONTS["devanagari"]
        return load_font_file(path, size, weight)
    if choice is None:
        return _load_font(size)
    try:
        return load_font_file(choice[0], size, choice[1])
    except OSError:
        return _load_font(size)  # unreadable upload: fall back instead of failing the render


def pick_next_theme(current_index: int, forced_theme: str = "") -> tuple[str, int]:
    """Select the next rotated banner theme key and its index."""
    if forced_theme and forced_theme in BANNER_THEMES:
        idx = THEME_ORDER.index(forced_theme)
        return forced_theme, idx
    next_idx = (int(current_index or 0) + 1) % len(THEME_ORDER)
    return THEME_ORDER[next_idx], next_idx


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Default UI font for banners, thumbnails and captions: bundled Inter Tight Bold, else a system font."""
    try:
        return load_font_file(BUILTIN_FONTS["inter-bold"][1], size, "Bold")
    except OSError:
        pass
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


def _fit_font(draw: ImageDraw.ImageDraw, text: str, max_width: int, choice, start: int, smallest: int):
    size = start
    while size >= smallest:
        font = font_for_text(text, choice, size)
        bbox = draw.textbbox((0, 0), text, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            return font
        size -= 6
    return font_for_text(text, choice, smallest)


def _cover(image: Image.Image, width: int, height: int) -> Image.Image:
    scale = max(width / image.width, height / image.height)
    resized = image.resize((max(width, round(image.width * scale)), max(height, round(image.height * scale))), Image.Resampling.LANCZOS)
    left, top = (resized.width - width) // 2, (resized.height - height) // 2
    return resized.crop((left, top, left + width, top + height))


def render_channel_banner_png(
    *,
    title: str,
    tagline: str,
    handle: str = "",
    theme_key: str = "tech_blue",
    output_path: Path | None = None,
    background_path: str | Path | None = None,
    logo_path: str | Path | None = None,
    title_font: tuple[str | Path, str | None] | None = None,
    tagline_font: tuple[str | Path, str | None] | None = None,
    preview: bool = False,
) -> Path:
    """Render a 2560x1440 YouTube banner PNG (1280x720 JPEG when `preview`) and return its path.

    Optional Asset library inputs: a background photo (tinted with the theme so text stays readable),
    a logo (left of the text) and title / tagline fonts as `(file, weight)`. All text stays inside
    YouTube's 1546x423 safe zone, which every device shows.
    """
    theme = BANNER_THEMES.get(theme_key, BANNER_THEMES["tech_blue"])
    img = _build_diagonal_gradient(theme)
    if background_path and Path(background_path).is_file():
        with Image.open(background_path) as photo:
            img = _cover(photo.convert("RGB"), BANNER_WIDTH, BANNER_HEIGHT).convert("RGBA")
        tint = _build_diagonal_gradient(theme)
        tint.putalpha(150)  # brand colour wash keeps the theme and the title contrast
        img = Image.alpha_composite(img, tint)
    overlay = Image.new("RGBA", (BANNER_WIDTH, BANNER_HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    accent = theme["accent"]
    safe_x = (BANNER_WIDTH - SAFE_WIDTH) // 2
    safe_y = (BANNER_HEIGHT - SAFE_HEIGHT) // 2
    if not background_path:
        # Decorative soft circles and dots outside the safe area (a photo background brings its own texture).
        draw.ellipse((120, -40, 820, 660), fill=(*theme["bg3"], 70))
        draw.ellipse((BANNER_WIDTH - 780, BANNER_HEIGHT - 640, BANNER_WIDTH - 80, BANNER_HEIGHT + 60), fill=(*accent, 58))
        draw.ellipse((60, 520, 520, 980), outline=(255, 255, 255, 36), width=6)
        draw.ellipse((BANNER_WIDTH - 540, 420, BANNER_WIDTH - 10, 950), outline=(255, 255, 255, 36), width=6)
        for gx in range(120, BANNER_WIDTH - 80, 84):
            for gy in range(120, BANNER_HEIGHT - 80, 84):
                if safe_x - 40 <= gx <= safe_x + SAFE_WIDTH + 40 and safe_y - 40 <= gy <= safe_y + SAFE_HEIGHT + 40:
                    continue
                draw.ellipse((gx - 3, gy - 3, gx + 3, gy + 3), fill=(255, 255, 255, 24))

    card_box = (safe_x + 28, safe_y + 24, safe_x + SAFE_WIDTH - 28, safe_y + SAFE_HEIGHT - 24)
    draw.rounded_rectangle(card_box, radius=36, fill=(9, 13, 26, 110 if background_path else 92), outline=(255, 255, 255, 58), width=3)

    text_left, text_right = card_box[0] + 60, card_box[2] - 60
    if logo_path and Path(logo_path).is_file():
        with Image.open(logo_path) as raw_logo:
            logo = raw_logo.convert("RGBA")
        logo.thumbnail((240, 240), Image.Resampling.LANCZOS)
        lx = card_box[0] + 56
        ly = (card_box[1] + card_box[3]) // 2 - logo.height // 2
        overlay.alpha_composite(logo, (lx, ly))
        text_left = lx + logo.width + 48

    cx = (text_left + text_right) // 2
    cy = BANNER_HEIGHT // 2
    display_title = (title or "").strip()[:42]
    display_title = display_title.upper() if title_font is None and not (_DEVANAGARI.search(display_title) or _GUJARATI.search(display_title)) else display_title
    t_font = _fit_font(draw, display_title or " ", text_right - text_left, title_font, 120, 56)
    draw.text((cx, cy - 64), display_title, font=t_font, fill=(0, 0, 0, 120), anchor="mm")
    draw.text((cx, cy - 68), display_title, font=t_font, fill=(*theme["text"], 255), anchor="mm")
    draw.rounded_rectangle((cx - 95, cy + 8, cx + 95, cy + 17), radius=5, fill=(*accent, 255))

    display_tagline = (tagline or "").strip()[:64]
    if display_tagline:
        tag_font = _fit_font(draw, display_tagline, text_right - text_left, tagline_font, 46, 30)
        draw.text((cx, cy + 74), display_tagline, font=tag_font, fill=(*theme["sub"], 255), anchor="mm")

    clean_handle = (handle or "").strip()
    if clean_handle:
        handle_text = clean_handle if clean_handle.startswith("@") else f"@{clean_handle}"
        draw.text((cx, cy + 134), handle_text, font=_load_font(32), fill=(*accent, 255), anchor="mm")

    composed = Image.alpha_composite(img, overlay).convert("RGB")

    if output_path is None:
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
        banners_dir = get_settings().workspace_path / "Banners"
        banners_dir.mkdir(parents=True, exist_ok=True)
        output_path = banners_dir / f"{_slugify(title)}-{theme_key}-{stamp}.png"
    else:
        output_path.parent.mkdir(parents=True, exist_ok=True)

    if preview:
        composed.resize((BANNER_WIDTH // 2, BANNER_HEIGHT // 2), Image.Resampling.LANCZOS).save(output_path, format="JPEG", quality=88)
    else:
        composed.save(output_path, format="PNG", optimize=True)
    logger.info("banner_png_rendered", extra={"path": str(output_path), "theme": theme_key})
    return output_path
