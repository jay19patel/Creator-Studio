"""End-to-end 9:16 Shorts renderer using HyperFrames + edge-tts + FFmpeg mux."""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.models import ContentAsset
from app.studio_engine import audio_mux, beat_builder, explainer, narrator

logger = logging.getLogger(__name__)

FPS = 30
OUTRO_TAIL_S = 1.4


class StudioRenderError(RuntimeError):
    """Raised when a Short cannot be rendered due to validation or tool failure."""


def _resolve_gsap_path(hyperframes_root: Path) -> Path:
    exact = (
        hyperframes_root
        / "node_modules"
        / "hyperframes"
        / "dist"
        / "vendor"
        / "npm"
        / "gsap@3.14.2"
        / "dist"
        / "gsap.min.js"
    )
    if exact.exists():
        return exact
    hits = sorted(
        (hyperframes_root / "node_modules" / "hyperframes" / "dist" / "vendor" / "npm").glob(
            "gsap*/dist/gsap.min.js"
        )
    )
    if hits:
        return hits[-1]
    raise StudioRenderError(f"GSAP vendor bundle not found inside {hyperframes_root}.")


def _hyperframes_env() -> dict[str, str]:
    env = dict(os.environ)
    if not env.get("HYPERFRAMES_BROWSER_PATH"):
        mac_chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        if mac_chrome.exists():
            env["HYPERFRAMES_BROWSER_PATH"] = str(mac_chrome)
    return env


