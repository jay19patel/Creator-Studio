"""Unit tests for the ported Hello-Guys Shorts rendering engine."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.studio_engine import audio_mux, beat_builder, explainer, narrator, renderer


def test_parse_visual_handles_core_types():
    term = explainer.parse_visual("terminal", ["# setup", "$ pip install edge-tts", "Done!"])
    assert term is not None
    assert term["path"] == "setup"
    assert term["lines"][0] == {"cmd": True, "text": "pip install edge-tts"}

    chk = explainer.parse_visual("checklist", ["# Rules", "✓ Max 1% risk", "✕ No stop loss"])
    assert chk is not None
    assert [i["mark"] for i in chk["items"]] == ["ok", "bad"]

    num = explainer.parse_visual("number", ["!90%", "Bots fail live"])
    assert num == {"type": "number", "value": "90%", "label": "Bots fail live", "bad": True}

    cta = explainer.parse_visual("comment", ["CODE"])
    assert cta == {"type": "comment", "text": "CODE"}


def test_cues_align_to_spoken_words():
    words = [["Add", 0.2, 0.4], ["risk", 0.5, 0.7], ["limits", 0.8, 1.1], ["log", 2.0, 2.2], ["trades", 2.3, 2.6]]
    times = explainer.cues(["risk limits", "log trades"], words, 0.0, 4.0)
    assert len(times) == 2
    assert times[0] == pytest.approx(0.5, abs=0.05)
    assert times[1] == pytest.approx(2.0, abs=0.05)


def test_write_project_copies_runtime_css_fonts_and_gsap(tmp_path: Path):
    fake_gsap = tmp_path / "gsap.min.js"
    fake_gsap.write_text("// gsap", encoding="utf-8")
    proj = explainer.write_project(
        {
            "theme": "dark",
            "topic": "algo trading",
            "handle": "@njtechstudio",
            "brand": "NJ Tech Studio",
            "end": 12.0,
            "scenes": [],
        },
        tmp_path / "hf_proj",
        fake_gsap,
    )
    assert (proj / "index.html").exists()
    assert (proj / "hyperframes.json").exists()
    assert (proj / "assets" / "runtime.js").exists()
    assert (proj / "assets" / "style.css").exists()
    assert (proj / "assets" / "gsap.min.js").exists()
    assert list((proj / "assets" / "fonts").glob("*.ttf"))


def test_narrator_detects_language_and_splits_sentences():
    assert narrator.detect_language("Python algo trading tips for beginners.") == "en"
    assert narrator.detect_language("Aaj hum dekhenge ki ye bot kaise kaam karta hai.") == "hi"
    assert narrator.detect_language("નમસ્તે મિત્રો આજે આપણે શીખીશું.") == "gu"
    assert narrator.detect_voice("hello world") == narrator.voice_for_language("en")
    assert narrator.detect_voice("hello world", "gu-IN-DhwaniNeural") == "gu-IN-DhwaniNeural"

    pairs = narrator.split_sentences(["First line. Second line!", "Third beat."])
    assert len(pairs) == 3
    assert pairs[0][1] == narrator.PAUSE_SENTENCE_S
    assert pairs[1][1] == narrator.PAUSE_SCENE_S
    assert pairs[2][1] == narrator.PAUSE_SCENE_S


def test_beat_builder_heuristic_and_theme(monkeypatch):
    monkeypatch.setattr(beat_builder, "get_settings", lambda: SimpleNamespace(llm_model=""))
    assert beat_builder.theme_for_style("trading_breakdown") == "dark"
    assert beat_builder.theme_for_style("explainer") == "light"

    topic, beats = beat_builder.build_short_beats(
        "Why 90% Python Algo Bots Fail",
        "90% of retail algo bots blow up in week one.\n\nFix 1: Add a daily max loss limit and paper trade first.\nFix 2: Log every order cleanly.\n\nComment CODE to get the template.",
        style="trading_breakdown",
    )
    assert topic
    assert len(beats) >= 3
    assert beats[0]["visual"]["type"] == "number"
    assert beats[-1]["visual"]["type"] == "comment"
    assert beats[-1]["visual"]["lines"] == ["CODE"]


def test_build_mux_args_includes_sidechain_and_loudnorm(tmp_path: Path):
    args = audio_mux.build_mux_args(
        tmp_path / "silent.mp4",
        tmp_path / "voice.wav",
        tmp_path / "out.mp4",
        18.5,
        audio_mux.AudioMixConfig(),
        music=tmp_path / "music.wav",
        sfx_cues=[(tmp_path / "whoosh.mp3", 3.2), (tmp_path / "whoosh.mp3", 7.4)],
    )
    joined = " ".join(args)
    assert "sidechaincompress" in joined
    assert "loudnorm=I=-14.0" in joined
    assert "adelay=3200|3200" in joined
    assert "adelay=7400|7400" in joined
    assert "+faststart" in joined


def test_render_short_video_rejects_long_kind(tmp_path: Path):
    fake_asset = SimpleNamespace(id=99, title="Long", kind="long", script_text="hello world", style="explainer")
    with pytest.raises(renderer.StudioRenderError, match="Only Shorts"):
        renderer.render_short_video(fake_asset, workspace_dir=tmp_path)  # type: ignore[arg-type]
