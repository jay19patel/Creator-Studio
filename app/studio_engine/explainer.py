"""Shorts HTML/GSAP explainer scene builder ported from Hello-Guys Creative Studio.

Turns structured beats ({"say", "title", "visual": {"type", "lines"}, "mood"}) into a
self-contained HyperFrames project (index.html + runtime.js + style.css + fonts + gsap.min.js)
ready to render a crisp 1080x1920 30fps vertical Short.
"""

from __future__ import annotations

import json
import re
import shutil
import unicodedata
from pathlib import Path
from typing import Any

EXPLAINER_DIR = Path(__file__).resolve().parent / "explainer"
SIZES: dict[str, tuple[int, int]] = {"short": (1080, 1920)}
MOODS = ("base", "sky", "dark")
THEMES = ("light", "dark")

VISUALS: dict[str, tuple[str, str]] = {
    "none": ("Headline only", "No visual: the headline fills the screen."),
    "terminal": ("Terminal", "# window title (optional), then lines; $ prefix = typed command."),
    "question": ("Question card", "line 1: the question; line 2 (optional): small label."),
    "checklist": ("Checklist", "# title (optional); one item per line: ✓ good, ✕ bad, - neutral."),
    "status": ("AI working + steps", "line 1: status; then steps; = badge at the end."),
    "compare": ("Compare two sides", "line 1: Left | Right; then rows: left | right."),
    "flow": ("Flow diagram", "2-4 boxes (one per line); ! failure note."),
    "number": ("Big number", "line 1: number (! prefix = bad); line 2: label."),
    "grid": ("Dot grid", "line 1: total | marked; line 2: label."),
    "table": ("Table / key-value", "# title (optional); rows: key | value; * highlights."),
    "messages": ("Notifications", "cards: title | sub | BADGE; ! prefix = alert."),
    "comment": ("Comment CTA", "line 1: keyword viewers should comment."),
    "words": ("Rotating words", "one short punchy line per line."),
    "file": ("File card", "line 1: filename; following lines: short snippet."),
    "menu": ("Dropdown / picker", "options: title | sub | new; * prefix = selected."),
    "brand": ("Logo reveal", "line 1: channel name; line 2: tagline."),
}


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.split("|")]


def _lines(raw: Any) -> list[str]:
    if isinstance(raw, str):
        raw = raw.splitlines()
    return [" ".join(str(item).split())[:140] for item in (raw or []) if str(item).strip()][:12]


def _parse_int(raw: str) -> int | None:
    cleaned = re.sub(r"[^\d.]", "", raw)
    if not cleaned:
        return None
    try:
        return int(float(cleaned))
    except ValueError:
        return None


def _parse_simple_visual(vtype: str, title: str, lines: list[str]) -> dict[str, Any] | None:
    base: dict[str, Any] = {"type": vtype}
    if vtype == "question":
        return base | {"text": lines[0], "label": lines[1] if len(lines) > 1 else ""} if lines else None
    if vtype == "comment":
        text = (lines[0] if lines else "").strip("\"'“”") or "INFO"
        return base | {"text": text[:24]}
    if vtype == "words":
        return base | {"items": lines[:6]} if lines else None
    if vtype == "file":
        return base | {"title": (lines[0] if lines else title) or "notes.py", "lines": lines[1:7]}
    if vtype == "brand":
        return base | {"name": lines[0] if lines else "", "tagline": lines[1] if len(lines) > 1 else ""}
    if vtype == "number":
        if not lines or not re.search(r"\d", lines[0]):
            return None
        return base | {"value": lines[0].lstrip("! ").strip()[:12], "label": lines[1] if len(lines) > 1 else "", "bad": lines[0].startswith("!")}
    if vtype == "grid":
        if not lines:
            return None
        nums = [_parse_int(cell) for cell in _cells(lines[0])]
        if len(nums) < 2 or not nums[0] or nums[1] is None:
            return None
        return base | {"total": min(1000, nums[0]), "marked": min(nums[0], nums[1]), "label": lines[1] if len(lines) > 1 else ""}
    return None


