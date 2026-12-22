const desktop = window.studioDesktop || {
  platform: "web",
  apiBase: "http://127.0.0.1:8084",
  apiToken: "",
  openExternal: (url) => window.open(url, "_blank"),
  onWindowFocus: () => {},
  chooseFolder: async () => null,
  openPath: () => {},
};

if (desktop.platform === "darwin") {
  document.body.classList.add("platform-darwin");
}

const state = {
  view: "dashboard",
  kindFilter: "all",
  search: "",
  searchTimer: null,
  dashboardAssetsPage: 1,
  dashboardTagsPage: 1,
  channelRange: "all",
  channelVideosPage: 1,
  channelTagsPage: 1,
  channelVideoQuery: "",
  channelTagFilter: "all",
  commentsPage: 1,
  calendarMonth: "",
  calendarSelectedDate: "",
  jobsPage: 1,
  jobsFilter: "all",
  scriptsPage: 1,
  scriptsFilter: "all",
  scriptsQuery: "",
  trendsMode: "niche",
  trendsQuery: "",
  trendsKind: "all",
  trendsOrder: "viewCount",
  trendsRegion: "IN",
  trendsPage: 1,
  trendsForceRefresh: false,
  trendsShowAllTopics: false,
  prefillUrl: "",
  prefillTitle: "",
  urlVideoMode: "short",
  defaultScriptCreateAs: "ai_video",
  activeProfileChannelId: null,
  bootstrap: null,
  tabs: {},
  activeRecordId: null,
  activeScriptId: null,
  activeCommentsVideoId: null,
  jobsTimer: null,
  refreshAi: null,
  refreshStatus: null,
  ytWarning: "",
  stopCamera: null,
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

function bindTabs(root, scope) {
  const show = (key) => {
    state.tabs[scope] = key;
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

function fmtNum(n) {
  return Number(n || 0).toLocaleString();
}

function fmtDate(iso) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.style.display = "block";
  clearTimeout(el._t);
  el._t = setTimeout(() => { el.style.display = "none"; }, 2800);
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
    throw new Error(data.detail || `Request failed (${resp.status})`);
  }
  return data;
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

function lineChart(points) {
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
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Views over time">
    <defs><linearGradient id="area-grad" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#1a73e8" stop-opacity="0.22"/><stop offset="1" stop-color="#1a73e8" stop-opacity="0"/></linearGradient></defs>
    ${grid}<path class="area" d="${area}"/><path class="line" d="${line}"/>
    <text x="${L}" y="${H - 6}">${d(points[0].date)}</text><text x="${W - R}" y="${H - 6}" text-anchor="end">${d(points[points.length - 1].date)}</text>
  </svg>`;
}

function bindOpenButtons(root) {
  root.querySelectorAll("[data-open]").forEach((b) => {
    b.onclick = () => desktop.openPath(b.getAttribute("data-open"));
  });
}

async function navigate(view, opts = {}) {
  clearInterval(state.jobsTimer);
  state.jobsTimer = null;
  state.refreshAi = null;
  state.refreshStatus = null;
  if (state.stopCamera) { state.stopCamera(); state.stopCamera = null; }
  state.view = view;
  if (opts.recordId !== undefined) state.activeRecordId = opts.recordId;
  if (opts.scriptId !== undefined) state.activeScriptId = opts.scriptId;
  if (opts.videoId !== undefined) {
    state.activeCommentsVideoId = opts.videoId;
    state.commentsPage = 1;
  }
  if (opts.channelTag !== undefined) {
    state.channelTagFilter = opts.channelTag;
    state.channelVideosPage = 1;
  }
  if (opts.channelRange !== undefined) {
    state.channelRange = opts.channelRange;
    state.channelVideosPage = 1;
    state.channelTagsPage = 1;
  }
  if (opts.prefillUrl !== undefined) state.prefillUrl = opts.prefillUrl;
  if (opts.prefillTitle !== undefined) state.prefillTitle = opts.prefillTitle;
  if (opts.urlVideoMode !== undefined) state.urlVideoMode = opts.urlVideoMode;
  if (opts.createAs !== undefined) state.defaultScriptCreateAs = opts.createAs;
  setActiveNav(
    view === "comments"
      ? "channel"
      : (view === "script-detail" || view === "scripts" || view === "record-session")
        ? "my-scripts"
        : view
  );

  const main = document.getElementById("main-content");
  try {
    if (view === "dashboard") await renderDashboard(main);
    else if (view === "library") await renderLibrary(main);
    else if (view === "calendar") await renderCalendar(main);
    else if (view === "files") await renderFiles(main);
    else if (view === "channel") await renderChannel(main);
    else if (view === "channel-profile") await renderChannelProfile(main);
    else if (view === "comments") await renderComments(main);
    else if (view === "trends") await renderTrends(main);
    else if (view === "scripts") renderScripts(main);
    else if (view === "my-scripts") await renderMyScripts(main);
    else if (view === "script-detail") await renderScriptDetail(main);
    else if (view === "url-video") renderUrlVideo(main);
    else if (view === "record-session") await renderRecordSession(main);
    else if (view === "settings") await renderSettings(main);
    else if (view === "strategy") await renderStrategy(main);
    else if (view === "pipeline") {
      await renderPipeline(main);
      state.jobsTimer = setInterval(() => {
        if (state.view === "pipeline") renderPipeline(main).catch(() => {});
      }, 3000);
    }
    else if (view === "jobs") {
      await renderJobs(main);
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
    kind: state.kindFilter,
    range: "all",
    q: state.search,
    assets_page: String(state.dashboardAssetsPage),
    assets_page_size: "8",
    tags_page: String(state.dashboardTagsPage),
    tags_page_size: "5",
    jobs_limit: "5",
  });
  const [data, sys] = await Promise.all([
    api(`/api/dashboard?${params.toString()}`),
    api("/api/system").catch(() => null),
  ]);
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
        ` : `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('settings')">Connect YouTube</button>`}
        <button class="btn btn-secondary" onclick="navigate('scripts',{createAs:'facecam'})">Record facecam</button>
        <button class="btn" onclick="navigate('scripts',{createAs:'ai_video'})">+ New script</button>
      </div>
    </div>

    ${sys && sys.needs_attention ? `<div class="notice" style="display:flex;justify-content:space-between;align-items:center;gap:12px;">
      <span>${sys.needs_attention} thing${sys.needs_attention === 1 ? "" : "s"} need${sys.needs_attention === 1 ? "s" : ""} attention (${esc(sys.checks.filter((c) => ["warn", "bad"].includes(c.status)).map((c) => c.label).join(", "))}).</span>
      <button class="btn btn-secondary btn-sm" onclick="navigate('settings')">View status</button>
    </div>` : ""}

    ${data.advisor_brief ? `
      <div class="advisor-card">
        <div class="advisor-head">
          <span class="advisor-title">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l2.4 7.2H22l-6.2 4.5 2.4 7.3L12 16.5 5.8 21l2.4-7.3L2 9.2h7.6z"/></svg>
            Studio Advisor Brief
          </span>
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <span class="hint">${data.advisor_brief.source === "ai" ? "AI review" : "Smart review"} · ${esc(fmtRelative(data.advisor_brief.generated_at))} · ${Number(data.advisor_interval_minutes || 0) > 0 ? `Every ${Number(data.advisor_interval_minutes) >= 60 ? `${Number(data.advisor_interval_minutes) / 60}h` : `${data.advisor_interval_minutes}m`}` : "Manual"}</span>
            <button type="button" class="btn btn-secondary btn-sm" id="btn-advisor-refresh" style="height:26px;padding:0 10px;font-size:11.5px;">↻ Refresh brief</button>
          </div>
        </div>
        <p class="advisor-text">${esc(data.advisor_brief.summary_text)}</p>
      </div>
    ` : ""}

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
          <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('channel')">Filter by date</button>
        </div>
        <div class="card-body">
          ${cs.connected ? lineChart(cs.trend) : `<div class="empty-state"><h3>Connect your YouTube channel</h3>See views, likes and comments here.<br /><br /><button class="btn btn-sm" onclick="navigate('channel')">Open Channel analytics</button></div>`}
        </div>
      </div>
      <div class="card">
        <div class="card-header">
          <h2 class="card-title">Content status</h2>
          <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('library')">Open library</button>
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
          <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('channel')">Open analytics</button>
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
          <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('channel')">All analytics</button>
        </div>
        <div class="card-body">
          ${cs.top_videos.length ? cs.top_videos.map((v) => `
            <div class="top-video-row">
              ${v.thumbnail_url ? `<img class="top-video-thumb" src="${esc(v.thumbnail_url)}" alt="" referrerpolicy="no-referrer" />` : `<span class="top-video-thumb"></span>`}
              <div class="top-video-meta">
                <span class="top-video-title" onclick="navigate('comments',{videoId:${v.id}})" title="${esc(v.title)}">${esc(v.title)}</span>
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
          <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('jobs')">View all jobs</button>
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
          <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('settings')">Settings</button>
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

  const advisorBtn = document.getElementById("btn-advisor-refresh");
  if (advisorBtn) {
    advisorBtn.onclick = async () => {
      advisorBtn.disabled = true;
      advisorBtn.textContent = "Reviewing...";
      try {
        await api("/api/dashboard/advisor/run", { method: "POST" });
        showToast("Studio Advisor brief updated!");
        renderDashboard(root);
      } catch (err) {
        showToast(err.message);
        advisorBtn.disabled = false;
        advisorBtn.textContent = "↻ Refresh brief";
      }
    };
  }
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
}

async function renderLibrary(root) {
  const params = new URLSearchParams({
    kind: state.kindFilter,
    range: "all",
    q: state.search,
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
        <button type="button" class="btn btn-secondary" onclick="navigate('scripts',{createAs:'facecam'})">Record facecam</button>
        <button type="button" class="btn" onclick="navigate('scripts',{createAs:'ai_video'})">+ New script</button>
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
          <button type="button" class="btn btn-ghost-danger btn-sm" id="lib-bulk-delete">Delete selected</button>
          <button type="button" class="btn btn-ghost-danger btn-sm" id="lib-bulk-delete-files">Delete selected + files</button>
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
                      <strong ${isScriptItem ? `style="cursor:pointer;color:var(--text);" onclick="navigate('script-detail',{scriptId:${a.id}})"` : ""}>${esc(a.title)}</strong>
                      ${a.error ? `<div class="hint" style="color:var(--red);">${esc(a.error)}</div>` : ""}
                    </td>
                    <td><span class="badge ${a.kind === "short" ? "badge-red" : "badge-blue"}">${esc(a.kind.toUpperCase())}</span></td>
                    <td><span class="badge">${esc(a.source_type.replace(/_/g, " "))}</span></td>
                    <td><span class="status-pill status-${esc(a.status)}">${esc(a.status.replace(/_/g, " "))}</span></td>
                    <td class="tabular-nums hint">${fmtDate(a.updated_at)}</td>
                    <td style="text-align:right;">
                      <div class="idea-actions">
                        ${isScriptItem ? `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('script-detail',{scriptId:${a.id}})">Edit</button>` : ""}
                        ${a.source_type === "facecam_recording" && a.status === "draft"
                          ? `<button type="button" class="btn btn-sm" onclick="navigate('record-session',{recordId:${a.id}})">Record</button>`
                          : a.output_path
                            ? `<button type="button" class="btn btn-secondary btn-sm" data-open="${esc(a.output_path.replace(/\/[^/]*$/, ""))}">Open folder</button>`
                            : ""}
                        <details class="row-menu">
                          <summary class="btn btn-secondary btn-sm">More</summary>
                          <div class="row-menu-list">
                            ${["failed", "needs_implementation"].includes(a.status) ? `<button type="button" data-lib-act="retry" data-id="${a.id}">Retry</button>` : ""}
                            <button type="button" data-lib-act="check" data-id="${a.id}">Run copyright check</button>
                            <button type="button" data-lib-act="pipeline" data-id="${a.id}">Send to Pipeline</button>
                            <hr />
                            <button type="button" class="danger" data-lib-act="delete" data-id="${a.id}" data-title="${esc(a.title)}">Delete</button>
                            ${a.output_path ? `<button type="button" class="danger" data-lib-act="delete-files" data-id="${a.id}" data-title="${esc(a.title)}">Delete + files</button>` : ""}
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
      ` : `<div class="empty-state"><h3>Nothing here yet</h3>Create a script video, record with the facecam, or clip a Short.</div>`}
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
    const ask = withFiles
      ? `Delete ${label} AND their video files from your Mac?\n\nThe files cannot be recovered. Anything already uploaded stays on YouTube.`
      : `Delete ${label} from your library?\n\nThe video files stay on your Mac. Anything already uploaded stays on YouTube.`;
    if (!confirm(ask)) return;
    try {
      reportDeletes(await api("/api/library/delete", { method: "POST", body: JSON.stringify({ ids, delete_files: withFiles }) }));
    } catch (err) { showToast(err.message); }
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
      try { await libActions[act](id); } catch (err) { showToast(err.message); }
      if (act !== "pipeline") renderLibrary(root);
    };
  });
  // The table scrolls sideways, which would clip a normal dropdown, so the open menu is placed with fixed positioning.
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
  if (state.closeRowMenus) document.removeEventListener("click", state.closeRowMenus);
  state.closeRowMenus = (e) => {
    if (!e.target.closest(".row-menu")) document.querySelectorAll(".row-menu[open]").forEach((d) => d.removeAttribute("open"));
  };
  document.addEventListener("click", state.closeRowMenus);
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

function _todayIso() {
  const d = new Date();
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
  if (asset.upload_status === "scheduled") return `<span class="status-pill status-draft">${asset.schedule_mode === "youtube" ? "YT Scheduled" : "Scheduled"}</span>`;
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

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Calendar &amp; Scheduler</h1>
        <p class="page-subtitle">Run pre-upload greenflag checks, schedule uploads, track upload status, and inspect daily stats.</p>
      </div>
      <div class="page-actions">
        <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('library')">Content library</button>
        <button type="button" class="btn btn-sm" onclick="navigate('scripts')">+ New script</button>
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
        ${data.unscheduled.length ? data.unscheduled.map((a, idx) => `
          <div class="row-item" style="align-items:flex-start;">
            <div class="meta" style="flex:1;cursor:pointer;" onclick="navigate('script-detail',{scriptId:${a.id}})" title="Open full content page">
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
        `).join("") : `<div class="empty-state">All items are scheduled or uploaded.</div>`}
      </div>
    </div>
  `;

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
        <div class="meta" style="flex:1;cursor:pointer;" onclick="navigate('script-detail',{scriptId:${a.id}})" title="Open full content page">
          <strong style="color:var(--accent);">${esc(a.title)}</strong>
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:4px;align-items:center;">
            ${_pipelineStageBadge(a)}
            ${a.schedule_mode === "youtube" ? `<span class="badge badge-blue">YouTube</span>` : `<span class="badge">Local</span>`}
            ${_greenflagBadge(a.copyright_check)}
            <span class="hint tabular-nums">${a.scheduled_for ? new Date(a.scheduled_for).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : ""}</span>
          </div>
          ${a.copyright_check?.details ? `<div class="hint" style="margin-top:4px;font-size:11.5px;">${esc(a.copyright_check.details)}</div>` : ""}
        </div>
        <div class="idea-actions">
          <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('script-detail',{scriptId:${a.id}})">Open</button>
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
          <span class="top-video-title" onclick="navigate('comments',{videoId:${v.id}})">${esc(v.title)}</span>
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
                <option value="youtube" selected>YouTube scheduled (recommended)</option>
                <option value="local">Local plan (calendar reminder)</option>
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
          <button type="button" class="btn btn-sm" id="sch-new-script">+ Create script</button>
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
    navigate("scripts", { createAs: "ai_video" });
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
    }
  });
}

