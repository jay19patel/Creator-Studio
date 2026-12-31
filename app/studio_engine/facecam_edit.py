"""Facecam edit: cut a talking-head take the way a Shorts editor would.

The take is split into beats, one per spoken sentence (long ones are halved), and each beat gets a layout:
  face / zoom  the creator full screen; every other face beat is punched in
  split        an animated visual on top, the creator below SPLIT_Y
  card         the animated visual full screen while the voice carries on
Visuals come from the same HyperFrames runtime as AI videos (beat_builder picks the graphic). Captions are
the script's own words, timed by Whisper: the creator read the script, and Whisper misspells Hinglish. They
bounce in letter by letter (facecam_fx).
When the creator can be cut out of the frame (matte.py), face beats are dressed like a Reels edit: a punch-in
puts the beat's keyword tall behind the creator on a black-and-white background, and face shots alternate a
turning star with the keyword arched behind the head, and face shards with the caption curved over the head.
Cuts to the camera flash for one frame and the camera shots get a soft glow.
The neon looks (fx marker and iso) keep these beats but are dressed and composed by facecam_neon instead.
Without HyperFrames every beat is a face shot; without the matte every word stays in front.
"""

from __future__ import annotations

import difflib
import logging
import statistics
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.job_control import JobCancelled
from app.models import ContentAsset
from app.studio_engine import audio_mux, beat_builder, explainer, facecam_neon, renderer
from app.studio_engine import facecam_fx as fx
from app.studio_engine.media_tools import FRAME_H, FRAME_W, _run, ffmpeg_bin

logger = logging.getLogger(__name__)

SPLIT_Y = 980  # in a split beat the creator fills the frame below this line (style.css .split matches it)
TOP_BOX = (60, 110, 960, 720)  # where a split beat's attached library file sits
_MAX_BEAT_S = 6.5
_MAX_CARD_S = 6.0  # longer than this without the face feels like an AI video
_ZOOM = 1.22
_HALF_ZOOM = 1.3  # below a visual the creator is framed tighter, head and shoulders
_PUSH = 0.06  # face shots creep in by 6% over the beat: a static talking head looks dead
_GRADE = "eq=contrast=1.06:saturation=1.12:brightness=0.015,unsharp=5:5:0.5"  # webcam footage is flat and soft
# The take's voice, as an editor would treat a webcam mic: no rumble, less hiss, presence, steady level.
_VOICE = "highpass=f=80,afftdn=nf=-25,equalizer=f=3200:t=q:w=1.2:g=3,acompressor=threshold=-20dB:ratio=3:attack=5:release=90:makeup=2"
# Graphics that stay readable in the top half; wide ones (flow, table, compare...) only go full screen.
_SPLIT_VISUALS = frozenset({"number", "question", "words", "comment", "file", "checklist", "status"})
_CYCLE = ("face", "split", "card", "face", "split")
_CAPTION_Y = {"face": 1400, "zoom": 1400, "split": SPLIT_Y - 72}
_ROOM = 330  # the head must start this far down the face shot for words to curve over it
_SHARD_S = (300, 250, 280)  # sizes of the three face shards
_SHARD_HOLD = 2.4
_ENDS = (".", "!", "?", "।")


def _norm(word: str) -> str:
    return "".join(ch for ch in str(word).lower() if ch.isalnum())


def _ends_sentence(word: str) -> bool:
    return str(word).rstrip("\"'”’)").endswith(_ENDS)


