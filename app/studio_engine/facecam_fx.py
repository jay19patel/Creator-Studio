"""Graphics for the facecam edit's styled beats (see facecam_edit).

Words bounce in letter by letter, on a straight line or on an arc over the creator's head; a keyword stands
tall behind the creator; a star turns behind the head; halftone dots and a colour wash sit in the background;
triangles cut the face into shards. Everything is drawn with Pillow into transparent 1080x1920 frames, and
write_track lays frames out in time as an FFmpeg concat list (one overlay per layer in the edit).
"""

from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Iterator

from PIL import Image, ImageDraw, ImageFilter

from app.banner_generator import BUILTIN_FONTS, load_font_file
from app.studio_engine.media_tools import FRAME_H, FRAME_W

FPS = 30
WHITE = (255, 255, 255, 255)
_EDGE = (12, 12, 16, 255)
_STAGGER = 0.022  # seconds between letters
_STAGGER_WORD = 0.08  # between whole words (Devanagari letters must stay joined)
_POP = 0.3  # one letter's bounce
_MAX_ARC = math.radians(200)


@lru_cache(maxsize=64)
def font(key: str, size: int):
    _label, path, weight = BUILTIN_FONTS[key]
    return load_font_file(path, size, weight)


def _devanagari(text: str) -> bool:
    return any("ऀ" <= ch <= "ॿ" for ch in text)


def word_font(text: str, hot: bool, size: int):
    if _devanagari(text):
        return font("devanagari", size)
    return font("serif-italic", round(size * 1.3)) if hot else font("inter-black", size)


def rgb(hex_colour: str) -> tuple[int, int, int]:
    h = hex_colour.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)) if len(h) == 6 else (255, 43, 58)


def back_out(p: float, s: float = 1.9) -> float:
    """0 -> 1 with a small overshoot past 1 before settling: the letter's bounce."""
    q = p - 1
    return 1 + (s + 1) * q ** 3 + s * q ** 2


# ------------------------------------------------------------------ bouncing words

