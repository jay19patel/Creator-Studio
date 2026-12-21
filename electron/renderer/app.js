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
  bootstrap: null,
  activeRecordId: null,
  activeCommentsVideoId: null,
  jobsTimer: null,
  aiTimer: null,
  refreshAi: null,
};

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
    throw new Error(data.detail || `Request failed (${resp.status})`);
  }
  return data;
}

function setActiveNav(view) {
  document.querySelectorAll(".nav-link[data-nav]").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-nav") === view);
  });
}

async function refreshBootstrap() {
  state.bootstrap = await api("/api/bootstrap");
  const model = state.bootstrap.llm_model || "";
  document.getElementById("ai-name").textContent = model ? model.replace(/^ollama\//, "") : "Off";
  document.getElementById("ai-dot").className = `dot${model ? " on" : ""}`;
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
  clearTimeout(state.aiTimer);
  state.jobsTimer = null;
  state.refreshAi = null;
  state.view = view;
  if (opts.recordId !== undefined) state.activeRecordId = opts.recordId;
  if (opts.videoId !== undefined) state.activeCommentsVideoId = opts.videoId;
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
  const data = await api(`/api/dashboard?kind=${encodeURIComponent(state.kindFilter)}`);
  const cs = data.channel_summary;
  const ac = data.asset_counts;
  const q = state.search.toLowerCase();
  const filteredAssets = data.assets.filter((a) =>
    !q || `${a.title} ${a.kind} ${a.source_type} ${a.status}`.toLowerCase().includes(q)
  );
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
        <p class="page-subtitle">Your channel and your content at a glance.</p>
      </div>
      <div class="page-actions">
        <button class="btn btn-secondary" onclick="navigate('record')">Record facecam</button>
        <button class="btn" onclick="navigate('scripts')">+ New script video</button>
      </div>
    </div>

    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">Channel views</div>
        <div class="kpi-value tabular-nums">${cs.connected ? fmtNum(cs.total_views) : "—"}</div>
        <div class="kpi-meta">${cs.connected ? `${cs.video_count} videos synced` : "YouTube not connected"}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Engagement</div>
        <div class="kpi-value tabular-nums">${cs.connected ? `${cs.engagement_rate}%` : "—"}</div>
        <div class="kpi-meta tabular-nums">${cs.connected ? `${fmtNum(cs.total_likes)} likes · ${fmtNum(cs.total_comments)} comments` : "Likes + comments per view"}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Content made</div>
        <div class="kpi-value tabular-nums">${ac.total}</div>
        <div class="kpi-meta">${ac.done} ready · ${ac.draft} drafts</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Ideas waiting</div>
        <div class="kpi-value tabular-nums">${data.unused_ideas_count}</div>
        <div class="kpi-meta">${data.running_jobs_count} jobs running</div>
      </div>
    </div>

    <div class="split-wide">
      <div class="card">
        <div class="card-header"><h2 class="card-title">Views · last 14 days</h2></div>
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

    <div class="card">
      <div class="yt-tabs">
        ${["all", "short", "long", "pdf"].map((k) => `
          <button class="yt-tab ${state.kindFilter === k ? "active" : ""}" data-kind="${k}">
            ${k === "all" ? "All content" : k === "short" ? "Shorts" : k === "long" ? "Long videos" : "PDF"} (${k === "all" ? ac.total : ac[k]})
          </button>
        `).join("")}
      </div>
      ${filteredAssets.length ? `
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Title</th><th>Format</th><th>Type</th><th>Status</th><th>Updated</th><th style="text-align:right;"></th></tr></thead>
            <tbody>
              ${filteredAssets.map((a) => `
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
      ` : `<div class="empty-state"><h3>Nothing here yet</h3>Create a script video, record with the facecam, or clip a Short.</div>`}
    </div>
  `;

  root.querySelectorAll(".yt-tab[data-kind]").forEach((btn) => {
    btn.onclick = () => {
      state.kindFilter = btn.getAttribute("data-kind");
      renderDashboard(root);
    };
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
  const data = await api("/api/channel");
  const googleOk = state.bootstrap?.google_configured;
  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Channel analytics</h1>
        <p class="page-subtitle">YouTube stats, tag response breakdown, daily snapshot trends, and comments.</p>
      </div>
      <div class="page-actions">
        <button class="btn" id="btn-connect-channel">+ Connect a channel</button>
      </div>
    </div>
    ${!data.channels.length ? `
      <div class="card card-pad"><div class="empty-state">
        <h3>No YouTube channel connected</h3>
        <p class="hint" style="margin:6px 0 14px;">Connect your channel to sync video stats and comments. Needs a Google Client ID in Settings.</p>
      </div></div>
    ` : data.channels.map((c) => `
      <div class="card" style="margin-bottom:20px;">
        <div class="card-header">
          <div>
            <h2 class="card-title">${esc(c.channel_title)}</h2>
            <div class="hint">${c.summary.video_count} videos · ${c.summary.shorts_count} Shorts · ${c.summary.long_count} Long</div>
          </div>
          <button class="btn btn-secondary btn-sm" onclick="syncChannel(${c.id})">Sync now</button>
        </div>
        <div class="card-body">
          <div class="kpi-grid">
            <div class="kpi-card" style="background:var(--bg-recessed);"><div class="kpi-label">Total views</div><div class="kpi-value tabular-nums">${fmtNum(c.summary.total_views)}</div></div>
            <div class="kpi-card" style="background:var(--bg-recessed);"><div class="kpi-label">Total likes</div><div class="kpi-value tabular-nums">${fmtNum(c.summary.total_likes)}</div></div>
            <div class="kpi-card" style="background:var(--bg-recessed);"><div class="kpi-label">Comments</div><div class="kpi-value tabular-nums">${fmtNum(c.summary.total_comments)}</div></div>
            <div class="kpi-card" style="background:var(--bg-recessed);"><div class="kpi-label">Engagement</div><div class="kpi-value tabular-nums">${c.summary.engagement_rate}%</div></div>
          </div>
          <div class="card card-pad" style="box-shadow:none;margin-bottom:18px;">
            <h3 class="card-title" style="margin-bottom:12px;">Views · last 14 days</h3>
            ${lineChart(c.summary.trend)}
          </div>
          ${c.breakdown.length ? `
            <div class="card card-pad" style="background:var(--bg-recessed);box-shadow:none;margin-bottom:18px;">
              <h3 class="card-title" style="margin-bottom:12px;">Audience response by tag</h3>
              ${c.breakdown.map((r, i) => {
                const pct = c.summary.max_tag_views ? Math.max(4, Math.round((r.avg_views / c.summary.max_tag_views) * 100)) : 4;
                return `<div class="bar-row">
                  <div class="bar-row-head">
                    <span><span class="badge">${esc(r.tag)}</span> (${r.count})</span>
                    <span class="tabular-nums"><strong>${fmtNum(r.avg_views)}</strong> views · ${fmtNum(r.avg_likes)} likes</span>
                  </div>
                  <div class="bar-track" style="background:var(--bg-elevated);"><div class="bar-fill ${i === 0 ? "top" : ""}" style="width:${pct}%"></div></div>
                </div>`;
              }).join("")}
            </div>
          ` : ""}
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Video</th><th>Tag</th><th>Views</th><th>Likes</th><th>Comments</th></tr></thead>
              <tbody>
                ${c.videos.map((v) => `
                  <tr>
                    <td>
                      <div style="display:flex;align-items:center;gap:12px;">
                        ${v.thumbnail_url ? `<img class="thumb" src="${esc(v.thumbnail_url)}" alt="" />` : ""}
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
        </div>
      </div>
    `).join("")}
  `;

  document.getElementById("btn-connect-channel").onclick = () => {
    if (!googleOk) {
      showToast("Configure Google Client ID & Secret in Setup & Settings first.");
      navigate("settings");
      return;
    }
    desktop.openExternal(`${desktop.apiBase}/channel/connect`);
  };
}

window.syncChannel = async (id) => {
  await api(`/api/channel/${id}/sync`, { method: "POST" });
  showToast("Channel sync queued");
};

window.updateVideoTag = async (videoId, tag) => {
  await api(`/api/channel/videos/${videoId}/tag`, {
    method: "POST",
    body: JSON.stringify({ content_tag: tag }),
  });
  showToast(`Tagged as ${tag}`);
};

async function renderComments(root) {
  const data = await api(`/api/channel/videos/${state.activeCommentsVideoId}/comments`);
  const v = data.video;
  root.innerHTML = `
    <div style="margin-bottom:14px;"><button class="btn btn-secondary btn-sm" onclick="navigate('channel')">&larr; Back to channel</button></div>
    <div class="card card-pad" style="margin-bottom:18px;">
      <h1 class="page-title">${esc(v.title)}</h1>
      <p class="page-subtitle tabular-nums">${fmtNum(v.view_count)} views · ${fmtNum(v.like_count)} likes · ${fmtNum(v.comment_count)} comments</p>
    </div>
    <div class="card card-body">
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
  `;
}

async function renderSources(root) {
  const data = await api("/api/sources");
  const filtered = data.ideas.filter((i) => {
    if (state.sourceFilter === "news") return i.source_kind === "news";
    if (state.sourceFilter === "new" || state.sourceFilter === "used") return i.status === state.sourceFilter;
    return true;
  });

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
    b.onclick = () => { state.sourceFilter = b.getAttribute("data-sf"); renderSources(root); };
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

  document.getElementById("rec-font").oninput = (e) => { textEl.style.fontSize = `${e.target.value}px`; };
  btnCam.onclick = async () => {
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: true });
      preview.srcObject = stream;
      btnCam.disabled = true;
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
    statusEl.textContent = "Stopped. Review on the right, then upload.";
  };
}

async function renderCopyright(root) {
  const data = await api("/api/copyright");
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
      </table></div>` : `<div class="card-body"><div class="empty-state">No assets yet.</div></div>`}
    </div>
  `;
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

    <div class="card" id="ai-card"></div>

    <div class="card card-pad">
      <h2 class="card-title" style="margin-bottom:4px;">Files folder</h2>
      <p class="hint" style="margin-bottom:12px;">Recordings, videos and scripts are saved here, so you can find them in Finder.</p>
      <div class="path-box">
        <code title="${esc(s.workspace_dir)}">${esc(s.workspace_dir)}</code>
        <button type="button" class="btn btn-secondary btn-sm" id="btn-change-folder">Change</button>
        <button type="button" class="btn btn-secondary btn-sm" id="btn-open-folder">Open</button>
      </div>
    </div>

    <details class="card">
      <summary>Advanced: cloud AI, YouTube connection, tools</summary>
      <form class="card-body form" id="settings-form">
        <div class="sub-title">Cloud AI (optional)</div>
        <div class="field">
          <label class="field-label">Pick a cloud model</label>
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
        <div class="field">
          <label class="field-label">Ollama address</label>
          <input type="text" name="ollama_api_base" value="${esc(s.ollama_api_base)}" placeholder="http://127.0.0.1:11434" />
        </div>

        <div class="sub-title">YouTube connection (optional)</div>
        <p class="hint">Only needed for Channel analytics. In Google Cloud Console, enable YouTube Data API v3 and add this redirect URI:</p>
        <div class="field">
          <div style="display:flex;gap:8px;">
            <input type="text" readonly value="${esc(s.google_redirect_uri)}" id="redirect-uri-box" />
            <button type="button" class="btn btn-secondary" id="btn-copy-uri">Copy</button>
          </div>
        </div>
        <div class="grid-2" style="margin-bottom:0;">
          <div class="field"><label class="field-label">Google Client ID</label><input type="text" name="google_client_id" value="${esc(s.google_client_id)}" placeholder="1234567890-xxxx.apps.googleusercontent.com" /></div>
          <div class="field"><label class="field-label"><span>Google Client Secret</span><span class="hint">${s.has_google_client_secret ? "Saved" : "Not set"}</span></label><input type="password" name="google_client_secret" placeholder="${s.has_google_client_secret ? "•••••••• (blank keeps existing)" : "GOCSPX-..."}" /></div>
        </div>

        <div class="sub-title">Tools</div>
        <div class="field">
          <label class="field-label"><span>FFmpeg path</span><span class="hint">${s.ffmpeg_detected ? `Found: ${esc(s.ffmpeg_detected)}` : "Not found. Install with: brew install ffmpeg"}</span></label>
          <input type="text" name="ffmpeg_path" value="${esc(s.ffmpeg_path)}" placeholder="${esc(s.ffmpeg_detected || "/opt/homebrew/bin/ffmpeg")}" />
        </div>
        <div><button type="submit" class="btn">Save settings</button></div>
      </form>
    </details>
  `;

  const modelInput = document.getElementById("llm-model-input");
  document.getElementById("llm-preset").onchange = (e) => { if (e.target.value) modelInput.value = e.target.value; };
  document.getElementById("btn-copy-uri").onclick = async () => {
    await navigator.clipboard.writeText(document.getElementById("redirect-uri-box").value).catch(() => {});
    showToast("Redirect URI copied");
  };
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
  const pulling = Object.keys(st.pulling);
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

      <div class="sub-title">Recommended downloads</div>
      ${st.recommended.map((r) => {
        const pull = st.pulling[r.model];
        const side = installed.has(r.model)
          ? `<span class="badge">Installed</span>`
          : pull && !pull.error
            ? `<div class="progress"><div class="hint tabular-nums" style="margin-bottom:4px;">${pull.percent}% · ${esc(pull.status || "downloading")}</div><div class="bar-track"><div class="bar-fill" style="width:${pull.percent}%"></div></div></div>`
            : `<button class="btn btn-sm" data-pull="${esc(r.model)}" ${st.running ? "" : "disabled"}>Download</button>`;
        return `<div class="row-item">
          <div class="meta"><strong>${esc(r.model)} <span class="hint">· ${esc(r.size)}</span></strong><span class="hint">${esc(r.note)}</span>${pull && pull.error ? `<span class="hint" style="color:var(--red);">${esc(pull.error)}</span>` : ""}</div>
          <div class="side">${side}</div>
        </div>`;
      }).join("")}

      <div style="display:flex;align-items:center;gap:10px;margin-top:18px;flex-wrap:wrap;">
        <button class="btn btn-secondary btn-sm" id="ai-test" ${st.active_model ? "" : "disabled"}>Test current model</button>
        ${st.active_model ? `<button class="btn btn-secondary btn-sm" id="ai-off">Turn AI off</button>` : ""}
        <span class="hint" id="ai-test-out"></span>
      </div>
    </div>
  `;

  const reload = () => renderLocalAi(card, modelInput);
  state.refreshAi = reload;
  card.querySelector("#ai-refresh").onclick = reload;
  const install = card.querySelector("#ai-install");
  if (install) install.onclick = () => desktop.openExternal("https://ollama.com/download");
  card.querySelectorAll("[data-use]").forEach((b) => {
    b.onclick = async () => {
      await saveModel(`ollama/${b.getAttribute("data-use")}`, modelInput);
      showToast(`Now using ${b.getAttribute("data-use")}`);
      reload();
    };
  });
  card.querySelectorAll("[data-pull]").forEach((b) => {
    b.onclick = async () => {
      try {
        await api("/api/llm/pull", { method: "POST", body: JSON.stringify({ model: b.getAttribute("data-pull") }) });
      } catch (err) { showToast(err.message); }
      reload();
    };
  });
  const off = card.querySelector("#ai-off");
  if (off) off.onclick = async () => { await saveModel("", modelInput); showToast("AI turned off"); reload(); };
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

  // Keep progress bars live while a download runs; stop once this card leaves the page.
  clearTimeout(state.aiTimer);
  if (pulling.some((m) => !st.pulling[m].error)) {
    state.aiTimer = setTimeout(() => { if (document.body.contains(card)) reload(); }, 1500);
  }
}

async function renderJobs(root) {
  const data = await api("/api/jobs");
  const jc = data.job_counts;
  root.innerHTML = `
    <div class="page-header"><div><h1 class="page-title">Background jobs</h1><p class="page-subtitle">In-process Python worker log (auto-refreshes every 3s).</p></div></div>
    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">Recent runs</div><div class="kpi-value tabular-nums">${jc.total}</div></div>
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
              <td class="tabular-nums hint">${j.started_at ? new Date(j.started_at).toLocaleTimeString() : "—"}</td>
              <td class="tabular-nums hint">${j.finished_at ? new Date(j.finished_at).toLocaleTimeString() : "—"}</td>
            </tr>
          `).join("")}
        </tbody>
      </table></div>` : `<div class="card-body"><div class="empty-state">No background jobs yet.</div></div>`}
    </div>
  `;
}

document.querySelectorAll("[data-nav]").forEach((btn) => {
  btn.addEventListener("click", () => navigate(btn.getAttribute("data-nav")));
});

const searchEl = document.getElementById("quick-search");
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) {
    e.preventDefault();
    searchEl.focus();
  }
});
searchEl.addEventListener("input", () => {
  state.search = searchEl.value.trim();
  if (state.view === "dashboard") navigate("dashboard");
});

desktop.onWindowFocus(() => {
  refreshBootstrap().then(() => {
    if (["dashboard", "channel"].includes(state.view)) navigate(state.view);
    else if (state.view === "settings" && state.refreshAi) state.refreshAi();
  }).catch(() => {});
});

(async function init() {
  await refreshBootstrap();
  await navigate(state.bootstrap.setup_needed ? "settings" : "dashboard");
})();
