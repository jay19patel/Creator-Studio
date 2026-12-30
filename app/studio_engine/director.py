"""The Director: reads a script and decides how to shoot it.

It suggests AI video or facecam (the user always chooses), picks a style and the look that fits
it, selects default files from the Asset library, and for facecam writes a short
acting cue for every line. Everything is kept in ContentAsset.scene_media under "director" and scene["cue"],
beside the scene plan, so one saved plan drives the whole video.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from sqlalchemy.orm import Session

from app import asset_library
from app.llm import complete, extract_json
from app.models import ContentAsset, MediaAsset
from app.studio_engine import scene_plan
from app.styles import SCRIPT_VIDEO_STYLES

logger = logging.getLogger(__name__)

FORMATS = {"ai_video": "script", "facecam": "facecam_recording"}  # the user's choice -> ContentAsset.source_type

# Colours, headline font and scene motion of an AI video. `styles` = the content it suits; every style has several.
LOOKS: dict[str, dict[str, Any]] = {
    "clean_blue": {"label": "Clean blue", "theme": "light", "accent": "#2f6bff", "bg": ["#f3f4fb", "#e7eefb"], "deep": "#101a44", "font": "sans", "motion": "blur", "styles": ("explainer", "tutorial", "news_breakdown")},
    "warm_paper": {"label": "Warm paper", "theme": "light", "accent": "#c8431c", "bg": ["#fff8ec", "#fbe6cd"], "deep": "#3d160a", "font": "serif", "motion": "rise", "styles": ("explainer", "listicle", "news_breakdown")},
    "fresh_mint": {"label": "Fresh mint", "theme": "light", "accent": "#0b7f5b", "bg": ["#f0fbf5", "#d3f1e2"], "deep": "#06301f", "font": "sans", "motion": "slide", "styles": ("tutorial", "listicle", "explainer")},
    "bold_pink": {"label": "Bold pink", "theme": "light", "accent": "#c81d6b", "bg": ["#fff1f7", "#ffd6e7"], "deep": "#3f0720", "font": "sans", "motion": "zoom", "styles": ("listicle", "explainer")},
    "headline_red": {"label": "Headline red", "theme": "light", "accent": "#c4161c", "bg": ["#ffffff", "#ececec"], "deep": "#2b0506", "font": "serif", "motion": "slide", "styles": ("news_breakdown", "listicle")},
    "terminal_green": {"label": "Terminal green", "theme": "dark", "accent": "#2fd67b", "bg": ["#07110c", "#0c1f15"], "deep": "#0a3a22", "font": "mono", "motion": "rise", "styles": ("tutorial", "sci_fi", "trading_breakdown")},
    "trading_gold": {"label": "Trading gold", "theme": "dark", "accent": "#f2b632", "bg": ["#110d05", "#231a08"], "deep": "#4a3408", "font": "sans", "motion": "slide", "styles": ("trading_breakdown", "news_breakdown")},
    "night_blue": {"label": "Night blue", "theme": "dark", "accent": "#5b9bff", "bg": ["#070a14", "#0e1730"], "deep": "#17306e", "font": "sans", "motion": "blur", "styles": ("trading_breakdown", "sci_fi", "tutorial")},
    "neon_violet": {"label": "Neon violet", "theme": "dark", "accent": "#b98aff", "bg": ["#0d0716", "#1c0f33"], "deep": "#3d1c78", "font": "mono", "motion": "zoom", "styles": ("sci_fi", "trading_breakdown")},
    # fx = an extra animation layer in runtime.js: tempo = flash cuts, star, arc kicker, bouncing letters; glow = typed narration, dust, HUD;
    # marker = textured rooms, neon captions, highlighted notes, turning icon; iso = neon 3D diagrams. `hot` = the caption colour.
    "tempo_red": {"label": "Tempo red", "theme": "dark", "accent": "#ff2b3a", "bg": ["#0d0304", "#1c0507"], "deep": "#4a0610", "font": "display", "motion": "zoom", "fx": "tempo", "styles": ("listicle", "news_breakdown", "explainer")},
    "glow_green": {"label": "Glow green", "theme": "dark", "accent": "#33f08a", "bg": ["#010302", "#03120a"], "deep": "#063a20", "font": "sans", "motion": "blur", "fx": "glow", "styles": ("tutorial", "explainer", "sci_fi")},
    "neon_marker": {"label": "Neon marker", "theme": "dark", "accent": "#e4ff2e", "bg": ["#15171a", "#0a0b0c"], "deep": "#1d2526", "font": "sans", "motion": "punch", "fx": "marker", "styles": tuple(s for s in SCRIPT_VIDEO_STYLES if s != "tutorial")},
    "iso_tutorial": {"label": "3D tutorial", "theme": "dark", "accent": "#2f9bff", "hot": "#ffd23f", "bg": ["#071a33", "#04050f"], "deep": "#0b2a55", "font": "sans", "motion": "punch", "fx": "iso", "styles": ("tutorial",)},
}

_STYLE_WORDS = (  # first match wins
    ("trading_breakdown", {"trade", "trader", "traders", "trading", "nifty", "stock", "stocks", "option", "options", "sensex", "candle", "loss", "profit"}),
    ("tutorial", {"python", "code", "install", "terminal", "click", "error", "setup", "command", "settings", "step"}),
    ("news_breakdown", {"today", "announced", "launch", "launched", "news", "update", "breaking", "report"}),
    ("sci_fi", {"ai", "robot", "robots", "space", "future", "mars", "quantum"}),
    ("listicle", {"tips", "mistakes", "reasons", "rules", "rule", "ways", "things", "tareeke", "galti"}),
)
_PERSONAL = {"i", "me", "my", "mine", "main", "mera", "meri", "mujhe", "maine", "hu", "hun", "hoon", "honestly"}


def _plan(asset: ContentAsset) -> dict[str, Any]:
    plan = scene_plan.load_plan(asset) or {}
    plan.pop("stale", None)
    return plan


def info(asset: ContentAsset) -> dict[str, Any]:
    """What the Director decided for this video ({} if it was never directed). The format always follows
    the video's own type, which the Script page or the Planner may have switched after the Director chose."""
    d = _plan(asset).get("director") or {}
    if d.get("format") and FORMATS.get(d["format"]) != asset.source_type:
        d = {**d, "format": next((k for k, v in FORMATS.items() if v == asset.source_type), "")}
    return d