def probe_duration_seconds(media_path: Path) -> float:
    """Return duration of an audio/video file in seconds via ffprobe."""
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            str(media_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    try:
        return float(out.stdout.strip() or 0.0)
    except ValueError:
        return 0.0


def _run_process_group(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout_s: int,
) -> subprocess.CompletedProcess[str]:
    """Run a subprocess in its own session and kill the full group on timeout."""
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        proc.communicate()
        raise StudioRenderError("HyperFrames render timed out and its process group was terminated.") from exc
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def _run_hyperframes(hyperframes_root: Path, project_dir: Path, out_mp4: Path, fps: int) -> None:
    cli = hyperframes_root / "node_modules" / ".bin" / "hyperframes"
    if not cli.exists():
        raise StudioRenderError(f"HyperFrames CLI not found at {cli}.")
    cmd = [
        str(cli),
        "render",
        str(project_dir),
        f"--fps={fps}",
        "--quality=looks",
        "--crf=18",
        "--no-browser-gpu",
        "--output",
        str(out_mp4),
    ]
    res = _run_process_group(cmd, cwd=hyperframes_root, env=_hyperframes_env(), timeout_s=15 * 60)
    if res.returncode != 0 or not out_mp4.exists():
        detail = (res.stderr or res.stdout).strip()[-600:]
        raise StudioRenderError(f"HyperFrames render failed: {detail}")


def _build_scene_timings(
    beats: list[dict[str, Any]],
    units: list[dict[str, Any]],
    end_s: float,
) -> list[tuple[float, float, list[list[Any]]]]:
    spans: list[list[dict[str, Any]]] = []
    cursor = 0
    for beat in beats:
        sent_count = len(narrator.split_sentences([str(beat.get("say") or "")]))
        spans.append(units[cursor : cursor + sent_count])
        cursor += sent_count
    starts = [0.0] + [max(0.0, sp[0]["start"] - 0.12) if sp else 0.0 for sp in spans[1:]]
    for idx in range(1, len(starts)):
        if starts[idx] <= starts[idx - 1]:
            starts[idx] = starts[idx - 1] + 0.5
    return [
        (
            starts[idx],
            starts[idx + 1] if idx + 1 < len(starts) else end_s,
            [word for unit in spans[idx] for word in unit.get("words", [])],
        )
        for idx in range(len(beats))
    ]


def render_short_video(
    asset: ContentAsset,
    *,
    workspace_dir: Path,
    channel_handle: str = "@njtechstudio",
    channel_name: str = "NJ Tech Studio",
    requested_voice: str = "",
) -> dict[str, Any]:
    """Render a Shorts ContentAsset into a voiced, animated 1080x1920 MP4."""
    if asset.kind != "short":
        raise StudioRenderError("Only Shorts (9:16) are supported for script-to-video right now.")
    script_text = (asset.script_text or "").strip()
    if not script_text:
        raise StudioRenderError("Cannot render: script text is empty.")

    settings = get_settings()
    ffmpeg_bin = settings.effective_ffmpeg_path
    if not ffmpeg_bin:
        raise StudioRenderError("FFmpeg is not installed. Set its path in Settings.")
    hf_dir_str = settings.effective_hyperframes_dir
    if not hf_dir_str:
        raise StudioRenderError(
            "HyperFrames is not installed. Point `hyperframes_dir` in Settings or keep Hello-Guys/hyperframes alongside this project."
        )
    hf_root = Path(hf_dir_str)
    gsap_path = _resolve_gsap_path(hf_root)

    topic, beats = beat_builder.build_short_beats(asset.title or "Creator Short", script_text, style=asset.style or "explainer")
    beats = [beat for beat in beats if (beat.get("say") or "").strip()]
    if not beats:
        raise StudioRenderError("Could not build any spoken beats from the script.")

    slug = "".join(ch.lower() if ch.isalnum() else "-" for ch in (asset.title or "short")).strip("-")[:48] or "short"
    out_dir = workspace_dir / "Shorts" / f"{asset.id:04d}-{slug}"
    out_dir.mkdir(parents=True, exist_ok=True)
    final_mp4 = out_dir / "video.mp4"
    (out_dir / "script.txt").write_text(script_text, encoding="utf-8")
    (out_dir / "beats.json").write_text(json.dumps({"topic": topic, "beats": beats}, indent=2, ensure_ascii=False), encoding="utf-8")

    with tempfile.TemporaryDirectory(prefix="cs-short-") as tmp_dir:
        work = Path(tmp_dir)
        voice_wav = work / "voice.wav"
        try:
            units, voice_used = narrator.narrate_beats(
                [str(b["say"]) for b in beats],
                voice_wav,
                ffmpeg_bin=ffmpeg_bin,
                requested_voice=requested_voice,
            )
        except narrator.VoiceSynthesisError as exc:
            raise StudioRenderError(str(exc)) from exc

        total_voice_s = probe_duration_seconds(voice_wav)
        if total_voice_s <= 0.1:
            raise StudioRenderError("Synthesized voiceover audio is empty.")
        end_s = round(total_voice_s + OUTRO_TAIL_S, 3)

        timing = _build_scene_timings(beats, units, end_s)
        visuals = [explainer.parse_visual(b["visual"]["type"], b["visual"]["lines"]) for b in beats]
        scenes = explainer.video_scenes(beats, visuals, timing, topic)
        theme = beat_builder.theme_for_style(asset.style or "explainer")
        project_dir = explainer.write_project(
            {
                "theme": theme,
                "format": "short",
                "topic": topic,
                "handle": channel_handle or "@njtechstudio",
                "brand": channel_name or "NJ Tech Studio",
                "logo": "",
                "end": end_s,
                "scenes": scenes,
            },
            work / "hf",
            gsap_path,
        )
        silent_mp4 = work / "silent.mp4"
        _run_hyperframes(hf_root, project_dir, silent_mp4, FPS)

        music_path: Path | None = None
        if audio_mux.BUNDLED_MUSIC.exists():
            music_path = audio_mux.level_music_track(audio_mux.BUNDLED_MUSIC, work / "music.wav", ffmpeg_bin)
        sfx_cache = settings.data_path / "studio_sounds"
        whoosh = audio_mux.ensure_whoosh_sfx(sfx_cache, ffmpeg_bin)
        sfx_cues = [(whoosh, float(scene["start"])) for scene in scenes[1:]]

        tmp_final = out_dir / ".video.tmp.mp4"
        mux_args = audio_mux.build_mux_args(
            silent_mp4,
            voice_wav,
            tmp_final,
            end_s,
            audio_mux.AudioMixConfig(),
            music=music_path,
            sfx_cues=sfx_cues,
        )
        mix_res = subprocess.run(
            [ffmpeg_bin, "-v", "error", "-y", *mux_args],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if mix_res.returncode != 0 or not tmp_final.exists():
            tmp_final.unlink(missing_ok=True)
            raise StudioRenderError(f"Audio mux failed: {mix_res.stderr.strip()[-500:]}")
        tmp_final.replace(final_mp4)

    logger.info(
        "short_rendered_via_hyperframes",
        extra={"asset_id": asset.id, "output_path": str(final_mp4), "voice": voice_used, "duration_s": end_s},
    )
    return {
        "output_path": str(final_mp4),
        "voice_used": voice_used,
        "duration_s": end_s,
        "scenes_count": len(scenes),
    }
