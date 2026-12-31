const { app, BrowserWindow, dialog, ipcMain, session, shell } = require("electron");
const { spawn } = require("child_process");
const crypto = require("crypto");
const fs = require("fs");
const http = require("http");
const net = require("net");
const path = require("path");

let mainWindow = null;
let sidecarProc = null;
let apiBaseUrl = "";
const sidecarToken = crypto.randomBytes(32).toString("hex");
let allowedWorkspaceRoot = path.join(app.getPath("home"), "Documents", "Creator Studio");

function loadConfiguredWorkspaceRoot() {
  try {
    const settingsPath = path.join(app.getPath("userData"), "settings.json");
    if (!fs.existsSync(settingsPath)) return;
    const raw = JSON.parse(fs.readFileSync(settingsPath, "utf-8"));
    if (raw && typeof raw.workspace_dir === "string" && raw.workspace_dir.trim()) {
      const candidate = raw.workspace_dir.trim().replace(/^~(?=$|\/|\\)/, app.getPath("home"));
      allowedWorkspaceRoot = path.resolve(candidate);
    }
  } catch (err) {
    console.warn("[main] Could not read workspace_dir from settings.json:", err.message);
  }
}

function findAvailablePort(preferred = 8084) {
  const tryListen = (port) =>
    new Promise((resolve, reject) => {
      const server = net.createServer();
      server.unref();
      server.on("error", reject);
      server.listen(port, "127.0.0.1", () => {
        const chosen = server.address().port;
        server.close(() => resolve(chosen));
      });
    });

  return tryListen(preferred).catch(() => tryListen(0));
}

function resolveDevPython(projectRoot) {
  const candidates = [
    path.join(projectRoot, ".venv", "bin", "python"),
    path.join(projectRoot, "venv", "bin", "python"),
    "python3",
  ];
  for (const bin of candidates) {
    if (bin === "python3" || fs.existsSync(bin)) {
      return bin;
    }
  }
  return "python3";
}

function startSidecar(port) {
  const env = {
    ...process.env,
    CREATOR_STUDIO_DATA_DIR: app.getPath("userData"),
    CREATOR_STUDIO_SIDECAR_TOKEN: sidecarToken,
    BASE_URL: `http://127.0.0.1:${port}`,
    GOOGLE_REDIRECT_URI: `http://127.0.0.1:${port}/channel/callback`,
    PYTHONUNBUFFERED: "1",
    // Apps opened from Finder get a bare PATH without Homebrew, where ffmpeg, node and ollama live.
    PATH: [process.env.PATH, ...(process.platform === "darwin" ? ["/opt/homebrew/bin", "/usr/local/bin"] : [])].filter(Boolean).join(path.delimiter),
    // The sidecar exits on its own if this process disappears without stopping it (crash, closed terminal).
    CREATOR_STUDIO_PARENT_PID: String(process.pid),
    // Lets Pillow find Homebrew's fribidi, which it needs to join Hindi / Gujarati letters correctly.
    DYLD_FALLBACK_LIBRARY_PATH: [process.env.DYLD_FALLBACK_LIBRARY_PATH, "/opt/homebrew/lib", "/usr/local/lib", "/usr/lib"]
      .filter(Boolean)
      .join(":"),
  };
  const spawnOpts = {
    env,
    detached: process.platform !== "win32",
    stdio: ["ignore", "pipe", "pipe"],
  };

  if (app.isPackaged) {
    const exeName = process.platform === "win32" ? "creator-studio-sidecar.exe" : "creator-studio-sidecar";
    const binPath = path.join(process.resourcesPath, "sidecar", exeName);
    sidecarProc = spawn(binPath, ["--host", "127.0.0.1", "--port", String(port)], spawnOpts);
  } else {
    const projectRoot = path.resolve(__dirname, "..");
    const pyBin = resolveDevPython(projectRoot);
    sidecarProc = spawn(
      pyBin,
      // Reloading restarts the backend on every code edit, which kills a running render. So it is opt-in.
      ["-m", "app.sidecar", "--host", "127.0.0.1", "--port", String(port), ...(process.env.CREATOR_STUDIO_RELOAD ? ["--reload"] : [])],
      { ...spawnOpts, cwd: projectRoot }
    );
  }

  sidecarProc.stdout.on("data", (chunk) => process.stdout.write(`[sidecar] ${chunk}`));
  sidecarProc.stderr.on("data", (chunk) => process.stderr.write(`[sidecar] ${chunk}`));
  sidecarProc.on("exit", (code) => {
    sidecarProc = null;
    if (code && code !== 0 && mainWindow) {
      dialog.showErrorBox("Python Sidecar Stopped", `Backend exited with code ${code}.`);
    }
  });
}

function waitForHealth(port, timeoutMs = 15000) {
  const started = Date.now();
  return new Promise((resolve, reject) => {
    const poll = () => {
      const req = http.get(`http://127.0.0.1:${port}/health`, (res) => {
        res.resume();
        if (res.statusCode === 200) return resolve();
        retry();
      });
      req.on("error", retry);
      req.setTimeout(1000, () => {
        req.destroy();
        retry();
      });
    };
    const retry = () => {
      if (Date.now() - started > timeoutMs) {
        return reject(new Error("Timed out waiting for Python backend sidecar."));
      }
      setTimeout(poll, 150);
    };
    poll();
  });
}

