const desktop = window.studioDesktop || {
  platform: "web",
  apiBase: "http://127.0.0.1:8084",
  apiToken: "",
  openExternal: (url) => window.open(url, "_blank"),
  onWindowFocus: () => {},
  chooseVideo: async () => null,
  chooseFolder: async () => null,
  openPath: () => {},
};

if (desktop.platform === "darwin") {
  document.body.classList.add("platform-darwin");
}

const state = {
  view: "dashboard",
  dashboardTagsPage: 1,
  channelRange: "all",
  channelVideosPage: 1,
  channelTagsPage: 1,
  channelVideoQuery: "",
  channelTagFilter: "all",
  commentsPage: 1,
  calendarMonth: "",
  calendarSelectedDate: "",
  calendarListPage: 1,
  jobsPage: 1,
  jobsFilter: "all",
  pipelineFilter: "all",
  pipelineQuery: "",
  pipelineData: null,
  kindFilter: "all",
  dashboardAssetsPage: 1,
  pipelinePage: 1,
  trail: [],
  crumb: {},
  create: {},
  trendsMode: "niche",
  trendsQuery: "",
  trendsKind: "all",
  trendsOrder: "viewCount",
  trendsRegion: "IN",
  trendsPage: 1,
  trendsForceRefresh: false,
  trendsSignedOut: false,
  trendsShowAllTopics: false,
  activeProfileChannelId: null,
  bootstrap: null,
  tabs: {},
  assetKind: "all",
  voiceAudio: null,
  activeRecordId: null,
  activeScriptId: null,
  activeDirectorId: null,
  directorPrefer: "",
  activeCommentsVideoId: null,
  jobsTimer: null,
  refreshAi: null,
  refreshStatus: null,
  ytWarning: "",
  stopCamera: null,
  unsavedRecording: false,
  profilePollTimer: null,
  profilePollCount: 0,
};

const RANGE_OPTIONS = [
  { key: "all", label: "All time" },
  { key: "1y", label: "1 Year" },
  { key: "6m", label: "6 Months" },
  { key: "1m", label: "1 Month" },
  { key: "1w", label: "1 Week" },
  { key: "today", label: "Today" },
];

function fmtRelative(iso) {
  if (!iso) return "Never";
  const diffSec = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
  if (diffSec < 60) return "Just now";
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  return `${Math.floor(diffHr / 24)}d ago`;
}

function fmtSyncInterval(minutes) {
  const m = Number(minutes || 0);
  if (m <= 0) return "Manual only";
  if (m >= 60) return `Auto: ${m / 60}h`;
  return `Auto: ${m}m`;
}

function renderRangeBar(activeKey, attrName) {
  return `<div class="range-bar" role="group" aria-label="Time range">
    ${RANGE_OPTIONS.map((opt) => `
      <button type="button" class="range-pill ${activeKey === opt.key ? "active" : ""}" ${attrName}="${opt.key}">${esc(opt.label)}</button>
    `).join("")}
  </div>`;
}

function buildPageList(current, total) {
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1);
  const pages = new Set([1, total, current, current - 1, current + 1]);
  const sorted = [...pages].filter((p) => p >= 1 && p <= total).sort((a, b) => a - b);
  const out = [];
  for (let i = 0; i < sorted.length; i += 1) {
    if (i > 0 && sorted[i] - sorted[i - 1] > 1) out.push("...");
    out.push(sorted[i]);
  }
  return out;
}

function renderPagination(pageInfo, scope, extraClass = "") {
  if (!pageInfo || pageInfo.total === 0 || pageInfo.total_pages <= 1) return "";
  const start = (pageInfo.page - 1) * pageInfo.page_size + 1;
  const end = Math.min(pageInfo.total, pageInfo.page * pageInfo.page_size);
  const pages = buildPageList(pageInfo.page, pageInfo.total_pages);
  return `
    <div class="pagination-bar ${extraClass}">
      <span class="pagination-info tabular-nums">Showing ${start}–${end} of ${fmtNum(pageInfo.total)}</span>
      <div class="pagination-controls">
        <button type="button" class="page-btn" data-page-scope="${scope}" data-page="${pageInfo.page - 1}" ${pageInfo.has_prev ? "" : "disabled"}>Prev</button>
        ${pages.map((p) => (
          p === "..."
            ? `<span class="page-ellipsis">…</span>`
            : `<button type="button" class="page-btn ${p === pageInfo.page ? "active" : ""}" data-page-scope="${scope}" data-page="${p}">${p}</button>`
        )).join("")}
        <button type="button" class="page-btn" data-page-scope="${scope}" data-page="${pageInfo.page + 1}" ${pageInfo.has_next ? "" : "disabled"}>Next</button>
      </div>
    </div>`;
}

function bindPagination(root, scope, onPage) {
  root.querySelectorAll(`[data-page-scope="${scope}"][data-page]`).forEach((btn) => {
    btn.onclick = () => {
      if (btn.disabled) return;
      const next = Number(btn.getAttribute("data-page"));
      if (next >= 1) onPage(next);
    };
  });
}

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

// Row selection with a "n selected" bar. Returns a function giving the checked boxes.
function bindBulk(root, { pick, all, bar, count }) {
  const picks = () => [...root.querySelectorAll(pick)];
  const chosen = () => picks().filter((c) => c.checked);
  const allBox = root.querySelector(all);
  const sync = () => {
    const n = chosen().length;
    root.querySelector(bar).hidden = n === 0;
    root.querySelector(count).textContent = `${n} selected`;
    allBox.checked = n > 0 && n === picks().length;
    allBox.indeterminate = n > 0 && n < picks().length;
  };
  picks().forEach((c) => { c.onchange = sync; });
  allBox.onchange = () => { picks().forEach((c) => { c.checked = allBox.checked; }); sync(); };
  return chosen;
}

function reportDeletes(res) {
  const ok = res.results.filter((r) => r.ok).length;
  const bad = res.results.filter((r) => !r.ok);
  const freed = res.freed_bytes ? ` · freed ${fmtBytes(res.freed_bytes)}` : "";
  showToast(bad.length ? `${ok} deleted, ${bad.length} skipped: ${bad[0].error}` : `Deleted ${ok}${freed}`);
}

// Step tabs: every panel stays in the DOM (hidden), so one Save still reads every field on the page.
function tabBarHtml(scope, tabs, active) {
  return `<div class="yt-tabs step-tabs" role="tablist" data-tabs="${scope}">${tabs.map((t, i) => `
    <button type="button" role="tab" class="yt-tab ${t.key === active ? "active" : ""}" data-tab="${t.key}" aria-selected="${t.key === active}">
      <span class="step-num ${t.done ? "done" : ""}">${t.done ? "&#10003;" : i + 1}</span>${esc(t.label)}</button>`).join("")}</div>`;
}

function tabPanelHtml(scope, key, active, intro, body) {
  return `<section data-tab-panel="${scope}:${key}" ${key === active ? "" : "hidden"}>${intro ? `<p class="tab-intro">${intro}</p>` : ""}${body}</section>`;
}

function bindTabs(root, scope, onShow) {
  if (onShow) root.onStep = onShow; // cards inside the page bind the tabs again without it
  const show = (key) => {
    state.tabs[scope] = key;
    root.onStep?.(key);
    root.querySelectorAll(`[data-tabs="${scope}"] [data-tab]`).forEach((b) => {
      const on = b.dataset.tab === key;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", String(on));
    });
    root.querySelectorAll(`[data-tab-panel^="${scope}:"]`).forEach((p) => { p.hidden = p.dataset.tabPanel !== `${scope}:${key}`; });
  };
  root.querySelectorAll(`[data-tabs="${scope}"] [data-tab]`).forEach((b) => { b.onclick = () => show(b.dataset.tab); });
  root.querySelectorAll("[data-tab-go]").forEach((b) => { b.onclick = () => { show(b.dataset.tabGo); root.scrollIntoView?.({ block: "start" }); }; });
}

function nextTabButton(key, label) {
  return `<div style="margin-top:16px;"><button type="button" class="btn btn-secondary" data-tab-go="${key}">${esc(label)} &rarr;</button></div>`;
}

// 24x24 stroke icons drawn in the sidebar's style. Use inline before a label: `${icon("trash", 14)} Delete`.
const ICONS = {
  play: '<path d="M7 4.5v15a1 1 0 001.5.86l12-7.5a1 1 0 000-1.72l-12-7.5A1 1 0 007 4.5z"/>',
  pause: '<rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/>',
  stop: '<rect x="5" y="5" width="14" height="14" rx="2"/>',
  refresh: '<path d="M21 12a9 9 0 11-2.64-6.36L21 8"/><path d="M21 3v5h-5"/>',
  trash: '<path d="M3 6h18M8 6V4a2 2 0 012-2h4a2 2 0 012 2v2M19 6l-1 14a2 2 0 01-2 2H8a2 2 0 01-2-2L5 6M10 11v6M14 11v6"/>',
  upload: '<path d="M21 15v4a2 2 0 01-2 2H5a2 2 0 01-2-2v-4M17 8l-5-5-5 5M12 3v12"/>',
  image: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/>',
  film: '<rect x="2" y="3" width="20" height="18" rx="2"/><path d="M7 3v18M17 3v18M2 12h20M2 7.5h5M2 16.5h5M17 7.5h5M17 16.5h5"/>',
  music: '<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 20a8 8 0 0116 0"/>',
  star: '<path d="M12 2.5l2.9 6 6.6.9-4.8 4.6 1.2 6.5L12 17.4l-5.9 3.1 1.2-6.5-4.8-4.6 6.6-.9z"/>',
  volume: '<path d="M11 5L6 9H2v6h4l5 4V5z"/><path d="M15.5 8.5a5 5 0 010 7M19 5a10 10 0 010 14"/>',
  check: '<path d="M20 6L9 17l-5-5"/>',
  alert: '<path d="M10.3 3.9L1.8 18a2 2 0 001.7 3h17a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z"/><path d="M12 9v4M12 17h.01"/>',
  folder: '<path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2V7z"/>',
  link: '<path d="M10 13a5 5 0 007.5.5l3-3a5 5 0 00-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 00-7.5-.5l-3 3a5 5 0 007 7l1.7-1.7"/>',
  sparkles: '<path d="M11 3l1.9 5.1L18 10l-5.1 1.9L11 17l-1.9-5.1L4 10l5.1-1.9z"/><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  eye: '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>',
  calendar: '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
  mic: '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M19 10v1a7 7 0 01-14 0v-1M12 18v4M8 22h8"/>',
  globe: '<circle cx="12" cy="12" r="10"/><path d="M2 12h20M12 2a15.3 15.3 0 014 10 15.3 15.3 0 01-4 10 15.3 15.3 0 01-4-10 15.3 15.3 0 014-10z"/>',
  layers: '<path d="M12 2L2 7l10 5 10-5-10-5z"/><path d="M2 17l10 5 10-5M2 12l10 5 10-5"/>',
  edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 013 3L7 19l-4 1 1-4z"/>',
  x: '<path d="M18 6L6 18M6 6l12 12"/>',
  shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M9 12l2 2 4-4"/>',
  send: '<path d="M22 2L11 13M22 2l-7 20-4-9-9-4 20-7z"/>',
  file: '<path d="M14 3H7a2 2 0 00-2 2v14a2 2 0 002 2h10a2 2 0 002-2V8l-5-5z"/><path d="M14 3v5h5M9 13h6M9 17h6"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  loader: '<path d="M21 12a9 9 0 11-6.2-8.56"/>',
  type: '<path d="M4 7V4h16v3M9 20h6M12 4v16"/>',
};

function icon(name, size = 16) {
  const spin = name === "loader" ? ' class="spin"' : "";
  return `<svg${spin} width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ""}</svg>`;
}

function emptyIcon(name) {
  return `<div class="empty-icon">${icon(name, 30)}</div>`;
}

function fmtNum(n) {
  return Number(n || 0).toLocaleString();
}

function fmtDate(iso) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function showToast(msg, isError = false) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.toggle("bad", isError);
  el.style.display = "block";
  clearTimeout(el._t);
  el._t = setTimeout(() => { el.style.display = "none"; }, isError ? 7000 : 2800);
}

// Any action that fails without its own error handling still tells the user, and its button works again.
let lastButton = null;
document.addEventListener("click", (e) => { lastButton = e.target.closest("button"); }, true);
window.addEventListener("unhandledrejection", (e) => {
  showToast(e.reason?.message || "Something went wrong. Try again.", true);
  if (lastButton) lastButton.disabled = false;
});

// FastAPI sends a sentence for our own errors, but a list of objects when a field is invalid.
function errorText(data, status) {
  const d = data.detail;
  return (Array.isArray(d) ? d.map((x) => `${x.loc?.at(-1)}: ${x.msg}`).join(", ") : d) || `Request failed (${status})`;
}

async function api(path, options = {}) {
  const isForm = options.body instanceof FormData;
  const authHeader = desktop.apiToken ? { Authorization: `Bearer ${desktop.apiToken}` } : {};
  const headers = isForm
    ? { ...authHeader, ...(options.headers || {}) }
    : { "Content-Type": "application/json", ...authHeader, ...(options.headers || {}) };
  const resp = await fetch(`${desktop.apiBase}${path}`, { ...options, headers });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    if (resp.status === 404 && data.detail === "Not Found") {
      throw new Error("The app's backend is out of date. Quit Creator Studio (Cmd+Q) and start it again.");
    }
    throw new Error(errorText(data, resp.status));
  }
  return data;
}

// POST JSON, get a file back (audio preview, banner preview). Errors still come as {detail}.
async function apiBlob(path, body) {
  const resp = await fetch(`${desktop.apiBase}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(desktop.apiToken ? { Authorization: `Bearer ${desktop.apiToken}` } : {}) },
    body: JSON.stringify(body),
  });
  if (!resp.ok) throw new Error(errorText(await resp.json().catch(() => ({})), resp.status));
  return resp.blob();
}

function initCollapsibleSidebar() {
  const isCollapsed = localStorage.getItem("cs_sidebar_collapsed") === "1";
  document.body.classList.toggle("sidebar-collapsed", isCollapsed);

  document.getElementById("btn-sidebar-toggle")?.addEventListener("click", () => {
    const next = !document.body.classList.contains("sidebar-collapsed");
    document.body.classList.toggle("sidebar-collapsed", next);
    localStorage.setItem("cs_sidebar_collapsed", next ? "1" : "0");
  });

  // Sections are never folded away, so the open sidebar shows exactly the items the icon rail shows.
  try { localStorage.removeItem("cs_nav_groups"); } catch (_) {}

  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "b") {
      e.preventDefault();
      document.getElementById("btn-sidebar-toggle")?.click();
    }
  });
}

// Every page: its name, and the page it sits under (none = it is in the menu).
const PAGES = {
  dashboard: ["Dashboard"], calendar: ["Calendar"], planner: ["Planner"], library: ["Content library"],
  channel: ["Channel analytics"], comments: ["Comments", "channel"], "channel-profile": ["Channel profile"],
  "url-video": ["Video from a long video", "create"], trends: ["Trending & search"], strategy: ["Strategy"], pipeline: ["Pipeline"], create: ["New video", "pipeline"],
  "script-detail": ["Video", "pipeline"], director: ["Voice, look and music", "script-detail"], "record-session": ["Teleprompter", "script-detail"],
  assets: ["Asset library"], files: ["My files"], jobs: ["Background jobs"], settings: ["Settings"],
};

function pageChain(view) {
  const chain = [];
  for (let v = view; v; v = PAGES[v][1]) chain.unshift(v);
  return chain;
}

// What Back needs to show a page again exactly as it was.
function currentPlace() {
  const { view, activeScriptId, activeRecordId, activeDirectorId, activePlanId, activeCommentsVideoId, create } = state;
  return { view, activeScriptId, activeRecordId, activeDirectorId, activePlanId, activeCommentsVideoId, create };
}

function goBack() {
  const place = state.trail.at(-1);
  if (place) navigate(place.view, { back: place });
}

// Something was deleted: Back must not lead to it.
function forget(field, id) {
  const pages = { activeScriptId: ["script-detail", "director", "record-session"], activePlanId: ["planner"] }[field];
  const own = { director: "activeDirectorId", "record-session": "activeRecordId" };
  state.trail = state.trail.filter((p) => !pages.includes(p.view) || p[own[p.view] || field] !== id);
  setCrumb({});
}

// The Back button and "Videos > title > Script". Pages pass the title of what they show, and the open step.
function setCrumb(crumb) {
  Object.assign(state.crumb, crumb);
  const { view, crumb: { title, step } } = state;
  const scriptId = { director: state.activeDirectorId, "record-session": state.activeRecordId }[view] ?? state.activeScriptId;
  const parts = pageChain(view).map((v) => (v === "script-detail" ? [title || PAGES[v][0], v, { scriptId }] : [PAGES[v][0], v, {}]));
  if (title && ["planner", "comments"].includes(view)) parts.push([title]);
  if (step) parts.push([step]);
  const last = parts.length - 1;
  document.getElementById("page-nav").innerHTML = `
    ${state.trail.length ? `<button type="button" class="btn btn-secondary btn-sm" id="btn-back">&larr; Back</button>` : ""}
    ${last > 0 ? `<nav aria-label="Breadcrumb"><ol class="crumbs">${parts.map(([label, v, opts], i) => `<li>${i === last || !v
      ? `<span ${i === last ? `aria-current="page"` : ""}>${esc(label)}</span>`
      : `<button type="button" class="link-btn" data-go="${v}" data-go-opts="${esc(JSON.stringify(opts))}">${esc(label)}</button>`}</li>`).join("")}</ol></nav>` : ""}`;
  document.getElementById("btn-back")?.addEventListener("click", goBack);
}

const signedOut = () => (state.bootstrap?.channels || []).some((c) => c.signin_expired);
const reconnectHtml = () => signedOut() ? `<div class="notice notice-row" data-reconnect-notice>
  <span>Your YouTube sign-in has expired, so views and uploads have stopped. Sign in again to continue.</span>
  <button type="button" class="btn btn-sm" data-reconnect>Reconnect YouTube</button></div>` : "";

function setActiveNav(view) {
  document.querySelectorAll(".nav-link[data-nav]").forEach((btn) => {
    const isActive = btn.getAttribute("data-nav") === view;
    btn.classList.toggle("active", isActive);
  });
}

function channelInitial(title) {
  const clean = String(title || "").trim().replace(/^@/, "");
  return clean ? clean.charAt(0).toUpperCase() : "Y";
}

function renderSidebarAccounts(channels) {
  const container = document.getElementById("sidebar-accounts");
  if (!container) return;

  const list = Array.isArray(channels) ? channels : [];
  if (!list.length) {
    container.innerHTML = `
      <button type="button" class="account-card unlinked" id="sidebar-link-yt" title="Connect your Google / YouTube account in Settings">
        <span class="account-avatar-wrap">
          <span class="account-avatar-fallback">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor"><polygon points="8,5 19,12 8,19"></polygon></svg>
          </span>
        </span>
        <span class="account-info">
          <span class="account-name">Connect YouTube</span>
          <span class="account-meta">Link Google account</span>
        </span>
      </button>`;
    container.querySelector("#sidebar-link-yt").onclick = () => navigate("settings");
    return;
  }

  container.innerHTML = list.map((ch) => {
    const title = ch.is_syncing
      ? "Syncing channel..."
      : (ch.channel_title || "YouTube Channel");
    const subtitle = ch.is_syncing ? "Fetching profile..." : "YouTube Studio";
    const studioUrl = ch.studio_url || "https://studio.youtube.com/";
    const hasThumb = Boolean(ch.thumbnail_url && /^https?:\/\//i.test(ch.thumbnail_url));
    const initial = esc(channelInitial(ch.channel_title));
    return `
      <button type="button" class="account-card" data-studio-url="${esc(studioUrl)}" title="Open ${esc(title)} in YouTube Studio">
        <span class="account-avatar-wrap">
          ${hasThumb
            ? `<img class="account-avatar" src="${esc(ch.thumbnail_url)}" alt="${esc(title)}" referrerpolicy="no-referrer" data-fallback-initial="${initial}" />`
            : `<span class="account-avatar-fallback">${initial}</span>`}
          <span class="account-yt-badge" aria-hidden="true">
            <svg width="7" height="7" viewBox="0 0 24 24" fill="currentColor"><polygon points="8,5 19,12 8,19"></polygon></svg>
          </span>
        </span>
        <span class="account-info">
          <span class="account-name">${esc(title)}</span>
          <span class="account-meta">${esc(subtitle)}</span>
        </span>
        <svg class="account-ext-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"></path>
          <polyline points="15 3 21 3 21 9"></polyline>
          <line x1="10" y1="14" x2="21" y2="3"></line>
        </svg>
      </button>`;
  }).join("");

  container.querySelectorAll("img.account-avatar").forEach((img) => {
    img.addEventListener("error", () => {
      const fallback = document.createElement("span");
      fallback.className = "account-avatar-fallback";
      fallback.textContent = img.getAttribute("data-fallback-initial") || "Y";
      img.replaceWith(fallback);
    }, { once: true });
  });

  container.querySelectorAll(".account-card[data-studio-url]").forEach((btn) => {
    btn.onclick = () => {
      const url = btn.getAttribute("data-studio-url") || "https://studio.youtube.com/";
      desktop.openExternal(url);
    };
  });
}

function scheduleProfilePollIfNeeded(channels) {
  clearTimeout(state.profilePollTimer);
  state.profilePollTimer = null;
  const list = Array.isArray(channels) ? channels : [];
  const waitingForProfile = state.bootstrap?.google_configured
    && list.some((ch) => ch.is_syncing || !ch.thumbnail_url);
  if (!waitingForProfile) {
    state.profilePollCount = 0;
    return;
  }
  if (state.profilePollCount >= 5) return;
  state.profilePollCount += 1;
  state.profilePollTimer = setTimeout(() => {
    refreshBootstrap().catch(() => {});
  }, 1500);
}

async function refreshBootstrap() {
  state.bootstrap = await api("/api/bootstrap");
  const model = state.bootstrap.llm_model || "";
  document.getElementById("ai-name").textContent = model ? model.replace(/^ollama\//, "") : "Off";
  document.getElementById("ai-dot").className = `dot${model ? " on" : ""}`;
  if (!signedOut()) document.querySelectorAll("[data-reconnect-notice]").forEach((el) => el.remove());
  renderSidebarAccounts(state.bootstrap.channels);
  scheduleProfilePollIfNeeded(state.bootstrap.channels);
}

function fmtBytes(n) {
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(0)} KB`;
  if (n < 1073741824) return `${(n / 1048576).toFixed(1)} MB`;
  return `${(n / 1073741824).toFixed(1)} GB`;
}

const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });

function lineChart(points, label = "Views over time") {
  if (points.length < 2) {
    return `<div class="empty-state">Not enough data yet. Sync your channel on a few different days to see a trend.</div>`;
  }
  const W = 640, H = 220, L = 44, R = 10, T = 12, B = 26;
  const max = Math.max(...points.map((p) => p.views)) || 1;
  const x = (i) => L + (i * (W - L - R)) / (points.length - 1);
  const y = (v) => T + (H - T - B) * (1 - v / max);
  const line = "M" + points.map((p, i) => `${x(i).toFixed(1)},${y(p.views).toFixed(1)}`).join(" L");
  const area = `${line} L${x(points.length - 1)},${H - B} L${x(0)},${H - B} Z`;
  const grid = [0, 0.5, 1].map((f) => {
    const yy = y(max * f);
    return `<line class="grid" x1="${L}" x2="${W - R}" y1="${yy}" y2="${yy}"/><text x="${L - 8}" y="${yy + 4}" text-anchor="end">${compact.format(Math.round(max * f))}</text>`;
  }).join("");
  const d = (iso) => new Date(iso).toLocaleDateString([], { month: "short", day: "numeric" });
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}">
    <defs><linearGradient id="area-grad" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#1a73e8" stop-opacity="0.22"/><stop offset="1" stop-color="#1a73e8" stop-opacity="0"/></linearGradient></defs>
    ${grid}<path class="area" d="${area}"/><path class="line" d="${line}"/>
    <text x="${L}" y="${H - 6}">${d(points[0].date)}</text><text x="${W - R}" y="${H - 6}" text-anchor="end">${d(points[points.length - 1].date)}</text>
  </svg>`;
}

// One bar per sync. A bar is as wide as the days it covers and as high as the average for one day.
function newViewsChart(points) {
  if (!points.length) {
    return `<div class="empty-state">No data for this period yet. New views show after the channel has synced on at least two different days.</div>`;
  }
  const DAY = 86400000;
  const label = (ms) => new Date(ms).toLocaleDateString([], { month: "short", day: "numeric", timeZone: "UTC" });
  const bars = points.map((p) => {
    const last = Date.parse(p.date);
    return { ...p, last, first: last - (p.days - 1) * DAY, perDay: p.views / p.days };
  });
  const from = bars[0].first, to = bars[bars.length - 1].last;
  const total = bars.reduce((sum, b) => sum + b.views, 0);
  const period = from === to ? `on ${label(to)}` : `from ${label(from)} to ${label(to)}`;
  if (!total) return `<div class="empty-state">No new views ${period}.</div>`;
  const W = 640, H = 220, L = 44, R = 10, T = 12, B = 26;
  const top = Math.max(...bars.map((b) => b.perDay));
  const max = top <= 2 ? 2 : Math.ceil(top / 2) * 2; // even, so the middle grid line is a whole number
  const slot = (W - L - R) / ((to - from) / DAY + 1);
  const y = (v) => T + (H - T - B) * (1 - v / max);
  const grid = [0, max / 2, max].map((v) => `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${compact.format(v)}</text>`).join("");
  const marks = bars.map((b) => {
    const x = L + ((b.first - from) / DAY) * slot, full = slot * b.days;
    const width = b.days === 1 ? Math.min(full * 0.8, 36) : full - Math.min(2, full * 0.2);
    const tip = b.days === 1
      ? `${label(b.last)}: ${fmtNum(b.views)} new views`
      : `${label(b.first)} to ${label(b.last)}: ${fmtNum(b.views)} new views, about ${fmtNum(Math.round(b.perDay))} a day`;
    return `<g class="bar"><title>${tip}</title><rect class="bar-hit" x="${x}" y="${T}" width="${full}" height="${H - T - B}"/><rect class="bar-mark" x="${x + (full - width) / 2}" y="${y(b.perDay)}" width="${width}" height="${H - B - y(b.perDay)}" rx="${Math.min(3, width / 4)}"/></g>`;
  }).join("");
  const ends = from === to
    ? `<text x="${(L + W - R) / 2}" y="${H - 6}" text-anchor="middle">${label(to)}</text>`
    : `<text x="${L}" y="${H - 6}">${label(from)}</text><text x="${W - R}" y="${H - 6}" text-anchor="end">${label(to)}</text>`;
  return `<p class="hint" style="margin:0 0 10px;"><strong>${fmtNum(total)}</strong> new views ${period}.${bars.some((b) => b.days > 1) ? " A wide bar covers days without a sync and shows their daily average." : ""}</p>
  <svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="New views per day: ${fmtNum(total)} ${period}">${grid}${marks}${ends}</svg>`;
}

function bindOpenButtons(root) {
  root.querySelectorAll("[data-open]").forEach((b) => {
    b.onclick = () => desktop.openPath(b.getAttribute("data-open"));
  });
}

// The element a view draws into. Each visit to another view gets a new one, so a slow view that finishes
// after the user moved on draws into a detached element instead of over the page they are looking at.
function pageRoot(sameView) {
  const host = document.getElementById("main-content");
  if (sameView && host.firstElementChild?.dataset.page) return host.firstElementChild;
  const page = document.createElement("div");
  page.dataset.page = "1";
  page.innerHTML = `<div class="empty-state page-loading" role="status">Loading…</div>`;
  host.replaceChildren(page);
  window.scrollTo(0, 0);
  return page;
}

async function navigate(view, opts = {}) {
  if (state.unsavedRecording && !confirm("Your recording is not uploaded yet. Leave this page and delete it?")) return;
  state.unsavedRecording = false;
  clearInterval(state.jobsTimer);
  state.jobsTimer = null;
  state.refreshAi = null;
  state.refreshStatus = null;
  if (state.stopCamera) { state.stopCamera(); state.stopCamera = null; }
  const before = currentPlace();
  state.view = view;
  if (opts.back) {
    Object.assign(state, opts.back);
    state.trail.pop();
  }
  if (opts.recordId !== undefined) state.activeRecordId = opts.recordId;
  if (opts.scriptId !== undefined) state.activeScriptId = opts.scriptId;
  if (view === "planner" && !opts.back) state.activePlanId = opts.planId ?? null; // the menu always opens the list
  if (view === "create" && !opts.back) {
    state.create = { format: opts.createAs || "", start: opts.url ? "own" : "topic", topic: opts.topic || "", ideaId: opts.ideaId || null, url: opts.url || "", title: opts.title || "" };
  }
  if (opts.directorId !== undefined) state.activeDirectorId = opts.directorId;
  if (opts.videoId !== undefined) {
    state.activeCommentsVideoId = opts.videoId;
    state.commentsPage = 1;
  }
  const samePlace = JSON.stringify(before) === JSON.stringify(currentPlace());
  if (!opts.back && !samePlace) state.trail = [...state.trail, before].slice(-50);
  if (opts.channelTag !== undefined) {
    state.channelTagFilter = opts.channelTag;
    state.channelVideosPage = 1;
  }
  if (opts.channelRange !== undefined) {
    state.channelRange = opts.channelRange;
    state.channelVideosPage = 1;
    state.channelTagsPage = 1;
  }
  setActiveNav(pageChain(view)[0]);
  state.crumb = {};
  setCrumb({});

  const main = pageRoot(samePlace);
  try {
    if (view === "dashboard") await renderDashboard(main);
    else if (view === "library") await renderLibrary(main);
    else if (view === "create") await renderCreate(main);
    else if (view === "url-video") renderUrlVideo(main);
    else if (view === "calendar") await renderCalendar(main);
    else if (view === "files") await renderFiles(main);
    else if (view === "assets") await renderAssets(main);
    else if (view === "channel") await renderChannel(main);
    else if (view === "channel-profile") await renderChannelProfile(main);
    else if (view === "comments") await renderComments(main);
    else if (view === "trends") await renderTrends(main);
    else if (view === "script-detail") await renderScriptDetail(main);
    else if (view === "record-session") await renderRecordSession(main);
    else if (view === "director") await renderDirector(main);
    else if (view === "settings") await renderSettings(main);
    else if (view === "strategy") await renderStrategy(main);
    else if (view === "planner") {
      await renderPlanner(main, true);
      if (!main.isConnected) return;
      state.jobsTimer = setInterval(() => {
        if (state.view === "planner") renderPlanner(main).catch(() => {});
      }, 4000);
    }
    else if (view === "pipeline") {
      await renderPipeline(main, true);
      if (!main.isConnected) return;
      state.jobsTimer = setInterval(() => {
        if (state.view === "pipeline") renderPipeline(main).catch(() => {});
      }, 3000);
    }
    else if (view === "jobs") {
      await renderJobs(main);
      if (!main.isConnected) return;
      state.jobsTimer = setInterval(() => {
        if (state.view === "jobs") renderJobs(main).catch(() => {});
      }, 3000);
    }
  } catch (err) {
    main.innerHTML = `<div class="empty-state"><h3>Could not load view</h3><p>${esc(err.message)}</p></div>`;
  }
}

async function renderDashboard(root) {
  const params = new URLSearchParams({
    kind: "all",
    range: "all",
    q: "",
    assets_page: "1",
    assets_page_size: "8",
    tags_page: String(state.dashboardTagsPage),
    tags_page_size: "5",
    jobs_limit: "5",
  });
  const [data, sys] = await Promise.all([
    api(`/api/dashboard?${params.toString()}`),
    api("/api/system").catch(() => null),
    refreshBootstrap().catch(() => {}), // a sync may have found out just now that the sign-in expired
  ]);
  const attention = (sys?.checks || []).filter((c) => ["warn", "bad"].includes(c.status) && !(c.id === "google" && signedOut()));
  const cs = data.channel_summary;
  const ac = data.asset_counts;
  const assetsPage = data.assets_page;
  const tagPage = cs.tag_breakdown_page;
  const dotClass = { ok: "on", warn: "warn", bad: "bad", off: "" };
  const status = [
    ["Ready", ac.done, "top"],
    ["In progress", ac.active, ""],
    ["Drafts", ac.draft, ""],
    ["Needs attention", ac.attention, ""],
  ];

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Dashboard</h1>
        <p class="page-subtitle">Your overall studio summary, recent jobs, and system health.</p>
      </div>
      <div class="page-actions" style="align-items:center;">
        ${cs.connected ? `
          <span class="sync-chip" title="Reads local SQLite DB instantly without hitting YouTube on every click">
            <span class="dot ${cs.is_syncing ? "warn" : "on"}"></span>
            <span>${cs.is_syncing ? "Syncing..." : `Synced ${esc(fmtRelative(cs.last_synced_at))}`} · ${esc(fmtSyncInterval(cs.sync_interval_minutes))}</span>
          </span>
          <button type="button" class="btn btn-secondary btn-sm" id="btn-dash-sync" ${cs.is_syncing ? "disabled" : ""}>Sync now</button>
        ` : `<button type="button" class="btn btn-secondary btn-sm" data-go="settings">Connect YouTube</button>`}
        <button class="btn btn-secondary" data-go="create" data-go-opts='{"createAs":"facecam"}'>${icon("mic")}Record facecam</button>
        <button class="btn" data-go="create" data-go-opts='{"createAs":"ai_video"}'>${icon("plus")}New video</button>
      </div>
    </div>

    ${reconnectHtml()}
    ${attention.length ? `<div class="notice notice-row">
      <span>${attention.length} thing${attention.length === 1 ? " needs" : "s need"} attention (${esc(attention.map((c) => c.label).join(", "))}).</span>
      <button class="btn btn-secondary btn-sm" data-go="settings">View status</button>
    </div>` : ""}

    <div id="dash-review"></div>

    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">Channel views</div>
        <div class="kpi-value tabular-nums">${cs.connected ? fmtNum(cs.total_views) : "—"}</div>
        <div class="kpi-meta tabular-nums">${cs.connected ? `${cs.video_count} videos · ${fmtNum(cs.avg_views)} avg/video` : "YouTube not connected"}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Engagement</div>
        <div class="kpi-value tabular-nums">${cs.connected ? `${cs.engagement_rate}%` : "—"}</div>
        <div class="kpi-meta tabular-nums">${cs.connected ? `${fmtNum(cs.total_likes)} likes · ${fmtNum(cs.total_comments)} comments` : "Likes + comments per view"}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Content made</div>
        <div class="kpi-value tabular-nums">${ac.total}</div>
        <div class="kpi-meta">${ac.done} ready · ${ac.draft} drafts · ${ac.attention} attention</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Background jobs</div>
        <div class="kpi-value tabular-nums">${data.running_jobs_count}</div>
        <div class="kpi-meta">${data.running_jobs_count === 1 ? "Job running now" : "Jobs running now"}</div>
      </div>
    </div>

    <div class="split-wide">
      <div class="card">
        <div class="card-header">
          <h2 class="card-title">Views trend</h2>
          <button type="button" class="btn btn-secondary btn-sm" data-go="channel">Filter by date</button>
        </div>
        <div class="card-body">
          ${cs.connected ? lineChart(cs.trend) : `<div class="empty-state"><h3>Connect your YouTube channel</h3>See views, likes and comments here.<br /><br /><button class="btn btn-sm" data-go="channel">Open Channel analytics</button></div>`}
        </div>
      </div>
      <div class="card">
        <div class="card-header">
          <h2 class="card-title">Content status</h2>
          <button type="button" class="btn btn-secondary btn-sm" data-go="library">Open library</button>
        </div>
        <div class="card-body">
          ${status.map(([label, n, cls]) => `
            <div class="bar-row">
              <div class="bar-row-head"><span>${label}</span><strong class="tabular-nums">${n}</strong></div>
              <div class="bar-track"><div class="bar-fill ${cls}" style="width:${ac.total ? Math.max(n ? 4 : 0, Math.round((n / ac.total) * 100)) : 0}%"></div></div>
            </div>`).join("")}
        </div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card card-equal">
        <div class="card-header">
          <h2 class="card-title">Audience response by tag</h2>
          <button type="button" class="btn btn-secondary btn-sm" data-go="channel">Open analytics</button>
        </div>
        <div class="card-body" style="display:flex;flex-direction:column;justify-content:space-between;">
          ${tagPage.items.length ? `
            <div>
              ${tagPage.items.map((r, i) => {
                const isTop = tagPage.page === 1 && i === 0;
                const pct = cs.max_tag_views ? Math.max(4, Math.round((r.avg_views / cs.max_tag_views) * 100)) : 4;
                return `<div class="bar-row">
                  <div class="bar-row-head">
                    <button type="button" class="tag-btn" data-open-tag="${esc(r.tag)}" title="Filter videos tagged '${esc(r.tag)}' in Channel analytics">
                      <span class="badge">${esc(r.tag)}</span>
                      <span class="hint">(${r.count})</span>
                    </button>
                    <span class="tabular-nums"><strong>${fmtNum(r.avg_views)}</strong> avg views · ${fmtNum(r.avg_likes)} likes</span>
                  </div>
                  <div class="bar-track"><div class="bar-fill ${isTop ? "top" : ""}" style="width:${pct}%"></div></div>
                </div>`;
              }).join("")}
            </div>
            ${renderPagination(tagPage, "dash-tags", "inset")}
          ` : `<div class="empty-state">No tagged videos yet.</div>`}
        </div>
      </div>

      <div class="card card-equal">
        <div class="card-header">
          <h2 class="card-title">Top videos</h2>
          <button type="button" class="btn btn-secondary btn-sm" data-go="channel">All analytics</button>
        </div>
        <div class="card-body">
          ${cs.top_videos.length ? cs.top_videos.map((v) => `
            <div class="top-video-row">
              ${v.thumbnail_url ? `<img class="top-video-thumb" src="${esc(v.thumbnail_url)}" alt="" referrerpolicy="no-referrer" />` : `<span class="top-video-thumb"></span>`}
              <div class="top-video-meta">
                <span class="top-video-title" data-go="comments" data-go-opts='{"videoId":${v.id}}' tabindex="0" role="link" title="${esc(v.title)}">${esc(v.title)}</span>
                <div class="hint tabular-nums">${fmtNum(v.view_count)} views · ${fmtNum(v.like_count)} likes · <span class="badge">${esc(v.content_tag)}</span></div>
              </div>
            </div>
          `).join("") : `<div class="empty-state">No synced videos yet.</div>`}
        </div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-header">
          <h2 class="card-title">Recent background jobs</h2>
          <button type="button" class="btn btn-secondary btn-sm" data-go="jobs">View all jobs</button>
        </div>
        <div class="card-body">
          ${data.recent_jobs.length ? data.recent_jobs.map((j) => `
            <div class="row-item">
              <div class="meta">
                <strong>${esc(j.task_name)}</strong>
                <span class="hint">${esc(j.related_kind || "task")}${j.related_id ? ` #${j.related_id}` : ""} · ${fmtDate(j.started_at)}</span>
                ${j.error ? `<div class="hint" style="color:var(--red);">${esc(j.error)}</div>` : ""}
              </div>
              <div class="side"><span class="status-pill status-${esc(j.status)}">${esc(j.status.replace(/_/g, " "))}</span></div>
            </div>
          `).join("") : `<div class="empty-state">No background jobs yet.</div>`}
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h2 class="card-title">System status</h2>
          <button type="button" class="btn btn-secondary btn-sm" data-go="settings">Settings</button>
        </div>
        <div class="card-body">
          ${sys ? `
            <div class="mini-status-grid">
              ${sys.checks.map((c) => `
                <div class="mini-status-item" title="${esc(c.detail)}">
                  <span class="dot ${dotClass[c.status]}" style="margin-top:4px;"></span>
                  <div style="min-width:0;">
                    <strong>${esc(c.label)}</strong>
                    <span class="hint">${esc(c.detail)}</span>
                  </div>
                </div>
              `).join("")}
            </div>
          ` : `<div class="empty-state">Could not read system status.</div>`}
        </div>
      </div>
    </div>
  `;

  root.querySelectorAll("[data-open-tag]").forEach((btn) => {
    btn.onclick = () => {
      navigate("channel", { channelTag: btn.getAttribute("data-open-tag") });
    };
  });
  const syncBtn = document.getElementById("btn-dash-sync");
  if (syncBtn) {
    syncBtn.onclick = async () => {
      syncBtn.disabled = true;
      await api("/api/channel/sync-all", { method: "POST" });
      showToast("Channel sync started in background");
      refreshBootstrap().catch(() => {});
      setTimeout(() => { if (state.view === "dashboard") renderDashboard(root).catch(() => {}); }, 2000);
    };
  }
  bindPagination(root, "dash-tags", (page) => {
    state.dashboardTagsPage = page;
    renderDashboard(root);
  });
  bindOpenButtons(root);
  renderReviewQueue(root.querySelector("#dash-review"), data.assets || []);
}

// Dashboard "Needs your review": pipeline runs waiting for Approve, plus made videos not yet cleared or uploaded.
async function renderReviewQueue(el, assets) {
  const runs = (await api("/api/pipeline").catch(() => ({ runs: [] }))).runs || [];
  const thumbOf = Object.fromEntries(assets.map((a) => [a.id, a.thumbnail_path]));
  const waiting = runs.filter((r) => ["awaiting_approval", "awaiting_choice"].includes(r.status));
  const inRuns = new Set(waiting.map((r) => r.asset_id));
  const items = [
    ...waiting.map((r) => ({ title: r.title, thumb: thumbOf[r.asset_id] || "", badge: `<span class="status-pill status-queued">${r.status === "awaiting_choice" ? "Choose AI or Facecam" : "Awaiting approval"}</span>`, go: () => {
      if (r.status === "awaiting_choice") return navigate("director", { directorId: r.asset_id });
      state.tabs[`script-${r.asset_id}`] = "reviewing";
      navigate("script-detail", { scriptId: r.asset_id });
    } })),
    ...assets.filter((a) => ["copyright_check", "ready_to_upload"].includes(a.pipeline_stage) && !inRuns.has(a.id)).map((a) => ({
      title: a.title, thumb: a.thumbnail_path, badge: _pipelineStageBadge(a),
      go: () => { state.tabs[`script-${a.id}`] = "reviewing"; navigate("script-detail", { scriptId: a.id }); },
    })),
  ].slice(0, 3);
  if (!items.length || !el?.isConnected) return;
  el.innerHTML = `
    <div class="card card-pad" style="margin-bottom:20px;">
      <h2 class="card-title" style="margin-bottom:12px;">Needs your review</h2>
      <div class="review-grid">
        ${items.map((it, i) => `
          <div class="review-card">
            ${it.thumb ? `<img class="review-thumb" src="file://${esc(encodeURI(it.thumb))}" alt="" />` : `<div class="review-thumb media-tile">${icon("eye", 26)}</div>`}
            <div class="review-meta">
              <strong title="${esc(it.title)}">${esc(it.title)}</strong>
              <div>${it.badge}</div>
            </div>
            <button type="button" class="btn btn-sm" data-review="${i}">${icon("eye", 14)}Review</button>
          </div>`).join("")}
      </div>
    </div>`;
  el.querySelectorAll("[data-review]").forEach((b) => { b.onclick = items[Number(b.dataset.review)].go; });
}

// "More" menus. The list may scroll or clip, so the open menu is placed with fixed positioning.
function bindRowMenus(root) {
  root.querySelectorAll(".row-menu").forEach((d) => {
    d.addEventListener("toggle", () => {
      if (!d.open) return;
      root.querySelectorAll(".row-menu[open]").forEach((o) => { if (o !== d) o.removeAttribute("open"); });
      const btn = d.querySelector("summary").getBoundingClientRect();
      const list = d.querySelector(".row-menu-list");
      const below = window.innerHeight - btn.bottom > list.offsetHeight + 12;
      list.style.top = `${below ? btn.bottom + 4 : btn.top - list.offsetHeight - 4}px`;
      list.style.left = `${Math.max(8, btn.right - list.offsetWidth)}px`;
    });
  });
}
document.addEventListener("click", (e) => {
  if (!e.target.closest(".row-menu")) document.querySelectorAll(".row-menu[open]").forEach((d) => d.removeAttribute("open"));
});

const confirmDelete = (withFiles, label) => confirm(withFiles
  ? `Delete ${label} AND their video files from your Mac?\n\nThe files cannot be recovered. Anything already uploaded stays on YouTube.`
  : `Delete ${label} from your library?\n\nThe video files stay on your Mac. Anything already uploaded stays on YouTube.`);

async function renderLibrary(root) {
  const params = new URLSearchParams({
    kind: state.kindFilter,
    range: "all",
    q: state.pipelineQuery,
    assets_page: String(state.dashboardAssetsPage),
    assets_page_size: "12",
    tags_page: "1",
    tags_page_size: "1",
    jobs_limit: "1",
  });
  const data = await api(`/api/dashboard?${params.toString()}`);
  const ac = data.asset_counts;
  const assetsPage = data.assets_page;

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Content library</h1>
        <p class="page-subtitle">All your Shorts, long videos, scripts, and PDF packs in one clean list.</p>
      </div>
      <div class="page-actions">
        <button type="button" class="btn btn-secondary" data-go="create" data-go-opts='{"createAs":"facecam"}'>${icon("mic")}Record facecam</button>
        <button type="button" class="btn" data-go="create" data-go-opts='{"createAs":"ai_video"}'>${icon("plus")}New video</button>
      </div>
    </div>

    <div class="card">
      <div class="yt-tabs">
        ${["all", "short", "long", "pdf"].map((k) => `
          <button class="yt-tab ${state.kindFilter === k ? "active" : ""}" data-kind="${k}">
            ${k === "all" ? "All content" : k === "short" ? "Shorts" : k === "long" ? "Long videos" : "PDF"} (${k === "all" ? ac.total : ac[k]})
          </button>
        `).join("")}
      </div>
      ${data.assets.length ? `
        <div class="bulk-bar" id="lib-bulk" hidden>
          <span id="lib-bulk-count"></span>
          <button type="button" class="btn btn-ghost-danger btn-sm" id="lib-bulk-delete">${icon("trash", 14)}Delete selected</button>
          <button type="button" class="btn btn-ghost-danger btn-sm" id="lib-bulk-delete-files">${icon("trash", 14)}Delete selected + files</button>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th style="width:32px;"><input type="checkbox" id="lib-all" aria-label="Select all" /></th><th>Title</th><th>Format</th><th>Type</th><th>Status</th><th>Updated</th><th style="text-align:right;">Actions</th></tr></thead>
            <tbody>
              ${data.assets.map((a) => {
                const isScriptItem = Boolean(a.script_text || ["script", "facecam_recording", "news_short", "video_to_script"].includes(a.source_type));
                return `
                  <tr>
                    <td><input type="checkbox" class="lib-pick" data-id="${a.id}" aria-label="Select ${esc(a.title)}" /></td>
                    <td>
                      <strong ${isScriptItem ? `style="cursor:pointer;color:var(--text);" data-go="script-detail" data-go-opts='{"scriptId":${a.id}}' tabindex="0" role="link"` : ""}>${esc(a.title)}</strong>
                      ${a.error ? `<div class="hint" style="color:var(--red);">${esc(a.error)}</div>` : ""}
                    </td>
                    <td><span class="badge ${a.kind === "short" ? "badge-red" : "badge-blue"}">${esc(a.kind.toUpperCase())}</span></td>
                    <td><span class="badge">${esc(a.source_type.replace(/_/g, " "))}</span></td>
                    <td><span class="status-pill status-${esc(a.status)}">${esc(a.status.replace(/_/g, " "))}</span></td>
                    <td class="tabular-nums hint">${fmtDate(a.updated_at)}</td>
                    <td style="text-align:right;">
                      <div class="idea-actions">
                        ${isScriptItem ? `<button type="button" class="btn btn-secondary btn-sm" data-go="script-detail" data-go-opts='{"scriptId":${a.id}}'>Edit</button>` : ""}
                        ${a.source_type === "facecam_recording" && a.status === "draft"
                          ? `<button type="button" class="btn btn-sm" data-go="record-session" data-go-opts='{"recordId":${a.id}}'>Record</button>`
                          : a.output_path
                            ? `<button type="button" class="btn btn-secondary btn-sm" data-open="${esc(a.output_path.replace(/\/[^/]*$/, ""))}">Open folder</button>`
                            : ""}
                        <details class="row-menu">
                          <summary class="btn btn-secondary btn-sm">More</summary>
                          <div class="row-menu-list">
                            ${["failed", "needs_implementation"].includes(a.status) ? `<button type="button" data-lib-act="retry" data-id="${a.id}">${icon("refresh", 15)}Retry</button>` : ""}
                            <button type="button" data-lib-act="check" data-id="${a.id}">${icon("shield", 15)}Run copyright check</button>
                            ${a.source_type.startsWith("youtube_url") ? "" : `<button type="button" data-lib-act="pipeline" data-id="${a.id}">${icon("send", 15)}Send to Pipeline</button>`}
                            <hr />
                            <button type="button" class="danger" data-lib-act="delete" data-id="${a.id}" data-title="${esc(a.title)}">${icon("trash", 15)}Delete</button>
                            ${a.output_path ? `<button type="button" class="danger" data-lib-act="delete-files" data-id="${a.id}" data-title="${esc(a.title)}">${icon("trash", 15)}Delete + files</button>` : ""}
                          </div>
                        </details>
                      </div>
                    </td>
                  </tr>`;
              }).join("")}
            </tbody>
          </table>
        </div>
        ${renderPagination(assetsPage, "lib-assets")}
      ` : `<div class="empty-state">${emptyIcon("film")}<h3>Nothing here yet</h3>Create a script video, record with the facecam, or clip a Short.<br /><br /><button type="button" class="btn btn-sm" data-go="create">${icon("plus", 14)}New video</button></div>`}
    </div>
  `;

  root.querySelectorAll(".yt-tab[data-kind]").forEach((btn) => {
    btn.onclick = () => {
      state.kindFilter = btn.getAttribute("data-kind");
      state.dashboardAssetsPage = 1;
      renderLibrary(root);
    };
  });
  bindPagination(root, "lib-assets", (page) => {
    state.dashboardAssetsPage = page;
    renderLibrary(root);
  });
  bindOpenButtons(root);

  const deleteItems = async (ids, withFiles, label) => {
    if (!confirmDelete(withFiles, label)) return;
    try {
      reportDeletes(await api("/api/library/delete", { method: "POST", body: JSON.stringify({ ids, delete_files: withFiles }) }));
    } catch (err) { showToast(err.message, true); }
    renderLibrary(root);
  };
  const libActions = {
    retry: async (id) => { await api(`/api/library/${id}/retry`, { method: "POST" }); showToast("Queued again. Follow it in Background jobs."); },
    check: async (id) => {
      const res = await api(`/api/calendar/check/${id}`, { method: "POST" });
      showToast(res.asset?.copyright_check?.status === "clear" ? "Greenflag: ready to schedule." : "Copyright check flagged this item.");
    },
    pipeline: async (id) => { await api("/api/pipeline", { method: "POST", body: JSON.stringify({ asset_id: id }) }); navigate("pipeline"); },
  };
  root.querySelectorAll("[data-lib-act]").forEach((b) => {
    b.onclick = async () => {
      const act = b.getAttribute("data-lib-act");
      const id = Number(b.dataset.id);
      b.closest("details")?.removeAttribute("open");
      if (act === "delete" || act === "delete-files") return deleteItems([id], act === "delete-files", `"${b.dataset.title}"`);
      try { await libActions[act](id); } catch (err) { showToast(err.message, true); }
      if (act !== "pipeline") renderLibrary(root);
    };
  });
  bindRowMenus(root);
  if (data.assets.length) {
    const chosen = bindBulk(root, { pick: ".lib-pick", all: "#lib-all", bar: "#lib-bulk", count: "#lib-bulk-count" });
    const bulk = (withFiles) => () => {
      const ids = chosen().map((c) => Number(c.dataset.id));
      deleteItems(ids, withFiles, `${ids.length} item${ids.length === 1 ? "" : "s"}`);
    };
    document.getElementById("lib-bulk-delete").onclick = bulk(false);
    document.getElementById("lib-bulk-delete-files").onclick = bulk(true);
  }
}

function _currentMonthKey() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

// YYYY-MM-DD in the computer's own time zone (toISOString would give the UTC day).
function _todayIso(d = new Date()) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function _shiftMonth(monthKey, delta) {
  const [y, m] = monthKey.split("-").map(Number);
  const d = new Date(y, m - 1 + delta, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function _greenflagBadge(check) {
  const st = check?.status || "unchecked";
  if (st === "clear") return `<span class="status-pill status-done">✓ Greenflag</span>`;
  if (st === "flagged") return `<span class="status-pill status-failed">⚠ Flagged</span>`;
  return `<span class="status-pill">Needs check</span>`;
}

function _uploadStatusBadge(asset) {
  if (asset.upload_status === "uploaded") return `<span class="status-pill status-done">Uploaded</span>`;
  if (asset.upload_status === "scheduled") return `<span class="status-pill status-draft">${asset.schedule_mode === "youtube" && asset.youtube_video_id ? "YT Scheduled" : "Scheduled"}</span>`;
  if (asset.upload_status === "failed") return `<span class="status-pill status-failed">Upload failed</span>`;
  return `<span class="status-pill">Not scheduled</span>`;
}

function _pipelineStageBadge(asset) {
  const stage = asset?.pipeline_stage || "draft";
  if (stage === "uploaded") return `<span class="status-pill status-done">Uploaded</span>`;
  if (stage === "scheduled") return `<span class="status-pill status-draft">Scheduled</span>`;
  if (stage === "ready_to_upload") return `<span class="status-pill status-done">Ready to upload</span>`;
  if (stage === "copyright_check") return `<span class="status-pill status-failed">Copyright check</span>`;
  if (stage === "processing") return `<span class="status-pill status-queued">Processing</span>`;
  return `<span class="status-pill">Draft</span>`;
}

async function renderCalendar(root) {
  if (!state.calendarMonth) state.calendarMonth = _currentMonthKey();
  if (!state.calendarSelectedDate) state.calendarSelectedDate = _todayIso();

  const data = await api(`/api/calendar?month=${encodeURIComponent(state.calendarMonth)}`);
  const c = data.counts || {};
  const monthDate = new Date(data.year, data.month_num - 1, 1);
  const monthLabel = monthDate.toLocaleString([], { month: "long", year: "numeric" });
  const todayKey = _todayIso();
  const weekdays = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

  const leadingBlanks = Array.from({ length: data.first_weekday }, () => `<div class="cal-cell empty"></div>`).join("");
  const dayCells = Array.from({ length: data.days_in_month }, (_, i) => {
    const dayNum = i + 1;
    const dateKey = `${data.month}-${String(dayNum).padStart(2, "0")}`;
    const info = data.days[dateKey] || { published_videos: [], scheduled_items: [], snapshot_views: 0 };
    const isToday = dateKey === todayKey;
    const isSelected = dateKey === state.calendarSelectedDate;

    const events = [];
    for (const s of info.scheduled_items) {
      const cls = s.upload_status === "uploaded"
        ? "uploaded"
        : (s.copyright_check?.status === "flagged" ? "flagged" : "scheduled");
      const prefix = s.upload_status === "uploaded" ? "✓" : "⏰";
      events.push(`<div class="cal-event ${cls}" title="${esc(s.title)}">${prefix} ${esc(s.title)}</div>`);
    }
    for (const v of info.published_videos) {
      events.push(`<div class="cal-event published" title="${esc(v.title)} (${fmtNum(v.view_count)} views)">▶ ${esc(compact.format(v.view_count))} ${esc(v.title)}</div>`);
    }

    const shownEvents = events.slice(0, 3).join("");
    const extraCount = events.length > 3 ? `<div class="hint" style="font-size:10px;">+${events.length - 3} more</div>` : "";
    const snapText = info.snapshot_views > 0 ? `<span class="cal-snap-pill" title="Daily channel snapshot views">${compact.format(info.snapshot_views)}</span>` : "";

    return `
      <button type="button" class="cal-cell ${isToday ? "today" : ""} ${isSelected ? "selected" : ""}" data-cal-day="${dateKey}">
        <div class="cal-day-head">
          <span class="cal-day-num tabular-nums">${dayNum}</span>
          ${snapText}
        </div>
        ${shownEvents}${extraCount}
      </button>`;
  }).join("");

  const listSize = 5;
  const listPages = Math.max(1, Math.ceil(data.unscheduled.length / listSize));
  const listPage = state.calendarListPage = Math.min(state.calendarListPage, listPages);
  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Calendar &amp; Scheduler</h1>
        <p class="page-subtitle">Run pre-upload greenflag checks, schedule uploads, track upload status, and inspect daily stats.</p>
      </div>
      <div class="page-actions">
        <button type="button" class="btn btn-secondary btn-sm" data-go="library">Content library</button>
        <button type="button" class="btn btn-sm" data-go="create">+ New video</button>
      </div>
    </div>

    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">Ready to upload</div><div class="kpi-value tabular-nums">${fmtNum(c.ready_to_upload)}</div><div class="kpi-meta">${fmtNum(c.processing)} processing · ${fmtNum(c.copyright_check)} copyright check</div></div>
      <div class="kpi-card"><div class="kpi-label">Scheduled</div><div class="kpi-value tabular-nums">${fmtNum(c.scheduled)}</div><div class="kpi-meta">Locked until removed</div></div>
      <div class="kpi-card"><div class="kpi-label">Uploaded</div><div class="kpi-value tabular-nums">${fmtNum(c.uploaded)}</div><div class="kpi-meta">Published on YouTube</div></div>
      <div class="kpi-card"><div class="kpi-label">Published this month</div><div class="kpi-value tabular-nums">${fmtNum(c.published_this_month)}</div><div class="kpi-meta">Synced from YouTube</div></div>
    </div>

    <div class="card">
      <div class="cal-toolbar">
        <div class="cal-month-nav">
          <button type="button" class="btn btn-secondary btn-sm" id="cal-prev">&larr;</button>
          <span class="cal-month-label">${esc(monthLabel)}</span>
          <button type="button" class="btn btn-secondary btn-sm" id="cal-next">&rarr;</button>
          <button type="button" class="btn btn-secondary btn-sm" id="cal-today">Today</button>
        </div>
        <div class="cal-legend">
          <span><i class="cal-dot published"></i>Published on YT</span>
          <span><i class="cal-dot scheduled"></i>Scheduled</span>
          <span><i class="cal-dot uploaded"></i>Uploaded</span>
          <span><i class="cal-dot flagged"></i>Flagged check</span>
        </div>
      </div>
      <div class="cal-grid">
        ${weekdays.map((w) => `<div class="cal-weekday">${w}</div>`).join("")}
        ${leadingBlanks}${dayCells}
      </div>
    </div>

    <div class="split">
      <div class="card card-pad" id="cal-day-panel">
        <div class="empty-state">Loading day details...</div>
      </div>

      <div class="card card-pad">
        <h2 class="card-title" style="margin-bottom:4px;">Content pipeline &amp; Ready to upload</h2>
        <p class="hint" style="margin-bottom:12px;">Items move through <strong>Processing &rarr; Copyright check &rarr; Ready to upload &rarr; Scheduled &rarr; Uploaded</strong>. Scheduled items stay locked until removed.</p>
        ${data.unscheduled.length ? data.unscheduled.map((a, idx) => [a, idx]).slice((listPage - 1) * listSize, listPage * listSize).map(([a, idx]) => `
          <div class="row-item" style="align-items:flex-start;">
            <div class="meta" style="flex:1;cursor:pointer;" data-go="script-detail" data-go-opts='{"scriptId":${a.id}}' tabindex="0" role="link" title="Open full content page">
              <strong style="color:var(--accent);">${esc(a.title)}</strong>
              <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:4px;align-items:center;">
                <span class="badge ${a.kind === "short" ? "badge-red" : "badge-blue"}">${esc(a.kind.toUpperCase())}</span>
                ${_pipelineStageBadge(a)}
              </div>
              ${a.copyright_check?.details ? `<div class="hint" style="margin-top:4px;font-size:11.5px;">${esc(a.copyright_check.details)}</div>` : ""}
            </div>
            <div class="idea-actions">
              ${a.pipeline_stage !== "processing" ? `<button type="button" class="btn btn-secondary btn-sm" data-run-precheck="${a.id}">${a.copyright_check?.status === "clear" ? "Re-check" : "Copyright check"}</button>` : ""}
              ${a.pipeline_stage === "ready_to_upload" ? `<button type="button" class="btn btn-sm" data-sched-item="${idx}">Schedule</button>` : ""}
            </div>
          </div>
        `).join("") + renderPagination({ total: data.unscheduled.length, total_pages: listPages, page: listPage, page_size: listSize, has_prev: listPage > 1, has_next: listPage < listPages }, "cal-list", "inset") : `<div class="empty-state">All items are scheduled or uploaded.</div>`}
      </div>
    </div>
  `;

  bindPagination(root, "cal-list", (n) => { state.calendarListPage = n; renderCalendar(root); });
  document.getElementById("cal-prev").onclick = () => {
    state.calendarMonth = _shiftMonth(state.calendarMonth, -1);
    renderCalendar(root);
  };
  document.getElementById("cal-next").onclick = () => {
    state.calendarMonth = _shiftMonth(state.calendarMonth, 1);
    renderCalendar(root);
  };
  document.getElementById("cal-today").onclick = () => {
    state.calendarMonth = _currentMonthKey();
    state.calendarSelectedDate = _todayIso();
    renderCalendar(root);
  };

  root.querySelectorAll("[data-cal-day]").forEach((btn) => {
    btn.onclick = () => {
      state.calendarSelectedDate = btn.getAttribute("data-cal-day");
      root.querySelectorAll(".cal-cell.selected").forEach((el) => el.classList.remove("selected"));
      btn.classList.add("selected");
      renderCalendarDayPanel(document.getElementById("cal-day-panel"), state.calendarSelectedDate, data.ready_to_schedule || [], data.unscheduled || [], root);
    };
  });

  root.querySelectorAll("[data-run-precheck]").forEach((btn) => {
    btn.onclick = async () => {
      btn.disabled = true;
      const res = await api(`/api/calendar/check/${btn.getAttribute("data-run-precheck")}`, { method: "POST" });
      const st = res.asset?.copyright_check?.status;
      showToast(st === "clear" ? "✓ Greenflag! Ready to upload." : "⚠ Check flagged — review details.");
      renderCalendar(root);
    };
  });

  root.querySelectorAll("[data-sched-item]").forEach((btn) => {
    btn.onclick = () => {
      const asset = data.unscheduled[Number(btn.getAttribute("data-sched-item"))];
      if (asset) openScheduleModal(asset, state.calendarSelectedDate, root);
    };
  });

  renderCalendarDayPanel(document.getElementById("cal-day-panel"), state.calendarSelectedDate, data.ready_to_schedule || [], data.unscheduled || [], root);
}

async function renderCalendarDayPanel(panel, dateKey, readyItems, unscheduledItems, calRoot) {
  if (!panel) return;
  const d = await api(`/api/calendar/day?date=${encodeURIComponent(dateKey)}`);
  const st = d.stats;
  const isFutureOrToday = dateKey >= _todayIso();
  const readableDate = new Date(`${dateKey}T00:00:00`).toLocaleDateString([], { weekday: "long", month: "long", day: "numeric", year: "numeric" });

  panel.innerHTML = `
    <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:12px;">
      <div>
        <h2 class="card-title">${esc(readableDate)}</h2>
        <div class="hint tabular-nums">${st.published_count} published · ${st.scheduled_count} scheduled · ${st.uploaded_count} uploaded</div>
      </div>
      ${isFutureOrToday ? `<button type="button" class="btn btn-sm" id="cal-day-add">+ Add content</button>` : `<span class="hint">Past date</span>`}
    </div>

    <div class="kpi-grid" style="grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-bottom:14px;">
      <div class="kpi-card" style="padding:12px;background:var(--bg-recessed);box-shadow:none;">
        <div class="kpi-label">Day video views</div>
        <div style="font-size:20px;font-weight:700;" class="tabular-nums">${fmtNum(st.published_views)}</div>
      </div>
      <div class="kpi-card" style="padding:12px;background:var(--bg-recessed);box-shadow:none;">
        <div class="kpi-label">Likes / Comments</div>
        <div style="font-size:17px;font-weight:700;" class="tabular-nums">${fmtNum(st.published_likes)} / ${fmtNum(st.published_comments)}</div>
      </div>
      <div class="kpi-card" style="padding:12px;background:var(--bg-recessed);box-shadow:none;">
        <div class="kpi-label">Snapshot total</div>
        <div style="font-size:20px;font-weight:700;" class="tabular-nums">${st.snapshot_views ? fmtNum(st.snapshot_views) : "—"}</div>
      </div>
    </div>

    <div class="sub-title">Scheduled uploads (${d.scheduled_items.length})</div>
    ${d.scheduled_items.length ? d.scheduled_items.map((a) => `
      <div class="row-item" style="align-items:flex-start;">
        <div class="meta" style="flex:1;cursor:pointer;" data-go="script-detail" data-go-opts='{"scriptId":${a.id}}' tabindex="0" role="link" title="Open full content page">
          <strong style="color:var(--accent);">${esc(a.title)}</strong>
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:4px;align-items:center;">
            ${_pipelineStageBadge(a)}
            ${a.schedule_mode !== "youtube" ? `<span class="badge">Local reminder</span>` : a.youtube_video_id
              ? `<span class="badge badge-blue">On YouTube</span>`
              : `<span class="badge badge-amber" title="Press Edit and save again to upload it">Not uploaded to YouTube</span>`}
            ${_greenflagBadge(a.copyright_check)}
            <span class="hint tabular-nums">${a.scheduled_for ? new Date(a.scheduled_for).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : ""}</span>
          </div>
          ${a.copyright_check?.details ? `<div class="hint" style="margin-top:4px;font-size:11.5px;">${esc(a.copyright_check.details)}</div>` : ""}
        </div>
        <div class="idea-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-go="script-detail" data-go-opts='{"scriptId":${a.id}}'>Open</button>
          ${a.output_path ? `<button type="button" class="btn btn-secondary btn-sm" data-open="${esc(a.output_path.replace(/\/[^/]*$/, ""))}">File</button>` : ""}
          <button type="button" class="btn btn-secondary btn-sm" data-day-check="${a.id}">Check</button>
          ${a.upload_status !== "uploaded" ? `<button type="button" class="btn btn-secondary btn-sm" data-day-resched="${a.id}">Edit</button>` : ""}
          ${a.upload_status !== "uploaded"
            ? `<button type="button" class="btn btn-sm" data-mark-uploaded="${a.id}">Mark uploaded</button>`
            : `<button type="button" class="btn btn-secondary btn-sm" data-mark-scheduled="${a.id}">Mark pending</button>`}
          ${a.upload_status !== "uploaded" ? `<button type="button" class="btn btn-ghost-danger btn-sm" data-unsched="${a.id}">Remove</button>` : ""}
        </div>
      </div>
    `).join("") : `<div class="hint" style="padding:8px 0;">Nothing scheduled for this day.</div>`}

    <div class="sub-title" style="margin-top:14px;">Published on YouTube (${d.published_videos.length})</div>
    ${d.published_videos.length ? d.published_videos.map((v) => `
      <div class="top-video-row">
        ${v.thumbnail_url ? `<img class="top-video-thumb" src="${esc(v.thumbnail_url)}" alt="" referrerpolicy="no-referrer" />` : `<span class="top-video-thumb"></span>`}
        <div class="top-video-meta">
          <span class="top-video-title" data-go="comments" data-go-opts='{"videoId":${v.id}}' tabindex="0" role="link">${esc(v.title)}</span>
          <div class="hint tabular-nums">${fmtNum(v.view_count)} views · ${fmtNum(v.like_count)} likes · ${fmtNum(v.comment_count)} comments</div>
        </div>
      </div>
    `).join("") : `<div class="hint" style="padding:8px 0;">No synced YouTube videos published on this day.</div>`}
  `;

  bindOpenButtons(panel);
  document.getElementById("cal-day-add")?.addEventListener("click", () => {
    openAddContentScheduleModal(readyItems, unscheduledItems, dateKey, calRoot);
  });
  panel.querySelectorAll("[data-day-check]").forEach((btn) => {
    btn.onclick = async () => {
      await api(`/api/calendar/check/${btn.getAttribute("data-day-check")}`, { method: "POST" });
      showToast("Pre-upload check updated!");
      renderCalendar(calRoot);
    };
  });
  panel.querySelectorAll("[data-day-resched]").forEach((btn) => {
    btn.onclick = () => {
      const target = d.scheduled_items.find((x) => String(x.id) === btn.getAttribute("data-day-resched"));
      if (target) openScheduleModal(target, dateKey, calRoot, { allowReschedule: true });
    };
  });
  panel.querySelectorAll("[data-mark-uploaded]").forEach((btn) => {
    btn.onclick = async () => {
      await api(`/api/calendar/upload-status/${btn.getAttribute("data-mark-uploaded")}`, {
        method: "POST",
        body: JSON.stringify({ upload_status: "uploaded" }),
      });
      showToast("Marked as uploaded!");
      renderCalendar(calRoot);
    };
  });
  panel.querySelectorAll("[data-mark-scheduled]").forEach((btn) => {
    btn.onclick = async () => {
      await api(`/api/calendar/upload-status/${btn.getAttribute("data-mark-scheduled")}`, {
        method: "POST",
        body: JSON.stringify({ upload_status: "scheduled" }),
      });
      showToast("Marked as pending");
      renderCalendar(calRoot);
    };
  });
  panel.querySelectorAll("[data-unsched]").forEach((btn) => {
    btn.onclick = async () => {
      await api(`/api/calendar/schedule/${btn.getAttribute("data-unsched")}`, { method: "DELETE" });
      showToast("Removed from calendar");
      renderCalendar(calRoot);
    };
  });
}

function openAddContentScheduleModal(readyItems, unscheduledItems, dateKey, calRoot) {
  document.getElementById("schedule-modal")?.remove();
  const backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";
  backdrop.id = "schedule-modal";
  const needsCheck = (unscheduledItems || []).filter((a) => a.pipeline_stage === "copyright_check");

  backdrop.innerHTML = `
    <div class="modal-card" style="max-width:540px;" role="dialog" aria-modal="true">
      <div class="modal-header">
        <div>
          <h2>Add content to ${esc(dateKey)}</h2>
          <div class="hint">Only Ready-to-upload (Greenflag) items not yet scheduled appear below.</div>
        </div>
        <button type="button" class="modal-close" id="sch-close">&times;</button>
      </div>
      ${readyItems.length ? `
        <form id="sch-add-form">
          <div class="modal-body">
            <div class="field">
              <label class="field-label">Select ready content (${readyItems.length} available)</label>
              <select name="asset_id" required>
                ${readyItems.map((a) => `<option value="${a.id}">${esc(a.title)} (${esc(a.kind.toUpperCase())})</option>`).join("")}
              </select>
            </div>
            <div class="grid-2" style="margin-bottom:0;">
              <div class="field"><label class="field-label">Date</label><input type="date" name="date" value="${esc(dateKey)}" min="${_todayIso()}" required /></div>
              <div class="field"><label class="field-label">Time</label><input type="time" name="time" value="18:00" required /></div>
            </div>
            <div class="field">
              <label class="field-label">Schedule mode</label>
              <select name="schedule_mode">
                <option value="youtube">YouTube (uploads now, goes public at this time)</option>
                <option value="local" selected>Local plan (reminder only, uploads nothing)</option>
              </select>
            </div>
            <div id="sch-alert"></div>
          </div>
          <div class="modal-footer">
            <button type="button" class="btn btn-secondary btn-sm" id="sch-cancel">Cancel</button>
            <button type="submit" class="btn btn-sm">Add to calendar</button>
          </div>
        </form>
      ` : `
        <div class="modal-body">
          <div class="notice" style="margin:0 0 12px;">
            No unscheduled <strong>Ready to upload</strong> videos available right now.
            ${needsCheck.length ? " Pass the copyright check on a finished video below, or create a new Short." : ""}
          </div>
          ${needsCheck.map((a) => `
            <div class="row-item" style="padding:8px 0;">
              <div class="meta"><strong>${esc(a.title)}</strong><span class="hint">Needs copyright check</span></div>
              <button type="button" class="btn btn-secondary btn-sm" data-modal-check="${a.id}">Run check</button>
            </div>
          `).join("")}
        </div>
        <div class="modal-footer">
          <button type="button" class="btn btn-secondary btn-sm" id="sch-cancel">Close</button>
          <button type="button" class="btn btn-sm" id="sch-new-script">+ New video</button>
        </div>
      `}
    </div>`;
  document.body.appendChild(backdrop);

  const close = () => backdrop.remove();
  document.getElementById("sch-close").onclick = close;
  document.getElementById("sch-cancel")?.addEventListener("click", close);
  backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });

  document.getElementById("sch-new-script")?.addEventListener("click", () => {
    close();
    navigate("create");
  });
  backdrop.querySelectorAll("[data-modal-check]").forEach((btn) => {
    btn.onclick = async () => {
      btn.disabled = true;
      await api(`/api/calendar/check/${btn.getAttribute("data-modal-check")}`, { method: "POST" });
      close();
      await renderCalendar(calRoot);
    };
  });

  document.getElementById("sch-add-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const assetId = fd.get("asset_id");
    const localDt = new Date(`${fd.get("date")}T${fd.get("time")}:00`);
    const save = e.target.querySelector("[type=submit]");
    const saveLabel = save.textContent;
    save.disabled = true;
    save.textContent = fd.get("schedule_mode") === "youtube" ? "Uploading to YouTube…" : "Saving…";
    try {
      await api(`/api/calendar/schedule/${assetId}`, {
        method: "POST",
        body: JSON.stringify({
          scheduled_for: localDt.toISOString(),
          schedule_mode: fd.get("schedule_mode"),
          require_greenflag: true,
          allow_reschedule: false,
        }),
      });
      state.calendarSelectedDate = String(fd.get("date"));
      state.calendarMonth = String(fd.get("date")).slice(0, 7);
      close();
      showToast("Content added to calendar!");
      renderCalendar(calRoot);
    } catch (err) {
      document.getElementById("sch-alert").innerHTML = `<div class="notice bad" style="margin:0;">${esc(err.message)}</div>`;
      save.disabled = false;
      save.textContent = saveLabel;
    }
  });
}

function openScheduleModal(asset, defaultDate, calRoot, opts = {}) {
  document.getElementById("schedule-modal")?.remove();
  const baseDate = asset.scheduled_for ? _todayIso(new Date(asset.scheduled_for)) : (defaultDate || _todayIso());
  const baseTime = asset.scheduled_for
    ? new Date(asset.scheduled_for).toTimeString().slice(0, 5)
    : "18:00";
  const isGreen = asset.copyright_check?.status === "clear";

  const backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";
  backdrop.id = "schedule-modal";
  backdrop.innerHTML = `
    <div class="modal-card" style="max-width:520px;" role="dialog" aria-modal="true">
      <div class="modal-header">
        <div>
          <h2>Schedule upload</h2>
          <div class="hint">${esc(asset.title)}</div>
        </div>
        <button type="button" class="modal-close" id="sch-close">&times;</button>
      </div>
      <form id="sch-form">
        <div class="modal-body">
          <div class="notice ${isGreen ? "ok" : ""}" style="margin:0;">
            ${isGreen
              ? "✓ Greenflag passed! Ready to schedule."
              : "Pre-upload check not passed yet. Click 'Run check first' below to get a Greenflag before scheduling."}
          </div>
          <div class="grid-2" style="margin-bottom:0;">
            <div class="field"><label class="field-label">Date</label><input type="date" name="date" value="${esc(baseDate)}" required /></div>
            <div class="field"><label class="field-label">Time</label><input type="time" name="time" value="${esc(baseTime)}" required /></div>
          </div>
          <div class="field">
            <label class="field-label">Schedule mode</label>
            <select name="schedule_mode">
              <option value="local" ${asset.schedule_mode !== "youtube" ? "selected" : ""}>Local plan (reminder only, uploads nothing)</option>
              <option value="youtube" ${asset.schedule_mode === "youtube" ? "selected" : ""}>YouTube (uploads now, goes public at this time)</option>
            </select>
            <span class="hint">Use Local plan while you are still editing. Use YouTube when the video is final: it is uploaded as private now, and YouTube publishes it even if your Mac is off.</span>
          </div>
          <div id="sch-alert"></div>
        </div>
        <div class="modal-footer">
          <button type="button" class="btn btn-secondary btn-sm" id="sch-check">Run check first</button>
          <button type="submit" class="btn btn-sm">Save schedule</button>
        </div>
      </form>
    </div>`;
  document.body.appendChild(backdrop);

  const close = () => backdrop.remove();
  document.getElementById("sch-close").onclick = close;
  backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });

  document.getElementById("sch-check").onclick = async (e) => {
    e.currentTarget.disabled = true;
    const res = await api(`/api/calendar/check/${asset.id}`, { method: "POST" });
    close();
    showToast(res.asset?.copyright_check?.status === "clear" ? "✓ Greenflag!" : "⚠ Check flagged");
    openScheduleModal(res.asset, defaultDate, calRoot);
    renderCalendar(calRoot);
  };

  document.getElementById("sch-form").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const localDt = new Date(`${fd.get("date")}T${fd.get("time")}:00`);
    const save = e.target.querySelector("[type=submit]");
    const saveLabel = save.textContent;
    save.disabled = true;
    save.textContent = fd.get("schedule_mode") === "youtube" ? "Uploading to YouTube…" : "Saving…";
    try {
      await api(`/api/calendar/schedule/${asset.id}`, {
        method: "POST",
        body: JSON.stringify({
          scheduled_for: localDt.toISOString(),
          schedule_mode: fd.get("schedule_mode"),
          require_greenflag: true,
          allow_reschedule: Boolean(opts.allowReschedule),
        }),
      });
      state.calendarSelectedDate = String(fd.get("date"));
      state.calendarMonth = String(fd.get("date")).slice(0, 7);
      close();
      showToast("Scheduled on calendar!");
      renderCalendar(calRoot);
    } catch (err) {
      document.getElementById("sch-alert").innerHTML = `<div class="notice bad" style="margin:0;">${esc(err.message)}</div>`;
      save.disabled = false;
      save.textContent = saveLabel;
    }
  };
}

async function renderFiles(root) {
  const d = await api("/api/files");
  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">My files</h1>
        <p class="page-subtitle">Everything Creator Studio makes is saved in one folder on your Mac.</p>
      </div>
      <div class="page-actions"><button class="btn" id="btn-open-root">${icon("folder")}Open in Finder</button></div>
    </div>

    <div class="card card-pad">
      <div class="path-box">
        <code title="${esc(d.path)}">${esc(d.path)}</code>
        <button class="btn btn-secondary btn-sm" id="btn-change-root">Change folder</button>
      </div>
      <p class="hint" style="margin-top:10px;">Sub-folders: Recordings · Shorts · Videos · Reports. Each item gets its own folder with the video and its script. Changing the folder does not move old files.</p>
    </div>

    <div class="card">
      ${d.items.length ? `
        <div class="bulk-bar" id="files-bulk" hidden>
          <span id="files-bulk-count"></span>
          <button type="button" class="btn btn-ghost-danger btn-sm" id="files-bulk-delete">${icon("trash", 14)}Delete selected</button>
        </div>
        <div class="table-wrap"><table class="data-table">
        <thead><tr><th style="width:32px;"><input type="checkbox" id="files-all" aria-label="Select all folders" /></th><th>Folder</th><th>Type</th><th>Files</th><th>Size</th><th>Modified</th><th style="text-align:right;"></th></tr></thead>
        <tbody>
          ${d.items.map((i) => `
            <tr>
              <td><input type="checkbox" class="files-pick" data-path="${esc(i.path)}" data-size="${i.size_bytes}" aria-label="Select ${esc(i.name)}" /></td>
              <td><strong>${esc(i.name)}</strong></td>
              <td><span class="badge">${esc(i.category)}</span></td>
              <td class="tabular-nums">${i.file_count}</td>
              <td class="tabular-nums">${fmtBytes(i.size_bytes)}</td>
              <td class="tabular-nums hint">${fmtDate(i.modified)}</td>
              <td style="text-align:right;"><div class="idea-actions">
                <button class="btn btn-secondary btn-sm" data-open="${esc(i.path)}">${icon("folder", 14)}Open</button>
                <button class="btn btn-ghost-danger btn-sm" data-file-delete="${esc(i.path)}" data-size="${i.size_bytes}">${icon("trash", 14)}Delete</button>
              </div></td>
            </tr>`).join("")}
        </tbody></table></div>`
      : `<div class="empty-state">${emptyIcon("folder")}<h3>No files yet</h3>Record a facecam video and it will appear here, ready to open.</div>`}
    </div>
  `;
  bindOpenButtons(root);
  const deleteFolders = async (paths, bytes, label) => {
    if (!confirm(`Delete ${label} (${fmtBytes(bytes)})?\n\nThis permanently deletes the folder from your Mac and cannot be undone. Items in the Content library keep their script but lose the video.`)) return;
    try {
      reportDeletes(await api("/api/files/delete", { method: "POST", body: JSON.stringify({ paths }) }));
    } catch (err) { showToast(err.message, true); }
    renderFiles(root);
  };
  root.querySelectorAll("[data-file-delete]").forEach((b) => {
    b.onclick = () => deleteFolders([b.getAttribute("data-file-delete")], Number(b.getAttribute("data-size")), "this folder");
  });
  if (d.items.length) {
    const chosen = bindBulk(root, { pick: ".files-pick", all: "#files-all", bar: "#files-bulk", count: "#files-bulk-count" });
    document.getElementById("files-bulk-delete").onclick = () => {
      const boxes = chosen();
      deleteFolders(boxes.map((c) => c.dataset.path), boxes.reduce((n, c) => n + Number(c.dataset.size), 0), `${boxes.length} folder${boxes.length === 1 ? "" : "s"}`);
    };
  }
  document.getElementById("btn-open-root").onclick = () => {
    if (!d.exists) return showToast("Nothing saved yet. Create something first.");
    desktop.openPath(d.path);
  };
  document.getElementById("btn-change-root").onclick = () => chooseWorkspace(() => renderFiles(root));
}

// ---------- Asset library ----------
const ASSET_ICON = { music: "music", broll: "film", image: "image", face: "user", logo: "star", sfx: "volume", font: "type" };
const ASSET_EMPTY = {
  all: "Add your own music, B-roll clips, images and face clips. Videos pick from here and rotate.",
  music: "Add 3-5 tracks you have the rights to; each video picks the next one.",
  broll: "Short clips (3-10 s) of charts, screens, streets or a laptop. Tag them with words from your scripts so lines can find them.",
  image: "Screenshots, charts and photos. Tag them with words from your scripts.",
  face: "Clips of you talking to camera. They fill the screen on lines that need a face.",
  logo: "Your channel logo, ideally a PNG with a transparent background.",
  sfx: "Short whooshes, clicks and pops for scene changes.",
  font: "Upload .ttf or .otf fonts you have the licence for; they appear in the Banner studio font list.",
};

// Local font files registered once per session; resolves to the CSS family name, or null if it can't load.
const fontFaces = new Map();
function fontFamily(key, path) {
  if (!fontFaces.has(key)) {
    const name = `csf-${String(key).replace(/[^a-z0-9_-]/gi, "-")}`;
    fontFaces.set(key, new FontFace(name, `url("file://${encodeURI(path)}")`).load()
      .then((face) => { document.fonts.add(face); return name; })
      .catch(() => null));
  }
  return fontFaces.get(key);
}

// Renders every [data-font-path] element in its own font (falls back to the normal font on error).
function applyFonts(root) {
  root.querySelectorAll("[data-font-path]").forEach(async (el) => {
    const name = await fontFamily(el.dataset.fontKey, el.dataset.fontPath);
    if (name) el.style.fontFamily = `"${name}", sans-serif`;
  });
}

// Preview for an Asset library file: image, hover-to-play video, type specimen, or an icon tile (audio gets its own player).
function mediaPreviewHtml(a, cls = "asset-thumb") {
  if (a.kind === "font") {
    return `<div class="${cls} font-specimen" data-font-key="asset:${esc(a.id)}" data-font-path="${esc(a.file_path)}"><span class="font-specimen-big">Aa Bb Cc 123</span><span>नमस्ते · નમસ્તે · Hello</span></div>`;
  }
  const src = esc(`file://${encodeURI(a.file_path)}`);
  if (a.file_exists && ["image", "logo"].includes(a.kind)) return `<img class="${cls}" src="${src}" alt="" loading="lazy" />`;
  if (a.file_exists && ["broll", "face"].includes(a.kind)) return `<video class="${cls}" src="${src}" muted preload="metadata" playsinline data-hover-play></video>`;
  return `<div class="${cls} media-tile">${icon(ASSET_ICON[a.kind] || "file", 26)}</div>`;
}

function bindHoverPlay(root) {
  root.querySelectorAll("video[data-hover-play]").forEach((v) => {
    v.onmouseenter = () => v.play().catch(() => {});
    v.onmouseleave = () => { v.pause(); v.currentTime = 0; };
  });
}

async function uploadAsset(file, kind, tags = "", title = "") {
  const form = new FormData();
  form.append("file", file);
  form.append("kind", kind);
  form.append("title", title);
  form.append("tags", tags);
  return (await api("/api/assets", { method: "POST", body: form })).asset;
}

async function renderAssets(root) {
  const kind = state.assetKind;
  const data = await api(`/api/assets?kind=${encodeURIComponent(kind)}`);
  const kinds = data.kinds || {};
  const exts = data.extensions || {};
  const uploadKind = kind !== "all" ? kind : "broll";
  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Asset library</h1>
        <p class="page-subtitle">Your own music, B-roll, images and face clips. Videos pick from here and rotate, so no two videos get the same file every time.</p>
      </div>
      <div class="page-actions"><button type="button" class="btn btn-secondary" id="assets-open">${icon("folder")}Open folder</button></div>
    </div>

    <div class="card card-pad">
      <h2 class="card-title" style="margin-bottom:12px;display:flex;align-items:center;gap:8px;">${icon("upload")}Add files</h2>
      <div class="drop-zone" id="assets-drop">
        ${icon("upload", 26)}
        <div><strong>Drop files here</strong> <span class="hint">or</span> <button type="button" class="btn btn-secondary btn-sm" id="assets-choose">Choose files</button></div>
        <div class="hint" id="assets-exts"></div>
        <div class="hint" id="assets-progress" aria-live="polite"></div>
        <input type="file" id="assets-file" multiple hidden />
      </div>
      <div class="grid-3" style="margin:14px 0 0;">
        <div class="field">
          <label class="field-label">Kind</label>
          <select id="assets-kind">${Object.entries(kinds).map(([k, l]) => `<option value="${esc(k)}" ${k === uploadKind ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>
        </div>
        <div class="field">
          <label class="field-label"><span>Tags</span><span class="hint">Used to match script lines</span></label>
          <input type="text" id="assets-tags" placeholder="comma separated, e.g. chart, nifty, laptop" />
        </div>
        <div class="field">
          <label class="field-label"><span>Title</span><span class="hint">Optional</span></label>
          <input type="text" id="assets-title" placeholder="File name if empty (one file only)" />
        </div>
      </div>
    </div>

    <div class="card">
      <div class="yt-tabs">
        ${["all", ...Object.keys(kinds)].map((k) => `
          <button type="button" class="yt-tab ${kind === k ? "active" : ""}" data-asset-kind="${esc(k)}">${esc(k === "all" ? "All" : kinds[k])} (${data.counts?.[k] ?? 0})</button>`).join("")}
      </div>
      ${data.assets.length ? `<div class="asset-grid">${data.assets.map((a) => `
        <div class="asset-card" data-asset="${a.id}">
          ${mediaPreviewHtml(a)}
          <div class="asset-body">
            <div class="asset-head">
              <strong title="${esc(a.title)}">${esc(a.title)}</strong>
              <span class="badge">${esc(a.kind_label)}</span>
            </div>
            ${a.file_exists ? "" : `<div><span class="badge badge-red">${icon("alert", 12)} File missing</span></div>`}
            ${a.file_exists && ["music", "sfx"].includes(a.kind) ? `<audio controls preload="none" src="${esc(`file://${encodeURI(a.file_path)}`)}"></audio>` : ""}
            ${a.tags ? `<div class="chip-list">${a.tags.split(",").map((t) => t.trim()).filter(Boolean).map((t) => `<span class="keyword-chip">${esc(t)}</span>`).join("")}</div>` : ""}
            <div class="hint tabular-nums">${[a.duration_s ? fmtDuration(Math.round(a.duration_s)) : "", fmtBytes(a.size_bytes || 0), `Used ${fmtNum(a.use_count)}×`].filter(Boolean).join(" · ")}</div>
            <label class="check-row"><input type="checkbox" data-asset-rights="${a.id}" ${a.rights_confirmed ? "checked" : ""} /> I own this or have a licence</label>
            <div class="asset-edit" data-asset-edit="${a.id}" hidden>
              <input type="text" data-edit-title value="${esc(a.title)}" placeholder="Title" />
              <input type="text" data-edit-tags value="${esc(a.tags)}" placeholder="Tags, comma separated" />
              <div class="idea-actions" style="justify-content:flex-start;">
                <button type="button" class="btn btn-sm" data-asset-save="${a.id}">${icon("check", 14)}Save</button>
                <button type="button" class="btn btn-secondary btn-sm" data-asset-cancel="${a.id}">Cancel</button>
              </div>
            </div>
            <div class="idea-actions" style="justify-content:flex-start;">
              <button type="button" class="btn btn-secondary btn-sm" data-asset-editbtn="${a.id}">${icon("edit", 14)}Edit</button>
              <button type="button" class="btn btn-ghost-danger btn-sm" data-asset-del="${a.id}">${icon("trash", 14)}Delete</button>
            </div>
          </div>
        </div>`).join("")}</div>`
      : `<div class="empty-state">${emptyIcon(ASSET_ICON[kind] || "layers")}<h3>${kind === "all" ? "Your Asset library is empty" : `No ${esc((kinds[kind] || kind).toLowerCase())} yet`}</h3>${esc(ASSET_EMPTY[kind] || "")}</div>`}
    </div>
  `;

  const kindSel = document.getElementById("assets-kind");
  const extHint = document.getElementById("assets-exts");
  const showExts = () => { extHint.textContent = `Accepted for ${kinds[kindSel.value] || kindSel.value}: ${(exts[kindSel.value] || []).join(", ")}`; };
  kindSel.onchange = showExts;
  showExts();
  const progress = document.getElementById("assets-progress");
  const fileInput = document.getElementById("assets-file");
  const uploadAll = async (files) => {
    const k = kindSel.value;
    const ok = files.filter((f) => (exts[k] || []).some((e) => f.name.toLowerCase().endsWith(e)));
    const rejected = files.length - ok.length;
    if (!ok.length) return showToast(`Those files are not ${kinds[k]}. Accepted: ${(exts[k] || []).join(", ")}`);
    const tags = document.getElementById("assets-tags").value;
    const title = ok.length === 1 ? document.getElementById("assets-title").value.trim() : "";
    let done = 0;
    const errors = [];
    for (const f of ok) {
      progress.textContent = `Uploading ${done + errors.length + 1}/${ok.length}…`;
      try { await uploadAsset(f, k, tags, title); done += 1; } catch (err) { errors.push(`${f.name}: ${err.message}`); }
    }
    progress.textContent = "";
    const skipped = rejected ? ` · ${rejected} skipped (wrong type)` : "";
    showToast(errors.length ? `${done} uploaded, ${errors.length} failed: ${errors[0]}${skipped}` : `Uploaded ${done} file${done === 1 ? "" : "s"}${skipped}`);
    if (state.view === "assets") renderAssets(root);
  };
  document.getElementById("assets-choose").onclick = () => fileInput.click();
  fileInput.onchange = () => { const files = [...fileInput.files]; fileInput.value = ""; if (files.length) uploadAll(files); };
  const drop = document.getElementById("assets-drop");
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => {
    e.preventDefault();
    drop.classList.remove("over");
    const files = [...(e.dataTransfer?.files || [])];
    if (files.length) uploadAll(files);
  };
  document.getElementById("assets-open").onclick = () => desktop.openPath(data.folder);
  root.querySelectorAll("[data-asset-kind]").forEach((b) => {
    b.onclick = () => { state.assetKind = b.dataset.assetKind; renderAssets(root); };
  });
  bindHoverPlay(root);
  applyFonts(root);

  const patch = (id, body) => api(`/api/assets/${id}`, { method: "PATCH", body: JSON.stringify(body) });
  root.querySelectorAll("[data-asset-rights]").forEach((c) => {
    c.onchange = async () => {
      try {
        await patch(c.dataset.assetRights, { rights_confirmed: c.checked });
        showToast(c.checked ? "Rights confirmed" : "Rights unconfirmed");
      } catch (err) { c.checked = !c.checked; showToast(err.message, true); }
    };
  });
  const editBox = (id) => root.querySelector(`[data-asset-edit="${id}"]`);
  root.querySelectorAll("[data-asset-editbtn]").forEach((b) => { b.onclick = () => { editBox(b.dataset.assetEditbtn).hidden = false; }; });
  root.querySelectorAll("[data-asset-cancel]").forEach((b) => { b.onclick = () => { editBox(b.dataset.assetCancel).hidden = true; }; });
  root.querySelectorAll("[data-asset-save]").forEach((b) => {
    b.onclick = async () => {
      const box = editBox(b.dataset.assetSave);
      b.disabled = true;
      try {
        await patch(b.dataset.assetSave, { title: box.querySelector("[data-edit-title]").value, tags: box.querySelector("[data-edit-tags]").value });
        showToast("Saved");
        renderAssets(root);
      } catch (err) { showToast(err.message, true); b.disabled = false; }
    };
  });
  root.querySelectorAll("[data-asset-del]").forEach((b) => {
    b.onclick = async () => {
      if (!confirm("Delete this file from your Asset library? Videos already made keep their copy.")) return;
      b.disabled = true;
      try {
        await api(`/api/assets/${b.dataset.assetDel}`, { method: "DELETE" });
        showToast("Deleted from Asset library");
      } catch (err) { showToast(err.message, true); }
      renderAssets(root);
    };
  });
}

async function chooseWorkspace(done) {
  const folder = await desktop.chooseFolder();
  if (!folder) return;
  await api("/api/settings", { method: "POST", body: JSON.stringify({ workspace_dir: folder }) });
  showToast("Files will now be saved in the new folder");
  done();
}

const minutesText = (m) => (m >= 120 ? `${fmtNum(Math.round(m / 60))} h` : `${fmtNum(Math.round(m))} min`);
const secondsText = (s) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;

// Watch time, subscribers and traffic come live from YouTube Analytics, so they load after the page.
async function renderYtAnalytics(el, channelId, days = 28) {
  const head = `<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:12px;">
    <h3 class="card-title">Watch time and growth</h3>
    <select aria-label="Period" data-ya-days style="width:auto;">${options([[7, "Last 7 days"], [28, "Last 28 days"], [90, "Last 90 days"], [365, "Last year"]], days)}</select></div>`;
  const bind = () => { el.querySelector("[data-ya-days]").onchange = (e) => renderYtAnalytics(el, channelId, Number(e.target.value)); };
  el.innerHTML = `${head}<p class="hint" role="status">Loading from YouTube...</p>`;
  bind();
  el.dataset.days = days;
  let a;
  try {
    a = await api(`/api/channel/${channelId}/analytics?days=${days}`);
  } catch (err) {
    if (!el.isConnected || el.dataset.days !== String(days)) return;
    el.innerHTML = `${head}<p class="hint">${esc(err.message)}</p>`;
    return bind();
  }
  if (!el.isConnected || el.dataset.days !== String(days)) return; // left the page, or picked another period
  const t = a.totals, net = t.subscribers_gained - t.subscribers_lost;
  const most = Math.max(1, ...a.traffic.map((x) => x.views));
  const kpi = (label, value) => `<div class="kpi-card" style="background:var(--bg-recessed);"><div class="kpi-label">${label}</div><div class="kpi-value tabular-nums">${value}</div></div>`;
  let sum = 0;
  el.innerHTML = `${head}
    <div class="kpi-grid">${kpi("Views", fmtNum(t.views))}${kpi("Watch time", minutesText(t.watch_minutes))}${kpi("Average view", secondsText(t.average_view_seconds))}${kpi("New subscribers", `${net > 0 ? "+" : ""}${fmtNum(net)}`)}</div>
    <h4 class="field-label" style="margin:14px 0 6px;">Watch time per day (minutes)</h4>${lineChart(a.daily.map((d) => ({ date: d.date, views: d.watch_minutes })), "Watch time per day in minutes")}
    <h4 class="field-label" style="margin:14px 0 6px;">Subscribers gained in this period</h4>${lineChart(a.daily.map((d) => ({ date: d.date, views: Math.max(0, (sum += d.subscribers)) })), "Subscribers gained over time")}
    ${a.traffic.length ? `<h4 class="field-label" style="margin:14px 0 6px;">Where viewers come from</h4>${a.traffic.map((x) => `<div class="bar-row">
      <div class="bar-row-head"><span>${esc(x.source)}</span><span class="tabular-nums"><strong>${fmtNum(x.views)}</strong> views · ${minutesText(x.watch_minutes)}</span></div>
      <div class="bar-track"><div class="bar-fill" style="width:${Math.max(2, Math.round((x.views / most) * 100))}%"></div></div></div>`).join("")}` : ""}
    ${a.top.length ? `<h4 class="field-label" style="margin:14px 0 6px;">Top videos in this period</h4><div class="table-wrap"><table class="data-table">
      <thead><tr><th>Video</th><th>Views</th><th>Watch time</th><th>Average view</th><th>Subscribers</th></tr></thead>
      <tbody>${a.top.map((v) => `<tr><td>${esc(v.title)}</td><td class="tabular-nums">${fmtNum(v.views)}</td><td class="tabular-nums">${minutesText(v.watch_minutes)}</td><td class="tabular-nums">${secondsText(v.average_view_seconds)}</td><td class="tabular-nums">${fmtNum(v.subscribers)}</td></tr>`).join("")}</tbody></table></div>` : ""}`;
  bind();
}

async function renderChannel(root) {
  const params = new URLSearchParams({
    range: state.channelRange,
    videos_page: String(state.channelVideosPage),
    videos_page_size: "10",
    tags_page: String(state.channelTagsPage),
    tags_page_size: "5",
    q: state.channelVideoQuery,
    tag: state.channelTagFilter,
  });
  const data = await api(`/api/channel?${params.toString()}`);
  const googleOk = state.bootstrap?.google_configured;
  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Channel analytics</h1>
        <p class="page-subtitle">Cached local YouTube stats, paginated tag response breakdown, trends, and comments.</p>
      </div>
      <div class="page-actions">
        <button class="btn" id="btn-connect-channel">+ Connect a channel</button>
      </div>
    </div>

    <div class="analytics-toolbar">
      ${renderRangeBar(state.channelRange, "data-ch-range")}
      <span class="sync-chip">
        <span class="dot ${data.channels.length ? "on" : ""}"></span>
        <span>Local DB cache · ${esc(fmtSyncInterval(data.sync_interval_minutes))}</span>
      </span>
    </div>

    ${!data.channels.length ? `
      <div class="card card-pad"><div class="empty-state">
        <h3>No YouTube channel connected</h3>
        <p class="hint" style="margin:6px 0 14px;">Connect your channel to sync video stats and comments. Needs a Google Client ID in Settings.</p>
      </div></div>
    ` : data.channels.map((c) => {
      const hasThumb = Boolean(c.thumbnail_url && /^https?:\/\//i.test(c.thumbnail_url));
      const initial = esc(channelInitial(c.channel_title));
      const tagPage = c.breakdown_page;
      const vidPage = c.videos_page;
      return `
      <div class="card" style="margin-bottom:20px;">
        <div class="card-header">
          <div class="channel-head">
            ${hasThumb
              ? `<img class="channel-head-avatar" src="${esc(c.thumbnail_url)}" alt="" referrerpolicy="no-referrer" />`
              : `<span class="channel-head-fallback">${initial}</span>`}
            <div>
              <h2 class="card-title">${esc(c.channel_title)}</h2>
              <div class="hint">${c.summary.video_count} videos (${esc(data.range_label)}) · ${c.summary.shorts_count} Shorts · ${c.summary.long_count} Long · Last synced ${esc(fmtRelative(c.last_synced_at))}</div>
            </div>
          </div>
          <div class="page-actions">
            <button type="button" class="btn btn-secondary btn-sm" data-open-studio="${esc(c.studio_url || "https://studio.youtube.com/")}">YouTube Studio</button>
            <button type="button" class="btn btn-secondary btn-sm" data-sync-channel="${c.id}" ${c.is_syncing ? "disabled" : ""}>${c.is_syncing ? "Syncing..." : "Sync now"}</button>
          </div>
        </div>
        <div class="card-body">
          <div class="kpi-grid">
            <div class="kpi-card" style="background:var(--bg-recessed);"><div class="kpi-label">Total views</div><div class="kpi-value tabular-nums">${fmtNum(c.summary.total_views)}</div></div>
            <div class="kpi-card" style="background:var(--bg-recessed);"><div class="kpi-label">Total likes</div><div class="kpi-value tabular-nums">${fmtNum(c.summary.total_likes)}</div></div>
            <div class="kpi-card" style="background:var(--bg-recessed);"><div class="kpi-label">Comments</div><div class="kpi-value tabular-nums">${fmtNum(c.summary.total_comments)}</div></div>
            <div class="kpi-card" style="background:var(--bg-recessed);"><div class="kpi-label">Engagement</div><div class="kpi-value tabular-nums">${c.summary.engagement_rate}%</div></div>
          </div>
          <div class="card card-pad" style="box-shadow:none;margin-bottom:18px;">
            <h3 class="card-title" style="margin-bottom:12px;">New views per day · ${esc(data.range_label)}</h3>
            ${newViewsChart(c.summary.new_views)}
          </div>
          <div class="card card-pad" style="box-shadow:none;margin-bottom:18px;" data-yt-analytics="${c.id}"></div>
          ${tagPage.total ? `
            <div class="card" style="background:var(--bg-recessed);box-shadow:none;margin-bottom:18px;">
              <div class="card-header">
                <h3 class="card-title">Audience response by tag</h3>
                <span class="hint">Click a tag to filter videos</span>
              </div>
              <div class="card-body">
                ${tagPage.items.map((r, i) => {
                  const isTop = tagPage.page === 1 && i === 0;
                  const pct = c.summary.max_tag_views ? Math.max(4, Math.round((r.avg_views / c.summary.max_tag_views) * 100)) : 4;
                  return `<div class="bar-row">
                    <div class="bar-row-head">
                      <button type="button" class="tag-btn" data-filter-tag="${esc(r.tag)}">
                        <span class="badge ${state.channelTagFilter === r.tag ? "badge-blue" : ""}">${esc(r.tag)}</span>
                        <span class="hint">(${r.count})</span>
                      </button>
                      <span class="tabular-nums"><strong>${fmtNum(r.avg_views)}</strong> avg views · ${fmtNum(r.avg_likes)} likes</span>
                    </div>
                    <div class="bar-track" style="background:var(--bg-elevated);"><div class="bar-fill ${isTop ? "top" : ""}" style="width:${pct}%"></div></div>
                  </div>`;
                }).join("")}
              </div>
              ${renderPagination(tagPage, "ch-tags")}
            </div>
          ` : ""}
          <div class="filter-row">
            <input type="search" id="ch-video-search" value="${esc(state.channelVideoQuery)}" placeholder="Search videos in this channel..." />
            <select id="ch-tag-select">
              <option value="all" ${state.channelTagFilter === "all" ? "selected" : ""}>All tags</option>
              ${data.tags.map((t) => `<option value="${esc(t)}" ${state.channelTagFilter === t ? "selected" : ""}>${esc(t)}</option>`).join("")}
            </select>
            ${(state.channelVideoQuery || state.channelTagFilter !== "all")
              ? `<button type="button" class="btn btn-secondary btn-sm" id="ch-clear-filters">Clear filters</button>`
              : ""}
          </div>
          ${vidPage.items.length ? `
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Video</th><th>Tag</th><th>Views</th><th>Likes</th><th>Comments</th></tr></thead>
              <tbody>
                ${vidPage.items.map((v) => `
                  <tr>
                    <td>
                      <div style="display:flex;align-items:center;gap:12px;">
                        ${v.thumbnail_url ? `<img class="thumb" src="${esc(v.thumbnail_url)}" alt="" referrerpolicy="no-referrer" />` : ""}
                        <div>
                          <div style="font-weight:500;cursor:pointer;color:var(--accent);" data-go="comments" data-go-opts='{"videoId":${v.id}}' tabindex="0" role="link">${esc(v.title)}</div>
                          <div class="hint">${v.published_at ? new Date(v.published_at).toLocaleDateString() : "—"}</div>
                        </div>
                      </div>
                    </td>
                    <td>
                      <select data-tag-video="${v.id}" aria-label="Video type" style="width:auto;padding:5px 8px;">
                        ${data.tags.map((t) => `<option value="${esc(t)}" ${v.content_tag === t ? "selected" : ""}>${esc(t)}</option>`).join("")}
                      </select>
                    </td>
                    <td class="tabular-nums">${fmtNum(v.view_count)}</td>
                    <td class="tabular-nums">${fmtNum(v.like_count)}</td>
                    <td class="tabular-nums">${fmtNum(v.comment_count)} (${v.synced_comments_count} synced)</td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
          ${renderPagination(vidPage, "ch-videos")}
          ` : `<div class="empty-state">No videos match the current range or filter.</div>`}
        </div>
      </div>`;
    }).join("")}
  `;

  root.querySelectorAll("[data-yt-analytics]").forEach((el) => renderYtAnalytics(el, el.dataset.ytAnalytics));
  document.getElementById("btn-connect-channel").onclick = () => {
    if (!googleOk) {
      showToast("Configure Google Client ID & Secret in Setup & Settings first.");
      navigate("settings");
      return;
    }
    desktop.openExternal(`${desktop.apiBase}/channel/connect`);
  };
  root.querySelectorAll("[data-ch-range]").forEach((btn) => {
    btn.onclick = () => {
      state.channelRange = btn.getAttribute("data-ch-range");
      state.channelVideosPage = 1;
      state.channelTagsPage = 1;
      renderChannel(root);
    };
  });
  root.querySelectorAll("[data-open-studio]").forEach((btn) => {
    btn.onclick = () => desktop.openExternal(btn.getAttribute("data-open-studio"));
  });
  root.querySelectorAll("[data-filter-tag]").forEach((btn) => {
    btn.onclick = () => {
      const picked = btn.getAttribute("data-filter-tag");
      state.channelTagFilter = state.channelTagFilter === picked ? "all" : picked;
      state.channelVideosPage = 1;
      renderChannel(root);
    };
  });
  const tagSelect = document.getElementById("ch-tag-select");
  if (tagSelect) {
    tagSelect.onchange = () => {
      state.channelTagFilter = tagSelect.value;
      state.channelVideosPage = 1;
      renderChannel(root);
    };
  }
  const clearBtn = document.getElementById("ch-clear-filters");
  if (clearBtn) {
    clearBtn.onclick = () => {
      state.channelTagFilter = "all";
      state.channelVideoQuery = "";
      state.channelVideosPage = 1;
      renderChannel(root);
    };
  }
  const vidSearch = document.getElementById("ch-video-search");
  if (vidSearch) {
    let t;
    vidSearch.oninput = () => {
      clearTimeout(t);
      t = setTimeout(async () => {
        const cursorPos = vidSearch.selectionStart;
        state.channelVideoQuery = vidSearch.value.trim();
        state.channelVideosPage = 1;
        await renderChannel(root);
        const restored = document.getElementById("ch-video-search");
        if (restored) {
          restored.focus();
          if (typeof cursorPos === "number") {
            const safePos = Math.min(cursorPos, restored.value.length);
            restored.setSelectionRange(safePos, safePos);
          }
        }
      }, 220);
    };
  }
  bindPagination(root, "ch-tags", (page) => {
    state.channelTagsPage = page;
    renderChannel(root);
  });
  bindPagination(root, "ch-videos", (page) => {
    state.channelVideosPage = page;
    renderChannel(root);
  });
}

async function syncChannel(id) {
  await api(`/api/channel/${id}/sync`, { method: "POST" });
  showToast("Channel sync queued");
  refreshBootstrap().catch(() => {});
}

async function updateVideoTag(videoId, tag) {
  await api(`/api/channel/videos/${videoId}/tag`, {
    method: "POST",
    body: JSON.stringify({ content_tag: tag }),
  });
  showToast(`Tagged as ${tag}`);
  if (state.view === "channel") {
    renderChannel(pageRoot(true)).catch(() => {});
  }
}

async function renderComments(root) {
  const data = await api(`/api/channel/videos/${state.activeCommentsVideoId}/comments?page=${state.commentsPage}&page_size=15`);
  const v = data.video;
  if (root.isConnected) setCrumb({ title: v.title });
  root.innerHTML = `
    <div class="card card-pad" style="margin-bottom:18px;">
      <h1 class="page-title">${esc(v.title)}</h1>
      <p class="page-subtitle tabular-nums">${fmtNum(v.view_count)} views · ${fmtNum(v.like_count)} likes · ${fmtNum(v.comment_count)} comments</p>
    </div>
    <div class="card">
      <div class="card-body">
        ${data.comments.length ? data.comments.map((c) => `
          <div style="padding:12px 0;border-bottom:1px solid var(--border);">
            <div style="display:flex;gap:10px;align-items:center;margin-bottom:4px;">
              <strong>${esc(c.author)}</strong>
              <span class="badge tabular-nums">${fmtNum(c.like_count)} likes</span>
            </div>
            <div style="white-space:pre-wrap;">${esc(c.text)}</div>
          </div>
        `).join("") : `<div class="empty-state">No synced comments yet.</div>`}
      </div>
      ${renderPagination(data.comments_page, "comments")}
    </div>
  `;
  bindPagination(root, "comments", (page) => {
    state.commentsPage = page;
    renderComments(root);
  });
}

function fmtDuration(sec) {
  const s = Math.max(0, Number(sec || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
  return `${m}:${String(r).padStart(2, "0")}`;
}

async function renderTrends(root) {
  const params = new URLSearchParams({
    mode: state.trendsMode,
    q: state.trendsQuery,
    kind: state.trendsKind,
    order: state.trendsOrder,
    region: state.trendsRegion,
    refresh: state.trendsForceRefresh ? "true" : "false",
    page: String(state.trendsPage),
    page_size: "12",
  });
  state.trendsForceRefresh = false;

  root.innerHTML = `<div class="page-header"><div><h1 class="page-title">Trending &amp; search</h1><p class="page-subtitle">Find top-performing YouTube videos and Shorts to inspire your next creation.</p></div></div><div class="empty-state">Loading from YouTube...</div>`;
  let data;
  try {
    data = await api(`/api/trends?${params.toString()}`);
    state.trendsSignedOut = false;
  } catch (err) {
    const signedOut = /reconnect/i.test(err.message);
    root.innerHTML = `
      <div class="page-header"><div><h1 class="page-title">Trending &amp; search</h1></div></div>
      <div class="card card-pad"><div class="empty-state"><h3>${signedOut ? "Sign in to YouTube again" : "Could not load trends"}</h3><p class="hint" style="margin-bottom:12px;">${esc(err.message)}</p>
        ${signedOut ? `<button type="button" class="btn btn-sm" data-reconnect>Reconnect YouTube</button>` : ""}
        <button type="button" class="btn btn-secondary btn-sm" id="trends-again">Try again</button>
        ${signedOut ? `<p class="hint" style="margin-top:14px;">Happens every week? In Google Cloud Console open your project's OAuth consent screen and press "Publish app". Google ends the sign-in of a project in Testing after 7 days.</p>` : ""}</div></div>`;
    state.trendsSignedOut = signedOut;
    root.querySelector("#trends-again").onclick = () => renderTrends(root);
    return;
  }

  if (!data.connected) {
    root.innerHTML = `
      <div class="page-header"><div><h1 class="page-title">Trending &amp; search</h1><p class="page-subtitle">Find top-performing YouTube videos and Shorts.</p></div></div>
      <div class="card card-pad"><div class="empty-state">
        <h3>Connect your YouTube channel first</h3>
        <p class="hint" style="margin:6px 0 14px;">Link a Google/YouTube account in Settings to discover trending videos and search YouTube.</p>
        <button type="button" class="btn btn-sm" data-go="settings">Open Settings</button>
      </div></div>`;
    return;
  }

  const items = data.items || [];
  const pageInfo = data.items_page;
  const focusTopics = data.focus_topics || [];
  const visibleTopics = state.trendsShowAllTopics ? focusTopics : focusTopics.slice(0, 8);
  const hiddenTopicCount = Math.max(0, focusTopics.length - 8);

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Trending &amp; search</h1>
        <p class="page-subtitle">Discover viral videos &amp; Shorts on YouTube and turn any of them into your own script.</p>
      </div>
      <div class="page-actions" style="align-items:center;">
        ${items.length ? `<span class="sync-chip"><span class="dot ${data.cached ? "on" : "warn"}"></span><span>${data.cached ? "Cached (10m) · Quota saved" : "Fresh from YouTube"}</span></span>` : ""}
        <button type="button" class="btn btn-secondary btn-sm" data-go="channel-profile">Manage topics</button>
        ${state.trendsMode === "niche" ? `<button type="button" class="btn btn-secondary btn-sm" data-go="strategy">Suggest topics for this niche</button>` : ""}
        <button type="button" class="btn btn-secondary btn-sm" id="btn-trends-refresh">Refresh</button>
      </div>
    </div>

    <div class="card card-pad" style="margin-bottom:20px;">
      <form id="trends-form" style="display:flex;flex-direction:column;gap:12px;">
        <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;">
          <div class="range-bar">
            <button type="button" class="range-pill ${state.trendsMode === "niche" ? "active" : ""}" data-trend-mode="niche">For my niche</button>
            <button type="button" class="range-pill ${state.trendsMode === "trending" ? "active" : ""}" data-trend-mode="trending">Trending now</button>
            <button type="button" class="range-pill ${state.trendsMode === "search" ? "active" : ""}" data-trend-mode="search">Search YouTube</button>
          </div>
          <input type="search" id="trends-q" value="${esc(state.trendsQuery)}" placeholder="Search topic (e.g. AI tools, trading, shorts ideas)..." style="flex:1;min-width:220px;" />
          <button type="submit" class="btn btn-sm">Search</button>
        </div>
        ${focusTopics.length ? `
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <span class="hint" style="font-weight:600;white-space:nowrap;">Your channel topics:</span>
            <div class="chip-list">
              ${visibleTopics.map((t) => {
                const isActive = state.trendsMode === "search" && state.trendsQuery.toLowerCase() === t.toLowerCase();
                return `<button type="button" class="keyword-chip ${isActive ? "good" : "suggest"}" data-trend-topic="${esc(t)}" title="Search YouTube for '${esc(t)}'">${esc(t)}</button>`;
              }).join("")}
              ${hiddenTopicCount > 0 ? `<button type="button" class="keyword-chip" id="btn-trends-toggle-topics" style="cursor:pointer;font-family:inherit;">${state.trendsShowAllTopics ? "Show less" : `+${hiddenTopicCount} more`}</button>` : ""}
            </div>
          </div>
        ` : ""}
        <div class="filter-row" style="margin-bottom:0;">
          <select id="trends-kind">
            <option value="all" ${state.trendsKind === "all" ? "selected" : ""}>All formats</option>
            <option value="short" ${state.trendsKind === "short" ? "selected" : ""}>Shorts (≤60s)</option>
            <option value="long" ${state.trendsKind === "long" ? "selected" : ""}>Long videos</option>
          </select>
          <select id="trends-order">
            <option value="viewCount" ${state.trendsOrder === "viewCount" ? "selected" : ""}>Most viewed</option>
            <option value="relevance" ${state.trendsOrder === "relevance" ? "selected" : ""}>Relevance</option>
            <option value="date" ${state.trendsOrder === "date" ? "selected" : ""}>Newest</option>
            <option value="rating" ${state.trendsOrder === "rating" ? "selected" : ""}>Top rated</option>
          </select>
          <select id="trends-region">
            <option value="IN" ${state.trendsRegion === "IN" ? "selected" : ""}>India (IN)</option>
            <option value="US" ${state.trendsRegion === "US" ? "selected" : ""}>United States (US)</option>
            <option value="GB" ${state.trendsRegion === "GB" ? "selected" : ""}>United Kingdom (GB)</option>
            <option value="GLOBAL" ${state.trendsRegion === "GLOBAL" ? "selected" : ""}>Global</option>
          </select>
        </div>
      </form>
    </div>

    ${data.needs_query ? `
      <div class="card card-pad"><div class="empty-state"><h3>Enter a search topic</h3><p class="hint">Type a keyword like "AI news", "python tips", or "tech shorts" and press Search.</p></div></div>
    ` : items.length ? `
      <div class="trend-grid">
        ${items.map((v, idx) => `
          <div class="trend-card">
            <div class="trend-thumb-wrap">
              ${v.thumbnail_url ? `<img src="${esc(v.thumbnail_url)}" alt="" referrerpolicy="no-referrer" />` : ""}
              <span class="trend-duration ${v.is_short ? "short" : ""}">${v.is_short ? "SHORT · " : ""}${fmtDuration(v.duration_seconds)}</span>
            </div>
            <div class="trend-body">
              <div class="trend-title" data-open-url="${esc(v.watch_url)}" title="${esc(v.title)}">${esc(v.title)}</div>
              <div class="hint">${esc(v.channel_title)} · ${v.published_at ? new Date(v.published_at).toLocaleDateString() : ""}</div>
              <div class="hint tabular-nums"><strong>${fmtNum(v.view_count)}</strong> views · ${fmtNum(v.like_count)} likes · ${fmtNum(v.comment_count)} comments</div>
              <div class="trend-actions">
                <button type="button" class="btn btn-sm" data-go="create" data-go-opts="${esc(JSON.stringify({ topic: v.title }))}">Is par video banao</button>
                <button type="button" class="btn btn-secondary btn-sm" data-trend-script="${idx}">Use its script</button>
              </div>
            </div>
          </div>
        `).join("")}
      </div>
      ${pageInfo && pageInfo.total_pages > 1 ? `<div class="card" style="margin-top:16px;">${renderPagination(pageInfo, "trends")}</div>` : ""}
    ` : `<div class="card card-pad"><div class="empty-state"><h3>No matching videos found</h3><p class="hint">Try switching format to "All formats" or using a broader keyword.</p></div></div>`}
  `;

  root.querySelectorAll("[data-trend-mode]").forEach((btn) => {
    btn.onclick = () => {
      state.trendsMode = btn.getAttribute("data-trend-mode");
      state.trendsPage = 1;
      renderTrends(root);
    };
  });
  root.querySelectorAll("[data-trend-topic]").forEach((btn) => {
    btn.onclick = () => {
      state.trendsMode = "search";
      state.trendsQuery = btn.getAttribute("data-trend-topic");
      state.trendsPage = 1;
      renderTrends(root);
    };
  });
  document.getElementById("btn-trends-toggle-topics")?.addEventListener("click", () => {
    state.trendsShowAllTopics = !state.trendsShowAllTopics;
    renderTrends(root);
  });
  document.getElementById("trends-form").onsubmit = (e) => {
    e.preventDefault();
    state.trendsQuery = document.getElementById("trends-q").value.trim();
    if (state.trendsQuery) state.trendsMode = "search";
    state.trendsPage = 1;
    renderTrends(root);
  };
  document.getElementById("trends-kind").onchange = (e) => { state.trendsKind = e.target.value; state.trendsPage = 1; renderTrends(root); };
  document.getElementById("trends-order").onchange = (e) => { state.trendsOrder = e.target.value; state.trendsPage = 1; renderTrends(root); };
  document.getElementById("trends-region").onchange = (e) => { state.trendsRegion = e.target.value; state.trendsPage = 1; renderTrends(root); };
  document.getElementById("btn-trends-refresh").onclick = () => { state.trendsForceRefresh = true; renderTrends(root); };
  root.querySelectorAll("[data-open-url]").forEach((el) => {
    el.onclick = () => desktop.openExternal(el.getAttribute("data-open-url"));
  });
  root.querySelectorAll("[data-trend-script]").forEach((btn) => {
    btn.onclick = () => {
      const item = items[Number(btn.getAttribute("data-trend-script"))];
      navigate("create", { url: item.watch_url, title: item.title });
    };
  });
  bindPagination(root, "trends", (page) => {
    state.trendsPage = page;
    renderTrends(root);
  });
}

async function renderChannelProfile(root) {
  const data = await api("/api/channel-profile");
  const channels = data.channels || [];
  if (!channels.length) {
    root.innerHTML = `
      <div class="page-header"><div><h1 class="page-title">Channel profile &amp; SEO</h1><p class="page-subtitle">Sync, analyze, and update your YouTube banner, description, keywords, and sections.</p></div></div>
      <div class="card card-pad"><div class="empty-state">
        <h3>No YouTube channel connected</h3>
        <p class="hint" style="margin:6px 0 14px;">Connect your channel in Settings to manage branding and push updates directly to YouTube.</p>
        <button type="button" class="btn btn-sm" data-go="settings">Open Settings</button>
      </div></div>`;
    return;
  }

  let ch = channels.find((c) => c.id === state.activeProfileChannelId) || channels[0];
  state.activeProfileChannelId = ch.id;
  const a = ch.analysis;
  const scoreClass = a.score >= 75 ? "good" : a.score >= 45 ? "warn" : "";
  const dotClass = { ok: "on", warn: "warn", bad: "bad", tip: "" };
  const initial = esc(channelInitial(ch.channel_title));
  const hasBanner = Boolean(ch.banner_url && /^https?:\/\//i.test(ch.banner_url));
  const isInitialSyncPending = !ch.profile_synced_at;

  if (data.auto_syncing) {
    setTimeout(() => {
      if (state.view === "channel-profile") renderChannelProfile(root).catch(() => {});
    }, 2200);
  }

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Channel profile &amp; SEO</h1>
        <p class="page-subtitle">Sync branding from YouTube, analyze content alignment, regenerate banner &amp; copy, and push updates live.</p>
      </div>
      <div class="page-actions" style="align-items:center;">
        ${channels.length > 1 ? `
          <select id="profile-channel-select" style="width:auto;min-width:190px;">
            ${channels.map((c) => `<option value="${c.id}" ${c.id === ch.id ? "selected" : ""}>${esc(c.channel_title)}</option>`).join("")}
          </select>` : ""}
        <button type="button" class="btn btn-secondary btn-sm" id="btn-profile-studio">YouTube Studio</button>
        <button type="button" class="btn btn-secondary btn-sm" id="btn-profile-sync">Sync from YouTube</button>
        <button type="button" class="btn btn-secondary btn-sm" id="btn-open-regen-brand">✨ Regenerate brand</button>
        <button type="button" class="btn btn-sm" id="btn-profile-push-all">Save &amp; Push to YouTube</button>
      </div>
    </div>

    ${isInitialSyncPending ? `<div class="notice" style="display:flex;align-items:center;justify-content:space-between;gap:12px;">
      <span>${data.auto_syncing ? "Syncing your live banner, description, keywords, and stats from YouTube..." : "Live branding hasn't been synced yet. Click Sync from YouTube to pull your current banner, handle, description, and sections."}</span>
      <button type="button" class="btn btn-secondary btn-sm" id="btn-banner-notice-sync">Sync now</button>
    </div>` : ""}

    <div class="card">
      <div class="profile-banner" id="profile-banner-box">
        ${hasBanner
          ? `<img id="profile-banner-img" src="${esc(ch.banner_url)}" alt="Channel banner" referrerpolicy="no-referrer" />`
          : `<div class="profile-banner-empty">${isInitialSyncPending ? "Syncing banner from YouTube..." : "No banner loaded yet — open the Banner studio or upload one"}</div>`}
        <div class="profile-banner-actions">
          <button type="button" class="btn btn-secondary btn-sm" id="btn-banner-regen">${icon("image", 14)}Banner studio</button>
          <button type="button" class="btn btn-secondary btn-sm" id="btn-upload-banner">Upload banner (2048×1152)</button>
          <input type="file" id="profile-banner-file" accept="image/jpeg,image/png,image/webp" hidden />
        </div>
      </div>
      <div class="profile-header-bar">
        <div class="channel-head">
          ${ch.thumbnail_url && /^https?:\/\//i.test(ch.thumbnail_url)
            ? `<img class="profile-avatar-lg" src="${esc(ch.thumbnail_url)}" alt="" referrerpolicy="no-referrer" />`
            : `<span class="profile-avatar-lg fallback">${initial}</span>`}
          <div>
            <h2 style="margin:0;font-size:18px;font-weight:700;">${esc(ch.channel_title)} ${ch.handle ? `<span class="hint" style="font-weight:500;">${esc(ch.handle)}</span>` : ""}</h2>
            <div class="hint tabular-nums">${fmtNum(ch.subscriber_count)} subscribers · ${fmtNum(ch.channel_view_count)} views · ${fmtNum(ch.channel_video_count)} videos · Profile synced ${esc(fmtRelative(ch.profile_synced_at))}</div>
          </div>
        </div>
        <span class="score-badge ${scoreClass}" title="Channel SEO & content alignment score">${a.score}/100</span>
      </div>
    </div>

    <div id="profile-alert"></div>

    <div class="profile-grid">
      <div class="stack-col">
        <div class="card card-pad">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:14px;flex-wrap:wrap;">
            <h2 class="card-title">Edit channel branding</h2>
            <button type="button" class="btn btn-secondary btn-sm" id="btn-profile-ai" ${data.has_llm ? "" : 'title="Configure an AI model in Settings first"'}>AI suggest</button>
          </div>
          <form class="form" id="profile-form">
            <div class="field">
              <label class="field-label"><span>Channel title</span><span class="hint">May be limited by Google account name</span></label>
              <input type="text" name="channel_title" value="${esc(ch.channel_title)}" maxlength="255" />
            </div>
            <div class="field">
              <label class="field-label"><span>Channel description</span><span class="hint tabular-nums" id="prof-desc-count">${a.description_length} / 1000</span></label>
              <textarea name="description" id="prof-desc" rows="6" maxlength="1000" placeholder="Tell viewers what your channel covers, upload schedule, and links...">${esc(ch.description)}</textarea>
            </div>
            <div class="field">
              <label class="field-label"><span>Channel keywords</span><span class="hint">Space or comma separated</span></label>
              <input type="text" name="keywords" id="prof-kw" value="${esc(a.keywords_list.join(", "))}" placeholder="AI tools, tech news, Python tutorial, shorts" />
            </div>
            <div class="grid-2" style="margin-bottom:0;">
              <div class="field">
                <label class="field-label">Default language</label>
                <input type="text" name="default_language" value="${esc(ch.default_language)}" placeholder="en, hi, ..." />
              </div>
              <div class="field">
                <label class="field-label">Country code</label>
                <input type="text" name="country" value="${esc(ch.country)}" placeholder="IN, US, GB..." maxlength="2" />
              </div>
            </div>
            <div style="display:flex;gap:10px;flex-wrap:wrap;padding-top:4px;">
              <button type="button" class="btn btn-secondary" id="btn-profile-save">Save locally</button>
              <button type="submit" class="btn" id="btn-profile-push">Save &amp; Push to YouTube</button>
            </div>
          </form>
        </div>

        <div class="card card-pad">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:6px;">
            <h2 class="card-title">Auto-refresh banner job</h2>
            <span class="status-pill ${ch.banner_rotation_days > 0 ? "status-done" : ""}">${ch.banner_rotation_days > 0 ? `Every ${ch.banner_rotation_days}d` : "Off"}</span>
          </div>
          <p class="hint" style="margin-bottom:12px;">Background job automatically renders a fresh similar-style <strong>2560×1440 PNG</strong> banner in your Banner studio style (only the colour theme rotates) and pushes it to YouTube. Every copy is also saved in <code>Banners/</code> inside your Files folder.</p>
          <div class="form" style="gap:10px;">
            <div class="field">
              <label class="field-label">Refresh interval</label>
              <select id="banner-rot-days">
                <option value="0" ${ch.banner_rotation_days === 0 ? "selected" : ""}>Off (Manual only)</option>
                <option value="7" ${ch.banner_rotation_days === 7 ? "selected" : ""}>Every 7 days</option>
                <option value="15" ${ch.banner_rotation_days === 15 ? "selected" : ""}>Every 15 days</option>
                <option value="30" ${ch.banner_rotation_days === 30 ? "selected" : ""}>Every 30 days</option>
                <option value="60" ${ch.banner_rotation_days === 60 ? "selected" : ""}>Every 60 days</option>
                <option value="90" ${ch.banner_rotation_days === 90 ? "selected" : ""}>Every 90 days</option>
              </select>
            </div>
            <div class="field">
              <label class="field-label"><span>Banner tagline</span><span class="hint">Blank = auto from top videos</span></label>
              <input type="text" id="banner-rot-tagline" value="${esc(ch.banner_tagline || "")}" maxlength="120" placeholder="Tutorials • AI Tools • Coding Shorts" />
            </div>
            <div class="hint tabular-nums">
              Next theme: <strong>${esc(ch.banner_next_theme_label || "Midnight Neon")}</strong> · Last auto-update: ${esc(fmtRelative(ch.banner_last_updated_at))}${ch.next_banner_update_at ? ` · Next due: ${esc(new Date(ch.next_banner_update_at).toLocaleDateString())}` : ""}
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;padding-top:2px;">
              <button type="button" class="btn btn-secondary btn-sm" id="btn-save-banner-sched">Save schedule</button>
              <button type="button" class="btn btn-sm" id="btn-run-banner-now" ${ch.banner_refresh_running ? "disabled" : ""}>${ch.banner_refresh_running ? "Running..." : "Run banner job now"}</button>
            </div>
          </div>
        </div>
      </div>

      <div class="stack-col">
        <div class="card card-pad">
          <h2 class="card-title" style="margin-bottom:10px;">Content alignment analysis</h2>
          ${a.checks.map((ck, idx) => `
            <div class="row-item" style="padding:9px 0;align-items:center;">
              <div style="display:flex;gap:10px;align-items:flex-start;min-width:0;flex:1;">
                <span class="dot ${dotClass[ck.status]}" style="margin-top:6px;"></span>
                <div class="meta"><strong>${esc(ck.label)}</strong><span class="hint">${esc(ck.detail)}</span></div>
              </div>
              <button type="button" class="btn ${ck.status === "bad" || ck.status === "warn" ? "" : "btn-secondary"} btn-sm check-action-btn" data-regen-check="${idx}">
                ${ck.status === "bad" || ck.status === "warn" ? "Fix / Regenerate" : "Regenerate"}
              </button>
            </div>
          `).join("")}

          ${a.covered_keywords.length ? `
            <div class="sub-title">Matching your videos</div>
            <div class="chip-list" style="margin-top:6px;">${a.covered_keywords.map((k) => `<span class="keyword-chip good">${esc(k)}</span>`).join("")}</div>` : ""}

          ${a.missing_from_videos.length ? `
            <div class="sub-title">Missing from recent videos</div>
            <div class="chip-list" style="margin-top:6px;">${a.missing_from_videos.map((k) => `<span class="keyword-chip warn">${esc(k)}</span>`).join("")}</div>` : ""}

          ${a.suggested_keywords.length ? `
            <div class="sub-title">Suggested from top videos (click to add)</div>
            <div class="chip-list" style="margin-top:6px;">
              ${a.suggested_keywords.map((k) => `<button type="button" class="keyword-chip suggest" data-add-kw="${esc(k)}">+ ${esc(k)}</button>`).join("")}
            </div>` : ""}
        </div>

        <div class="card card-pad">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:6px;flex-wrap:wrap;">
            <h2 class="card-title">Niche focus topics</h2>
            <span class="badge">${ch.focus_topics_is_custom ? "Custom" : "Auto from YouTube"}</span>
          </div>
          <p class="hint" style="margin-bottom:10px;">Trending &amp; search uses these topics to find niche-aligned videos (auto-built from your description, keywords, and videos — add or delete anytime).</p>
          <div class="chip-list" id="focus-topics-chips" style="margin-bottom:10px;">
            ${(ch.focus_topics || []).length
              ? ch.focus_topics.map((t) => `<span class="keyword-chip good">${esc(t)}<button type="button" class="chip-remove" data-rm-topic="${esc(t)}" title="Remove topic">&times;</button></span>`).join("")
              : `<span class="hint">No topics yet. Add one below or click Reset from YouTube.</span>`}
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
            <input type="text" id="focus-topic-input" placeholder="Add topic (e.g. python, algo trading, ai)" style="flex:1;min-width:170px;" />
            <button type="button" class="btn btn-sm" id="btn-add-focus-topic">Add</button>
            <button type="button" class="btn btn-secondary btn-sm" id="btn-reset-focus-topics">Reset from YouTube</button>
          </div>
          <button type="button" class="btn btn-secondary btn-sm" data-go="trends">Open Trending &amp; search &rarr;</button>
        </div>
      </div>
    </div>
  `;

  const alertEl = document.getElementById("profile-alert");
  const showProfileError = (msg) => {
    const needsReconnect = /reconnect|permission|scope/i.test(msg);
    alertEl.innerHTML = `<div class="notice bad" style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
      <span>${esc(msg)}</span>
      ${needsReconnect ? `<button type="button" class="btn btn-sm" id="btn-reconnect-yt">Reconnect YouTube</button>` : ""}
    </div>`;
    document.getElementById("btn-reconnect-yt")?.addEventListener("click", () => {
      desktop.openExternal(`${desktop.apiBase}/channel/connect`);
      showToast("Approve edit access in browser, then return here.");
    });
  };

  const chSelect = document.getElementById("profile-channel-select");
  if (chSelect) {
    chSelect.onchange = () => { state.activeProfileChannelId = Number(chSelect.value); renderChannelProfile(root); };
  }
  const bannerImg = document.getElementById("profile-banner-img");
  if (bannerImg) {
    bannerImg.addEventListener("error", () => {
      bannerImg.remove();
      const emptyMsg = document.createElement("div");
      emptyMsg.className = "profile-banner-empty";
      emptyMsg.textContent = "Could not load banner preview — click Sync from YouTube or open the Banner studio";
      document.getElementById("profile-banner-box")?.prepend(emptyMsg);
    }, { once: true });
  }

  const doProfileSync = async (btn) => {
    if (btn) btn.disabled = true;
    try {
      await api(`/api/channel-profile/${ch.id}/sync`, { method: "POST" });
      showToast("Channel profile synced from YouTube");
      await refreshBootstrap();
      renderChannelProfile(root);
    } catch (err) {
      showProfileError(err.message);
      if (btn) btn.disabled = false;
    }
  };

  document.getElementById("btn-profile-studio").onclick = () => desktop.openExternal(ch.studio_url || "https://studio.youtube.com/");
  document.getElementById("btn-profile-sync").onclick = (e) => doProfileSync(e.currentTarget);
  document.getElementById("btn-banner-notice-sync")?.addEventListener("click", (e) => doProfileSync(e.currentTarget));
  document.getElementById("btn-open-regen-brand").onclick = () => openRegenerateBrandModal(ch, root);
  document.getElementById("btn-banner-regen").onclick = () => openBannerStudio(ch, root);
  root.querySelectorAll("[data-regen-check]").forEach((btn) => {
    btn.onclick = () => {
      const ck = a.checks[Number(btn.getAttribute("data-regen-check"))];
      if (ck) openSectionRegenModal(ch, ck, root);
    };
  });

  root.querySelectorAll("[data-rm-topic]").forEach((btn) => {
    btn.onclick = async () => {
      const target = btn.getAttribute("data-rm-topic").toLowerCase();
      const next = (ch.focus_topics || []).filter((t) => t.toLowerCase() !== target);
      await api(`/api/channel-profile/${ch.id}/focus-topics`, {
        method: "POST",
        body: JSON.stringify({ topics: next, reset_to_default: false }),
      });
      showToast(`Removed topic "${target}"`);
      renderChannelProfile(root);
    };
  });
  const addFocusTopic = async () => {
    const input = document.getElementById("focus-topic-input");
    const raw = (input?.value || "").trim();
    if (!raw) return;
    const extras = raw.split(",").map((s) => s.trim().toLowerCase()).filter(Boolean);
    const next = [...new Set([...(ch.focus_topics || []), ...extras])];
    await api(`/api/channel-profile/${ch.id}/focus-topics`, {
      method: "POST",
      body: JSON.stringify({ topics: next, reset_to_default: false }),
    });
    showToast("Focus topics updated");
    renderChannelProfile(root);
  };
  document.getElementById("btn-add-focus-topic")?.addEventListener("click", addFocusTopic);
  document.getElementById("focus-topic-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      addFocusTopic();
    }
  });
  document.getElementById("btn-reset-focus-topics")?.addEventListener("click", async () => {
    await api(`/api/channel-profile/${ch.id}/focus-topics`, {
      method: "POST",
      body: JSON.stringify({ reset_to_default: true }),
    });
    showToast("Topics reset from your YouTube description, keywords & videos");
    renderChannelProfile(root);
  });

  document.getElementById("btn-save-banner-sched").onclick = async () => {
    try {
      const days = Number(document.getElementById("banner-rot-days").value);
      const tagline = document.getElementById("banner-rot-tagline").value.trim();
      await api(`/api/channel-profile/${ch.id}/banner-schedule`, {
        method: "POST",
        body: JSON.stringify({ banner_rotation_days: days, banner_tagline: tagline }),
      });
      showToast(days > 0 ? `Banner auto-refresh scheduled every ${days} days` : "Banner auto-refresh turned off");
      renderChannelProfile(root);
    } catch (err) {
      showProfileError(err.message);
    }
  };

  document.getElementById("btn-run-banner-now").onclick = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const res = await api(`/api/channel-profile/${ch.id}/banner-refresh-now`, { method: "POST" });
      showToast(res.already_running ? "Banner job is already running" : "Banner refresh job queued — check Background jobs");
      setTimeout(() => { if (state.view === "channel-profile") renderChannelProfile(root).catch(() => {}); }, 2500);
    } catch (err) {
      showProfileError(err.message);
      btn.disabled = false;
    }
  };

  const descEl = document.getElementById("prof-desc");
  const descCount = document.getElementById("prof-desc-count");
  descEl.oninput = () => { descCount.textContent = `${descEl.value.length} / 1000`; };

  const kwEl = document.getElementById("prof-kw");
  root.querySelectorAll("[data-add-kw]").forEach((btn) => {
    btn.onclick = () => {
      const term = btn.getAttribute("data-add-kw");
      const current = kwEl.value.split(",").map((s) => s.trim()).filter(Boolean);
      if (!current.some((s) => s.toLowerCase() === term.toLowerCase())) {
        current.push(term);
        kwEl.value = current.join(", ");
      }
      btn.remove();
      showToast(`Added "${term}" to keywords`);
    };
  });

  const getPayload = () => {
    const base = Object.fromEntries(new FormData(document.getElementById("profile-form")).entries());
    const rotEl = document.getElementById("banner-rot-days");
    const tagEl = document.getElementById("banner-rot-tagline");
    if (rotEl) base.banner_rotation_days = Number(rotEl.value);
    if (tagEl) base.banner_tagline = tagEl.value.trim();
    const pendingTopic = (document.getElementById("focus-topic-input")?.value || "").trim();
    if (pendingTopic) {
      const extras = pendingTopic.split(",").map((s) => s.trim().toLowerCase()).filter(Boolean);
      base.focus_topics = [...new Set([...(ch.focus_topics || []), ...extras])];
    }
    return base;
  };
  const doSaveAndPushAll = async () => {
    const topBtn = document.getElementById("btn-profile-push-all");
    const formBtn = document.getElementById("btn-profile-push");
    if (topBtn) topBtn.disabled = true;
    if (formBtn) formBtn.disabled = true;
    alertEl.innerHTML = "";
    try {
      await api(`/api/channel-profile/${ch.id}/push`, { method: "POST", body: JSON.stringify(getPayload()) });
      showToast("Everything saved locally & pushed live to YouTube!");
      await refreshBootstrap();
      renderChannelProfile(root);
    } catch (err) {
      showProfileError(err.message);
      if (topBtn) topBtn.disabled = false;
      if (formBtn) formBtn.disabled = false;
    }
  };
  document.getElementById("btn-profile-push-all").onclick = doSaveAndPushAll;
  document.getElementById("btn-profile-save").onclick = async () => {
    try {
      await api(`/api/channel-profile/${ch.id}/save`, { method: "POST", body: JSON.stringify(getPayload()) });
      showToast("Saved all changes locally (not pushed to YouTube yet)");
      renderChannelProfile(root);
    } catch (err) {
      showProfileError(err.message);
    }
  };
  document.getElementById("profile-form").onsubmit = async (e) => {
    e.preventDefault();
    await doSaveAndPushAll();
  };

  document.getElementById("btn-profile-ai").onclick = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const res = await api(`/api/channel-profile/${ch.id}/suggest`, { method: "POST" });
      if (res.suggestion?.description) {
        descEl.value = res.suggestion.description;
        descCount.textContent = `${descEl.value.length} / 1000`;
      }
      if (res.suggestion?.keywords) kwEl.value = res.suggestion.keywords;
      showToast("AI suggestions filled in — review before pushing!");
    } catch (err) {
      showProfileError(err.message);
    } finally {
      btn.disabled = false;
    }
  };

  const bannerInput = document.getElementById("profile-banner-file");
  document.getElementById("btn-upload-banner").onclick = () => bannerInput.click();
  bannerInput.onchange = async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    try {
      await api(`/api/channel-profile/${ch.id}/banner`, { method: "POST", body: form });
      showToast("Banner uploaded & updated on YouTube!");
      renderChannelProfile(root);
    } catch (err) {
      showProfileError(err.message);
    }
  };
}

function openSectionRegenModal(ch, check, profileRoot) {
  document.getElementById("section-regen-modal")?.remove();
  const section = check.section || "description";
  const isBanner = section === "banner";
  const isKeywords = section === "keywords" || section === "alignment";
  const isSectionsPlan = section === "sections";
  const isDescField = section === "description" || section === "cta" || section === "schedule";

  let lastGenerated = "";

  const currentSeed = isDescField
    ? (ch.description || "")
    : isKeywords
      ? (ch.analysis?.keywords_list || []).join(", ")
      : isBanner
        ? (ch.banner_tagline || "")
        : (ch.sections || []).map((s, i) => `${s.position + 1}. ${s.title || s.type || "Section"}`).join("\n");

  const feedbackPlaceholder = isBanner
    ? "Feedback e.g. 'dark neon theme', 'focus on Python & AI Shorts', 'shorter tagline'"
    : isKeywords
      ? "Feedback e.g. 'add Hinglish coding keywords', 'focus more on FastAPI & Shorts'"
      : isSectionsPlan
        ? "Feedback e.g. 'put Shorts first', 'add AI tutorial playlist shelf'"
        : "Feedback e.g. 'make it shorter', 'write in Hinglish', 'add Instagram CTA', 'weekly Sunday uploads'";

  const backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";
  backdrop.id = "section-regen-modal";

  backdrop.innerHTML = `
    <div class="modal-card" role="dialog" aria-modal="true" aria-labelledby="sec-modal-title">
      <div class="modal-header">
        <div>
          <h2 id="sec-modal-title">✨ Regenerate: ${esc(check.label)}</h2>
          <div class="hint">${esc(check.detail)}</div>
        </div>
        <button type="button" class="modal-close" id="sec-close" aria-label="Close">&times;</button>
      </div>
      <div class="modal-body">
        <div class="field">
          <label class="field-label">Current ${esc(check.label.toLowerCase())}</label>
          <div class="current-preview-box">${esc(currentSeed || "(empty right now)")}</div>
        </div>

        <div class="field">
          <label class="field-label">Feedback for regeneration (optional)</label>
          <div class="feedback-row">
            <input type="text" id="sec-feedback" placeholder="${esc(feedbackPlaceholder)}" />
            <button type="button" class="btn btn-sm" id="sec-regen-btn">↻ Regenerate with feedback</button>
          </div>
          <span class="hint" id="sec-source-note">Generating suggestion from your YouTube channel data...</span>
        </div>

        ${isBanner ? `
          <div class="field">
            <label class="field-label" for="sec-value">Generated banner tagline</label>
            <input type="text" id="sec-value" value="${esc(currentSeed)}" maxlength="64" placeholder="Tutorials • AI Tools • Shorts" />
          </div>
          <div class="field" id="sec-banner">
            <label class="field-label">Banner theme</label>
            <div class="theme-swatches"></div>
            ${bannerStageHtml()}
          </div>
        ` : isKeywords ? `
          <div class="field">
            <label class="field-label">Generated Keywords (edit before updating)</label>
            <input type="text" id="sec-value" value="" placeholder="Loading..." />
          </div>
          <div class="chip-list" id="sec-kw-preview"></div>
        ` : `
          <div class="field">
            <label class="field-label"><span>${isSectionsPlan ? "Recommended Homepage Sections" : "Generated Suggestion (edit before updating)"}</span>${isDescField ? `<span class="hint tabular-nums" id="sec-char-count">0 / 1000</span>` : ""}</label>
            <textarea id="sec-value" rows="${isSectionsPlan ? 7 : 6}" ${isDescField ? 'maxlength="1000"' : ""} placeholder="Generating..."></textarea>
          </div>
        `}

        <div id="sec-alert"></div>
      </div>
      <div class="modal-footer">
        ${isBanner ? `
          <button type="button" class="btn btn-secondary btn-sm" id="sec-open-studio-banner">${icon("image", 14)}More options in Banner studio</button>
          <button type="button" class="btn btn-secondary btn-sm" id="sec-save-local">Save tagline &amp; theme</button>
          <button type="button" class="btn btn-sm" id="sec-push-yt">Publish banner</button>
        ` : isSectionsPlan ? `
          <button type="button" class="btn btn-secondary btn-sm" id="sec-copy-plan">Copy Plan</button>
          <button type="button" class="btn btn-sm" id="sec-open-studio">Open YouTube Studio</button>
        ` : `
          <button type="button" class="btn btn-secondary btn-sm" id="sec-save-local">Save Locally</button>
          <button type="button" class="btn btn-sm" id="sec-push-yt">Update &amp; Push to YouTube</button>
        `}
      </div>
    </div>
  `;

  document.body.appendChild(backdrop);

  const valueEl = document.getElementById("sec-value");
  const feedbackEl = document.getElementById("sec-feedback");
  const noteEl = document.getElementById("sec-source-note");
  const alertEl = document.getElementById("sec-alert");
  const banner = { theme: "", title: ch.channel_title || "", tagline: currentSeed };
  const refreshBanner = isBanner ? mountBannerPreview(ch, document.getElementById("sec-banner"), banner) : null;
  const close = () => { refreshBanner?.dispose(); backdrop.remove(); };
  document.getElementById("sec-close").onclick = close;
  backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });

  const renderKwPreview = () => {
    const preview = document.getElementById("sec-kw-preview");
    if (!preview) return;
    const terms = valueEl.value.split(",").map((s) => s.trim()).filter(Boolean);
    preview.innerHTML = terms.map((t) => `<span class="keyword-chip good">${esc(t)}</span>`).join("");
  };

  const updateMetaUI = () => {
    if (isDescField) {
      const cnt = document.getElementById("sec-char-count");
      if (cnt) cnt.textContent = `${valueEl.value.length} / 1000`;
    } else if (isKeywords) {
      renderKwPreview();
    } else if (isBanner) {
      banner.tagline = valueEl.value.trim();
      refreshBanner();
    }
  };

  valueEl.oninput = updateMetaUI;

  const showSecError = (msg) => {
    const needsReconnect = /reconnect|permission|scope/i.test(msg);
    alertEl.innerHTML = `<div class="notice bad" style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin:0;">
      <span>${esc(msg)}</span>
      ${needsReconnect ? `<button type="button" class="btn btn-sm" id="sec-reconnect-yt">Reconnect YouTube</button>` : ""}
    </div>`;
    document.getElementById("sec-reconnect-yt")?.addEventListener("click", () => {
      desktop.openExternal(`${desktop.apiBase}/channel/connect`);
      showToast("Approve edit access in browser, then return here.");
    });
  };

  const runRegen = async () => {
    const btn = document.getElementById("sec-regen-btn");
    btn.disabled = true;
    alertEl.innerHTML = "";
    const fbText = feedbackEl.value.trim();
    try {
      const res = await api(`/api/channel-profile/${ch.id}/regenerate-section`, {
        method: "POST",
        body: JSON.stringify({
          section,
          current_value: lastGenerated || currentSeed,
          feedback: fbText,
        }),
      });
      const r = res.result;
      lastGenerated = r.generated_value || "";
      valueEl.value = lastGenerated;
      if (isBanner && r.recommended_theme) banner.theme = r.recommended_theme;
      const modeLabel = r.source === "ai" ? "AI generated" : "Smart draft";
      noteEl.textContent = `${modeLabel}${fbText ? ` · Feedback applied: "${fbText}"` : ""} — ${r.note || ""}`;
      updateMetaUI();
    } catch (err) {
      showSecError(err.message);
      noteEl.textContent = "Could not regenerate right now.";
    } finally {
      btn.disabled = false;
    }
  };

  document.getElementById("sec-regen-btn").onclick = runRegen;
  feedbackEl.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      runRegen();
    }
  });

  if (isBanner) {
    const design = () => ({ style: banner.theme ? { theme: banner.theme } : {}, title: banner.title, tagline: valueEl.value.trim() });
    document.getElementById("sec-open-studio-banner").onclick = () => {
      const { style, tagline } = design();
      close();
      openBannerStudio(ch, profileRoot, { style, tagline });
    };
    document.getElementById("sec-save-local").onclick = async () => {
      try {
        const { style, tagline } = design();
        await api(`/api/channel-profile/${ch.id}/banner-style`, { method: "PUT", body: JSON.stringify({ style, tagline }) });
        close();
        showToast("Banner tagline and theme saved");
        renderChannelProfile(profileRoot);
      } catch (err) {
        showSecError(err.message);
      }
    };
    document.getElementById("sec-push-yt").onclick = async (e) => {
      if (!confirm("Upload this banner to your YouTube channel now?")) return;
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        await api(`/api/channel-profile/${ch.id}/banner-publish`, { method: "POST", body: JSON.stringify(design()) });
        close();
        showToast("Banner published to YouTube");
        renderChannelProfile(profileRoot);
      } catch (err) {
        showSecError(err.message);
        btn.disabled = false;
      }
    };
  } else if (isSectionsPlan) {
    document.getElementById("sec-copy-plan").onclick = async () => {
      await navigator.clipboard.writeText(valueEl.value).catch(() => {});
      showToast("Section plan copied!");
    };
    document.getElementById("sec-open-studio").onclick = () => {
      desktop.openExternal(`${ch.studio_url || "https://studio.youtube.com/"}/editing/sections`);
    };
  } else {
    const buildPayload = () => (isKeywords ? { keywords: valueEl.value } : { description: valueEl.value });
    document.getElementById("sec-save-local").onclick = async () => {
      try {
        await api(`/api/channel-profile/${ch.id}/save`, {
          method: "POST",
          body: JSON.stringify(buildPayload()),
        });
        close();
        showToast(`${check.label} updated locally`);
        renderChannelProfile(profileRoot);
      } catch (err) {
        showSecError(err.message);
      }
    };
    document.getElementById("sec-push-yt").onclick = async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        await api(`/api/channel-profile/${ch.id}/push`, {
          method: "POST",
          body: JSON.stringify(buildPayload()),
        });
        close();
        showToast(`${check.label} updated & pushed to YouTube!`);
        await refreshBootstrap();
        renderChannelProfile(profileRoot);
      } catch (err) {
        showSecError(err.message);
        btn.disabled = false;
      }
    };
  }

  // Immediately generate the first suggestion when the popup opens.
  runRegen();
}

// ---------- Banner studio (server-rendered: the preview is exactly what Publish uploads) ----------
function bannerStageHtml() {
  return `<div class="banner-stage loading">
      <img alt="Banner preview" />
      <div class="banner-safe" hidden><span>Visible on every device</span></div>
      <span class="banner-spinner">${icon("loader", 22)}</span>
    </div>
    <label class="check-row"><input type="checkbox" data-safe-toggle /> Show safe zone</label>`;
}

function themeSwatchesHtml(themes, active) {
  return Object.entries(themes).map(([k, t]) => `
    <button type="button" class="theme-swatch ${k === active ? "active" : ""}" data-pick="theme" data-value="${esc(k)}" aria-pressed="${k === active}">
      <span class="swatch-chip">${t.colors.map((c) => `<span style="background:${esc(c)}"></span>`).join("")}</span>${esc(t.label)}
    </button>`).join("");
}

// Marks the chosen option in every [data-pick] group from the current style values.
function markPicks(root, style) {
  root.querySelectorAll("[data-pick]").forEach((b) => {
    const on = String(style[b.dataset.pick] ?? "") === b.dataset.value;
    b.classList.toggle("active", on);
    b.setAttribute("aria-pressed", String(on));
  });
}

// Debounced preview into the .banner-stage inside `box`; the newest request wins and old images are freed.
function bannerPreview(ch, box) {
  const stage = box.querySelector(".banner-stage");
  const img = stage.querySelector("img");
  let timer;
  let seq = 0;
  let url = null;
  box.querySelector("[data-safe-toggle]").onchange = (e) => { stage.querySelector(".banner-safe").hidden = !e.target.checked; };
  const update = (design) => {
    clearTimeout(timer);
    stage.classList.add("loading");
    timer = setTimeout(async () => {
      const mine = ++seq;
      try {
        const blob = await apiBlob(`/api/channel-profile/${ch.id}/banner-preview`, design);
        if (mine !== seq) return;
        const old = url;
        url = URL.createObjectURL(blob);
        img.src = url;
        if (old) URL.revokeObjectURL(old);
      } catch (err) {
        if (mine === seq) showToast(err.message, true);
      } finally {
        if (mine === seq) stage.classList.remove("loading");
      }
    }, 400);
  };
  update.dispose = () => {
    clearTimeout(timer);
    seq += 1;
    if (url) URL.revokeObjectURL(url);
  };
  return update;
}

// Theme chips + live preview for the brand modals. `banner` = {theme, title, tagline}, owned by the caller;
// fonts, logo and background stay as saved in the Banner studio. Returns refresh() (with .dispose()).
function mountBannerPreview(ch, box, banner) {
  const preview = bannerPreview(ch, box);
  let themes = null;
  const refresh = () => {
    if (!themes) return; // the first preview is drawn once the themes have loaded
    markPicks(box, { theme: banner.theme });
    preview({ style: { theme: banner.theme }, title: banner.title, tagline: banner.tagline });
  };
  refresh.dispose = preview.dispose;
  api(`/api/channel-profile/${ch.id}/banner-studio`).then((o) => {
    themes = o.themes;
    if (!themes[banner.theme]) banner.theme = o.style.theme;
    box.querySelector(".theme-swatches").innerHTML = themeSwatchesHtml(themes, banner.theme);
    box.querySelectorAll("[data-pick]").forEach((b) => { b.onclick = () => { banner.theme = b.dataset.value; refresh(); }; });
    refresh();
  }).catch((err) => showToast(err.message, true));
  return refresh;
}

const INDIC_RE = /[ऀ-ॿ઀-૿]/;

async function openBannerStudio(ch, profileRoot, preset = {}) {
  let o;
  try {
    o = await api(`/api/channel-profile/${ch.id}/banner-studio`);
  } catch (err) {
    showToast(err.message, true);
    return;
  }
  document.getElementById("banner-studio-modal")?.remove();
  const style = { ...o.style, ...(preset.style || {}) };
  let bgMode = style.background.startsWith("asset:") ? "pick" : style.background;
  const thumbs = (list, pick, value) => list.map((a) => `
    <button type="button" class="picker-item" data-pick="${pick}" data-value="${esc(value(a))}" title="${esc(a.title)}">
      ${mediaPreviewHtml(a, "picker-thumb")}<span>${esc(a.title)}</span>
    </button>`).join("");
  const fontList = (key, label) => `
    <div class="field">
      <label class="field-label">${label}</label>
      <div class="font-list" role="group" aria-label="${label}">${o.fonts.map((f) => `
        <button type="button" class="font-option" data-pick="${key}" data-value="${esc(f.id)}">
          <span class="font-option-name" data-font-key="${esc(f.id)}" data-font-path="${esc(f.file_path)}">${esc(f.label)}</span>
          <span class="hint">${esc(f.source)}</span>
        </button>`).join("")}</div>
    </div>`;

  const backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";
  backdrop.id = "banner-studio-modal";
  backdrop.innerHTML = `
    <div class="modal-card modal-wide" role="dialog" aria-modal="true" aria-labelledby="bs-heading">
      <div class="modal-header">
        <div>
          <h2 id="bs-heading">Banner studio</h2>
          <div class="hint">The preview is exactly what is uploaded to YouTube.</div>
        </div>
        <button type="button" class="modal-close" id="bs-close" aria-label="Close">&times;</button>
      </div>
      <div class="modal-body banner-studio">
        <div class="bs-preview" id="bs-preview">
          ${bannerStageHtml()}
          <div class="notice" id="bs-indic" hidden>Hindi/Gujarati letters may look broken. Install: <code>brew install fribidi</code>, then restart the app.</div>
        </div>
        <div class="bs-controls">
          <div class="field">
            <label class="field-label" for="bs-title">Title</label>
            <input type="text" id="bs-title" maxlength="42" value="${esc(preset.title ?? o.title)}" />
          </div>
          <div class="field">
            <label class="field-label" for="bs-tagline">Tagline</label>
            <input type="text" id="bs-tagline" maxlength="64" value="${esc(preset.tagline ?? o.tagline)}" placeholder="Tutorials • AI Tools • Shorts" />
          </div>
          <div class="field">
            <label class="field-label">Theme</label>
            <div class="theme-swatches">${themeSwatchesHtml(o.themes, style.theme)}</div>
          </div>
          <div class="field">
            <label class="field-label">Background</label>
            <label class="check-row"><input type="radio" name="bs-bg" value="gradient" ${bgMode === "gradient" ? "checked" : ""} /> Brand gradient</label>
            <label class="check-row"><input type="radio" name="bs-bg" value="auto" ${bgMode === "auto" ? "checked" : ""} /> Auto — rotate my library images (tag them 'banner')</label>
            <label class="check-row"><input type="radio" name="bs-bg" value="pick" ${bgMode === "pick" ? "checked" : ""} /> Pick an image</label>
            <div id="bs-bg-grid" ${bgMode === "pick" ? "" : "hidden"}>
              ${o.backgrounds.length
                ? `<div class="picker-grid">${thumbs(o.backgrounds, "background", (a) => `asset:${a.id}`)}</div>`
                : `<p class="hint">No images in your Asset library yet.</p>`}
            </div>
          </div>
          <div class="field">
            <label class="field-label">Logo</label>
            <div class="picker-grid">
              <button type="button" class="picker-item" data-pick="logo_asset_id" data-value=""><div class="picker-thumb media-tile">${icon("x", 22)}</div><span>None</span></button>
              ${thumbs(o.logos, "logo_asset_id", (a) => a.id)}
            </div>
          </div>
          ${fontList("title_font", "Title font")}
          ${fontList("tagline_font", "Tagline font")}
        </div>
      </div>
      <div class="modal-footer">
        <button type="button" class="link-btn" id="bs-assets" style="margin-right:auto;">${icon("layers", 14)}Add fonts, logos and backgrounds in the Asset library</button>
        <button type="button" class="btn btn-secondary btn-sm" id="bs-save">Save as my style</button>
        <button type="button" class="btn btn-sm" id="bs-publish">${icon("upload", 14)}Publish to YouTube</button>
      </div>
    </div>`;
  document.body.appendChild(backdrop);

  const titleEl = backdrop.querySelector("#bs-title");
  const taglineEl = backdrop.querySelector("#bs-tagline");
  const preview = bannerPreview(ch, backdrop.querySelector("#bs-preview"));
  const design = () => ({ style, title: titleEl.value.trim(), tagline: taglineEl.value.trim() });
  const changed = () => {
    markPicks(backdrop, style);
    backdrop.querySelector("#bs-indic").hidden = o.indic_text_ok || !INDIC_RE.test(titleEl.value + taglineEl.value);
    preview(design());
  };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const close = () => {
    preview.dispose();
    document.removeEventListener("keydown", onKey);
    backdrop.remove();
  };
  document.addEventListener("keydown", onKey);
  backdrop.querySelector("#bs-close").onclick = close;
  backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });
  titleEl.oninput = changed;
  taglineEl.oninput = changed;
  backdrop.querySelectorAll("[data-pick]").forEach((b) => {
    b.onclick = () => {
      const { pick, value } = b.dataset;
      style[pick] = pick === "logo_asset_id" ? (value ? Number(value) : null) : value;
      changed();
    };
  });
  backdrop.querySelectorAll('input[name="bs-bg"]').forEach((r) => {
    r.onchange = () => {
      bgMode = r.value;
      backdrop.querySelector("#bs-bg-grid").hidden = bgMode !== "pick";
      if (bgMode !== "pick") style.background = bgMode;
      else if (!style.background.startsWith("asset:") && o.backgrounds.length) style.background = `asset:${o.backgrounds[0].id}`;
      changed();
    };
  });
  backdrop.querySelector("#bs-assets").onclick = () => { close(); navigate("assets"); };
  backdrop.querySelector("#bs-save").onclick = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const { tagline } = design();
      await api(`/api/channel-profile/${ch.id}/banner-style`, { method: "PUT", body: JSON.stringify({ style, tagline }) });
      showToast("Saved. Scheduled banner refreshes use this style too.");
      renderChannelProfile(profileRoot).catch(() => {});
    } catch (err) { showToast(err.message, true); }
    btn.disabled = false;
  };
  backdrop.querySelector("#bs-publish").onclick = async (e) => {
    if (!confirm("Upload this banner to your YouTube channel now?")) return;
    const btn = e.currentTarget;
    const label = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `${icon("loader", 14)}Publishing…`;
    try {
      await api(`/api/channel-profile/${ch.id}/banner-publish`, { method: "POST", body: JSON.stringify(design()) });
      showToast("Banner published to YouTube");
      close();
      renderChannelProfile(profileRoot).catch(() => {});
    } catch (err) {
      showToast(err.message, true);
      btn.disabled = false;
      btn.innerHTML = label;
    }
  };
  applyFonts(backdrop);
  changed();
}

function openRegenerateBrandModal(ch, profileRoot) {
  document.getElementById("brand-regen-modal")?.remove();
  const backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";
  backdrop.id = "brand-regen-modal";

  const suggestedNiche = (ch.analysis?.suggested_keywords || []).slice(0, 3).join(", ")
    || (ch.analysis?.keywords_list || []).slice(0, 3).join(", ")
    || "Tech tutorials, AI tools, Coding shorts";

  const currentBrand = {
    title: ch.channel_title || "Creator Studio",
    tagline: suggestedNiche.split(",").map((s) => s.trim()).filter(Boolean).slice(0, 3).join(" • "),
    description: ch.description || "",
    keywords: (ch.analysis?.keywords_list || []).join(", "),
  };

  backdrop.innerHTML = `
    <div class="modal-card" role="dialog" aria-modal="true" aria-labelledby="regen-modal-title">
      <div class="modal-header">
        <h2 id="regen-modal-title">✨ Regenerate Channel Brand</h2>
        <button type="button" class="modal-close" id="regen-close" aria-label="Close">&times;</button>
      </div>
      <div class="modal-body">
        <div class="yt-summary-strip">
          ${ch.thumbnail_url && /^https?:\/\//i.test(ch.thumbnail_url)
            ? `<img class="channel-head-avatar" src="${esc(ch.thumbnail_url)}" alt="" referrerpolicy="no-referrer" />`
            : `<span class="channel-head-fallback">${esc(channelInitial(ch.channel_title))}</span>`}
          <div style="flex:1;min-width:200px;">
            <strong>${esc(ch.channel_title)}</strong> ${ch.handle ? `<span class="hint">${esc(ch.handle)}</span>` : ""}
            <div class="hint tabular-nums">${fmtNum(ch.subscriber_count)} subscribers · ${fmtNum(ch.channel_video_count)} videos · ${fmtNum(ch.channel_view_count)} views</div>
            <div class="hint" style="margin-top:2px;max-width:580px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(ch.description || "No description synced yet")}</div>
          </div>
          <span class="badge">${ch.analysis?.score ?? 0}/100 SEO</span>
        </div>

        <div class="grid-2" style="margin-bottom:0;">
          <div class="field">
            <label class="field-label">Niche / Topics</label>
            <input type="text" id="rb-niche" value="${esc(suggestedNiche)}" placeholder="e.g. Coding, AI Tools, Developer Shorts" />
          </div>
          <div class="field">
            <label class="field-label">Target Audience</label>
            <input type="text" id="rb-audience" value="developers, students & tech creators" placeholder="Who watches your videos?" />
          </div>
        </div>

        <div class="field">
          <label class="field-label">Banner tagline (shown on your new banner)</label>
          <input type="text" id="rb-tagline" value="${esc(currentBrand.tagline)}" placeholder="e.g. Tutorials • AI Tools • Coding Shorts" maxlength="64" />
        </div>

        <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;">
          <button type="button" class="btn btn-sm" id="rb-generate">✨ Generate Description, Keywords &amp; Banner</button>
          <span class="hint" id="rb-source-badge"></span>
        </div>

        <div class="field" id="rb-banner">
          <label class="field-label">Banner theme style</label>
          <div class="theme-swatches"></div>
          ${bannerStageHtml()}
          <div class="hint">Preview of your 2560×1440 banner. Fonts, logo and background come from your <button type="button" class="link-btn" id="rb-open-studio">Banner studio</button> style.</div>
        </div>

        <div class="field">
          <label class="field-label"><span>Generated Description</span><span class="hint tabular-nums" id="rb-desc-count">${currentBrand.description.length} / 1000</span></label>
          <textarea id="rb-desc" rows="5" maxlength="1000">${esc(currentBrand.description)}</textarea>
        </div>

        <div class="field">
          <label class="field-label">Generated Keywords</label>
          <input type="text" id="rb-kw" value="${esc(currentBrand.keywords)}" placeholder="Comma separated keywords" />
        </div>

        <div id="rb-alert"></div>
      </div>
      <div class="modal-footer">
        <button type="button" class="btn btn-secondary btn-sm" id="rb-apply-local">Apply to Editor</button>
        <button type="button" class="btn btn-sm" id="rb-push-all">Apply &amp; Push ALL to YouTube</button>
      </div>
    </div>
  `;

  document.body.appendChild(backdrop);

  const taglineInput = document.getElementById("rb-tagline");
  const descInput = document.getElementById("rb-desc");
  const descCount = document.getElementById("rb-desc-count");
  const kwInput = document.getElementById("rb-kw");
  const alertBox = document.getElementById("rb-alert");
  const sourceBadge = document.getElementById("rb-source-badge");

  const banner = { theme: "", title: currentBrand.title, tagline: currentBrand.tagline };
  const refreshBanner = mountBannerPreview(ch, document.getElementById("rb-banner"), banner);
  const bannerDesign = () => ({ style: banner.theme ? { theme: banner.theme } : {}, title: banner.title, tagline: taglineInput.value.trim() });

  const close = () => { refreshBanner.dispose(); backdrop.remove(); };
  document.getElementById("regen-close").onclick = close;
  backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });
  document.getElementById("rb-open-studio").onclick = () => {
    const { style, title, tagline } = bannerDesign();
    close();
    openBannerStudio(ch, profileRoot, { style, title, tagline });
  };

  descInput.oninput = () => { descCount.textContent = `${descInput.value.length} / 1000`; };
  taglineInput.oninput = () => { banner.tagline = taglineInput.value.trim(); refreshBanner(); };

  const showModalErr = (msg) => {
    const needsReconnect = /reconnect|permission|scope/i.test(msg);
    alertBox.innerHTML = `<div class="notice bad" style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin:0;">
      <span>${esc(msg)}</span>
      ${needsReconnect ? `<button type="button" class="btn btn-sm" id="rb-reconnect">Reconnect YouTube</button>` : ""}
    </div>`;
    document.getElementById("rb-reconnect")?.addEventListener("click", () => {
      desktop.openExternal(`${desktop.apiBase}/channel/connect`);
      showToast("Approve edit access in browser, then return here.");
    });
  };

  document.getElementById("rb-generate").onclick = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    alertBox.innerHTML = "";
    try {
      const res = await api(`/api/channel-profile/${ch.id}/regenerate`, {
        method: "POST",
        body: JSON.stringify({
          niche: document.getElementById("rb-niche").value.trim(),
          audience: document.getElementById("rb-audience").value.trim(),
          tagline: taglineInput.value.trim(),
          style: banner.theme || "tech_blue",
        }),
      });
      const b = res.brand;
      if (b.tagline) taglineInput.value = b.tagline;
      descInput.value = b.description || "";
      descCount.textContent = `${descInput.value.length} / 1000`;
      kwInput.value = b.keywords || "";
      sourceBadge.textContent = b.source === "ai" ? "Generated with AI" : "Generated from your channel data";
      banner.title = b.title || banner.title;
      banner.tagline = taglineInput.value.trim();
      refreshBanner();
      showToast("Brand kit & banner regenerated!");
    } catch (err) {
      showModalErr(err.message);
    } finally {
      btn.disabled = false;
    }
  };

  document.getElementById("rb-apply-local").onclick = async () => {
    try {
      await api(`/api/channel-profile/${ch.id}/save`, {
        method: "POST",
        body: JSON.stringify({
          description: descInput.value,
          keywords: kwInput.value,
        }),
      });
      close();
      showToast("Applied generated description & keywords locally");
      renderChannelProfile(profileRoot);
    } catch (err) {
      showModalErr(err.message);
    }
  };

  document.getElementById("rb-push-all").onclick = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    alertBox.innerHTML = "";
    try {
      await api(`/api/channel-profile/${ch.id}/banner-publish`, { method: "POST", body: JSON.stringify(bannerDesign()) });
      await api(`/api/channel-profile/${ch.id}/push`, {
        method: "POST",
        body: JSON.stringify({
          description: descInput.value,
          keywords: kwInput.value,
        }),
      });
      close();
      showToast("New banner, description & keywords pushed live to YouTube!");
      await refreshBootstrap();
      renderChannelProfile(profileRoot);
    } catch (err) {
      showModalErr(err.message);
      btn.disabled = false;
    }
  };
}

// "Start from a sample": three ready scripts; picking one saves it as a draft and opens it.
async function renderSamplesCard(el) {
  if (!el) return;
  let samples;
  try {
    ({ samples } = await api("/api/scripts/samples"));
  } catch (err) {
    el.innerHTML = `<p class="hint">${esc(err.message)}</p>`;
    return;
  }
  el.innerHTML = `
    <h2 class="card-title" style="margin-bottom:4px;display:flex;align-items:center;gap:8px;">${icon("sparkles")}Start from a sample</h2>
    <p class="hint" style="margin-bottom:12px;">A ready script you can edit. Good for a first test of voices and visuals.</p>
    <div class="sample-grid">
      ${samples.map((s) => `
        <div class="sample-card">
          <strong>${esc(s.title)}</strong>
          <div><span class="badge badge-blue">${esc(s.language)}</span></div>
          <p class="sample-text">${esc(String(s.text || "").split("\n").slice(0, 2).join("\n"))}</p>
          <button type="button" class="btn btn-secondary btn-sm" data-use-sample="${esc(s.key)}">${icon("plus", 14)}Use this</button>
        </div>`).join("")}
    </div>`;
  el.querySelectorAll("[data-use-sample]").forEach((b) => {
    b.onclick = async () => {
      b.disabled = true;
      try {
        const { script } = await api(`/api/scripts/samples/${encodeURIComponent(b.dataset.useSample)}`, { method: "POST" });
        navigate("script-detail", { scriptId: script.id });
      } catch (err) { showToast(err.message, true); b.disabled = false; }
    };
  });
}

function checkRowHtml(label, ok, fixAttr) {
  return `<div class="row-item" style="padding:7px 0;"><span>${ok ? "&#10003;" : "&#9675;"} ${esc(label)}</span>${ok ? `<span class="badge badge-green">Done</span>` : `<button type="button" class="btn btn-secondary btn-sm" ${fixAttr}>Fix</button>`}</div>`;
}

// ---------- Script page: Voice & language ----------
const LANG_BADGE = { en: "badge-blue", hi: "badge-amber", gu: "badge-green" };
let voicePlanSeq = 0;

async function renderVoicePlan(el, text) {
  if (!el) return;
  if (!String(text || "").trim()) {
    el.innerHTML = `<p class="hint">Write the script to see which voice reads each line.</p>`;
    return;
  }
  const seq = ++voicePlanSeq;
  let p;
  try {
    p = await api("/api/voices/plan", { method: "POST", body: JSON.stringify({ text }) });
  } catch (err) {
    if (seq === voicePlanSeq && el.isConnected) el.innerHTML = `<p class="hint">${esc(err.message)}</p>`;
    return;
  }
  if (seq !== voicePlanSeq || !el.isConnected) return; // a newer request (user kept typing) wins
  el.innerHTML = `
    <div class="row-item" style="padding:6px 0;"><span class="hint">Main language</span><strong>${esc(p.main_lang_label)}</strong></div>
    <div class="row-item" style="padding:6px 0;"><span class="hint">Mode</span><strong>${p.mode === "per_line" ? "Each line in its own language's voice" : "One voice for the whole video"}</strong></div>
    <div class="voice-lines">${(p.lines || []).map((l) => `
      <div class="voice-line">
        <span class="badge ${LANG_BADGE[l.lang] || ""}" title="${esc(l.lang_label)}">${esc(String(l.lang).toUpperCase())}</span>
        <span class="voice-line-text" title="${esc(l.text)}">${esc(l.text)}</span>
        <span class="hint voice-line-voice" title="${esc(l.voice_label)}">${esc(l.voice_label)}</span>
      </div>`).join("")}</div>`;
}

// ---------- Script page: Scenes & assets ----------
const NEED_OPTIONS = [["none", "Animated text"], ["broll", "B-roll video"], ["image", "Image / screenshot"], ["face", "Face clip"]];
const NEED_NOUN = { broll: ["B-roll video", "B-roll videos"], image: ["image", "images"], face: ["face clip", "face clips"] };

function sceneRowHtml(s, isFacecam) {
  const a = s.asset;
  const slot = a
    ? `<div class="scene-file">
        ${mediaPreviewHtml(a, "scene-thumb")}
        <div class="scene-file-meta">
          <strong title="${esc(a.title)}">${esc(a.title)}</strong>
          ${a.rights_confirmed ? "" : `<span class="badge badge-amber">Rights not confirmed</span>`}
          <button type="button" class="btn btn-ghost-danger btn-sm" data-scene-detach="${s.index}">${icon("x", 14)}Detach</button>
        </div>
      </div>`
    : s.need !== "none"
      ? `<div class="idea-actions" style="justify-content:flex-start;">
          <button type="button" class="btn btn-secondary btn-sm" data-scene-pick="${s.index}">${icon("layers", 14)}Pick from library</button>
          <button type="button" class="btn btn-secondary btn-sm" data-scene-upload="${s.index}">${icon("upload", 14)}Upload</button>
          <input type="file" hidden data-scene-file="${s.index}" accept="${s.need === "image" ? "image/*" : "video/*"}" />
        </div>`
      : `<span class="hint">No file needed</span>`;
  return `
    <div class="scene-row">
      <span class="scene-num tabular-nums">${s.index + 1}</span>
      <div class="scene-main">
        <div class="scene-text">${esc(s.text)}</div>
        <div class="scene-controls">
          <select data-scene-need="${s.index}" aria-label="What line ${s.index + 1} shows">
            ${NEED_OPTIONS.filter(([k]) => !(isFacecam && k === "face")).map(([k, l]) => `<option value="${k}" ${s.need === k ? "selected" : ""}>${esc(l)}</option>`).join("")}
          </select>
          <input type="text" data-scene-hint="${s.index}" value="${esc(s.hint || "")}" placeholder="What to show, e.g. Nifty chart on a laptop" aria-label="Hint for line ${s.index + 1}" />
        </div>
      </div>
      <div class="scene-slot">${slot}</div>
      <div class="scene-picker" data-scene-picker="${s.index}" hidden></div>
    </div>`;
}

async function renderScenesCard(root, script, scope) {
  const body = document.getElementById("sd-scenes-body");
  const isFacecam = script.source_type === "facecam_recording";
  const base = `/api/scripts/${script.id}/scenes`;
  // Runs an action; shows a spinner on the button and restores it if the action fails.
  const run = async (b, busyLabel, fn) => {
    const old = b?.innerHTML;
    if (b) { b.disabled = true; if (busyLabel) b.innerHTML = `${icon("loader", 14)}${busyLabel}`; }
    try { await fn(); } catch (err) {
      showToast(err.message, true);
      if (b?.isConnected) { b.disabled = false; b.innerHTML = old; }
    }
  };
  const put = async (index, payload) => draw(await api(`${base}/${index}`, { method: "PUT", body: JSON.stringify(payload) }));

  function draw(sc) {
    if (!body.isConnected) return;
    const focused = body.contains(document.activeElement) ? document.activeElement.getAttribute("data-scene-hint") : null;
    const byNeed = {};
    sc.missing.forEach((m) => { byNeed[m.need] = (byNeed[m.need] || 0) + 1; });
    const needSummary = Object.entries(byNeed).map(([k, n]) => `${n} ${(NEED_NOUN[k] || [k, k])[n === 1 ? 0 : 1]}`).join(", ");
    const n = sc.missing.length;
    body.innerHTML = `
      ${sc.stale ? `<div class="notice notice-row"><span>${icon("alert", 15)} Script changed since the plan.</span><button type="button" class="btn btn-secondary btn-sm" data-scenes-plan="rules">${icon("refresh", 14)}Re-plan</button></div>` : ""}
      ${!sc.scenes.length
        ? `<div class="notice">Write and save the script first, then plan the scenes.</div>`
        : n
          ? `<div class="notice">
              <div class="notice-head">${icon("alert", 15)}<span>${n} line${n === 1 ? "" : "s"} need${n === 1 ? "s" : ""} a file: ${esc(needSummary)}. Upload ${n === 1 ? "it" : "them"} below or pick from your Asset library.</span></div>
              <ul class="missing-list">${sc.missing.map((m) => `<li>Line ${m.index + 1} · ${esc(m.need_label)} — ${esc(m.hint)}</li>`).join("")}</ul>
            </div>`
          : `<div class="notice ok notice-head">${icon("check", 15)}<span>All visuals ready</span></div>`}
      ${sc.rights_pending.length ? `<div class="notice notice-row"><span>Confirm rights for: ${esc(sc.rights_pending.map((r) => r.title).join(", "))}</span><button type="button" class="btn btn-secondary btn-sm" data-go="assets">${icon("layers", 14)}Open Asset library</button></div>` : ""}
      <div class="idea-actions" style="justify-content:flex-start;margin-bottom:6px;">
        <button type="button" class="btn btn-sm" data-scenes-plan="ai">${icon("sparkles", 14)}Plan with AI</button>
        <button type="button" class="btn btn-secondary btn-sm" data-scenes-plan="rules">${icon("refresh", 14)}Quick re-plan</button>
        ${sc.planned_by ? `<span class="hint">Planned by ${sc.planned_by === "ai" ? "AI" : "quick rules"} · ${sc.attached} file${sc.attached === 1 ? "" : "s"} attached. AI planning can take about a minute.</span>` : ""}
      </div>
      <div class="scene-list">${sc.scenes.map((s) => sceneRowHtml(s, isFacecam)).join("")}</div>`;

    body.querySelectorAll("[data-scenes-plan]").forEach((b) => {
      const useAi = b.dataset.scenesPlan === "ai";
      b.onclick = () => run(b, useAi ? "Planning…" : "Re-planning…", async () => {
        draw(await api(`${base}/plan`, { method: "POST", body: JSON.stringify({ use_ai: useAi }) }));
      });
    });
    body.querySelectorAll("[data-scene-need]").forEach((sel) => { sel.onchange = () => run(null, "", () => put(sel.dataset.sceneNeed, { need: sel.value })); });
    body.querySelectorAll("[data-scene-hint]").forEach((inp) => { inp.onchange = () => run(null, "", () => put(inp.dataset.sceneHint, { hint: inp.value })); });
    body.querySelectorAll("[data-scene-detach]").forEach((b) => { b.onclick = () => run(b, "", () => put(b.dataset.sceneDetach, { clear_asset: true })); });
    body.querySelectorAll("[data-scene-upload]").forEach((b) => {
      const s = sc.scenes[Number(b.dataset.sceneUpload)];
      const input = body.querySelector(`[data-scene-file="${s.index}"]`);
      b.onclick = () => input.click();
      input.onchange = () => {
        const file = input.files[0];
        input.value = "";
        if (file) run(b, "Uploading…", async () => put(s.index, { asset_id: (await uploadAsset(file, s.need, s.hint || "", s.hint || "")).id }));
      };
    });
    body.querySelectorAll("[data-scene-pick]").forEach((b) => {
      b.onclick = async () => {
        const s = sc.scenes[Number(b.dataset.scenePick)];
        const box = body.querySelector(`[data-scene-picker="${s.index}"]`);
        if (!box.hidden) { box.hidden = true; return; }
        box.hidden = false;
        box.innerHTML = `<p class="hint">Loading your library…</p>`;
        try {
          const lib = await api(`/api/assets?kind=${encodeURIComponent(s.need)}`);
          const usable = lib.assets.filter((a) => a.file_exists);
          box.innerHTML = usable.length
            ? `<div class="picker-grid">${usable.map((a) => `
                <button type="button" class="picker-item" data-pick-asset="${a.id}" title="${esc(a.title)}">
                  ${mediaPreviewHtml(a, "picker-thumb")}<span>${esc(a.title)}</span>
                </button>`).join("")}</div>`
            : `<div class="notice-row"><span class="hint">No ${esc(String(lib.kinds?.[s.need] || s.need).toLowerCase())} in your Asset library yet. Use Upload, or add several at once in the library.</span><button type="button" class="btn btn-secondary btn-sm" data-go="assets">${icon("layers", 14)}Open Asset library</button></div>`;
          bindHoverPlay(box);
          box.querySelectorAll("[data-pick-asset]").forEach((p) => {
            p.onclick = () => run(p, "", () => put(s.index, { asset_id: Number(p.dataset.pickAsset) }));
          });
        } catch (err) { box.hidden = true; showToast(err.message, true); }
      };
    });
    bindHoverPlay(body);
    if (focused !== null) body.querySelector(`[data-scene-hint="${focused}"]`)?.focus();

    // Reviewing tab checklist rows that depend on the scenes.
    const ck = document.getElementById("sd-checklist-scenes");
    if (ck) {
      ck.innerHTML = checkRowHtml("Files for every scene attached", !n, `data-tab-go="creating"`)
        + checkRowHtml("Media rights confirmed", !sc.rights_pending.length, `data-go="assets"`);
      bindTabs(root, scope);
    }
  }

  try {
    draw(await api(base));
  } catch (err) {
    if (body.isConnected) body.innerHTML = `<p class="hint">${esc(err.message)}</p>`;
  }
}

async function renderScriptDetail(root) {
  const { script, run } = await api(`/api/scripts/${state.activeScriptId}`);
  const styles = state.bootstrap?.styles || {};
  const words = script.word_count || 0;
  const estSec = (wpm) => (words ? Math.round((words / wpm) * 60) : 0);
  const isFacecam = script.source_type === "facecam_recording";
  const fromUrl = script.source_type.startsWith("youtube_url");
  const scope = `script-${script.id}`;
  const runActive = run && !["done", "failed"].includes(run.status);
  // A run started from your own script records only the title as its "research"; that is not a brief.
  const brief = run?.research && run.providers?.research !== "skipped" ? run.research : null;
  const adoptBtn = runActive || fromUrl ? "" : `<button type="button" class="btn btn-sm" data-pipe-act="adopt" data-id="${script.id}">${icon("sparkles", 14)}Let the pipeline finish it</button>`;
  const done = {
    research: !!run?.research || words > 0,
    scripting: words > 0,
    creating: !!script.output_path,
    reviewing: script.copyright_check?.status === "clear",
    scheduling: ["uploaded", "scheduled"].includes(script.upload_status),
    learn: run?.stage === "done",
  };
  const hasLesson = !!(run?.lesson || (run?.learn?.due || []).length);
  const tabs = [brief && ["research", "Research"], ["scripting", "Script"], ["creating", "Video"], ["reviewing", "Review"], ["scheduling", "Publish"], hasLesson && ["learn", "Results"]]
    .filter(Boolean).map(([key, label]) => ({ key, label, done: done[key] }));
  // Reopen on the tab the user was last on; the first time, on the first unfinished step.
  const activeTab = tabs.find((t) => t.key === state.tabs[scope])?.key || (tabs.find((t) => !t.done) || tabs[tabs.length - 1]).key;
  const checklist = [
    ["Script written", done.scripting, "scripting"],
    ["Video made", done.creating, "creating"],
    ["Thumbnail ready", !!script.thumbnail_path, "creating"],
    ["Description and tags filled in", !!((script.youtube_description || "").trim() && (script.youtube_tags || "").trim()), "creating"],
    ["Copyright check is clear", done.reviewing, "reviewing"],
  ];

  root.innerHTML = `
    <div class="page-header">
      <div style="min-width:0;flex:1;">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px;">
          <span class="badge ${script.kind === "short" ? "badge-red" : "badge-blue"}">${esc(script.kind.toUpperCase())}</span>
          <span class="badge">${esc(script.source_type.replace(/_/g, " "))}</span>
          <span class="status-pill status-${esc(script.status)}">${esc(script.status.replace(/_/g, " "))}</span>
        </div>
        <h1 class="page-title" id="sd-heading">${esc(script.title)}</h1>
        <p class="page-subtitle tabular-nums" id="sd-subtitle">${words} words · ~${estSec(150)}s read · Updated ${fmtDate(script.updated_at)}</p>
      </div>
      <div class="page-actions" style="align-items:center;">
        ${!fromUrl && script.kind === "short" && words && !script.youtube_video_id && !(runActive && ["running", "ready"].includes(run.status)) ? directorButton(script.id, "Edit voice, look and music") : ""}
        <button type="button" class="btn btn-secondary btn-sm" id="sd-copy">Copy script</button>
        <button type="button" class="btn btn-ghost-danger btn-sm" id="sd-delete">Delete</button>
        <button type="button" class="btn btn-sm" id="sd-save-top">Save changes</button>
      </div>
    </div>

    ${script.error ? `<div class="notice bad">${esc(script.error)}</div>` : ""}

    ${run ? `<div class="card card-pad pipe-strip" id="sd-run">
      <div class="pipe-head">
        <strong>Progress</strong>
        ${pipelineStatusHtml(pipelineStatusOf(run))}
        <div class="idea-actions" style="margin-left:auto;">${pipelineActionsHtml(run.id, run.stage, pipelineStatusOf(run), false)}</div>
      </div>
      ${pipelineStepperHtml(run.stage, pipelineStatusOf(run))}
      ${run.hold ? `<p class="hint">${esc(run.hold)}</p>` : ""}
      ${run.error ? `<p class="hint" style="color:var(--red);">${esc(run.error)}</p>` : ""}
    </div>` : ""}

    ${tabBarHtml(scope, tabs, activeTab)}

    ${tabPanelHtml(scope, "research", activeTab, "What the video is about: the angle, the hook and the key points the script is built on.", `
      <div class="card card-pad">
        ${brief ? `
          <h2 class="card-title" style="margin-bottom:10px;">Research brief</h2>
          <div class="row-item" style="padding:7px 0;"><span class="hint">Topic</span><strong>${esc(brief.topic)}</strong></div>
          ${brief.angle ? `<div class="row-item" style="padding:7px 0;"><span class="hint">Angle</span><span>${esc(brief.angle)}</span></div>` : ""}
          ${brief.hook ? `<div class="row-item" style="padding:7px 0;"><span class="hint">Hook</span><span>${esc(brief.hook)}</span></div>` : ""}
          ${(brief.key_points || []).length ? `<div class="field-label" style="margin-top:10px;">Key points</div><ul class="brief-list">${brief.key_points.map((k) => `<li>${esc(k)}</li>`).join("")}</ul>` : ""}
          ${brief.evidence ? `<p class="hint" style="margin-top:10px;">Why this idea: ${esc(brief.evidence)}</p>` : ""}
          ${Object.keys(run.providers || {}).length ? `<p class="hint" style="margin-top:6px;">Made with ${esc(Object.entries(run.providers).map(([k, v]) => `${k}: ${v}`).join(" · "))}</p>` : ""}`
        : `<div class="empty-state">${emptyIcon("edit")}
            <p class="hint" style="margin-bottom:12px;">${run && run.stage === "research" && runActive ? "The pipeline is still researching this video." : run ? "This run started from an existing script, so there was no research step." : fromUrl ? "This video was made from a link, so there was no research step." : "You wrote this script yourself, so there was no research step."}</p>
            ${adoptBtn}
          </div>`}
      </div>
      ${nextTabButton("scripting", "Next: Script")}`)}

    ${tabPanelHtml(scope, "scripting", activeTab, "Write or paste what will be said. For a Short aim for about 110-150 words (45-60 seconds). Save when you are happy.", `
      <div class="profile-grid">
        <div class="stack-col">
        <div class="card card-pad" style="margin-bottom:0;">
          <form class="form" id="sd-form">
          <div class="field">
            <label class="field-label">Script title</label>
            <input type="text" name="title" id="sd-title" value="${esc(script.title)}" required />
          </div>
          <div class="field">
            <label class="field-label">
              <span>Full script</span>
              <span class="hint tabular-nums" id="sd-live-wc">${words} words · ~${estSec(150)}s</span>
            </label>
            <textarea name="script_text" id="sd-text" rows="16" style="line-height:1.65;font-size:14px;">${esc(script.script_text || "")}</textarea>
          </div>
          <div style="display:flex;gap:10px;flex-wrap:wrap;">
            <button type="submit" class="btn" id="sd-save-btn">Save changes</button>
            <button type="button" class="btn btn-secondary" id="sd-copy-bottom">Copy text</button>
          </div>
        </form>
        </div>
          ${nextTabButton("creating", "Next: Video")}
        </div>
        <div class="stack-col">
        <div class="card card-pad">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:10px;">
            <h2 class="card-title" style="display:flex;align-items:center;gap:8px;">${icon("globe")}Voice &amp; language</h2>
            <button type="button" class="btn btn-secondary btn-sm" data-go="settings">${icon("mic", 14)}Change voices</button>
          </div>
          <div id="sd-voice"><p class="hint">Checking languages…</p></div>
          <p class="hint" style="margin-top:10px;font-size:11.5px;">Mixed scripts: write each line in its own language — Hindi in Devanagari or Hinglish in English letters, Gujarati in Gujarati script. In 'per line' mode each line uses that language's voice.</p>
        </div>
        <div class="card card-pad">
          <h2 class="card-title" style="margin-bottom:10px;">Speaking time estimate</h2>
          <div class="row-item" style="padding:7px 0;">
            <span class="hint">Relaxed pace (130 wpm)</span>
            <strong class="tabular-nums" id="sd-wpm-130">~${estSec(130)}s</strong>
          </div>
          <div class="row-item" style="padding:7px 0;">
            <span class="hint">Normal Shorts pace (150 wpm)</span>
            <strong class="tabular-nums" id="sd-wpm-150">~${estSec(150)}s</strong>
          </div>
          <div class="row-item" style="padding:7px 0;">
            <span class="hint">Fast hook pace (170 wpm)</span>
            <strong class="tabular-nums" id="sd-wpm-170">~${estSec(170)}s</strong>
          </div>
        </div>
        </div>
      </div>`)}

    ${tabPanelHtml(scope, "creating", activeTab, "Make the video, then the thumbnail and the YouTube title text.", `
      <div class="card card-pad">
        <h2 class="card-title" style="margin-bottom:4px;display:flex;align-items:center;gap:8px;">${icon(isFacecam ? "mic" : "sparkles")}${isFacecam ? "Made with your facecam" : "Made as an AI video"}</h2>
        <p class="hint" style="margin-bottom:12px;">${isFacecam
          ? "You read the script on the teleprompter; the app cuts the pauses and edits it with captions, visuals and music."
          : "An AI voice reads the script over animated graphics and music."}
          ${script.output_path ? " Making it again replaces the current video." : ""}</p>
        <div class="idea-actions" style="flex-wrap:wrap;">
          ${isFacecam
            ? `<button type="button" class="btn" id="sd-record-card">${icon("mic", 14)}${script.output_path ? "Record again" : "Record with teleprompter"}</button>`
            : `<button type="button" class="btn" id="sd-queue-ai">${icon("play", 14)}${script.output_path ? "Make it again" : "Make my video"}</button>`}
          ${script.kind === "short" ? `<button type="button" class="btn btn-secondary" id="sd-switch" data-format="${isFacecam ? "ai_video" : "facecam"}">${icon(isFacecam ? "sparkles" : "mic", 14)}Make it ${isFacecam ? "as an AI video" : "with your facecam"} instead</button>` : ""}
        </div>
      </div>
      <div class="card card-pad" id="sd-scenes">
        <h2 class="card-title" style="margin-bottom:4px;display:flex;align-items:center;gap:8px;">${icon("film")}Scenes &amp; assets</h2>
        <p class="hint" style="margin-bottom:12px;">${isFacecam
          ? "These files show above you (split screen) while you say that line."
          : "Files play in the visual area while that line is spoken; face clips fill the screen."}</p>
        <div id="sd-scenes-body"><p class="hint">Loading scenes…</p></div>
      </div>
      <div class="profile-grid">
        <div class="stack-col">
        <div class="card card-pad">
          <h2 class="card-title" style="margin-bottom:12px;">Video settings</h2>
          <div class="form" style="gap:12px;">
            <div class="field">
              <label class="field-label">Format</label>
              <select id="sd-kind">
                <option value="short" ${script.kind === "short" ? "selected" : ""}>Short (9:16)</option>
                <option value="long" ${script.kind === "long" ? "selected" : ""}>Long (16:9)</option>
              </select>
            </div>
            <div class="field" id="sd-style-wrap" style="display:${isFacecam ? "none" : "flex"};">
              <label class="field-label">AI video style</label>
              <select id="sd-style">
                ${Object.entries(styles).map(([k, d]) => `<option value="${esc(k)}" ${script.style === k ? "selected" : ""}>${esc(k.replace(/_/g, " "))} — ${esc(d)}</option>`).join("")}
              </select>
            </div>
            <div class="field">
              <label class="field-label">Reference URL (optional)</label>
              <input type="url" id="sd-source-url" value="${esc(script.source_url || "")}" placeholder="https://youtube.com/watch?v=..." />
            </div>
          </div>
        </div>

          ${nextTabButton("reviewing", "Next: Review")}
        </div>
        <div class="stack-col">
        <div class="card card-pad">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:4px;">
            <h2 class="card-title">Thumbnail</h2>
            <div style="display:flex;gap:6px;">
              <button type="button" class="btn btn-secondary btn-sm" id="sd-thumb-frame">From video</button>
              <button type="button" class="btn btn-secondary btn-sm" id="sd-thumb-card">Title card</button>
            </div>
          </div>
          <p class="hint" style="margin-bottom:10px;font-size:11.5px;">Auto-generated from video frame (2s) or branded title card.</p>
          ${script.thumbnail_path
            ? `<div style="background:#0f172a;border-radius:10px;padding:8px;display:flex;justify-content:center;">
                <img src="file://${encodeURI(script.thumbnail_path)}?v=${Date.now()}" alt="Thumbnail" style="max-width:100%;max-height:240px;object-fit:contain;border-radius:6px;display:block;" />
               </div>`
            : `<div class="empty-state" style="padding:18px;">No thumbnail yet. Click <strong>From video</strong> or <strong>Title card</strong>.</div>`}
        </div>

        <div class="card card-pad">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:10px;flex-wrap:wrap;">
            <h2 class="card-title">YouTube SEO, Tags &amp; Description</h2>
            <button type="button" class="btn btn-secondary btn-sm" id="sd-gen-meta">Auto-fill SEO</button>
          </div>
          <div class="form" style="gap:12px;">
            <div class="field">
              <label class="field-label">YouTube description</label>
              <textarea id="sd-yt-desc" rows="4" placeholder="Video description, links, and #hashtags...">${esc(script.youtube_description || "")}</textarea>
            </div>
            <div>
              <div class="field">
                <label class="field-label">Tags (comma-separated)</label>
                <input type="text" id="sd-yt-tags" value="${esc(script.youtube_tags || "")}" placeholder="shorts, python, tutorial" />
              </div>
            </div>
          </div>
        </div>
        </div>
      </div>`)}

    ${tabPanelHtml(scope, "reviewing", activeTab, "Check everything before it goes out: watch the video, tick the checklist, run the copyright check.", `
      <div class="profile-grid">
        <div class="stack-col">
          ${script.output_path ? `
          <div class="card card-pad">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:10px;">
              <h2 class="card-title">Video file ready</h2>
              <div style="display:flex;gap:8px;flex-wrap:wrap;">
                <button type="button" class="btn btn-secondary btn-sm" data-open="${esc(script.output_path.replace(/\/[^/]*$/, ""))}">Open folder</button>
              </div>
            </div>
            <video controls src="file://${encodeURI(script.output_path)}" style="width:100%;max-height:360px;border-radius:10px;background:#000;"></video>
            <div class="hint" style="margin-top:8px;word-break:break-all;"><code>${esc(script.output_path)}</code></div>
          </div>
        ` : `<div class="card card-pad"><div class="empty-state">${emptyIcon("film")}<h3>No video yet</h3><p class="hint">Make it in the Video tab first.</p><button type="button" class="btn btn-sm" data-tab-go="creating">Go to Video</button></div></div>`}
          ${nextTabButton("scheduling", "Next: Publish")}
        </div>
        <div class="stack-col">
          <div class="card card-pad">
            <h2 class="card-title" style="margin-bottom:8px;">Checklist</h2>
            ${checklist.map(([label, ok, tab]) => checkRowHtml(label, ok, `data-tab-go="${tab}"`)).join("")}
            <div id="sd-checklist-scenes"></div>
          </div>
          <div class="card card-pad">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:10px;">
              <h2 class="card-title">Copyright check</h2>
              ${_pipelineStageBadge(script)}
            </div>
            <div class="row-item" style="padding:7px 0;">
              <span class="hint">Result</span>
              ${_greenflagBadge(script.copyright_check)}
            </div>
            <div style="margin-top:10px;"><button type="button" class="btn btn-secondary btn-sm" id="sd-run-check">${script.copyright_check?.status === "clear" ? "Re-run check" : "Run copyright check"}</button></div>
            ${script.copyright_check?.details ? `<p class="hint" style="margin-top:8px;font-size:11.5px;">${esc(script.copyright_check.details)}</p>` : ""}
          </div>
        </div>
      </div>`)}

    ${tabPanelHtml(scope, "scheduling", activeTab, "Pick who can see it, then upload now or schedule it. Nothing is sent to YouTube until you press a button here.", `
      <div class="profile-grid">
        <div class="stack-col">
          <div class="card card-pad">
            <h2 class="card-title" style="margin-bottom:10px;">Publish &amp; schedule</h2>
            <div class="row-item" style="padding:7px 0;">
              <span class="hint">Upload status</span>
              ${_uploadStatusBadge(script)}
            </div>
            ${script.scheduled_for ? `
              <div class="row-item" style="padding:7px 0;">
                <span class="hint">Scheduled for</span>
                <strong class="tabular-nums">${fmtDate(script.scheduled_for)}</strong>
              </div>` : ""}
            ${script.youtube_watch_url ? `
              <div class="row-item" style="padding:7px 0;">
                <span class="hint">YouTube</span>
                <div style="display:flex;gap:12px;align-items:center;">
                  <a href="#" class="sd-ext-link" data-ext-url="${esc(script.youtube_watch_url)}" style="color:var(--accent);font-weight:600;text-decoration:none;">Watch &#8599;</a>
                  <a href="#" class="sd-ext-link" data-ext-url="https://studio.youtube.com/video/${esc(script.youtube_video_id)}/edit" style="color:var(--accent);font-weight:600;text-decoration:none;">YT Studio &#8599;</a>
                </div>
              </div>` : ""}
            ${state.bootstrap.channels.length > 1 ? `
            <div class="field" style="margin-top:10px;">
              <label class="field-label" for="sd-yt-channel">Channel</label>
              <select id="sd-yt-channel" ${script.youtube_video_id ? "disabled" : ""}>${channelOptions(script.target_channel)}</select>
            </div>` : ""}
            <div class="field" style="margin-top:10px;">
              <label class="field-label">Visibility</label>
              <select id="sd-yt-vis">
                <option value="private" ${script.youtube_visibility === "private" ? "selected" : ""}>Private (safe draft)</option>
                <option value="unlisted" ${script.youtube_visibility === "unlisted" ? "selected" : ""}>Unlisted</option>
                <option value="public" ${script.youtube_visibility === "public" ? "selected" : ""}>Public</option>
              </select>
            </div>
            ${script.output_path ? `
              <div style="margin-top:12px;">
                <button type="button" class="btn" style="width:100%;" id="sd-upload-yt">${script.youtube_video_id ? "Re-upload to YouTube now" : "Upload to YouTube now"}</button>
              </div>
              <div style="margin-top:12px;padding:12px;border-radius:10px;background:var(--bg-recessed);border:1px solid var(--border);display:flex;flex-direction:column;gap:8px;">
                <label class="field-label" for="sd-sched-dt" style="margin:0;">Or schedule publish on YouTube</label>
                <input type="datetime-local" id="sd-sched-dt" />
                <div style="display:flex;gap:8px;flex-wrap:wrap;">
                  <button type="button" class="btn btn-secondary btn-sm" id="sd-schedule-yt" style="flex:1;">Schedule on YouTube</button>
                  <button type="button" class="btn btn-secondary btn-sm" data-go="calendar">Calendar</button>
                </div>
                <span class="hint" style="font-size:11.5px;">Uploads as Private and auto-publishes at this time${script.youtube_video_id ? " (updates existing YouTube video)" : ""}.</span>
              </div>` : `<div class="empty-state" style="padding:18px;">Make the video first. <button type="button" class="btn btn-sm" data-tab-go="creating" style="margin-left:8px;">Go to Video</button></div>`}
          </div>
        </div>
        ${adoptBtn && !done.scheduling ? `<div class="stack-col">
          <div class="card card-pad">
            <h2 class="card-title" style="margin-bottom:6px;">Want it hands-free?</h2>
            <p class="hint" style="margin-bottom:10px;">The pipeline makes the video, runs the copyright check and still waits for your approval before uploading.</p>
            ${adoptBtn}
          </div>
        </div>` : ""}
      </div>
      ${hasLesson ? nextTabButton("learn", "Next: Results") : ""}`)}

    ${tabPanelHtml(scope, "learn", activeTab, "How the video did, and what to try next time.", `
      <div class="card card-pad">
        ${run?.lesson ? lessonHtml(run.lesson, run.performance) : `<p class="hint">After the video is published, the pipeline reads its views at 24 hours and 7 days and writes what worked here.</p>`}
        ${(run?.learn?.due || []).length ? `<div style="margin-top:12px;">${run.learn.due.map((d) => `
          <div class="row-item" style="padding:7px 0;">
            <span>${d.done ? "&#10003;" : "&#9675;"} ${esc(d.label)} check · <span class="hint tabular-nums">${esc(fmtDate(d.at))}</span></span>
            <span class="hint tabular-nums">${d.done
              ? esc(d.views != null ? `${fmtNum(d.views)} views${d.ratio != null ? ` · ${d.ratio}× your average` : ""}` : d.note || "Done")
              : "Waiting"}</span>
          </div>`).join("")}</div>` : ""}
      </div>`)}
    `;

  const showStep = (key) => { if (root.isConnected) setCrumb({ title: script.title, step: tabs.find((t) => t.key === key)?.label }); };
  bindTabs(root, scope, showStep);
  showStep(activeTab);
  bindPipelineActions(root, () => renderScriptDetail(root));
  const titleEl = document.getElementById("sd-title");
  const textEl = document.getElementById("sd-text");
  const kindEl = document.getElementById("sd-kind");
  const styleEl = document.getElementById("sd-style");
  const srcUrlEl = document.getElementById("sd-source-url");
  const ytDescEl = document.getElementById("sd-yt-desc");
  const ytTagsEl = document.getElementById("sd-yt-tags");
  const ytVisEl = document.getElementById("sd-yt-vis");
  const schedDtEl = document.getElementById("sd-sched-dt");
  if (schedDtEl) {
    const base = script.scheduled_for ? new Date(script.scheduled_for) : new Date(Date.now() + 24 * 60 * 60 * 1000);
    if (!script.scheduled_for) base.setHours(12, 30, 0, 0);
    const localIso = new Date(base.getTime() - base.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    schedDtEl.value = localIso;
  }

  const updateStats = () => {
    const w = textEl.value.trim() ? textEl.value.trim().split(/\s+/).length : 0;
    const calc = (wpm) => (w ? Math.round((w / wpm) * 60) : 0);
    document.getElementById("sd-heading").textContent = titleEl.value.trim() || "Untitled script";
    document.getElementById("sd-live-wc").textContent = `${w} words · ~${calc(150)}s`;
    document.getElementById("sd-subtitle").textContent = `${w} words · ~${calc(150)}s read · Updated ${fmtDate(script.updated_at)}`;
    document.getElementById("sd-wpm-130").textContent = `~${calc(130)}s`;
    document.getElementById("sd-wpm-150").textContent = `~${calc(150)}s`;
    document.getElementById("sd-wpm-170").textContent = `~${calc(170)}s`;
  };
  titleEl.oninput = updateStats;
  let voiceTimer;
  textEl.oninput = () => {
    updateStats();
    clearTimeout(voiceTimer);
    voiceTimer = setTimeout(() => renderVoicePlan(document.getElementById("sd-voice"), textEl.value), 600);
  };
  renderVoicePlan(document.getElementById("sd-voice"), textEl.value);
  renderScenesCard(root, script, scope);

  const saveScript = async () => {
    const channelEl = document.getElementById("sd-yt-channel");
    const res = await api(`/api/scripts/${script.id}`, {
      method: "PATCH",
      body: JSON.stringify({
        title: titleEl.value.trim(),
        script_text: textEl.value,
        kind: kindEl.value,
        style: isFacecam ? "" : (styleEl?.value || ""),
        source_url: srcUrlEl.value.trim(),
        youtube_description: ytDescEl ? ytDescEl.value : "",
        youtube_tags: ytTagsEl ? ytTagsEl.value : "",
        youtube_visibility: ytVisEl ? ytVisEl.value : "private",
        ...(channelEl && !channelEl.disabled ? { target_channel: channelEl.value } : {}),
      }),
    });
    showToast("Script saved!");
    return res.script;
  };

  document.getElementById("sd-form").onsubmit = async (e) => {
    e.preventDefault();
    await saveScript();
    renderScriptDetail(root);
  };
  document.getElementById("sd-save-top").onclick = async () => {
    await saveScript();
    renderScriptDetail(root);
  };
  const copyText = async () => {
    await navigator.clipboard.writeText(textEl.value || "").catch(() => {});
    showToast("Script copied to clipboard!");
  };
  document.getElementById("sd-copy").onclick = copyText;
  document.getElementById("sd-copy-bottom").onclick = copyText;

  document.getElementById("sd-record-card")?.addEventListener("click", async () => {
    await saveScript();
    navigate("record-session", { recordId: script.id });
  });
  document.getElementById("sd-queue-ai")?.addEventListener("click", async () => {
    await saveScript();
    await api(`/api/scripts/${script.id}/queue-ai`, { method: "POST" });
    showToast("Making your video. It shows under Review when it is ready.");
    renderScriptDetail(root);
  });
  document.getElementById("sd-switch")?.addEventListener("click", async (e) => {
    const toFacecam = e.currentTarget.dataset.format === "facecam";
    if (script.output_path && !confirm(`Make it ${toFacecam ? "with your facecam" : "as an AI video"} instead? The current video is set aside; the new one replaces it.`)) return;
    try {
      await saveScript();
      await api(`/api/director/${script.id}/choose`, { method: "POST", body: JSON.stringify({ format: e.currentTarget.dataset.format }) });
      navigate("director", { directorId: script.id });
    } catch (err) { showToast(err.message, true); }
  });

  bindOpenButtons(root);
  root.querySelectorAll(".sd-ext-link").forEach((el) => {
    el.addEventListener("click", (e) => {
      e.preventDefault();
      desktop.openExternal(el.getAttribute("data-ext-url"));
    });
  });
  document.getElementById("sd-schedule-yt")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const rawVal = schedDtEl?.value || "";
    if (!rawVal) return showToast("Pick a future date & time first.");
    btn.disabled = true;
    btn.textContent = "Scheduling on YouTube...";
    try {
      await saveScript();
      const isoUtc = new Date(rawVal).toISOString();
      const res = await api(`/api/scripts/${script.id}/upload-youtube`, {
        method: "POST",
        body: JSON.stringify({ visibility: "private", scheduled_for: isoUtc }),
      });
      showToast(`Scheduled on YouTube (${res.youtube_video_id})!`);
      renderScriptDetail(root);
    } catch (err) {
      showToast(err.message, true);
      btn.disabled = false;
      btn.textContent = "Schedule on YouTube";
    }
  });
  document.getElementById("sd-gen-meta")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Generating...";
    try {
      await saveScript();
      await api(`/api/scripts/${script.id}/generate-metadata`, { method: "POST" });
      showToast("SEO title, description & tags generated!");
      renderScriptDetail(root);
    } catch (err) {
      showToast(err.message, true);
      btn.disabled = false;
      btn.textContent = "Auto-fill SEO";
    }
  });
  const genThumb = async (preferFrame, btn) => {
    btn.disabled = true;
    try {
      await api(`/api/scripts/${script.id}/thumbnail?prefer_frame=${preferFrame}`, { method: "POST" });
      showToast("Thumbnail updated!");
      renderScriptDetail(root);
    } catch (err) {
      showToast(err.message, true);
      btn.disabled = false;
    }
  };
  document.getElementById("sd-thumb-frame")?.addEventListener("click", (e) => genThumb(true, e.currentTarget));
  document.getElementById("sd-thumb-card")?.addEventListener("click", (e) => genThumb(false, e.currentTarget));
  document.getElementById("sd-upload-yt")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const again = Boolean(script.youtube_video_id);
    if (again && !confirm("This video is already on YouTube. Upload a second copy?")) return;
    btn.disabled = true;
    btn.textContent = "Uploading to YouTube...";
    try {
      await saveScript();
      const res = await api(`/api/scripts/${script.id}/upload-youtube`, {
        method: "POST",
        body: JSON.stringify({ visibility: ytVisEl ? ytVisEl.value : "private", force_reupload: again }),
      });
      showToast(`Uploaded to YouTube (${res.youtube_video_id})!`);
      renderScriptDetail(root);
    } catch (err) {
      showToast(err.message, true);
      btn.disabled = false;
      btn.textContent = script.youtube_video_id ? "Re-upload to YouTube" : "Upload to YouTube";
    }
  });
  document.getElementById("sd-run-check")?.addEventListener("click", async () => {
    const res = await api(`/api/calendar/check/${script.id}`, { method: "POST" });
    showToast(res.asset?.copyright_check?.status === "clear" ? "✓ Greenflag! Ready to schedule." : "⚠ Check flagged");
    renderScriptDetail(root);
  });

  document.getElementById("sd-delete").onclick = async () => {
    if (!window.confirm("Delete this script permanently?")) return;
    await api(`/api/scripts/${script.id}`, { method: "DELETE" });
    showToast("Script deleted");
    await navigate("pipeline");
    forget("activeScriptId", script.id);
  };
}

function renderUrlVideo(root) {
  const initUrl = state.prefillUrl || "";
  const initTitle = state.prefillTitle || "";
  state.prefillUrl = "";
  state.prefillTitle = "";
  const mode = ["split", "regenerate"].includes(state.urlVideoMode) ? state.urlVideoMode : "short";
  const about = {
    short: "The AI reads the whole transcript, finds the separate topics and makes one captioned 9:16 Short from each. It keeps the lines that carry the message and cuts the rest.",
    split: "Cuts the video into plain parts, by length or by its chapters. No AI, no captions, same picture.",
    regenerate: "Writes a new script from a reference link and makes a new 16:9 video of it, with a new voice and new visuals.",
  };
  let file = "";

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Video from a long video</h1>
        <p class="page-subtitle">Turn a YouTube link or a video on this computer into Shorts, parts or a new full video.</p>
      </div>
    </div>
    <div class="card card-pad" style="max-width:640px;">
      <div class="range-bar" style="margin-bottom:16px;">
        ${[["short", "Shorts by topic"], ["split", "Split into parts"], ["regenerate", "Remake full video"]].map(([key, label]) =>
          `<button type="button" class="range-pill ${mode === key ? "active" : ""}" data-uv-mode="${key}" aria-pressed="${mode === key}">${label}</button>`).join("")}
      </div>
      <p class="hint" style="margin-bottom:14px;">${about[mode]}</p>
      <form class="form" id="url-video-form">
        <div class="field"><label class="field-label" for="uv-url">YouTube link</label><input type="url" id="uv-url" name="url" value="${esc(initUrl)}" placeholder="https://www.youtube.com/watch?v=..." /></div>
        ${mode === "regenerate" ? "" : `<div class="field"><span class="field-label">Or a video on this computer</span>
          <div class="path-box"><code id="uv-file">No file chosen</code><button type="button" class="btn btn-secondary btn-sm" id="uv-choose">Choose file</button></div></div>`}
        <div class="field"><label class="field-label" for="uv-title">Title</label><input type="text" id="uv-title" name="title" value="${esc(initTitle)}" placeholder="Optional" maxlength="200" /></div>
        ${mode === "short" ? `<div class="grid-2" style="margin-bottom:0;">
          <div class="field"><label class="field-label" for="uv-length">Length of each Short</label><select id="uv-length">${options([[30, "About 30 seconds"], [60, "About 60 seconds"], [90, "About 90 seconds"], ["", "Other"]], 60)}</select></div>
          <div class="field"><label class="field-label" for="uv-count">Shorts at most</label><select id="uv-count">${options([1, 2, 3, 5, 8, 10].map((n) => [n, n]), 3)}</select></div>
        </div>
        <div class="field" id="uv-other" hidden><label class="field-label" for="uv-seconds">Seconds (15 to 180)</label><input type="number" id="uv-seconds" min="15" max="180" value="45" /></div>` : ""}
        ${mode === "split" ? `<div class="grid-2" style="margin-bottom:0;">
          <div class="field"><label class="field-label" for="uv-by">Split by</label><select id="uv-by">${options([["duration", "Length"], ["chapters", "Chapters of the video"]])}</select></div>
          <div class="field" id="uv-part"><label class="field-label" for="uv-minutes">Minutes in each part</label><input type="number" id="uv-minutes" min="0.5" max="120" step="0.5" value="10" /></div>
        </div>` : ""}
        <p class="hint">Only use videos you own or have permission to use.</p>
        <button type="submit" class="btn">${{ short: "Make Shorts", split: "Split the video", regenerate: "Remake the video" }[mode]}</button>
      </form>
    </div>
  `;

  root.querySelectorAll("[data-uv-mode]").forEach((btn) => {
    btn.onclick = () => {
      state.urlVideoMode = btn.getAttribute("data-uv-mode");
      state.prefillUrl = root.querySelector("#uv-url").value;
      state.prefillTitle = root.querySelector("#uv-title").value;
      renderUrlVideo(root);
    };
  });
  const $ = (id) => root.querySelector(`#uv-${id}`);
  if ($("choose")) $("choose").onclick = async () => {
    file = (await desktop.chooseVideo()) || file;
    if (file) { $("file").textContent = file; $("url").value = ""; }
  };
  $("url").oninput = () => { if (file) { file = ""; $("file").textContent = "No file chosen"; } };
  if ($("length")) $("length").onchange = () => { $("other").hidden = Boolean($("length").value); };
  if ($("by")) $("by").onchange = () => { $("part").hidden = $("by").value === "chapters"; };
  root.querySelector("#url-video-form").onsubmit = async (e) => {
    e.preventDefault();
    const title = $("title").value.trim(), url = $("url").value.trim();
    if (!url && !file) return showToast(mode === "regenerate" ? "Paste a YouTube link first." : "Paste a YouTube link or choose a file first.", true);
    const save = e.target.querySelector("[type=submit]");
    save.disabled = true;
    try {
      if (mode === "regenerate") {
        await api("/api/regenerate", { method: "POST", body: JSON.stringify({ title, source_url: url }) });
      } else {
        const body = mode === "short"
          ? { mode: "topics", seconds: Number($("length").value || $("seconds").value), count: Number($("count").value) }
          : { mode: $("by").value, seconds: Math.round(Number($("minutes").value) * 60) || 600 };
        await api("/api/shorts", { method: "POST", body: JSON.stringify({ title, youtube_url: url, file_path: file, ...body }) });
      }
      showToast("Started. Every finished video appears in the Content library.");
      navigate("library");
    } catch (err) {
      showToast(err.message, true);
      save.disabled = false;
    }
  };
}

// Facecam page: how many B-roll / image cutaways are planned and attached for this recording.
async function renderCutawaysCard(el, id) {
  let sc;
  try {
    sc = await api(`/api/scripts/${id}/scenes`);
  } catch (err) {
    if (el?.isConnected) el.innerHTML = `<p class="hint">${esc(err.message)}</p>`;
    return;
  }
  if (!el?.isConnected) return;
  const n = sc.missing.length;
  el.innerHTML = `
    <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
      <div style="min-width:0;flex:1;">
        <h3 class="card-title" style="display:flex;align-items:center;gap:8px;margin-bottom:4px;">${icon("film")}Cutaways for this recording</h3>
        <p class="hint">${sc.scenes.length
          ? `${sc.attached} attached · ${n} line${n === 1 ? "" : "s"} still need${n === 1 ? "s" : ""} a file. B-roll and images cover your recording while you say that line.`
          : "Write the script first, then plan B-roll and images for it."}</p>
      </div>
      <button type="button" class="btn btn-secondary btn-sm" id="rec-plan-cutaways">${icon("image", 14)}Plan B-roll &amp; images</button>
    </div>`;
  el.querySelector("#rec-plan-cutaways").onclick = () => {
    state.tabs[`script-${id}`] = "creating";
    navigate("script-detail", { scriptId: id });
  };
}

// Sends a take (or a video the user already has) to be edited: pauses cut, captions, cutaways, music.
async function uploadTake(id, blob, name, cuts = null) {
  const form = new FormData();
  form.append("video", blob, name);
  if (cuts) form.append("cuts", JSON.stringify(cuts));
  await api(`/api/record/${id}/upload`, { method: "POST", body: form });
  state.unsavedRecording = false;
  showToast("Got it. Editing your video now");
  navigate("pipeline");
}

// ---------- Optional edit page ("director" in code): format, look, voice, music and files of one video ----------
async function renderDirector(root) {
  const id = state.activeDirectorId;
  const base = `/api/director/${id}`;
  const busy = (msg) => { root.innerHTML = `<div class="empty-state" role="status">${emptyIcon("film")}<h3>${esc(msg)}</h3><p class="hint">This can take about a minute with a local AI model.</p></div>`; };
  let data = await api(base);
  if (!data.brief.directed) {
    busy("Reading your script…");
    data = await api(`${base}/prepare`, { method: "POST" });
  }
  if (state.directorPrefer && !data.brief.format) {
    busy("Planning your shoot…");
    data = await api(`${base}/choose`, { method: "POST", body: JSON.stringify({ format: state.directorPrefer }) });
  }
  state.directorPrefer = "";
  if (root.isConnected) drawDirector(root, base, data, busy);
}

function drawDirector(root, base, { script, brief: b }, busy) {
  const id = script.id;
  setCrumb({ title: script.title });
  const option = (key, ic, title, points) => `
    <button type="button" class="start-card director-option ${b.format === key ? "active" : ""}" data-format="${key}" aria-pressed="${b.format === key}">
      <span class="start-icon">${icon(ic, 22)}</span>
      <strong>${title} ${b.recommended === key ? `<span class="badge badge-green">Suggested</span>` : ""}</strong>
      <span class="hint">${points}</span>
      ${b.recommended === key ? `<span class="director-reason">${esc(b.reason)}</span>` : ""}
    </button>`;
  const looks = [...b.looks].sort((x, y) => y.fits - x.fits);
  root.innerHTML = `
    <div class="page-header">
      <div style="min-width:0;flex:1;"><h1 class="page-title">${esc(script.title)}</h1><p class="page-subtitle tabular-nums">${script.word_count} words · about ${script.estimated_seconds}s · Tone: ${esc(b.tone)}</p></div>
    </div>
    <details class="card director-script" ${b.format ? "" : "open"}>
      <summary>Script</summary>
      <div class="director-script-body">
        <textarea id="dir-script" rows="8" aria-label="Script">${esc(script.script_text)}</textarea>
        <button type="button" class="btn btn-secondary btn-sm" id="dir-save">Save script and plan again</button>
      </div>
    </details>
    ${script.output_path ? `
      <details class="card director-script">
        <summary>Your video now${script.source_type === "facecam_recording" ? " · facecam" : " · AI video"}</summary>
        <div class="director-script-body">
          <video controls preload="metadata" src="file://${encodeURI(script.output_path)}" style="width:100%;max-height:360px;border-radius:10px;background:#000;"></video>
          <p class="hint">Choose below how to make it. Making it again replaces this video.</p>
        </div>
      </details>` : ""}
    <h2 class="section-title director-q">How do you want to make it?</h2>
    <div class="director-options">
      ${option("ai_video", "sparkles", "AI video", "AI voice, graphics and music. You only check the files and press Make.")}
      ${option("facecam", "mic", "Facecam", "You read the script like a teleprompter. The app tells you the pose, then edits it.")}
    </div>
    ${b.stale ? `<div class="notice notice-row"><span>The script changed after this plan.</span><button type="button" class="btn btn-secondary btn-sm" data-format="${b.format}">Plan again</button></div>` : ""}
    ${!b.format ? "" : `
      ${b.format === "ai_video" ? `
        <div class="card card-pad">
          <h2 class="card-title">Look</h2>
          <p class="hint">Picked for this topic, and different from your last videos.</p>
          <div class="look-grid" role="group" aria-label="Look">${looks.map((l) => `
            <button type="button" class="look ${l.key === b.look ? "active" : ""}" data-look="${l.key}" aria-pressed="${l.key === b.look}">
              <span class="look-swatch" style="background:linear-gradient(160deg,${l.bg[0]},${l.bg[1]});color:${l.accent}">Aa</span><span>${esc(l.label)}</span>
            </button>`).join("")}</div>
          <div class="field" style="margin-top:14px;max-width:420px;"><label class="field-label" for="dir-style">Style</label>
            <select id="dir-style">${Object.keys(b.styles).map((k) => `<option value="${k}" ${k === b.style ? "selected" : ""}>${esc(k.replace(/_/g, " "))}</option>`).join("")}</select></div>
        </div>
        <div class="card card-pad"><h2 class="card-title" style="margin-bottom:10px;">Voice</h2><div id="dir-voice"><p class="hint">Loading…</p></div></div>` : `
        <div class="card card-pad">
          <h2 class="card-title">Your directions</h2>
          <p class="hint">You will see these on the teleprompter too. Before you start: face a window or lamp, camera at eye level, quiet room.</p>
          <ol class="shot-list">${b.lines.map((l) => `<li><strong>${esc(l.text)}</strong><span>${icon("user", 14)}${esc(l.pose)}</span><span>${icon("mic", 14)}${esc(l.voice)}</span></li>`).join("")}</ol>
        </div>`}
      <div class="card card-pad">
        <h2 class="card-title">Background music</h2>
        ${b.music.length ? `
          <select id="dir-music" aria-label="Background music" style="max-width:420px;margin-top:10px;">
            ${b.music_id === null ? `<option value="" selected>Automatic, from your library</option>` : ""}
            ${b.music.map((m) => `<option value="${m.id}" ${m.id === b.music_id ? "selected" : ""}>${esc(m.title)}</option>`).join("")}
            <option value="0" ${b.music_id === 0 ? "selected" : ""}>No music</option>
          </select>
          ${b.music_rights_ok ? "" : `<div class="notice notice-row" style="margin-top:10px;"><span>Do you own this track or have a licence for it? The copyright check stops the video until you confirm.</span><button type="button" class="btn btn-secondary btn-sm" id="dir-rights">Yes, I have the rights</button></div>`}`
        : `<div class="notice-row" style="margin-top:8px;"><span class="hint">Your library has no music, so the video will have none.</span><button type="button" class="btn btn-secondary btn-sm" data-go="assets">${icon("upload", 14)}Add music</button></div>`}
      </div>
      <div class="card card-pad">
        <h2 class="card-title">Pictures and clips</h2>
        <p class="hint" style="margin-bottom:10px;">Matching files from your library are already selected. Missing files are optional: ${b.format === "ai_video" ? "those lines get animated graphics" : "you stay on screen for those lines"}.</p>
        <div id="sd-scenes-body"><p class="hint">Loading…</p></div>
      </div>
      <div class="director-bar">
        ${b.format === "ai_video"
          ? `<button type="button" class="btn" id="dir-make">${icon("play")}${script.output_path ? "Make it again" : "Make my video"}</button>`
          : `<button type="button" class="btn" data-go="record-session" data-go-opts='{"recordId":${id}}'>${icon("mic")}Open teleprompter</button>
             <button type="button" class="btn btn-secondary" id="dir-have">${icon("upload")}I already have the video</button>
             <input type="file" id="dir-file" accept="video/*" hidden />`}
        <span class="hint">Next: copyright check, then you approve. Nothing goes to YouTube before that.</span>
      </div>`}`;

  // Runs a change and redraws; on failure the page stays as it was.
  const act = async (msg, fn) => {
    if (msg) busy(msg);
    let next = { script, brief: b };
    try { next = await fn(); } catch (err) { showToast(err.message, true); }
    if (root.isConnected) drawDirector(root, base, next, busy);
  };
  const patch = (body) => act("", () => api(base, { method: "PATCH", body: JSON.stringify(body) }));
  root.querySelectorAll("[data-format]").forEach((el) => {
    el.onclick = () => {
      if (el.dataset.format === b.format && !b.stale) return;
      if (b.format && el.dataset.format !== b.format && script.output_path && !confirm("Change the format? The video made so far will be replaced.")) return;
      act("Planning your video…", () => api(`${base}/choose`, { method: "POST", body: JSON.stringify({ format: el.dataset.format }) }));
    };
  });
  root.querySelector("#dir-save").onclick = () => {
    const script_text = root.querySelector("#dir-script").value.trim();
    if (!script_text) return showToast("The script is empty.", true);
    act("Reading your script…", async () => {
      await api(`/api/scripts/${id}`, { method: "PATCH", body: JSON.stringify({ script_text }) });
      return api(`${base}/prepare`, { method: "POST" });
    });
  };
  if (!b.format) return;
  renderScenesCard(root, script, `director-${id}`);
  root.querySelectorAll("[data-look]").forEach((el) => { el.onclick = () => patch({ look: el.dataset.look }); });
  const onChange = (sel, key) => { const el = root.querySelector(sel); if (el) el.onchange = () => patch({ [key]: key === "music_id" ? Number(el.value) : el.value }); };
  onChange("#dir-style", "style");
  onChange("#dir-music", "music_id");
  const rights = root.querySelector("#dir-rights");
  if (rights) rights.onclick = () => act("", async () => {
    await api(`/api/assets/${b.music_id}`, { method: "PATCH", body: JSON.stringify({ rights_confirmed: true }) });
    return api(base);
  });
  if (b.format === "ai_video") {
    renderVoicePlan(root.querySelector("#dir-voice"), script.script_text);
    const make = root.querySelector("#dir-make");
    make.onclick = async () => {
      make.disabled = true;
      try {
        await api(`${base}/make`, { method: "POST" });
        showToast("Making your video");
        navigate("pipeline");
      } catch (err) { showToast(err.message, true); make.disabled = false; }
    };
    return;
  }
  const have = root.querySelector("#dir-have"), file = root.querySelector("#dir-file");
  have.onclick = () => file.click();
  file.onchange = async () => {
    const video = file.files[0];
    file.value = "";
    if (!video) return;
    have.disabled = true;
    have.textContent = "Uploading…";
    try { await uploadTake(id, video, video.name); } catch (err) {
      showToast(err.message, true);
      have.disabled = false;
      have.textContent = "I already have the video";
    }
  };
}

async function renderRecordSession(root) {
  const { asset, lines, voice_language } = await api(`/api/record/${state.activeRecordId}`);
  if (root.isConnected) setCrumb({ title: asset.title });
  root.innerHTML = `
    <div class="page-header">
      <div style="min-width:0;flex:1;"><h1 class="page-title">${esc(asset.title)}</h1><p class="page-subtitle">Say the blue words. They turn green when the app hears them.</p></div>
    </div>
    <div class="split">
      <div class="card card-pad" style="text-align:center;">
        <div class="recorder-stage">
          <video id="rec-preview" autoplay muted playsinline></video>
          <div class="teleprompter">
            <div class="tp-cue" id="tp-cue"></div>
            <div class="tp-lines" id="rec-text"></div>
            <div class="tp-count" id="tp-count" hidden></div>
            <div class="tp-bar"><i id="tp-bar"></i></div>
          </div>
        </div>
        <div style="display:flex;gap:8px;justify-content:center;margin-top:14px;flex-wrap:wrap;">
          <button class="btn btn-secondary" id="btn-cam">Enable camera &amp; mic</button>
          <button class="btn btn-danger" id="btn-rec-start" disabled>Start recording</button>
          <button class="btn btn-secondary" id="btn-rec-stop" disabled>Stop</button>
        </div>
        <p class="hint" id="rec-status" role="status" style="margin-top:10px;"></p>
      </div>
      <div class="card card-pad">
        <h3 class="card-title" style="margin-bottom:12px;">Teleprompter</h3>
        <div class="field" style="margin-bottom:14px;"><label class="field-label" for="rec-voice">Follow my voice</label>
          <select id="rec-voice">${[["hi", "Hindi / Hinglish"], ["gu", "Gujarati"], ["en", "English"], ["", "Off: move lines on a timer"]].map(([v, l]) => `<option value="${v}" ${v === voice_language ? "selected" : ""}>${l}</option>`).join("")}</select>
          <span class="hint">Pick the language you speak. Your voice stays on this computer.</span></div>
        <div class="tp-controls">
          <button type="button" class="btn btn-secondary btn-sm" id="tp-prev">Previous line</button>
          <button type="button" class="btn btn-secondary btn-sm" id="tp-pause">Pause lines</button>
          <button type="button" class="btn btn-secondary btn-sm" id="tp-next">Next line</button>
        </div>
        <p class="hint" style="margin:6px 0 14px;">Keys: arrow down = next line, arrow up = go back, P = pause the timer. Made a mistake? Stop and record again; only the take you choose is used.</p>
        <div class="field" id="rec-speed-field" style="margin-bottom:12px;"><label class="field-label" for="rec-speed"><span>Reading speed</span><span class="hint" id="rec-wpm"></span></label><input id="rec-speed" type="range" min="80" max="220" step="10" value="140" /></div>
        <div class="field" style="margin-bottom:14px;"><label class="field-label" for="rec-font">Font size</label><input id="rec-font" type="range" min="16" max="38" value="26" /></div>
        <video id="rec-playback" controls style="display:none;width:100%;border-radius:8px;margin-bottom:12px;background:#000;"></video>
        <div id="rec-cuts"></div>
        <div id="rec-alert" role="alert"></div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button class="btn" id="btn-rec-upload" style="display:none;">Use this take</button>
          <button class="btn btn-secondary" id="btn-rec-save" style="display:none;">Save a copy</button>
        </div>
      </div>
    </div>
    <div class="card card-pad" id="rec-cutaways" style="margin-top:20px;"><p class="hint">Loading cutaways…</p></div>
  `;
  renderCutawaysCard(document.getElementById("rec-cutaways"), asset.id);

  // Line-by-line prompter. It follows the voice word by word, or moves on a timer when that is off.
  let voice = null; // {pos, moveTo, stop()} while a take is followed
  const lineStart = [0];
  lines.forEach((l) => lineStart.push(lineStart.at(-1) + l.text.split(/\s+/).filter(Boolean).length));
  const voiceEl = document.getElementById("rec-voice");
  let line = 0, lineTimer = null, countTimer = null, running = false, paused = false;
  const cueEl = document.getElementById("tp-cue"), barEl = document.getElementById("tp-bar"), countEl = document.getElementById("tp-count");
  const speedEl = document.getElementById("rec-speed"), wpmEl = document.getElementById("rec-wpm"), pauseBtn = document.getElementById("tp-pause");
  const lineMs = () => Math.max(1200, (lines[line].text.split(/\s+/).length / Number(speedEl.value)) * 60000 + 500);
  const showLine = (n) => {
    line = Math.max(0, Math.min(lines.length - 1, n));
    const l = lines[line];
    cueEl.innerHTML = `<b>${esc(l.pose)}</b><span>${esc(l.voice)}</span>`;
    const said = (voice ? voice.pos : lineStart[line]) - lineStart[line];
    const words = l.text.split(/\s+/).filter(Boolean).map((w, i) => `<span class="${i < said ? "tp-said" : i < said + 4 ? "tp-say" : ""}">${esc(w)}</span>`).join(" ");
    textEl.innerHTML = `<p class="tp-now">${voiceEl.value ? words : esc(l.text)}</p>${lines[line + 1] ? `<p class="tp-next">${esc(lines[line + 1].text)}</p>` : ""}`;
    clearTimeout(lineTimer);
    barEl.style.transition = "none";
    barEl.style.width = "0";
    if (voice) barEl.style.width = `${(voice.pos / lineStart.at(-1)) * 100}%`;
    if (!running || paused || voice) return;
    const ms = lineMs();
    void barEl.offsetWidth; // restart the progress bar
    barEl.style.transition = `width ${ms}ms linear`;
    barEl.style.width = "100%";
    if (line < lines.length - 1) lineTimer = setTimeout(() => showLine(line + 1), ms);
  };
  const setPaused = (on) => { paused = on; pauseBtn.textContent = on ? "Continue lines" : "Pause lines"; showLine(line); };
  const stopLines = () => { running = false; voice = null; clearTimeout(lineTimer); clearInterval(countTimer); countEl.hidden = true; };
  const moveLine = (step) => {
    const to = Math.max(0, Math.min(lines.length - 1, line + step));
    if (voice) voice.pos = voice.moveTo = lineStart[to];
    showLine(to);
  };
  document.getElementById("tp-prev").onclick = () => moveLine(-1);
  document.getElementById("tp-next").onclick = () => moveLine(1);
  pauseBtn.onclick = () => setPaused(!paused);
  const onKey = (e) => {
    if (!root.isConnected) return document.removeEventListener("keydown", onKey);
    if (e.target.matches?.("input, textarea, select")) return;
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (step) { e.preventDefault(); moveLine(step); } else if (!pauseBtn.disabled && e.key.toLowerCase() === "p" && !e.metaKey && !e.ctrlKey) setPaused(!paused);
  };
  document.addEventListener("keydown", onKey);

  let stream, recorder, chunks = [], playbackUrl = null;
  const revokePlayback = () => {
    if (playbackUrl) {
      URL.revokeObjectURL(playbackUrl);
      playbackUrl = null;
    }
  };
  const preview = document.getElementById("rec-preview");
  const textEl = document.getElementById("rec-text");
  const statusEl = document.getElementById("rec-status");
  const playback = document.getElementById("rec-playback");
  const btnCam = document.getElementById("btn-cam");
  const btnStart = document.getElementById("btn-rec-start");
  const btnStop = document.getElementById("btn-rec-stop");
  const btnUpload = document.getElementById("btn-rec-upload");
  const btnSave = document.getElementById("btn-rec-save");
  const alertEl = document.getElementById("rec-alert");
  btnSave.onclick = () => {
    const link = document.createElement("a");
    link.href = playbackUrl;
    link.download = "recording.webm";
    link.click();
  };

  // Get the voice model ready while the camera is on. A failure only means the timer moves the lines.
  let ready = null;
  const setVoice = (language) => {
    voiceEl.value = language;
    pauseBtn.disabled = Boolean(language); // these two belong to the timer
    document.getElementById("rec-speed-field").hidden = Boolean(language);
    showLine(line);
  };
  const prepareVoice = async () => {
    const language = voiceEl.value;
    setVoice(language);
    if (!stream) return;
    btnStart.disabled = true;
    const mine = ready = (async () => {
      if (!language) return;
      statusEl.textContent = "Getting voice following ready. The first time, it downloads a voice model (36 to 103 MB).";
      await api(`/api/record/${asset.id}/listen/start`, { method: "POST", body: JSON.stringify({ language }) });
    })();
    let message = "Camera & mic ready.";
    try { await mine; } catch (err) {
      if (mine !== ready) return;
      setVoice("");
      message = `${err.message} Lines will move on a timer.`;
    }
    if (mine !== ready || !stream) return; // the language changed, or the camera is off again
    btnStart.disabled = false;
    statusEl.textContent = message;
  };
  voiceEl.onchange = prepareVoice;
  prepareVoice();

  // Streams the take's audio to the local backend and turns the words green.
  const followVoice = (startedAt) => {
    const ctx = new AudioContext({ sampleRate: 16000 });
    const source = ctx.createMediaStreamSource(stream);
    // shortcut: ScriptProcessor is deprecated but needs no worker file; move to AudioWorklet if Chromium drops it.
    const tap = ctx.createScriptProcessor(2048, 1, 1);
    const me = { pos: 0, moveTo: null };
    let queue = [], queueAt = 0, base = null, sending = null, failed = false;
    const send = async () => {
      while (queue.length && !failed) {
        const body = new Blob(queue), at = queueAt, moveTo = me.moveTo;
        queue = [];
        me.moveTo = null;
        try {
          const r = await api(`/api/record/${asset.id}/listen?at=${at.toFixed(3)}${moveTo === null ? "" : `&move_to=${moveTo}`}`, { method: "POST", body, headers: { "Content-Type": "application/octet-stream" } });
          if (voice !== me) continue; // stopped: only the cuts still need the audio
          if (me.moveTo === null && r.pos !== me.pos) {
            me.pos = r.pos;
            showLine(lineStart.findLastIndex((n) => n <= r.pos));
          }
          statusEl.textContent = me.pos >= lineStart.at(-1) ? "All lines are done. Press Stop."
            : r.silent_s >= 1.2 && me.pos ? "Paused. This gap will be cut. Go on from the blue words." : "Recording. Say the blue words.";
        } catch (err) {
          failed = true;
          if (voice !== me) return;
          voice = null;
          pauseBtn.disabled = false;
          statusEl.textContent = `Voice following stopped: ${err.message} Still recording; lines now move on a timer.`;
          showLine(line);
        }
      }
    };
    tap.onaudioprocess = (e) => {
      const input = e.inputBuffer.getChannelData(0);
      if (base === null) base = (performance.now() - startedAt) / 1000 - input.length / ctx.sampleRate - e.playbackTime;
      if (!queue.length) queueAt = base + e.playbackTime;
      queue.push(Int16Array.from(input, (v) => Math.max(-1, Math.min(1, v)) * 32767));
      if (!sending) sending = send().finally(() => { sending = null; });
    };
    source.connect(tap);
    tap.connect(ctx.destination); // it only runs when connected; it outputs silence
    // Ends the take and returns the pauses to cut, or null when they are not known.
    me.stop = async () => {
      source.disconnect();
      tap.disconnect();
      ctx.close();
      await sending;
      await send();
      if (failed) return null;
      const { cuts } = await api(`/api/record/${asset.id}/listen/finish`, { method: "POST" });
      return cuts.length ? cuts : null;
    };
    return me;
  };

  const cutsEl = document.getElementById("rec-cuts");
  const showCuts = (cuts) => {
    cutsEl.innerHTML = !cuts ? "" : `<fieldset class="rec-cuts"><legend>Pauses to cut</legend>
      <p class="hint">Untick a pause to keep it. Press the time to watch it.</p>
      ${cuts.map((c, i) => `<div><label><input type="checkbox" data-cut="${i}" checked /> ${(c.end - c.start).toFixed(1)} s ${c.after ? `after “${esc(c.after)}”` : "before you start"}</label>
        <button type="button" class="btn btn-secondary btn-sm" data-cut-play="${c.start}" aria-label="Watch the pause at ${fmtDuration(Math.floor(c.start))}">${fmtDuration(Math.floor(c.start))}</button></div>`).join("")}</fieldset>`;
    cutsEl.querySelectorAll("[data-cut-play]").forEach((el) => {
      el.onclick = () => { playback.currentTime = Math.max(0, Number(el.dataset.cutPlay) - 1); playback.play(); };
    });
  };

  // Stops every camera/mic track so the green camera light really turns off.
  const stopCamera = () => {
    if (recorder && recorder.state === "recording") recorder.stop();
    stopLines();
    voiceEl.disabled = false;
    if (stream) stream.getTracks().forEach((t) => t.stop());
    stream = null;
    preview.srcObject = null;
    btnCam.textContent = "Enable camera & mic";
    btnStart.disabled = true;
    btnStop.disabled = true;
  };
  state.stopCamera = () => { stopCamera(); revokePlayback(); };

  document.getElementById("rec-font").oninput = (e) => { textEl.style.fontSize = `${e.target.value}px`; };
  speedEl.oninput = () => { wpmEl.textContent = `${speedEl.value} words a minute`; };
  speedEl.oninput();
  btnCam.onclick = async () => {
    if (stream) {
      stopCamera();
      statusEl.textContent = "Camera is off.";
      return;
    }
    try {
      // Ask for HD: the default 640x480 leaves a 270 px wide strip once cropped to 9:16.
      stream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 1920 }, height: { ideal: 1080 }, frameRate: { ideal: 30 } },
        audio: true,
      });
      preview.srcObject = stream;
      btnCam.textContent = "Turn off camera";
      await prepareVoice();
    } catch (err) {
      statusEl.textContent = `Camera error: ${err.message}`;
    }
  };
  const startTake = async () => {
    try { await ready; } catch (_) { setVoice(""); } // follow this take on the timer
    if (!stream) return;
    chunks = [];
    let cuts = Promise.resolve(null);
    recorder = new MediaRecorder(stream, { mimeType: "video/webm;codecs=vp8,opus", videoBitsPerSecond: 8_000_000 });
    recorder.ondataavailable = (e) => { if (e.data.size > 0) chunks.push(e.data); };
    recorder.onstop = () => {
      const blob = new Blob(chunks, { type: "video/webm" });
      revokePlayback();
      playbackUrl = URL.createObjectURL(blob);
      playback.src = playbackUrl;
      playback.style.display = "block";
      btnUpload.style.display = "inline-flex";
      btnUpload.disabled = false;
      cuts = (following ? following.stop() : cuts).catch(() => null); // unknown: the edit finds the silences itself
      cuts.then((found) => { if (playback.src === playbackUrl) showCuts(found); });
      btnUpload.onclick = async () => {
        btnUpload.disabled = true;
        btnUpload.textContent = "Uploading…";
        alertEl.innerHTML = "";
        stopCamera();
        try {
          const found = await cuts;
          await uploadTake(asset.id, blob, "recording.webm", found && found.filter((_, i) => cutsEl.querySelector(`[data-cut="${i}"]`)?.checked).map((c) => [c.start, c.end]));
        } catch (err) {
          alertEl.innerHTML = `<div class="notice bad">Upload failed: ${esc(err.message)} Your recording is still here. Try again, or save a copy first.</div>`;
          btnSave.style.display = "inline-flex";
          btnUpload.disabled = false;
          btnUpload.textContent = "Try upload again";
        }
      };
    };
    let following = null;
    recorder.onstart = () => {
      if (!voiceEl.value || !running) return;
      following = voice = followVoice(performance.now());
      showLine(0);
    };
    recorder.start();
    state.unsavedRecording = true;
    running = true;
    paused = false;
    setPaused(false);
    btnStop.disabled = false;
    statusEl.textContent = "Recording. Press Stop after the last line.";
  };
  btnStart.onclick = () => {
    btnStart.disabled = true;
    voiceEl.disabled = true;
    showCuts(null);
    if (voiceEl.value) {
      ready = api(`/api/record/${asset.id}/listen/start`, { method: "POST", body: JSON.stringify({ language: voiceEl.value }) });
      ready.catch(() => {}); // startTake handles it
    }
    showLine(0);
    let n = 3;
    countEl.hidden = false;
    countEl.textContent = n;
    statusEl.textContent = "Get ready. Look at the camera.";
    countTimer = setInterval(() => {
      n -= 1;
      countEl.textContent = n;
      if (n > 0) return;
      clearInterval(countTimer);
      countEl.hidden = true;
      startTake();
    }, 1000);
  };
  btnStop.onclick = () => {
    recorder.stop();
    stopLines();
    showLine(0);
    btnStop.disabled = true;
    btnStart.disabled = false;
    voiceEl.disabled = false;
    statusEl.textContent = "Stopped. Watch it on the right. Use this take, or record again. The camera stays on until you press Turn off camera or leave this page.";
  };
}

async function renderSettings(root) {
  const s = await api("/api/settings");
  const cloud = [
    { label: "Choose a cloud model...", value: "" },
    { label: "OpenAI — gpt-4o-mini", value: "gpt-4o-mini" },
    { label: "Claude — claude-3-5-haiku-20241022", value: "claude-3-5-haiku-20241022" },
    { label: "Gemini — gemini/gemini-2.0-flash", value: "gemini/gemini-2.0-flash" },
  ];
  const savedKeys = [
    ["openai_api_key", "OpenAI key", s.has_openai_key], ["anthropic_api_key", "Anthropic key", s.has_anthropic_key],
    ["gemini_api_key", "Gemini key", s.has_gemini_key], ["elevenlabs_api_key", "ElevenLabs key", s.has_elevenlabs_key],
    ["pexels_api_key", "Pexels key", s.has_pexels_key], ["pixabay_api_key", "Pixabay key", s.has_pixabay_key],
    ["google_client_secret", "Google client secret", s.has_google_client_secret],
  ].filter(([, , saved]) => saved);

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Settings</h1>
        <p class="page-subtitle">Everything runs on your Mac. Nothing is uploaded unless you add a cloud key.</p>
      </div>
      <div class="page-actions"><button class="btn btn-secondary" id="btn-continue-local">Continue to Studio</button></div>
    </div>

    <div class="card" id="sys-card"></div>
    <div class="card" id="ai-card"></div>
    <div class="card card-pad" id="voice-card"></div>
    ${reconnectHtml()}
    <div class="card card-pad" id="yt-card"></div>

    <div class="card card-pad">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
        <div>
          <h2 class="card-title" style="margin-bottom:4px;">Channel strategy</h2>
          <p class="hint">Audience, goals, voice, competitors.</p>
        </div>
        <button type="button" class="btn btn-secondary btn-sm" data-go="strategy">Open Strategy</button>
      </div>
    </div>

    <div class="card card-pad" id="folder-card">
      <h2 class="card-title" style="margin-bottom:4px;">Files folder</h2>
      <p class="hint" style="margin-bottom:12px;">Recordings, videos and scripts are saved here, so you can find them in Finder.</p>
      <div class="path-box">
        <code title="${esc(s.workspace_dir)}">${esc(s.workspace_dir)}</code>
        <button type="button" class="btn btn-secondary btn-sm" id="btn-change-folder">Change</button>
        <button type="button" class="btn btn-secondary btn-sm" id="btn-open-folder">Open</button>
      </div>
    </div>

    <div class="card card-pad" id="db-card"></div>
    <div class="card card-pad" id="pack-card"></div>

    <details class="card" id="adv-card">
      <summary>Advanced: cloud AI keys, Ollama address, FFmpeg, HyperFrames</summary>
      <form class="card-body form" id="settings-form">
        <div class="field">
          <label class="field-label">Pick a cloud model (optional)</label>
          <select id="llm-preset">
            ${cloud.map((c) => `<option value="${esc(c.value)}" ${s.llm_model === c.value ? "selected" : ""}>${esc(c.label)}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label class="field-label"><span>Active model (LiteLLM name)</span><span class="hint">Set automatically when you pick a local model above</span></label>
          <input type="text" name="llm_model" id="llm-model-input" value="${esc(s.llm_model)}" placeholder="e.g. ollama/qwen2.5:3b" />
        </div>
        <div class="grid-3" style="margin-bottom:0;">
          <div class="field"><label class="field-label">OpenAI key</label><input type="password" name="openai_api_key" placeholder="${s.has_openai_key ? "•••• saved" : "sk-..."}" /></div>
          <div class="field"><label class="field-label">Anthropic key</label><input type="password" name="anthropic_api_key" placeholder="${s.has_anthropic_key ? "•••• saved" : "sk-ant-..."}" /></div>
          <div class="field"><label class="field-label">Gemini key</label><input type="password" name="gemini_api_key" placeholder="${s.has_gemini_key ? "•••• saved" : "AIza..."}" /></div>
        </div>
        <p class="hint">Narration uses free Microsoft Edge voices by default. ElevenLabs and OpenAI keys are optional upgrades; everything falls back to local if unset.</p>
        <div class="grid-2" style="margin-bottom:0;">
          <div class="field"><label class="field-label">ElevenLabs key</label><input type="password" name="elevenlabs_api_key" placeholder="${s.has_elevenlabs_key ? "•••• saved" : "xi-..."}" /></div>
          <div class="field"><label class="field-label">ElevenLabs voice ID</label><input type="text" name="elevenlabs_voice_id" value="${esc(s.elevenlabs_voice_id)}" /></div>
        </div>
        <div class="grid-2" style="margin-bottom:0;">
          <div class="field"><label class="field-label" for="set-pexels"><span>Pexels key</span><span class="hint">Free stock footage for full videos</span></label><input type="password" id="set-pexels" name="pexels_api_key" placeholder="${s.has_pexels_key ? "•••• saved" : "Optional"}" /></div>
          <div class="field"><label class="field-label" for="set-pixabay"><span>Pixabay key</span><span class="hint">Used when Pexels has nothing</span></label><input type="password" id="set-pixabay" name="pixabay_api_key" placeholder="${s.has_pixabay_key ? "•••• saved" : "Optional"}" /></div>
        </div>
        <div class="field">
          <label class="field-label"><span>Local fallback model</span><span class="hint">Used when the main model is a cloud model without a key, or fails</span></label>
          <input type="text" name="llm_fallback_model" value="${esc(s.llm_fallback_model)}" placeholder="auto: first installed Ollama model" />
        </div>
        <div class="grid-2" style="margin-bottom:0;">
          <div class="field"><label class="field-label">Ollama address</label><input type="text" name="ollama_api_base" value="${esc(s.ollama_api_base)}" placeholder="http://127.0.0.1:11434" /></div>
          <div class="field"><label class="field-label"><span>FFmpeg path</span><span class="hint">${s.ffmpeg_detected ? "Auto-detected" : "Not found"}</span></label><input type="text" name="ffmpeg_path" value="${esc(s.ffmpeg_path)}" placeholder="${esc(s.ffmpeg_detected || "/opt/homebrew/bin/ffmpeg")}" /></div>
        </div>
        <div class="field">
          <label class="field-label"><span>HyperFrames folder</span><span class="hint">${s.hyperframes_detected ? "Found" : "Not found. Needed to render AI Shorts"}</span></label>
          <input type="text" name="hyperframes_dir" value="${esc(s.hyperframes_dir)}" placeholder="${esc(s.hyperframes_detected || "the folder where you ran: npm install hyperframes")}" />
        </div>
        <div class="grid-2" style="margin-bottom:0;">
          <div class="field"><label class="field-label" for="set-whisper"><span>Speech recognition</span><span class="hint">Downloads once on first use</span></label><select id="set-whisper" name="whisper_model">${options(Object.entries(s.whisper_models), s.whisper_model)}</select></div>
          <div class="field"><label class="field-label" for="set-category">YouTube category for uploads</label><select id="set-category" name="youtube_category_id">${options(Object.entries(s.youtube_categories).map(([v, l]) => [v, esc(l)]), s.youtube_category_id)}</select></div>
        </div>
        ${savedKeys.length ? `<div class="field"><span class="field-label">Remove a saved key</span><div style="display:flex;gap:8px;flex-wrap:wrap;">${savedKeys.map(([name, label]) => `<button type="button" class="btn btn-secondary btn-sm" data-clear-key="${name}">Remove ${label}</button>`).join("")}</div></div>` : ""}
        <div><button type="submit" class="btn">Save settings</button></div>
      </form>
    </details>
  `;

  root.querySelectorAll("[data-clear-key]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm(`${b.textContent}? Features that need it stop working until you add a new one.`)) return;
    try {
      await api("/api/settings", { method: "POST", body: JSON.stringify({ clear_secrets: [b.dataset.clearKey] }) });
      await refreshBootstrap();
      showToast("Key removed");
      renderSettings(root);
    } catch (err) { showToast(err.message, true); }
  }));

  const modelInput = document.getElementById("llm-model-input");
  document.getElementById("llm-preset").onchange = (e) => { if (e.target.value) modelInput.value = e.target.value; };
  document.getElementById("btn-change-folder").onclick = () => chooseWorkspace(() => renderSettings(root));
  document.getElementById("btn-open-folder").onclick = () => desktop.openPath(s.workspace_dir);
  document.getElementById("settings-form").onsubmit = async (e) => {
    e.preventDefault();
    const payload = Object.fromEntries(new FormData(e.target).entries());
    payload.setup_dismissed = true;
    await api("/api/settings", { method: "POST", body: JSON.stringify(payload) });
    await refreshBootstrap();
    showToast("Settings saved");
    renderSettings(root);
  };
  document.getElementById("btn-continue-local").onclick = async () => {
    await api("/api/settings", { method: "POST", body: JSON.stringify({ setup_dismissed: true }) });
    await refreshBootstrap();
    navigate("dashboard");
  };

  renderLocalAi(document.getElementById("ai-card"), modelInput);
  renderVoicesCard(document.getElementById("voice-card"));
  renderDatabaseCard(document.getElementById("db-card"));
  renderSharePackCard(document.getElementById("pack-card"));
  const refreshStatus = () => renderStatus();
  state.refreshStatus = refreshStatus;
  refreshStatus();
}

// ---------- Strategy ----------
const EVIDENCE_BADGE = {
  "competitor-backed": "badge-blue",
  "trend-backed": "badge-amber",
  "own-channel-backed": "badge-green",
  "news-backed": "badge-amber",
};

function ideaRowsHtml(ideas) {
  if (!ideas.length) return `<p class="hint">No ideas yet. Click "Suggest topics for my niche".</p>`;
  return ideas.map((i) => `
    <div class="idea-row">
      <div style="flex:1;min-width:240px;">
        <div><strong>${esc(i.title)}</strong> <span class="badge ${EVIDENCE_BADGE[i.evidence_label] || ""}">${esc(i.evidence_label)}</span></div>
        <div class="hint">${esc(i.evidence_detail)}</div>
        <div class="hint tabular-nums">Score ${esc(i.score)} · <span class="badge">${esc(i.status)}</span></div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        ${i.status !== "approved" ? `<button type="button" class="btn btn-secondary btn-sm" data-idea-decide="${esc(i.id)}" data-status="approved">Approve</button>` : ""}
        <button type="button" class="btn btn-secondary btn-sm" data-idea-decide="${esc(i.id)}" data-status="rejected">Reject</button>
        <button type="button" class="btn btn-sm" data-idea-make="${esc(i.id)}">Is par video banao</button>
      </div>
    </div>`).join("");
}

function competitorPatternsHtml(c) {
  const list = (title, items) => (items || []).length
    ? `<div style="margin-bottom:12px;"><div class="field-label">${title}</div><ul class="hint" style="margin:4px 0 0;padding-left:18px;line-height:1.7;">${items.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>`
    : "";
  const p = c.patterns || {};
  const src = { ai: "AI", heuristic: "counted from titles" }[c.patterns_source];
  return `
    <p class="hint" style="margin-bottom:10px;">${src ? `Patterns: ${src}` : "No patterns yet"} · ${c.cached ? "cached" : "fresh"}. Thumbnails themselves are not analysed, only title text cues.</p>
    ${list("Title patterns", p.title_patterns)}${list("Hook phrasing", p.hook_phrasing)}${list("Packaging notes", p.packaging_notes)}
    ${(c.competitors || []).map((co) => `
      <div style="margin-top:12px;"><strong>${esc(co.title)}</strong>
        ${(co.top_videos || []).map((v) => `<div class="hint tabular-nums"><a href="#" data-open-url="${esc(v.watch_url)}">${esc(v.title)}</a> · ${fmtNum(Math.round(v.views_per_day || 0))} views/day</div>`).join("")}
      </div>`).join("")}`;
}

const DEFAULT_STRATEGY = {
  audience: "Indian retail traders and beginners (age 20-35) who want to learn Nifty/BankNifty options, intraday and algo trading. Some know a little Python or want to learn. They watch in Hinglish (Hindi + English).",
  goals: "10k subscribers in 6 months. Be known as the channel that teaches risk management and backtesting first. Post 3 Shorts and 1 long video every week.",
  voice_tone: "Calm, direct and practical. Simple Hinglish, short sentences. No hype or 'guaranteed profit' language. Talk about risk first, then the opportunity. The first line of every video is a hook.",
  boundaries: "stock tips, buy/sell calls, guaranteed returns, get rich quick, selling tips, paid group promotion, gambling",
};

async function renderStrategy(root) {
  const header = `<div class="page-header"><div><h1 class="page-title">Strategy</h1><p class="page-subtitle">Tell the studio who you make videos for, then get evidence-backed video ideas.</p></div></div>`;
  let data;
  try {
    data = await api("/api/strategy");
  } catch (err) {
    root.innerHTML = header + (/connect a youtube channel/i.test(err.message)
      ? `<div class="card card-pad"><div class="empty-state">
          <h3>Connect your YouTube channel first</h3>
          <p class="hint" style="margin:6px 0 14px;">Link a Google/YouTube account in Settings to set up your channel strategy.</p>
          <button type="button" class="btn btn-sm" data-go="settings">Open Settings</button>
        </div></div>`
      : `<div class="card card-pad"><div class="empty-state"><h3>Could not load strategy</h3><p class="hint">${esc(err.message)}</p></div></div>`);
    return;
  }
  const st = data.strategy || {};
  const chips = (list) => (list || []).length ? `<div class="chip-list">${list.map((t) => `<span class="keyword-chip">${esc(t)}</span>`).join("")}</div>` : "";
  const ta = (name, label, val, hint) => `<div class="field"><label class="field-label"><span>${label}</span>${hint ? `<span class="hint">${hint}</span>` : ""}</label><textarea name="${name}" rows="3">${esc(val)}</textarea></div>`;

  const stTabs = [
    { key: "setup", label: "Setup", done: data.onboarded },
    { key: "competitors", label: "Competitors", done: (st.competitors || []).length > 0 },
    { key: "ideas", label: "Ideas", done: false },
  ];
  const stActive = state.tabs.strategy || (data.onboarded ? "ideas" : "setup");
  root.innerHTML = header + tabBarHtml("strategy", stTabs, stActive) + tabPanelHtml("strategy", "setup", stActive,
    "Step 1. Tell the studio who your videos are for. Every idea and script uses this. Press Fill default example if you want a starting point.", `
    <div class="card card-pad" style="margin-bottom:20px;">
      <h2 class="card-title" style="margin-bottom:4px;">Channel strategy${data.onboarded ? "" : ` <span class="badge badge-amber">Not set up</span>`}</h2>
      <form class="form" id="strategy-form" style="margin-top:12px;">
        ${ta("audience", "Audience", st.audience)}
        ${ta("goals", "Goals", st.goals)}
        ${ta("voice_tone", "Voice &amp; tone", st.voice_tone)}
        ${ta("boundaries", "Boundaries: topics/styles to avoid", st.boundaries, "comma or newline separated")}
        <div class="field">
          <label class="field-label"><span>Competitor channels</span><span class="hint">3-5 channels as @handle, UC… id or URL, one per line (max 5)</span></label>
          <textarea name="competitors" rows="4">${esc((st.competitors || []).map((c) => c.id).join("\n"))}</textarea>
          <div id="strategy-competitor-chips">${chips((st.competitors || []).map((c) => c.title))}</div>
        </div>
        <fieldset class="plan-set"><legend class="field-label">Niches for news (up to 6)</legend>
          <div class="plan-row">${Object.entries(data.niche_options).map(([key, label]) => `<label><input type="checkbox" name="niche" value="${esc(key)}" ${(st.niches || []).includes(key) ? "checked" : ""} /> ${esc(label)}</label>`).join("")}</div>
          <span class="hint">This week's Google News for these niches is used for ideas and plans.</span></fieldset>
        <div class="field">
          <label class="field-label" for="st-feeds"><span>Your own news feeds</span><span class="hint">Optional. RSS links, one per line (max 5)</span></label>
          <textarea id="st-feeds" name="news_feeds" rows="2" placeholder="https://example.com/feed.xml">${esc((st.news_feeds || []).join("\n"))}</textarea>
        </div>
        <div class="field">
          <label class="field-label">Niche focus topics</label>
          ${chips(data.focus_topics) || `<span class="hint">None yet.</span>`}
          <span class="hint">Edited in Channel profile. <a href="#" data-go="channel-profile">Open Channel profile</a></span>
        </div>
        <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;">
          <button type="submit" class="btn" id="btn-strategy-save">Save strategy</button>
          <button type="button" class="btn btn-secondary" id="btn-strategy-example">Fill default example</button>
          <span class="hint">Fills the form with a trading-channel example. Edit it, then press Save. Add your own competitor channels.</span>
        </div>
      </form>
    </div>`) + tabPanelHtml("strategy", "competitors", stActive,
    "Step 2 (optional). See which titles and hooks work for the competitors you added in Setup.", `
    <div class="card card-pad" style="margin-bottom:20px;">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:10px;">
        <h2 class="card-title">Competitor patterns</h2>
        <button type="button" class="btn btn-secondary btn-sm" id="btn-scan-competitors">Scan competitors</button>
      </div>
      <div id="competitor-out"><p class="hint">Scan your competitors to see what titles and hooks work for them.</p></div>
    </div>`) + tabPanelHtml("strategy", "ideas", stActive,
    "Step 3. Ranked video ideas. The coloured label shows what backs each idea. Press Is par video banao to make one.", `
    <div class="card card-pad">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:10px;">
        <h2 class="card-title">Video ideas</h2>
        <button type="button" class="btn btn-sm" id="btn-suggest-topics">Suggest topics for my niche</button>
      </div>
      <div id="ideas-note"></div>
      <div id="ideas-list"><p class="hint">Loading...</p></div>
    </div>`);
  bindTabs(root, "strategy");

  const form = root.querySelector("#strategy-form");
  root.querySelector("#btn-strategy-example").onclick = () => {
    if (form.audience.value.trim() && !confirm("Replace what you have typed with the default example?")) return;
    for (const [k, v] of Object.entries(DEFAULT_STRATEGY)) form.elements[k].value = v;
  };
  form.onsubmit = async (e) => {
    e.preventDefault();
    const f = new FormData(form);
    const btn = root.querySelector("#btn-strategy-save");
    btn.disabled = true;
    try {
      const res = await api("/api/strategy", {
        method: "PUT",
        body: JSON.stringify({
          audience: f.get("audience"), goals: f.get("goals"), voice_tone: f.get("voice_tone"), boundaries: f.get("boundaries"),
          competitors: String(f.get("competitors")).split("\n").map((x) => x.trim()).filter(Boolean),
          niches: f.getAll("niche"), news_feeds: String(f.get("news_feeds")).split("\n").map((x) => x.trim()).filter(Boolean),
        }),
      });
      root.querySelector("#strategy-competitor-chips").innerHTML = chips(((res.strategy || {}).competitors || []).map((c) => c.title));
      showToast("Strategy saved");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  };

  const openLinks = (el) => el.querySelectorAll("[data-open-url]").forEach((a) => {
    a.onclick = (ev) => { ev.preventDefault(); desktop.openExternal(a.getAttribute("data-open-url")); };
  });
  const scanBtn = root.querySelector("#btn-scan-competitors");
  scanBtn.onclick = async () => {
    scanBtn.disabled = true;
    const out = root.querySelector("#competitor-out");
    out.innerHTML = `<p class="hint">Scanning competitors...</p>`;
    try {
      out.innerHTML = competitorPatternsHtml(await api("/api/strategy/competitors?refresh=true"));
      openLinks(out);
    } catch (err) {
      out.innerHTML = "";
      showToast(err.message, true);
    } finally {
      scanBtn.disabled = false;
    }
  };

  const listEl = root.querySelector("#ideas-list");
  const showIdeas = (ideas) => {
    listEl.innerHTML = ideaRowsHtml(ideas);
    listEl.querySelectorAll("[data-idea-decide]").forEach((b) => {
      b.onclick = async () => {
        b.disabled = true;
        try {
          await api(`/api/strategy/ideas/${b.getAttribute("data-idea-decide")}/decision`, { method: "POST", body: JSON.stringify({ status: b.getAttribute("data-status") }) });
          loadIdeas();
        } catch (err) { showToast(err.message, true); b.disabled = false; }
      };
    });
    listEl.querySelectorAll("[data-idea-make]").forEach((b) => {
      const idea = ideas.find((i) => String(i.id) === b.dataset.ideaMake);
      b.onclick = () => navigate("create", { topic: idea.title, ideaId: idea.id });
    });
  };
  const loadIdeas = async () => {
    try { showIdeas((await api("/api/strategy/ideas")).ideas || []); }
    catch (err) { listEl.innerHTML = `<p class="hint">${esc(err.message)}</p>`; }
  };
  loadIdeas();

  const sugBtn = root.querySelector("#btn-suggest-topics");
  sugBtn.onclick = async () => {
    sugBtn.disabled = true;
    sugBtn.textContent = "Thinking... (can take a couple of minutes)";
    try {
      const res = await api("/api/trends/suggest-topics", { method: "POST", body: JSON.stringify({ limit: 10, refresh: true }) });
      root.querySelector("#ideas-note").innerHTML = res.needs_onboarding
        ? `<div class="notice">Fill in the strategy form above (audience, goals, voice, competitors) to get better ideas.</div>` : "";
      showIdeas((res.ideas || []).filter((i) => i.status !== "rejected"));
    } catch (err) {
      showToast(err.message, true);
    } finally {
      sugBtn.disabled = false;
      sugBtn.textContent = "Suggest topics for my niche";
    }
  };
}

// ---------- Videos: every video, AI-made or your own, on the same six steps ----------
const PIPELINE_STEPS = ["research", "script", "production", "review", "publish", "learn"];
const STEP_NAMES = { research: "Research", script: "Script", production: "Video", review: "Review", publish: "Publish", learn: "Results" };
const PIPE_STATUS_CLS = {
  done: "status-done", published: "status-done", scheduled: "status-done",
  failed: "status-failed", blocked: "status-failed", running: "status-running", paused: "status-paused",
  ready: "status-queued", waiting: "status-queued", awaiting_choice: "status-queued", awaiting_approval: "status-queued", needs_review: "status-queued", ready_to_upload: "status-done",
};
const PIPE_CONFIRM = {
  approve: "Approve this video for publishing?\n\nThis lets the pipeline upload it to YouTube (visibility per the asset's setting, private by default).",
  cancel: "Cancel the stage that is running? You can press Retry later and it continues from the last finished step.",
  delete: "Delete this run from the list?\n\nThe video it made stays in your Content library.",
};
const PIPE_FILTERS = {
  all: ["All", () => true],
  needs_you: ["Aapka kaam baaki", (i) => i.needs_you],
  drafts: ["Drafts", (i) => i.status === "draft"],
  in_progress: ["In progress", (i) => ["ready", "running", "waiting", "paused"].includes(i.status) && !["learn", "done"].includes(i.stage)],
  published: ["Published", (i) => ["learn", "done"].includes(i.stage)],
};

// A running stage that is frozen shows as paused.
function pipelineStatusOf(run) {
  return run.status === "running" && run.job_status === "paused" ? "paused" : run.status;
}

function pipelineStatusHtml(status) {
  return `<span class="status-pill ${PIPE_STATUS_CLS[status] || ""}">${esc(String(status).replace(/_/g, " "))}</span>`;
}

function pipelineStepperHtml(stage, status) {
  const cur = PIPELINE_STEPS.indexOf(stage);
  return `<div class="stepper">${PIPELINE_STEPS.map((name, idx) => {
    const cls = stage === "done" || idx < cur ? "done" : idx === cur ? `current ${esc(status)}` : "";
    return `<span class="step-pill ${cls}">${STEP_NAMES[name]}</span>`;
  }).join("")}</div>`;
}

function lessonHtml(lesson, performance) {
  const cls = { over: "badge-green", on_par: "badge-blue", under: "badge-amber" }[performance] || "";
  return `<div class="lesson-box"><strong>Lesson</strong> ${performance ? `<span class="badge ${cls}">${esc(performance.replace(/_/g, " "))}</span>` : ""}<div>${esc(lesson)}</div></div>`;
}

// Approve / Retry / Pause / Resume / Cancel (and Delete run) for one run; handled by bindPipelineActions.
function pipelineActionsHtml(runId, stage, status, withDelete = true) {
  const b = (act, cls, ic, label) => `<button type="button" class="btn ${cls} btn-sm" data-pipe-act="${act}" data-id="${esc(runId)}">${icon(ic, 14)}${label}</button>`;
  return [
    stage === "review" && status === "awaiting_approval" ? b("approve", "", "check", "Approve for publishing") : "",
    ["failed", "blocked"].includes(status) ? b("retry", "btn-secondary", "refresh", "Retry") : "",
    ["running", "ready", "waiting"].includes(status) ? b("pause", "btn-secondary", "pause", "Pause") : "",
    status === "paused" ? b("resume", "btn-secondary", "play", "Resume") : "",
    status === "running" ? b("cancel", "btn-ghost-danger", "stop", "Cancel") : withDelete ? b("delete", "btn-ghost-danger", "trash", "Delete run") : "",
  ].join("");
}

// data-pipe-act buttons: run actions by run id, and "adopt" (let the pipeline finish your own video) by asset id.
function bindPipelineActions(el, after) {
  el.querySelectorAll("[data-pipe-act]").forEach((b) => {
    b.onclick = async () => {
      const act = b.dataset.pipeAct;
      if (PIPE_CONFIRM[act] && !confirm(PIPE_CONFIRM[act])) return;
      b.disabled = true;
      try {
        if (act === "adopt") {
          await api("/api/pipeline", { method: "POST", body: JSON.stringify({ asset_id: Number(b.dataset.id) }) });
          showToast("The pipeline is taking it from here");
        } else if (act === "delete") {
          await api(`/api/pipeline/${b.dataset.id}`, { method: "DELETE" });
        } else {
          await api(`/api/pipeline/${b.dataset.id}/${act}`, { method: "POST" });
        }
      } catch (err) { showToast(err.message, true); }
      after();
    };
  });
}

// Shorts made from a script, before they are on their way to YouTube.
function directable(i) {
  return i.asset_id && i.kind === "short" && !i.source_type.startsWith("youtube_url")
    && ["script", "production", "review"].includes(i.stage) && !["running", "ready", "paused"].includes(i.status);
}

function directorButton(id, label) {
  return `<button type="button" class="btn ${label.startsWith("Edit") ? "btn-secondary " : ""}btn-sm" data-go="director" data-go-opts='{"directorId":${Number(id)}}'>${icon("film", 14)}${label}</button>`;
}

function pipelineItemHtml(i) {
  const act = (name, ic, label, cls = "", size = 15) => `<button type="button" class="${cls}" data-row-act="${name}" data-id="${esc(i.asset_id)}">${icon(ic, size)}${label}</button>`;
  return `
    <div class="pipe-item ${i.needs_you ? "needs-you" : ""}">
      ${i.thumbnail_path
        ? `<img class="pipe-thumb" src="file://${esc(encodeURI(i.thumbnail_path))}" alt="" loading="lazy" />`
        : `<div class="pipe-thumb media-tile">${icon(i.mode === "auto" ? "sparkles" : "film", 22)}</div>`}
      <div class="pipe-main">
        <div class="pipe-head">
          ${i.asset_id
            ? `<button type="button" class="pipe-title link-btn" data-pipe-open="${esc(i.asset_id)}" title="${esc(i.title)}">${esc(i.title)}</button>`
            : `<strong class="pipe-title" title="${esc(i.title)}">${esc(i.title)}</strong>`}
          ${pipelineStatusHtml(i.status)}
        </div>
        ${pipelineStepperHtml(i.stage, i.status)}
        ${i.hold ? `<p class="hint">${esc(i.hold)}</p>` : ""}
        ${i.error && i.status !== "ready_to_upload" ? `<p class="hint" style="color:var(--red);">${esc(i.error)}</p>` : ""}
        ${i.lesson ? lessonHtml(i.lesson, i.performance) : ""}
        <div class="idea-actions" style="justify-content:flex-start;margin-top:10px;">
          ${directable(i) ? directorButton(i.asset_id, i.status === "awaiting_choice" ? "Choose AI or Facecam" : i.source_type === "facecam_recording" && i.status === "blocked" ? "Record or upload" : "Edit voice, look and music") : ""}
          ${i.asset_id ? `<button type="button" class="btn btn-secondary btn-sm" data-pipe-open="${esc(i.asset_id)}">${icon("eye", 14)}Open</button>` : ""}
          ${i.mode === "auto" && i.run_id ? pipelineActionsHtml(i.run_id, i.stage, i.status, !i.asset_id) : ""}
          ${i.asset_id && i.status !== "running" ? act("delete", "trash", "Delete", "btn btn-ghost-danger btn-sm", 14) : ""}
          ${i.asset_id ? `<details class="row-menu">
            <summary class="btn btn-secondary btn-sm">More</summary>
            <div class="row-menu-list">
              ${i.output_path ? act("publish", "send", "Upload or schedule") : ""}
              ${i.output_path ? act("check", "shield", "Run copyright check") : ""}
              ${i.output_path ? `<button type="button" data-open="${esc(i.output_path.replace(/\/[^/]*$/, ""))}">${icon("folder", 15)}Open folder</button>` : ""}
              ${i.run_id ? "" : `<button type="button" data-pipe-act="adopt" data-id="${esc(i.asset_id)}">${icon("sparkles", 15)}Let the pipeline finish it</button>`}
              ${i.status === "running" ? "" : `<hr />
              ${i.run_id ? `<button type="button" class="danger" data-pipe-act="delete" data-id="${esc(i.run_id)}">${icon("trash", 15)}Remove from Pipeline steps, keep video</button>` : ""}
              ${i.output_path ? act("delete-files", "trash", "Delete + files", "danger") : ""}`}
            </div>
          </details>` : ""}
        </div>
      </div>
    </div>`;
}

const PIPELINE_PAGE_SIZE = 10;
// Filter chips + one page of the list, from state.pipelineData.
function drawPipelineList(root) {
  const list = root.querySelector("#pipeline-list");
  const data = state.pipelineData;
  if (!list || !data) return;
  const counts = data.counts || {};
  const filters = root.querySelector("#pipeline-filters");
  filters.innerHTML = Object.entries(PIPE_FILTERS).map(([k, [label]]) => `
    <button type="button" class="range-pill ${state.pipelineFilter === k ? "active" : ""}" data-pipe-filter="${k}" aria-pressed="${state.pipelineFilter === k}">${label} <span class="tabular-nums">${fmtNum(counts[k])}</span></button>`).join("");
  filters.querySelectorAll("[data-pipe-filter]").forEach((b) => { b.onclick = () => { state.pipelineFilter = b.dataset.pipeFilter; state.pipelinePage = 1; drawPipelineList(root); }; });
  const q = state.pipelineQuery.toLowerCase();
  const items = data.items.filter((i) => PIPE_FILTERS[state.pipelineFilter][1](i) && (!q || String(i.title).toLowerCase().includes(q)));
  const total_pages = Math.max(1, Math.ceil(items.length / PIPELINE_PAGE_SIZE));
  const page = state.pipelinePage = Math.min(state.pipelinePage, total_pages);
  const shown = items.slice((page - 1) * PIPELINE_PAGE_SIZE, page * PIPELINE_PAGE_SIZE);
  list.innerHTML = shown.length
    ? `${shown.map(pipelineItemHtml).join("")}
      ${renderPagination({ total: items.length, total_pages, page, page_size: PIPELINE_PAGE_SIZE, has_prev: page > 1, has_next: page < total_pages }, "videos")}`
    : data.items.length
      ? `<div class="empty-state">${emptyIcon("film")}<h3>Nothing matches</h3><p class="hint">Try another filter or search.</p></div>`
      : `<div class="empty-state">${emptyIcon("sparkles")}<h3>No videos yet</h3><p class="hint" style="margin-bottom:12px;">Start one from a topic or your own script.</p><button type="button" class="btn btn-sm" data-go="create">${icon("plus", 14)}New video</button></div>`;
  if (!shown.length) return;

  const reload = () => { state.pipelineData = null; return renderPipeline(root); };
  bindPipelineActions(list, reload);
  bindPagination(list, "videos", (n) => { state.pipelinePage = n; drawPipelineList(root); window.scrollTo(0, 0); });
  list.querySelectorAll("[data-pipe-open]").forEach((b) => { b.onclick = () => navigate("script-detail", { scriptId: Number(b.dataset.pipeOpen) }); });
  bindRowMenus(list);
  bindOpenButtons(list);
  list.querySelectorAll("[data-row-act]").forEach((b) => {
    b.onclick = async () => {
      const id = Number(b.dataset.id), act = b.dataset.rowAct;
      const item = shown.find((i) => i.asset_id === id);
      b.closest("details")?.removeAttribute("open");
      if (act === "publish") {
        state.tabs[`script-${id}`] = "scheduling";
        return navigate("script-detail", { scriptId: id });
      }
      if (act !== "check" && !confirmDelete(act === "delete-files", `"${item.title}"`)) return;
      b.disabled = true;
      try {
        if (act === "check") {
          const res = await api(`/api/calendar/check/${id}`, { method: "POST" });
          showToast(res.asset?.copyright_check?.status === "clear" ? "Copyright check is clear." : "The copyright check flagged this video.");
        } else {
          if (item.run_id) await api(`/api/pipeline/${item.run_id}`, { method: "DELETE" }); // a waiting run would keep the video locked
          reportDeletes(await api("/api/library/delete", { method: "POST", body: JSON.stringify({ ids: [id], delete_files: act === "delete-files" }) }));
          forget("activeScriptId", id);
        }
      } catch (err) { showToast(err.message, true); }
      reload();
    };
  });
}

// `fresh` builds the page; polling (fresh = false) redraws the list only when something changed, so focus stays.
async function renderPipeline(root, fresh = false) {
  const data = await api("/api/pipeline/items");
  if (!fresh && (!root.querySelector("#pipeline-list") || JSON.stringify(data) === JSON.stringify(state.pipelineData))) return;
  state.pipelineData = data;
  if (fresh) {
    root.innerHTML = `
      <div class="page-header">
        <div><h1 class="page-title">Pipeline</h1><p class="page-subtitle">Your videos and the step each one is on. Nothing is uploaded before you approve.</p></div>
        <div class="page-actions">
          <button type="button" class="btn" data-go="create">${icon("plus")}New video</button>
        </div>
      </div>
      <div class="card">
        <div class="pipe-toolbar"><div class="range-bar" id="pipeline-filters" role="group" aria-label="Filter videos"></div></div>
        <div id="pipeline-list"></div>
      </div>`;
  }
  drawPipelineList(root);
}

// ---------- Create: pick AI video or Facecam, then give a topic or your own script ----------
const CREATE_FORMATS = [
  ["ai_video", "sparkles", "AI video", "Give a topic. The app writes the script, speaks it and makes the whole video."],
  ["facecam", "mic", "Facecam", "You read the script on camera, or upload a video you have. The app edits it."],
];

function renderCreate(root) {
  const c = state.create;
  if (!c.format) {
    root.innerHTML = `
      <div class="page-header"><div><h1 class="page-title">What do you want to make?</h1><p class="page-subtitle">Choose one. You see and approve every video before it goes to YouTube.</p></div></div>
      ${reconnectHtml()}
      <div class="start-grid create-two">${CREATE_FORMATS.map(([key, ic, name, what]) => `
        <button type="button" class="start-card" data-format="${key}"><span class="start-icon">${icon(ic, 22)}</span><strong>${name}</strong><span class="hint">${what}</span></button>`).join("")}
        <button type="button" class="start-card" data-go="url-video"><span class="start-icon">${icon("link", 22)}</span><strong>From a long video</strong><span class="hint">Cut a YouTube link or your own file into Shorts or parts, or remake it as a new video.</span></button>
      </div>`;
    root.querySelectorAll("[data-format]").forEach((b) => {
      b.onclick = () => navigate("create", { createAs: b.dataset.format, topic: c.topic, ideaId: c.ideaId, url: c.url, title: c.title });
    });
    return;
  }

  const name = CREATE_FORMATS.find(([key]) => key === c.format)[2];
  const own = c.start === "own";
  setCrumb({ step: name });
  root.innerHTML = `
    <div class="page-header"><div><h1 class="page-title">${own ? "Your script" : "What is the video about?"}</h1>
      <p class="page-subtitle">${own ? "Paste the words, or take them from a video link." : c.format === "facecam" ? "The app writes the script. Then you read it on camera." : "The app writes the script and makes the video. Then you check it."}</p></div></div>
    ${reconnectHtml()}
    <div class="card card-pad create-box">
      ${own ? `
        <form class="form" id="script-form">
          <div class="field"><label class="field-label" for="script-title">Title</label><input type="text" id="script-title" name="title" value="${esc(c.title)}" placeholder="Optional" /></div>
          <div class="field">
            <label class="field-label" for="script-input"><span>Script</span><span id="script-wc" class="hint" role="status"></span></label>
            <textarea name="script_text" id="script-input" rows="9">${esc(c.script || "")}</textarea>
          </div>
          <div class="field"><label class="field-label" for="script-url">Or a YouTube link to take the script from</label><input type="url" id="script-url" name="video_url" value="${esc(c.url)}" placeholder="https://youtube.com/watch?v=..." /></div>
          ${c.format === "ai_video" ? `<div class="field"><label class="field-label" for="script-length">Make a</label><select id="script-length" name="length">${options([["short", "Short (9:16)"], ["long", "Full video (16:9)"]], c.length)}</select></div>` : ""}
          <div class="idea-actions" style="justify-content:flex-start;">
            <button type="submit" class="btn">${icon("play", 14)}${c.format === "facecam" ? "Next: record" : "Make my video"}</button>
            <button type="button" class="link-btn" data-start="topic">I only have a topic</button>
          </div>
        </form>` : `
        <form class="form" id="topic-form">
          <div class="field">
            <label class="field-label" for="create-topic">Topic</label>
            <textarea id="create-topic" rows="2" required maxlength="300" placeholder="e.g. Docker kya hai aur Python project me kaise use kare">${esc(c.topic)}</textarea>
          </div>
          <div class="field"><label class="field-label" for="create-lang">Language of the script and voice</label>
            <select id="create-lang">${options([["", "Same as the topic"], ...PLAN_LANGUAGES], c.language || "")}</select></div>
          <div class="idea-actions" style="justify-content:flex-start;">
            <button type="submit" class="btn">${icon("play", 14)}${c.format === "facecam" ? "Write my script" : "Make my video"}</button>
            <button type="button" class="btn btn-secondary" id="btn-ideas" aria-expanded="false" aria-controls="idea-panel">${icon("sparkles", 14)}Idea do</button>
            <button type="button" class="link-btn" data-start="own">I have my own script</button>
          </div>
        </form>`}
    </div>
    ${own ? `<details class="card create-box"><summary>Try it with a sample script</summary><div class="card-body" id="samples-card"></div></details>`
      : `<div class="card card-pad create-box" id="idea-panel" hidden></div>`}`;

  root.querySelector("[data-start]").onclick = (e) => { c.start = e.currentTarget.dataset.start; renderCreate(root); };
  if (own) {
    const form = root.querySelector("#script-form"), wc = root.querySelector("#script-wc");
    const remember = () => {
      c.title = form.title.value; c.script = form.script_text.value; c.url = form.video_url.value; c.length = root.querySelector("#script-length")?.value || "short";
      const words = c.script.trim() ? c.script.trim().split(/\s+/).length : 0;
      wc.textContent = `${words} words · about ${Math.round((words / 150) * 60)}s`;
    };
    form.oninput = remember;
    remember();
    renderSamplesCard(root.querySelector("#samples-card"));
    form.onsubmit = async (e) => {
      e.preventDefault();
      const long = c.length === "long";
      if (long && !form.script_text.value.trim()) return showToast("A full video needs a script. To use a video link, open From a long video.", true);
      const btn = form.querySelector("[type=submit]");
      btn.disabled = true;
      try {
        const how = long ? { create_as: "ai_video" } : { create_as: "director", format: c.format };
        const res = await api("/api/scripts", { method: "POST", body: JSON.stringify({ ...Object.fromEntries(new FormData(form).entries()), ...how }) });
        if (res.next_view === "director") { // facecam: the teleprompter needs you now
          state.directorPrefer = "facecam";
          return navigate("director", { directorId: res.asset.id });
        }
        showToast("Making your video");
        navigate("pipeline");
      } catch (err) { showToast(err.message, true); btn.disabled = false; }
    };
    return;
  }

  const topic = root.querySelector("#create-topic"), panel = root.querySelector("#idea-panel"), ideasBtn = root.querySelector("#btn-ideas");
  topic.oninput = () => { c.topic = topic.value; c.ideaId = null; }; // edited: no longer the saved idea
  root.querySelector("#create-lang").onchange = (e) => { c.language = e.target.value; };
  ideasBtn.onclick = () => {
    panel.hidden = !panel.hidden;
    ideasBtn.setAttribute("aria-expanded", String(!panel.hidden));
    if (!panel.hidden) renderIdeaPanel(panel, (title, ideaId) => {
      topic.value = c.topic = title;
      c.ideaId = ideaId;
      topic.focus();
      window.scrollTo(0, 0);
    });
  };
  root.querySelector("#topic-form").onsubmit = async (e) => {
    e.preventDefault();
    const text = topic.value.trim();
    if (!text) return;
    const btn = e.target.querySelector("[type=submit]");
    btn.disabled = true;
    try {
      await api("/api/pipeline", { method: "POST", body: JSON.stringify({ topic: text, idea_id: c.ideaId, format: c.format, language: c.language || "" }) });
      showToast(c.format === "facecam" ? "Writing your script. Press Record or upload when it is ready." : "Making your video. This takes a few minutes.");
      navigate("pipeline");
    } catch (err) { showToast(err.message, true); btn.disabled = false; }
  };
}

// "Idea do": saved ideas for this channel, and what does well on YouTube. `use(title, ideaId)` fills in the topic.
function renderIdeaPanel(panel, use) {
  panel.innerHTML = `
    <div class="idea-group">
      <div class="notice-row"><h2 class="card-title">Ideas for your channel</h2><button type="button" class="btn btn-secondary btn-sm" id="idea-new">Find new ideas</button></div>
      <div id="idea-own"><p class="hint">Loading…</p></div>
    </div>
    <div class="idea-group">
      <h2 class="card-title" style="margin-bottom:10px;">Popular on YouTube</h2>
      <form id="idea-search" style="display:flex;gap:8px;"><input type="search" aria-label="Search YouTube" placeholder="Search a topic, or leave empty for your niche" /><button type="submit" class="btn btn-secondary btn-sm">Search</button></form>
      <div id="idea-yt"><p class="hint" style="margin-top:10px;">Loading…</p></div>
      <button type="button" class="link-btn" data-go="trends" style="margin-top:10px;">See all, with filters</button>
    </div>`;
  const show = (el, rows, empty) => {
    el.innerHTML = rows.length ? rows.map(([title, why], n) => `
      <div class="idea-row"><div style="flex:1;min-width:220px;"><strong>${esc(title)}</strong><div class="hint">${esc(why)}</div></div>
        <button type="button" class="btn btn-secondary btn-sm" data-use="${n}">Is par video banao</button></div>`).join("") : `<p class="hint" style="margin-top:10px;">${esc(empty)}</p>`;
    el.querySelectorAll("[data-use]").forEach((b) => { b.onclick = () => use(rows[b.dataset.use][0], rows[b.dataset.use][2] || null); });
  };
  const ownEl = panel.querySelector("#idea-own"), ytEl = panel.querySelector("#idea-yt"), newBtn = panel.querySelector("#idea-new");
  const showOwn = (ideas) => show(ownEl, ideas.filter((i) => ["suggested", "approved"].includes(i.status)).slice(0, 5).map((i) => [i.title, i.evidence_detail, i.id]), "No ideas yet. Press Find new ideas.");
  api("/api/strategy/ideas").then((d) => showOwn(d.ideas || [])).catch((err) => show(ownEl, [], err.message));
  newBtn.onclick = async () => {
    newBtn.disabled = true;
    newBtn.textContent = "Thinking… (up to 2 minutes)";
    try {
      showOwn((await api("/api/trends/suggest-topics", { method: "POST", body: JSON.stringify({ limit: 10, refresh: true }) })).ideas || []);
    } catch (err) { showToast(err.message, true); }
    newBtn.disabled = false;
    newBtn.textContent = "Find new ideas";
  };
  const popular = async (q) => {
    try {
      const d = await api(`/api/trends?${new URLSearchParams({ mode: q ? "search" : "niche", q, kind: "all", order: "viewCount", region: state.trendsRegion, refresh: "false", page: "1", page_size: "6" })}`);
      show(ytEl, (d.items || []).map((v) => [v.title, `${v.channel_title} · ${fmtNum(v.view_count)} views`]), !d.connected ? "Connect YouTube in Settings to see this." : d.needs_query ? "Type a topic and press Search." : "Nothing found. Try another word.");
    } catch (err) {
      show(ytEl, [], err.message);
      if (/reconnect/i.test(err.message)) ytEl.insertAdjacentHTML("beforeend", `<button type="button" class="btn btn-sm" data-reconnect style="margin-top:8px;">Reconnect YouTube</button>`);
    }
  };
  panel.querySelector("#idea-search").onsubmit = (e) => { e.preventDefault(); popular(e.target.querySelector("input").value.trim()); };
  popular("");
}

// ---------- Planner: one description becomes a week or month of dated videos ----------
const PLAN_LANGUAGES = [["hinglish", "Hinglish"], ["hi", "Hindi"], ["gu", "Gujarati"], ["en", "English"]];
const PLAN_FORMATS = { ai_video: "AI video", facecam: "Facecam", long_video: "Full video (16:9)" };
const PLAN_STATUS = { planning: ["Writing topics…", "badge-blue"], failed: ["Failed", "badge-red"], draft: ["Not started", ""], active: ["Running", "badge-green"], paused: ["Paused", "badge-amber"] };
const PLAN_STATES = {
  planned: ["Planned", ""], late: ["Late: pick a new time", "badge-red"], making: ["Being made", "badge-blue"], record: ["Record yourself", "badge-amber"],
  approve: ["Watch and approve", "badge-amber"], make: ["Make the video", "badge-amber"], blocked: ["Needs a fix", "badge-red"], failed: ["Failed", "badge-red"],
  scheduled: ["Scheduled on YouTube", "badge-green"], published: ["Published", "badge-green"], removed: ["Deleted", ""],
};
const planDay = (iso) => new Date(iso).toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
const planTime = (iso) => new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
const planBadge = ([label, cls]) => `<span class="badge ${cls}">${label}</span>`;
const options = (pairs, selected) => pairs.map(([v, l]) => `<option value="${v}" ${String(v) === String(selected) ? "selected" : ""}>${l}</option>`).join("");

const channelOptions = (selected = "") => options(state.bootstrap.channels.filter((c) => !c.channel_id.startsWith("pending-")).map((c) => [esc(c.channel_id), esc(c.channel_title)]), selected);

async function renderPlanner(root, fresh = false) {
  const id = state.activePlanId;
  const data = await api(id ? `/api/plans/${id}` : "/api/plans");
  if (state.activePlanId !== id || !root.isConnected) return; // another plan was opened while loading
  const seen = JSON.stringify(data);
  if (!fresh && root.dataset.seen === seen) return; // nothing changed: keep focus and scroll
  root.dataset.seen = seen;
  if (id) return drawPlan(root, data.plan);
  if (fresh) drawPlanForm(root);
  root.querySelector("#plans-card").hidden = !data.plans.length;
  root.querySelector("#plan-list").innerHTML = data.plans.map((p) => {
    const next = p.items.find((i) => !["published", "scheduled", "removed"].includes(i.state));
    return `
    <div class="row-item plan-item" data-go="planner" data-go-opts='{"planId":${p.id}}' role="link" tabindex="0" aria-label="Open plan ${esc(p.title)}">
      <div class="meta" style="flex:1;"><strong>${esc(p.title)}</strong>
        <div class="hint">${p.items.length ? `${planDay(p.items[0].publish_at)} to ${planDay(p.items.at(-1).publish_at)}${next ? ` · Next: ${esc(next.title)}` : ""}` : esc(p.error || "The AI is choosing topics")}</div></div>
      ${p.items.length ? `<div class="plan-progress"><span class="hint tabular-nums">${p.counts.published} of ${p.items.length} published</span>
        <div class="bar-track"><div class="bar-fill top" style="width:${Math.round((p.counts.published / p.items.length) * 100)}%"></div></div></div>` : ""}
      ${p.counts.needs_you ? `<span class="badge badge-amber">${p.counts.needs_you} need you</span>` : ""}
      ${planBadge(PLAN_STATUS[p.status])}
      <span class="plan-chevron" aria-hidden="true">&rsaquo;</span>
    </div>`; }).join("");
}

function drawPlanForm(root) {
  const tomorrow = new Date();
  tomorrow.setDate(tomorrow.getDate() + 1);
  root.innerHTML = `
    <div class="page-header"><div><h1 class="page-title">Planner</h1><p class="page-subtitle">Describe a series. The AI picks the topics, and each video is made before its day. You approve every video before it is published, unless you turn on auto-publish.</p></div></div>
    <div class="card card-pad" id="plans-card" hidden><h2 class="card-title" style="margin-bottom:8px;">Your plans</h2><div id="plan-list"></div></div>
    <form class="card form" id="plan-form" style="gap:0;">
      <section class="plan-step">
        <h2 class="card-title">1. What is the series about?</h2>
        <textarea id="plan-desc" name="description" rows="3" required minlength="3" maxlength="2000" aria-label="What is the series about?" placeholder="e.g. Python tutorial for complete beginners, with small real life examples"></textarea>
      </section>
      <section class="plan-step">
        <h2 class="card-title">2. What kind of videos?</h2>
        <div class="plan-fields">
          <div class="field"><label class="field-label" for="plan-format">Format</label><select id="plan-format">${options(Object.entries(PLAN_FORMATS))}</select></div>
          <div class="field"><label class="field-label" for="plan-language">Language</label><select id="plan-language">${options(PLAN_LANGUAGES)}</select></div>
          <div class="field"><label class="field-label" for="plan-level">Viewers</label><select id="plan-level">${options([["beginner", "Beginner"], ["intermediate", "Intermediate"], ["advanced", "Advanced"]])}</select></div>
          <div class="field"><label class="field-label" for="plan-long">Full videos a week</label><select id="plan-long">${options([0, 1, 2, 3, 4, 5, 6, 7].map((n) => [n, n || "None"]), 0)}</select></div>
          ${state.bootstrap.channels.length > 1 ? `<div class="field"><label class="field-label" for="plan-channel">Channel</label><select id="plan-channel">${channelOptions()}</select></div>` : ""}
        </div>
      </section>
      <section class="plan-step">
        <h2 class="card-title">3. When should they go out?</h2>
        <div class="plan-fields">
          <div class="field"><label class="field-label" for="plan-start">Start date</label><input type="date" id="plan-start" required min="${_todayIso()}" value="${_todayIso(tomorrow)}" /></div>
          <div class="field"><label class="field-label" for="plan-length">How long</label><select id="plan-length">${options([[7, "1 week"], [30, "1 month"], ["", "Other"]], 7)}</select></div>
          <div class="field" id="plan-days-field" hidden><label class="field-label" for="plan-days">Number of days</label><input type="number" id="plan-days" min="1" max="62" value="7" /></div>
          <div class="field"><label class="field-label" for="plan-count">Videos a day</label><select id="plan-count">${options([[1, 1], [2, 2], [3, 3]], 1)}</select></div>
        </div>
        <div class="plan-when">
          <fieldset class="plan-set"><legend class="field-label">On these days</legend><div class="plan-row">${["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d, i) => `<label class="day-pill"><input type="checkbox" name="weekday" value="${i}" checked /><span>${d}</span></label>`).join("")}</div></fieldset>
          <fieldset class="plan-set"><legend class="field-label">Publish time</legend><div class="plan-row" id="plan-times"></div></fieldset>
          <div class="field"><label class="field-label" for="plan-lead">Get each video ready</label><select id="plan-lead">${options([[1, "1 day before"], [2, "2 days before"], [3, "3 days before"], [7, "1 week before"]], 1)}</select></div>
        </div>
        <div class="plan-when">
          <label class="check-row"><input type="checkbox" id="plan-repeat" /> Repeat: plan the next round by itself when this one ends</label>
          <label class="check-row"><input type="checkbox" id="plan-auto" /> Auto-publish: do not ask me before publishing</label>
        </div>
        <p class="notice" id="plan-auto-note" hidden style="margin:0;">With auto-publish, videos go public on YouTube without you watching them first. AI can get facts wrong. The copyright check still has to be clear.</p>
      </section>
      <div class="plan-foot">
        <div><strong id="plan-sum" role="status"></strong><div class="hint">You check the topics first. Nothing is made until you press Start plan.</div></div>
        <button type="submit" class="btn">${icon("calendar")}Plan my videos</button>
      </div>
      <div id="plan-alert" role="alert"></div>
    </form>`;
  const $ = (id) => root.querySelector(`#plan-${id}`);
  const read = () => ({
    description: $("desc").value, start_date: $("start").value, days: Number($("length").value || $("days").value),
    weekdays: [...root.querySelectorAll("[name=weekday]:checked")].map((el) => Number(el.value)),
    times: [...$("times").children].map((el) => el.value), format: $("format").value, language: $("language").value, level: $("level").value, lead_days: Number($("lead").value), channel: $("channel")?.value || "",
    long_per_week: Number($("long").value), repeat: $("repeat").checked, auto_publish: $("auto").checked,
  });
  const update = () => {
    $("days-field").hidden = Boolean($("length").value);
    $("auto-note").hidden = !$("auto").checked;
    const count = Number($("count").value), times = $("times");
    while (times.children.length > count) times.lastChild.remove();
    while (times.children.length < count) times.insertAdjacentHTML("beforeend", `<input type="time" required aria-label="Publish time ${times.children.length + 1}" value="${["19:00", "13:00", "09:00"][times.children.length]}" />`);
    const p = read();
    if (!p.start_date || !(p.days > 0)) return ($("sum").textContent = "");
    const dates = Array.from({ length: Math.min(p.days, 62) }, (_, i) => { const d = new Date(`${p.start_date}T12:00`); d.setDate(d.getDate() + i); return d; });
    const videos = dates.filter((d) => p.weekdays.includes((d.getDay() + 6) % 7)).length * new Set(p.times).size;
    $("sum").textContent = `${planDay(dates[0])} to ${planDay(dates.at(-1))} · ${videos} video${videos === 1 ? "" : "s"}`;
  };
  update();
  $("form").oninput = update;
  $("form").onsubmit = async (e) => {
    e.preventDefault();
    const save = e.target.querySelector("[type=submit]");
    save.disabled = true;
    try {
      const { plan } = await api("/api/plans", { method: "POST", body: JSON.stringify(read()) });
      navigate("planner", { planId: plan.id });
    } catch (err) {
      $("alert").innerHTML = `<div class="notice bad" style="margin:0 22px 18px;">${esc(err.message)}</div>`;
      save.disabled = false;
    }
  };
}

function drawPlan(root, plan) {
  const base = `/api/plans/${plan.id}`;
  setCrumb({ title: plan.title });
  const weeks = Map.groupBy(plan.items, (i) => i.theme);
  const { all, published, scheduled, needs_you } = plan.counts;
  root.innerHTML = `
    <div class="page-header">
      <div style="min-width:0;flex:1;"><h1 class="page-title">${esc(plan.title)} ${planBadge(PLAN_STATUS[plan.status])}</h1>
        <p class="page-subtitle">${plan.items.length ? `${planDay(plan.items[0].publish_at)} to ${planDay(plan.items.at(-1).publish_at)} · ${all} videos · ${scheduled} scheduled · ${published} published` : esc(plan.description)}</p></div>
      <div class="page-actions">
        ${plan.status === "draft" ? `<button type="button" class="btn btn-secondary btn-sm" data-plan="rewrite">New topics</button>` : ""}
        ${plan.status === "active" ? `<button type="button" class="btn btn-secondary btn-sm" data-plan="paused">${icon("pause", 14)}Pause</button>` : ""}
        <button type="button" class="btn btn-ghost-danger btn-sm" data-plan="delete">Delete plan</button>
        ${["draft", "paused"].includes(plan.status) && all ? `<button type="button" class="btn btn-sm" data-plan="active">${icon("play", 14)}${plan.status === "draft" ? "Start plan" : "Continue"}</button>` : ""}
      </div>
    </div>
    ${plan.status === "planning" ? `<div class="card empty-state" role="status">${emptyIcon("calendar")}<h3>The AI is choosing your topics</h3><p>A month can take several minutes with a local AI model. You can leave this page.</p></div>` : ""}
    ${plan.status === "failed" ? `<div class="notice bad notice-row"><span>${esc(plan.error)}</span><button type="button" class="btn btn-sm" data-plan="rewrite">Try again</button></div>` : ""}
    ${plan.status === "draft" ? `<div class="notice">Check the titles and topics. Press a box to change it. Nothing is made until you press <strong>Start plan</strong>.</div>` : ""}
    ${plan.status === "active" ? `<p class="hint" style="margin-bottom:12px;">Videos are made while this app is open. ${needs_you ? `<strong>${needs_you} need you.</strong>` : "Nothing needs you right now."}</p>` : ""}
    ${["draft", "active", "paused"].includes(plan.status) ? `<div class="plan-row" style="margin-bottom:12px;">
      <label><input type="checkbox" data-plan-set="repeat" ${plan.settings.repeat ? "checked" : ""} ${plan.settings.days < 7 || plan.settings.next ? "disabled" : ""} /> Repeat when this plan ends</label>
      <label><input type="checkbox" data-plan-set="auto_publish" ${plan.settings.auto_publish ? "checked" : ""} /> Auto-publish without asking me</label></div>` : ""}
    ${plan.status === "paused" ? `<div class="notice">No new videos are started. Videos that already started continue.</div>` : ""}
    ${[...weeks.entries()].map(([theme, items], n) => `
      ${weeks.size > 1 || theme ? `<h2 class="sub-title">${weeks.size > 1 ? `Week ${n + 1}${theme ? ": " : ""}` : ""}${esc(theme)}</h2>` : ""}
      <div class="plan-grid">${items.map((i) => `
        <button type="button" class="plan-box" data-item="${i.id}">
          <span class="hint">${planDay(i.publish_at)} · ${planTime(i.publish_at)}</span>
          <strong>${esc(i.title)}</strong>
          <span class="hint">${icon(i.format === "facecam" ? "mic" : "film", 13)} ${PLAN_FORMATS[i.format]}</span>
          ${planBadge(PLAN_STATES[i.state])}
        </button>`).join("")}</div>`).join("")}`;
  root.querySelectorAll("[data-item]").forEach((el) => { el.onclick = () => openPlanItem(root, plan, plan.items.find((i) => i.id === Number(el.dataset.item))); });
  root.querySelectorAll("[data-plan-set]").forEach((el) => {
    el.onchange = async () => {
      const name = el.dataset.planSet;
      if (name === "auto_publish" && el.checked && !confirm("Publish the videos of this plan without asking you?\n\nThey go public on YouTube without you watching them first. The copyright check still has to be clear.")) { el.checked = false; return; }
      el.disabled = true;
      try {
        await api(base, { method: "PATCH", body: JSON.stringify({ [name]: el.checked }) });
        showToast("Saved");
      } catch (err) { showToast(err.message, true); }
      await renderPlanner(root, true);
    };
  });
  root.querySelectorAll("[data-plan]").forEach((el) => {
    el.onclick = async () => {
      const what = el.dataset.plan;
      if (what === "delete" && !confirm("Delete this plan? Videos that already started stay in the Pipeline.")) return;
      if (what === "rewrite" && all && !confirm("Replace all topics with new ones? Your changes are lost.")) return;
      el.disabled = true;
      try {
        if (what === "delete") { await api(base, { method: "DELETE" }); await navigate("planner"); return forget("activePlanId", plan.id); }
        if (what === "rewrite") await api(`${base}/rewrite`, { method: "POST" });
        else await api(base, { method: "PATCH", body: JSON.stringify({ status: what }) });
        await renderPlanner(root, true);
      } catch (err) { showToast(err.message, true); el.disabled = false; }
    };
  });
}

// One video of a plan: edit it before it starts; approve, make again or switch format after that.
function openPlanItem(root, plan, item) {
  document.getElementById("plan-modal")?.remove();
  const base = `/api/plans/${plan.id}/items/${item.id}`;
  const isNew = !item.run_id && item.state !== "removed";
  const onYouTube = ["scheduled", "published"].includes(item.state);
  const isLong = item.format === "long_video"; // the Director is for Shorts only
  const other = item.format === "facecam" ? "ai_video" : "facecam";
  const at = new Date(item.late ? plan.next_free : item.publish_at);
  const canChange = item.asset_id && !onYouTube && item.state !== "making";
  const backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";
  backdrop.id = "plan-modal";
  backdrop.innerHTML = `
    <div class="modal-card" style="max-width:560px;" role="dialog" aria-modal="true" aria-labelledby="pi-title">
      <div class="modal-header"><div><h2 id="pi-title">${esc(item.title)}</h2><div class="hint">${planDay(item.publish_at)} · ${planTime(item.publish_at)} ${planBadge(PLAN_STATES[item.state])}</div></div>
        <button type="button" class="modal-close" id="pi-close" aria-label="Close">&times;</button></div>
      <form id="pi-form">
        <div class="modal-body">
          ${item.reason && item.state !== "approve" ? `<div class="notice" style="margin:0;">${esc(item.reason)}</div>` : ""}
          ${item.output_path ? `<video controls preload="metadata" class="plan-video" src="${esc(`file://${encodeURI(item.output_path)}`)}"></video>` : ""}
          ${isNew ? `
            <div class="field"><label class="field-label" for="pi-name">Title</label><input type="text" id="pi-name" value="${esc(item.title)}" required maxlength="200" /></div>
            <div class="field"><label class="field-label" for="pi-points">Topics to cover, one per line</label><textarea id="pi-points" rows="4">${esc(item.points.join("\n"))}</textarea></div>
            <div class="field"><label class="field-label" for="pi-format">Format</label><select id="pi-format">${options(Object.entries(PLAN_FORMATS), item.format)}</select></div>` : ""}
          ${onYouTube || item.state === "removed" ? "" : `
            <div class="grid-2" style="margin-bottom:0;">
              <div class="field"><label class="field-label" for="pi-date">${item.late ? "New publish date" : "Publish date"}</label><input type="date" id="pi-date" required min="${_todayIso()}" value="${_todayIso(at)}" /></div>
              <div class="field"><label class="field-label" for="pi-time">Time</label><input type="time" id="pi-time" required value="${at.toTimeString().slice(0, 5)}" /></div>
            </div>`}
          ${canChange ? `<div class="plan-row">
            ${item.format !== "facecam" ? `<button type="button" class="btn btn-secondary btn-sm" data-do="again">${icon("refresh", 14)}${item.output_path ? "Make again" : "Make the video"}</button>` : `<button type="button" class="btn btn-secondary btn-sm" data-do="record">${icon("mic", 14)}${item.output_path ? "Record again" : "Open teleprompter"}</button>`}
            ${isLong ? "" : `<button type="button" class="btn btn-secondary btn-sm" data-do="switch">Switch to ${PLAN_FORMATS[other]}</button>`}
            <button type="button" class="btn btn-secondary btn-sm" data-do="director">${isLong ? "Edit script" : "Edit script, look or music"}</button></div>` : ""}
          ${onYouTube ? `<p class="hint">This video is on YouTube. Change its time in the Calendar.</p>` : ""}
          <div id="pi-alert" role="alert"></div>
        </div>
        <div class="modal-footer">
          ${isNew || item.state === "removed" ? `<button type="button" class="btn btn-ghost-danger btn-sm" data-do="delete">Remove from plan</button>` : ""}
          ${isNew && !item.late && ["active", "paused"].includes(plan.status) ? `<button type="button" class="btn btn-secondary btn-sm" data-do="start">Make it now</button>` : ""}
          ${["failed", "blocked"].includes(item.state) ? `<button type="button" class="btn btn-sm" data-do="retry">Retry</button>` : ""}
          ${onYouTube || item.state === "removed" ? "" : `<button type="submit" class="btn btn-sm ${isNew || item.late ? "" : "btn-secondary"}">${isNew ? "Save" : "Save time"}</button>`}
          ${item.state === "approve" ? `<button type="button" class="btn btn-sm" data-do="approve" ${item.late ? "disabled" : ""}>${icon("check", 14)}Approve</button>` : ""}
        </div>
      </form>
    </div>`;
  document.body.appendChild(backdrop);
  const close = () => { backdrop.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", onKey);
  backdrop.querySelector("#pi-close").onclick = close;
  backdrop.querySelector("#pi-close").focus();
  backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });
  const buttons = () => backdrop.querySelectorAll(".btn");
  const run = async (action, done) => {
    const were = [...buttons()].map((b) => b.disabled);
    buttons().forEach((b) => { b.disabled = true; });
    backdrop.querySelector("#pi-alert").innerHTML = `<p class="hint" role="status">Working…</p>`;
    try {
      const result = await action();
      close();
      if (done) showToast(done);
      if (result !== "left" && root.isConnected) await renderPlanner(root, true);
    } catch (err) {
      backdrop.querySelector("#pi-alert").innerHTML = `<div class="notice bad" style="margin:0;">${esc(err.message)}</div>`;
      buttons().forEach((b, i) => { b.disabled = were[i]; });
    }
  };
  const post = (path, body) => api(path, { method: "POST", ...(body ? { body: JSON.stringify(body) } : {}) });
  const go = (view, opts) => { navigate(view, opts); return "left"; };
  const director = `/api/director/${item.asset_id}`;
  const actions = {
    delete: () => run(() => api(base, { method: "DELETE" }), "Removed from the plan"),
    start: () => run(() => post(`${base}/start`), "Started"),
    retry: () => run(() => post(`/api/pipeline/${item.run_id}/retry`), "Trying again"),
    approve: () => run(() => post(`/api/pipeline/${item.run_id}/approve`), "Approved. Uploading to YouTube"),
    again: () => run(() => post(isLong ? `/api/scripts/${item.asset_id}/queue-ai` : `${director}/make`), "Making the video"),
    record: () => run(() => go("record-session", { recordId: item.asset_id })),
    director: () => run(() => (isLong ? go("script-detail", { scriptId: item.asset_id }) : go("director", { directorId: item.asset_id }))),
    switch: () => {
      if (item.output_path && !confirm(`Switch to ${PLAN_FORMATS[other]}? The script stays, but this video is replaced.`)) return;
      run(async () => {
        await post(`${director}/choose`, { format: other });
        if (other === "facecam") return go("record-session", { recordId: item.asset_id });
        await post(`${director}/make`);
      }, other === "facecam" ? "Ready to record" : "Making the AI video");
    },
  };
  backdrop.querySelectorAll("[data-do]").forEach((el) => { el.onclick = actions[el.dataset.do]; });
  backdrop.querySelector("#pi-form").onsubmit = (e) => {
    e.preventDefault();
    const val = (id) => backdrop.querySelector(`#pi-${id}`).value;
    const picked = new Date(`${val("date")}T${val("time")}:00`);
    const body = isNew ? { title: val("name"), format: val("format"), points: val("points").split("\n").map((p) => p.trim()).filter(Boolean) } : {};
    if (Math.abs(picked - new Date(item.publish_at)) >= 60000) body.publish_at = picked.toISOString();
    run(() => api(base, { method: "PATCH", body: JSON.stringify(body) }), "Saved");
  };
}

// ---------- Settings: Voices ----------
const VOICE_SAMPLES = { en: ["en"], hi: ["hi", "hinglish"], gu: ["gu", "mix"] };
const MY_VOICE_READ = "Namaste doston! Aaj ki video me hum ek aisi cheez ki baat karenge jo almost har naya trader galat karta hai. Main bhi shuru me yahi galti karta tha. Dekho, market me paisa banana utna mushkil nahi hai, mushkil hai paisa bachana. Isliye sabse pehle risk ki baat. Har trade se pehle khud se poochho: agar ye trade galat gaya, toh mera kitna nuksaan hoga? Jawab clear nahi hai, toh trade mat lo. Simple. Aap soch rahe hoge ki stop-loss se profit kam ho jayega. Haan, kabhi kabhi hoga. Lekin lambe time me wahi aapko market me tikaye rakhega. Toh chalo, step by step samajhte hain — aur video end tak zaroor dekhna!";
const voicePlayer = new Audio();

function stopVoicePreview() {
  const cur = state.voiceAudio;
  if (!cur) return;
  state.voiceAudio = null;
  voicePlayer.pause();
  voicePlayer.onended = null;
  if (cur.url) URL.revokeObjectURL(cur.url);
  cur.btn.innerHTML = cur.label;
}

// One sample plays at a time; pressing the playing (or loading) button again stops it.
async function playVoicePreview(btn) {
  const same = state.voiceAudio?.btn === btn;
  stopVoicePreview();
  if (same) return;
  const cur = { btn, label: btn.innerHTML };
  state.voiceAudio = cur;
  btn.innerHTML = `${icon("loader", 14)}Loading…`;
  try {
    const blob = await apiBlob("/api/voices/preview", { voice: btn.dataset.listen, sample: btn.dataset.sample });
    if (state.voiceAudio !== cur) return; // stopped or replaced while loading
    cur.url = URL.createObjectURL(blob);
    voicePlayer.src = cur.url;
    voicePlayer.onended = () => { if (state.voiceAudio === cur) stopVoicePreview(); };
    await voicePlayer.play();
    btn.innerHTML = `${icon("stop", 14)}Stop`;
  } catch (err) {
    showToast(err.message, true);
    if (state.voiceAudio === cur) stopVoicePreview();
  }
}

async function renderVoicesCard(card) {
  if (!card) return;
  let v;
  try {
    v = await api("/api/voices");
  } catch (err) {
    card.innerHTML = `<h2 class="card-title" style="margin-bottom:6px;">Voices</h2><p class="hint">${esc(err.message)}</p>`;
    return;
  }
  const modes = [
    ["single", "One voice per video", "The whole video is read by the voice of its main language."],
    ["per_line", "Per line — for mixed Hindi, Gujarati, English scripts", "Each line is read by the voice of its own language."],
  ];
  const mine = v.voices.filter((x) => x.mine);
  const langsOf = (id) => v.voices.find((x) => x.id === id)?.langs || ["en", "hi", "gu"];
  const isDefault = (id) => langsOf(id).every((lang) => v.selected[lang] === id);
  card.innerHTML = `
    <h2 class="card-title" style="margin-bottom:4px;display:flex;align-items:center;gap:8px;">${icon("mic")}Voices</h2>
    <p class="hint" style="margin-bottom:12px;">Who reads your scripts. Press Listen to hear a voice; the first play can take 2-5 seconds.</p>
    <div class="sub-title" style="display:flex;align-items:center;gap:6px;">${icon("user", 13)}My voice</div>
    ${v.can_clone ? `
      <p class="hint" style="margin-top:4px;">Your AI videos can speak in your own voice, made on this Mac (nothing is uploaded). Record 1–2 minutes in a quiet room, the way you talk in your videos. Your energy, pace and pauses are what the voice copies, so don't read flat. Read this out loud, then keep talking about your topic:</p>
      <p class="hint" style="margin-top:6px;font-style:italic;">“${esc(MY_VOICE_READ)}”</p>
      <div class="idea-actions" style="margin:10px 0;align-items:center;flex-wrap:wrap;">
        <input type="text" id="my-voice-name" placeholder="Name, e.g. My voice" maxlength="60" aria-label="Voice name" style="max-width:200px;" />
        <button type="button" class="btn btn-secondary btn-sm" id="my-voice-rec">${icon("mic", 14)}Record</button>
        <span class="hint tabular-nums" id="my-voice-time" aria-live="polite"></span>
        <button type="button" class="btn btn-sm" id="my-voice-save" disabled>${icon("check", 14)}Save my voice</button>
      </div>
      <audio id="my-voice-take" controls hidden style="width:100%;margin-bottom:8px;"></audio>
      ${mine.map((x) => `
        <div class="row-item" style="padding:8px 0;">
          <span><strong>${esc(x.label)}</strong>${isDefault(x.id) ? ` <span class="badge">Default</span>` : ""}</span>
          <div class="idea-actions">
            ${["hinglish", "gu", "en"].map((k) => `<button type="button" class="btn btn-secondary btn-sm" data-listen="${esc(x.id)}" data-sample="${k}">${icon("play", 14)}${esc(v.samples[k].label)}</button>`).join("")}
            ${isDefault(x.id) ? "" : `<button type="button" class="btn btn-sm" data-use-everywhere="${esc(x.id)}" data-label="${esc(x.label)}">${icon("star", 14)}Use as default</button>`}
            <button type="button" class="btn btn-secondary btn-sm" data-delete-mine="${esc(x.id.slice("elevenlabs:".length))}" aria-label="Delete ${esc(x.label)}">${icon("trash", 14)}</button>
          </div>
        </div>`).join("")}`
    : `<p class="hint" style="margin:4px 0 12px;">Want scripts read in your own voice? Add an ElevenLabs key under Advanced above (voice cloning needs their Starter plan or higher), then record yourself here.</p>`}
    <div class="grid-2" style="margin-bottom:6px;">
      ${modes.map(([val, label, desc]) => `
        <label class="choice-card">
          <input type="radio" name="voice-mode" value="${val}" ${v.selected.mode === val ? "checked" : ""} />
          <span><strong>${esc(label)}</strong><span class="hint">${esc(desc)}</span></span>
        </label>`).join("")}
    </div>
    ${Object.entries(v.languages).map(([lang, label]) => {
      const samples = (VOICE_SAMPLES[lang] || []).filter((k) => v.samples[k]);
      return `
        <div class="sub-title" style="display:flex;align-items:center;gap:6px;">${icon("globe", 13)}${esc(label)}</div>
        ${samples.map((k) => `<p class="hint" style="margin-top:4px;">${esc(v.samples[k].label)}: “${esc(v.samples[k].text)}”</p>`).join("")}
        ${v.voices.filter((x) => (x.langs ? x.langs.includes(lang) : x.lang === lang || x.lang === "any")).map((x) => `
          <div class="row-item" style="padding:8px 0;">
            <label class="voice-pick">
              <input type="radio" name="voice-${esc(lang)}" value="${esc(x.id)}" data-lang="${esc(lang)}" data-label="${esc(x.label)}" ${v.selected[lang] === x.id ? "checked" : ""} />
              <strong>${esc(x.label)}</strong>
              <span class="badge">${esc(x.provider)}</span>
            </label>
            <div class="idea-actions">
              ${samples.map((k) => `<button type="button" class="btn btn-secondary btn-sm" data-listen="${esc(x.id)}" data-sample="${esc(k)}">${icon("play", 14)}Listen${samples.length > 1 ? ` · ${esc(v.samples[k].label)}` : ""}</button>`).join("")}
            </div>
          </div>`).join("")}`;
    }).join("")}`;
  card.querySelectorAll('input[name="voice-mode"]').forEach((r) => {
    r.onchange = async () => {
      try {
        await api("/api/settings", { method: "POST", body: JSON.stringify({ voice_mode: r.value }) });
        showToast(r.value === "per_line" ? "Each line now uses its language's voice" : "One voice per video");
      } catch (err) { showToast(err.message, true); renderVoicesCard(card); }
    };
  });
  card.querySelectorAll("input[data-lang]").forEach((r) => {
    r.onchange = async () => {
      try {
        await api("/api/settings", { method: "POST", body: JSON.stringify({ [`voice_${r.dataset.lang}`]: r.value }) });
        showToast(`${v.languages[r.dataset.lang]} voice: ${r.dataset.label}`);
      } catch (err) { showToast(err.message, true); renderVoicesCard(card); }
    };
  });
  card.querySelectorAll("[data-listen]").forEach((b) => { b.onclick = () => playVoicePreview(b); });
  card.querySelectorAll("[data-use-everywhere]").forEach((b) => {
    b.onclick = async () => {
      const id = b.dataset.useEverywhere;
      try {
        await api("/api/settings", { method: "POST", body: JSON.stringify(Object.fromEntries(langsOf(id).map((lang) => [`voice_${lang}`, id]))) });
        showToast(`${b.dataset.label} now reads every script`);
        renderVoicesCard(card);
      } catch (err) { showToast(err.message, true); }
    };
  });
  card.querySelectorAll("[data-delete-mine]").forEach((b) => {
    b.onclick = async () => {
      if (!confirm(`Delete this voice?${b.dataset.deleteMine.startsWith("cb-") ? "" : " It is also removed from your ElevenLabs account."} Languages that used it go back to the natural voice.`)) return;
      try {
        await api(`/api/voices/mine/${encodeURIComponent(b.dataset.deleteMine)}`, { method: "DELETE" });
        renderVoicesCard(card);
      } catch (err) { showToast(err.message, true); }
    };
  });
  if (v.can_clone) bindMyVoiceRecorder(card);
}

// Record a sample of the user's own voice and save it as a voice (cloned on ElevenLabs).
function bindMyVoiceRecorder(card) {
  const recBtn = card.querySelector("#my-voice-rec");
  const timeEl = card.querySelector("#my-voice-time");
  const saveBtn = card.querySelector("#my-voice-save");
  const nameEl = card.querySelector("#my-voice-name");
  const takeEl = card.querySelector("#my-voice-take");
  let rec = null;
  let take = null;
  let seconds = 0;
  const canSave = () => { saveBtn.disabled = !take || seconds < 30 || !nameEl.value.trim(); };
  const stop = () => { if (rec?.state === "recording") rec.stop(); };
  nameEl.oninput = canSave;
  recBtn.onclick = async () => {
    if (rec?.state === "recording") return stop();
    let stream;
    try {
      // the browser's noise suppression and auto gain change how you sound, so the clone gets the raw voice
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
    } catch (err) {
      showToast(`Microphone: ${err.message}`, true);
      return;
    }
    const chunks = [];
    take = null;
    seconds = 0;
    takeEl.hidden = true;
    canSave();
    rec = new MediaRecorder(stream, { mimeType: "audio/webm;codecs=opus", audioBitsPerSecond: 128000 });
    const ticker = setInterval(() => {
      if (!recBtn.isConnected) return stop(); // left Settings, or the card re-rendered, while recording
      seconds += 1;
      timeEl.textContent = `Recording ${fmtDuration(seconds)}${seconds < 60 ? " — keep going to 1 minute or more" : ""}`;
      if (seconds >= 180) stop(); // a longer sample does not make the voice better
    }, 1000);
    rec.ondataavailable = (e) => chunks.push(e.data);
    rec.onstop = () => {
      clearInterval(ticker);
      stream.getTracks().forEach((t) => t.stop());
      take = new Blob(chunks, { type: "audio/webm" });
      if (takeEl.src) URL.revokeObjectURL(takeEl.src);
      takeEl.src = URL.createObjectURL(take);
      takeEl.hidden = false;
      recBtn.innerHTML = `${icon("mic", 14)}Record again`;
      timeEl.textContent = seconds < 30 ? `${seconds}s is too short. Record at least 30 seconds.` : `${fmtDuration(seconds)} recorded. Play it back, then save.`;
      canSave();
    };
    rec.start(1000);
    recBtn.innerHTML = `${icon("stop", 14)}Stop`;
    timeEl.textContent = "Recording 0:00";
  };
  saveBtn.onclick = async () => {
    saveBtn.disabled = true;
    saveBtn.innerHTML = `${icon("loader", 14)}Making your voice…`;
    const form = new FormData();
    form.append("name", nameEl.value.trim());
    form.append("sample", take, "my-voice.webm");
    try {
      await api("/api/voices/mine", { method: "POST", body: form });
      showToast("Your voice is ready. Listen to it, then press Use as default.");
      renderVoicesCard(card);
    } catch (err) {
      showToast(err.message, true);
      saveBtn.innerHTML = `${icon("check", 14)}Save my voice`;
      canSave();
    }
  };
}

async function renderDatabaseCard(card) {
  if (!card) return;
  let info;
  try {
    info = await api("/api/settings/database/info");
  } catch (err) {
    card.innerHTML = `<h2 class="card-title" style="margin-bottom:6px;">Database backup &amp; import</h2><p class="hint">${esc(err.message)}</p>`;
    return;
  }
  const c = info.counts || {};
  card.innerHTML = `
    <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:6px;">
      <h2 class="card-title">Database backup &amp; import</h2>
      <span class="badge tabular-nums">${fmtBytes(info.size_bytes || 0)}</span>
    </div>
    <p class="hint" style="margin-bottom:12px;">Download a consistent SQLite backup (.db) to move your data to another device, or import an existing backup. Your current database is automatically backed up before any import.</p>
    <div class="path-box" style="margin-bottom:12px;flex-wrap:wrap;">
      <code title="${esc(info.path)}">${esc(info.path)}</code>
      <button type="button" class="btn btn-secondary btn-sm" id="btn-db-export">Download DB</button>
      <button type="button" class="btn btn-sm" id="btn-db-import">Import DB</button>
      <input type="file" id="db-import-file" accept=".db,.sqlite,.sqlite3,application/octet-stream" hidden />
    </div>
    <div class="hint tabular-nums" style="margin-bottom:6px;">
      ${fmtNum(c.channels)} channel${c.channels === 1 ? "" : "s"} · ${fmtNum(c.videos)} videos · ${fmtNum(c.assets)} assets · ${fmtNum(c.jobs)} jobs
    </div>
    ${info.reconnect_youtube_needed ? `<div class="notice" style="margin-top:10px;margin-bottom:0;">An imported YouTube channel needs to be reconnected once in the YouTube / Google section above (OAuth tokens are encrypted per computer).</div>` : ""}
    <div id="db-import-notice"></div>
  `;

  card.querySelector("#btn-db-export").onclick = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const authHeader = desktop.apiToken ? { Authorization: `Bearer ${desktop.apiToken}` } : {};
      const resp = await fetch(`${desktop.apiBase}/api/settings/database/export`, { headers: authHeader });
      showToast(`Backup downloaded: ${await saveDownload(resp, "creator-studio-backup.db")}`);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  };

  const fileInput = card.querySelector("#db-import-file");
  card.querySelector("#btn-db-import").onclick = () => fileInput.click();
  fileInput.onchange = async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    const confirmed = window.confirm(
      `Replace the current local database with "${file.name}"?\n\nA safety backup of your current database will be saved automatically in your app backups folder first.`
    );
    if (!confirmed) return;

    const noticeEl = card.querySelector("#db-import-notice");
    const importBtn = card.querySelector("#btn-db-import");
    importBtn.disabled = true;
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await api("/api/settings/database/import", { method: "POST", body: form });
      const ic = res.counts || {};
      showToast(`Database imported (${ic.videos || 0} videos, ${ic.assets || 0} assets)`);
      await refreshBootstrap();
      await renderDatabaseCard(card);
      state.refreshStatus?.();
      const updatedNotice = card.querySelector("#db-import-notice");
      if (updatedNotice) {
        updatedNotice.innerHTML = `<div class="notice ok" style="margin-top:10px;margin-bottom:0;">
          Imported ${fmtNum(ic.channels)} channel(s), ${fmtNum(ic.videos)} video(s), and ${fmtNum(ic.assets)} asset(s).
          ${res.backup_path ? `<div class="hint" style="margin-top:4px;">Safety backup saved to <code>${esc(res.backup_path)}</code></div>` : ""}
        </div>`;
      }
    } catch (err) {
      showToast(err.message, true);
      if (noticeEl) {
        noticeEl.innerHTML = `<div class="notice bad" style="margin-top:10px;margin-bottom:0;">${esc(err.message)}</div>`;
      }
      importBtn.disabled = false;
    }
  };
}

// Save a file response through a download link; returns the name the server gave the file.
async function saveDownload(resp, fallbackName) {
  if (!resp.ok) throw new Error(errorText(await resp.json().catch(() => ({})), resp.status));
  const match = (resp.headers.get("content-disposition") || "").match(/filename="?([^"]+)"?/i);
  const filename = match ? match[1] : fallbackName;
  const url = URL.createObjectURL(await resp.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return filename;
}

// ---------- Settings: Share pack ----------
const PACK_GROUPS = { music: "Music", sfx: "Sound effects", broll: "B-roll", image: "Images", logo: "Logos", face: "Face clips", font: "Fonts" };

// Grouped tick-box list with a select-all per group and a live "N selected · size" total.
// groups: [{ key, label, items: [{ id, title, size, media, note (trusted HTML), disabled }] }]; `media` bytes count only
// while the optional `toggle` box is ticked. onSubmit({ [groupKey]: [ids] }, toggleOn) closes the modal when it resolves.
function openPackModal({ heading, hint, groups, ticked, toggle, action, onSubmit, onCancel }) {
  document.getElementById("pack-modal")?.remove();
  const shown = groups.filter((g) => g.items.length);
  const backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";
  backdrop.id = "pack-modal";
  backdrop.innerHTML = `
    <div class="modal-card" style="max-width:640px;" role="dialog" aria-modal="true" aria-labelledby="pack-heading">
      <div class="modal-header">
        <div><h2 id="pack-heading">${esc(heading)}</h2><div class="hint">${esc(hint)}</div></div>
        <button type="button" class="modal-close" id="pack-close" aria-label="Close">&times;</button>
      </div>
      <div class="modal-body">
        ${shown.length ? shown.map((g) => `
          <div class="table-wrap" data-group="${esc(g.key)}"><table class="data-table">
            <thead><tr>
              <th style="width:32px;"><input type="checkbox" class="pack-all" aria-label="Select all ${esc(g.label)}" /></th>
              <th>${esc(g.label)} <span class="badge tabular-nums">${g.items.length}</span> <span class="pack-count tabular-nums"></span></th>
              <th style="text-align:right;">Size</th>
            </tr></thead>
            <tbody>${g.items.map((i) => `
              <tr>
                <td><input type="checkbox" class="pack-pick" value="${esc(i.id)}" data-size="${Number(i.size) || 0}" data-media="${Number(i.media) || 0}" ${i.disabled ? "disabled" : ticked ? "checked" : ""} aria-label="Select ${esc(i.title)}" /></td>
                <td><strong>${esc(i.title)}</strong> ${i.note || ""}</td>
                <td class="tabular-nums hint" style="text-align:right;white-space:nowrap;">${fmtBytes((Number(i.size) || 0) + (Number(i.media) || 0))}</td>
              </tr>`).join("")}</tbody>
          </table></div>`).join("") : `<p class="hint">Nothing here yet.</p>`}
        ${toggle && shown.length ? `<label class="check-row"><input type="checkbox" id="pack-toggle" checked /> ${esc(toggle)}</label>` : ""}
      </div>
      <div class="modal-footer">
        <span class="hint tabular-nums" id="pack-total" style="margin-right:auto;"></span>
        <button type="button" class="btn btn-secondary btn-sm" id="pack-cancel">Cancel</button>
        <button type="button" class="btn btn-sm" id="pack-go">${esc(action)}</button>
      </div>
    </div>`;
  document.body.appendChild(backdrop);

  const go = backdrop.querySelector("#pack-go");
  const toggleBox = backdrop.querySelector("#pack-toggle");
  const groupEls = [...backdrop.querySelectorAll("[data-group]")];
  const picks = (g) => [...g.querySelectorAll(".pack-pick:not(:disabled)")];
  const sync = () => {
    let n = 0;
    let bytes = 0;
    groupEls.forEach((g) => {
      const all = picks(g);
      const on = all.filter((c) => c.checked);
      const allBox = g.querySelector(".pack-all");
      allBox.checked = on.length > 0 && on.length === all.length;
      allBox.indeterminate = on.length > 0 && on.length < all.length;
      allBox.disabled = !all.length;
      g.querySelector(".pack-count").textContent = on.length ? `· ${on.length} ticked` : "";
      n += on.length;
      on.forEach((c) => { bytes += Number(c.dataset.size) + (toggleBox && !toggleBox.checked ? 0 : Number(c.dataset.media)); });
    });
    backdrop.querySelector("#pack-total").textContent = `${n} selected · ${fmtBytes(bytes)}`;
    go.disabled = n === 0;
  };
  groupEls.forEach((g) => {
    const allBox = g.querySelector(".pack-all");
    allBox.onchange = () => { picks(g).forEach((c) => { c.checked = allBox.checked; }); sync(); };
  });
  backdrop.querySelectorAll(".pack-pick").forEach((c) => { c.onchange = sync; });
  if (toggleBox) toggleBox.onchange = sync;
  sync();

  let busy = false;
  const close = (submitted) => {
    if (busy) return;
    backdrop.remove();
    if (submitted !== true) onCancel?.();
  };
  backdrop.querySelector("#pack-close").onclick = close;
  backdrop.querySelector("#pack-cancel").onclick = close;
  backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });
  go.onclick = async () => {
    const chosen = Object.fromEntries(groupEls.map((g) => [g.dataset.group, picks(g).filter((c) => c.checked).map((c) => Number(c.value))]));
    busy = true;
    go.disabled = true;
    go.textContent = "Working…";
    try {
      await onSubmit(chosen, toggleBox ? toggleBox.checked : true);
      busy = false;
      close(true);
    } catch (err) {
      busy = false;
      showToast(err.message, true);
      go.textContent = action;
      sync();
    }
  };
}

// Library files grouped by kind, then scripts; assetItem / scriptItem turn one row into a modal item.
function packGroups(assets, scripts, assetItem, scriptItem) {
  return [
    ...Object.entries(PACK_GROUPS).map(([key, label]) => ({ key, label, items: assets.filter((a) => a.kind === key).map(assetItem) })),
    { key: "scripts", label: "Scripts & videos", items: scripts.map(scriptItem) },
  ];
}

function packSelection(chosen) {
  const { scripts = [], ...kinds } = chosen;
  return { assets: Object.values(kinds).flat(), scripts };
}

async function exportSharePack() {
  const d = await api("/api/share-pack");
  openPackModal({
    heading: "Export pack",
    hint: "Tick what to send. You get one .zip with the files; the other person imports it in Settings.",
    groups: packGroups(d.assets, d.scripts,
      (a) => ({ id: a.id, title: a.title, size: a.size_bytes, disabled: !a.file_exists,
                note: a.file_exists ? "" : `<span class="badge badge-red">File missing</span>` }),
      (s) => ({ id: s.id, title: s.title, media: s.media_bytes, note: `<span class="badge">${esc(s.kind)}</span>` })),
    toggle: "Include video and thumbnail files",
    action: "Export pack",
    onSubmit: async (chosen, withMedia) => {
      const { assets, scripts } = packSelection(chosen);
      const resp = await fetch(`${desktop.apiBase}/api/share-pack/export`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...(desktop.apiToken ? { Authorization: `Bearer ${desktop.apiToken}` } : {}) },
        body: JSON.stringify({ asset_ids: assets, script_ids: scripts, include_media: withMedia }),
      });
      showToast(`Pack downloaded: ${await saveDownload(resp, "creator-studio-pack.zip")}`);
    },
  });
}

async function importSharePack(file, card) {
  const form = new FormData();
  form.append("file", file);
  const p = await api("/api/share-pack/inspect", { method: "POST", body: form });
  openPackModal({
    heading: "Import pack",
    hint: `${file.name}: ticked items are added to your library. Nothing you already have is replaced.`,
    groups: packGroups(p.assets, p.scripts,
      (a) => ({ id: a.index, title: a.title, size: a.size_bytes,
                note: a.duplicate ? `<span class="badge badge-amber">Already in library</span>` : "" }),
      (s) => ({ id: s.index, title: s.title, size: s.size_bytes, note: s.has_video ? `<span class="badge">With video</span>` : "" })),
    ticked: true,
    action: "Import selected",
    onCancel: () => api(`/api/share-pack/import/${encodeURIComponent(p.token)}`, { method: "DELETE" }).catch(() => {}),
    onSubmit: async (chosen) => {
      const res = await api("/api/share-pack/import", { method: "POST", body: JSON.stringify({ token: p.token, ...packSelection(chosen) }) });
      const { assets: na, scripts: ns } = res.imported;
      const skipped = res.skipped.length ? ` · ${res.skipped.length} skipped` : "";
      showToast(`Imported ${na} asset${na === 1 ? "" : "s"} and ${ns} script${ns === 1 ? "" : "s"}${skipped}`);
      card.querySelector("#pack-notice").innerHTML = `<div class="notice ${res.skipped.length ? "" : "ok"}" style="margin-top:10px;margin-bottom:0;">
        Added ${fmtNum(na)} library file${na === 1 ? "" : "s"} and ${fmtNum(ns)} script${ns === 1 ? "" : "s"}. Find them in the Asset library and Content library.${na ? " Confirm each file's licence there before you use it." : ""}
        ${res.skipped.map((s) => `<div class="hint" style="margin-top:4px;">Skipped ${esc(s.title)}: ${esc(s.reason)}</div>`).join("")}
      </div>`;
      renderDatabaseCard(document.getElementById("db-card"));
    },
  });
}

function renderSharePackCard(card) {
  if (!card) return;
  card.innerHTML = `
    <h2 class="card-title" style="margin-bottom:4px;">Share pack</h2>
    <p class="hint" style="margin-bottom:12px;">Send chosen library files (music, B-roll, logos, fonts…) and scripts with their videos to someone as one .zip. Importing a pack only adds; it never replaces your data. For a full copy of everything, use the database backup above.</p>
    <div style="display:flex;gap:8px;flex-wrap:wrap;">
      <button type="button" class="btn btn-secondary btn-sm" id="btn-pack-export">Export pack</button>
      <button type="button" class="btn btn-sm" id="btn-pack-import">Import pack</button>
      <input type="file" id="pack-import-file" accept=".zip,application/zip" hidden />
    </div>
    <div id="pack-notice"></div>`;
  const run = async (btn, work) => {
    btn.disabled = true;
    try { await work(); } catch (err) { showToast(err.message, true); } finally { btn.disabled = false; }
  };
  card.querySelector("#btn-pack-export").onclick = (e) => run(e.currentTarget, exportSharePack);
  const fileInput = card.querySelector("#pack-import-file");
  const importBtn = card.querySelector("#btn-pack-import");
  importBtn.onclick = () => fileInput.click();
  fileInput.onchange = (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (file) run(importBtn, () => importSharePack(file, card));
  };
}

// System status + YouTube cards share one /api/system call.
async function renderStatus() {
  const [sys, s] = await Promise.all([api("/api/system"), api("/api/settings")]);
  const sysCard = document.getElementById("sys-card");
  const ytCard = document.getElementById("yt-card");
  if (!sysCard || !ytCard) return;

  const dotClass = { ok: "on", warn: "warn", bad: "bad", off: "" };
  const summary = sys.needs_attention
    ? `<span class="status-pill status-queued">${sys.needs_attention} need${sys.needs_attention === 1 ? "s" : ""} attention</span>`
    : `<span class="status-pill status-done">All good</span>`;
  sysCard.innerHTML = `
    <div class="card-header">
      <div style="display:flex;align-items:center;gap:12px;"><h2 class="card-title">System status</h2>${summary}</div>
      <button class="btn btn-secondary btn-sm" id="sys-recheck">Re-check</button>
    </div>
    <div class="card-body">
      ${sys.checks.map((c) => `
        <div class="row-item">
          <div style="display:flex;gap:12px;align-items:flex-start;min-width:0;">
            <span class="dot ${dotClass[c.status]}" style="margin-top:6px;"></span>
            <div class="meta"><strong>${esc(c.label)}</strong><span class="hint" style="word-break:break-word;">${esc(c.detail)}</span></div>
          </div>
          ${c.target && c.status !== "ok" ? `<button class="btn btn-secondary btn-sm" data-goto="${esc(c.target)}">${c.status === "off" ? "Set up" : "Fix"}</button>` : ""}
        </div>`).join("")}
    </div>`;
  sysCard.querySelector("#sys-recheck").onclick = () => { showToast("Checking..."); renderStatus(); };
  sysCard.querySelectorAll("[data-goto]").forEach((b) => {
    b.onclick = () => {
      const el = document.getElementById(b.getAttribute("data-goto"));
      if (el.tagName === "DETAILS") el.open = true;
      el.scrollIntoView({ behavior: "smooth", block: "start" });
    };
  });

  const yt = sys.youtube;
  ytCard.innerHTML = `
    <div style="display:flex;align-items:center;gap:12px;margin-bottom:4px;">
      <h2 class="card-title">YouTube / Google</h2>
      ${yt.channels.length ? `<span class="status-pill status-done">Connected</span>` : `<span class="status-pill">Not connected</span>`}
    </div>
    <p class="hint" style="margin-bottom:14px;">Optional. Connect your channel to see views, likes and comments in Channel analytics. Files are never uploaded to Google.</p>
    ${yt.channels.map((c) => `
      <div class="row-item">
        <div class="meta"><strong>${esc(c.title)}</strong><span class="hint">YouTube channel · Last synced ${esc(fmtRelative(c.last_synced_at))}</span></div>
        <button class="btn btn-secondary btn-sm" data-disconnect="${c.id}">Disconnect</button>
      </div>`).join("")}
    <div class="path-box" style="margin:${yt.channels.length ? 12 : 0}px 0 14px;flex-wrap:wrap;justify-content:space-between;">
      <div style="flex:1;min-width:220px;">
        <strong>Auto-sync interval (local DB cache)</strong>
        <div class="hint">Dashboard and Analytics always read from local DB. YouTube API is only called on schedule or when you click Sync now.</div>
      </div>
      <select id="yt-sync-interval" style="width:auto;min-width:190px;">
        <option value="0" ${Number(s.sync_interval_minutes) === 0 ? "selected" : ""}>Manual only (Off)</option>
        <option value="5" ${Number(s.sync_interval_minutes) === 5 ? "selected" : ""}>Every 5 minutes</option>
        <option value="15" ${Number(s.sync_interval_minutes) === 15 ? "selected" : ""}>Every 15 minutes</option>
        <option value="60" ${Number(s.sync_interval_minutes) === 60 ? "selected" : ""}>Every 1 hour</option>
      </select>
    </div>
    <div class="path-box" style="margin:0 0 14px;flex-wrap:wrap;justify-content:space-between;">
      <div style="flex:1;min-width:220px;">
        <strong>Idea refresh</strong>
        <div class="hint">How often video ideas for your niche are refreshed in the background.</div>
      </div>
      <select id="idea-refresh-select" style="width:auto;min-width:190px;">
        ${[[0, "Manual only (Off)"], [360, "Every 6 hours"], [1440, "Daily"], [10080, "Weekly"]].map(([v, l]) => `<option value="${v}" ${Number(s.idea_refresh_minutes) === v ? "selected" : ""}>${l}</option>`).join("")}
      </select>
    </div>
    ${state.ytWarning ? `<div class="notice">${esc(state.ytWarning)}</div>` : ""}
    <div class="path-box" style="margin:${yt.channels.length ? 16 : 0}px 0 14px;flex-wrap:wrap;">
      <div style="flex:1;min-width:240px;">
        <strong>Easiest: upload the JSON file from Google</strong>
        <div class="hint">${yt.configured ? "Credentials are saved. Upload a new file to replace them." : "Client ID and Secret fill in automatically."}</div>
      </div>
      <button type="button" class="btn btn-secondary btn-sm" id="yt-open-console">Open Google Cloud</button>
      <button type="button" class="btn btn-sm" id="yt-upload">Upload JSON</button>
      <input type="file" id="yt-file" accept=".json,application/json" hidden />
    </div>
    <details style="margin-bottom:14px;">
      <summary class="hint" style="cursor:pointer;">How do I get this file? (4 steps)</summary>
      <ol class="hint" style="margin:8px 0 0;padding-left:20px;line-height:1.8;">
        <li>Open Google Cloud Console and create (or pick) a project.</li>
        <li>APIs &amp; Services &rarr; Library &rarr; enable <strong>YouTube Data API v3</strong> and <strong>YouTube Analytics API</strong>.</li>
        <li>APIs &amp; Services &rarr; Credentials &rarr; Create credentials &rarr; <strong>OAuth client ID</strong> &rarr; type <strong>Desktop app</strong>.</li>
        <li>Click the download icon next to the new client (<strong>Download JSON</strong>) and upload that file here.</li>
      </ol>
    </details>
    <form class="form" id="yt-form">
      <p class="hint">Or paste them by hand. Using a <em>Web</em> client? Add this redirect URI to it:</p>
      <div style="display:flex;gap:8px;">
        <input type="text" readonly value="${esc(s.google_redirect_uri)}" id="redirect-uri-box" />
        <button type="button" class="btn btn-secondary" id="btn-copy-uri">Copy</button>
      </div>
      <div class="grid-2" style="margin-bottom:0;">
        <div class="field"><label class="field-label">Google Client ID</label><input type="text" name="google_client_id" value="${esc(s.google_client_id)}" placeholder="1234567890-xxxx.apps.googleusercontent.com" /></div>
        <div class="field"><label class="field-label"><span>Google Client Secret</span><span class="hint">${yt.configured ? "Saved" : "Not set"}</span></label><input type="password" name="google_client_secret" placeholder="${yt.configured ? "•••••••• (blank keeps existing)" : "GOCSPX-..."}" /></div>
      </div>
      <div style="display:flex;gap:10px;flex-wrap:wrap;">
        <button type="submit" class="btn btn-secondary" id="yt-save">Save</button>
        <button type="button" class="btn" id="yt-connect">${yt.channels.length ? "Connect another channel" : "Connect YouTube channel"}</button>
      </div>
    </form>`;
  document.getElementById("btn-copy-uri").onclick = async () => {
    await navigator.clipboard.writeText(document.getElementById("redirect-uri-box").value).catch(() => {});
    showToast("Redirect URI copied");
  };
  document.getElementById("yt-open-console").onclick = () => desktop.openExternal("https://console.cloud.google.com/apis/credentials");
  document.getElementById("yt-upload").onclick = () => document.getElementById("yt-file").click();
  document.getElementById("yt-file").onchange = async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    try {
      const res = await api("/api/settings/google-json", { method: "POST", body: JSON.stringify({ json_text: await file.text() }) });
      state.ytWarning = res.warning;
      showToast(`Credentials loaded from ${file.name}`);
    } catch (err) {
      state.ytWarning = "";
      showToast(err.message, true);
    }
    renderStatus();
  };
  const saveYt = async () => {
    const payload = Object.fromEntries(new FormData(document.getElementById("yt-form")).entries());
    payload.setup_dismissed = true;
    state.ytWarning = "";
    return api("/api/settings", { method: "POST", body: JSON.stringify(payload) });
  };
  document.getElementById("yt-form").onsubmit = async (e) => {
    e.preventDefault();
    await saveYt();
    showToast("Google credentials saved");
    renderStatus();
  };
  document.getElementById("yt-connect").onclick = async () => {
    const saved = await saveYt();
    if (!saved.google_configured) return showToast("Enter both Client ID and Client Secret first.");
    showToast("Finish signing in in your browser, then come back here.");
    desktop.openExternal(`${desktop.apiBase}/channel/connect`);
  };
  const ideaRefreshEl = document.getElementById("idea-refresh-select");
  if (ideaRefreshEl) {
    ideaRefreshEl.onchange = async () => {
      const minutes = Number(ideaRefreshEl.value);
      await api("/api/settings", { method: "POST", body: JSON.stringify({ idea_refresh_minutes: minutes }) });
      showToast(minutes > 0 ? "Idea refresh schedule saved" : "Idea auto-refresh turned off");
    };
  }
  const syncIntervalEl = document.getElementById("yt-sync-interval");
  if (syncIntervalEl) {
    syncIntervalEl.onchange = async () => {
      const minutes = Number(syncIntervalEl.value);
      await api("/api/settings", {
        method: "POST",
        body: JSON.stringify({ sync_interval_minutes: minutes }),
      });
      await refreshBootstrap();
      showToast(minutes > 0 ? `Auto-sync set to every ${minutes >= 60 ? "1 hour" : `${minutes} min`}` : "Auto-sync turned off (manual only)");
    };
  }
  ytCard.querySelectorAll("[data-disconnect]").forEach((b) => {
    b.onclick = async () => {
      await api(`/api/channel/${b.getAttribute("data-disconnect")}`, { method: "DELETE" });
      showToast("Channel disconnected");
      await refreshBootstrap();
      renderStatus();
    };
  });
}

async function saveModel(model, modelInput) {
  await api("/api/settings", { method: "POST", body: JSON.stringify({ llm_model: model, setup_dismissed: true }) });
  modelInput.value = model;
  await refreshBootstrap();
}

async function renderLocalAi(card, modelInput) {
  const st = await api("/api/llm/status");
  const installed = new Set(st.models.map((m) => m.name));
  const active = st.active_model.startsWith("ollama/") ? st.active_model.slice(7) : "";
  const cloudActive = st.active_model && !st.active_model.startsWith("ollama/");

  const banner = st.running
    ? `<div class="notice ok">Ollama is running. ${st.models.length} model${st.models.length === 1 ? "" : "s"} installed.</div>`
    : st.app_installed
      ? `<div class="notice">Ollama is installed but not running. Open the <strong>Ollama</strong> app from Applications, then press Refresh.</div>`
      : `<div class="notice">Ollama is not installed. It is free and runs AI on your Mac, with no API key. Install it, open it once, then press Refresh.</div>`;

  card.innerHTML = `
    <div class="card-header">
      <div>
        <h2 class="card-title">Local AI (Ollama)</h2>
        <div class="hint">Used for auto-tagging videos and future script writing.</div>
      </div>
      <div class="page-actions">
        ${!st.app_installed && !st.running ? `<button class="btn btn-sm" id="ai-install">Download Ollama</button>` : ""}
        <button class="btn btn-secondary btn-sm" id="ai-refresh">Refresh</button>
      </div>
    </div>
    <div class="card-body">
      ${banner}
      ${cloudActive ? `<p class="hint" style="margin-bottom:10px;">Currently using cloud model <strong>${esc(st.active_model)}</strong>. Pick a local model below to switch.</p>` : ""}

      ${st.models.length ? `<div class="sub-title">Installed on this Mac</div>
        ${st.models.map((m) => `
          <div class="row-item">
            <div class="meta"><strong>${esc(m.name)}</strong><span class="hint">${m.size_gb} GB</span></div>
            <div class="side">${m.name === active
              ? `<span class="status-pill status-done">In use</span>`
              : /embed/i.test(m.name)
                ? `<span class="hint">Search model, not for writing</span>`
                : `<button class="btn btn-secondary btn-sm" data-use="${esc(m.name)}">Use this model</button>`}</div>
          </div>`).join("")}` : ""}

      <p class="hint" style="margin-top:${st.models.length ? 14 : 0}px;">${st.models.length ? "" : "No models installed yet. "}To get a model, open the Ollama app, or run <code>ollama pull qwen2.5:3b</code> in Terminal. Then press Refresh.</p>

      <div style="display:flex;align-items:center;gap:10px;margin-top:18px;flex-wrap:wrap;">
        <button class="btn btn-secondary btn-sm" id="ai-test" ${st.active_model ? "" : "disabled"}>Test current model</button>
        ${st.active_model ? `<button class="btn btn-secondary btn-sm" id="ai-off">Turn AI off</button>` : ""}
        <span class="hint" id="ai-test-out"></span>
      </div>
    </div>
  `;

  const reload = () => renderLocalAi(card, modelInput);
  state.refreshAi = reload;
  card.querySelector("#ai-refresh").onclick = () => { reload(); state.refreshStatus?.(); };
  const install = card.querySelector("#ai-install");
  if (install) install.onclick = () => desktop.openExternal("https://ollama.com/download");
  card.querySelectorAll("[data-use]").forEach((b) => {
    b.onclick = async () => {
      await saveModel(`ollama/${b.getAttribute("data-use")}`, modelInput);
      showToast(`Now using ${b.getAttribute("data-use")}`);
      reload();
      state.refreshStatus?.();
    };
  });
  const off = card.querySelector("#ai-off");
  if (off) off.onclick = async () => { await saveModel("", modelInput); showToast("AI turned off"); reload(); state.refreshStatus?.(); };
  card.querySelector("#ai-test").onclick = async (e) => {
    const out = card.querySelector("#ai-test-out");
    e.target.disabled = true;
    out.style.color = "";
    out.textContent = "Testing... the first run can take a minute while the model loads.";
    const r = await api("/api/llm/test", { method: "POST" });
    out.style.color = r.ok ? "var(--green)" : "var(--red)";
    out.textContent = r.ok ? `Works. Model replied: "${r.reply}"` : r.error;
    e.target.disabled = false;
  };
}

const JOBS_FILTER_LABELS = {
  all: "All jobs",
  running: "Running",
  succeeded: "Succeeded",
  failed_or_stub: "Failed / Stopped",
};

const JOB_BUTTONS = {
  pause: ["Pause", "btn-secondary", "pause"],
  resume: ["Resume", "btn-secondary", "play"],
  cancel: ["Cancel", "btn-ghost-danger", "stop"],
  restart: ["Restart", "btn-secondary", "refresh"],
  delete: ["Delete", "btn-ghost-danger", "trash"],
};

async function renderJobs(root) {
  const params = new URLSearchParams({
    status: state.jobsFilter,
    page: String(state.jobsPage),
    page_size: "15",
  });
  const data = await api(`/api/jobs?${params.toString()}`);
  const jc = data.job_counts;
  const active = state.jobsFilter;
  const failedStubCount = jc.failed + jc.needs_implementation + jc.cancelled;
  const cards = [
    { key: "all", label: "Total runs", value: jc.total, meta: "Show all jobs", tone: "" },
    { key: "running", label: "Running", value: jc.running, meta: jc.paused ? `${jc.paused} paused` : "Active right now", tone: "tone-running" },
    { key: "succeeded", label: "Succeeded", value: jc.succeeded, meta: "Completed cleanly", tone: "tone-succeeded" },
    { key: "failed_or_stub", label: "Failed / Stopped", value: failedStubCount, meta: `${jc.failed} failed · ${jc.cancelled} stopped · ${jc.needs_implementation} stub`, tone: "tone-failed" },
  ];

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Background jobs</h1>
        <p class="page-subtitle">Click any card to filter jobs by status (refreshes every 3s). Pause freezes a running render at once; an AI request that is already in flight finishes first.</p>
      </div>
      <div class="page-actions"><button type="button" class="btn btn-secondary" id="btn-jobs-clear-finished">${icon("trash")}Clear finished</button></div>
    </div>
    <div class="kpi-grid">
      ${cards.map((c) => `
        <button type="button" class="kpi-card clickable ${c.tone} ${active === c.key ? "active" : ""}" data-jobs-filter="${c.key}" aria-pressed="${active === c.key}">
          <div class="kpi-label">${esc(c.label)}</div>
          <div class="kpi-value tabular-nums">${fmtNum(c.value)}</div>
          <div class="kpi-meta">${esc(c.meta)}</div>
        </button>
      `).join("")}
    </div>
    <div class="card">
      ${active !== "all" ? `
        <div class="filter-banner">
          <span>Showing: <strong>${esc(JOBS_FILTER_LABELS[active] || active)}</strong> (${fmtNum(data.jobs_page.total)})</span>
          <button type="button" class="btn btn-secondary btn-sm" id="btn-jobs-clear-filter">Show all</button>
        </div>
      ` : ""}
      ${data.jobs.length ? `<div class="table-wrap"><table class="data-table">
        <thead><tr><th>Task</th><th>Target</th><th>Status</th><th>Started</th><th>Finished</th><th style="text-align:right;">Actions</th></tr></thead>
        <tbody>
          ${data.jobs.map((j) => `
            <tr>
              <td><strong>${esc(j.task_name)}</strong>${j.error ? `<div class="hint" style="color:var(--red);">${esc(j.error)}</div>` : ""}</td>
              <td><span class="badge">${esc(j.related_kind || "task")}${j.related_id ? ` #${j.related_id}` : ""}</span></td>
              <td><span class="status-pill status-${esc(j.status)}">${esc(j.status.replace(/_/g, " "))}</span></td>
              <td class="tabular-nums hint">${j.started_at ? new Date(j.started_at).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "—"}</td>
              <td class="tabular-nums hint">${j.finished_at ? new Date(j.finished_at).toLocaleTimeString() : "—"}</td>
              <td style="text-align:right;"><div class="idea-actions" style="flex-wrap:nowrap;justify-content:flex-end;">
                ${(j.controls || []).map((c) => `<button type="button" class="btn ${JOB_BUTTONS[c][1]} btn-sm" data-job-act="${c}" data-job-id="${j.id}">${icon(JOB_BUTTONS[c][2], 14)}${JOB_BUTTONS[c][0]}</button>`).join("")}
              </div></td>
            </tr>
          `).join("")}
        </tbody>
      </table></div>
      ${renderPagination(data.jobs_page, "jobs")}
      ` : `<div class="card-body"><div class="empty-state">${emptyIcon("clock")}
        <h3>${active === "all" ? "No background jobs yet" : `No ${esc((JOBS_FILTER_LABELS[active] || "").toLowerCase())} jobs`}</h3>
        ${active !== "all" ? `<button type="button" class="btn btn-secondary btn-sm" id="btn-jobs-empty-reset" style="margin-top:8px;">Show all jobs</button>` : ""}
      </div></div>`}
    </div>
  `;

  root.querySelectorAll("[data-jobs-filter]").forEach((btn) => {
    btn.onclick = () => {
      const picked = btn.getAttribute("data-jobs-filter");
      state.jobsFilter = (picked === state.jobsFilter && picked !== "all") ? "all" : picked;
      state.jobsPage = 1;
      renderJobs(root);
    };
  });
  root.querySelectorAll("[data-job-act]").forEach((b) => {
    b.onclick = async () => {
      const act = b.getAttribute("data-job-act");
      const id = b.getAttribute("data-job-id");
      if (act === "cancel" && !confirm("Cancel this job? Work done so far is discarded. You can Restart it later.")) return;
      b.disabled = true;
      try {
        await api(act === "delete" ? `/api/jobs/${id}` : `/api/jobs/${id}/${act}`, { method: act === "delete" ? "DELETE" : "POST" });
        if (act === "restart") showToast("Queued again.");
      } catch (err) { showToast(err.message, true); }
      renderJobs(root);
    };
  });
  document.getElementById("btn-jobs-clear-finished").onclick = async () => {
    if (!confirm("Remove every finished job from this list? Running and paused jobs stay.")) return;
    try {
      const res = await api("/api/jobs", { method: "DELETE" });
      showToast(`Cleared ${res.deleted} finished job${res.deleted === 1 ? "" : "s"}`);
    } catch (err) { showToast(err.message, true); }
    renderJobs(root);
  };
  const clearFilter = () => {
    state.jobsFilter = "all";
    state.jobsPage = 1;
    renderJobs(root);
  };
  document.getElementById("btn-jobs-clear-filter")?.addEventListener("click", clearFilter);
  document.getElementById("btn-jobs-empty-reset")?.addEventListener("click", clearFilter);

  bindPagination(root, "jobs", (page) => {
    state.jobsPage = page;
    renderJobs(root);
  });
}

// ---------- Activity dock: what is processing right now, on every page ----------
const dock = { open: false, timer: null, data: null, seen: new Map() };

function fmtSecs(sec) {
  const s = Math.max(0, Math.round(sec));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

function dockItemHtml(j) {
  const paused = j.status === "paused";
  const pct = j.progress ?? j.estimated_progress;
  const mode = paused ? "paused" : j.progress != null ? "" : j.estimated_progress != null ? "est" : "indeterminate";
  const pctLabel = paused ? "Paused" : j.progress != null ? `${Math.round(j.progress)}%` : j.estimated_progress != null ? `~${Math.round(j.estimated_progress)}% est.` : "";
  const slow = j.usual_s && j.elapsed_s > 1.3 * j.usual_s;
  const time = [
    `${fmtSecs(j.elapsed_s)} elapsed`,
    !paused && !slow && j.eta_s > 0 ? `about ${fmtSecs(j.eta_s)} left` : "",
    slow ? "taking longer than usual" : "",
  ].filter(Boolean).join(" · ");
  const r = j.related || {};
  return `
    <div class="dock-item">
      <div class="dock-item-head"><strong>${esc(j.label || j.task_name)}</strong><span class="hint tabular-nums">${esc(pctLabel)}</span></div>
      ${r.title ? `<button type="button" class="link-btn" data-dock-go="${esc(j.id)}" data-dock-key="go-${esc(j.id)}">${esc(r.title)}</button>` : ""}
      <div class="hint">${esc(j.step)}</div>
      <div class="dock-bar ${mode}" role="progressbar" aria-label="${esc(j.label || j.task_name)} progress" aria-valuemin="0" aria-valuemax="100" ${mode === "indeterminate" ? "" : `aria-valuenow="${Math.round(pct || 0)}"`}>
        <div class="dock-bar-fill" style="width:${mode === "indeterminate" ? 35 : Math.max(2, Math.min(100, pct || 0))}%"></div>
      </div>
      <div class="hint tabular-nums">${esc(time)}</div>
      ${(j.controls || []).length ? `<div class="idea-actions" style="justify-content:flex-start;">${j.controls.map((c) => `
        <button type="button" class="btn ${JOB_BUTTONS[c][1]} btn-sm" data-dock-act="${c}" data-id="${esc(j.id)}" data-dock-key="${c}-${esc(j.id)}">${icon(JOB_BUTTONS[c][2], 14)}${JOB_BUTTONS[c][0]}</button>`).join("")}</div>` : ""}
    </div>`;
}

function renderDock(data) {
  dock.data = data;
  // Toast for work that finished since the last poll (only for jobs this session has seen running).
  const now = new Map(data.items.map((j) => [j.id, j]));
  const finished = [...dock.seen.values()].filter((j) => !now.has(j.id));
  if (finished.length) showToast(`Finished: ${finished.map((j) => [j.label || j.task_name, j.related?.title].filter(Boolean).join(" — ")).join(" · ")}`);
  dock.seen = now;

  const total = data.running + data.paused + data.waiting;
  document.getElementById("activity-dock").hidden = !total;
  document.body.classList.toggle("dock-visible", total > 0);
  if (!total) setDockOpen(false);
  document.getElementById("dock-icon").innerHTML = icon(data.running ? "loader" : "clock", 16);
  const parts = [
    data.running ? `${data.running} processing` : "",
    data.paused ? `${data.paused} paused` : "",
    data.waiting ? `${data.waiting} waiting` : "",
  ].filter(Boolean).join(" · ");
  document.getElementById("dock-count").textContent = parts;
  document.getElementById("dock-panel-count").textContent = String(data.items.length);

  const list = document.getElementById("dock-list");
  const focusKey = list.contains(document.activeElement) ? document.activeElement.dataset.dockKey : null;
  list.innerHTML = data.items.length ? data.items.map(dockItemHtml).join("") : `<p class="hint" style="padding:6px 2px;">Nothing is running yet.</p>`;
  const foot = document.getElementById("dock-foot");
  foot.hidden = !data.waiting;
  foot.textContent = `${data.waiting} more waiting to start`;
  if (focusKey) list.querySelector(`[data-dock-key="${focusKey}"]`)?.focus();

  list.querySelectorAll("[data-dock-go]").forEach((b) => {
    b.onclick = () => {
      const r = now.get(Number(b.dataset.dockGo))?.related || {};
      setDockOpen(false);
      navigate(r.view || "jobs", r.view === "script-detail" ? { scriptId: r.id } : {});
    };
  });
  list.querySelectorAll("[data-dock-act]").forEach((b) => {
    b.onclick = async () => {
      const act = b.dataset.dockAct;
      if (act === "cancel" && !confirm("Cancel this job? Work done so far is discarded. You can Restart it later.")) return;
      b.disabled = true;
      try {
        await api(`/api/jobs/${b.dataset.id}/${act}`, { method: "POST" });
        if (act === "cancel") dock.seen.delete(Number(b.dataset.id)); // cancelled, not finished
      } catch (err) { showToast(err.message, true); }
      pollDock();
    };
  });
}

function setDockOpen(open) {
  dock.open = open;
  document.getElementById("activity-dock").classList.toggle("open", open);
  document.body.classList.toggle("dock-open", open);
  document.getElementById("dock-pill").setAttribute("aria-expanded", String(open));
}

// One global poll: every 2 s while something is active or the panel is open, else every 8 s; idle while hidden.
async function pollDock() {
  clearTimeout(dock.timer);
  if (!document.hidden) {
    try { renderDock(await api("/api/jobs/active")); } catch (_) { /* backend restarting: try again next tick */ }
  }
  const busy = dock.open || (dock.data && dock.data.running + dock.data.paused + dock.data.waiting > 0);
  dock.timer = setTimeout(pollDock, busy ? 2000 : 8000);
}

function initDock() {
  const root = document.getElementById("activity-dock");
  const pill = document.getElementById("dock-pill");
  pill.onclick = () => { setDockOpen(!dock.open); if (dock.open) pollDock(); };
  document.getElementById("dock-close").onclick = () => { setDockOpen(false); pill.focus(); };
  document.getElementById("dock-jobs").onclick = () => { setDockOpen(false); navigate("jobs"); };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && dock.open && !document.querySelector(".modal-backdrop")) { setDockOpen(false); pill.focus(); }
  });
  document.addEventListener("click", (e) => { if (dock.open && !root.contains(e.target)) setDockOpen(false); });
  pollDock();
}

document.querySelectorAll("[data-nav]").forEach((btn) => {
  btn.addEventListener("click", () => navigate(btn.getAttribute("data-nav")));
});

window.addEventListener("beforeunload", (e) => {
  if (state.unsavedRecording) e.preventDefault(); // main.js then asks "Keep recording / Discard and close"
  else state.stopCamera?.();
});

// Links and buttons in the views carry data-go="view": the page's security policy blocks inline onclick code.
document.addEventListener("click", (e) => {
  if (e.target.closest("[data-reconnect]")) {
    desktop.openExternal(`${desktop.apiBase}/channel/connect`);
    return showToast("Sign in in the browser, then come back here.");
  }
  const sync = e.target.closest("[data-sync-channel]");
  if (sync) return syncChannel(sync.dataset.syncChannel);
  const el = e.target.closest("[data-go]");
  if (!el) return;
  if (el.tagName === "A") e.preventDefault();
  navigate(el.dataset.go, JSON.parse(el.dataset.goOpts || "{}"));
});
document.addEventListener("change", (e) => {
  if (e.target.matches("[data-tag-video]")) return updateVideoTag(e.target.dataset.tagVideo, e.target.value);
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.target.matches("[data-go][role=link]")) e.target.click();
  if (e.key === "Escape") [...document.querySelectorAll(".modal-backdrop .modal-close")].pop()?.click();
});

// ---------- Help (words live in help.js) ----------
function openHelp() {
  document.getElementById("help-modal")?.remove();
  const steps = (list) => `<ol class="help-steps">${list.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>`;
  const page = HELP.pages[state.view];
  const backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";
  backdrop.id = "help-modal";
  backdrop.innerHTML = `
    <div class="modal-card" role="dialog" aria-modal="true" aria-labelledby="help-title">
      <div class="modal-header"><h2 id="help-title">Help</h2><button type="button" class="modal-close" aria-label="Close">&times;</button></div>
      <div class="modal-body help-body">
        ${page ? `<section class="help-here"><h3>Is page par: ${esc(page.name)}</h3><p>${esc(page.what)}</p>${steps(page.steps)}</section>` : ""}
        <section><h3>Video kaise banta hai</h3>
          <p class="hint">Peele steps me app aapka wait karta hai. Baaki sab app khud karta hai.</p>
          <ol class="help-flow">${HELP.flow.map((f) => `<li class="${f.you ? "you" : ""}"><strong>${esc(f.name)}${f.you ? ` <span class="badge badge-amber">Aap</span>` : ""}</strong><span>${esc(f.text)}</span></li>`).join("")}</ol>
        </section>
        <section class="help-two">${HELP.formats.map((f) => `<div><h3>${esc(f.name)}</h3>${steps(f.steps)}</div>`).join("")}</section>
        <section><h3>Kis kaam ke liye kya chahiye</h3><dl class="help-needs">${HELP.needs.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl></section>
        <section><h3>Sawaal</h3>${HELP.faq.map(([q, a]) => `<details><summary>${esc(q)}</summary><p>${esc(a)}</p></details>`).join("")}</section>
        <section><h3>Saare pages</h3>${Object.values(HELP.pages).map((p) => `<details><summary>${esc(p.name)} <span class="hint">${esc(p.what)}</span></summary>${steps(p.steps)}</details>`).join("")}</section>
      </div>
    </div>`;
  const close = () => { backdrop.remove(); document.getElementById("help-btn").focus(); };
  backdrop.querySelector(".modal-close").onclick = close;
  backdrop.onclick = (e) => { if (e.target === backdrop) close(); };
  document.body.appendChild(backdrop);
  backdrop.querySelector(".modal-close").focus();
}
document.getElementById("help-btn").onclick = openHelp;

const searchEl = document.getElementById("quick-search");
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) {
    e.preventDefault();
    searchEl.focus();
  }
});
searchEl.addEventListener("input", () => {
  state.pipelineQuery = searchEl.value.trim();
  state.pipelinePage = 1;
  state.dashboardAssetsPage = 1;
  if (state.view === "pipeline") drawPipelineList(document.getElementById("main-content"));
  clearTimeout(state.searchTimer);
  if (state.view === "library") state.searchTimer = setTimeout(() => navigate("library"), 180);
});
searchEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !["pipeline", "library"].includes(state.view)) navigate("pipeline");
});

desktop.onWindowFocus(() => {
  refreshBootstrap().then(() => {
    if (["dashboard", "channel"].includes(state.view) || (state.view === "trends" && state.trendsSignedOut)) navigate(state.view);
    else if (state.view === "settings") { state.refreshAi?.(); state.refreshStatus?.(); }
  }).catch(() => {});
});

(async function init() {
  initCollapsibleSidebar();
  initDock();
  await refreshBootstrap();
  await navigate(state.bootstrap.setup_needed ? "settings" : "dashboard");
})();
