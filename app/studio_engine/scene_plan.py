"""Per-line visual plan for a script: which lines should show B-roll, an image or a face clip, what to
show, and which Asset library file fills each one.

The plan lives in ContentAsset.scene_media. Renders overlay the attached files at the moment that line
is spoken (located in the narration or facecam transcript word timings), so the same plan works for AI
videos and facecam recordings. Lines with nothing attached keep the normal animated visual.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app import asset_library
from app.llm import complete, extract_json
from app.models import ContentAsset, MediaAsset
from app.studio_engine.narrator import split_sentences

logger = logging.getLogger(__name__)

NEEDS: dict[str, str] = {
    "none": "Animated text (no file needed)",
    "broll": "B-roll video",
    "image": "Image / screenshot",
    "face": "Face clip (you on camera)",
}
_IMAGE_WORDS = {"screen", "screenshot", "chart", "graph", "app", "dashboard", "code", "table", "price", "settings",
                "website", "page", "button", "terminal", "logo", "photo", "picture"}
_BROLL_WORDS = {"market", "city", "people", "office", "street", "world", "money", "phone", "laptop", "traffic",
                "crowd", "travel", "food", "cash", "factory", "nature", "watch"}
_FACE_WORDS = {"i", "me", "my", "mine", "honestly", "personally", "main", "mera", "mujhe", "hu"}


def is_facecam(asset: ContentAsset) -> bool:
    return asset.source_type == "facecam_recording" or asset.target_output == "facecam"


def script_lines(script: str) -> list[str]:
    return [text for text, _pause in split_sentences([script or ""])]


def script_hash(script: str) -> str:
    return hashlib.sha1((script or "").strip().encode("utf-8")).hexdigest()[:12]


def _words(text: str) -> set[str]:
    return {w.strip(".,!?;:'\"()").lower() for w in text.split()}


def rule_needs(lines: list[str], facecam: bool) -> list[dict[str, str]]:
    """Keyword rules, used when no AI model answers. Leaves most lines as plain animated text."""
    out = []
    for line in lines:
        words = _words(line)
        need = "none"
        if words & _IMAGE_WORDS:
            need = "image"
        elif words & _BROLL_WORDS:
            need = "broll"
        elif not facecam and len(words & _FACE_WORDS) >= 2:
            need = "face"
        out.append({"need": need, "hint": line[:90] if need != "none" else ""})
    return out


def ai_needs(lines: list[str], facecam: bool) -> list[dict[str, str]]:
    allowed = "none | broll | image" if facecam else "none | broll | image | face"
    numbered = "\n".join(f"{i + 1}. {line}" for i, line in enumerate(lines))
    raw = complete(
        "You plan the visuals for a vertical YouTube Short. For each numbered line of the spoken script, decide what "
        f"should be on screen: one of {allowed}. 'broll' = real footage, 'image' = a photo, chart or app screenshot, "
        + ("" if facecam else "'face' = the creator talking to camera, ")
        + "'none' = the default animated text. Use a file only where it really helps (about one line in three). "
        "For each line that needs a file, write a short hint of exactly what to show.\n"
        'Reply with only a JSON array, one object per line, in order: [{"need": "...", "hint": "..."}].\n\n' + numbered,
        max_tokens=900, timeout=120,
    )
    data = extract_json(raw)
    valid = {"none", "broll", "image"} | (set() if facecam else {"face"})
    if not isinstance(data, list) or len(data) != len(lines):
        raise ValueError("Model returned a plan of the wrong length.")
    return [
        {"need": d.get("need") if d.get("need") in valid else "none", "hint": str(d.get("hint") or "")[:120]}
        for d in (x if isinstance(x, dict) else {} for x in data)
    ]


def build_plan(db: Session, asset: ContentAsset, *, use_ai: bool = True, keep: dict | None = None) -> dict[str, Any]:
    """Plan every line, then fill each need from the Asset library (tag match only, no random picks).
    Choices the user already made for an unchanged line are kept."""
    lines = script_lines(asset.script_text)
    facecam = is_facecam(asset)
    planned_by = "rules"
    needs = rule_needs(lines, facecam)
    if use_ai and lines:
        db.commit()  # do not hold the database while the AI thinks
        try:
            needs, planned_by = ai_needs(lines, facecam), "ai"
        except Exception:
            logger.info("scene_plan_ai_unavailable_using_rules", exc_info=True)
    previous = {s["text"]: s for s in (keep or {}).get("scenes", [])}
    used: set[int] = set()
    scenes = []
    for line, need in zip(lines, needs):
        scene = {"text": line, "need": need["need"], "hint": need["hint"], "asset_id": None}
        old = previous.get(line)
        if old and old.get("cue"):
            scene["cue"] = old["cue"]
        if old and old.get("manual"):
            scene.update(need=old["need"], hint=old.get("hint", ""), asset_id=old.get("asset_id"), manual=True)
        elif scene["need"] != "none":
            match = asset_library.pick(db, asset.owner_id, scene["need"], f"{line} {scene['hint']}", require_match=True, exclude=used)
            scene["asset_id"] = match.id if match else None
        if scene["asset_id"]:
            used.add(scene["asset_id"])
        scenes.append(scene)
    plan = {"script_hash": script_hash(asset.script_text), "planned_by": planned_by, "scenes": scenes}
    if (keep or {}).get("director"):
        plan["director"] = keep["director"]  # see director.py
    asset.scene_media = json.dumps(plan)
    db.commit()
    return plan


def load_plan(asset: ContentAsset) -> dict[str, Any] | None:
    try:
        plan = json.loads(asset.scene_media) if asset.scene_media else None
    except ValueError:
        return None
    if plan is not None:
        plan["stale"] = plan.get("script_hash") != script_hash(asset.script_text)
    return plan


def describe(db: Session, plan: dict[str, Any] | None) -> dict[str, Any]:
    """Plan + attached file details + a plain list of what the user still has to upload."""
    if not plan:
        return {"scenes": [], "missing": [], "rights_pending": [], "attached": 0, "stale": False, "planned_by": ""}
    ids = {s["asset_id"] for s in plan["scenes"] if s.get("asset_id")}
    files = {a.id: a for a in db.query(MediaAsset).filter(MediaAsset.id.in_(ids))} if ids else {}
    scenes, missing, rights = [], [], []
    for i, s in enumerate(plan["scenes"]):
        a = files.get(s.get("asset_id"))
        ok = a is not None and Path(a.file_path).is_file()
        scenes.append({**s, "index": i, "need_label": NEEDS.get(s["need"], s["need"]),
                       "asset": asset_library.asset_to_dict(a) if ok else None})
        if s["need"] != "none" and not ok:
            missing.append({"index": i, "need": s["need"], "need_label": NEEDS[s["need"]], "hint": s.get("hint") or s["text"]})
        if ok and not a.rights_confirmed:
            rights.append({"index": i, "asset_id": a.id, "title": a.title})
    return {"scenes": scenes, "missing": missing, "rights_pending": rights,
            "attached": sum(1 for s in scenes if s["asset"]), "stale": plan.get("stale", False),
            "planned_by": plan.get("planned_by", "")}


def attached_media(db: Session, asset: ContentAsset) -> list[dict[str, Any]]:
    """[{text, path, media ("image"|"video"), full}] for every line with a usable file attached."""
    plan = load_plan(asset)
    if not plan:
        return []
    out = []
    for s in plan["scenes"]:
        a = db.get(MediaAsset, s["asset_id"]) if s.get("asset_id") else None
        if a is None or not Path(a.file_path).is_file():
            continue
        out.append({"text": s["text"], "path": a.file_path, "media": "image" if a.kind in ("image", "logo") else "video",
                    "full": a.kind == "face" or is_facecam(asset), "asset": a})
    return out


def _norm(word: str) -> str:
    return "".join(ch for ch in str(word).lower() if ch.isalnum())


def locate(text: str, words: list[list[Any]], start_from: float = 0.0) -> tuple[float, float] | None:
    """When `text` is spoken, from word timings [[word, start, end], ...] (TTS boundaries or Whisper)."""
    tokens = [t for t in (_norm(w) for w in text.split()) if t]
    seq = [(n, float(w[1]), float(w[2])) for w in words if (n := _norm(w[0]))]
    if not tokens or not seq:
        return None
    head = tokens[:6]
    best_score, best_i = 0, -1
    for i, (_w, start, _end) in enumerate(seq):
        if start < start_from - 0.01:
            continue
        score = sum(1 for k, t in enumerate(head) if i + k < len(seq) and seq[i + k][0] == t)
        if score > best_score:
            best_score, best_i = score, i
    if best_i < 0 or best_score < min(2, len(head)):
        return None
    j = min(len(seq) - 1, best_i + len(tokens) - 1)
    return seq[best_i][1], max(seq[j][2], seq[best_i][1] + 1.5)


def timed_overlays(media: list[dict[str, Any]], words: list[list[Any]]) -> list[dict[str, Any]]:
    """Give each attached file the start/end of its line; lines that can't be found are skipped."""
    out, cursor = [], 0.0
    for m in media:
        span = locate(m["text"], words, cursor)
        if span is None:
            logger.info("scene_media_line_not_found", extra={"line": m["text"][:60]})
            continue
        out.append({**m, "start": round(span[0], 3), "end": round(span[1], 3)})
        cursor = span[1]
    return out
