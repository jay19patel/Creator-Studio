"""Audio assets and FFmpeg sidechain-ducked muxing ported from Hello-Guys."""

from __future__ import annotations

import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

STEREO_48K = "aformat=sample_rates=48000:channel_layouts=stereo"


@dataclass(frozen=True)
class AudioMixConfig:
    """Loudness and ducking parameters tuned for YouTube Shorts."""

    lufs: float = -14.0
    true_peak: float = -1.5
    music_db: float = -10.0
    sfx_db: float = -18.0  # felt more than heard, always under the voice
    duck: bool = True


def ensure_whoosh_sfx(cache_dir: Path, ffmpeg_bin: str) -> Path:
    """Generate and cache the subtle transition whoosh MP3 using FFmpeg lavfi."""
    out_path = cache_dir / "whoosh.mp3"
    if out_path.exists() and out_path.stat().st_size > 0:
        return out_path
    cache_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(".tmp.mp3")
    subprocess.run(
        [
            ffmpeg_bin,
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anoisesrc=d=0.55:color=pink:amplitude=0.9",
            "-af",
            "highpass=f=400,lowpass=f=3500,afade=t=in:d=0.22,afade=t=out:st=0.22:d=0.33,volume=0.85",
            "-ac",
            "2",
            "-b:a",
            "160k",
            str(tmp_path),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    tmp_path.replace(out_path)
    return out_path


SFX_GAP_S = 9.0


def sparse_cues(times: list[float]) -> list[float]:
    """The few cuts that get a sound: none in the opening line, then at most one every SFX_GAP_S seconds. A whoosh on
    every cut is noise over the voice."""
    out: list[float] = []
    for t in sorted(times):
        if t >= 2.0 and (not out or t - out[-1] >= SFX_GAP_S):
            out.append(t)
    return out


def level_music_track(music_src: Path, out_wav: Path, ffmpeg_bin: str) -> Path:
    """Normalize background music to -23 LUFS before sidechain mixing."""
    result = subprocess.run(
        [
            ffmpeg_bin,
            "-v",
            "error",
            "-y",
            "-i",
            str(music_src),
            "-af",
            "loudnorm=I=-23:TP=-2:LRA=11",
            "-ar",
            "48000",
            str(out_wav),
        ],
        capture_output=True,
        timeout=180,
    )
    return out_wav if result.returncode == 0 and out_wav.exists() else music_src


def build_mux_args(
    video: Path,
    voice: Path,
    out_mp4: Path,
    duration_s: float,
    cfg: AudioMixConfig,
    *,
    music: Path | None = None,
    sfx_cues: list[tuple[Path, float]] | None = None,
) -> list[str]:
    """Build FFmpeg CLI args combining silent video, voiceover, ducked music, and SFX."""
    inputs = ["-i", str(video), "-i", str(voice)]
    has_duck = bool(music and cfg.duck)
    graph = [
        f"[1:a]{STEREO_48K},apad=whole_dur={duration_s:.3f}"
        f"{',asplit=2' if has_duck else ''}[vo]{'[key]' if has_duck else ''}"
    ]
    mix = ["[vo]"]
    stream_idx = 2

    if music is not None:
        inputs.extend(["-stream_loop", "-1", "-i", str(music)])
        graph.append(f"[{stream_idx}:a]{STEREO_48K},atrim=0:{duration_s:.3f},volume={cfg.music_db}dB[bed]")
        if has_duck:
            graph.append("[bed][key]sidechaincompress=threshold=0.03:ratio=8:attack=15:release=350[music]")
            mix.append("[music]")
        else:
            mix.append("[bed]")
        stream_idx += 1

    if sfx_cues:
        grouped: dict[Path, list[float]] = {}
        for path, at in sfx_cues:
            grouped.setdefault(path, []).append(at)
        for path, times in sorted(grouped.items()):
            inputs.extend(["-i", str(path)])
            labels = [f"s{stream_idx}_{k}" for k in range(len(times))]
            split_expr = f",asplit={len(times)}" + "".join(f"[{lb}]" for lb in labels) if len(times) > 1 else ""
            if len(times) == 1:
                graph.append(f"[{stream_idx}:a]{STEREO_48K},volume={cfg.sfx_db}dB[{labels[0]}]")
            else:
                graph.append(f"[{stream_idx}:a]{STEREO_48K},volume={cfg.sfx_db}dB{split_expr}")
            for lb, at in zip(labels, times, strict=True):
                ms = max(0, round(at * 1000))
                graph.append(f"[{lb}]adelay={ms}|{ms}[{lb}d]")
                mix.append(f"[{lb}d]")
            stream_idx += 1

    graph.append(
        f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0,"
        f"loudnorm=I={cfg.lufs}:TP={cfg.true_peak}:LRA=11,aresample=48000,{STEREO_48K}[a]"
    )
    return [
        *inputs,
        "-filter_complex",
        ";".join(graph),
        "-map",
        "0:v",
        "-map",
        "[a]",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        "-shortest",
        str(out_mp4),
    ]
