const desktop = window.studioDesktop || {
  platform: "web",
  apiBase: "http://127.0.0.1:8084",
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
  sourceFilter: "all",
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
  sourcesPage: 1,
  copyrightPage: 1,
  jobsPage: 1,
  bootstrap: null,
  activeRecordId: null,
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
    .replace(/"/g, "&quot;");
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
  const headers = isForm ? {} : { "Content-Type": "application/json", ...(options.headers || {}) };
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

function setActiveNav(view) {
  document.querySelectorAll(".nav-link[data-nav]").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-nav") === view);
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
  setActiveNav(view === "record-session" ? "record" : view === "comments" ? "channel" : view);

  const main = document.getElementById("main-content");
  try {
    if (view === "dashboard") await renderDashboard(main);
    else if (view === "files") await renderFiles(main);
    else if (view === "channel") await renderChannel(main);
    else if (view === "comments") await renderComments(main);
    else if (view === "sources") await renderSources(main);
    else if (view === "scripts") renderScripts(main);
    else if (view === "shorts") renderShorts(main);
    else if (view === "regenerate") renderRegenerate(main);
    else if (view === "record") renderRecordNew(main);
    else if (view === "record-session") await renderRecordSession(main);
    else if (view === "copyright") await renderCopyright(main);
    else if (view === "settings") await renderSettings(main);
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
        <button class="btn btn-secondary" onclick="navigate('record')">Record facecam</button>
        <button class="btn" onclick="navigate('scripts')">+ New script video</button>
      </div>
    </div>

    ${sys && sys.needs_attention ? `<div class="notice" style="display:flex;justify-content:space-between;align-items:center;gap:12px;">
      <span>${sys.needs_attention} thing${sys.needs_attention === 1 ? "" : "s"} need${sys.needs_attention === 1 ? "s" : ""} attention (${esc(sys.checks.filter((c) => ["warn", "bad"].includes(c.status)).map((c) => c.label).join(", "))}).</span>
      <button class="btn btn-secondary btn-sm" onclick="navigate('settings')">View status</button>
    </div>` : ""}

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
        <div class="kpi-label">Ideas waiting</div>
        <div class="kpi-value tabular-nums">${data.unused_ideas_count}</div>
        <div class="kpi-meta">${data.running_jobs_count} job${data.running_jobs_count === 1 ? "" : "s"} running</div>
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
        <div class="card-header"><h2 class="card-title">Content status</h2></div>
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

    <div class="card">
      <div class="yt-tabs">
        ${["all", "short", "long", "pdf"].map((k) => `
          <button class="yt-tab ${state.kindFilter === k ? "active" : ""}" data-kind="${k}">
            ${k === "all" ? "All content" : k === "short" ? "Shorts" : k === "long" ? "Long videos" : "PDF"} (${k === "all" ? ac.total : ac[k]})
          </button>
        `).join("")}
      </div>
      ${data.assets.length ? `
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Title</th><th>Format</th><th>Type</th><th>Status</th><th>Updated</th><th style="text-align:right;"></th></tr></thead>
            <tbody>
              ${data.assets.map((a) => `
                <tr>
                  <td><strong>${esc(a.title)}</strong>${a.error ? `<div class="hint" style="color:var(--red);">${esc(a.error)}</div>` : ""}</td>
                  <td><span class="badge ${a.kind === "short" ? "badge-red" : "badge-blue"}">${esc(a.kind.toUpperCase())}</span></td>
                  <td><span class="badge">${esc(a.source_type.replace(/_/g, " "))}</span></td>
                  <td><span class="status-pill status-${esc(a.status)}">${esc(a.status.replace(/_/g, " "))}</span></td>
                  <td class="tabular-nums hint">${fmtDate(a.updated_at)}</td>
                  <td style="text-align:right;">
                    ${a.source_type === "facecam_recording" && a.status === "draft"
                      ? `<button class="btn btn-sm" onclick="navigate('record-session',{recordId:${a.id}})">Resume</button>`
                      : a.output_path
                        ? `<button class="btn btn-secondary btn-sm" data-open="${esc(a.output_path.replace(/\/[^/]*$/, ""))}">Open folder</button>`
                        : ""}
                  </td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>
        ${renderPagination(assetsPage, "dash-assets")}
      ` : `<div class="empty-state"><h3>Nothing here yet</h3>Create a script video, record with the facecam, or clip a Short.</div>`}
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

  root.querySelectorAll(".yt-tab[data-kind]").forEach((btn) => {
    btn.onclick = () => {
      state.kindFilter = btn.getAttribute("data-kind");
      state.dashboardAssetsPage = 1;
      renderDashboard(root);
    };
  });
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
  bindPagination(root, "dash-assets", (page) => {
    state.dashboardAssetsPage = page;
    renderDashboard(root);
  });
  bindOpenButtons(root);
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
      ${d.items.length ? `<div class="table-wrap"><table class="data-table">
        <thead><tr><th>Folder</th><th>Type</th><th>Files</th><th>Size</th><th>Modified</th><th style="text-align:right;"></th></tr></thead>
        <tbody>
          ${d.items.map((i) => `
            <tr>
              <td><strong>${esc(i.name)}</strong></td>
              <td><span class="badge">${esc(i.category)}</span></td>
              <td class="tabular-nums">${i.file_count}</td>
              <td class="tabular-nums">${fmtBytes(i.size_bytes)}</td>
              <td class="tabular-nums hint">${fmtDate(i.modified)}</td>
              <td style="text-align:right;"><button class="btn btn-secondary btn-sm" data-open="${esc(i.path)}">Open</button></td>
            </tr>`).join("")}
        </tbody></table></div>`
      : `<div class="empty-state"><h3>No files yet</h3>Record a facecam video and it will appear here, ready to open.</div>`}
    </div>
  `;
  bindOpenButtons(root);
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

async function renderSources(root) {
  const data = await api(`/api/sources?filter=${encodeURIComponent(state.sourceFilter)}&page=${state.sourcesPage}&page_size=10`);
  const filtered = data.ideas;

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Sources &amp; ideas</h1>
        <p class="page-subtitle">Collect ideas and turn any into an AI Short or Facecam recording.</p>
      </div>
      <button class="btn" id="btn-news-research">Run daily news research</button>
    </div>

    <div class="split">
      <div class="card">
        <div class="yt-tabs">
          ${["all", "new", "used", "news"].map((f) => `
            <button class="yt-tab ${state.sourceFilter === f ? "active" : ""}" data-sf="${f}">${f.toUpperCase()}</button>
          `).join("")}
        </div>
        ${filtered.length ? `
          <div class="table-wrap"><table class="data-table">
            <thead><tr><th>Idea</th><th>Type</th><th>Status</th><th style="text-align:right;">Convert</th></tr></thead>
            <tbody>
              ${filtered.map((i) => `
                <tr>
                  <td><strong>${esc(i.title)}</strong>${i.summary ? `<div class="hint">${esc(i.summary)}</div>` : ""}</td>
                  <td><span class="badge">${esc(i.source_kind.replace(/_/g, " "))}</span></td>
                  <td><span class="status-pill status-${esc(i.status)}">${esc(i.status)}</span></td>
                  <td style="text-align:right;white-space:nowrap;">
                    ${i.status === "new" ? `
                      <button class="btn btn-sm" onclick="ideaToAi(${i.id})">AI video</button>
                      <button class="btn btn-secondary btn-sm" onclick="ideaToFacecam(${i.id})">Facecam</button>
                    ` : `<span class="hint">Used</span>`}
                  </td>
                </tr>
              `).join("")}
            </tbody>
          </table></div>
          ${renderPagination(data.ideas_page, "sources")}
        ` : `<div class="card-body"><div class="empty-state">No source ideas yet.</div></div>`}
      </div>

      <div class="card card-pad">
        <h2 class="card-title" style="margin-bottom:12px;">Add source</h2>
        <form class="form" id="source-form">
          <div class="field"><label class="field-label">Title</label><input type="text" name="title" required /></div>
          <div class="field"><label class="field-label">Summary</label><textarea name="summary" rows="3"></textarea></div>
          <div class="field"><label class="field-label">Source URL</label><input type="url" name="source_url" placeholder="https://..." /></div>
          <div class="field">
            <label class="field-label">Source type</label>
            <select name="source_kind">
              <option value="own_idea">Own idea</option>
              <option value="reference_video">Reference video</option>
              <option value="news">News</option>
            </select>
          </div>
          <div class="field">
            <label class="field-label">Category</label>
            <select name="category">
              <option value="tech">Tech</option><option value="ai">AI</option><option value="leak">Leak</option><option value="update">Update</option>
            </select>
          </div>
          <button type="submit" class="btn">Add source</button>
        </form>
      </div>
    </div>
  `;

  root.querySelectorAll("[data-sf]").forEach((b) => {
    b.onclick = () => {
      state.sourceFilter = b.getAttribute("data-sf");
      state.sourcesPage = 1;
      renderSources(root);
    };
  });
  bindPagination(root, "sources", (page) => {
    state.sourcesPage = page;
    renderSources(root);
  });
  document.getElementById("btn-news-research").onclick = async () => {
    await api("/api/sources/research", { method: "POST" });
    showToast("Daily news research queued");
  };
  document.getElementById("source-form").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    await api("/api/sources", { method: "POST", body: JSON.stringify(Object.fromEntries(fd.entries())) });
    showToast("Source added");
    state.sourcesPage = 1;
    renderSources(root);
  };
}

window.ideaToAi = async (id) => {
  await api(`/api/sources/${id}/ai-video`, { method: "POST" });
  showToast("AI Short queued");
  navigate("dashboard");
};

window.ideaToFacecam = async (id) => {
  const res = await api(`/api/sources/${id}/facecam`, { method: "POST" });
  navigate("record-session", { recordId: res.asset.id });
};

function renderScripts(root) {
  const styles = state.bootstrap?.styles || {};
  root.innerHTML = `
    <div class="page-header">
      <div><h1 class="page-title">Script studio</h1><p class="page-subtitle">Write a script or extract one from a YouTube URL, then render AI video or record facecam.</p></div>
    </div>
    <div class="card card-pad" style="max-width:740px;">
      <form class="form" id="script-form">
        <div class="field"><label class="field-label">Title</label><input type="text" name="title" placeholder="Optional" /></div>
        <div class="field">
          <label class="field-label"><span>Script</span><span id="script-wc" class="hint">0 words</span></label>
          <textarea name="script_text" id="script-input" rows="7" placeholder="Leave empty if extracting from a video URL below"></textarea>
        </div>
        <div class="field"><label class="field-label">...or extract from reference video URL</label><input type="url" name="video_url" placeholder="https://youtube.com/watch?v=..." /></div>
        <div class="grid-2" style="margin-bottom:0;">
          <div class="field">
            <label class="field-label">Create as</label>
            <select name="create_as" id="script-create-as">
              <option value="ai_video">AI-generated video</option>
              <option value="facecam">Facecam recording (teleprompter)</option>
            </select>
          </div>
          <div class="field" id="script-length-wrap">
            <label class="field-label">Length</label>
            <select name="length"><option value="long">Long (16:9)</option><option value="short">Short (9:16)</option></select>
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
  document.getElementById("script-form").onsubmit = async (e) => {
    e.preventDefault();
    const res = await api("/api/scripts", { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(e.target).entries())) });
    if (res.next_view === "record") navigate("record-session", { recordId: res.asset.id });
    else { showToast("Script task queued"); navigate("dashboard"); }
  };
}

function renderShorts(root) {
  root.innerHTML = `
    <div class="page-header"><div><h1 class="page-title">Shorts from URL</h1><p class="page-subtitle">Download, find highlights, cut vertical 9:16, and burn captions.</p></div></div>
    <div class="card card-pad" style="max-width:600px;">
      <form class="form" id="shorts-form">
        <div class="field"><label class="field-label">Title</label><input type="text" name="title" placeholder="Optional" /></div>
        <div class="field"><label class="field-label">YouTube URL</label><input type="url" name="youtube_url" required placeholder="https://www.youtube.com/watch?v=..." /></div>
        <button type="submit" class="btn">Queue Short</button>
      </form>
    </div>
  `;
  document.getElementById("shorts-form").onsubmit = async (e) => {
    e.preventDefault();
    await api("/api/shorts", { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(e.target).entries())) });
    showToast("Short queued");
    navigate("dashboard");
  };
}

function renderRegenerate(root) {
  root.innerHTML = `
    <div class="page-header"><div><h1 class="page-title">Regenerate video</h1><p class="page-subtitle">Rebuild the whole video with original narration and fresh visuals.</p></div></div>
    <div class="card card-pad" style="max-width:600px;">
      <form class="form" id="regen-form">
        <div class="field"><label class="field-label">Title</label><input type="text" name="title" placeholder="Optional" /></div>
        <div class="field"><label class="field-label">Source URL</label><input type="url" name="source_url" required placeholder="https://www.youtube.com/watch?v=..." /></div>
        <button type="submit" class="btn">Queue regenerate</button>
      </form>
    </div>
  `;
  document.getElementById("regen-form").onsubmit = async (e) => {
    e.preventDefault();
    await api("/api/regenerate", { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(e.target).entries())) });
    showToast("Regenerate job queued");
    navigate("dashboard");
  };
}

