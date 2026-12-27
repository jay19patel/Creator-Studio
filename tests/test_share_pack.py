"""Share packs: export chosen items as a .zip, import someone else's pack (adds only), and refuse unsafe packs."""

import io
import json
import re
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import asset_library, share_pack
from app.main import app
from app.models import ContentAsset, MediaAsset

client = TestClient(app)


def _pack(manifest, files=()) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if manifest is not None:
            zf.writestr("manifest.json", json.dumps(manifest))
        for name, data in dict(files).items():
            zf.writestr(name, data)
    return buf.getvalue()


def _manifest(assets=(), scripts=(), **kw):
    return {"format": share_pack.FORMAT, "version": share_pack.VERSION, "assets": list(assets), "scripts": list(scripts), **kw}


def _inspect(data: bytes):
    return client.post("/api/share-pack/inspect", files={"file": ("pack.zip", data, "application/zip")})


def _pending(env):
    return list((env.tmp / "share-packs").glob("*.zip"))


def test_export_then_import_round_trip_with_selection(env):
    db, uid = env.db, env.user.id
    chart = asset_library.store_upload(db, uid, kind="image", filename="chart.png", stream=io.BytesIO(b"png-bytes"), tags="chart, nifty")
    chart.rights_confirmed = True
    logo = asset_library.store_upload(db, uid, kind="logo", filename="logo.png", stream=io.BytesIO(b"logo"))
    work = env.tmp / "ws" / "Shorts" / "0001-x"
    work.mkdir(parents=True)
    (work / "video.mp4").write_bytes(b"mp4-data")
    (work / "thumb.png").write_bytes(b"thumb")
    script = ContentAsset(owner_id=uid, title="T-share", kind="short", source_type="script", script_text="Line one.",
                          style="tutorial", status="done", output_path=str(work / "video.mp4"), thumbnail_path=str(work / "thumb.png"),
                          youtube_description="desc", youtube_tags="a, b", youtube_visibility="unlisted", youtube_video_id="abc")
    db.add(script)
    db.commit()

    choices = client.get("/api/share-pack").json()
    assert {a["id"] for a in choices["assets"]} >= {chart.id, logo.id}
    assert next(s for s in choices["scripts"] if s["id"] == script.id)["media_bytes"] == len(b"mp4-data") + len(b"thumb")

    assert client.post("/api/share-pack/export", json={}).status_code == 400
    res = client.post("/api/share-pack/export", json={"asset_ids": [chart.id], "script_ids": [script.id], "include_media": True})
    assert res.status_code == 200, res.text
    assert re.search(r'filename="creator-studio-pack-\d{8}-\d{4}\.zip"', res.headers["content-disposition"])
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        m = json.loads(zf.read("manifest.json"))
        assert [a["title"] for a in m["assets"]] == ["chart"]  # the logo was not ticked
        assert m["assets"][0]["rights_confirmed"] is True and zf.read(m["assets"][0]["file"]) == b"png-bytes"
        s = m["scripts"][0]
        assert s["script_text"] == "Line one." and s["youtube_visibility"] == "unlisted" and "youtube_video_id" not in s
        assert zf.read(s["video"]) == b"mp4-data" and s["thumbnail"].startswith("videos/")
    no_media = client.post("/api/share-pack/export", json={"script_ids": [script.id], "include_media": False})
    with zipfile.ZipFile(io.BytesIO(no_media.content)) as zf:
        assert json.loads(zf.read("manifest.json"))["scripts"][0]["video"] is None and len(zf.namelist()) == 1

    summary = _inspect(res.content).json()
    assert summary["assets"][0]["duplicate"] is True  # the same chart is already in the library
    assert summary["scripts"][0]["has_video"] and len(_pending(env)) == 1
    before = db.query(MediaAsset).filter(MediaAsset.owner_id == uid).count()
    out = client.post("/api/share-pack/import", json={"token": summary["token"], "assets": [0], "scripts": [0]}).json()
    assert out == {"imported": {"assets": 1, "scripts": 1}, "skipped": []}
    assert db.query(MediaAsset).filter(MediaAsset.owner_id == uid).count() == before + 1  # merged, nothing replaced
    new = db.query(MediaAsset).filter(MediaAsset.owner_id == uid).order_by(MediaAsset.id.desc()).first()
    assert new.id != chart.id and Path(new.file_path).read_bytes() == b"png-bytes" and new.tags == "chart, nifty" and not new.rights_confirmed
    copy = db.query(ContentAsset).filter(ContentAsset.title == "T-share", ContentAsset.id != script.id).one()
    assert copy.owner_id == uid and copy.status == "done" and copy.youtube_video_id == "" and copy.style == "tutorial"
    assert Path(copy.output_path).read_bytes() == b"mp4-data" and Path(copy.output_path).is_relative_to(env.tmp / "ws" / "Shorts")
    assert Path(copy.thumbnail_path).read_bytes() == b"thumb"
    assert not _pending(env)  # the uploaded pack is deleted after import
    again = client.post("/api/share-pack/import", json={"token": summary["token"], "assets": [0]})
    assert again.status_code == 400 and "expired" in again.json()["detail"]


