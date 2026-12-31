"""Turn one long video into several clips: by topic (AI reads the whole transcript), by length, or by chapter.

A clip is {"title", "spans": [[start, end], ...]} in seconds of the source. A topic keeps only the lines that carry
its message, so one clip can have several spans.
"""

from __future__ import annotations

import logging
import re

from app.job_control import checkpoint
from app.llm import complete, extract_json
from app.studio_engine.media_tools import MediaToolError

logger = logging.getLogger(__name__)

MAX_SHORT_S = 180  # YouTube's limit for a Short
MAX_PARTS = 40
_PART_CHARS, _OVERLAP = 9000, 8  # transcript sent to the AI at once, and the lines two parts share


def _length(segments: list[dict], lines: list[int]) -> float:
    return sum(segments[i]["end"] - segments[i]["start"] for i in lines)


def _fit(segments: list[dict], lines: list[int], seconds: int) -> list[int]:
    """Bring a topic near the wanted length. The first line is the hook and the last one the conclusion, so
    what is too long goes from the middle, and what is too short continues with the next lines."""
    lines = list(lines)
    while len(lines) > 2 and _length(segments, lines) > min(MAX_SHORT_S - 10, seconds * 1.2):
        lines.pop(-2)
    while lines[-1] + 1 < len(segments) and _length(segments, lines) < seconds * 0.6:
        lines.append(lines[-1] + 1)
    return lines


def _parts(segments: list[dict]) -> list[range]:
    parts, first, size = [], 0, 0
    for i, s in enumerate(segments):
        size += len(s["text"]) + 12
        if size > _PART_CHARS:
            parts.append(range(first, i + 1))
            first = max(first + 1, i + 1 - _OVERLAP)  # a topic on the border is seen whole by one of the two
            size = sum(len(x["text"]) + 12 for x in segments[first : i + 1])
    if not parts or parts[-1].stop < len(segments):
        parts.append(range(first, len(segments)))
    return parts


def _ask(segments: list[dict], seconds: int) -> list[dict]:
    found = []
    for part in _parts(segments):
        checkpoint()
        try:
            raw = complete(
                "This is part of a video transcript, one numbered line at a time. Find every self-contained topic that would "
                f"work as its own YouTube Short of about {seconds} seconds. Split by TOPIC, not by time. For each topic choose the "
                "lines to keep: start with the line that hooks, end with the line that concludes, and leave out greetings, "
                "repetition, side remarks and sponsor messages. The kept lines must make sense on their own.\n"
                'Reply with only JSON: {"topics": [{"title": "catchy title under 80 characters, in the language of the video", '
                '"score": 0-100 for how well it would do, "keep": [[first line, last line], ...]}]}.\n\n'
                + "\n".join(f"{i} [{segments[i]['start']:.0f}s] {segments[i]['text']}" for i in part),
                max_tokens=1500, timeout=180,
            )
        except Exception:
            logger.info("topic_llm_unavailable", exc_info=True)
            break  # no model answers: do not wait for a timeout on every part
        try:
            topics = extract_json(raw)["topics"]
        except (ValueError, KeyError, TypeError):
            continue
        for topic in topics if isinstance(topics, list) else []:
            try:
                lines = sorted({i for a, b in topic["keep"] for i in range(int(a), int(b) + 1) if i in part})
                title, score = " ".join(str(topic["title"]).split())[:100], float(topic.get("score", 0))
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if lines and title:
                found.append({"title": title, "score": score, "lines": _fit(segments, lines, seconds)})
    return found


def _dense(segments: list[dict], seconds: int) -> list[dict]:
    """Without an AI: consecutive stretches of about the wanted length, scored by how much is said in them."""
    found, lines = [], []
    for i in range(len(segments)):
        lines.append(i)
        if _length(segments, lines) >= seconds * 0.8 or i == len(segments) - 1:
            text = " ".join(segments[j]["text"] for j in lines)
            spoken = max(_length(segments, lines), seconds * 0.5)  # a short rest at the end must not win
            found.append({"title": "", "score": (len(text.split()) + 3 * text.count("?")) / spoken, "lines": lines})
            lines = []
    return found


def _spans(segments: list[dict], lines: list[int]) -> list[list[float]]:
    spans: list[list[float]] = []
    for i in lines:
        start, end = segments[i]["start"], segments[i]["end"]
        if spans and start - spans[-1][1] < 1.0 and i - 1 in lines:
            spans[-1][1] = end  # the next line follows directly: no cut
        else:
            spans.append([start, end])
    return [[round(a, 2), round(b, 2)] for a, b in spans]


def by_topic(segments: list[dict], *, seconds: int = 60, count: int = 1) -> list[dict]:
    """The best `count` topics of a transcript, in the order of the video. Fewer when the video has fewer."""
    if not segments:
        raise MediaToolError("No speech was found in the video, so there is nothing to cut.")
    picked: list[dict] = []
    for topic in sorted(_ask(segments, seconds) or _dense(segments, seconds), key=lambda t: -t["score"]):
        mine = set(topic["lines"])
        if len(picked) < count and all(len(mine & set(p["lines"])) * 2 <= min(len(mine), len(p["lines"])) for p in picked):
            picked.append(topic)
    picked.sort(key=lambda t: t["lines"][0])
    return [{"title": t["title"], "spans": _spans(segments, t["lines"])} for t in picked]


def by_length(total: float, seconds: int) -> list[dict]:
    if total <= 0:
        raise MediaToolError("Could not read the length of the video.")
    parts = max(1, int(total // seconds) + (total % seconds > seconds * 0.2))  # a tiny rest joins the last part
    if parts > MAX_PARTS:
        raise MediaToolError(f"That makes {parts} parts. The most is {MAX_PARTS}: choose a longer part.")
    return [{"title": "", "spans": [[n * seconds, total if n == parts - 1 else (n + 1) * seconds]]} for n in range(parts)]


_CHAPTER = re.compile(r"Chapter #\d+:\d+: start ([\d.]+), end ([\d.]+)(?:\s+Metadata:\s+title\s*: ([^\r\n]*))?")


def by_chapter(ffmpeg_banner: str) -> list[dict]:
    """The chapters FFmpeg lists for a file (`ffmpeg -i file`)."""
    found = [{"title": (t or "").strip()[:100], "spans": [[float(a), float(b)]]} for a, b, t in _CHAPTER.findall(ffmpeg_banner) if float(b) > float(a)]
    if not found:
        raise MediaToolError("This video has no chapters. Choose parts of a fixed length instead.")
    if len(found) > MAX_PARTS:
        raise MediaToolError(f"This video has {len(found)} chapters. The most is {MAX_PARTS}.")
    return found
