"""Banner studio: the channel's saved banner style (background, logo, fonts, theme) resolved against the
Asset library, rendered by app/banner_generator.py. Manual previews, manual publishing and the scheduled
banner rotation all go through here, so what you preview is exactly what reaches YouTube.

Background "auto" rotates through library images tagged "banner" (else any image), so the scheduled
refresh doesn't reuse one fixed picture.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app import asset_library
from app.banner_generator import BANNER_THEMES, BUILTIN_FONTS, render_channel_banner_png
from app.config import get_settings
from app.models import MediaAsset, YouTubeChannel

DEFAULT_STYLE: dict[str, Any] = {
    "theme": "tech_blue",
    "background": "gradient",  # gradient | auto | asset:<id>
    "logo_asset_id": None,
    "title_font": "builtin:inter-black",
    "tagline_font": "builtin:inter-medium",
}


class BannerStyleError(ValueError):
    """A style value points at something that doesn't exist."""


def load_style(channel: YouTubeChannel) -> dict[str, Any]:
    try:
        saved = json.loads(channel.banner_style) if channel.banner_style else {}
    except ValueError:
        saved = {}
    return {**DEFAULT_STYLE, **{k: v for k, v in saved.items() if k in DEFAULT_STYLE}}


def _owned_asset(db: Session, owner_id: int, asset_id: int, kinds: tuple[str, ...]) -> MediaAsset:
    a = db.get(MediaAsset, int(asset_id))
    if a is None or a.owner_id != owner_id or a.kind not in kinds or not Path(a.file_path).is_file():
        raise BannerStyleError("That file is not in your Asset library any more.")
    return a


def validate_style(db: Session, owner_id: int, style: dict[str, Any]) -> dict[str, Any]:
    clean = {**DEFAULT_STYLE, **{k: v for k, v in style.items() if k in DEFAULT_STYLE}}
    if clean["theme"] not in BANNER_THEMES:
        raise BannerStyleError("Unknown colour theme.")
    bg = str(clean["background"])
    if bg.startswith("asset:"):
        _owned_asset(db, owner_id, bg.split(":", 1)[1], ("image",))
    elif bg not in ("gradient", "auto"):
        raise BannerStyleError("Background must be gradient, auto or a library image.")
    if clean["logo_asset_id"] is not None:
        _owned_asset(db, owner_id, clean["logo_asset_id"], ("logo", "image"))
    for key in ("title_font", "tagline_font"):
        ref = str(clean[key])
        if ref.startswith("builtin:"):
            if ref[8:] not in BUILTIN_FONTS:
                raise BannerStyleError("Unknown font.")
        elif ref.startswith("asset:"):
            _owned_asset(db, owner_id, ref.split(":", 1)[1], ("font",))
        else:
            raise BannerStyleError("Unknown font.")
    return clean


def _font(db: Session, owner_id: int, ref: str):
    if ref.startswith("asset:"):
        return _owned_asset(db, owner_id, ref.split(":", 1)[1], ("font",)).file_path, None
    _label, path, weight = BUILTIN_FONTS.get(ref[8:], BUILTIN_FONTS["inter-bold"])
    return path, weight


def options(db: Session, owner_id: int) -> dict[str, Any]:
    """Everything the banner studio can choose from."""
    fonts = [{"id": f"builtin:{k}", "label": label, "source": "Built in", "file_path": str(path)} for k, (label, path, _w) in BUILTIN_FONTS.items()]
    fonts += [{"id": f"asset:{a.id}", "label": a.title, "source": "Asset library", "file_path": a.file_path}
              for a in asset_library.candidates(db, owner_id, "font")]
    pick = lambda kind: [asset_library.asset_to_dict(a) for a in asset_library.candidates(db, owner_id, kind)]  # noqa: E731
    return {
        "themes": {k: {"label": t["label"], "colors": ["#%02x%02x%02x" % t[c] for c in ("bg1", "bg2", "bg3", "accent")]} for k, t in BANNER_THEMES.items()},
        "fonts": fonts,
        "backgrounds": pick("image"),
        "logos": pick("logo") + pick("image"),
    }


def render(db: Session, channel: YouTubeChannel, *, style: dict[str, Any], title: str, tagline: str,
           preview: bool = False, theme_key: str | None = None) -> tuple[Path, MediaAsset | None]:
    """Render with resolved library files. Returns (file, background asset used) so publishing can mark it used."""
    bg_asset = None
    bg = str(style["background"])
    if bg.startswith("asset:"):
        bg_asset = _owned_asset(db, channel.owner_id, bg.split(":", 1)[1], ("image",))
    elif bg == "auto":
        bg_asset = asset_library.pick(db, channel.owner_id, "image", "banner background", require_match=True) \
            or asset_library.pick(db, channel.owner_id, "image", "")
    logo = _owned_asset(db, channel.owner_id, style["logo_asset_id"], ("logo", "image")) if style.get("logo_asset_id") else None
    out = None
    if preview:
        folder = get_settings().data_path / "banner_previews"
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / f"channel-{channel.id}.jpg"
    path = render_channel_banner_png(
        title=title or channel.channel_title, tagline=tagline, handle=channel.handle or "",
        theme_key=theme_key or style["theme"], output_path=out, preview=preview,
        background_path=bg_asset.file_path if bg_asset else None, logo_path=logo.file_path if logo else None,
        title_font=_font(db, channel.owner_id, style["title_font"]), tagline_font=_font(db, channel.owner_id, style["tagline_font"]),
    )
    return path, bg_asset