def align_to_script(words: list[list[Any]], script: str) -> list[list[Any]]:
    """[[word, start, end], ...] in the script's spelling with Whisper's timing. Ad-libs are kept, lines that
    were never said are dropped. When the take doesn't follow the script, Whisper's words come back as heard."""
    heard = [list(w) for w in words if _norm(w[0])]
    toks = [t for t in (script or "").split() if _norm(t)]
    if not heard or not toks:
        return heard
    ops = difflib.SequenceMatcher(None, [_norm(t) for t in toks], [_norm(w[0]) for w in heard], autojunk=False).get_opcodes()
    if sum(i2 - i1 for op, i1, i2, _j1, _j2 in ops if op == "equal") < 0.3 * len(heard):
        return heard
    out: list[list[Any]] = []
    carry = ""  # a few script words Whisper missed ride along with the next word
    for op, i1, i2, j1, j2 in ops:
        said, spoken = toks[i1:i2], heard[j1:j2]
        if op == "delete":
            if len(said) > 3:
                continue  # a whole line that was skipped
            if _ends_sentence(said[-1]) and out:
                out[-1][0] += " " + " ".join(said)
            else:
                carry += " ".join(said) + " "
            continue
        if op == "insert" or len(said) > 2 * len(spoken) + 3:  # an ad-lib, or a skipped line said differently
            pairs = [[w[0], w[1], w[2]] for w in spoken]
        elif len(said) == len(spoken):
            pairs = [[t, w[1], w[2]] for t, w in zip(said, spoken)]
        else:  # spread the script words over the time Whisper heard them in
            a, b = float(spoken[0][1]), float(spoken[-1][2])
            total = sum(len(t) + 1 for t in said)
            pairs, cur = [], a
            for t in said:
                nxt = cur + (b - a) * (len(t) + 1) / total
                pairs.append([t, round(cur, 3), round(nxt, 3)])
                cur = nxt
        if carry:
            pairs[0][0] = carry + pairs[0][0]
            carry = ""
        out += pairs
    if carry and out:
        out[-1][0] += " " + carry.strip()
    return out


def _halve(group: list[list[Any]], max_s: float = _MAX_BEAT_S) -> list[list[list[Any]]]:
    if group[-1][2] - group[0][1] <= max_s or len(group) < 8:
        return [group]
    mid = len(group) // 2
    commas = [k for k in range(3, len(group) - 2) if str(group[k - 1][0]).endswith((",", ";", ":"))]
    k = min(commas, key=lambda c: abs(c - mid)) if commas else mid
    return _halve(group[:k], max_s) + _halve(group[k:], max_s)


def split_beats(words: list[list[Any]], duration: float, max_s: float = _MAX_BEAT_S) -> list[dict[str, Any]]:
    """Beats that tile the whole video: one per sentence, long sentences halved so the picture keeps moving."""
    groups, cur = [], []
    for w in words:
        cur.append(w)
        if _ends_sentence(w[0]):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    groups = [g for grp in groups for g in _halve(grp, max_s)]
    if not groups:
        return [{"start": 0.0, "end": round(duration, 3), "words": [], "text": ""}]
    starts = [0.0]
    for g in groups[1:]:
        starts.append(max(starts[-1] + 0.5, float(g[0][1]) - 0.08))
    ends = starts[1:] + [max(duration, starts[-1] + 0.5)]
    return [{"start": round(a, 3), "end": round(b, 3), "words": g, "text": " ".join(str(w[0]) for w in g)}
            for a, b, g in zip(starts, ends, groups)]


def plan_layouts(beats: list[dict[str, Any]], *, visuals: bool = True, overlays: list[dict[str, Any]] = (),
                 cycle: tuple[str, ...] = _CYCLE) -> list[str]:
    """Hook on a split, CTA on the face, the middle cycling face / split / card; cards stay short and never
    back to back. A beat with a library file attached is a split (the file sits on top)."""
    kinds = []
    for i, b in enumerate(beats):
        if not visuals or not b["words"]:
            kind = "face"
        elif any(o["start"] < b["end"] and o["end"] > b["start"] for o in overlays) or i == 0:
            kind = "split"
        elif i == len(beats) - 1:
            kind = "face"
        else:
            kind = cycle[(i - 1) % len(cycle)]
            if kind == "card" and (b["end"] - b["start"] > _MAX_CARD_S or (kinds and kinds[-1] == "card")):
                kind = "split"
        kinds.append(kind)
    faces = [i for i, k in enumerate(kinds) if k == "face"]
    for i in faces[::2]:  # punch in on every other face shot
        kinds[i] = "zoom"
    return kinds


def transitions(beats: list[dict[str, Any]], layouts: list[str]) -> list[float]:
    """When the picture changes layout: a whoosh may go there."""
    return [b["start"] for i, b in enumerate(beats) if i and layouts[i] != layouts[i - 1]]


def _clean(word: str) -> str:
    return str(word).strip("\"'“”‘’").rstrip(",.;:।").strip()


def _emphasis(group: list[list[Any]]) -> set[int]:
    """Words worth the accent serif: numbers and names, else the sentence's longest word."""
    picks = sorted(k for k, w in enumerate(group)
                   if any(ch.isdigit() for ch in str(w[0])) or (k and str(w[0])[:1].isupper() and " " not in str(w[0])))
    if not picks and group:
        k = max(range(len(group)), key=lambda j: len(_norm(group[j][0])))
        picks = [k] if len(_norm(group[k][0])) >= 6 else []
    return set(picks[:2])


