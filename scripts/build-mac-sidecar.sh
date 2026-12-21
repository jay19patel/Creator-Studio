#!/usr/bin/env bash
set -euo pipefail

# Run this on macOS to freeze the Python FastAPI sidecar into dist/creator-studio-sidecar/
# before running `npm run build:mac` inside electron/.
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

python3 -m pip install --upgrade pyinstaller
python3 -m PyInstaller \
  --noconfirm \
  --clean \
  --onedir \
  --name creator-studio-sidecar \
  --collect-all litellm \
  --collect-all googleapiclient \
  app/sidecar.py

echo "Sidecar frozen at $ROOT_DIR/dist/creator-studio-sidecar"
