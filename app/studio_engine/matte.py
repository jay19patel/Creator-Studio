"""Person matte for the facecam edit: cut the creator out of every frame so words and shapes can sit behind them.

MODNet (portrait matting, Apache-2.0) runs through onnxruntime, which faster-whisper already installs. The
26 MB model is downloaded once into the data folder and checked against its hash. The matte is written as a
grey video the size of the take (white = the creator); the head's position per frame comes along, so the edit
knows where the head is without a face detector. Anything missing or failing returns None and the edit simply
keeps every word in front.
"""

from __future__ import annotations

import hashlib
import logging
import re
import subprocess
from pathlib import Path
from typing import Any

import httpx

from app.config import get_settings
from app.job_control import JobCancelled, checkpoint, fraction, run_process
from app.studio_engine.media_tools import ffmpeg_bin

logger = logging.getLogger(__name__)

MODEL_URL = "https://huggingface.co/Xenova/modnet/resolve/main/onnx/model.onnx"
MODEL_SHA256 = "07c308cf0fc7e6e8b2065a12ed7fc07e1de8febb7dc7839d7b7f15dd66584df9"
FPS = 30
_LONG = 512  # MODNet is trained around 512 px; its input sides must be multiples of 32
_SMOOTH = 0.3  # share of the previous frame's matte kept, so hair edges don't shimmer


