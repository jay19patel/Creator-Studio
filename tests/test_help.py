"""The in-app Help covers every page and was reviewed after the last app change."""

import importlib.util
import io
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("check_help", Path(__file__).parent.parent / "scripts" / "check_help.py")
check_help = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_help)


def test_help_is_up_to_date():
    assert check_help.problem() == ""


def test_hook_asks_once_when_the_app_changed(monkeypatch, capsys):
    monkeypatch.setattr(check_help, "fingerprint", lambda: "changed")
    for active, key in ((False, "decision"), (True, "systemMessage")):
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"stop_hook_active": active})))
        assert check_help.main(["--hook"]) == 0
        assert key in json.loads(capsys.readouterr().out)


def test_a_page_without_help_is_found(monkeypatch, tmp_path):
    ui = tmp_path / "electron" / "renderer"
    ui.mkdir(parents=True)
    (ui / "app.js").write_text('async function navigate(view) {\n  if (view === "old") await renderOld(main);\n  else if (view === "new-page") renderNew(main);\n  else if (view === "jobs") {\n  }\n}\n')
    (ui / "help.js").write_text('const HELP = {\n  pages: {\n    old: { name: "Old" },\n    jobs: { name: "Jobs" },\n  },\n};\n')
    monkeypatch.setattr(check_help, "ROOT", tmp_path)
    assert check_help.missing_pages() == ["new-page"]
