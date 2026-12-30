"""Tests for the facecam edit: script-aligned captions, beats, layouts and the one-pass FFmpeg compose."""

import subprocess

from app.studio_engine import facecam_edit as fe
from app.studio_engine import facecam_fx as fx
from app.studio_engine import facecam_neon, matte
from app.studio_engine.renderer import probe_duration_seconds


def _w(text, start=0.0, step=0.4):
    return [[t, round(start + i * step, 2), round(start + i * step + 0.35, 2)] for i, t in enumerate(text.split())]


def test_captions_use_the_script_spelling_with_whisper_timing():
    heard = _w("Capital pisavisad hi sabse bada profit hai")
    out = fe.align_to_script(heard, "Capital preservation hi sabse bada profit hai.")
    assert [w[0] for w in out] == ["Capital", "preservation", "hi", "sabse", "bada", "profit", "hai."]
    assert [w[1] for w in out] == [w[1] for w in heard]  # same timing, script words


def test_skipped_line_is_dropped_adlib_kept_and_unrelated_take_left_alone():
    script = "Risk pehle seekho. Yeh line maine record mein boli hi nahi thi. Profit baad mein aata hai."
    heard = _w("Risk pehle seekho dosto Profit baad mein aata hai")
    out = " ".join(w[0] for w in fe.align_to_script(heard, script))
    assert out == "Risk pehle seekho. dosto Profit baad mein aata hai."
    other = _w("something completely different was said here")
    assert fe.align_to_script(other, script) == other


def test_beats_tile_the_video_and_long_sentences_are_halved():
    words = _w("Short one. " + " ".join(f"w{i}," if i == 7 else f"w{i}" for i in range(20)) + ".", step=0.5)
    beats = fe.split_beats(words, 12.0)
    assert beats[0]["start"] == 0.0 and beats[-1]["end"] == 12.0
    assert all(a["end"] == b["start"] for a, b in zip(beats, beats[1:]))
    assert len(beats) >= 3 and beats[1]["words"][-1][0] == "w7,"  # halved at the comma
    assert fe.split_beats([], 5.0) == [{"start": 0.0, "end": 5.0, "words": [], "text": ""}]


def _beats(lengths):
    out, t = [], 0.0
    for n in lengths:
        out.append({"start": t, "end": t + n, "words": [["x", t, t + 0.3]], "text": "x"})
        t += n
    return out


def test_layouts_hook_on_split_cta_on_face_short_cards_and_punch_ins():
    beats = _beats([3, 3, 3, 3, 3, 9, 3, 3, 3, 3])
    kinds = fe.plan_layouts(beats)
    assert kinds[0] == "split" and kinds[-1] in ("face", "zoom")
    assert {"split", "card", "zoom", "face"} <= set(kinds)
    assert all(not (a == b == "card") for a, b in zip(kinds, kinds[1:]))
    assert all(k != "card" for b, k in zip(beats, kinds) if b["end"] - b["start"] > 6)
    faces = [k for k in kinds if k in ("face", "zoom")]
    assert faces[::2] == ["zoom"] * len(faces[::2])  # every other face shot is punched in
    assert set(fe.plan_layouts(beats, visuals=False)) == {"face", "zoom"}
    forced = fe.plan_layouts(beats, overlays=[{"start": 4.0, "end": 5.0}])
    assert forced[1] == "split"
    assert fe.transitions(beats, kinds)[0] == 3


def test_caption_cues_are_short_never_overlap_and_skip_cards():
    beat = {"start": 0.0, "end": 4.0, "words": _w("Python se hum backtesting karenge, risk free."), "text": ""}
    card = {"start": 4.0, "end": 6.0, "words": _w("card words", 4.0), "text": ""}
    cues = fe.caption_cues([beat, card], ["split", "card"])
    assert all(len(c["words"]) <= 3 for c in cues) and all(c["y"] == fe.SPLIT_Y - 72 for c in cues)
    assert all(a["end"] <= b["start"] for a, b in zip(cues, cues[1:]))
    assert all(c["end"] <= 4.0 for c in cues)  # nothing from the card beat
    hot = [c["words"] for c in cues if any(h for _t, h in c["words"])]
    assert hot == [[("backtesting", True)]]  # the emphasis word stands alone
    assert ("karenge", False) in [w for c in cues for w in c["words"]]  # punctuation stripped


