"""The neon dressing of a facecam edit (looks with fx "marker" or "iso"), used instead of facecam_edit.compose.

  face / zoom  the creator in a dark, vignetted room, moved down so the caption fits above the head
  split        the animated visual fades out behind the creator's head, the caption sits on the chest
  card         the visual full screen; it carries its own captions (runtime.js)
Captions are the same stacks as in the visuals (explainer.caption_stack): a small line, the neon key word, a
closing line, each blurring in when it is spoken. Cuts blur instead of flashing. Without the matte the visual
simply fades out above the head.
"""

from __future__ import annotations

import statistics
from pathlib import Path
from typing import Any, Iterator

from PIL import Image, ImageDraw, ImageFilter

from app.studio_engine import facecam_fx as fx
from app.studio_engine.explainer import caption_stack
from app.studio_engine.media_tools import FRAME_H, FRAME_W, _run, ffmpeg_bin

FX = ("marker", "iso")
MAX_BEAT_S = 4.0  # the reference cuts every 2-4 seconds
CYCLE = ("card", "face", "card", "split")
TOP_BOX = (60, 90, 960, 560)  # a split beat's library file, above the head

_ZOOM = 1.18
_PUSH = 0.05
_GRADE = "eq=contrast=1.12:saturation=1.08:brightness=-0.035,colorbalance=rm=0.04:bm=-0.03,unsharp=5:5:0.5"  # warm lamp light
_HEAD_AT = {"face": 540, "zoom": 540, "split": 690}  # where the top of the head should be
_MAX_DOWN = {"face": 300, "zoom": 300, "split": 520}
_CAPTION_TOP = 200  # a caption above the head starts here ...
_CAPTION_LOW = 1330  # ... or here, on the chest
_FADE = (560, 860)  # a split visual is solid down to the first line and gone at the second
_STEPS = (0.2, 0.45, 0.7, 0.9, 1.0)  # one caption line blurring in, a frame each
_STYLES = {"lead": ("inter-medium", 64), "caps": ("inter-black", 124), "serif": ("serif-italic", 122), "tail": ("serif-italic", 100)}
_MAX_W = FRAME_W - 110


def _line(text: str, style: str, colour: tuple) -> Image.Image:
    """One caption line on a transparent tile, shrunk to the frame's width; key words glow in `colour`."""
    key, size = _STYLES[style]
    hot = style in ("caps", "serif")
    if fx._devanagari(text):
        key = "devanagari"
    text = text.upper() if style == "caps" else text
    size = min(size, int(size * _MAX_W / max(1.0, fx.font(key, size).getlength(text))))
    fnt, pad = fx.font(key, size), 50
    ascent, descent = fnt.getmetrics()
    tile = Image.new("RGBA", (int(fnt.getlength(text)) + 2 * pad, ascent + descent + 2 * pad), (0, 0, 0, 0))
    fill = (*colour, 255) if hot else fx.WHITE
    thick = 1 if key == "serif-italic" else 0
    ImageDraw.Draw(tile).text((pad, pad), text, font=fnt, fill=fill, stroke_width=thick, stroke_fill=fill)
    alpha = tile.getchannel("A")
    out = Image.new("RGBA", tile.size, (0, 0, 0, 0))
    for tint, radius, share in (((0, 0, 0), 12, 0.75), *((((*colour,), 20, 0.6),) if hot else ())):
        halo = Image.new("RGBA", tile.size, (*tint, 0))
        halo.putalpha(alpha.filter(ImageFilter.GaussianBlur(radius)).point(lambda v, s=share: int(v * s)))
        out.alpha_composite(halo)
    out.alpha_composite(tile)
    return out


def _faded(tile: Image.Image, p: float) -> Image.Image:
    if p >= 1:
        return tile
    tile = tile.filter(ImageFilter.GaussianBlur((1 - p) * 16))
    tile.putalpha(tile.getchannel("A").point(lambda v: int(v * p)))
    return tile


