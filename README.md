# Creator Studio (Mac Desktop App)

A minimal **Electron + Python FastAPI Sidecar** desktop application for YouTube creators. No Docker, Redis, Celery, or `.env` editing required — everything is configured directly from the in-app **Setup & Settings** page.

## Architecture

- **Desktop Shell (`electron/`)**: Electron (`main.js`, `preload.js`) manages the macOS window, camera/mic permissions, system browser OAuth, and spawns the Python FastAPI sidecar on `127.0.0.1` (preferring port `8084`).
- **Desktop UI (`electron/renderer/`)**: Minimal YouTube Studio dark-mode UI (`index.html`, `styles.css`, `app.js`) with a first-launch **Setup & Settings** page, Dashboard, Calendar, Content library, Channel analytics and profile, Trending, Strategy, Pipeline, Asset library, Facecam teleprompter, and Background jobs.
- **Python Sidecar (`app/`)**:
  - `app/sidecar.py`: Uvicorn entrypoint launched by Electron.
  - `app/worker.py`: In-process `ThreadPoolExecutor` background runner writing job status to SQLite (`BackgroundJob`).
  - `app/config.py`: Persists UI-configured credentials, LLM settings, auto-generated `secret_key` / `encryption_key`, and paths inside `userData/settings.json` (`~/Library/Application Support/Creator Studio/settings.json` on Mac).
  - `app/tasks.py`: one background task per job: channel sync, AI Shorts, clips and remakes from a URL, facecam editing, PDF packs, banner rotation, and copyright checks.
  - `app/agents/`: the Growth agent (video ideas) and the six-stage pipeline (Research, Script, Production, Review, Publish, Learn).
  - `app/studio_engine/`: narration, scene planning, HyperFrames rendering, and FFmpeg mixing.
  - `app/scheduler.py`: runs due syncs, banner rotations, advisor briefs, idea refreshes, and pipeline stages every 30 seconds.

## Local Development

```bash
make dev    # venv + dependencies + npm install, then opens the desktop app
make prod   # freezes the Python backend and builds the .dmg in electron/dist/
```

Needs `uv`, Node 22.19 or later, FFmpeg (`brew install ffmpeg`) and, for local AI, [Ollama](https://ollama.com/download).

Run the tests with `.venv/bin/python -m pytest`. GitHub Actions runs them on every push.

### HyperFrames (needed for AI Shorts)

AI Shorts are rendered with [HyperFrames](https://www.npmjs.com/package/hyperframes), which also needs Google Chrome:

```bash
mkdir -p ~/hyperframes && cd ~/hyperframes && npm install hyperframes
```

Then enter that folder in Settings → **Advanced** → HyperFrames folder. Settings → System status shows if it was found.

## Where your files go

Everything the app makes is saved in one visible folder, **~/Documents/Creator Studio** by default (change it in Settings or My files):

```
Recordings/0007-my-title/recording.webm + script.txt
Shorts/  Videos/  Reports/
```

The database and settings stay private in `~/Library/Application Support/Creator Studio/`. There is no cloud storage and no Google Drive.

## Local AI

Settings → **Local AI (Ollama)** detects Ollama, lists installed models, downloads recommended ones with a progress bar, and tests the model. Cloud keys (OpenAI / Claude / Gemini) are optional under *Advanced*.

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

## YouTube connection (Optional)

In Google Cloud Console, create an OAuth client and add the redirect URI shown on the in-app **Setup & Settings** page:
- `http://127.0.0.1:8084/channel/callback`

Enable **YouTube Data API v3** (needed for Channel analytics, uploads and scheduling).

In the Calendar, **YouTube** mode uploads the video now as private, and YouTube makes it public at the chosen time. **Local plan** is only a reminder and uploads nothing.
