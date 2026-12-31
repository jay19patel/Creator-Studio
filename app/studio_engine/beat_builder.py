"""Convert a ContentAsset script into animated explainer beats for Shorts."""

from __future__ import annotations

import json
import logging
import re
import textwrap
import zlib
from typing import Any

from app.config import get_settings
from app.llm import complete
from app.studio_engine.explainer import MOODS, VISUALS

logger = logging.getLogger(__name__)

_MAX_SAY = 360  # letters one beat speaks
_DARK_STYLES = frozenset({"sci_fi", "trading_breakdown"})
_NUMBER_RE = re.compile(r"(₹\s?[\d.,]+|\$\s?[\d.,]+|\b\d+(?:\.\d+)?%|\b\d+x\b|\b\d{2,}\b)", re.I)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+|\n+")
_COMMAND_RE = re.compile(r"(?:pip3?|npm|npx|python3?|git|docker|brew|curl|cd|uv)\s+(?:install|run|build|init|clone|pull|push|add|commit|-|\S+\.\w)", re.I)
_STEP_PREFIX_RE = re.compile(r"^\s*step\s+\w+\s*[,:.-]\s*", re.I)
_TRAILING_STOPWORDS = frozenset({"a", "an", "the", "to", "of", "in", "on", "for", "and", "or", "by", "with", "at", "from", "your", "this", "that",
                                 "ki", "ka", "ke", "ko", "se", "me", "mein", "ne", "hai", "hain", "aur", "toh", "par", "ek", "naam", "bhi"})


def _smart_truncate(text: str, limit: int) -> str:
    """Truncate text cleanly on a word boundary instead of chopping mid-word."""
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    cut = cleaned[:limit].rsplit(" ", 1)[0].strip(" ,;:-")
    return cut or cleaned[:limit].strip()


def theme_for_style(style: str) -> str:
    """Choose the Hello-Guys visual theme ('dark' or 'light') matching a script preset."""
    return "dark" if (style or "").strip().lower() in _DARK_STYLES else "light"


def _highlight_headline(text: str, max_words: int = 5) -> str:
    words = [w.strip(".,!?;:\"'") for w in text.split() if w.strip(".,!?;:\"'")]
    if not words:
        return "*Watch* this"
    clipped = words[:max_words]
    while len(clipped) > 2 and clipped[-1].lower() in _TRAILING_STOPWORDS:
        clipped.pop()
    clipped[-1] = f"*{clipped[-1]}*"
    return " ".join(clipped)


def _extract_bullets(text: str, limit: int = 4) -> list[str]:
    parts = [p.strip(" -•✓*1234567890.)") for p in _SENTENCE_SPLIT_RE.split(text) if p.strip()]
    return [_smart_truncate(p, 64) for p in parts[:limit] if p]


def _comment_word(say: str) -> str:
    """The word viewers are asked to comment ("Comment CODE to get it" -> "CODE"), "" when nobody asks."""
    m = re.search(r"\bcomment\s+(?:karo\s+)?['\"“‘]?([A-Za-z0-9_]{2,16})", say, re.I)
    return m.group(1).upper() if m else ""


