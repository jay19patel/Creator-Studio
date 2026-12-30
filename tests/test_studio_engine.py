"""Unit tests for the ported Hello-Guys Shorts rendering engine."""

from __future__ import annotations

import json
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
    assert beat_builder._highlight_headline("Step one kisan patte ki ek saaf photo") == "Step one kisan *patte*"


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


def test_caption_stack_shows_every_word_once_and_makes_the_key_word_big():
    text = "Ek Chinese bande ne Claude Desktop reverse engineer kiya, aur sirf 90 percent sach nikla."
    words = [[w, i * 0.4, i * 0.4 + 0.3] for i, w in enumerate(text.split())]
    stack = explainer.caption_stack(words, 7.0)
    shown = " ".join(line["text"] for p in stack for line in p["lines"])
    assert shown == text.replace(",", "").rstrip(".")
    big = [line["text"] for p in stack for line in p["lines"] if line["style"] in ("caps", "serif")]
    assert "Claude Desktop" in big and any("90 percent" in b for b in big)
    assert all(a["end"] == b["start"] for a, b in zip(stack, stack[1:])) and stack[-1]["end"] == 7.0
    assert explainer.caption_stack([], 1.0) == []


def test_step_numbers_come_only_from_the_spoken_words():
    assert [explainer.spoken_step(t) for t in ("Step two, photo lo.", "Step 3: chalao", "Ye step zaroori hai", "Do baar karo")] == [2, 3, None, None]


def test_only_a_few_cuts_get_a_sound():
    times = [0.5, 2.5, 4.0, 6.0, 9.0, 12.0, 15.0, 21.5, 24.0]
    assert audio_mux.sparse_cues(times) == [2.5, 12.0, 21.5] and audio_mux.sparse_cues([]) == []


def test_script_words_keep_their_spelling_with_the_spoken_timing():
    spans = [["कभी", 0.1, 0.4], ["बिना", 0.5, 0.8], ["रिस्क", 0.9, 1.3]]
    assert narrator.script_words("Kabhi bina risk.", spans) == [["Kabhi", 0.1, 0.4], ["bina", 0.5, 0.8], ["risk.", 0.9, 1.3]]
    spread = narrator.script_words("Kabhi bina risk mat lo", spans)
    assert [w[0] for w in spread] == ["Kabhi", "bina", "risk", "mat", "lo"] and spread[0][1] == 0.1 and abs(spread[-1][2] - 1.3) < 0.01
    assert narrator.script_words("Kabhi", []) == []


def test_the_graphic_shows_commands_only_for_real_commands_and_no_made_up_fixes():
    pick = lambda s: beat_builder._pick_visual_for_chunk(s, style="tutorial", index=1, total=4, title="T")[0]  # noqa: E731
    assert pick("Step one, pehle Python install karo aur terminal kholo.")["type"] != "terminal"
    assert pick("pip install flask")["lines"][1] == "$ pip install flask"
    assert pick("Avoid manual setup.") == {"type": "checklist", "lines": ["✕ Avoid manual setup"]}


def test_ai_graphics_never_show_a_command_or_a_comment_word_nobody_said(monkeypatch):
    reply = {"beats": [{"title": "t", "visual": {"type": "terminal", "lines": ["$ pip install python-tutorial"]}},
                       {"title": "t", "visual": {"type": "terminal", "lines": ["# setup", "$ pip install flask"]}},
                       {"title": "t", "visual": {"type": "comment", "lines": ["Comment CODE, poora plan"]}}]}
    monkeypatch.setattr(beat_builder, "get_settings", lambda: SimpleNamespace(llm_model="ollama/x"))
    monkeypatch.setattr(beat_builder, "complete", lambda *_a, **_k: json.dumps(reply))
    beats = beat_builder.beats_for_lines("T", ["Pehle Python install karo.", "Ab pip install flask chalao.", "Comment CODE, poora plan bhej dunga."])
    assert beats[0]["visual"]["type"] != "terminal" and beats[1]["visual"]["type"] == "terminal"
    assert beats[2]["visual"] == {"type": "comment", "lines": ["CODE"]}
    recap = beat_builder._pick_visual_for_chunk("Aaj aapne formula seekha.", style="tutorial", index=3, total=4, title="T")[0]
    assert recap["type"] != "comment"