def test_bouncing_words_fit_on_a_line_and_on_an_arc():
    words = [("supercalifragilistic", True), ("expialidocious", False)]
    frames = list(fx.word_frames(words, hot_fill=fx.WHITE, y=1400, size=fx.fit_line(words)))
    assert len(frames) > 5  # letters bounce in over several frames, the last one holds
    bbox = frames[-1].getchannel("A").getbbox()
    assert frames[-1].size == (1080, 1920) and bbox[0] >= 0 and bbox[2] <= 1080 and 1150 < bbox[1] < bbox[3] < 1650
    assert frames[0].getchannel("A").getbbox() is None or frames[0].getchannel("A").getbbox() != bbox
    radius = 400
    arc = list(fx.word_frames([("risk", False), ("pehle", True)], hot_fill=fx.WHITE, arc=(540, 900, radius),
                              size=fx.fit_arc([("risk", False), ("pehle", True)], radius, 84, "kalam"), hot_font="kalam"))
    top = arc[-1].getchannel("A").getbbox()
    assert top[1] < 900 - radius + 60 and top[3] < 900  # over the top of the circle, above its centre


def test_keywords_and_how_beats_are_dressed():
    beat = {"start": 0.0, "end": 3.0, "words": _w("Humara main maqsad calculation hai."), "text": ""}
    assert [w for w, _t in fe.keywords(beat)] == ["Humara", "calculation"]  # in spoken order
    assert fe.keywords({"start": 0, "end": 1, "words": _w("ok"), "text": ""}) == []
    beats = _beats([3] * 5)
    for b in beats:
        b["words"] = _w("Trading discipline", b["start"])
    head = {"face": (540, 600, 400), "zoom": (540, 500, 480)}
    layouts = ["split", "zoom", "face", "face", "zoom"]
    assert fe.plan_fx(beats, layouts, [head] * 5) == ["", "tall", "star", "shards", "tall"]
    assert fe.plan_fx(beats, layouts, None) == [""] * 5
    low_room = {"face": (540, 200, 400), "zoom": (540, 100, 480)}
    assert fe.plan_fx(beats, layouts, [head, None, low_room, head, head]) == ["", "", "", "star", "tall"]


def test_head_positions_map_into_each_shot_and_shards_stay_in_frame():
    beats = _beats([2, 2])
    heads = [(0.5, 0.25, 0.2)] * 60 + [None] * 50 + [(0.5, 0.25, 0.2)] * 10
    found = fe.beat_heads(beats, heads, 640, 480)
    cx, top, w = found[0]["face"]
    assert abs(cx - 540) < 40 and abs(top - 480) < 60 and abs(w - 512) < 60  # 640x480 -> 270x480 crop x4
    assert found[0]["zoom"][2] > w and found[1] is None  # punched in = bigger; the head was lost in beat 2
    for box in fe.shard_boxes(*found[0]["face"]) + fe.shard_boxes(1000, 400, 500):
        c, cx_, cy, x, y = box
        assert 0 <= cx_ <= 1080 - c and 0 <= cy <= 1920 - c and 0 <= x <= 1080 - 250 and 0 <= y <= 1920 - 250


def test_matte_head_ignores_things_beside_the_creator():
    import numpy as np

    alpha = np.zeros((384, 512))
    alpha[150:, 200:312] = 1  # head and body
    alpha[250:, 120:392] = 1  # shoulders
    alpha[60:200, 330:400] = 1  # a cushion beside the head, higher than it
    cx, top, w = matte.head_of(alpha)
    assert abs(cx - 256 / 512) < 0.02 and abs(top - 150 / 384) < 0.01 and abs(w - 112 / 512) < 0.02
    assert matte.head_of(np.zeros((384, 512))) is None
    assert matte.input_size(640, 480) == (512, 384) and matte.input_size(1080, 1920) == (288, 512)


def test_track_frames_last_one_frame_and_the_list_covers_the_video(tmp_path):
    from PIL import Image

    img = Image.new("RGBA", (1080, 1920), (255, 0, 0, 255))
    listing = fx.write_track([(1.0, 2.0, [img, img, img]), (1.5, 3.0, [img]), (4.0, 4.01, [img])], 5.0, tmp_path, "t")
    durations = [float(line.split()[1]) for line in listing.read_text().splitlines() if line.startswith("duration")]
    assert abs(sum(durations) - 5.0) < 0.01
    assert durations[1:3] == [round(1 / 30, 3), round(1 / 30, 3)]  # animation frames, then the hold


def _pixel(video, t, x, y):
    return subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(video), "-frames:v", "1", "-vf",
                           f"crop=2:2:{x}:{y}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                          capture_output=True, check=True).stdout