def _save(db: Session, asset: ContentAsset, plan: dict[str, Any]) -> None:
    asset.scene_media = json.dumps(plan)
    db.commit()


# ------------------------------------------------------------------ reading the script

def rule_analysis(title: str, script: str) -> dict[str, str]:
    """Used when no AI model answers."""
    words = [w.strip(".,!?;:'\"()").lower() for w in f"{title} {script}".split()]
    style = next((s for s, keys in _STYLE_WORDS if keys & set(words)), "explainer")
    personal = sum(w in _PERSONAL for w in words) >= max(3, len(words) * 0.03)
    if personal:
        return {"style": style, "recommended": "facecam", "reason": "The script talks about you, so viewers will trust it more from your own face.", "tone": "Warm, happy and honest, like a friend"}
    return {"style": style, "recommended": "ai_video", "reason": "The script explains facts, so clear graphics can carry it.", "tone": "Warm, happy and clear, like a friendly teacher"}


def analyse(title: str, script: str) -> dict[str, str]:
    rules = rule_analysis(title, script)
    try:
        data = extract_json(complete(
            "You are the director of a YouTube Shorts channel. Read this script and decide how to shoot it.\n"
            f"Styles: {'; '.join(f'{k} = {d}' for k, d in SCRIPT_VIDEO_STYLES.items())}\n"
            "Formats: ai_video = voice-over with animated graphics; facecam = the creator speaks to the camera.\n"
            'Reply with only JSON: {"style": one style key, "recommended": "ai_video" or "facecam", '
            '"reason": one short simple sentence, "tone": how the voice should feel, under 8 words}.\n'
            "The voice always teaches: warm, happy and clear, like a friendly teacher, never a flat announcer.\n\n"
            f"Title: {title}\nScript:\n{script[:3000]}",
            max_tokens=200, timeout=60,
        ))
    except Exception:
        logger.info("director_ai_unavailable_using_rules", exc_info=True)
        return rules
    if not isinstance(data, dict):
        return rules
    return {
        "style": data.get("style") if data.get("style") in SCRIPT_VIDEO_STYLES else rules["style"],
        "recommended": data.get("recommended") if data.get("recommended") in FORMATS else rules["recommended"],
        "reason": str(data.get("reason") or rules["reason"])[:200],
        "tone": str(data.get("tone") or rules["tone"])[:80],
    }