def caption_cues(beats: list[dict[str, Any]], layouts: list[str]) -> list[dict[str, Any]]:
    """1-3 word captions for every beat that shows the creator; a card speaks through the card."""
    cues: list[dict[str, Any]] = []
    for index, (beat, layout) in enumerate(zip(beats, layouts)):
        if layout == "card":
            continue
        hot = _emphasis(beat["words"])
        chunks: list[list[tuple[str, float, float, bool, bool]]] = []
        for k, w in enumerate(beat["words"]):
            text = _clean(w[0])
            if not text:
                continue
            item = (text, float(w[1]), float(w[2]), k in hot, str(w[0]).endswith((",", ";", ":")) or _ends_sentence(w[0]))
            cur = chunks[-1] if chunks else None
            if (cur is None or item[3] or cur[-1][3] or cur[-1][4] or len(cur) == 3
                    or sum(len(c[0]) for c in cur) + len(text) > 16):
                chunks.append([item])
            else:
                cur.append(item)
        for n, chunk in enumerate(chunks):
            start = max(beat["start"], chunk[0][1])
            end = chunks[n + 1][0][1] if n + 1 < len(chunks) else min(beat["end"], chunk[-1][2] + 0.35)
            if end - start >= 0.1:
                cues.append({"start": round(start, 3), "end": round(end, 3), "y": _CAPTION_Y[layout],
                             "words": [(c[0], c[3]) for c in chunk], "beat": index})
    return cues


def render_visuals(asset: ContentAsset, beats: list[dict[str, Any]], layouts: list[str], work: Path, *,
                   look: dict[str, Any], handle: str = "", brand: str = "") -> Path | None:
    """The HyperFrames animation for the split and card beats, timed to the take. None when HyperFrames is
    missing or fails: the edit then keeps the creator on screen."""
    hf = get_settings().effective_hyperframes_dir
    if not hf or not any(k in ("split", "card") for k in layouts):
        return None
    try:
        title = asset.title or "Short"
        topic = " ".join(title.split()[:3]) or "short"
        planned = beat_builder.beats_for_lines(title, [b["text"] for b in beats], style=asset.style or "explainer")
        visuals = [explainer.parse_visual(p["visual"]["type"], p["visual"]["lines"]) for p in planned]
        scenes = explainer.video_scenes(planned, visuals, [(b["start"], b["end"], b["words"]) for b in beats], topic)
        keep = [dict(s, layout=k) if k == "card" or look.get("fx") in facecam_neon.FX or (s["visual"] or {}).get("type") in _SPLIT_VISUALS
                else dict(s, layout=k, visual=None, cues=[])  # the headline alone, big
                for s, k in zip(scenes, layouts) if k in ("split", "card")]
        project = explainer.write_project(
            {"theme": look["theme"], "format": "short", "topic": topic, "handle": handle, "brand": brand, "logo": "",
             "end": beats[-1]["end"], "scenes": keep, "motion": look["motion"]},
            work / "hf", renderer._resolve_gsap_path(Path(hf)), look=look,
        )
        out = work / "visuals.mp4"
        renderer._run_hyperframes(Path(hf), project, out, renderer.FPS)
        return out
    except JobCancelled:
        raise
    except Exception:
        logger.warning("facecam_visuals_failed_keeping_face", extra={"asset_id": asset.id}, exc_info=True)
        return None


def keywords(beat: dict[str, Any]) -> list[tuple[str, float]]:
    """Up to two words of the beat worth standing tall behind the creator, with when they are said: the
    emphasis words first, then the longest words. One word each, 3-12 letters."""
    group = beat["words"]
    order = sorted(_emphasis(group)) + sorted(range(len(group)), key=lambda j: -len(_norm(group[j][0])))
    picks = [k for k in dict.fromkeys(order) if " " not in str(group[k][0]).strip() and 3 <= len(_norm(group[k][0])) <= 12][:2]
    return [(_clean(group[k][0]), float(group[k][1])) for k in sorted(picks)]