def test_compose_cuts_between_face_split_and_card(tmp_path):
    take, vis, out = tmp_path / "take.mp4", tmp_path / "vis.mp4", tmp_path / "out.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=640x480:d=6:r=30", "-f", "lavfi",
                    "-i", "sine=d=6", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(take)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=1080x1920:d=6:r=30",
                    "-c:v", "libx264", "-preset", "ultrafast", str(vis)], check=True)
    beats = [{"start": 0.0, "end": 2.0, "words": _w("pehle split"), "text": ""},
             {"start": 2.0, "end": 4.0, "words": _w("ab card", 2.0), "text": ""},
             {"start": 4.0, "end": 6.0, "words": _w("phir face", 4.0), "text": ""}]
    fe.compose(take, out, tmp_path, beats=beats, layouts=["split", "card", "zoom"], visuals=vis)
    assert abs(probe_duration_seconds(out) - 6.0) < 0.2
    blue = lambda px: px[2] > 180 and px[0] < 60  # noqa: E731
    red = lambda px: px[0] > 180 and px[2] < 60  # noqa: E731
    assert blue(_pixel(out, 1.5, 20, 300)) and red(_pixel(out, 1.5, 20, 1700))  # visual on top, face below
    assert blue(_pixel(out, 3.0, 20, 1700))  # card: visual full screen
    assert red(_pixel(out, 5.0, 20, 300))  # face shot


def test_compose_puts_the_tall_word_behind_the_cut_out_creator(tmp_path):
    take, mask, out = tmp_path / "take.mp4", tmp_path / "matte.mp4", tmp_path / "out.mp4"
    box = "drawbox=x=270:y=120:w=100:h=360:color=white:t=fill"  # the "creator", in the middle of a 640x480 take
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=640x480:d=4:r=30", "-f", "lavfi",
                    "-i", "sine=d=4", "-vf", box.replace("white", "green"), "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac", "-shortest", str(take)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=640x480:d=4:r=30", "-vf", box,
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(mask)], check=True)
    beats = [{"start": 0.0, "end": 2.0, "words": _w("Trading discipline"), "text": ""},
             {"start": 2.0, "end": 4.0, "words": _w("Risk management", 2.0), "text": ""}]
    heads = fe.beat_heads(beats, [(0.5, 0.25, 0.16)] * 120, 640, 480)
    fe.compose(take, out, tmp_path, beats=beats, layouts=["zoom", "face"], matte=mask, heads=heads)
    assert abs(probe_duration_seconds(out) - 4.0) < 0.2
    green = lambda px: px[1] > 120 and px[0] < 90 and px[2] < 90  # noqa: E731
    for t in (1.0, 3.0):
        assert green(_pixel(out, t, 540, 1700))  # the creator stays on top, in colour
    corner = _pixel(out, 1.0, 20, 1880)
    assert abs(corner[0] - corner[2]) < 40 and corner[2] < 150  # behind the tall word the room is grey and dimmed


def test_neon_split_keeps_the_creator_in_front_of_the_visual(tmp_path):
    take, mask, vis, out = (tmp_path / f"{n}.mp4" for n in ("take", "matte", "vis", "out"))
    box = "drawbox=x=270:y=60:w=100:h=420:color=white:t=fill"
    for path, src, extra in ((take, "blue:s=640x480", ["-vf", box.replace("white", "green")]), (mask, "black:s=640x480", ["-vf", box]),
                             (vis, "red:s=1080x1920", [])):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={src}:d=6:r=30", *extra, "-c:v", "libx264",
                        "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], check=True)
    beats = [{"start": s, "end": s + 2.0, "words": _w("Python seekho aaj", s), "text": ""} for s in (0.0, 2.0, 4.0)]
    heads = fe.beat_heads(beats, [(0.5, 0.125, 0.16)] * 180, 640, 480)
    facecam_neon.compose(take, out, tmp_path, beats=beats, layouts=["split", "card", "face"], visuals=vis, matte=mask, heads=heads)
    assert abs(probe_duration_seconds(out) - 6.0) < 0.2
    red = lambda px: px[0] > 150 and px[1] < 80  # noqa: E731
    green = lambda px: px[1] > 60 and px[1] > px[0] + 30 and px[1] > px[2] + 30  # noqa: E731
    assert red(_pixel(out, 1.5, 60, 300)) and green(_pixel(out, 1.5, 540, 760))  # visual above, the head over its lower edge
    assert red(_pixel(out, 3.0, 60, 1700))  # card
    assert max(_pixel(out, 5.0, 60, 60)) < 40 and green(_pixel(out, 5.0, 540, 900))  # face: dark top for the caption
