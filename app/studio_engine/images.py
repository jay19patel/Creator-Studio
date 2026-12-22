"""Scene images for long videos: OpenAI image generation when a key is set, otherwise a
free local typographic card (Pillow) so the pipeline never blocks on a paid provider.
"""

from __future__ import annotations

import base64
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw

from app.banner_generator import _load_font
from app.config import get_settings
from app.providers import run_chain

SIZE = (1920, 1080)


def _openai_image(prompt: str, out_path: Path, api_key: str) -> None:
    import httpx

    r = httpx.post(
        "https://api.openai.com/v1/images/generations",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"model": "gpt-image-1", "prompt": prompt[:1000], "size": "1536x1024", "n": 1},
        timeout=120,
    )
    r.raise_for_status()
    out_path.write_bytes(base64.b64decode(r.json()["data"][0]["b64_json"]))
    with Image.open(out_path) as img:  # normalise to the video frame size
        img.convert("RGB").resize(SIZE).save(out_path, format="PNG")


def _local_card(prompt: str, out_path: Path, index: int) -> None:
    palette = [(15, 23, 42), (30, 41, 59), (49, 46, 129), (12, 74, 110)]
    img = Image.new("RGB", SIZE, palette[index % len(palette)])
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, SIZE[0], 14), fill=(59, 130, 246))
    lines = textwrap.wrap(prompt, width=34)[:5]
    font = _load_font(76)
    top = (SIZE[1] - len(lines) * 100) // 2
    for i, line in enumerate(lines):
        draw.text((SIZE[0] // 2, top + i * 100), line, font=font, fill=(248, 250, 252), anchor="mm")
    img.save(out_path, format="PNG")


def generate_scene_image(prompt: str, out_path: Path, *, index: int = 0) -> str:
    """Write a 1920x1080 PNG for `prompt` to `out_path`; returns which provider produced it."""
    s = get_settings()
    attempts = []
    if s.openai_api_key:
        attempts.append(("OpenAI images", lambda: _openai_image(prompt, out_path, s.openai_api_key)))
    attempts.append(("Local card", lambda: _local_card(prompt, out_path, index)))
    _, provider = run_chain("image", attempts)
    return provider