def plan_fx(beats: list[dict[str, Any]], layouts: list[str], heads: list[dict[str, Any] | None] | None = None) -> list[str]:
    """How each beat is dressed when the creator can be cut out (`heads` from beat_heads): a punch-in puts its
    keyword tall behind them ("tall"); face shots alternate a star with the keyword behind the head ("star") and
    face shards with the caption curved over the head ("shards"). "" for visuals, beats where the head was
    lost, and face shots without room above the head."""
    out, n = [], 0
    for i, (beat, kind) in enumerate(zip(beats, layouts)):
        head = heads[i] if heads else None
        style = ""
        if head and kind == "zoom" and keywords(beat):
            style = "tall"
        elif head and kind == "face" and beat["words"] and head["face"][1] >= _ROOM:
            style = ("star", "shards")[n % 2]
            n += 1
        out.append(style)
    return out


def _to_shot(shot: str, x: float, y: float, w: float, width: int, height: int) -> tuple[int, int, int]:
    """A point and a width in the take -> output pixels of the face or punched-in shot (as cropped in compose,
    halfway through the slow push)."""
    zoom = _ZOOM if shot == "zoom" else 1.0
    cw, ch = min(width, height * 9 / 16) / zoom, height / zoom
    x0, y0 = (width - cw) / 2, (height - ch) / 3 if shot == "zoom" else 0.0
    s, z = FRAME_H / ch, 1 + _PUSH / 2
    return (round((x - x0) * s * z - FRAME_W * (z - 1) / 2), round((y - y0) * s * z - FRAME_H * (z - 1) / 3), round(w * s * z))


def beat_heads(beats: list[dict[str, Any]], heads: list[tuple[float, float, float] | None], width: int, height: int) -> list[dict[str, Any] | None]:
    """Per beat, the head as (centre x, top, width) in the face and the punched-in shot, from the matte's head of
    every frame (matte.make). None when the creator was not found in most of the beat's frames."""
    out: list[dict[str, Any] | None] = []
    for beat in beats:
        frames = heads[int(beat["start"] * 30): max(int(beat["start"] * 30) + 1, int(beat["end"] * 30))]
        found = [h for h in frames if h]
        if len(found) < 0.6 * max(1, len(frames)):
            out.append(None)
            continue
        cx, top, w = (statistics.median(v) for v in zip(*found))
        out.append({shot: _to_shot(shot, cx * width, top * height, w * width, width, height) for shot in ("face", "zoom")})
    return out


def shard_boxes(cx: int, top: int, w: int) -> list[tuple[int, int, int, int, int]]:
    """Three face shards as (crop size, crop x, crop y, x, y): the left eye, the right eye and the mouth, cut
    from the face shot and shown bigger beside the head."""
    hh = w * 1.45  # the crown to the chin, hair included
    features = [(cx - 0.21 * w, top + 0.56 * hh, 0.42 * w), (cx + 0.21 * w, top + 0.56 * hh, 0.42 * w), (cx, top + 0.86 * hh, 0.5 * w)]
    spots = [(cx - 0.7 * w - _SHARD_S[0], top + 0.4 * hh), (cx + 0.7 * w, top + 0.75 * hh), (cx - 0.9 * w, top + 1.45 * hh)]  # below the arc
    out = []
    for (fx_, fy, c), (px, py), size in zip(features, spots, _SHARD_S):
        c = int(max(40, min(c, FRAME_W)))
        out.append((c, int(min(max(0, fx_ - c / 2), FRAME_W - c)), int(min(max(0, fy - c / 2), FRAME_H - c)),
                    int(min(max(30, px), FRAME_W - size - 30)), int(min(max(160, py), FRAME_H - size - 220))))
    return out


def _behind_words(beats, styles, heads, colour):
    """Events of the words behind the creator: the tall keyword(s) of a punch-in (one white frame, then the
    accent, like a flash), the keyword arched in white behind the head on a star beat."""
    for i, (beat, style) in enumerate(zip(beats, styles)):
        words = keywords(beat)
        if style == "tall":
            _cx, top, w = heads[i]["zoom"]
            bottom = int(min(1500, max(900, top + w * 1.9)))
            starts = [beat["start"]] + [t for _w, t in words[1:] if beat["start"] + 0.6 <= t <= beat["end"] - 0.5]
            for k, start in enumerate(starts):
                end = starts[k + 1] if k + 1 < len(starts) else beat["end"]
                yield start, end, [fx.tall_word(words[k][0], colour, 90, bottom, white=True), fx.tall_word(words[k][0], colour, 90, bottom)]
        elif style == "star" and words:
            cx, top, w = heads[i]["face"]
            word, radius = [(words[0][0].upper(), True)], w * 0.62 + 40
            cx = min(max(cx, radius + 60), FRAME_W - radius - 60)
            yield beat["start"], beat["end"], fx.word_frames(word, hot_fill=fx.WHITE, arc=(cx, top + w * 0.62, radius),
                                                             size=fx.fit_arc(word, radius, 150, "anton"), hot_font="anton", shadow=False)


