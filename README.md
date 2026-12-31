# Creator Studio (Mac Desktop App)

A minimal **Electron + Python FastAPI Sidecar** desktop application for YouTube creators. No Docker, Redis, Celery, or `.env` editing required — everything is configured directly from the in-app **Setup & Settings** page.

## How a video is made

| | |
|---|---|
| **1. Give a script**<br>Type a topic and AI writes it, or paste your own words.<br><br><img src="docs/screens/1-new.webp" alt="1. Give a script"> | **2. AI video or Facecam?**<br>You choose when you start. The app picks the look, music and clips.<br><br><img src="docs/screens/2-choose.webp" alt="2. AI video or Facecam?"> |
| **3a. AI video: check the plan**<br>The look, style, voice and music are already picked. Press **Make my video**.<br><br><img src="docs/screens/3-plan.webp" alt="3a. AI video: check the plan"> | **Check the files**<br>Matching library files are attached to each line. The yellow box lists what is missing.<br><br><img src="docs/screens/4-files.webp" alt="Check the files"> |
| **3b. Facecam: read and record**<br>Blue words are next, green words are said, and it stops when you stop. The yellow box shows the pose and voice for each line. You can also upload a video you already have.<br><br><img src="docs/screens/5-prompter.webp" alt="3b. Facecam: read and record"> | **4. Watch and approve**<br>The pipeline stops here after the copyright check. It uploads only after you approve.<br><br><img src="docs/screens/6-approve.webp" alt="4. Watch and approve"> |

By default a video gets the **Neon marker** look (neon captions, highlighted notes, textured rooms) and a tutorial gets the **3D tutorial** look (isometric diagrams); any line that says "Step one" is drawn in 3D too. The other looks can be chosen with **Edit look and music**. These scenes come from two AI videos:

![Four scenes from two AI videos with different looks](docs/screens/8-result.webp)

If you are stuck, press **Help** at the top right of any page. The screenshots use demo data.

## Architecture

- **Desktop Shell (`electron/`)**: Electron (`main.js`, `preload.js`) manages the macOS window, camera/mic permissions, system browser OAuth, and spawns the Python FastAPI sidecar on `127.0.0.1` (preferring port `8084`).
- **Desktop UI (`electron/renderer/`)**: Minimal YouTube Studio dark-mode UI (`index.html`, `styles.css`, `app.js`) with a first-launch **Setup & Settings** page, Dashboard, Calendar, Content library, Channel analytics and profile, Trending, Strategy, Pipeline, Asset library, Facecam teleprompter, and Background jobs.
- **Python Sidecar (`app/`)**:
  - `app/sidecar.py`: Uvicorn entrypoint launched by Electron.
  - `app/worker.py`: In-process `ThreadPoolExecutor` background runner writing job status to SQLite (`BackgroundJob`).
  - `app/config.py`: Persists UI-configured credentials, LLM settings, auto-generated `secret_key` / `encryption_key`, and paths inside `userData/settings.json` (`~/Library/Application Support/Creator Studio/settings.json` on Mac).
  - `app/tasks.py`: one background task per job: channel sync, AI Shorts, clips and remakes from a URL, facecam editing, PDF packs, banner rotation, and copyright checks.
  - `app/agents/`: the Growth agent (video ideas) and the six-stage pipeline (Research, Script, Production, Review, Publish, Learn).
  - `app/agents/planner.py`: turns one description into a week or month of dated videos, and starts each one's pipeline run 1 to 7 days before its publish time. You approve every video.
  - `app/studio_engine/director.py`: plans a video from its script: picks the look, music, library files and acting directions.
  - `app/studio_engine/voice_track.py`: the teleprompter that follows your voice. It listens offline with [Vosk](https://alphacephei.com/vosk/), matches the script by sound (Hindi, Hinglish, Gujarati, English), and lists the pauses to cut.
  - `app/studio_engine/`: narration, scene planning, HyperFrames rendering, and FFmpeg mixing.
  - `app/scheduler.py`: starts planned videos, and runs due syncs, banner rotations, idea refreshes, and pipeline stages every 30 seconds.

## Local Development

```bash
make dev    # venv + dependencies + npm install, then opens the desktop app
make prod   # freezes the Python backend and builds the .dmg in electron/dist/
```

Needs `uv`, Node 22.19 or later, FFmpeg (`brew install ffmpeg`) and, for local AI, [Ollama](https://ollama.com/download).

### In-app Help

The **Help** button shows `electron/renderer/help.js`. When the app changes, a Claude Code Stop hook (`.claude/settings.json`) asks Claude to review that file, and the tests fail until someone does. After reviewing it, run `python3 scripts/check_help.py --reviewed`.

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

Enable **YouTube Data API v3** (needed for channel stats, uploads and scheduling) and **YouTube Analytics API** (needed for watch time, subscribers and traffic sources).

In the Calendar, **YouTube** mode uploads the video now as private, and YouTube makes it public at the chosen time. **Local plan** is only a reminder and uploads nothing.