function openScheduleModal(asset, defaultDate, calRoot, opts = {}) {
  document.getElementById("schedule-modal")?.remove();
  const baseDate = asset.scheduled_for ? asset.scheduled_for.slice(0, 10) : (defaultDate || _todayIso());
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
              <option value="local" ${asset.schedule_mode !== "youtube" ? "selected" : ""}>Local plan (safe draft / reminder)</option>
              <option value="youtube" ${asset.schedule_mode === "youtube" ? "selected" : ""}>YouTube scheduled (recommended for final publish)</option>
            </select>
            <span class="hint">Tip: Best workflow is Local plan while editing, then YouTube scheduled once final so YouTube publishes even when your Mac is off.</span>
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
      <div class="page-actions"><button class="btn" id="btn-open-root">Open in Finder</button></div>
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
          <button type="button" class="btn btn-ghost-danger btn-sm" id="files-bulk-delete">Delete selected</button>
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
                <button class="btn btn-secondary btn-sm" data-open="${esc(i.path)}">Open</button>
                <button class="btn btn-ghost-danger btn-sm" data-file-delete="${esc(i.path)}" data-size="${i.size_bytes}">Delete</button>
              </div></td>
            </tr>`).join("")}
        </tbody></table></div>`
      : `<div class="empty-state"><h3>No files yet</h3>Record a facecam video and it will appear here, ready to open.</div>`}
    </div>
  `;
  bindOpenButtons(root);
  const deleteFolders = async (paths, bytes, label) => {
    if (!confirm(`Delete ${label} (${fmtBytes(bytes)})?\n\nThis permanently deletes the folder from your Mac and cannot be undone. Items in the Content library keep their script but lose the video.`)) return;
    try {
      reportDeletes(await api("/api/files/delete", { method: "POST", body: JSON.stringify({ paths }) }));
    } catch (err) { showToast(err.message); }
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

async function chooseWorkspace(done) {
  const folder = await desktop.chooseFolder();
  if (!folder) return;
  await api("/api/settings", { method: "POST", body: JSON.stringify({ workspace_dir: folder }) });
  showToast("Files will now be saved in the new folder");
  done();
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
            <button type="button" class="btn btn-secondary btn-sm" onclick="syncChannel(${c.id})" ${c.is_syncing ? "disabled" : ""}>${c.is_syncing ? "Syncing..." : "Sync now"}</button>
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
            <h3 class="card-title" style="margin-bottom:12px;">Views trend · ${esc(data.range_label)}</h3>
            ${lineChart(c.summary.trend)}
          </div>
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
                          <div style="font-weight:500;cursor:pointer;color:var(--accent);" onclick="navigate('comments',{videoId:${v.id}})">${esc(v.title)}</div>
                          <div class="hint">${v.published_at ? new Date(v.published_at).toLocaleDateString() : "—"}</div>
                        </div>
                      </div>
                    </td>
                    <td>
                      <select onchange="updateVideoTag(${v.id}, this.value)" style="width:auto;padding:5px 8px;">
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

window.syncChannel = async (id) => {
  await api(`/api/channel/${id}/sync`, { method: "POST" });
  showToast("Channel sync queued");
  refreshBootstrap().catch(() => {});
};

window.updateVideoTag = async (videoId, tag) => {
  await api(`/api/channel/videos/${videoId}/tag`, {
    method: "POST",
    body: JSON.stringify({ content_tag: tag }),
  });
  showToast(`Tagged as ${tag}`);
  if (state.view === "channel") {
    const main = document.getElementById("main-content");
    renderChannel(main).catch(() => {});
  }
};

async function renderComments(root) {
  const data = await api(`/api/channel/videos/${state.activeCommentsVideoId}/comments?page=${state.commentsPage}&page_size=15`);
  const v = data.video;
  root.innerHTML = `
    <div style="margin-bottom:14px;"><button class="btn btn-secondary btn-sm" onclick="navigate('channel')">&larr; Back to channel</button></div>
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
  } catch (err) {
    root.innerHTML = `
      <div class="page-header"><div><h1 class="page-title">Trending &amp; search</h1></div></div>
      <div class="card card-pad"><div class="empty-state"><h3>Could not load trends</h3><p class="hint">${esc(err.message)}</p></div></div>`;
    return;
  }

  if (!data.connected) {
    root.innerHTML = `
      <div class="page-header"><div><h1 class="page-title">Trending &amp; search</h1><p class="page-subtitle">Find top-performing YouTube videos and Shorts.</p></div></div>
      <div class="card card-pad"><div class="empty-state">
        <h3>Connect your YouTube channel first</h3>
        <p class="hint" style="margin:6px 0 14px;">Link a Google/YouTube account in Settings to discover trending videos and search YouTube.</p>
        <button type="button" class="btn btn-sm" onclick="navigate('settings')">Open Settings</button>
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
        <p class="page-subtitle">Discover viral videos &amp; Shorts on YouTube and send any straight to Ideas, Shorts, Regenerate, or Script studio.</p>
      </div>
      <div class="page-actions" style="align-items:center;">
        ${items.length ? `<span class="sync-chip"><span class="dot ${data.cached ? "on" : "warn"}"></span><span>${data.cached ? "Cached (10m) · Quota saved" : "Fresh from YouTube"}</span></span>` : ""}
        <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('channel-profile')">Manage topics</button>
        ${state.trendsMode === "niche" ? `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('strategy')">Suggest topics for this niche</button>` : ""}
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
                <button type="button" class="btn btn-secondary btn-sm" data-trend-short="${idx}">Cut Short</button>
                <button type="button" class="btn btn-secondary btn-sm" data-trend-regen="${idx}">Regenerate</button>
                <button type="button" class="btn btn-secondary btn-sm" data-trend-script="${idx}">Script</button>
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
  root.querySelectorAll("[data-trend-short]").forEach((btn) => {
    btn.onclick = () => {
      const item = items[Number(btn.getAttribute("data-trend-short"))];
      navigate("url-video", { urlVideoMode: "short", prefillUrl: item.watch_url, prefillTitle: item.title });
    };
  });
  root.querySelectorAll("[data-trend-regen]").forEach((btn) => {
    btn.onclick = () => {
      const item = items[Number(btn.getAttribute("data-trend-regen"))];
      navigate("url-video", { urlVideoMode: "regenerate", prefillUrl: item.watch_url, prefillTitle: item.title });
    };
  });
  root.querySelectorAll("[data-trend-script]").forEach((btn) => {
    btn.onclick = () => {
      const item = items[Number(btn.getAttribute("data-trend-script"))];
      navigate("scripts", { prefillUrl: item.watch_url, prefillTitle: item.title });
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
        <button type="button" class="btn btn-sm" onclick="navigate('settings')">Open Settings</button>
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
          : `<div class="profile-banner-empty">${isInitialSyncPending ? "Syncing banner from YouTube..." : "No banner loaded yet — click Upload banner or Regenerate brand"}</div>`}
        <div class="profile-banner-actions">
          <button type="button" class="btn btn-secondary btn-sm" id="btn-banner-regen">✨ Recreate banner</button>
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
          <p class="hint" style="margin-bottom:12px;">Background job automatically renders a fresh similar-style <strong>2560×1440 PNG</strong> banner (rotating themes) and pushes it to YouTube. Every copy is also saved in <code>Banners/</code> inside your Files folder.</p>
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
          <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('trends')">Open Trending &amp; search &rarr;</button>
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
      emptyMsg.textContent = "Could not load banner preview — click Sync from YouTube or Recreate banner";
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
  document.getElementById("btn-banner-regen").onclick = () => openRegenerateBrandModal(ch, root);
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

  let selectedTheme = ch.banner_next_theme_key || "tech_blue";
  let showGuide = false;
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
            <label class="field-label">Banner theme</label>
            <div class="theme-swatches" id="sec-themes">
              ${Object.entries(BANNER_THEMES).map(([k, t]) => `
                <button type="button" class="theme-swatch ${k === selectedTheme ? "active" : ""}" data-sec-theme="${k}">
                  <span class="swatch-dot" style="background:linear-gradient(135deg, ${t.bg2}, ${t.bg3});"></span>
                  ${esc(t.label)}
                </button>
              `).join("")}
            </div>
          </div>
          <div class="field">
            <label class="field-label"><span>Generated Banner Tagline</span><label class="hint" style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;"><input type="checkbox" id="sec-guide-toggle" /> Safe zone guide</label></label>
            <input type="text" id="sec-value" value="${esc(currentSeed)}" maxlength="64" placeholder="Tutorials • AI Tools • Shorts" />
          </div>
          <div class="banner-preview-frame">
            <canvas id="sec-banner-canvas" aria-label="Regenerated 2560x1440 banner preview"></canvas>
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
          <button type="button" class="btn btn-secondary btn-sm" id="sec-download-png">Download Banner PNG</button>
          <button type="button" class="btn btn-secondary btn-sm" id="sec-save-local">Save Tagline</button>
          <button type="button" class="btn btn-sm" id="sec-push-yt">Upload &amp; Push Banner</button>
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
  const close = () => backdrop.remove();
  document.getElementById("sec-close").onclick = close;
  backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });

  const renderKwPreview = () => {
    const preview = document.getElementById("sec-kw-preview");
    if (!preview) return;
    const terms = valueEl.value.split(",").map((s) => s.trim()).filter(Boolean);
    preview.innerHTML = terms.map((t) => `<span class="keyword-chip good">${esc(t)}</span>`).join("");
  };

  const redrawBanner = (forceNoGuide = false) => {
    const canvas = document.getElementById("sec-banner-canvas");
    if (!canvas) return;
    drawChannelBannerCanvas(canvas, {
      title: ch.channel_title || "CREATOR STUDIO",
      tagline: valueEl.value.trim(),
      handle: ch.handle || "",
      styleKey: selectedTheme,
      showSafeZone: forceNoGuide ? false : showGuide,
    });
  };

  const updateMetaUI = () => {
    if (isDescField) {
      const cnt = document.getElementById("sec-char-count");
      if (cnt) cnt.textContent = `${valueEl.value.length} / 1000`;
    } else if (isKeywords) {
      renderKwPreview();
    } else if (isBanner) {
      redrawBanner();
    }
  };

  valueEl.oninput = updateMetaUI;

  if (isBanner) {
    document.getElementById("sec-guide-toggle").onchange = (e) => {
      showGuide = e.target.checked;
      redrawBanner();
    };
    backdrop.querySelectorAll("[data-sec-theme]").forEach((btn) => {
      btn.onclick = () => {
        selectedTheme = btn.getAttribute("data-sec-theme");
        backdrop.querySelectorAll("[data-sec-theme]").forEach((b) => b.classList.toggle("active", b === btn));
        redrawBanner();
      };
    });
  }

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
      if (isBanner && r.recommended_theme && BANNER_THEMES[r.recommended_theme]) {
        selectedTheme = r.recommended_theme;
        backdrop.querySelectorAll("[data-sec-theme]").forEach((b) => {
          b.classList.toggle("active", b.getAttribute("data-sec-theme") === selectedTheme);
        });
      }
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
    const getBlob = () =>
      new Promise((resolve) => {
        const canvas = document.getElementById("sec-banner-canvas");
        redrawBanner(true);
        canvas.toBlob((blob) => { redrawBanner(false); resolve(blob); }, "image/png");
      });

    document.getElementById("sec-download-png").onclick = async () => {
      const blob = await getBlob();
      if (!blob) return showSecError("Could not render banner PNG.");
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${(ch.channel_title || "channel").toLowerCase().replace(/[^a-z0-9]+/g, "-")}-${selectedTheme}-2560x1440.png`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      showToast("Banner PNG downloaded!");
    };

    document.getElementById("sec-save-local").onclick = async () => {
      try {
        await api(`/api/channel-profile/${ch.id}/banner-schedule`, {
          method: "POST",
          body: JSON.stringify({
            banner_rotation_days: ch.banner_rotation_days || 0,
            banner_tagline: valueEl.value.trim(),
          }),
        });
        close();
        showToast("Banner tagline saved locally");
        renderChannelProfile(profileRoot);
      } catch (err) {
        showSecError(err.message);
      }
    };

    document.getElementById("sec-push-yt").onclick = async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        const blob = await getBlob();
        if (!blob) throw new Error("Could not render banner PNG.");
        const form = new FormData();
        form.append("file", blob, "youtube-banner-2560x1440.png");
        await api(`/api/channel-profile/${ch.id}/banner`, { method: "POST", body: form });
        await api(`/api/channel-profile/${ch.id}/banner-schedule`, {
          method: "POST",
          body: JSON.stringify({
            banner_rotation_days: ch.banner_rotation_days || 0,
            banner_tagline: valueEl.value.trim(),
          }),
        });
        close();
        showToast("Banner uploaded & updated live on YouTube!");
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

const BANNER_THEMES = {
  tech_blue: { label: "Tech Blue", bg1: "#0f172a", bg2: "#1d4ed8", bg3: "#0ea5e9", accent: "#f59e0b", glow: "rgba(56,189,248,0.38)", text: "#ffffff", sub: "#dbeafe" },
  midnight_neon: { label: "Midnight Neon", bg1: "#090d1a", bg2: "#312e81", bg3: "#7c3aed", accent: "#22d3ee", glow: "rgba(167,139,250,0.40)", text: "#ffffff", sub: "#e0e7ff" },
  creator_red: { label: "Creator Red", bg1: "#141418", bg2: "#7f1d1d", bg3: "#e5322d", accent: "#fbbf24", glow: "rgba(229,50,45,0.35)", text: "#ffffff", sub: "#fee2e2" },
  emerald_dev: { label: "Emerald Dev", bg1: "#06201a", bg2: "#065f46", bg3: "#14b8a6", accent: "#a3e635", glow: "rgba(45,212,191,0.32)", text: "#ffffff", sub: "#d1fae5" },
  sunset_bold: { label: "Sunset Bold", bg1: "#1e1b4b", bg2: "#9d174d", bg3: "#f97316", accent: "#fde047", glow: "rgba(249,115,22,0.38)", text: "#ffffff", sub: "#ffedd5" },
};

function drawChannelBannerCanvas(canvas, { title, tagline, handle, styleKey, showSafeZone }) {
  const W = 2560;
  const H = 1440;
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  const theme = BANNER_THEMES[styleKey] || BANNER_THEMES.tech_blue;

  // Smooth diagonal brand gradient
  const grad = ctx.createLinearGradient(0, 0, W, H);
  grad.addColorStop(0, theme.bg1);
  grad.addColorStop(0.55, theme.bg2);
  grad.addColorStop(1, theme.bg3);
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, W, H);

  // Soft decorative orbs
  const orb1 = ctx.createRadialGradient(420, 260, 40, 420, 260, 620);
  orb1.addColorStop(0, theme.glow);
  orb1.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = orb1;
  ctx.fillRect(0, 0, W, H);

  const orb2 = ctx.createRadialGradient(W - 360, H - 240, 40, W - 360, H - 240, 680);
  orb2.addColorStop(0, theme.accent + "55");
  orb2.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = orb2;
  ctx.fillRect(0, 0, W, H);

  // Subtle modern tech dot grid inside edges
  ctx.fillStyle = "rgba(255,255,255,0.08)";
  for (let gx = 120; gx < W; gx += 76) {
    for (let gy = 120; gy < H; gy += 76) {
      if (gx > 620 && gx < W - 620 && gy > 490 && gy < H - 490) continue;
      ctx.beginPath();
      ctx.arc(gx, gy, 3.2, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  // Diagonal accent ribbon shapes
  ctx.save();
  ctx.strokeStyle = "rgba(255,255,255,0.12)";
  ctx.lineWidth = 6;
  ctx.beginPath();
  ctx.arc(280, H * 0.52, 230, 0, Math.PI * 2);
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(W - 260, H * 0.48, 280, 0, Math.PI * 2);
  ctx.stroke();
  ctx.restore();

  // Subtle dark center glass strip for crisp legibility on all devices
  const safeW = 1546;
  const safeH = 423;
  const safeX = (W - safeW) / 2;
  const safeY = (H - safeH) / 2;

  ctx.save();
  ctx.fillStyle = "rgba(9, 13, 26, 0.28)";
  ctx.beginPath();
  ctx.roundRect(safeX + 24, safeY + 26, safeW - 48, safeH - 52, 36);
  ctx.fill();
  ctx.strokeStyle = "rgba(255,255,255,0.18)";
  ctx.lineWidth = 3;
  ctx.stroke();
  ctx.restore();

  // Main channel title (centered safely inside mobile 1546x423 area)
  const displayTitle = (title || "CREATOR STUDIO").toUpperCase();
  let titleSize = 112;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.font = `800 ${titleSize}px -apple-system, BlinkMacSystemFont, "SF Pro Display", "Segoe UI", sans-serif`;
  while (ctx.measureText(displayTitle).width > safeW - 160 && titleSize > 56) {
    titleSize -= 4;
    ctx.font = `800 ${titleSize}px -apple-system, BlinkMacSystemFont, "SF Pro Display", "Segoe UI", sans-serif`;
  }
  ctx.shadowColor = "rgba(0,0,0,0.45)";
  ctx.shadowBlur = 24;
  ctx.shadowOffsetY = 6;
  ctx.fillStyle = theme.text;
  ctx.fillText(displayTitle, W / 2, H / 2 - 48);

  // Accent divider bar
  ctx.shadowBlur = 0;
  ctx.shadowOffsetY = 0;
  ctx.fillStyle = theme.accent;
  ctx.beginPath();
  ctx.roundRect(W / 2 - 90, H / 2 + 16, 180, 9, 999);
  ctx.fill();

  // Tagline
  const displayTag = (tagline || "Tutorials • AI Tools • Coding Shorts").slice(0, 62);
  ctx.font = `600 44px -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif`;
  ctx.fillStyle = theme.sub;
  ctx.fillText(displayTag, W / 2, H / 2 + 78);

  // Handle pill
  if (handle) {
    ctx.font = `600 32px -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif`;
    const handleText = handle.startsWith("@") ? handle : `@${handle}`;
    ctx.fillStyle = theme.accent;
    ctx.fillText(handleText, W / 2, H / 2 + 138);
  }

  // Optional mobile/desktop safe-area guide (preview only)
  if (showSafeZone) {
    ctx.save();
    ctx.strokeStyle = "rgba(255, 255, 255, 0.85)";
    ctx.setLineDash([16, 12]);
    ctx.lineWidth = 4;
    ctx.strokeRect(safeX, safeY, safeW, safeH);
    ctx.setLineDash([]);
    ctx.font = `600 26px -apple-system, sans-serif`;
    ctx.fillStyle = "rgba(255,255,255,0.9)";
    ctx.textAlign = "left";
    ctx.fillText("Mobile & Desktop Safe Zone (1546×423)", safeX + 16, safeY - 18);
    ctx.restore();
  }
}

function openRegenerateBrandModal(ch, profileRoot) {
  document.getElementById("brand-regen-modal")?.remove();
  const backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";
  backdrop.id = "brand-regen-modal";

  const suggestedNiche = (ch.analysis?.suggested_keywords || []).slice(0, 3).join(", ")
    || (ch.analysis?.keywords_list || []).slice(0, 3).join(", ")
    || "Tech tutorials, AI tools, Coding shorts";

  let selectedStyle = "tech_blue";
  let currentBrand = {
    title: ch.channel_title || "Creator Studio",
    tagline: suggestedNiche.split(",").map((s) => s.trim()).filter(Boolean).slice(0, 3).join(" • "),
    description: ch.description || "",
    keywords: (ch.analysis?.keywords_list || []).join(", "),
  };
  let showGuide = false;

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

        <div class="field">
          <label class="field-label">Banner theme style</label>
          <div class="theme-swatches" id="rb-themes">
            ${Object.entries(BANNER_THEMES).map(([k, t]) => `
              <button type="button" class="theme-swatch ${k === selectedStyle ? "active" : ""}" data-style="${k}">
                <span class="swatch-dot" style="background:linear-gradient(135deg, ${t.bg2}, ${t.bg3});"></span>
                ${esc(t.label)}
              </button>
            `).join("")}
          </div>
        </div>

        <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;">
          <button type="button" class="btn btn-sm" id="rb-generate">✨ Generate Description, Keywords &amp; Banner</button>
          <label class="hint" style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;">
            <input type="checkbox" id="rb-guide-toggle" /> Show mobile safe zone guide
          </label>
          <span class="hint" id="rb-source-badge"></span>
        </div>

        <div class="banner-preview-frame">
          <canvas id="rb-banner-canvas" aria-label="Generated 2560x1440 YouTube Banner Preview"></canvas>
        </div>
        <div class="hint">Live preview of your <strong>2560×1440 PNG</strong> YouTube banner (auto-safe for TV, Desktop, and Mobile).</div>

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
        <button type="button" class="btn btn-secondary btn-sm" id="rb-download-banner">Download Banner PNG</button>
        <button type="button" class="btn btn-secondary btn-sm" id="rb-apply-local">Apply to Editor</button>
        <button type="button" class="btn btn-sm" id="rb-push-all">Apply &amp; Push ALL to YouTube</button>
      </div>
    </div>
  `;

  document.body.appendChild(backdrop);

  const canvas = document.getElementById("rb-banner-canvas");
  const taglineInput = document.getElementById("rb-tagline");
  const descInput = document.getElementById("rb-desc");
  const descCount = document.getElementById("rb-desc-count");
  const kwInput = document.getElementById("rb-kw");
  const alertBox = document.getElementById("rb-alert");
  const sourceBadge = document.getElementById("rb-source-badge");

  const redraw = (forceNoGuide = false) => {
    drawChannelBannerCanvas(canvas, {
      title: currentBrand.title || ch.channel_title,
      tagline: taglineInput.value.trim(),
      handle: ch.handle || "",
      styleKey: selectedStyle,
      showSafeZone: forceNoGuide ? false : showGuide,
    });
  };
  redraw();

  const close = () => backdrop.remove();
  document.getElementById("regen-close").onclick = close;
  backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });

  descInput.oninput = () => { descCount.textContent = `${descInput.value.length} / 1000`; };
  taglineInput.oninput = () => redraw();
  document.getElementById("rb-guide-toggle").onchange = (e) => { showGuide = e.target.checked; redraw(); };

  backdrop.querySelectorAll("[data-style]").forEach((btn) => {
    btn.onclick = () => {
      selectedStyle = btn.getAttribute("data-style");
      backdrop.querySelectorAll("[data-style]").forEach((b) => b.classList.toggle("active", b === btn));
      redraw();
    };
  });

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
          style: selectedStyle,
        }),
      });
      const b = res.brand;
      currentBrand = b;
      if (b.tagline) taglineInput.value = b.tagline;
      descInput.value = b.description || "";
      descCount.textContent = `${descInput.value.length} / 1000`;
      kwInput.value = b.keywords || "";
      sourceBadge.textContent = b.source === "ai" ? "Generated with AI" : "Generated from your channel data";
      redraw();
      showToast("Brand kit & banner regenerated!");
    } catch (err) {
      showModalErr(err.message);
    } finally {
      btn.disabled = false;
    }
  };

  const getCleanBannerBlob = () =>
    new Promise((resolve) => {
      redraw(true); // Export cleanly WITHOUT dashed safe-zone overlay
      canvas.toBlob((blob) => {
        redraw(false); // Restore preview overlay if toggled
        resolve(blob);
      }, "image/png");
    });

  document.getElementById("rb-download-banner").onclick = async () => {
    const blob = await getCleanBannerBlob();
    if (!blob) return showModalErr("Could not render banner PNG.");
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${(ch.channel_title || "channel").toLowerCase().replace(/[^a-z0-9]+/g, "-")}-banner-2560x1440.png`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    showToast("2560×1440 Banner PNG downloaded!");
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
      const blob = await getCleanBannerBlob();
      if (!blob) throw new Error("Could not render banner PNG.");
      const form = new FormData();
      form.append("file", blob, "youtube-banner-2560x1440.png");
      await api(`/api/channel-profile/${ch.id}/banner`, { method: "POST", body: form });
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

function renderScripts(root) {
  const styles = state.bootstrap?.styles || {};
  const initUrl = state.prefillUrl || "";
  const initTitle = state.prefillTitle || "";
  const initMode = state.defaultScriptCreateAs || "ai_video";
  state.prefillUrl = "";
  state.prefillTitle = "";
  state.defaultScriptCreateAs = "ai_video";
  root.innerHTML = `
    <div style="margin-bottom:14px;">
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('my-scripts')">&larr; Back to Scripts</button>
    </div>
    <div class="page-header">
      <div><h1 class="page-title">Create script</h1><p class="page-subtitle">Write a script or extract one from a YouTube URL, then render a video or record facecam.</p></div>
    </div>
    <div class="card card-pad" style="max-width:740px;">
      <form class="form" id="script-form">
        <div class="field"><label class="field-label">Title</label><input type="text" name="title" value="${esc(initTitle)}" placeholder="Optional" /></div>
        <div class="field">
          <label class="field-label"><span>Script</span><span id="script-wc" class="hint">0 words</span></label>
          <textarea name="script_text" id="script-input" rows="7" placeholder="Leave empty if extracting from a video URL below"></textarea>
        </div>
        <div class="field"><label class="field-label">...or extract from reference video URL</label><input type="url" name="video_url" value="${esc(initUrl)}" placeholder="https://youtube.com/watch?v=..." /></div>
        <div class="grid-2" style="margin-bottom:0;">
          <div class="field">
            <label class="field-label">Create as</label>
            <select name="create_as" id="script-create-as">
              <option value="ai_video" ${initMode === "ai_video" ? "selected" : ""}>AI-generated Short (HyperFrames + Voice)</option>
              <option value="facecam" ${initMode === "facecam" ? "selected" : ""}>Facecam recording (teleprompter)</option>
            </select>
          </div>
          <div class="field" id="script-length-wrap">
            <label class="field-label">Format <span class="hint">Shorts only right now</span></label>
            <select name="length">
              <option value="short" selected>Short (9:16) · HyperFrames + AI Voice</option>
              <option value="long" disabled>Long (16:9) · coming soon</option>
            </select>
          </div>
        </div>
        <div class="field" id="script-style-wrap">
          <label class="field-label">Style</label>
          <select name="style">
            ${Object.entries(styles).map(([k, d]) => `<option value="${esc(k)}">${esc(k.replace(/_/g, " "))} — ${esc(d)}</option>`).join("")}
          </select>
        </div>
        <button type="submit" class="btn">Create</button>
      </form>
    </div>
  `;
  const box = document.getElementById("script-input");
  const wc = document.getElementById("script-wc");
  box.oninput = () => {
    const words = box.value.trim() ? box.value.trim().split(/\s+/).length : 0;
    wc.textContent = `${words} words · ~${Math.round((words / 150) * 60)}s`;
  };
  const modeSel = document.getElementById("script-create-as");
  const toggleAi = () => {
    const hide = modeSel.value === "facecam";
    document.getElementById("script-length-wrap").style.display = hide ? "none" : "flex";
    document.getElementById("script-style-wrap").style.display = hide ? "none" : "flex";
  };
  modeSel.onchange = toggleAi;
  toggleAi();
  document.getElementById("script-form").onsubmit = async (e) => {
    e.preventDefault();
    const res = await api("/api/scripts", { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(e.target).entries())) });
    if (res.next_view === "record") navigate("record-session", { recordId: res.asset.id });
    else { showToast("Script task queued"); navigate("my-scripts"); }
  };
}

async function renderMyScripts(root) {
  const params = new URLSearchParams({
    kind: state.scriptsFilter,
    q: state.scriptsQuery,
    page: String(state.scriptsPage),
    page_size: "10",
  });
  const data = await api(`/api/scripts?${params.toString()}`);
  const scripts = data.scripts || [];
  const counts = data.counts || {};
  const pageInfo = data.scripts_page;

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Scripts</h1>
        <p class="page-subtitle">Manage all saved scripts, create new ones, edit format/mode, render video, or open in Facecam.</p>
      </div>
      <div class="page-actions">
        <button type="button" class="btn" onclick="navigate('scripts')">+ Create script</button>
      </div>
    </div>

    <div class="card">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;border-bottom:1px solid var(--border);padding-right:18px;">
        <div class="yt-tabs" style="border-bottom:none;">
          <button type="button" class="yt-tab ${state.scriptsFilter === "all" ? "active" : ""}" data-sc-filter="all">All (${counts.total ?? 0})</button>
          <button type="button" class="yt-tab ${state.scriptsFilter === "facecam" ? "active" : ""}" data-sc-filter="facecam">Facecam (${counts.facecam ?? 0})</button>
          <button type="button" class="yt-tab ${state.scriptsFilter === "ai_video" ? "active" : ""}" data-sc-filter="ai_video">AI video (${counts.ai_video ?? 0})</button>
        </div>
        <input type="search" id="my-scripts-search" value="${esc(state.scriptsQuery)}" placeholder="Search scripts..." style="width:240px;max-width:100%;padding:7px 12px;font-size:13px;" />
      </div>

      ${scripts.length ? `
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr><th>Script</th><th>Length</th><th>Format</th><th>Status</th><th>Updated</th><th style="text-align:right;">Actions</th></tr>
            </thead>
            <tbody>
              ${scripts.map((sc, idx) => {
                const snippet = String(sc.script_text || "").replace(/\s+/g, " ").trim().slice(0, 110);
                return `
                  <tr>
                    <td style="max-width:380px;">
                      <strong style="cursor:pointer;color:var(--text);" data-open-script="${idx}">${esc(sc.title)}</strong>
                      <div class="hint" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(snippet || sc.source_url || "No script text yet")}</div>
                    </td>
                    <td class="tabular-nums hint">${sc.word_count} words${sc.estimated_seconds ? `<br />~${sc.estimated_seconds}s` : ""}</td>
                    <td><span class="badge ${sc.kind === "short" ? "badge-red" : "badge-blue"}">${esc(sc.kind.toUpperCase())}</span></td>
                    <td><span class="status-pill status-${esc(sc.status)}">${esc(sc.status.replace(/_/g, " "))}</span></td>
                    <td class="tabular-nums hint">${fmtDate(sc.updated_at)}</td>
                    <td style="text-align:right;">
                      <div class="idea-actions">
                        <button type="button" class="btn btn-secondary btn-sm" data-open-script="${idx}">View / Edit</button>
                        ${sc.script_text ? `<button type="button" class="btn btn-secondary btn-sm" data-copy-script="${idx}">Copy</button>` : ""}
                        ${sc.source_type === "facecam_recording" ? `<button type="button" class="btn btn-sm" onclick="navigate('record-session',{recordId:${sc.id}})">Record</button>` : ""}
                        <button type="button" class="btn btn-ghost-danger btn-sm" data-del-script="${sc.id}">Delete</button>
                      </div>
                    </td>
                  </tr>`;
              }).join("")}
            </tbody>
          </table>
        </div>
        ${renderPagination(pageInfo, "my-scripts")}
      ` : `<div class="card-body"><div class="empty-state">
        <h3>No scripts found</h3>
        <p class="hint" style="margin-bottom:12px;">Create a script in Script studio to see it listed here.</p>
        <button type="button" class="btn btn-sm" onclick="navigate('scripts')">+ Create script</button>
      </div></div>`}
    </div>
  `;

  root.querySelectorAll("[data-sc-filter]").forEach((btn) => {
    btn.onclick = () => {
      state.scriptsFilter = btn.getAttribute("data-sc-filter");
      state.scriptsPage = 1;
      renderMyScripts(root);
    };
  });

  const searchInput = document.getElementById("my-scripts-search");
  if (searchInput) {
    let t;
    searchInput.oninput = () => {
      clearTimeout(t);
      t = setTimeout(async () => {
        const pos = searchInput.selectionStart;
        state.scriptsQuery = searchInput.value.trim();
        state.scriptsPage = 1;
        await renderMyScripts(root);
        const restored = document.getElementById("my-scripts-search");
        if (restored) {
          restored.focus();
          if (typeof pos === "number") {
            const safePos = Math.min(pos, restored.value.length);
            restored.setSelectionRange(safePos, safePos);
          }
        }
      }, 220);
    };
  }

  root.querySelectorAll("[data-open-script]").forEach((el) => {
    el.onclick = () => {
      const sc = scripts[Number(el.getAttribute("data-open-script"))];
      if (sc) navigate("script-detail", { scriptId: sc.id });
    };
  });
  root.querySelectorAll("[data-copy-script]").forEach((btn) => {
    btn.onclick = async () => {
      const sc = scripts[Number(btn.getAttribute("data-copy-script"))];
      if (!sc) return;
      await navigator.clipboard.writeText(sc.script_text || "").catch(() => {});
      showToast("Script copied to clipboard!");
    };
  });
  root.querySelectorAll("[data-del-script]").forEach((btn) => {
    btn.onclick = async () => {
      if (!window.confirm("Delete this script?")) return;
      await api(`/api/scripts/${btn.getAttribute("data-del-script")}`, { method: "DELETE" });
      showToast("Script deleted");
      renderMyScripts(root);
    };
  });
  bindPagination(root, "my-scripts", (page) => {
    state.scriptsPage = page;
    renderMyScripts(root);
  });
}