def pick_look(style: str) -> str:
    """The default look: tutorials get the 3D diagrams, everything else the neon marker. The other looks are the
    user's to choose; videos in a row still differ, because the rooms and graphics follow the script."""
    return "iso_tutorial" if style == "tutorial" else "neon_marker"


# ------------------------------------------------------------------ acting cues for facecam

def rule_cues(lines: list[str]) -> list[dict[str, str]]:
    middle = (
        {"pose": "Lean in a little", "voice": "Slower, make it clear"},
        {"pose": "Open your hands", "voice": "Normal and friendly"},
        {"pose": "Small nod", "voice": "Confident"},
        {"pose": "Turn your shoulders slightly", "voice": "A bit faster"},
    )
    out = []
    for i, line in enumerate(lines):
        if i == 0:
            cue = {"pose": "Look straight into the lens, eyebrows up", "voice": "Strong and fast, this is the hook"}
        elif i == len(lines) - 1:
            cue = {"pose": "Smile and point down", "voice": "Warm, then hold still for 2 seconds"}
        elif "?" in line:
            cue = {"pose": "Tilt your head", "voice": "Ask it, then pause for 1 second"}
        elif re.search(r"\d", line):
            cue = {"pose": "Show the number with your fingers", "voice": "Say the number slowly"}
        else:
            cue = middle[i % len(middle)]
        out.append(dict(cue))
    return out


def cues_for(lines: list[str], tone: str) -> list[dict[str, str]]:
    rules = rule_cues(lines)
    try:
        data = extract_json(complete(
            "You direct a creator who reads this script to a phone camera, head and shoulders in frame. For every numbered "
            "line give one pose or gesture and how to say it. Simple English, at most 8 words each, vary them, no props. "
            f"Overall tone: {tone}.\n"
            'Reply with only a JSON array, one object per line, in order: [{"pose": "...", "voice": "..."}].\n\n'
            + "\n".join(f"{i + 1}. {line}" for i, line in enumerate(lines)),
            max_tokens=900, timeout=90,
        ))
        if not isinstance(data, list) or len(data) != len(lines):
            raise ValueError("wrong number of cues")
    except Exception:
        logger.info("director_cues_unavailable_using_rules", exc_info=True)
        return rules
    return [
        {k: str(d.get(k) or rule[k])[:90] for k in ("pose", "voice")} if isinstance(d, dict) else rule
        for d, rule in zip(data, rules)
    ]


# ------------------------------------------------------------------ actions

def prepare(db: Session, asset: ContentAsset) -> None:
    """Read the script and save the Director's suggestion. Run again after the script changes: the chosen
    format and the user's own picks stay."""
    script = (asset.script_text or "").strip()
    if not script:
        raise ValueError("Write the script first.")
    title, fmt = asset.title, info(asset).get("format")
    db.commit()  # the AI can take a minute; do not hold the database meanwhile
    found = analyse(title, script)
    plan = _plan(asset)
    old = plan.get("director") or {}
    asset.style = asset.style or found["style"]
    plan.setdefault("scenes", [])
    plan["director"] = {**old, "recommended": found["recommended"], "reason": found["reason"], "tone": found["tone"],
                        "look": old.get("look") or pick_look(asset.style)}
    _save(db, asset, plan)
    if fmt:
        choose(db, asset, fmt)


