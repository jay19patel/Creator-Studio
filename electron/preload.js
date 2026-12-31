const { contextBridge, ipcRenderer } = require("electron");

const sidecarCfg = ipcRenderer.sendSync("get-sidecar-config") || {};
const apiBase = sidecarCfg.apiBase || "http://127.0.0.1:8084";
const apiToken = sidecarCfg.apiToken || "";

contextBridge.exposeInMainWorld("studioDesktop", {
  platform: process.platform,
  apiBase,
  apiToken,
  openExternal: (url) => ipcRenderer.invoke("open-external", url),
  chooseVideo: () => ipcRenderer.invoke("choose-video"),
  chooseFolder: () => ipcRenderer.invoke("choose-folder"),
  openPath: (target) => ipcRenderer.invoke("open-path", target),
  onWindowFocus: (handler) => {
    ipcRenderer.on("window-focused", handler);
  },
});