async function renderScriptDetail(root) {
  const { script } = await api(`/api/scripts/${state.activeScriptId}`);
  const styles = state.bootstrap?.styles || {};
  const words = script.word_count || 0;
  const estSec = (wpm) => (words ? Math.round((words / wpm) * 60) : 0);
  const isFacecam = script.source_type === "facecam_recording";
  const scope = `script-${script.id}`;
  const done = {
    scripting: words > 0,
    creating: !!script.output_path,
    reviewing: script.copyright_check?.status === "clear",
    scheduling: ["uploaded", "scheduled"].includes(script.upload_status),
  };
  const tabs = [["scripting", "Scripting"], ["creating", "Creating"], ["reviewing", "Reviewing"], ["scheduling", "Scheduling"]]
    .map(([key, label]) => ({ key, label, done: done[key] }));
  // Reopen on the tab the user was last on; the first time, on the first unfinished step.
  const activeTab = state.tabs[scope] || (tabs.find((t) => !t.done) || tabs[tabs.length - 1]).key;
  const checklist = [
    ["Script written", done.scripting, "scripting"],
    ["Video made", done.creating, "creating"],
    ["Thumbnail ready", !!script.thumbnail_path, "creating"],
    ["Description and tags filled in", !!((script.youtube_description || "").trim() && (script.youtube_tags || "").trim()), "creating"],
    ["Copyright check is clear", done.reviewing, "reviewing"],
  ];

  root.innerHTML = `
    <div style="margin-bottom:14px;">
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('my-scripts')">&larr; Back to My scripts</button>
    </div>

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
        <button type="button" class="btn btn-secondary btn-sm" id="sd-copy">Copy script</button>
        <button type="button" class="btn btn-ghost-danger btn-sm" id="sd-delete">Delete</button>
        <button type="button" class="btn btn-sm" id="sd-save-top">Save changes</button>
      </div>
    </div>

    ${script.error ? `<div class="notice bad">${esc(script.error)}</div>` : ""}

    ${tabBarHtml(scope, tabs, activeTab)}

    ${tabPanelHtml(scope, "scripting", activeTab, "Step 1. Write or paste what will be said. For a Short aim for about 110-150 words (45-60 seconds). Save when you are happy.", `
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
          ${nextTabButton("creating", "Next: Creating")}
        </div>
        <div class="stack-col">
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

    ${tabPanelHtml(scope, "creating", activeTab, "Step 2. Choose how the video is made (AI video or your own facecam recording), then make the thumbnail and the YouTube title text.", `
      <div class="profile-grid">
        <div class="stack-col">
        <div class="card card-pad">
          <h2 class="card-title" style="margin-bottom:12px;">Format &amp; output settings</h2>
          <div class="form" style="gap:12px;">
            <div class="field">
              <label class="field-label">Output mode</label>
              <select id="sd-mode">
                <option value="facecam_recording" ${isFacecam ? "selected" : ""}>Facecam recording (teleprompter)</option>
                <option value="script" ${!isFacecam ? "selected" : ""}>AI video script</option>
              </select>
            </div>
            <div class="grid-2" style="margin-bottom:0;">
              <div class="field">
                <label class="field-label">Format</label>
                <select id="sd-kind">
                  <option value="short" ${script.kind === "short" ? "selected" : ""}>Short (9:16)</option>
                  <option value="long" ${script.kind === "long" ? "selected" : ""}>Long (16:9)</option>
                </select>
              </div>
              <div class="field">
                <label class="field-label">Status</label>
                <select id="sd-status">
                  <option value="draft" ${script.status === "draft" ? "selected" : ""}>Draft</option>
                  <option value="queued" ${script.status === "queued" ? "selected" : ""}>Queued</option>
                  <option value="done" ${script.status === "done" ? "selected" : ""}>Done</option>
                </select>
              </div>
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
            <div id="sd-mode-action" style="padding-top:4px;">
              ${isFacecam
                ? `<button type="button" class="btn" style="width:100%;" id="sd-record-card">Open in Facecam Teleprompter</button>`
                : `<button type="button" class="btn btn-secondary" style="width:100%;" id="sd-queue-ai">Queue AI Video Render</button>`}
            </div>
          </div>
        </div>

          ${nextTabButton("reviewing", "Next: Reviewing")}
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

    ${tabPanelHtml(scope, "reviewing", activeTab, "Step 3. Check everything before it goes out: watch the video, tick the checklist, run the copyright check.", `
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
        ` : `<div class="card card-pad"><div class="empty-state"><h3>No video yet</h3><p class="hint">Make it in the Creating tab first.</p><button type="button" class="btn btn-sm" data-tab-go="creating">Go to Creating</button></div></div>`}
          ${nextTabButton("scheduling", "Next: Scheduling")}
        </div>
        <div class="stack-col">
          <div class="card card-pad">
            <h2 class="card-title" style="margin-bottom:8px;">Checklist</h2>
            ${checklist.map(([label, ok, tab]) => `<div class="row-item" style="padding:7px 0;"><span>${ok ? "&#10003;" : "&#9675;"} ${esc(label)}</span>${ok ? `<span class="badge badge-green">Done</span>` : `<button type="button" class="btn btn-secondary btn-sm" data-tab-go="${tab}">Fix</button>`}</div>`).join("")}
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

    ${tabPanelHtml(scope, "scheduling", activeTab, "Step 4. Pick who can see it, then upload now or schedule it. Nothing is sent to YouTube until you press a button here.", `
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
                  <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('calendar')">Calendar</button>
                </div>
                <span class="hint" style="font-size:11.5px;">Uploads as Private and auto-publishes at this time${script.youtube_video_id ? " (updates existing YouTube video)" : ""}.</span>
              </div>` : `<div class="empty-state" style="padding:18px;">Make the video first (Creating tab). <button type="button" class="btn btn-sm" data-tab-go="creating" style="margin-left:8px;">Go to Creating</button></div>`}
          </div>
        </div>
        <div class="stack-col">
          <div class="card card-pad">
            <h2 class="card-title" style="margin-bottom:6px;">Want it hands-free?</h2>
            <p class="hint" style="margin-bottom:10px;">The Pipeline tab runs research &rarr; script &rarr; video &rarr; review for you and still waits for your approval before uploading.</p>
            <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('pipeline')">Open Pipeline</button>
          </div>
        </div>
      </div>`)}
    `;

  bindTabs(root, scope);
  const titleEl = document.getElementById("sd-title");
  const textEl = document.getElementById("sd-text");
  const modeEl = document.getElementById("sd-mode");
  const kindEl = document.getElementById("sd-kind");
  const statusEl = document.getElementById("sd-status");
  const styleWrap = document.getElementById("sd-style-wrap");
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

  modeEl.onchange = () => {
    styleWrap.style.display = modeEl.value === "facecam_recording" ? "none" : "flex";
  };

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
  textEl.oninput = updateStats;

  const saveScript = async () => {
    const res = await api(`/api/scripts/${script.id}`, {
      method: "PATCH",
      body: JSON.stringify({
        title: titleEl.value.trim(),
        script_text: textEl.value,
        kind: kindEl.value,
        source_type: modeEl.value,
        style: modeEl.value === "facecam_recording" ? "" : (styleEl?.value || ""),
        source_url: srcUrlEl.value.trim(),
        status: statusEl.value,
        youtube_description: ytDescEl ? ytDescEl.value : "",
        youtube_tags: ytTagsEl ? ytTagsEl.value : "",
        youtube_visibility: ytVisEl ? ytVisEl.value : "private",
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
    showToast("Queued AI video job!");
    renderScriptDetail(root);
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
      showToast(err.message);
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
      showToast(err.message);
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
      showToast(err.message);
      btn.disabled = false;
    }
  };
  document.getElementById("sd-thumb-frame")?.addEventListener("click", (e) => genThumb(true, e.currentTarget));
  document.getElementById("sd-thumb-card")?.addEventListener("click", (e) => genThumb(false, e.currentTarget));
  document.getElementById("sd-upload-yt")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Uploading to YouTube...";
    try {
      await saveScript();
      const res = await api(`/api/scripts/${script.id}/upload-youtube`, {
        method: "POST",
        body: JSON.stringify({ visibility: ytVisEl ? ytVisEl.value : "private" }),
      });
      showToast(`Uploaded to YouTube (${res.youtube_video_id})!`);
      renderScriptDetail(root);
    } catch (err) {
      showToast(err.message);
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
    navigate("my-scripts");
  };
}

function renderUrlVideo(root) {
  const initUrl = state.prefillUrl || "";
  const initTitle = state.prefillTitle || "";
  state.prefillUrl = "";
  state.prefillTitle = "";
  const isShort = state.urlVideoMode !== "regenerate";

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Video from URL</h1>
        <p class="page-subtitle">Turn any YouTube link into a 9:16 Short highlight clip or a regenerated full video.</p>
      </div>
    </div>
    <div class="card card-pad" style="max-width:640px;">
      <div class="range-bar" style="margin-bottom:16px;">
        <button type="button" class="range-pill ${isShort ? "active" : ""}" data-uv-mode="short">Cut Short (9:16)</button>
        <button type="button" class="range-pill ${!isShort ? "active" : ""}" data-uv-mode="regenerate">Regenerate full video</button>
      </div>
      <p class="hint" style="margin-bottom:14px;">
        ${isShort
          ? "Downloads the source link, finds high-energy highlights, cuts vertical 9:16, and burns captions."
          : "Rebuilds the video from a reference link with rewritten narration and fresh visuals."}
      </p>
      <form class="form" id="url-video-form">
        <div class="field"><label class="field-label">Title</label><input type="text" name="title" value="${esc(initTitle)}" placeholder="Optional" /></div>
        <div class="field"><label class="field-label">YouTube URL</label><input type="url" name="url" value="${esc(initUrl)}" required placeholder="https://www.youtube.com/watch?v=..." /></div>
        <button type="submit" class="btn">${isShort ? "Queue Short from URL" : "Queue Regenerate Video"}</button>
      </form>
    </div>
  `;

  root.querySelectorAll("[data-uv-mode]").forEach((btn) => {
    btn.onclick = () => {
      state.urlVideoMode = btn.getAttribute("data-uv-mode");
      renderUrlVideo(root);
    };
  });
  document.getElementById("url-video-form").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const title = String(fd.get("title") || "").trim();
    const url = String(fd.get("url") || "").trim();
    if (isShort) {
      await api("/api/shorts", { method: "POST", body: JSON.stringify({ title, youtube_url: url }) });
      showToast("Short queued from URL");
    } else {
      await api("/api/regenerate", { method: "POST", body: JSON.stringify({ title, source_url: url }) });
      showToast("Regenerate job queued");
    }
    navigate("library");
  };
}