def test_import_only_the_ticked_items_and_skips_wrong_file_types(env):
    files = {"assets/image/001-a.png": b"aaa", "assets/image/002-b.png": b"bbb", "assets/image/003-c.sh": b"rm -rf /"}
    assets = [{"kind": "image", "title": t, "file": f} for t, f in zip(("a", "b", "evil"), files)]
    scripts = [{"title": "T-only-text", "kind": "weird", "source_type": "rm", "script_text": "Hi", "video": None}]
    summary = _inspect(_pack(_manifest(assets, scripts), files)).json()
    assert [a["duplicate"] for a in summary["assets"]] == [False, False, False]
    out = client.post("/api/share-pack/import", json={"token": summary["token"], "assets": [1, 2, 99], "scripts": [0]}).json()
    assert out["imported"] == {"assets": 1, "scripts": 1}
    assert out["skipped"][0]["title"] == "evil" and "must be one of" in out["skipped"][0]["reason"]
    titles = [a.title for a in env.db.query(MediaAsset).filter(MediaAsset.owner_id == env.user.id)]
    assert titles == ["b"]
    row = env.db.query(ContentAsset).filter(ContentAsset.title == "T-only-text").one()
    assert (row.kind, row.source_type, row.status, row.output_path) == ("short", "script", "draft", "")


@pytest.mark.parametrize("data, msg", [
    (b"not a zip at all", "not a .zip"),
    (_pack(None, {"assets/image/a.png": b"x"}), "no manifest.json"),
    (_pack({"format": "other", "version": 1}), "not a Creator Studio share pack"),
    (_pack(_manifest(version=2)), "version 2"),
    (_pack(_manifest(assets="nope")), "damaged"),
    (_pack(_manifest([{"kind": "virus", "file": "assets/virus/a.png"}]), {"assets/virus/a.png": b"x"}), "unknown asset type"),
    (_pack(_manifest([{"kind": "image", "file": "../../etc/passwd"}])), "unsafe"),
    (_pack(_manifest([{"kind": "image", "file": "assets/image/../../../x.png"}]), {"assets/image/../../../x.png": b"x"}), "unsafe"),
    (_pack(_manifest([{"kind": "image", "file": "/abs/x.png"}]), {"/abs/x.png": b"x"}), "unsafe"),
    (_pack(_manifest([{"kind": "image", "file": "videos/x.png"}]), {"videos/x.png": b"x"}), "unsafe"),
    (_pack(_manifest([{"kind": "image", "file": "assets\\image\\x.png"}])), "unsafe"),
    (_pack(_manifest(scripts=[{"title": "t", "video": "assets/image/x.mp4"}]), {"assets/image/x.mp4": b"x"}), "unsafe"),
    (_pack(_manifest(scripts=[{"title": "t", "video": "videos/run.sh"}]), {"videos/run.sh": b"x"}), "unsafe"),
    (_pack(_manifest([{"kind": "image", "file": "assets/image/missing.png"}])), "missing"),
])
def test_bad_or_unsafe_packs_are_rejected_and_deleted(env, data, msg):
    res = _inspect(data)
    assert res.status_code == 400 and msg.lower() in res.json()["detail"].lower()
    assert not _pending(env)


def test_size_limits_are_checked_from_the_zip_index_before_reading(env, monkeypatch):
    files = {"assets/image/a.png": b"x" * 10_000, "assets/image/b.png": b"y" * 10_000}
    pack = _pack(_manifest([{"kind": "image", "file": f} for f in files]), files)  # deflated: tiny zip, big contents
    assert len(pack) < 1_000
    monkeypatch.setattr(asset_library, "MAX_UPLOAD_BYTES", 9_999)
    assert "1 GB limit" in _inspect(pack).json()["detail"]
    monkeypatch.setattr(asset_library, "MAX_UPLOAD_BYTES", 10_000)
    monkeypatch.setattr(share_pack, "MAX_PACK_BYTES", 15_000)
    assert "unpacks to more than" in _inspect(pack).json()["detail"]
    monkeypatch.setattr(share_pack, "MAX_PACK_BYTES", 100)
    assert "larger than the 4 GB limit" in _inspect(pack).json()["detail"]  # the upload itself is capped too
    assert not _pending(env)


def test_new_inspect_replaces_an_unfinished_one_and_discard_deletes_it(env):
    first = _inspect(_pack(_manifest())).json()["token"]
    second = _inspect(_pack(_manifest())).json()["token"]
    assert [p.stem for p in _pending(env)] == [second] and first != second
    assert client.delete(f"/api/share-pack/import/{second}").json() == {"ok": True}
    assert not _pending(env)
    assert client.post("/api/share-pack/import", json={"token": "../../settings"}).status_code == 400