def _parse_list_visual(vtype: str, title: str, lines: list[str]) -> dict[str, Any] | None:
    base: dict[str, Any] = {"type": vtype}
    if vtype == "terminal":
        rows = [{"cmd": ln.startswith("$"), "text": ln.lstrip("$ ").strip() if ln.startswith("$") else ln} for ln in lines[:8]]
        return base | {"path": title or "~", "lines": rows} if rows else None
    if vtype == "checklist":
        items = []
        for ln in lines[:6]:
            mark, text = "ok", ln
            if ln[:1] in "✓✔+":
                text = ln[1:].strip()
            elif ln[:1] in "✕✗×" or ln[:2].lower() == "x ":
                mark, text = "bad", ln[1:].strip()
            elif ln[:1] in "-•":
                mark, text = "dot", ln[1:].strip()
            if text:
                items.append({"mark": mark, "text": text})
        return base | {"title": title, "items": items} if items else None
    if vtype == "status":
        if not lines:
            return None
        done = next((ln[1:].strip() for ln in lines[1:] if ln.startswith("=")), "")
        return base | {"text": lines[0], "items": [ln for ln in lines[1:] if not ln.startswith("=")][:5], "done": done}
    if vtype == "compare":
        if not lines:
            return None
        head = _cells(lines[0]) + ["", ""]
        rows = [_cells(ln) + [""] for ln in lines[1:6]]
        return base | {
            "left": head[0] or "Before",
            "right": head[1] or "After",
            "left_items": [r[0] for r in rows if r[0]],
            "right_items": [r[1] for r in rows if r[1]],
        }
    if vtype == "flow":
        nodes = [ln for ln in lines if not ln.startswith("!")][:4]
        fail = next((ln[1:].strip() for ln in lines if ln.startswith("!")), "")
        return base | {"nodes": nodes, "fail": fail} if len(nodes) >= 2 else None
    if vtype == "table":
        rows = []
        for ln in lines[:6]:
            is_hit = ln.startswith("*")
            key, *vals = _cells(ln.lstrip("* "))
            rows.append({"k": key, "v": vals[0] if vals else "", "hit": is_hit})
        return base | {"title": title, "rows": rows} if rows else None
    if vtype == "messages":
        items = []
        for ln in lines[:4]:
            is_alert = ln.startswith("!")
            cols = _cells(ln.lstrip("! ")) + ["", ""]
            items.append({"title": cols[0], "sub": cols[1], "badge": cols[2][:16], "alert": is_alert})
        return base | {"items": items} if items else None
    if vtype == "menu":
        items = []
        for ln in lines[:5]:
            is_sel = ln.startswith("*")
            cols = _cells(ln.lstrip("* ")) + ["", ""]
            items.append({"title": cols[0], "sub": cols[1], "sel": is_sel, "isnew": cols[2].lower() == "new"})
        return base | {"items": items} if items else None
    return None


def parse_visual(vtype: str, raw_lines: Any) -> dict[str, Any] | None:
    """Parse plain text visual lines into the JSON shape expected by runtime.js."""
    if vtype not in VISUALS or vtype == "none":
        return None
    lines = _lines(raw_lines)
    title = ""
    if lines and lines[0].startswith("# "):
        title, lines = lines[0][2:].strip(), lines[1:]
    parsed = _parse_simple_visual(vtype, title, lines)
    if parsed is not None:
        return parsed
    return _parse_list_visual(vtype, title, lines)


def item_texts(visual: dict[str, Any] | None) -> list[str]:
    """Return ordered reveal labels inside a parsed visual for word-sync cue timing."""
    if not visual:
        return []
    vtype = visual["type"]
    if vtype == "terminal":
        return [row["text"] for row in visual["lines"]]
    if vtype in ("checklist", "messages"):
        return [item.get("text") or item.get("title", "") for item in visual["items"]]
    if vtype in ("status", "words"):
        return list(visual["items"]) or [""]
    if vtype == "compare":
        return visual["left_items"] + visual["right_items"]
    if vtype == "flow":
        return visual["nodes"]
    if vtype == "table":
        return [row["k"] for row in visual["rows"]]
    return [""]


def _norm_word(word: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKC", word.lower()) if ch.isalnum() or unicodedata.category(ch).startswith("M")
    )


def cues(texts: list[str], words: list[list[Any]], t0: float, t1: float) -> list[float]:
    """Align visual item reveal times to matching spoken words, falling back to even spacing."""
    count = len(texts)
    if count == 0:
        return []
    span = max(0.6, (t1 - t0) * 0.72)
    even = [round(t0 + 0.15 + span * idx / max(1, count), 3) for idx in range(count)]
    heard = [(_norm_word(str(w[0])), float(w[1])) for w in words if len(w) >= 2]
    out: list[float] = []
    pos = 0
    last = t0
    for idx, text in enumerate(texts):
        keys = {_norm_word(tok) for tok in re.split(r"[\s|/,.:;]+", text or "") if len(_norm_word(tok)) >= 3}
        hit = next(
            (j for j in range(pos, len(heard)) if heard[j][0] and any(heard[j][0].startswith(k[:6]) for k in keys)),
            None,
        )
        at = heard[hit][1] if hit is not None else even[idx]
        if hit is not None:
            pos = hit + 1
        at = min(max(at, last + (0.25 if idx else 0.0)), max(t0, t1 - 0.3))
        out.append(round(at, 3))
        last = at
    return out