function stopSidecar() {
  if (!sidecarProc) return;
  const proc = sidecarProc;
  sidecarProc = null;
  try {
    if (process.platform !== "win32" && proc.pid) {
      // Kill the entire process group so uvicorn --reload children never linger as zombies.
      process.kill(-proc.pid, "SIGTERM");
    } else {
      proc.kill("SIGTERM");
    }
  } catch (err) {
    if (err && err.code !== "ESRCH") {
      console.warn("[main] Failed to stop sidecar process group:", err.message);
    }
  }
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1320,
    height: 860,
    minWidth: 960,
    minHeight: 640,
    backgroundColor: "#f6f7f9",
    titleBarStyle: process.platform === "darwin" ? "hiddenInset" : "default",
    trafficLightPosition: { x: 16, y: 20 },
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.loadFile(path.join(__dirname, "renderer", "index.html"));

  // The window only ever shows our own page. Links open in the browser through "open-external".
  mainWindow.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  mainWindow.webContents.on("will-navigate", (event) => event.preventDefault());

  // The page blocks closing while a recording is not saved yet; ask instead of silently refusing.
  mainWindow.webContents.on("will-prevent-unload", (event) => {
    const choice = dialog.showMessageBoxSync(mainWindow, {
      type: "warning",
      buttons: ["Keep recording", "Discard and close"],
      defaultId: 0,
      cancelId: 0,
      message: "Your recording is not uploaded yet.",
      detail: "Closing now deletes it.",
    });
    if (choice === 1) event.preventDefault();
  });

  mainWindow.on("focus", () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send("window-focused");
    }
  });

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

ipcMain.on("get-sidecar-config", (event) => {
  const fromMainFrame = mainWindow && !mainWindow.isDestroyed() && event.senderFrame === mainWindow.webContents.mainFrame;
  event.returnValue = fromMainFrame ? { apiBase: apiBaseUrl, apiToken: sidecarToken } : { apiBase: "", apiToken: "" };
});

ipcMain.handle("open-external", (_event, url) => {
  if (typeof url === "string" && /^https?:\/\//i.test(url)) {
    return shell.openExternal(url);
  }
  return null;
});

ipcMain.handle("choose-video", async () => {
  const res = await dialog.showOpenDialog(mainWindow, {
    properties: ["openFile"],
    title: "Choose the long video to cut",
    filters: [{ name: "Videos", extensions: ["mp4", "mov", "m4v", "webm", "mkv"] }],
  });
  return res.canceled ? null : res.filePaths[0] || null;
});

ipcMain.handle("choose-folder", async () => {
  const res = await dialog.showOpenDialog(mainWindow, {
    properties: ["openDirectory", "createDirectory"],
    title: "Choose where Creator Studio saves your files",
  });
  if (res.canceled || !res.filePaths[0]) return null;
  allowedWorkspaceRoot = path.resolve(res.filePaths[0]);
  return allowedWorkspaceRoot;
});

// Reveals a folder/file strictly inside the configured workspace directory.
ipcMain.handle("open-path", (_event, target) => {
  if (typeof target !== "string" || !target.trim()) return "Invalid path";
  const resolved = path.resolve(target);
  const root = path.resolve(allowedWorkspaceRoot);
  if (resolved !== root && !resolved.startsWith(root + path.sep)) {
    return "Blocked: path is outside workspace folder";
  }
  if (!fs.existsSync(resolved)) return "Path not found";
  const stats = fs.statSync(resolved);
  if (stats.isDirectory()) {
    return shell.openPath(resolved);
  }
  shell.showItemInFolder(resolved);
  return "";
});

// One app at a time: a second backend on the same database would mark the first one's running jobs as failed.
const isFirstInstance = app.requestSingleInstanceLock();
if (!isFirstInstance) app.quit();
app.on("second-instance", () => {
  if (!mainWindow) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.focus();
});

app.whenReady().then(async () => {
  if (!isFirstInstance) return;
  loadConfiguredWorkspaceRoot();
  session.defaultSession.setPermissionRequestHandler((_wc, permission, callback) => {
    callback(["media", "camera", "microphone", "clipboard-sanitized-write"].includes(permission));
  });

  try {
    const port = await findAvailablePort(8084);
    if (port !== 8084) {
      console.warn(`[main] Preferred port 8084 is busy; using fallback port ${port}. Web OAuth redirect URIs expecting 8084 may fail.`);
    }
    apiBaseUrl = `http://127.0.0.1:${port}`;
    startSidecar(port);
    await waitForHealth(port);
    createWindow();
  } catch (err) {
    dialog.showErrorBox("Creator Studio Startup Error", err.message || String(err));
    stopSidecar();
    app.quit();
  }
});

app.on("activate", () => {
  if (BrowserWindow.getAllWindows().length === 0 && apiBaseUrl) {
    createWindow();
  }
});

app.on("will-quit", stopSidecar); // not before-quit: the user can still cancel closing to keep a recording
process.on("exit", stopSidecar);
for (const sig of ["SIGINT", "SIGTERM", "SIGHUP"]) {
  process.on(sig, () => {
    stopSidecar();
    app.quit();
  });
}
app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    stopSidecar();
    app.quit();
  }
});