def _captions(cues, styles, heads, colour):
    """Events of the bouncing captions: curved over the head on a shards beat, else on a line."""
    for cue in cues:
        i = cue["beat"]
        if styles[i] == "shards":
            cx, top, w = heads[i]["face"]
            radius = w * 0.62 + 95
            cx = min(max(cx, radius + 90), FRAME_W - radius - 90)  # the arc's ends stay inside the frame
            frames = fx.word_frames(cue["words"], hot_fill=fx.WHITE, arc=(cx, top + w * 0.62, radius),
                                    size=fx.fit_arc(cue["words"], radius, 84, "kalam"), hot_font="kalam")
        else:
            frames = fx.word_frames(cue["words"], hot_fill=(*colour, 255), y=cue["y"], size=fx.fit_line(cue["words"]))
        yield cue["start"], cue["end"], frames


def _when(spans: list[tuple[float, float]]) -> str:
    return "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in spans)


def _frames(numbers: list[int]) -> str:
    return "+".join(f"eq(n,{n})" for n in numbers)  # frame numbers, so a flash lasts exactly one frame


def _per_beat(values: list[tuple[float, float, float]]) -> str:
    """An FFmpeg expression for a position that changes per beat (off screen outside them)."""
    expr = "-4000"
    for a, b, v in reversed(values):
        expr = f"if(between(t,{a:.3f},{b:.3f}),{v:.1f},{expr})"
    return expr