async function renderRecordSession(root) {
  const { asset } = await api(`/api/record/${state.activeRecordId}`);
  root.innerHTML = `
    <div class="page-header">
      <div><h1 class="page-title">${esc(asset.title)}</h1><p class="page-subtitle">Mirrored preview — saved recording is un-mirrored 9:16.</p></div>
      <button class="btn btn-secondary btn-sm" onclick="navigate('script-detail',{scriptId:${asset.id}})">&larr; Back to script</button>
    </div>
    <div class="split">
      <div class="card card-pad" style="text-align:center;">
        <div class="recorder-stage">
          <video id="rec-preview" autoplay muted playsinline></video>
          <div class="teleprompter" id="rec-prompter"><div class="teleprompter-text" id="rec-text">${esc(asset.script_text)}</div></div>
        </div>
        <div style="display:flex;gap:8px;justify-content:center;margin-top:14px;flex-wrap:wrap;">
          <button class="btn btn-secondary" id="btn-cam">Enable camera &amp; mic</button>
          <button class="btn btn-danger" id="btn-rec-start" disabled>Start recording</button>
          <button class="btn btn-secondary" id="btn-rec-stop" disabled>Stop</button>
        </div>
        <p class="hint" id="rec-status" style="margin-top:10px;"></p>
      </div>
      <div class="card card-pad">
        <h3 class="card-title" style="margin-bottom:12px;">Teleprompter &amp; Upload</h3>
        <div class="field" style="margin-bottom:12px;"><label class="field-label">Scroll speed</label><input id="rec-speed" type="range" min="1" max="10" value="4" /></div>
        <div class="field" style="margin-bottom:14px;"><label class="field-label">Font size</label><input id="rec-font" type="range" min="16" max="34" value="22" /></div>
        <video id="rec-playback" controls style="display:none;width:100%;border-radius:8px;margin-bottom:12px;background:#000;"></video>
        <button class="btn" id="btn-rec-upload" style="display:none;">Upload &amp; process</button>
      </div>
    </div>
  `;

  let stream, recorder, chunks = [], timer, playbackUrl = null;
  const revokePlayback = () => {
    if (playbackUrl) {
      URL.revokeObjectURL(playbackUrl);
      playbackUrl = null;
    }
  };
  const preview = document.getElementById("rec-preview");
  const prompter = document.getElementById("rec-prompter");
  const textEl = document.getElementById("rec-text");
  const statusEl = document.getElementById("rec-status");
  const playback = document.getElementById("rec-playback");
  const btnCam = document.getElementById("btn-cam");
  const btnStart = document.getElementById("btn-rec-start");
  const btnStop = document.getElementById("btn-rec-stop");
  const btnUpload = document.getElementById("btn-rec-upload");

  // Stops every camera/mic track so the green camera light really turns off.
  const stopCamera = () => {
    if (recorder && recorder.state === "recording") recorder.stop();
    clearInterval(timer);
    if (stream) stream.getTracks().forEach((t) => t.stop());
    stream = null;
    preview.srcObject = null;
    btnCam.textContent = "Enable camera & mic";
    btnStart.disabled = true;
    btnStop.disabled = true;
    revokePlayback();
  };
  state.stopCamera = stopCamera;

  document.getElementById("rec-font").oninput = (e) => { textEl.style.fontSize = `${e.target.value}px`; };
  btnCam.onclick = async () => {
    if (stream) {
      stopCamera();
      statusEl.textContent = "Camera is off.";
      return;
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: true });
      preview.srcObject = stream;
      btnCam.textContent = "Turn off camera";
      btnStart.disabled = false;
      statusEl.textContent = "Camera & mic ready.";
    } catch (err) {
      statusEl.textContent = `Camera error: ${err.message}`;
    }
  };
  btnStart.onclick = () => {
    chunks = [];
    recorder = new MediaRecorder(stream, { mimeType: "video/webm;codecs=vp8,opus" });
    recorder.ondataavailable = (e) => { if (e.data.size > 0) chunks.push(e.data); };
    recorder.onstop = () => {
      const blob = new Blob(chunks, { type: "video/webm" });
      revokePlayback();
      playbackUrl = URL.createObjectURL(blob);
      playback.src = playbackUrl;
      playback.style.display = "block";
      btnUpload.style.display = "inline-flex";
      btnUpload.onclick = async () => {
        btnUpload.disabled = true;
        stopCamera();
        const form = new FormData();
        form.append("video", blob, "recording.webm");
        await api(`/api/record/${asset.id}/upload`, { method: "POST", body: form });
        showToast("Recording uploaded & queued");
        navigate("dashboard");
      };
    };
    recorder.start();
    prompter.scrollTop = 0;
    timer = setInterval(() => { prompter.scrollTop += Number(document.getElementById("rec-speed").value); }, 100);
    btnStart.disabled = true;
    btnStop.disabled = false;
    statusEl.textContent = "Recording...";
  };
  btnStop.onclick = () => {
    recorder.stop();
    clearInterval(timer);
    btnStop.disabled = true;
    btnStart.disabled = false;
    statusEl.textContent = "Stopped. Review on the right, then upload. The camera stays on until you press Turn off camera or leave this page.";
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
    <div class="card card-pad" id="yt-card"></div>

    <div class="card card-pad">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
        <div>
          <h2 class="card-title" style="margin-bottom:4px;">Channel strategy</h2>
          <p class="hint">Audience, goals, voice, competitors.</p>
        </div>
        <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('strategy')">Open Strategy</button>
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

    <details class="card" id="adv-card">
      <summary>Advanced: cloud AI keys, Ollama address, FFmpeg</summary>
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
        <div class="field">
          <label class="field-label"><span>Local fallback model</span><span class="hint">Used when the main model is a cloud model without a key, or fails</span></label>
          <input type="text" name="llm_fallback_model" value="${esc(s.llm_fallback_model)}" placeholder="auto: first installed Ollama model" />
        </div>
        <div class="grid-2" style="margin-bottom:0;">
          <div class="field"><label class="field-label">Ollama address</label><input type="text" name="ollama_api_base" value="${esc(s.ollama_api_base)}" placeholder="http://127.0.0.1:11434" /></div>
          <div class="field"><label class="field-label"><span>FFmpeg path</span><span class="hint">${s.ffmpeg_detected ? "Auto-detected" : "Not found"}</span></label><input type="text" name="ffmpeg_path" value="${esc(s.ffmpeg_path)}" placeholder="${esc(s.ffmpeg_detected || "/opt/homebrew/bin/ffmpeg")}" /></div>
        </div>
        <div><button type="submit" class="btn">Save settings</button></div>
      </form>
    </details>
  `;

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
  renderDatabaseCard(document.getElementById("db-card"));
  const refreshStatus = () => renderStatus();
  state.refreshStatus = refreshStatus;
  refreshStatus();
}

// ---------- Strategy ----------
const EVIDENCE_BADGE = {
  "competitor-backed": "badge-blue",
  "trend-backed": "badge-amber",
  "own-channel-backed": "badge-green",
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
        <button type="button" class="btn btn-sm" data-idea-make="${esc(i.id)}">Make this video</button>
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
          <button type="button" class="btn btn-sm" onclick="navigate('settings')">Open Settings</button>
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
        <div class="field">
          <label class="field-label">Niche focus topics</label>
          ${chips(data.focus_topics) || `<span class="hint">None yet.</span>`}
          <span class="hint">Edited in Channel profile. <a href="#" onclick="navigate('channel-profile');return false;">Open Channel profile</a></span>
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
    "Step 3. Ranked video ideas. The coloured label shows what backs each idea. Approve or reject; Make this video sends it to the Pipeline.", `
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
        }),
      });
      root.querySelector("#strategy-competitor-chips").innerHTML = chips(((res.strategy || {}).competitors || []).map((c) => c.title));
      showToast("Strategy saved");
    } catch (err) {
      showToast(err.message);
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
      showToast(err.message);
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
        } catch (err) { showToast(err.message); b.disabled = false; }
      };
    });
    listEl.querySelectorAll("[data-idea-make]").forEach((b) => {
      b.onclick = async () => {
        b.disabled = true;
        try {
          await api("/api/pipeline", { method: "POST", body: JSON.stringify({ idea_id: Number(b.getAttribute("data-idea-make")) }) });
          navigate("pipeline");
        } catch (err) { showToast(err.message); b.disabled = false; }
      };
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
      showToast(err.message);
    } finally {
      sugBtn.disabled = false;
      sugBtn.textContent = "Suggest topics for my niche";
    }
  };
}