def _glyph(text: str, fnt, fill: tuple, shadow: bool) -> Image.Image:
    """One letter (or word) with a dark edge and a soft shadow, on a transparent tile."""
    size = fnt.size
    pad = size // 3
    w = math.ceil(fnt.getlength(text)) + 2 * pad
    h = size * 2 + 2 * pad
    tile = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    base = pad + size * 1.25
    if shadow:
        shade = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(shade).text((pad, base + size * 0.07), text, font=fnt, fill=(0, 0, 0, 170), anchor="ls")
        tile = shade.filter(ImageFilter.GaussianBlur(max(2, size // 12)))
    ImageDraw.Draw(tile).text((pad, base), text, font=fnt, fill=fill, anchor="ls",
                              stroke_width=max(2, size // 22) if shadow else 0, stroke_fill=_EDGE)
    return tile


def _units(words: list[tuple[str, bool]]) -> list[tuple[str, bool, bool]]:
    """(text, hot, starts_a_word): letters of Latin words, whole words otherwise."""
    out = []
    for text, hot in words:
        parts = list(text) if text.isascii() else [text]
        out += [(p, hot, k == 0) for k, p in enumerate(parts)]
    return out


def _layout(words: list[tuple[str, bool]], size: int, hot_fill: tuple, hot_font: str | None = None,
            shadow: bool = True) -> tuple[list, float]:
    """Each unit's tile and advance, and the line's total width."""
    gap = size * 0.28
    placed, x = [], 0.0
    for k, (text, hot, first) in enumerate(_units(words)):
        if first and k:
            x += gap
        if hot and hot_font and not _devanagari(text):
            fnt = font(hot_font, round(size * 1.18))
        else:
            fnt = word_font(text, hot, size)
        tile = _glyph(text, fnt, hot_fill if hot else WHITE, shadow)
        adv = fnt.getlength(text)
        placed.append({"tile": tile, "x": x, "adv": adv, "pad": fnt.size // 3, "size": fnt.size, "word": not text.isascii()})
        x += adv
    return placed, x


def fit_line(words: list[tuple[str, bool]], size: int = 92, max_w: int = FRAME_W - 140) -> int:
    """The largest size (down from `size`) at which the words fit on one line."""
    while size > 40 and _layout(words, size, WHITE)[1] > max_w:
        size -= 6
    return size


def fit_arc(words: list[tuple[str, bool]], radius: float, size: int, hot_font: str | None = None) -> int:
    """The largest size (down from `size`) at which the words fit on an arc of `radius` (at most 200 degrees)."""
    while size > 44 and _layout(words, size, WHITE, hot_font)[1] / max(1.0, radius) > _MAX_ARC:
        size -= 6
    return size


def word_frames(words: list[tuple[str, bool]], *, hot_fill: tuple, y: float = 1400, size: int = 92,
                arc: tuple[float, float, float] | None = None, hot_font: str | None = None,
                shadow: bool = True) -> Iterator[Image.Image]:
    """Frames of `words` bouncing in, letter by letter, then one frame with all of them at rest. On a line
    centred on `y`, or on `arc` = (centre x, centre y, radius) reading left to right over the top. Emphasis
    words are drawn in `hot_fill` (and `hot_font` when given)."""
    placed, total = _layout(words, size, hot_fill, hot_font, shadow)
    if not placed:
        return
    for p in placed:  # where each unit sits at rest: centre point, and how far it is turned (degrees)
        mid = p["x"] + p["adv"] / 2
        if arc:
            cx, cy, r = arc
            theta = -math.pi / 2 + (mid - total / 2) / r
            p["at"] = (cx + r * math.cos(theta), cy + r * math.sin(theta))
            p["turn"] = math.degrees(theta + math.pi / 2)
            p["down"] = (-math.cos(theta), -math.sin(theta))
        else:
            p["at"] = ((FRAME_W - total) / 2 + mid, y)
            p["turn"], p["down"] = 0.0, (0.0, 1.0)
    starts, t = [], 0.0
    for k, p in enumerate(placed):
        starts.append(t)
        t += _STAGGER_WORD if p["word"] else _STAGGER
    n = math.ceil((starts[-1] + _POP) * FPS) + 1
    for f in range(n + 1):
        frame = Image.new("RGBA", (FRAME_W, FRAME_H), (0, 0, 0, 0))
        for p, start in zip(placed, starts):
            prog = 1.0 if f == n else min(1.0, max(0.0, (f / FPS - start) / _POP))
            if prog <= 0:
                continue
            e = back_out(prog)
            tile = p["tile"]
            if abs(e - 1) > 0.01:
                tile = tile.resize((max(1, round(tile.width * e)), max(1, round(tile.height * e))), Image.BICUBIC)
            if prog < 0.35:
                tile = tile.copy()
                tile.putalpha(tile.getchannel("A").point(lambda v, a=prog / 0.35: int(v * a)))
            if p["turn"]:
                tile = tile.rotate(-p["turn"], resample=Image.BICUBIC, expand=True)
            drop = (1 - e) * p["size"] * 0.55
            x = p["at"][0] + p["down"][0] * drop
            yy = p["at"][1] + p["down"][1] * drop
            frame.alpha_composite(tile, (round(x - tile.width / 2), round(yy - tile.height / 2)))
        yield frame


# ------------------------------------------------------------------ behind the creator

def tall_word(word: str, accent: tuple, top: int, bottom: int, white: bool = False) -> Image.Image:
    """The keyword in tall condensed capitals across the frame, from `top` down to `bottom` (stretched
    upwards, like the letters were pulled down to the shoulders)."""
    text = word.upper()
    fnt = font("devanagari", 300) if _devanagari(text) else font("anton", 300)
    box = fnt.getbbox(text, anchor="ls")
    tile = Image.new("RGBA", (box[2] - box[0] + 20, box[3] - box[1] + 20), (0, 0, 0, 0))
    ImageDraw.Draw(tile).text((10 - box[0], 10 - box[1]), text, font=fnt, fill=WHITE if white else (*accent, 255), anchor="ls")
    target_w = FRAME_W - 70  # (the room behind is dimmed too, so the word and the creator stand out)
    height = max(300, bottom - top)
    if tile.width / tile.height * height > target_w:  # long word: as wide as the frame, then stretched tall
        tile = tile.resize((target_w, height), Image.BICUBIC)
    else:
        tile = tile.resize((round(tile.width / tile.height * height * 1.35), height), Image.BICUBIC)
        tile = tile.resize((min(target_w, tile.width), height), Image.BICUBIC)
    frame = Image.new("RGBA", (FRAME_W, FRAME_H), (0, 0, 0, 110))
    glow = Image.new("RGBA", frame.size, (0, 0, 0, 0))
    glow.alpha_composite(tile, ((FRAME_W - tile.width) // 2, top))
    frame.alpha_composite(glow.filter(ImageFilter.GaussianBlur(18)))
    frame.alpha_composite(tile, ((FRAME_W - tile.width) // 2, top))
    return frame


def wash(accent: tuple, halftone: bool) -> Image.Image:
    """The background treatment of a styled face beat: the room dimmed, the accent fading down from the top,
    and optionally halftone dots that grow towards the top. It sits behind the creator, so they stand out."""
    frame = Image.new("RGBA", (FRAME_W, FRAME_H), (0, 0, 0, 120))
    grad = Image.new("L", (1, FRAME_H))
    grad.putdata([max(0, int(150 * (1 - y / (FRAME_H * 0.55)))) for y in range(FRAME_H)])
    colour = Image.new("RGBA", frame.size, (*accent, 255))
    colour.putalpha(grad.resize(frame.size))
    frame.alpha_composite(colour)
    if halftone:
        dots = Image.new("RGBA", frame.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(dots)
        step = 22
        for gy in range(0, FRAME_H, step):
            r = 7 * max(0.0, 1 - gy / (FRAME_H * 0.7))
            if r < 0.8:
                break
            for gx in range((gy // step) % 2 * step // 2, FRAME_W, step):
                draw.ellipse((gx - r, gy - r, gx + r, gy + r), fill=(255, 255, 255, 46))
        frame.alpha_composite(dots)
    return frame


def star(accent: tuple, size: int) -> Image.Image:
    """A 12-point star with a rough outline (turned by FFmpeg behind the head)."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    c, outer, inner = size / 2, size * 0.48, size * 0.3
    pts = [(c + (outer if k % 2 == 0 else inner) * math.cos(math.pi * k / 12 - math.pi / 2),
            c + (outer if k % 2 == 0 else inner) * math.sin(math.pi * k / 12 - math.pi / 2)) for k in range(24)]
    draw.polygon(pts, fill=(*accent, 225))
    rough = [(x + 5 * math.sin(k * 2.3), y + 5 * math.cos(k * 1.7)) for k, (x, y) in enumerate(pts)]
    draw.line(rough + rough[:1], fill=(255, 255, 255, 200), width=max(3, size // 120))
    return img.filter(ImageFilter.GaussianBlur(1.2))


def triangle(shape: int, size: int) -> Image.Image:
    """A grey mask for one face shard: white triangle on black, three different shapes."""
    pts = (((0.05, 0.95), (0.5, 0.05), (0.95, 0.8)),
           ((0.1, 0.1), (0.95, 0.35), (0.3, 0.95)),
           ((0.0, 0.3), (0.9, 0.05), (0.7, 0.95)))[shape % 3]
    img = Image.new("L", (size, size), 0)
    ImageDraw.Draw(img).polygon([(x * size, y * size) for x, y in pts], fill=255)
    return img


# ------------------------------------------------------------------ frames laid out in time

def _blank(work: Path) -> Path:
    path = work / "fx-blank.png"
    if not path.exists():
        Image.new("RGBA", (FRAME_W, FRAME_H), (0, 0, 0, 0)).save(path)
    return path


def write_track(events: Iterable[tuple[float, float, Iterable[Image.Image]]], duration: float, work: Path, name: str) -> Path:
    """An FFmpeg concat list for one layer. `events` are (start, end, frames) in time order: each frame shows
    for one video frame and the last one stays until `end`; frames that don't fit before `end` are dropped.
    Nothing is drawn between events."""
    blank = _blank(work)
    lines, t, n = [], 0.0, 0
    for start, end, frames in events:
        start = max(start, t)
        if end - start < 1 / FPS:
            continue
        if start > t + 0.001:
            lines += [f"file '{blank}'", f"duration {start - t:.3f}"]
        room = max(1, int((end - start) * FPS))
        shown = []
        for k, img in enumerate(frames):
            if k >= room:
                break
            path = work / f"{name}{n:05d}.png"
            img.save(path, compress_level=1)
            shown.append(path)
            n += 1
        for k, path in enumerate(shown):
            last = k == len(shown) - 1
            lines += [f"file '{path}'", f"duration {(end - start - k / FPS) if last else 1 / FPS:.3f}"]
        t = end if shown else start
    lines += [f"file '{blank}'", f"duration {max(0.05, duration - t):.3f}", f"file '{blank}'"]
    listing = work / f"{name}.txt"
    listing.write_text("\n".join(lines), encoding="utf-8")
    return listing
