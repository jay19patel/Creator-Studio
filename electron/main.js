const { app, BrowserWindow, dialog, ipcMain, session, shell } = require("electron");
const { spawn } = require("child_process");
const fs = require("fs");
const http = require("http");
const net = require("net");
const path = require("path");

let mainWindow = null;
let sidecarProc = null;
let apiBaseUrl = "";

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
    BASE_URL: `http://127.0.0.1:${port}`,
    GOOGLE_REDIRECT_URI: `http://127.0.0.1:${port}/channel/callback`,
    PYTHONUNBUFFERED: "1",
  };

  if (app.isPackaged) {
    const exeName = process.platform === "win32" ? "creator-studio-sidecar.exe" : "creator-studio-sidecar";
    const binPath = path.join(process.resourcesPath, "sidecar", exeName);
    sidecarProc = spawn(binPath, ["--host", "127.0.0.1", "--port", String(port)], {
      env,
      stdio: ["ignore", "pipe", "pipe"],
    });
  } else {
    const projectRoot = path.resolve(__dirname, "..");
    const pyBin = resolveDevPython(projectRoot);
    sidecarProc = spawn(pyBin, ["-m", "app.sidecar", "--host", "127.0.0.1", "--port", String(port), "--reload"], {
      cwd: projectRoot,
      env,
      stdio: ["ignore", "pipe", "pipe"],
    });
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
  try {
    sidecarProc.kill("SIGTERM");
  } catch (_) {}
  sidecarProc = null;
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

  mainWindow.loadFile(path.join(__dirname, "renderer", "index.html"), {
    query: { api: apiBaseUrl },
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

ipcMain.handle("open-external", (_event, url) => {
  if (typeof url === "string" && /^https?:\/\//i.test(url)) {
    return shell.openExternal(url);
  }
  return null;
});

ipcMain.handle("choose-folder", async () => {
  const res = await dialog.showOpenDialog(mainWindow, {
    properties: ["openDirectory", "createDirectory"],
    title: "Choose where Creator Studio saves your files",
  });
  return res.canceled ? null : res.filePaths[0];
});

// Opens a folder in Finder (or a file in its default app).
ipcMain.handle("open-path", (_event, target) => (typeof target === "string" ? shell.openPath(target) : null));

app.whenReady().then(async () => {
  session.defaultSession.setPermissionRequestHandler((_wc, permission, callback) => {
    callback(["media", "camera", "microphone"].includes(permission));
  });

  try {
    const port = await findAvailablePort(8084);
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

app.on("before-quit", stopSidecar);
process.on("exit", stopSidecar);
for (const sig of ["SIGINT", "SIGTERM"]) {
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
