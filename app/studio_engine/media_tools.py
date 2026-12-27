"""Shared download / transcribe / FFmpeg helpers for the URL-to-video and facecam tasks in app/tasks.py.

This build of FFmpeg may lack `subtitles`/`drawtext` (no libass/freetype), so captions are
Pillow PNG strips composited with the `overlay` filter, which every build has.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from PIL import Image, ImageDraw

from app.banner_generator import _load_font
from app.config import get_settings
from app.job_control import checkpoint, run_process

FRAME_W, FRAME_H = 1080, 1920
_STRIP_H = 420
_CAPTION_Y = FRAME_H - 760
_whisper_lock = threading.Lock()
_whisper_model = None


class MediaToolError(RuntimeError):
    """A required external tool is missing or a media command failed."""


def ffmpeg_bin() -> str:
    path = get_settings().effective_ffmpeg_path
    if not path:
        raise MediaToolError("FFmpeg is not installed. Set its path in Settings.")
    return path


def _run(cmd: list[str], *, timeout: int = 900, cwd: Path | None = None) -> subprocess.CompletedProcess:
    res = run_process(cmd, timeout=timeout, cwd=cwd)
    if res.returncode != 0:
        raise MediaToolError(f"{Path(cmd[0]).name} failed: {res.stderr.strip()[-500:]}")
    return res


def download_media(url: str, dest_dir: Path, *, audio_only: bool = False) -> Path:
    """Download `url` with yt-dlp into `dest_dir` and return the file. Only for content the user has rights to use."""
    exe = [shutil.which("yt-dlp")] if shutil.which("yt-dlp") else [sys.executable, "-m", "yt_dlp"]
    fmt = "bestaudio/best" if audio_only else "bv*[height<=1080]+ba/b[height<=1080]/b"
    dest_dir.mkdir(parents=True, exist_ok=True)
    cmd = [*exe, "--no-playlist", "-f", fmt, "--ffmpeg-location", ffmpeg_bin(), "-o", str(dest_dir / "source.%(ext)s")]
    if not audio_only:
        cmd += ["--merge-output-format", "mp4"]
    try:
        _run([*cmd, url], timeout=1800)
    except FileNotFoundError as exc:
        raise MediaToolError("yt-dlp is not installed (pip install yt-dlp).") from exc
    files = [f for f in dest_dir.glob("source.*") if f.suffix not in (".part", ".ytdl")]
    if not files:
        raise MediaToolError("yt-dlp finished but produced no file.")
    return files[0]


def transcribe(media: Path, *, prompt: str = "", language: str | None = None) -> list[dict]:
    """Time-aligned transcript: [{start, end, text, words: [[word, start, end], ...]}].
    `prompt` (e.g. the script that was read) teaches Whisper the spelling of names and Hinglish words;
    `language` ("hi", "en") skips detection."""
    global _whisper_model
    checkpoint()  # a Whisper pass can't be interrupted, so honour cancel/pause before starting one
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise MediaToolError("faster-whisper is not installed (pip install faster-whisper).") from exc
    with _whisper_lock:
        if _whisper_model is None:
            _whisper_model = WhisperModel("base", device="cpu", compute_type="int8")
        segments, _info = _whisper_model.transcribe(str(media), word_timestamps=True, vad_filter=True,
                                                   initial_prompt=" ".join(prompt.split()[:120]) or None, language=language)
        return [
            {
                "start": float(seg.start),
                "end": float(seg.end),
                "text": seg.text.strip(),
                "words": [[w.word.strip(), float(w.start), float(w.end)] for w in (seg.words or [])],
            }
            for seg in segments
        ]


def transcript_text(segments: list[dict], start: float = 0.0, end: float = float("inf")) -> str:
    return " ".join(s["text"] for s in segments if s["start"] >= start and s["end"] <= end).strip()


def heuristic_window(segments: list[dict], min_len: float = 15.0, max_len: float = 45.0) -> tuple[float, float]:
    """Densest stretch of speech: start at each segment, extend to max_len, score words + emphasis."""
    if not segments:
        raise MediaToolError("The transcript is empty — nothing to cut.")
    best, best_score = (segments[0]["start"], min(segments[0]["start"] + max_len, segments[-1]["end"])), -1.0
    for i, first in enumerate(segments):
        window = [s for s in segments[i:] if s["end"] - first["start"] <= max_len]
        if not window:
            continue
        end = window[-1]["end"]
        span = end - first["start"]
        if span < min(min_len, segments[-1]["end"] - segments[0]["start"]):
            continue
        text = " ".join(s["text"] for s in window)
        score = (len(text.split()) + 3 * text.count("?") + 2 * len(re.findall(r"\d", text)) / 4) / span
        if score > best_score:
            best, best_score = (first["start"], end), score
    return best


_SILENCE_START = re.compile(r"silence_start: (-?[\d.]+)")
_SILENCE_END = re.compile(r"silence_end: ([\d.]+)")
_TIME = re.compile(r"time=(\d+):(\d+):([\d.]+)")


def parse_silences(stderr: str) -> tuple[list[tuple[float, float | None]], float]:
    """Parse ffmpeg silencedetect output into `([(start, end|None)], total_duration)`."""
    starts = [max(0.0, float(m)) for m in _SILENCE_START.findall(stderr)]
    ends = [float(m) for m in _SILENCE_END.findall(stderr)]
    silences = [(s, ends[i] if i < len(ends) else None) for i, s in enumerate(starts)]
    times = _TIME.findall(stderr)
    duration = (int(times[-1][0]) * 3600 + int(times[-1][1]) * 60 + float(times[-1][2])) if times else 0.0
    return silences, duration


def keep_segments(silences: list[tuple[float, float | None]], duration: float, pad: float = 0.15) -> list[tuple[float, float]]:
    """Invert silences into the spans to keep, leaving `pad` seconds of breathing room around speech."""
    keep: list[tuple[float, float]] = []
    cursor = 0.0
    for start, end in silences:
        if start - cursor > 0.2:
            keep.append((cursor, start))
        cursor = duration if end is None else end
    if duration - cursor > 0.2:
        keep.append((cursor, duration))
    return [(round(max(0.0, a - pad), 3), round(min(duration, b + pad), 3)) for a, b in keep]


def detect_speech_spans(media: Path, cuts: list[tuple[float, float | None]] | None = None) -> list[tuple[float, float]]:
    """The spans to keep. `cuts` (the pauses the user approved after recording) replace the silences found here."""
    res = run_process(
        [ffmpeg_bin(), "-hide_banner", "-i", str(media), "-af", "silencedetect=noise=-35dB:d=0.7", "-vn", "-f", "null", "-"],
        timeout=600,
    )
    silences, duration = parse_silences(res.stderr)
    if duration <= 0:
        raise MediaToolError("Could not read the recording's duration.")
    spans = keep_segments(silences if cuts is None else cuts, duration)
    if not spans:
        raise MediaToolError("No speech detected in the recording.")
    return spans


def _frame_filter() -> str:
    return f"crop='min(iw,ih*9/16)':ih,scale={FRAME_W}:{FRAME_H},setsar=1"


def trim_spans(src: Path, spans: list[tuple[float, float]], out: Path) -> None:
    """Keep only `spans` of video+audio (in sync) at a constant 30 fps, in the recording's own frame
    (the facecam edit crops each layout from it)."""
    parts, labels = [], ""
    for i, (a, b) in enumerate(spans):
        parts.append(f"[0:v]trim=start={a}:end={b},setpts=PTS-STARTPTS[v{i}];[0:a]atrim=start={a}:end={b},asetpts=PTS-STARTPTS[a{i}]")
        labels += f"[v{i}][a{i}]"
    graph = ";".join(parts) + f";{labels}concat=n={len(spans)}:v=1:a=1[cv][ca];[cv]fps=30,scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1[v]"
    _run([ffmpeg_bin(), "-v", "error", "-y", "-i", str(src), "-filter_complex", graph, "-map", "[v]", "-map", "[ca]",
          "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", str(out)])


def cut_to_vertical(src: Path, start: float, end: float, out: Path) -> None:
    _run([ffmpeg_bin(), "-v", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(src),
          "-vf", _frame_filter(), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
          "-c:a", "aac", str(out)])


def caption_cues(segments: list[dict], *, offset: float = 0.0, window_end: float = float("inf"), per: int = 4) -> list[tuple[float, float, str]]:
    """Group word timings into short on-screen caption chunks, shifted by `-offset`."""
    words = [w for s in segments for w in s["words"] if w[1] >= offset and w[2] <= window_end]
    cues = []
    for i in range(0, len(words), per):
        chunk = words[i : i + per]
        cues.append((round(chunk[0][1] - offset, 2), round(chunk[-1][2] - offset + 0.15, 2), " ".join(w[0] for w in chunk).upper()))
    return cues


def _caption_png(text: str, path: Path) -> None:
    img = Image.new("RGBA", (FRAME_W, _STRIP_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    size = 86
    font = _load_font(size)
    while size > 36 and draw.textlength(text, font=font) > FRAME_W - 120:  # shrink until it fits the frame
        size -= 4
        font = _load_font(size)
    draw.text((FRAME_W // 2, _STRIP_H // 2), text, font=font, fill=(255, 255, 255, 255),
              anchor="mm", stroke_width=7, stroke_fill=(0, 0, 0, 255))
    img.save(path)


def finish_vertical(video: Path, out: Path, work: Path, *, cues: list[tuple[float, float, str]] = (), music: Path | None = None, music_db: float = -18.0) -> None:
    """Burn caption strips, lay a quiet music bed under the voice, and loudness-normalise to -14 LUFS."""
    inputs = ["-i", str(video)]
    if music:
        inputs += ["-stream_loop", "-1", "-i", str(music)]
    first_png = 2 if music else 1
    for i, (_a, _b, text) in enumerate(cues):
        png = work / f"cap{i:03d}.png"
        _caption_png(text, png)
        inputs += ["-i", str(png)]
    chain, prev = [], "0:v"
    for i, (a, b, _t) in enumerate(cues):
        chain.append(f"[{prev}][{first_png + i}:v]overlay=0:{_CAPTION_Y}:enable='between(t,{a},{b})'[o{i}]")
        prev = f"o{i}"
    chain.append(f"[{prev}]format=yuv420p[v]")
    if music:
        chain.append(f"[1:a]volume={music_db}dB[bed];[0:a][bed]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11[a]")
    else:
        chain.append("[0:a]loudnorm=I=-14:TP=-1.5:LRA=11[a]")
    _run([ffmpeg_bin(), "-v", "error", "-y", *inputs, "-filter_complex", ";".join(chain), "-map", "[v]", "-map", "[a]",
          "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "160k", "-shortest", str(out)], timeout=1800)


def assemble_slideshow(images: list[Path], durations: list[float], voice_wav: Path, out: Path, work: Path) -> None:
    """Hold each image for its narration span, mux the narration, and loudness-normalise."""
    listing = work / "slides.txt"
    lines = []
    for img, dur in zip(images, durations):
        lines += [f"file '{img}'", f"duration {dur:.3f}"]
    lines.append(f"file '{images[-1]}'")  # concat demuxer needs the last file repeated
    listing.write_text("\n".join(lines), encoding="utf-8")
    _run([ffmpeg_bin(), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(voice_wav),
          "-vf", "format=yuv420p,fps=30", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-c:v", "libx264", "-preset", "veryfast",
          "-crf", "20", "-c:a", "aac", "-b:a", "160k", "-shortest", str(out)], timeout=1800)


# Where a line's B-roll / image sits on an AI Short: the animated visual's area, below the headline.
MEDIA_BOX = (60, 640, 960, 960)


def overlay_media(video: Path, items: list[dict], out: Path, *, backdrop: str = "black@0") -> None:
    """Lay each item's file over `video` from item["start"] to item["end"] with a short fade.
    item: {path, media: "image" | "video", start, end, full: bool, box?}. `full` covers the whole 1080x1920 frame
    (face clips); otherwise the file sits in item["box"] or MEDIA_BOX: footage fills it, images fit inside it
    whole on `backdrop` (a solid card colour hides the animated visual behind letterboxed screenshots).
    Clip audio is never used."""
    inputs, chain, prev = ["-i", str(video)], [], "0:v"
    for i, it in enumerate(items, start=1):
        dur = max(0.5, float(it["end"]) - float(it["start"]))
        if it["media"] == "image":
            inputs += ["-loop", "1", "-t", f"{dur:.3f}", "-i", str(it["path"])]
        else:
            inputs += ["-stream_loop", "-1", "-t", f"{dur:.3f}", "-i", str(it["path"])]  # short clips loop to fill
        x, y, w, h = (0, 0, FRAME_W, FRAME_H) if it.get("full") else it.get("box", MEDIA_BOX)
        fade_out = max(0.0, dur - 0.25)
        if it["media"] == "image" and not it.get("full"):
            # Screenshots and photos are shown whole (letterboxed on a transparent pad), never cropped.
            fit = f"scale={w}:{h}:force_original_aspect_ratio=decrease,format=yuva420p,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color={backdrop}"
        else:
            fit = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"  # footage fills the box
        chain.append(
            f"[{i}:v]{fit},setsar=1,fps=30,format=yuva420p,"
            f"fade=t=in:st=0:d=0.25:alpha=1,fade=t=out:st={fade_out:.3f}:d=0.25:alpha=1,"
            f"setpts=PTS-STARTPTS+{float(it['start']):.3f}/TB[m{i}]"
        )
        chain.append(f"[{prev}][m{i}]overlay={x}:{y}:eof_action=pass[o{i}]")
        prev = f"o{i}"
    chain.append(f"[{prev}]format=yuv420p[v]")
    _run([ffmpeg_bin(), "-v", "error", "-y", *inputs, "-filter_complex", ";".join(chain), "-map", "[v]", "-map", "0:a?",
          "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-c:a", "copy", str(out)], timeout=1800)