_STEP_RE = re.compile(r"\b(?:step|kadam)\s+(?:no\.?\s*|number\s+)?(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|ek|do|teen|char|paanch)\b", re.I)
_STEP_WORDS = {w: n for n, ws in enumerate((("one", "ek"), ("two", "do"), ("three", "teen"), ("four", "char"), ("five", "paanch"),
                                            ("six",), ("seven",), ("eight",), ("nine",), ("ten",)), start=1) for w in ws}
# Never the big word of a caption: small words of English and Hinglish.
_SMALL_WORDS = frozenset(
    "a an the to of in on for and or by with at from your you this that is are was be it its as if so then than but not we our they can will just have has "
    "ki ka ke ko se me mein ne hai hain ho hota hoti hote aur toh to par ek yeh ye woh wo jo kya kyun kyunki kaise bhi hi na nahi naam "
    "ab aap aapka aapke aapki mera meri mere main hum isse usse iska iske uska uske raha rahi rahe karta karti karte kar karo kiya gaya gayi "
    "gaye tha thi the liye wala wali wale jaise phir sirf bahut step".split())


def spoken_step(text: str) -> int | None:
    """The step number a line says out loud ("Step two, ..."), else None: numbers are never made up."""
    m = _STEP_RE.search(text or "")
    if not m:
        return None
    return int(m[1]) if m[1].isdigit() else _STEP_WORDS[m[1].lower()]


def _phrases(words: list[list[Any]]) -> list[list[list[Any]]]:
    """The words said in one breath: cut at punctuation, at a pause, or after 7 words. No one-word leftovers."""
    out: list[list[list[Any]]] = []
    for k, w in enumerate(words):
        prev = words[k - 1] if k else None
        cur = out[-1] if out else None
        ended = prev is not None and str(prev[0]).rstrip("\"'”’)").endswith((".", "!", "?", "।", ",", ";", ":"))
        paused = prev is not None and float(w[1]) - float(prev[2]) > 0.6
        if cur is None or len(cur) >= 7 or (len(cur) >= 3 and (ended or paused)):
            out.append([w])
        else:
            cur.append(w)
    if len(out) > 1 and len(out[-1]) == 1:
        last = out.pop()
        out[-1] += last
    return out


def caption_stack(words: list[list[Any]], end: float) -> list[dict[str, Any]]:
    """The neon captions: [{"start", "end", "lines": [{"text", "style", "at"}]}], one entry per phrase, each line
    appearing at `at` when it is spoken. A small "lead" line, the phrase's key word big as "caps" or, when it
    closes the phrase, every other time "serif", then a "tail" line. Used by runtime.js and the facecam edit."""
    phrases = _phrases([w for w in words if len(w) >= 3 and _norm_word(str(w[0]))])
    out = []
    for n, group in enumerate(phrases):
        texts = [str(w[0]).strip("\"'“”‘’").rstrip(",.;:।") for w in group]
        norms = [_norm_word(t) for t in texts]

        def score(k: int) -> float:
            if norms[k] in _SMALL_WORDS and not any(ch.isdigit() for ch in norms[k]):
                return -1
            named = texts[k][:1].isupper() and (k > 0 or n > 0)
            return min(len(norms[k]), 12) + 8 * any(ch.isdigit() for ch in norms[k]) + 5 * named + 0.1 * k

        a = max(range(len(group)), key=score)
        b = a + 1
        joins = b < len(group) and norms[b] not in _SMALL_WORDS and len(texts[a]) + len(texts[b]) <= 15
        if joins and (norms[a].isdigit() or (texts[a][:1].isupper() and texts[b][:1].isupper())):
            b += 1  # "90 percent", "Claude Desktop"
        elif a and texts[a][:1].isupper() and texts[a - 1][:1].isupper() and norms[a - 1] not in _SMALL_WORDS and len(texts[a - 1]) + len(texts[a]) <= 15:
            a -= 1
        serif = b == len(group) and n % 2 == 1
        if serif and a and len(texts[a - 1]) + len(texts[a]) <= 18 and a > 1:
            a -= 1
        lines = [{"text": " ".join(texts[i:j]), "style": style, "at": round(float(group[i][1]), 3)}
                 for i, j, style in ((0, a, "lead"), (a, b, "serif" if serif else "caps"), (b, len(group), "tail")) if j > i]
        until = float(phrases[n + 1][0][1]) if n + 1 < len(phrases) else end
        out.append({"start": lines[0]["at"], "end": round(until, 3), "lines": lines})
    return out


