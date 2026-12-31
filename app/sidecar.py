"""Entrypoint for running the FastAPI backend as an Electron sidecar process."""

from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
import time

import uvicorn


def exit_with_parent(parent_pid: int, interval: float = 2.0) -> threading.Thread | None:
    """Stop the whole sidecar (uvicorn --reload spawns children) once the Electron app is gone.

    Electron normally stops us on quit, but a crash, `kill -9` or a closed terminal skips that, and an
    orphaned sidecar keeps port 8084, pushing the next launch onto a random port that breaks Google OAuth.
    """
    if parent_pid <= 1:
        return None

    def watch() -> None:
        while True:
            time.sleep(interval)
            try:
                os.kill(parent_pid, 0)
            except ProcessLookupError:
                from app.job_control import kill_children

                kill_children()
                if hasattr(os, "killpg"):
                    os.killpg(os.getpgrp(), signal.SIGTERM)  # Electron starts us as our own process group
                os._exit(0)
            except PermissionError:
                pass  # the pid exists but belongs to someone else: still alive

    thread = threading.Thread(target=watch, name="parent-watch", daemon=True)
    thread.start()
    return thread


def main() -> None:
    if sys.argv[1:3] == ["-m", "yt_dlp"]:
        # In the packaged app sys.executable is this program, not Python: act as `python -m yt_dlp` for media_tools.
        from yt_dlp import main as yt_dlp_main

        yt_dlp_main(sys.argv[3:])
        return

    parser = argparse.ArgumentParser(description="Creator Studio Python Sidecar")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8084")))
    parser.add_argument("--reload", action="store_true", help="dev only: restart when app/ changes")
    args = parser.parse_args()
    exit_with_parent(int(os.environ.get("CREATOR_STUDIO_PARENT_PID", "0") or 0))

    if args.reload:
        uvicorn.run("app.main:app", host=args.host, port=args.port, log_level="info", reload=True, reload_dirs=["app"])
        return

    from app.main import app

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