function renderRecordNew(root) {
  root.innerHTML = `
    <div class="page-header"><div><h1 class="page-title">Facecam studio</h1><p class="page-subtitle">Write your script and launch the built-in teleprompter camera recorder.</p></div></div>
    <div class="card card-pad" style="max-width:660px;">
      <form class="form" id="record-new-form">
        <div class="field"><label class="field-label">Title</label><input type="text" name="title" placeholder="Optional" /></div>
        <div class="field"><label class="field-label">Teleprompter script</label><textarea name="script_text" rows="9" required placeholder="What you will say..."></textarea></div>
        <button type="submit" class="btn">Start recording session</button>
      </form>
    </div>
  `;
  document.getElementById("record-new-form").onsubmit = async (e) => {
    e.preventDefault();
    const res = await api("/api/record", { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(e.target).entries())) });
    navigate("record-session", { recordId: res.asset.id });
  };
}

async function renderRecordSession(root) {
  const { asset } = await api(`/api/record/${state.activeRecordId}`);
  root.innerHTML = `
    <div class="page-header">
      <div><h1 class="page-title">${esc(asset.title)}</h1><p class="page-subtitle">Mirrored preview — saved recording is un-mirrored 9:16.</p></div>
      <button class="btn btn-secondary btn-sm" onclick="navigate('dashboard')">Back to dashboard</button>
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

  let stream, recorder, chunks = [], timer;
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
      playback.src = URL.createObjectURL(blob);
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

async function renderCopyright(root) {
  const data = await api(`/api/copyright?page=${state.copyrightPage}&page_size=10`);
  root.innerHTML = `
    <div class="page-header"><div><h1 class="page-title">Copyright checks</h1><p class="page-subtitle">Advisory pre-publish checks for your studio assets.</p></div></div>
    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">Total</div><div class="kpi-value tabular-nums">${data.check_counts.total}</div></div>
      <div class="kpi-card"><div class="kpi-label">Clear</div><div class="kpi-value tabular-nums">${data.check_counts.clear}</div></div>
      <div class="kpi-card"><div class="kpi-label">Flagged</div><div class="kpi-value tabular-nums">${data.check_counts.flagged}</div></div>
      <div class="kpi-card"><div class="kpi-label">Unchecked</div><div class="kpi-value tabular-nums">${data.check_counts.unchecked}</div></div>
    </div>
    <div class="card">
      ${data.assets.length ? `<div class="table-wrap"><table class="data-table">
        <thead><tr><th>Asset</th><th>Status</th><th>Details</th><th style="text-align:right;">Action</th></tr></thead>
        <tbody>
          ${data.assets.map((a) => `
            <tr>
              <td><strong>${esc(a.title)}</strong></td>
              <td><span class="status-pill ${a.copyright_check ? `status-${esc(a.copyright_check.status)}` : ""}">${esc(a.copyright_check ? a.copyright_check.status.replace(/_/g, " ") : "not checked")}</span></td>
              <td class="hint">${esc(a.copyright_check?.details || "—")}</td>
              <td style="text-align:right;"><button class="btn btn-secondary btn-sm" onclick="runCopyright(${a.id})">Run check</button></td>
            </tr>
          `).join("")}
        </tbody>
      </table></div>
      ${renderPagination(data.assets_page, "copyright")}
      ` : `<div class="card-body"><div class="empty-state">No assets yet.</div></div>`}
    </div>
  `;
  bindPagination(root, "copyright", (page) => {
    state.copyrightPage = page;
    renderCopyright(root);
  });
}

window.runCopyright = async (id) => {
  await api(`/api/copyright/${id}/check`, { method: "POST" });
  showToast("Copyright check queued");
  navigate("copyright");
};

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
      ${fmtNum(c.channels)} channel${c.channels === 1 ? "" : "s"} · ${fmtNum(c.videos)} videos · ${fmtNum(c.assets)} assets · ${fmtNum(c.ideas)} ideas · ${fmtNum(c.jobs)} jobs
    </div>
    ${info.reconnect_youtube_needed ? `<div class="notice" style="margin-top:10px;margin-bottom:0;">An imported YouTube channel needs to be reconnected once in the YouTube / Google section above (OAuth tokens are encrypted per computer).</div>` : ""}
    <div id="db-import-notice"></div>
  `;

  card.querySelector("#btn-db-export").onclick = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const resp = await fetch(`${desktop.apiBase}/api/settings/database/export`);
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
          Imported ${fmtNum(ic.channels)} channel(s), ${fmtNum(ic.videos)} video(s), ${fmtNum(ic.assets)} asset(s), and ${fmtNum(ic.ideas)} idea(s).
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

async function renderJobs(root) {
  const data = await api(`/api/jobs?page=${state.jobsPage}&page_size=15`);
  const jc = data.job_counts;
  root.innerHTML = `
    <div class="page-header"><div><h1 class="page-title">Background jobs</h1><p class="page-subtitle">In-process Python worker log (auto-refreshes every 3s from local DB).</p></div></div>
    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">Total runs</div><div class="kpi-value tabular-nums">${jc.total}</div></div>
      <div class="kpi-card"><div class="kpi-label">Running</div><div class="kpi-value tabular-nums">${jc.running}</div></div>
      <div class="kpi-card"><div class="kpi-label">Succeeded</div><div class="kpi-value tabular-nums">${jc.succeeded}</div></div>
      <div class="kpi-card"><div class="kpi-label">Failed / Stub</div><div class="kpi-value tabular-nums">${jc.failed + jc.needs_implementation}</div></div>
    </div>
    <div class="card">
      ${data.jobs.length ? `<div class="table-wrap"><table class="data-table">
        <thead><tr><th>Task</th><th>Target</th><th>Status</th><th>Started</th><th>Finished</th></tr></thead>
        <tbody>
          ${data.jobs.map((j) => `
            <tr>
              <td><strong>${esc(j.task_name)}</strong>${j.error ? `<div class="hint" style="color:var(--red);">${esc(j.error)}</div>` : ""}</td>
              <td><span class="badge">${esc(j.related_kind || "task")}${j.related_id ? ` #${j.related_id}` : ""}</span></td>
              <td><span class="status-pill status-${esc(j.status)}">${esc(j.status.replace(/_/g, " "))}</span></td>
              <td class="tabular-nums hint">${j.started_at ? new Date(j.started_at).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "—"}</td>
              <td class="tabular-nums hint">${j.finished_at ? new Date(j.finished_at).toLocaleTimeString() : "—"}</td>
            </tr>
          `).join("")}
        </tbody>
      </table></div>
      ${renderPagination(data.jobs_page, "jobs")}
      ` : `<div class="card-body"><div class="empty-state">No background jobs yet.</div></div>`}
    </div>
  `;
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
  }, 180);
});

desktop.onWindowFocus(() => {
  refreshBootstrap().then(() => {
    if (["dashboard", "channel"].includes(state.view)) navigate(state.view);
    else if (state.view === "settings") { state.refreshAi?.(); state.refreshStatus?.(); }
  }).catch(() => {});
});

(async function init() {
  await refreshBootstrap();
  await navigate(state.bootstrap.setup_needed ? "settings" : "dashboard");
})();