def model_path() -> Path:
    return get_settings().data_path / "models" / "modnet.onnx"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def ensure_model() -> Path:
    """The model file, downloaded on first use. Raises when it can't be fetched or the hash is wrong."""
    path = model_path()
    if path.is_file() and path.stat().st_size > 1_000_000:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    with httpx.stream("GET", MODEL_URL, follow_redirects=True, timeout=120) as r:
        r.raise_for_status()
        with tmp.open("wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
    if _sha256(tmp) != MODEL_SHA256:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("The matte model download is damaged.")
    tmp.replace(path)
    return path


def input_size(w: int, h: int) -> tuple[int, int]:
    """The model's input size for a w x h take: long side 512, both sides multiples of 32."""
    s = _LONG / max(w, h)
    return max(32, round(w * s / 32) * 32), max(32, round(h * s / 32) * 32)


def head_of(alpha: Any) -> tuple[float, float, float] | None:
    """(centre x, top y, width) of the head in a 0..1 matte, all as fractions of the frame. The head is found by
    climbing from the body straight up (things beside the creator that the matte catches, like a cushion, are
    not on that path); its width is read a little below the crown, above the shoulders."""
    import numpy as np

    mask = alpha > 0.5
    h, w = mask.shape
    body = np.nonzero(mask[int(0.75 * h):])[1]
    if body.size < w // 10:
        return None
    mid = int(np.median(body))
    best = None  # (top, column): the highest point reached climbing up a column from the bottom near the body's middle
    for c in range(max(0, mid - w // 16), min(w, mid + w // 16 + 1)):
        col = mask[:, c]
        if col[-1]:
            gaps = np.flatnonzero(~col)
            top = int(gaps.max()) + 1 if gaps.size else 0
            if best is None or top < best[0]:
                best = (top, c)
    if best is None or best[0] > 0.8 * h:
        return None
    top, column = best
    centres, widths = [], []
    for r in range(top, min(h, top + int(0.11 * h))):
        row = mask[r]
        if not row[column]:
            continue
        left = column - (np.flatnonzero(~row[:column][::-1])[:1].tolist() or [column])[0]
        right = column + (np.flatnonzero(~row[column:])[:1].tolist() or [w - column])[0]
        centres.append((left + right) / 2)
        widths.append(right - left)
    if not widths:
        return None
    crown = centres[: max(1, int(0.05 * h))]
    band = widths[int(0.03 * h):] or widths
    return float(np.mean(crown)) / w, top / h, min(float(np.median(band)) / w, 0.6)


def _probe(take: Path) -> tuple[int, int, float]:
    """(width, height, seconds) of a video, read from FFmpeg's own banner."""
    banner = subprocess.run([ffmpeg_bin(), "-hide_banner", "-i", str(take)], capture_output=True, text=True,
                            errors="replace", timeout=30).stderr
    size = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", banner)
    length = re.search(r"Duration: (\d+):(\d+):([\d.]+)", banner)
    if not size:
        raise RuntimeError("The take has no video stream.")
    seconds = int(length[1]) * 3600 + int(length[2]) * 60 + float(length[3]) if length else 60.0
    return int(size[1]), int(size[2]), seconds


def centre_of(src: Path, spans: list[list[float]]) -> list[float]:
    """Where the speaker's head is in every span (0..1 from the left), so a 9:16 crop can follow them.
    0.5, the middle, when nobody is found or the model can't run."""
    try:
        width, height, _seconds = _probe(src)
        import numpy as np
        import onnxruntime as ort

        session = ort.InferenceSession(str(ensure_model()), providers=["CPUExecutionProvider"])
        mw, mh = input_size(width, height)
        out = []
        for a, b in spans:
            seen = []
            for part in (0.2, 0.5, 0.8):
                raw = run_process([ffmpeg_bin(), "-v", "error", "-ss", f"{a + (b - a) * part:.3f}", "-i", str(src), "-frames:v", "1",
                                   "-vf", f"scale={mw}:{mh}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], timeout=120, text=False).stdout
                if len(raw) != mw * mh * 3:
                    continue
                img = np.frombuffer(raw, np.uint8).reshape(mh, mw, 3).astype(np.float32) / 127.5 - 1.0
                head = head_of(session.run(None, {"input": img.transpose(2, 0, 1)[None]})[0][0, 0])
                if head:
                    seen.append(head[0])
            out.append(sorted(seen)[len(seen) // 2] if seen else 0.5)
        return out
    except JobCancelled:
        raise
    except Exception:
        logger.warning("speaker_not_found_cropping_the_middle", exc_info=True)
        return [0.5] * len(spans)


def make(take: Path, out: Path) -> dict[str, Any] | None:
    """Write the matte of `take` (its own size, 30 fps) to `out`. Returns {"size": (w, h), "heads": the head of
    every frame (see head_of)}, or None when the matte can't be made."""
    try:
        width, height, seconds = _probe(take)
        import numpy as np
        import onnxruntime as ort

        session = ort.InferenceSession(str(ensure_model()), providers=["CPUExecutionProvider"])
    except Exception:
        logger.warning("matte_unavailable_words_stay_in_front", exc_info=True)
        return None
    mw, mh = input_size(width, height)
    ffmpeg = ffmpeg_bin()
    reader = subprocess.Popen([ffmpeg, "-v", "error", "-i", str(take), "-vf", f"fps={FPS},scale={mw}:{mh}",
                               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    writer = subprocess.Popen([ffmpeg, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{mw}x{mh}",
                               "-r", str(FPS), "-i", "-", "-vf", f"scale={width}:{height}:flags=bicubic",
                               "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", str(out)],
                              stdin=subprocess.PIPE)
    heads: list[tuple[float, float, float] | None] = []
    prev = None
    try:
        frame_bytes = mw * mh * 3
        total = max(1, int(seconds * FPS))
        while True:
            raw = reader.stdout.read(frame_bytes)
            if len(raw) < frame_bytes:
                break
            if len(heads) % 30 == 0:
                checkpoint()
                fraction(min(1.0, len(heads) / total), "Cutting you out of the background")
            img = np.frombuffer(raw, np.uint8).reshape(mh, mw, 3).astype(np.float32) / 127.5 - 1.0
            alpha = session.run(None, {"input": img.transpose(2, 0, 1)[None]})[0][0, 0]
            if prev is not None:
                alpha = (1 - _SMOOTH) * alpha + _SMOOTH * prev
            prev = alpha
            heads.append(head_of(alpha))
            writer.stdin.write((alpha.clip(0, 1) * 255).astype(np.uint8).tobytes())
        writer.stdin.close()
        if writer.wait(timeout=600) != 0 or reader.wait(timeout=60) != 0 or not heads:
            raise RuntimeError("FFmpeg failed while writing the matte.")
    except BaseException as exc:
        reader.kill()
        writer.kill()
        out.unlink(missing_ok=True)
        if isinstance(exc, JobCancelled) or not isinstance(exc, Exception):
            raise  # a cancelled job stops here
        logger.warning("matte_failed_words_stay_in_front", exc_info=True)
        return None
    return {"size": (width, height), "heads": heads}