// ---------- Pipeline ----------
const PIPELINE_STEPS = ["research", "script", "production", "review", "publish", "learn"];

function pipelineRunHtml(r) {
  const cur = PIPELINE_STEPS.indexOf(r.stage);
  const steps = PIPELINE_STEPS.map((name, idx) => {
    const cls = r.stage === "done" || idx < cur ? "done" : idx === cur ? `current ${esc(r.status)}` : "";
    return `<span class="step-pill ${cls}">${name}</span>`;
  }).join("");
  const frozen = r.status === "running" && r.job_status === "paused";
  const shown = frozen ? "paused" : r.status;
  const statusCls = { done: "status-done", failed: "status-failed", blocked: "status-failed", running: "status-running", waiting: "status-queued", awaiting_approval: "status-queued", paused: "status-paused" }[shown] || "";
  const prov = Object.entries(r.providers || {}).map(([k, v]) => `${k}: ${v}`).join(" · ");
  const perfCls = { over: "badge-green", on_par: "badge-blue", under: "badge-amber" }[r.performance] || "";
  return `
    <div class="card card-pad" style="margin-bottom:14px;">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
        <h3 class="card-title">${esc(r.title)}</h3>
        <span class="status-pill ${statusCls}">${esc(String(shown).replace("_", " "))}</span>
      </div>
      <div class="stepper">${steps}</div>
      ${r.hold ? `<p class="hint">${esc(r.hold)}</p>` : ""}
      ${r.status === "failed" && r.error ? `<p class="hint" style="color:var(--red);">${esc(r.error)}</p>` : ""}
      ${r.status === "waiting" && r.next_run_at ? `<p class="hint">Next check ${esc(fmtDate(r.next_run_at))}</p>` : ""}
      ${prov ? `<p class="hint">${esc(prov)}</p>` : ""}
      ${r.lesson ? `<div class="lesson-box"><strong>Lesson</strong> ${r.performance ? `<span class="badge ${perfCls}">${esc(r.performance)}</span>` : ""}<div>${esc(r.lesson)}</div></div>` : ""}
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:12px;">
        ${r.stage === "review" && r.status === "awaiting_approval" ? `<button type="button" class="btn" data-pipe-approve="${esc(r.id)}">Approve for publishing</button>` : ""}
        ${r.copyright_status ? `<span class="badge">Copyright: ${esc(r.copyright_status)}</span>` : ""}
        ${r.status === "failed" || r.status === "blocked" ? `<button type="button" class="btn btn-secondary btn-sm" data-pipe-retry="${esc(r.id)}">Retry</button>` : ""}
        ${r.asset_id ? `<button type="button" class="btn btn-secondary btn-sm" data-pipe-open="${esc(r.asset_id)}">Open</button>` : ""}
        ${r.status === "running" ? (frozen
          ? `<button type="button" class="btn btn-secondary btn-sm" data-pipe-act="resume" data-id="${esc(r.id)}">Resume</button>`
          : `<button type="button" class="btn btn-secondary btn-sm" data-pipe-act="pause" data-id="${esc(r.id)}">Pause</button>`) : ""}
        ${r.status === "paused" ? `<button type="button" class="btn btn-secondary btn-sm" data-pipe-act="resume" data-id="${esc(r.id)}">Resume</button>` : ""}
        ${["ready", "waiting"].includes(r.status) ? `<button type="button" class="btn btn-secondary btn-sm" data-pipe-act="pause" data-id="${esc(r.id)}">Pause</button>` : ""}
        ${r.status === "running" ? `<button type="button" class="btn btn-ghost-danger btn-sm" data-pipe-act="cancel" data-id="${esc(r.id)}">Cancel</button>` : `<button type="button" class="btn btn-ghost-danger btn-sm" data-pipe-del="${esc(r.id)}">Delete</button>`}
      </div>
    </div>`;
}

