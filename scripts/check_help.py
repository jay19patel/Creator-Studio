#!/usr/bin/env python3
"""Keeps the in-app Help (electron/renderer/help.js) in step with the app.

  check_help.py             exit 1 if a page has no help, or the app changed since Help was reviewed
  check_help.py --reviewed  save "Help was reviewed for the app as it is now"
  check_help.py --hook      Claude Code Stop hook: asks Claude to review Help before it finishes
"""

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STAMP = ROOT / "scripts" / "help_reviewed.txt"
SOURCES = ("app/**/*.py", "app/studio_engine/explainer/*.js", "electron/*.js", "electron/renderer/app.js", "electron/renderer/index.html")


def fingerprint() -> str:
    digest = hashlib.sha256()
    for path in sorted({p for pattern in SOURCES for p in ROOT.glob(pattern)}):
        digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def missing_pages() -> list[str]:
    app = (ROOT / "electron/renderer/app.js").read_text(encoding="utf-8")
    pages = (ROOT / "electron/renderer/help.js").read_text(encoding="utf-8").split("pages: {", 1)[1]
    navigate = app.split("async function navigate(", 1)[1].split("\n}\n", 1)[0]
    views = re.findall(r'if \(view === "([\w-]+)"\) (?:await )?(?:render|\{)', navigate)
    return [v for v in dict.fromkeys(views) if not re.search(rf'^    "?{re.escape(v)}"?: \{{', pages, re.M)]


def problem() -> str:
    missing = missing_pages()
    if missing:
        return f"These pages have no entry in HELP.pages in electron/renderer/help.js: {', '.join(missing)}."
    if not STAMP.exists() or STAMP.read_text(encoding="utf-8").strip() != fingerprint():
        return (
            "The app changed after its Help was last reviewed. Compare the change (git diff) with electron/renderer/help.js. "
            "If a flow, page, button, default or requirement is different, update the Help text in the same simple Hinglish. "
            "Then run: python3 scripts/check_help.py --reviewed"
        )
    return ""


def main(args: list[str]) -> int:
    if "--reviewed" in args:
        if missing := missing_pages():
            print(f"Not saved. Add help for: {', '.join(missing)}")
            return 1
        STAMP.write_text(fingerprint() + "\n", encoding="utf-8")
        print("Help marked as reviewed.")
        return 0
    found = problem()
    if "--hook" in args:
        # Ask once per stop, so Claude can never be stuck in a loop.
        again = json.load(sys.stdin).get("stop_hook_active")
        if found:
            print(json.dumps({"systemMessage": f"Help is still out of date. {found}"} if again else {"decision": "block", "reason": found}))
        return 0
    if found:
        print(found)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