def compose(take: Path, out: Path, work: Path, *, beats: list[dict[str, Any]], layouts: list[str],
            visuals: Path | None = None, matte: Path | None = None, heads: list[dict[str, Any] | None] | None = None,
            accent: str = "#ff2b3a") -> None:
    """One FFmpeg pass, back to front: the creator full / punched in / below the visual, the visuals on top or
    full screen; when the creator is cut out (`matte`, `heads` from beat_heads), the background wash, the turning
    star and the words behind them, then the creator again on top; then the bouncing captions, the face
    shards, a glow on the camera shots and a one-frame flash on cuts to the camera. The take's audio is copied;
    music and SFX are mixed afterwards."""
    duration = beats[-1]["end"]
    if visuals is None:
        layouts = [k if k == "zoom" else "face" for k in layouts]
    styles = plan_fx(beats, layouts, heads if matte else None)
    colour = fx.rgb(accent)
    spans = {k: [(b["start"], b["end"]) for b, kind in zip(beats, layouts) if kind == k] for k in ("zoom", "split", "card")}
    dressed = {k: [(b["start"], b["end"]) for b, st in zip(beats, styles) if st == k] for k in ("tall", "star", "shards")}
    shards = [(b, heads[i]["face"]) for i, (b, st) in enumerate(zip(beats, styles)) if st == "shards"]
    cut = any(styles)
    fg = {"face": bool(dressed["star"] or dressed["shards"]), "zoom": bool(dressed["tall"])}
    inputs: list[str] = []

    def add(*args: str) -> int:
        inputs.extend(args)
        return inputs.count("-i") - 1

    add("-i", str(take))
    half_h = FRAME_H - SPLIT_Y
    crops = {
        "face": f"crop='min(iw,ih*9/16)':ih",
        "zoom": f"crop='min(iw,ih*9/16)/{_ZOOM}':'ih/{_ZOOM}':'(iw-ow)/2':'(ih-oh)/3'",
        "half": (f"crop='min(iw,ih*{FRAME_W}/{half_h})/{_HALF_ZOOM}':'min(ih,iw*{half_h}/{FRAME_W})/{_HALF_ZOOM}'"
                 ":'(iw-ow)/2':'(ih-oh)/2'"),
    }
    shots = ["face"] + (["zoom"] if spans["zoom"] else []) + (["half"] if spans["split"] else [])
    fan = f"split={len(shots)}" + "".join(f"[s{k}]" for k in range(len(shots)))
    if cut:  # the matte rides along as alpha through every crop and push, then each shot is split in two
        graph = [f"[{add('-i', str(matte))}:v]fps=30,format=gray[mt]", f"[0:v]fps=30,{_GRADE}[gr]", f"[gr][mt]alphamerge,{fan}"]
    else:
        graph = [f"[0:v]fps=30,{_GRADE},{fan}"]
    faces = [(b["start"], b["end"]) for b, kind in zip(beats, layouts) if kind in ("face", "zoom")]
    z = "1+" + str(_PUSH) + "*(" + ("+".join(f"between(t,{a:.3f},{b:.3f})*(t-{a:.3f})/{max(0.1, b - a):.3f}" for a, b in faces) or "0") + ")"
    push = (f",scale=w='trunc({FRAME_W}*({z})/2)*2':h='trunc({FRAME_H}*({z})/2)*2':eval=frame"
            f",crop={FRAME_W}:{FRAME_H}:'(iw-{FRAME_W})/2':'(ih-{FRAME_H})/3'")
    for k, shot in enumerate(shots):
        h = half_h if shot == "half" else FRAME_H
        chain = f"[s{k}]{crops[shot]},scale={FRAME_W}:{h}{'' if shot == 'half' else push},setsar=1"
        if cut and fg.get(shot):
            graph.append(f"{chain},split[{shot}a][{shot}fx];[{shot}fx]format=yuva420p[{shot}fg]")  # keep the cutout's alpha
            chain = f"[{shot}a]"
        if cut:
            chain += ("" if chain.endswith("]") else ",") + "format=yuv420p"  # the base layer has no alpha
        if shot == "zoom" and dressed["tall"]:  # behind a tall word the room goes black and white
            chain += f",hue=s=0:enable='{_when(dressed['tall'])}',eq=brightness=-0.06:enable='{_when(dressed['tall'])}'"
        outs = [shot] + ([f"fs{j}" for j in range(3 * len(shards))] if shot == "face" else [])
        graph.append(chain + (f",split={len(outs)}" if len(outs) > 1 else "") + "".join(f"[{o}]" for o in outs))
    prev = "face"
    if spans["zoom"]:
        graph.append(f"[{prev}][zoom]overlay=0:0:enable='{_when(spans['zoom'])}'[v1]")
        prev = "v1"
    if spans["split"] or spans["card"]:
        graph.append(f"[{add('-i', str(visuals))}:v]fps=30,scale={FRAME_W}:{FRAME_H},setsar=1[vis]")
        graph.append(f"[{prev}][vis]overlay=0:0:enable='{_when(spans['split'] + spans['card'])}'[v2]")
        prev = "v2"
        if spans["split"]:
            graph.append(f"[{prev}][half]overlay=0:{SPLIT_Y}:enable='{_when(spans['split'])}'[v3]")
            prev = "v3"

    def layer(listing: Path, label: str) -> None:
        nonlocal prev
        graph.append(f"[{add('-f', 'concat', '-safe', '0', '-i', str(listing))}:v]fps=30,format=rgba[{label}]")
        graph.append(f"[{prev}][{label}]overlay=0:0:eof_action=pass[{label}o]")
        prev = f"{label}o"

    if cut:
        washes = {"star": fx.wash(colour, halftone=True), "shards": fx.wash(colour, halftone=False)}
        if fg["face"]:
            layer(fx.write_track([(b["start"], b["end"], [washes[st]]) for b, st in zip(beats, styles) if st in washes],
                                 duration, work, "wash"), "wash")
        if dressed["star"]:
            stars = [(b["start"], b["end"], heads[i]["face"]) for i, (b, st) in enumerate(zip(beats, styles)) if st == "star"]
            size = round(statistics.median(h[2] for *_ab, h in stars) * 2.3)
            fx.star(colour, size).save(work / "star.png")
            idx = add("-loop", "1", "-framerate", "30", "-t", f"{duration:.3f}", "-i", str(work / "star.png"))
            graph.append(f"[{idx}:v]format=rgba,rotate=a='t*0.5':c=none:ow='hypot(iw,ih)':oh=ow[star]")
            xs = _per_beat([(a, b, h[0]) for a, b, h in stars])
            ys = _per_beat([(a, b, h[1] + h[2] * 0.55) for a, b, h in stars])
            graph.append(f"[{prev}][star]overlay=x='{xs}-w/2':y='{ys}-h/2':enable='{_when(dressed['star'])}':eof_action=pass[stv]")
            prev = "stv"
        if dressed["tall"] or dressed["star"]:
            layer(fx.write_track(_behind_words(beats, styles, heads, colour), duration, work, "behind"), "behind")
        for shot, kinds in (("face", ("star", "shards")), ("zoom", ("tall",))):
            if fg[shot]:
                graph.append(f"[{prev}][{shot}fg]overlay=0:0:enable='{_when([sp for k in kinds for sp in dressed[k]])}'[{shot}top]")
                prev = f"{shot}top"
    cues = caption_cues(beats, layouts)
    if cues:
        layer(fx.write_track(_captions(cues, styles, heads, colour), duration, work, "cap"), "cap")
    if shards:
        for k, size in enumerate(_SHARD_S):
            fx.triangle(k, size).save(work / f"shard{k}.png")
            idx = add("-loop", "1", "-framerate", "30", "-t", f"{duration:.3f}", "-i", str(work / f"shard{k}.png"))
            graph.append(f"[{idx}:v]format=gray" + (f",split={len(shards)}" if len(shards) > 1 else "")
                         + "".join(f"[mk{k}_{j}]" for j in range(len(shards))))
        for j, (beat, head) in enumerate(shards):
            first = round(beat["start"] * 30) + 1  # right after the cut's flash
            last = min(round(beat["end"] * 30) - 1, first + int(_SHARD_HOLD * 30))
            for k, (c, cx, cy, x, y) in enumerate(shard_boxes(*head)):
                n, size = first + 2 * k, _SHARD_S[k]  # staggered, each opening on one white frame
                graph.append(f"[fs{3 * j + k}]crop={c}:{c}:{cx}:{cy},scale={size}:{size},"
                             f"lutrgb=r=maxval:g=maxval:b=maxval:enable='eq(n,{n})'[sh{j}{k}];[sh{j}{k}][mk{k}_{j}]alphamerge[sa{j}{k}]")
                graph.append(f"[{prev}][sa{j}{k}]overlay={x}:{y}:enable='between(n,{n},{last})'[vs{j}{k}]")
                prev = f"vs{j}{k}"
    if faces:  # highlights bloom a little on the camera shots
        hi = "'if(gt(val,185),val,0)'"
        graph.append(f"[{prev}]format=gbrp,split[ga][gb];[gb]lutrgb=r={hi}:g={hi}:b={hi},gblur=sigma=20[gc];"
                     f"[ga][gc]blend=all_mode=screen:all_opacity=0.3:enable='{_when(faces)}'[glow]")
        prev = "glow"
    cuts = [(round(b["start"] * 30), layouts[i]) for i, b in enumerate(beats) if i and layouts[i] != layouts[i - 1]]
    flashes = []
    if reds := [n for n, kind in cuts if kind == "zoom"]:  # the red channel inverted for one frame
        flashes.append(f"lutrgb=r=negval:enable='{_frames(reds)}'")
    if whites := [n for n, kind in cuts if kind == "face"]:
        lift = "'val+(maxval-val)*0.8'"
        flashes.append(f"lutrgb=r={lift}:g={lift}:b={lift}:enable='{_frames(whites)}'")
    if flashes:
        graph.append(f"[{prev}]{','.join(flashes)}[flash]")
        prev = "flash"
    graph.append(f"[{prev}]format=yuv420p[v]")
    _run([ffmpeg_bin(), "-v", "error", "-y", *inputs, "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "0:a?",
          "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-c:a", "copy", "-t", f"{duration:.3f}", str(out)],
         timeout=1800)


def mix_audio(video: Path, out: Path, work: Path, *, duration: float, changes: list[float],
              music: Path | None = None, sfx: Path | None = None) -> None:
    """The take's voice cleaned up, music ducked under it, a quiet whoosh on a few layout changes, loudness at -14 LUFS."""
    ffmpeg = ffmpeg_bin()
    voice = work / "voice.wav"
    _run([ffmpeg, "-v", "error", "-y", "-i", str(video), "-vn", "-af", _VOICE, "-ar", "48000", str(voice)], timeout=600)
    leveled = audio_mux.level_music_track(music, work / "music.wav", ffmpeg) if music else None
    tmp = out.with_name(".video.tmp.mp4")
    args = audio_mux.build_mux_args(video, voice, tmp, duration, audio_mux.AudioMixConfig(), music=leveled,
                                    sfx_cues=[(sfx, t) for t in audio_mux.sparse_cues(changes)] if sfx else None)
    try:
        _run([ffmpeg, "-v", "error", "-y", *args], timeout=900)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(out)
