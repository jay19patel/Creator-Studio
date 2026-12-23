"""End-to-end 9:16 Shorts renderer using HyperFrames + edge-tts + FFmpeg mux."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.job_control import run_process, span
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
    """Duration of an audio/video file in seconds, read from FFmpeg itself so the Settings path is enough
    (no separate ffprobe). 0.0 when FFmpeg is missing or the file has no known duration."""
    ffmpeg = get_settings().effective_ffmpeg_path
    if not ffmpeg:
        return 0.0
    out = subprocess.run([ffmpeg, "-hide_banner", "-i", str(media_path)], capture_output=True, text=True, errors="replace", timeout=30)
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out.stderr)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0


def _run_process_group(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout_s: int,
) -> subprocess.CompletedProcess[str]:
    """Run a subprocess in its own session (killed as a group on timeout or when the job is cancelled)."""
    try:
        return run_process(cmd, cwd=cwd, env=env, timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise StudioRenderError("HyperFrames render timed out and its process group was terminated.") from exc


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
    channel_handle: str = "",
    channel_name: str = "",
    requested_voice: str = "",
    music_path: Path | None = None,
    sfx_path: Path | None = None,
    scene_media: list[dict[str, Any]] | None = None,
    look: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Render a Shorts ContentAsset into a voiced, animated 1080x1920 MP4.

    `music_path` / `sfx_path` come from the Asset library (no bundled default: no library music means no
    music bed). `scene_media` lists files attached to script lines; each is overlaid while its line is spoken.
    """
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
            "HyperFrames is not installed. Set its folder in Settings -> Advanced."
        )
    hf_root = Path(hf_dir_str)
    gsap_path = _resolve_gsap_path(hf_root)

    span(2, 10, "Planning scenes")
    topic, beats = beat_builder.build_short_beats(
        asset.title or "Creator Short", script_text, style=asset.style or "explainer", per_line=bool(scene_media)
    )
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
        span(10, 35, "Recording voice-over")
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
        theme = look["theme"] if look else beat_builder.theme_for_style(asset.style or "explainer")
        project_dir = explainer.write_project(
            {
                "theme": theme,
                "format": "short",
                "topic": topic,
                "handle": channel_handle,
                "brand": channel_name,
                "logo": "",
                "end": end_s,
                "scenes": scenes,
                "motion": look["motion"] if look else "blur",
            },
            work / "hf",
            gsap_path,
            look=look,
        )
        silent_mp4 = work / "silent.mp4"
        span(35, 85, "Rendering animation", expected_s=max(20.0, end_s * 1.1))  # ~1 s of render per second of video
        _run_hyperframes(hf_root, project_dir, silent_mp4, FPS)

        overlays = []
        if scene_media:
            from app.studio_engine.media_tools import overlay_media
            from app.studio_engine.scene_plan import timed_overlays

            overlays = timed_overlays(scene_media, [w for unit in units for w in unit.get("words", [])])
            if overlays:
                span(85, 90, f"Adding {len(overlays)} of your files")
                with_media = work / "with_media.mp4"
                overlay_media(silent_mp4, overlays, with_media, backdrop="0xF6F7FB" if theme == "light" else "0x111827")
                silent_mp4 = with_media

        span(90, 99, "Mixing voice, music & sound")
        leveled_music = audio_mux.level_music_track(music_path, work / "music.wav", ffmpeg_bin) if music_path else None
        transition = sfx_path or audio_mux.ensure_whoosh_sfx(settings.data_path / "studio_sounds", ffmpeg_bin)
        sfx_cues = [(transition, float(scene["start"])) for scene in scenes[1:]]

        tmp_final = out_dir / ".video.tmp.mp4"
        mux_args = audio_mux.build_mux_args(
            silent_mp4,
            voice_wav,
            tmp_final,
            end_s,
            audio_mux.AudioMixConfig(),
            music=leveled_music,
            sfx_cues=sfx_cues,
        )
        mix_res = run_process([ffmpeg_bin, "-v", "error", "-y", *mux_args], timeout=300)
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
        "overlays_used": len(overlays),
    }