const PIPELINE_EXPLAINER = [
  ["Research", "AI plans the video: angle, hook and key points, using your Strategy and what worked before."],
  ["Script", "Writes the 110-150 word spoken script (or pulls it from a reference video)."],
  ["Production", "Makes the video: voice-over, visuals, music, thumbnail, title, description and tags."],
  ["Review", "Runs the copyright check. If it is clear, the run STOPS and waits for you."],
  ["Publish", "Only after you press Approve: uploads to YouTube (private unless you set otherwise)."],
  ["Learn", "After 24 hours and 7 days it reads the real stats, compares them to your channel average and saves a lesson."],
];
const PIPELINE_EXAMPLE_TOPICS = [
  "Position sizing: how to risk 1% per options trade",
  "Why most intraday traders lose money in the first hour",
  "Backtesting a Nifty strategy in Python: 3 mistakes to avoid",
  "What is stop-loss and why you should never remove it",
];

async function renderPipeline(root) {
  // Polling re-renders only the list so the topic input keeps focus and text.
  const data = await api("/api/pipeline");
  const runs = data.runs || [];
  if (!root.querySelector("#pipeline-list")) {
    const active = state.tabs.pipeline || (runs.length ? "runs" : "new");
    const tabs = [{ key: "new", label: "New run", done: false }, { key: "runs", label: "Runs", done: runs.length > 0 }];
    root.innerHTML = `
      <div class="page-header"><div><h1 class="page-title">Pipeline</h1><p class="page-subtitle">From idea to published video, with your approval before anything is uploaded.</p></div></div>
      ${tabBarHtml("pipeline", tabs, active)}
      ${tabPanelHtml("pipeline", "new", active, "Pick a topic and press Start. Steps 1-4 run on their own; you only approve at the end.", `
      <div class="card card-pad" style="margin-bottom:20px;">
        <h2 class="card-title" style="margin-bottom:4px;">How it works</h2>
        <p class="hint" style="margin-bottom:10px;">Six steps run on their own. <strong>Nothing is uploaded until you press Approve.</strong> You can leave the app open; it resumes after a restart.</p>
        <ol style="margin:0;padding-left:20px;display:grid;gap:6px;">
          ${PIPELINE_EXPLAINER.map(([n, d]) => `<li><strong>${esc(n)}</strong> <span class="hint">${esc(d)}</span></li>`).join("")}
        </ol>
      </div>
      <div class="card card-pad" style="margin-bottom:20px;">
        <h2 class="card-title" style="margin-bottom:10px;">Start a run</h2>
        <form id="pipeline-form" style="display:flex;gap:10px;flex-wrap:wrap;">
          <input type="text" id="pipeline-topic" placeholder="Topic, e.g. ${esc(PIPELINE_EXAMPLE_TOPICS[0])}" style="flex:1;min-width:220px;" />
          <button type="submit" class="btn btn-sm">Start pipeline</button>
        </form>
        <div style="margin-top:10px;"><span class="hint">Try an example (click to fill, then Start):</span>
          <div class="chip-list" style="margin-top:6px;">
            ${PIPELINE_EXAMPLE_TOPICS.map((t) => `<button type="button" class="keyword-chip" data-example-topic="${esc(t)}" style="cursor:pointer;">${esc(t)}</button>`).join("")}
          </div>
        </div>
        <p class="hint" style="margin-top:8px;">Best results: fill the Strategy tab first. You can also start a run from an idea there. Steps 1-4 take a few minutes (a short video render is the slow part).</p>
      </div>
      `)}
      ${tabPanelHtml("pipeline", "runs", active, "Every run and where it is now. Approve it here when it reaches Review.", `<div id="pipeline-list"></div>`)}`;
    bindTabs(root, "pipeline");
    root.querySelectorAll("[data-example-topic]").forEach((b) => {
      b.onclick = () => { const i = root.querySelector("#pipeline-topic"); i.value = b.getAttribute("data-example-topic"); i.focus(); };
    });
    root.querySelector("#pipeline-form").onsubmit = async (e) => {
      e.preventDefault();
      const input = root.querySelector("#pipeline-topic");
      const topic = input.value.trim();
      if (!topic) return;
      try {
        await api("/api/pipeline", { method: "POST", body: JSON.stringify({ topic }) });
        input.value = "";
        await renderPipeline(root);
        root.querySelector('[data-tab="runs"]')?.click();
      } catch (err) { showToast(err.message); }
    };
  }
  const list = root.querySelector("#pipeline-list");
  if (!list) return;
  list.innerHTML = runs.length
    ? runs.map(pipelineRunHtml).join("")
    : `<div class="card card-pad"><div class="empty-state"><h3>No pipeline runs yet</h3><p class="hint">Start one above or from an idea in Strategy.</p></div></div>`;
  const act = (attr, path, before) => list.querySelectorAll(`[${attr}]`).forEach((b) => {
    b.onclick = async () => {
      if (before && !confirm(before)) return;
      b.disabled = true;
      try {
        await api(`/api/pipeline/${b.getAttribute(attr)}/${path}`, { method: "POST" });
        renderPipeline(root);
      } catch (err) { showToast(err.message); b.disabled = false; }
    };
  });
  act("data-pipe-approve", "approve", "Approve this video for publishing?\n\nThis lets the pipeline upload it to YouTube (visibility per the asset's setting, private by default).");
  act("data-pipe-retry", "retry");
  list.querySelectorAll("[data-pipe-act]").forEach((b) => {
    b.onclick = async () => {
      const kind = b.getAttribute("data-pipe-act");
      if (kind === "cancel" && !confirm("Cancel the stage that is running? You can press Retry later and it continues from the last finished step.")) return;
      b.disabled = true;
      try { await api(`/api/pipeline/${b.dataset.id}/${kind}`, { method: "POST" }); } catch (err) { showToast(err.message); }
      renderPipeline(root);
    };
  });
  list.querySelectorAll("[data-pipe-del]").forEach((b) => {
    b.onclick = async () => {
      if (!confirm("Delete this run from the list?\n\nThe video it made stays in your Content library.")) return;
      b.disabled = true;
      try { await api(`/api/pipeline/${b.getAttribute("data-pipe-del")}`, { method: "DELETE" }); } catch (err) { showToast(err.message); }
      renderPipeline(root);
    };
  });
  list.querySelectorAll("[data-pipe-open]").forEach((b) => {
    b.onclick = () => navigate("script-detail", { scriptId: Number(b.getAttribute("data-pipe-open")) });
  });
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
      if (!resp.ok) {
        const body = await resp.json().catch(() => ({}));
        throw new Error(body.detail || `Export failed (${resp.status})`);
      }
      const disp = resp.headers.get("content-disposition") || "";
      const match = disp.match(/filename="?([^"]+)"?/i);
      const filename = match ? match[1] : "creator-studio-backup.db";
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      showToast(`Backup downloaded: ${filename}`);
    } catch (err) {
      showToast(err.message);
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
      showToast(err.message);
      if (noticeEl) {
        noticeEl.innerHTML = `<div class="notice bad" style="margin-top:10px;margin-bottom:0;">${esc(err.message)}</div>`;
      }
      importBtn.disabled = false;
    }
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
        <strong>Studio Advisor Agent schedule</strong>
        <div class="hint">Reviews system health, channel insights, and pipeline locally to update your 1-paragraph Dashboard brief.</div>
      </div>
      <select id="advisor-interval-select" style="width:auto;min-width:190px;">
        <option value="0" ${Number(s.advisor_interval_minutes) === 0 ? "selected" : ""}>Manual only (Off)</option>
        <option value="60" ${Number(s.advisor_interval_minutes) === 60 ? "selected" : ""}>Every 1 hour</option>
        <option value="360" ${Number(s.advisor_interval_minutes) === 360 ? "selected" : ""}>Every 6 hours</option>
        <option value="1440" ${Number(s.advisor_interval_minutes) === 1440 ? "selected" : ""}>Daily (24 hours)</option>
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
        <li>APIs &amp; Services &rarr; Library &rarr; enable <strong>YouTube Data API v3</strong>.</li>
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
      showToast(err.message);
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
  const advisorIntervalEl = document.getElementById("advisor-interval-select");
  if (advisorIntervalEl) {
    advisorIntervalEl.onchange = async () => {
      const minutes = Number(advisorIntervalEl.value);
      await api("/api/settings", {
        method: "POST",
        body: JSON.stringify({ advisor_interval_minutes: minutes }),
      });
      showToast(minutes > 0 ? `Advisor review set to every ${minutes >= 60 ? `${minutes / 60}h` : `${minutes}m`}` : "Advisor auto-review turned off");
    };
  }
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
  pause: ["Pause", "btn-secondary"],
  resume: ["Resume", "btn-secondary"],
  cancel: ["Cancel", "btn-ghost-danger"],
  restart: ["Restart", "btn-secondary"],
  delete: ["Delete", "btn-ghost-danger"],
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
      <div class="page-actions"><button type="button" class="btn btn-secondary" id="btn-jobs-clear-finished">Clear finished</button></div>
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
                ${(j.controls || []).map((c) => `<button type="button" class="btn ${JOB_BUTTONS[c][1]} btn-sm" data-job-act="${c}" data-job-id="${j.id}">${JOB_BUTTONS[c][0]}</button>`).join("")}
              </div></td>
            </tr>
          `).join("")}
        </tbody>
      </table></div>
      ${renderPagination(data.jobs_page, "jobs")}
      ` : `<div class="card-body"><div class="empty-state">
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
      } catch (err) { showToast(err.message); }
      renderJobs(root);
    };
  });
  document.getElementById("btn-jobs-clear-finished").onclick = async () => {
    if (!confirm("Remove every finished job from this list? Running and paused jobs stay.")) return;
    try {
      const res = await api("/api/jobs", { method: "DELETE" });
      showToast(`Cleared ${res.deleted} finished job${res.deleted === 1 ? "" : "s"}`);
    } catch (err) { showToast(err.message); }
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

document.querySelectorAll("[data-nav]").forEach((btn) => {
  btn.addEventListener("click", () => navigate(btn.getAttribute("data-nav")));
});

window.addEventListener("beforeunload", () => state.stopCamera?.());

const searchEl = document.getElementById("quick-search");
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) {
    e.preventDefault();
    searchEl.focus();
  }
});
searchEl.addEventListener("input", () => {
  clearTimeout(state.searchTimer);
  state.searchTimer = setTimeout(() => {
    state.search = searchEl.value.trim();
    state.dashboardAssetsPage = 1;
    if (state.view === "dashboard") navigate("dashboard");
  else if (state.view === "library") navigate("library");
  }, 180);
});

desktop.onWindowFocus(() => {
  refreshBootstrap().then(() => {
    if (["dashboard", "channel"].includes(state.view)) navigate(state.view);
    else if (state.view === "settings") { state.refreshAi?.(); state.refreshStatus?.(); }
  }).catch(() => {});
});

(async function init() {
  initCollapsibleSidebar();
  await refreshBootstrap();
  await navigate(state.bootstrap.setup_needed ? "settings" : "dashboard");
})();
