const { contextBridge, ipcRenderer } = require("electron");

const params = new URLSearchParams(window.location.search);
const apiBase = params.get("api") || "http://127.0.0.1:8084";

contextBridge.exposeInMainWorld("studioDesktop", {
  platform: process.platform,
  apiBase,
  openExternal: (url) => ipcRenderer.invoke("open-external", url),
  chooseFolder: () => ipcRenderer.invoke("choose-folder"),
  openPath: (target) => ipcRenderer.invoke("open-path", target),
  onWindowFocus: (handler) => {
    ipcRenderer.on("window-focused", handler);
  },
});
