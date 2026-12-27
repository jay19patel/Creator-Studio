#!/usr/bin/env bash
set -euo pipefail

# Run this on macOS to freeze the Python FastAPI sidecar into dist/creator-studio-sidecar/
# before running `npm run build:mac` inside electron/.
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON="${PYTHON:-python3}"
"$PYTHON" -m PyInstaller --version >/dev/null 2>&1 || "$PYTHON" -m pip install pyinstaller
# The explainer folder (animation runtime, CSS, fonts) is data, so PyInstaller skips it unless told.
# onnxruntime runs the facecam matte (matte.py); its native libraries must come along.
"$PYTHON" -m PyInstaller \
  --noconfirm \
  --clean \
  --onedir \
  --name creator-studio-sidecar \
  --collect-all litellm \
  --collect-all googleapiclient \
  --collect-all yt_dlp \
  --collect-all faster_whisper \
  --collect-all vosk \
  --collect-all onnxruntime \
  --add-data "$ROOT_DIR/app/studio_engine/explainer:app/studio_engine/explainer" \
  app/sidecar.py

echo "Sidecar frozen at $ROOT_DIR/dist/creator-studio-sidecar"