def video_scenes(
    beats: list[dict[str, Any]],
    visuals: list[dict[str, Any] | None],
    timing: list[tuple[float, float, list[list[Any]]]],
    topic: str,
) -> list[dict[str, Any]]:
    """Convert timed beats and parsed visuals into runtime.js scene objects."""
    scenes: list[dict[str, Any]] = []
    for beat, visual, (start, end, words) in zip(beats, visuals, timing, strict=True):
        scenes.append(
            {
                "start": round(start, 3),
                "end": round(end, 3),
                "kind": "beat",
                "kicker": topic.lower()[:32],
                "title": str(beat.get("title") or ""),
                "mood": beat.get("mood") if beat.get("mood") in MOODS else "base",
                "visual": visual,
                "cues": cues(item_texts(visual), words, start + 0.35, end),
                "say": [[str(w[0]), round(float(w[1]), 3), round(float(w[2]), 3)] for w in words if len(w) >= 3],  # fx glow types it
                "stack": caption_stack(words, end),  # fx marker and iso
                "step": spoken_step(" ".join(str(w[0]) for w in words)),
            }
        )
    return scenes


_LOOK_FONTS = {"sans": "var(--sans)", "serif": "var(--serif)", "mono": "var(--mono)", "display": "var(--display)"}
FX = ("tempo", "glow", "marker", "iso")  # runtime.js animation layers a look can add (director.LOOKS "fx")


def look_css(look: dict[str, Any] | None) -> str:
    """Overrides for style.css from one of director.LOOKS (our own constants, never user text)."""
    if not look:
        return ""
    a, (top, bottom), deep = look["accent"], look["bg"], look["deep"]
    return (
        f"body.t-{look['theme']}{{--accent:{a};--warm:{a};--accent-soft:color-mix(in srgb,{a} 14%,var(--card));background:{bottom}}}"
        f".t-{look['theme']} .bg{{background:linear-gradient(160deg,{top},{bottom})}}.bg .blob{{display:none}}"
        f".mood-dark .moodbg{{background:radial-gradient(120% 80% at 50% 110%,{deep},#050506 65%)}}"
        f".mood-dark .moodbg .arc{{border-top-color:{a};box-shadow:0 -10px 60px 6px {a}88,inset 0 30px 80px {a}44}}"
        f".mood-sky .moodbg{{background:linear-gradient(180deg,{deep},color-mix(in srgb,{a} 70%,{deep}))}}.mood-sky .moodbg .cloud{{opacity:.12}}"
        f".mood-dark .title em,.mood-sky .title em{{color:color-mix(in srgb,{a} 45%,#fff)}}"
        f".title{{font-family:{_LOOK_FONTS[look['font']]}}}"
        + (".title{letter-spacing:-.05em}.f-short .title{font-size:64px}.f-short .novis .title{font-size:88px}" if look["font"] == "mono" else "")
    )


def write_project(
    spec: dict[str, Any],
    project_dir: Path,
    gsap_path: Path,
    staged_files: dict[str, Path] | None = None,
    look: dict[str, Any] | None = None,
) -> Path:
    """Write a self-contained HyperFrames Short project into `project_dir`."""
    assets_dir = project_dir / "assets"
    (assets_dir / "fonts").mkdir(parents=True, exist_ok=True)
    for font_file in (EXPLAINER_DIR / "fonts").glob("*.ttf"):
        shutil.copyfile(font_file, assets_dir / "fonts" / font_file.name)
    shutil.copyfile(EXPLAINER_DIR / "runtime.js", assets_dir / "runtime.js")
    shutil.copyfile(EXPLAINER_DIR / "style.css", assets_dir / "style.css")
    shutil.copyfile(gsap_path, assets_dir / "gsap.min.js")
    for name, src in (staged_files or {}).items():
        if src.exists():
            shutil.copyfile(src, assets_dir / name)

    width, height = SIZES["short"]
    theme = spec.get("theme") if spec.get("theme") in THEMES else "light"
    fx = (look or {}).get("fx", "")
    fx = fx if fx in FX else ""
    data = {**spec, "format": "short", "theme": theme, "w": width, "h": height} | ({"fx": fx} if fx else {})
    data_json = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    (project_dir / "index.html").write_text(
        f"""<!doctype html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width={width}, height={height}" />
<title>Creator Studio Short</title>
<link rel="stylesheet" href="assets/style.css" />
<style>html, body, #root {{ width: {width}px; height: {height}px; }}
{look_css(look)}</style>
<script src="assets/gsap.min.js"></script>
</head>
<body class="t-{theme} f-short{f' fx-{fx}' if fx else ''}">
<div id="root" data-composition-id="root" data-start="0" data-duration="{spec['end']:.3f}" data-width="{width}" data-height="{height}" data-fps="30"></div>
<script>window.PACK = {data_json};</script>
<script src="assets/runtime.js"></script>
</body>
</html>
""",
        encoding="utf-8",
    )
    (project_dir / "hyperframes.json").write_text(
        '{"$schema": "https://hyperframes.heygen.com/schema/hyperframes.json"}',
        encoding="utf-8",
    )
    return project_dir