def _captions(beats: list[dict[str, Any]], layouts: list[str], above: dict[str, bool], colour: tuple) -> Iterator[tuple]:
    """Events for fx.write_track: every line of every phrase, on top of the lines already said."""
    for beat, layout in zip(beats, layouts):
        if layout == "card":
            continue
        for phrase in caption_stack(beat["words"], beat["end"]):
            tiles = [_line(ln["text"], ln["style"], colour) for ln in phrase["lines"]]
            y, places = _CAPTION_TOP if above[layout] else _CAPTION_LOW, []
            for tile in tiles:
                places.append(((FRAME_W - tile.width) // 2, y - 50))
                y += tile.height - 100 - 8  # tiles carry 50 px of room for the glow on every side
            until = min(phrase["end"], beat["end"])
            starts = [max(beat["start"], ln["at"] - 0.06) for ln in phrase["lines"]] + [until]
            rest = Image.new("RGBA", (FRAME_W, FRAME_H), (0, 0, 0, 0))
            for tile, place, a, b in zip(tiles, places, starts, starts[1:]):
                frames = []
                for p in _STEPS:
                    frame = rest.copy()
                    frame.alpha_composite(_faded(tile, p), place)
                    frames.append(frame)
                rest = frames[-1]
                yield a, b, frames


def _vignette(down: int, above: bool) -> Image.Image:
    """Black falling in from the top (it hides the edge of a shot that was moved `down`) and from the bottom."""
    top = down + (240 if above else 120)
    column = Image.new("L", (1, FRAME_H))
    column.putdata([max(255 if y <= down else int(255 * max(0.0, 1 - (y - down) / (top - down)) ** 1.3),
                        int(235 * min(1.0, max(0.0, (y - 1050) / 700)))) for y in range(FRAME_H)])
    shade = Image.new("RGBA", (FRAME_W, FRAME_H), (4, 4, 5, 255))
    shade.putalpha(column.resize(shade.size))
    return shade


def _down(shot: str, heads: list[dict[str, Any] | None] | None) -> tuple[int, bool]:
    """How far a shot moves down, and whether the caption then fits above the head. One value for the whole
    video, so the creator does not jump up and down between beats."""
    tops = [h["zoom" if shot == "zoom" else "face"][1] for h in heads or [] if h]
    if not tops:
        return (480, False) if shot == "split" else (0, False)
    top = statistics.median(tops)
    down = int(min(_MAX_DOWN[shot], max(0, _HEAD_AT[shot] - top)))
    return down, shot != "split" and top + down >= _HEAD_AT[shot] - 40


def _when(spans: list[tuple[float, float]]) -> str:
    return "+".join(f"gte(t,{a:.3f})*lt(t,{b:.3f})" for a, b in spans)


def compose(take: Path, out: Path, work: Path, *, beats: list[dict[str, Any]], layouts: list[str],
            visuals: Path | None = None, matte: Path | None = None, heads: list[dict[str, Any] | None] | None = None,
            accent: str = "#e4ff2e") -> None:
    """One FFmpeg pass with the same inputs and result as facecam_edit.compose; `accent` colours the key words.
    `heads` come from facecam_edit.beat_heads."""
    duration = beats[-1]["end"]
    if visuals is None:
        layouts = [k if k == "zoom" else "face" for k in layouts]
    spans = {k: [(b["start"], b["end"]) for b, kind in zip(beats, layouts) if kind == k] for k in ("face", "zoom", "split", "card")}
    shots = [k for k in ("face", "zoom", "split") if spans[k]]
    placed = {k: _down(k, heads) for k in shots}
    behind = bool(matte and spans["split"] and any(heads or []))
    inputs: list[str] = []

    def add(*args: str) -> int:
        inputs.extend(args)
        return inputs.count("-i") - 1

    def still(image: Image.Image, name: str) -> int:
        image.save(work / name)
        return add("-loop", "1", "-framerate", "30", "-t", f"{duration:.3f}", "-i", str(work / name))

    add("-i", str(take))
    graph = [f"color=c=black:s={FRAME_W}x{FRAME_H}:r=30:d={duration:.3f}[canvas]"]
    prev = "canvas"
    if shots:
        graph.append(f"[0:v]fps=30,{_GRADE},split={len(shots)}" + "".join(f"[s{k}]" for k in shots))
    for k in shots:
        zoom = _ZOOM if k == "zoom" else 1  # the crop _to_shot in facecam_edit measures heads in
        creep = "+".join(f"between(t,{a:.3f},{b:.3f})*(t-{a:.3f})/{max(0.1, b - a):.3f}" for a, b in spans[k])
        z = f"(1+{_PUSH}*({creep}))"
        frame = (f"crop='min(iw,ih*9/16)/{zoom}':'ih/{zoom}':'(iw-ow)/2':'(ih-oh)/3',scale={FRAME_W}:{FRAME_H},"
                 f"scale=w='trunc({FRAME_W}*{z}/2)*2':h='trunc({FRAME_H}*{z}/2)*2':eval=frame,"
                 f"crop={FRAME_W}:{FRAME_H}:'(iw-{FRAME_W})/2':'(ih-{FRAME_H})/3',setsar=1")
        down, above = placed[k]
        on = f"enable='{_when(spans[k])}'"
        graph.append(f"[s{k}]{frame}" + (",split[splitbase][splitfront]" if k == "split" and behind else f"[{k}base]"))
        graph.append(f"[{prev}][{k}base]overlay=0:{down}:{on}[{k}1]")
        graph.append(f"[{k}1][{still(_vignette(down, above), f'shade-{k}.png')}:v]overlay=0:0:{on}[{k}2]")
        prev = f"{k}2"
        if k == "split" and behind:
            graph.append(f"[{add('-i', str(matte))}:v]fps=30,{frame},format=gray[cut];[splitfront][cut]alphamerge[front]")
    if spans["split"] or spans["card"]:
        both = bool(spans["split"] and spans["card"])
        graph.append(f"[{add('-i', str(visuals))}:v]fps=30,scale={FRAME_W}:{FRAME_H},setsar=1" + (",split[vsplit][vcard]" if both else "[vsplit]" if spans["split"] else "[vcard]"))
    if spans["split"]:
        on = f"enable='{_when(spans['split'])}'"
        a, b = _FADE
        column = Image.new("L", (1, FRAME_H))
        column.putdata([int(255 * min(1.0, max(0.0, (b - y) / (b - a)))) for y in range(FRAME_H)])
        graph.append(f"[{still(column.resize((FRAME_W, FRAME_H)), 'fade.png')}:v]format=gray[fade];[vsplit][fade]alphamerge[vtop]")
        graph.append(f"[{prev}][vtop]overlay=0:0:{on}[sv]")
        prev = "sv"
        if behind:
            graph.append(f"[{prev}][front]overlay=0:{placed['split'][0]}:{on}[sf]")
            graph.append(f"[sf][{still(_vignette(0, False).crop((0, 1050, FRAME_W, FRAME_H)), 'floor.png')}:v]overlay=0:1050:{on}[sg]")
            prev = "sg"
    if spans["card"]:
        graph.append(f"[{prev}][vcard]overlay=0:0:enable='{_when(spans['card'])}'[cards]")
        prev = "cards"
    listing = fx.write_track(_captions(beats, layouts, {k: v[1] for k, v in placed.items()}, fx.rgb(accent)), duration, work, "neon")
    graph.append(f"[{add('-f', 'concat', '-safe', '0', '-i', str(listing))}:v]fps=30,format=rgba[cap]")
    graph.append(f"[{prev}][cap]overlay=0:0:eof_action=pass[capped]")
    cuts = [round(b["start"] * 30) for i, b in enumerate(beats) if i and layouts[i] != "card"]  # cards blur by themselves
    blurs = [f"gblur=sigma={sigma}:enable='{'+'.join(f'between(n,{n + a},{n + a + 1})' for n in cuts)}'"
             for a, sigma in ((0, 26), (2, 14), (4, 6))] if cuts else []
    graph.append(f"[capped]{','.join([*blurs, 'format=yuv420p'])}[v]")
    _run([ffmpeg_bin(), "-v", "error", "-y", *inputs, "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "0:a?",
          "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-c:a", "copy", "-t", f"{duration:.3f}", str(out)],
         timeout=1800)