def choose(db: Session, asset: ContentAsset, fmt: str) -> None:
    """The user's choice. Plans what every line shows and selects library files and music as defaults."""
    if fmt not in FORMATS:
        raise ValueError("Choose AI video or Facecam.")
    if not (asset.script_text or "").strip():
        raise ValueError("Write the script first.")
    if not info(asset):
        prepare(db, asset)
    if asset.source_type != FORMATS[fmt]:
        asset.source_type, asset.target_output = FORMATS[fmt], ""
        asset.output_path, asset.status, asset.approved_at = "", "draft", None  # the old video is not this format
    db.commit()
    plan = scene_plan.build_plan(db, asset, keep=scene_plan.load_plan(asset))
    director = {**plan["director"], "format": fmt}
    if "music_id" not in director:
        track = asset_library.pick(db, asset.owner_id, "music", f"{asset.style} {asset.title} {asset.script_text[:300]}")
        director["music_id"] = track.id if track else None
    plan["director"] = director
    if fmt == "facecam":
        db.commit()
        for scene, cue in zip(plan["scenes"], cues_for([s["text"] for s in plan["scenes"]], director["tone"])):
            scene["cue"] = cue
    _save(db, asset, plan)


def update(db: Session, asset: ContentAsset, *, look: str | None = None, style: str | None = None, music_id: int | None = None) -> None:
    """Change a default. `music_id` 0 means no music."""
    plan = _plan(asset)
    if not plan.get("director"):
        raise ValueError("Open Edit look and music for this script first.")
    if look is not None:
        if look not in LOOKS:
            raise ValueError("Unknown look.")
        plan["director"]["look"] = look
    if style is not None:
        if style not in SCRIPT_VIDEO_STYLES:
            raise ValueError("Unknown style.")
        asset.style = style
    if music_id is not None:
        track = db.get(MediaAsset, music_id) if music_id else None
        if music_id and (track is None or track.owner_id != asset.owner_id or track.kind != "music"):
            raise ValueError("Music not found.")
        plan["director"]["music_id"] = music_id
    _save(db, asset, plan)


# ------------------------------------------------------------------ read by the renders

def look_for(db: Session, asset: ContentAsset) -> dict[str, Any]:
    """The look to render with. Videos made without the Director get one too, and it is saved."""
    key = info(asset).get("look")
    if key not in LOOKS:
        key = pick_look(asset.style)
        plan = _plan(asset)
        plan.setdefault("scenes", [])
        plan["director"] = {**(plan.get("director") or {}), "look": key}
        _save(db, asset, plan)
    return LOOKS[key]


def music_for(db: Session, asset: ContentAsset) -> tuple[bool, MediaAsset | None]:
    """(decided, track). decided is False when nobody chose, so the render may rotate the library itself."""
    music_id = info(asset).get("music_id")
    if music_id is None:
        return False, None
    track = db.get(MediaAsset, music_id) if music_id else None
    return (True, track) if track or not music_id else (False, None)  # a deleted track falls back to rotation


def teleprompter_lines(asset: ContentAsset) -> list[dict[str, str]]:
    """Each line to read with its acting cue. A script that was never directed still gets the simple cues."""
    lines = scene_plan.script_lines(asset.script_text)
    saved = {s["text"]: s["cue"] for s in _plan(asset).get("scenes", []) if s.get("cue")}
    return [{"text": line, **(saved.get(line) or cue)} for line, cue in zip(lines, rule_cues(lines))]


def brief(db: Session, asset: ContentAsset) -> dict[str, Any]:
    """Everything the Director page shows."""
    d = info(asset)
    decided, track = music_for(db, asset)
    tracks = asset_library.candidates(db, asset.owner_id, "music")
    return {
        "directed": bool(d), "format": d.get("format", ""), "recommended": d.get("recommended", ""),
        "reason": d.get("reason", ""), "tone": d.get("tone", ""), "style": asset.style, "styles": SCRIPT_VIDEO_STYLES,
        "look": d.get("look", ""),
        "looks": [{"key": k, "label": v["label"], "accent": v["accent"], "bg": v["bg"], "fits": asset.style in v["styles"]} for k, v in LOOKS.items()],
        "music_id": track.id if track else 0 if decided else None,
        "music_rights_ok": track is None or track.rights_confirmed,
        "music": [{"id": t.id, "title": t.title} for t in tracks],
        "lines": teleprompter_lines(asset),
        "stale": bool(d.get("format")) and (scene_plan.load_plan(asset) or {}).get("stale", False),
    }
