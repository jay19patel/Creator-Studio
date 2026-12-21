# Creator Studio (Mac Desktop App)

A minimal **Electron + Python FastAPI Sidecar** desktop application for YouTube creators. No Docker, Redis, Celery, or `.env` editing required — everything is configured directly from the in-app **Setup & Settings** page.

## Architecture

- **Desktop Shell (`electron/`)**: Electron (`main.js`, `preload.js`) manages the macOS window, camera/mic permissions, system browser OAuth, and spawns the Python FastAPI sidecar on `127.0.0.1` (preferring port `8084`).
- **Desktop UI (`electron/renderer/`)**: Minimal YouTube Studio dark-mode UI (`index.html`, `styles.css`, `app.js`) with a first-launch **Setup & Settings** page, Dashboard, Channel Analytics, Script Studio, Facecam Teleprompter, Sources, Copyright Checks, and Background Jobs.
- **Python Sidecar (`app/`)**:
  - `app/sidecar.py`: Uvicorn entrypoint launched by Electron.
  - `app/worker.py`: In-process `ThreadPoolExecutor` background runner writing job status to SQLite (`BackgroundJob`).
  - `app/config.py`: Persists UI-configured credentials, LLM settings, auto-generated `secret_key` / `encryption_key`, and paths inside `userData/settings.json` (`~/Library/Application Support/Creator Studio/settings.json` on Mac).
  - `app/tasks.py`: YouTube Data API channel sync (`task_sync_youtube_channel`) plus scaffolded `TODO` pipelines for AI video rendering, URL clipping, regeneration, daily news, and copyright checks.

## Local Development

```bash
# 1. Python sidecar dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. Launch Electron desktop app
cd electron
npm install
npm start
```

On first launch, the app opens directly on **Setup & Settings** where you can enter Google OAuth credentials, pick a local (`ollama/qwen2.5:3b`) or cloud LLM, or click **Continue to Studio** to use local features immediately.

## Packaging for MacBook (`.dmg`)

Run on macOS:

```bash
# 1. Freeze the Python sidecar into dist/creator-studio-sidecar/
./scripts/build-mac-sidecar.sh

# 2. Build the arm64/x64 .dmg in electron/dist/
cd electron
npm install
npm run build:mac
```

## Google OAuth Setup (Optional)

In Google Cloud Console, create an OAuth client and add the redirect URI shown on the in-app **Setup & Settings** page:
- `http://127.0.0.1:8084/auth/callback`

Enable **Google Drive API** and **YouTube Data API v3**.