def _pick_visual_for_chunk(chunk: str, *, style: str, index: int, total: int, title: str) -> tuple[dict[str, Any], str]:
    chunk = _STEP_PREFIX_RE.sub("", chunk) or chunk  # the graphic shows the step, not its number again
    lower = chunk.lower()
    if index == 0:
        num_match = _NUMBER_RE.search(chunk)
        if num_match:
            return {"type": "number", "lines": [num_match.group(1).strip(), _smart_truncate(title, 44) or "Key stat"]}, "dark"
        return {"type": "words", "lines": [_smart_truncate(w, 32) for w in _extract_bullets(chunk, 3)] or [_smart_truncate(title, 36)]}, "base"

    if index == total - 1 and (keyword := _comment_word(chunk)):  # only when the script asks for a comment
        return {"type": "comment", "lines": [keyword]}, "sky"

    if any(_COMMAND_RE.match(line) for line in _extract_bullets(chunk, 4)):  # a real command, not a sentence about one
        term_lines = ["# terminal"]
        for line in _extract_bullets(chunk, 4):
            prefix = "$ " if _COMMAND_RE.match(line) else ""
            term_lines.append(f"{prefix}{line[:54]}")
        return {"type": "terminal", "lines": term_lines}, "base"

    if " vs " in lower or "instead of" in lower or "don't" in lower or "avoid" in lower:
        return {"type": "checklist", "lines": [f"✕ {b}" for b in _extract_bullets(chunk, 4)]}, "base"

    num_match = _NUMBER_RE.search(chunk)
    if num_match and style in ("trading_breakdown", "news_breakdown"):
        return {"type": "number", "lines": [num_match.group(1).strip(), _smart_truncate(chunk, 48)]}, "dark"

    bullets = _extract_bullets(chunk, 4)
    if len(bullets) >= 2:
        items = [f"✓ {b[:52]}" for b in bullets]
        return {"type": "checklist", "lines": [f"# {style.replace('_', ' ').title() or 'Key points'}", *items]}, "base"

    # Plain lines: rotate the graphic from a start that depends on the title, so two videos do not share a layout.
    words = chunk.strip(" .!?।").split()
    size = max(1, -(-len(words) // 3))
    clauses = [c.strip() for c in re.split(r"[,;:]\s+", chunk.strip(" .!?।")) if c.strip()]
    parts = [_smart_truncate(c, 56) for c in clauses] if 2 <= len(clauses) <= 4 else [_smart_truncate(" ".join(words[i : i + size]).strip(" ,;:"), 56) for i in range(0, len(words), size)]
    kinds = ["question", "words", "flow"] if len(parts) > 1 else ["question"]
    kind = kinds[(zlib.crc32(title.encode()) + index) % len(kinds)]
    mood = ("base", "dark", "sky")[(zlib.crc32(title.encode()) // 7 + index) % 3]
    return {"type": kind, "lines": [_smart_truncate(chunk, 76), _smart_truncate(title, 32)] if kind == "question" else parts}, mood


def _build_beats_heuristic(title: str, script_text: str, style: str) -> list[dict[str, Any]]:
    # One beat per sentence, so each headline matches the file attached to that line (see scene_plan).
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(script_text) if s.strip()]
    if 1 < len(sentences) <= 12:
        return _beats_from_segments(title, sentences, style)
    raw_segments = [seg.strip() for seg in re.split(r"\n{2,}|\n(?=(?:hook|step|point|tip|cta|fix|problem)\b)", script_text, flags=re.I) if seg.strip()]
    if len(raw_segments) == 1:
        sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(script_text) if s.strip()]
        raw_segments = []
        buf: list[str] = []
        for sent in sentences:
            buf.append(sent)
            if len(" ".join(buf).split()) >= 16:
                raw_segments.append(" ".join(buf))
                buf = []
        if buf:
            raw_segments.append(" ".join(buf))

    if len(raw_segments) > 6:  # fewer, longer beats, but never more than a beat can say
        merged = [raw_segments[0]]
        goal = max(_MAX_SAY // 2, sum(map(len, raw_segments)) // 5)
        for seg in raw_segments[1:]:
            if len(merged[-1]) + len(seg) < min(goal, _MAX_SAY):
                merged[-1] += " " + seg
            else:
                merged.append(seg)
        raw_segments = merged

    if not raw_segments:
        raw_segments = [title or script_text[:120]]

    if len(raw_segments) == 1:
        raw_segments.append("Follow for more practical breakdowns and comment GUIDE to get the checklist.")
    return _beats_from_segments(title, raw_segments, style)


def _beats_from_segments(title: str, raw_segments: list[str], style: str) -> list[dict[str, Any]]:
    beats: list[dict[str, Any]] = []
    raw_segments = [piece for seg in raw_segments for piece in textwrap.wrap(" ".join(seg.split()), _MAX_SAY, break_on_hyphens=False)]
    total = len(raw_segments)
    for idx, chunk in enumerate(raw_segments):
        visual, mood = _pick_visual_for_chunk(chunk, style=style, index=idx, total=total, title=title)
        headline = title if idx == 0 else chunk
        beats.append(
            {
                "say": chunk,
                "title": _highlight_headline(headline, max_words=6),
                "visual": visual,
                "mood": mood,
            }
        )
    return beats


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    cleaned = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("LLM response did not contain a JSON object.")
    data = json.loads(cleaned[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("LLM JSON must be an object.")
    return data


def _visual_line(ln: Any) -> str:
    """Models sometimes send {"title": .., "sub": ..} for a line: join the values the way the visuals expect
    ("title | sub | BADGE") instead of printing the dict on screen."""
    if isinstance(ln, dict):
        ln = " | ".join(str(v).strip() for v in ln.values() if str(v).strip())
    # *word* pairs show as literal stars in most graphics; a lone leading "*" (selected row) is kept
    return re.sub(r"\*([^*]+)\*", r"\1", str(ln)).strip()


def _invents_number(beat: dict[str, Any]) -> bool:
    """A big-number graphic whose number is never spoken: models make them up even when told not to."""
    if beat["visual"]["type"] != "number":
        return False
    shown = re.findall(r"\d+", " ".join(beat["visual"]["lines"][:1]))
    return not shown or not set(shown) <= set(re.findall(r"\d+", beat["say"]))


def _invents_command(beat: dict[str, Any]) -> bool:
    """A terminal with something the script never says: a made-up command or package name must not be taught."""
    if beat["visual"]["type"] != "terminal":
        return False
    said = set(re.findall(r"\w+", beat["say"].lower()))
    shown = [ln for ln in beat["visual"]["lines"] if not ln.startswith("#")]
    return not shown or not set(re.findall(r"\w+", " ".join(shown).lower())) <= said


def _sanitize_beats(raw_beats: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_beats, list):
        return []
    cleaned: list[dict[str, Any]] = []
    for item in raw_beats[:12]:
        if not isinstance(item, dict):
            continue
        say = " ".join(str(item.get("say") or "").split())[:360]
        title = " ".join(str(item.get("title") or "").split())[:80]
        raw_vis = item.get("visual") if isinstance(item.get("visual"), dict) else {}
        vtype = str(raw_vis.get("type") or "none").strip().lower()
        lines = raw_vis.get("lines") if isinstance(raw_vis.get("lines"), list) else []
        mood = str(item.get("mood") or "base").strip().lower()
        if vtype == "comment":
            lines = [w] if (w := _comment_word(say)) else []
            vtype = vtype if lines else "none"
        if say:
            cleaned.append(
                {
                    "say": say,
                    "title": title or _highlight_headline(say),
                    "visual": {
                        "type": vtype if vtype in VISUALS else "none",
                        "lines": [t[:120] for t in map(_visual_line, lines) if t][:8],
                    },
                    "mood": mood if mood in MOODS else "base",
                }
            )
    return cleaned


def _vary_visuals(beats: list[dict[str, Any]], style: str) -> list[dict[str, Any]]:
    """Let the AI pick the headline and graphic of each beat. The spoken words never change: files are timed to them."""
    if not get_settings().llm_model:
        return beats
    guide = "\n".join(f"- {key}: {desc}" for key, (_, desc) in VISUALS.items() if key != "brand")
    try:
        raw = complete(
            "Pick the on-screen graphic for each numbered line of a 9:16 YouTube Short. Use the language of the line, use at "
            "least 3 different types, and never invent numbers.\n"
            'Reply with only JSON: {"beats": [{"title": "max 6 words with *highlight*", "visual": {"type": "...", "lines": '
            f'["..."]}}, "mood": "base|sky|dark"}}]}}, one per line, in order.\nTypes:\n{guide}\nStyle: {style}\n\n'
            + "\n".join(f"{i + 1}. {b['say']}" for i, b in enumerate(beats)),
            max_tokens=max(1500, 160 * len(beats)), timeout=max(90, 8 * len(beats)),
        )
        picked = _extract_json_object(raw).get("beats")
        if not isinstance(picked, list) or len(picked) != len(beats):
            raise ValueError("wrong number of beats")
    except Exception:
        logger.info("beat_visuals_unavailable_using_rules", exc_info=True)
        return beats
    out = []
    for beat, choice in zip(beats, picked):
        clean = _sanitize_beats([{**(choice if isinstance(choice, dict) else {}), "say": beat["say"]}])
        out.append(clean[0] if clean and clean[0]["visual"]["type"] != "none" and not _invents_number(clean[0]) and not _invents_command(clean[0]) else beat)
    return out


def beats_for_lines(title: str, lines: list[str], *, style: str = "explainer") -> list[dict[str, Any]]:
    """One beat per line exactly as given (already timed elsewhere, e.g. in a facecam take); the AI picks each graphic."""
    return _vary_visuals(_beats_from_segments(title, lines, style), style)


def build_short_beats(title: str, script_text: str, *, style: str = "explainer") -> tuple[str, list[dict[str, Any]]]:
    """Build `(topic, beats)` for a 9:16 Short: one beat per sentence in the script's own words, so the video says
    what the user wrote and Asset library files can be timed to their line. The AI only picks each graphic."""
    topic = " ".join((title or "Creator Short").split()[:3]).strip() or "short"
    return topic, _vary_visuals(_build_beats_heuristic(title, script_text, style), style)
