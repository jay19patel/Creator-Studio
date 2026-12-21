"""Entrypoint for running the FastAPI backend as an Electron sidecar process."""

from __future__ import annotations

import argparse
import os

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Creator Studio Python Sidecar")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8084")))
    parser.add_argument("--reload", action="store_true", help="dev only: restart when app/ changes")
    args = parser.parse_args()

    if args.reload:
        uvicorn.run("app.main:app", host=args.host, port=args.port, log_level="info", reload=True, reload_dirs=["app"])
        return

    from app.main import app

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
