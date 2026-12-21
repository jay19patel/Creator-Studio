const desktop = window.studioDesktop || {
  platform: "web",
  apiBase: "http://127.0.0.1:8084",
  openExternal: (url) => window.open(url, "_blank"),
  onWindowFocus: () => {},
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
  const { user, google_configured } = state.bootstrap;
  const avatarEl = document.getElementById("profile-avatar");
  if (user.picture_url) {
    avatarEl.innerHTML = `<img src="${esc(user.picture_url)}" alt="" />`;
  } else {
    avatarEl.textContent = (user.name || user.email || "C")[0].toUpperCase();
  }
  document.getElementById("profile-name").textContent = user.name || user.email || "Local workspace";

  const gBtn = document.getElementById("google-status-btn");
  if (user.google_connected) {
    gBtn.textContent = "Google Connected";
    gBtn.onclick = async () => {
      await api("/api/auth/disconnect", { method: "POST" });
      await refreshBootstrap();
      showToast("Google account disconnected");
    };
  } else if (google_configured) {
    gBtn.textContent = "Connect Google";
    gBtn.onclick = () => {
      desktop.openExternal(`${desktop.apiBase}/auth/google/start`);
    };
  } else {
    gBtn.textContent = "Setup Google";
    gBtn.onclick = () => navigate("settings");
  }
}

async function navigate(view, opts = {}) {
  clearInterval(state.jobsTimer);
  state.jobsTimer = null;
  state.view = view;
  if (opts.recordId !== undefined) state.activeRecordId = opts.recordId;
  if (opts.videoId !== undefined) state.activeCommentsVideoId = opts.videoId;
  setActiveNav(view === "record-session" ? "record" : view === "comments" ? "channel" : view);

  const main = document.getElementById("main-content");
  try {
    if (view === "dashboard") await renderDashboard(main);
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

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Studio dashboard</h1>
        <p class="page-subtitle">Desktop overview of your channel insights, content pipeline, and background jobs.</p>
      </div>
      <div class="page-actions">
        <button class="btn btn-secondary" onclick="navigate('record')">Record facecam</button>
        <button class="btn btn-secondary" onclick="navigate('shorts')">Clip Short</button>
        <button class="btn" onclick="navigate('scripts')">+ New script video</button>
      </div>
    </div>

    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">Channel views</div>
        <div class="kpi-value tabular-nums">${cs.connected ? fmtNum(cs.total_views) : "—"}</div>
        <div class="kpi-meta">${cs.connected ? `${cs.video_count} synced videos` : "Connect YouTube in Channel analytics"}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Engagement rate</div>
        <div class="kpi-value tabular-nums">${cs.connected ? `${cs.engagement_rate}%` : "—"}</div>
        <div class="kpi-meta tabular-nums">${cs.connected ? `${fmtNum(cs.total_likes)} likes · ${fmtNum(cs.total_comments)} comments` : "No channel synced yet"}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Content pipeline</div>
        <div class="kpi-value tabular-nums">${ac.total}</div>
        <div class="kpi-meta">${ac.done} ready · ${ac.active} active · ${ac.draft} draft</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Ideas &amp; queue</div>
        <div class="kpi-value tabular-nums">${data.unused_ideas_count}</div>
        <div class="kpi-meta">${data.running_jobs_count} running jobs</div>
      </div>
    </div>

    <div class="grid-3">
      <div class="card">
        <div class="card-header"><h2 class="card-title">What performs best</h2></div>
        <div class="card-body">
          ${cs.tag_breakdown.length ? cs.tag_breakdown.map((r, i) => {
            const pct = cs.max_tag_views ? Math.max(4, Math.round((r.avg_views / cs.max_tag_views) * 100)) : 4;
            return `<div class="bar-row">
              <div class="bar-row-head">
                <span><span class="badge">${esc(r.tag)}</span> (${r.count})</span>
                <strong class="tabular-nums">${fmtNum(r.avg_views)} avg</strong>
              </div>
              <div class="bar-track"><div class="bar-fill ${i === 0 ? "top" : ""}" style="width:${pct}%"></div></div>
            </div>`;
          }).join("") : `<p class="hint">Connect and tag YouTube videos to see top formats.</p>`}
        </div>
      </div>

      <div class="card">
        <div class="card-header"><h2 class="card-title">${cs.top_videos.length ? "Top channel videos" : "Fresh ideas"}</h2></div>
        <div class="card-body">
          ${cs.top_videos.length ? cs.top_videos.map((v) => `
            <div style="display:flex;justify-content:space-between;gap:10px;padding:7px 0;border-bottom:1px solid var(--border);cursor:pointer;" onclick="navigate('comments',{videoId:${v.id}})">
              <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(v.title)}</span>
              <span class="hint tabular-nums">${fmtNum(v.view_count)}</span>
            </div>
          `).join("") : (data.recent_ideas.length ? data.recent_ideas.map((i) => `
            <div style="padding:7px 0;border-bottom:1px solid var(--border);">
              <strong style="font-size:13px;">${esc(i.title)}</strong>
              <div class="hint">${esc(i.source_kind.replace("_", " "))}</div>
            </div>
          `).join("") : `<p class="hint">Add ideas in Sources &amp; ideas to get started.</p>`)}
        </div>
      </div>

      <div class="card">
        <div class="card-header"><h2 class="card-title">Recent background jobs</h2></div>
        <div class="card-body">
          ${data.recent_jobs.length ? data.recent_jobs.slice(0, 4).map((j) => `
            <div style="display:flex;justify-content:space-between;align-items:center;padding:7px 0;border-bottom:1px solid var(--border);">
              <span style="font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(j.task_name)}</span>
              <span class="status-pill status-${esc(j.status)}">${esc(j.status.replace(/_/g, " "))}</span>
            </div>
          `).join("") : `<p class="hint">No jobs logged yet.</p>`}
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
            <thead><tr><th>Title</th><th>Format</th><th>Pipeline</th><th>Status</th><th>Updated</th><th style="text-align:right;">Action</th></tr></thead>
            <tbody>
              ${filteredAssets.map((a) => `
                <tr>
                  <td><strong>${esc(a.title)}</strong>${a.error ? `<div class="hint" style="color:var(--red-text);">${esc(a.error)}</div>` : ""}</td>
                  <td><span class="badge ${a.kind === "short" ? "badge-red" : "badge-blue"}">${esc(a.kind.toUpperCase())}</span></td>
                  <td><span class="badge">${esc(a.source_type.replace(/_/g, " "))}</span></td>
                  <td><span class="status-pill status-${esc(a.status)}">${esc(a.status.replace(/_/g, " "))}</span></td>
                  <td class="tabular-nums hint">${fmtDate(a.updated_at)}</td>
                  <td style="text-align:right;">
                    ${a.source_type === "facecam_recording" && a.status === "draft"
                      ? `<button class="btn btn-sm" onclick="navigate('record-session',{recordId:${a.id}})">Resume</button>`
                      : `<button class="btn btn-secondary btn-sm" onclick="navigate('copyright')">Checks</button>`}
                  </td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>
      ` : `<div class="card-body"><div class="empty-state">No content yet. Create a Short, Script, or Facecam video above.</div></div>`}
    </div>
  `;

  root.querySelectorAll(".yt-tab[data-kind]").forEach((btn) => {
    btn.onclick = () => {
      state.kindFilter = btn.getAttribute("data-kind");
      renderDashboard(root);
    };
  });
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
        <p class="hint" style="margin:6px 0 14px;">Connect your channel via Google OAuth to sync video stats, comments, and daily snapshots.</p>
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
          ${c.breakdown.length ? `
            <div class="card card-pad" style="background:var(--bg-recessed);margin-bottom:18px;">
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
                          <div style="font-weight:500;cursor:pointer;color:var(--yt-blue);" onclick="navigate('comments',{videoId:${v.id}})">${esc(v.title)}</div>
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
  const presets = [
    { label: "Disabled (manual tagging)", value: "" },
    { label: "Ollama Local — qwen2.5:3b (Recommended 8GB)", value: "ollama/qwen2.5:3b" },
    { label: "Ollama Local — llama3.2:3b", value: "ollama/llama3.2:3b" },
    { label: "OpenAI — gpt-4o-mini", value: "gpt-4o-mini" },
    { label: "Claude — claude-3-5-haiku-20241022", value: "claude-3-5-haiku-20241022" },
    { label: "Gemini — gemini/gemini-2.0-flash", value: "gemini/gemini-2.0-flash" },
  ];
  const matchedPreset = presets.some((p) => p.value === s.llm_model) ? s.llm_model : "__custom__";

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Setup &amp; Settings</h1>
        <p class="page-subtitle">Configure everything right here — saved securely inside your Mac app data folder (no .env file needed).</p>
      </div>
      <div class="page-actions">
        <button class="btn btn-secondary" id="btn-continue-local">Continue to Studio</button>
      </div>
    </div>

    <div class="kpi-grid" style="grid-template-columns:repeat(3,minmax(0,1fr));">
      <div class="kpi-card">
        <div class="kpi-label">Google OAuth (Drive + YouTube)</div>
        <div class="kpi-value" style="font-size:18px;color:${s.google_configured ? "var(--green-text)" : "var(--amber-text)"};">
          ${s.google_configured ? "Configured" : "Needs Client ID & Secret"}
        </div>
        <div class="kpi-meta">${state.bootstrap?.user?.google_connected ? "Account signed in" : "Optional for offline local mode"}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">AI / Local LLM</div>
        <div class="kpi-value" style="font-size:18px;">${esc(s.llm_model || "Disabled")}</div>
        <div class="kpi-meta">Used for auto-tagging &amp; future AI scripts</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Storage &amp; Tools</div>
        <div class="kpi-value" style="font-size:18px;color:var(--green-text);">${s.has_encryption_key ? "Encrypted" : "Ready"}</div>
        <div class="kpi-meta">${s.ffmpeg_detected ? `ffmpeg: ${esc(s.ffmpeg_detected)}` : "ffmpeg: not detected yet"}</div>
      </div>
    </div>

    <form class="form" id="settings-form">
      <div class="grid-2">
        <div class="card card-pad">
          <h2 class="card-title" style="margin-bottom:6px;">1. Google Cloud OAuth</h2>
          <p class="hint" style="margin-bottom:14px;">Enable Google Drive API &amp; YouTube Data API v3 in Google Cloud Console, then paste this Redirect URI:</p>

          <div class="field" style="margin-bottom:12px;">
            <label class="field-label">Authorized Redirect URI</label>
            <div style="display:flex;gap:8px;">
              <input type="text" readonly value="${esc(s.google_redirect_uri)}" id="redirect-uri-box" />
              <button type="button" class="btn btn-secondary" id="btn-copy-uri">Copy</button>
            </div>
          </div>

          <div class="field" style="margin-bottom:12px;">
            <label class="field-label">Google Client ID</label>
            <input type="text" name="google_client_id" value="${esc(s.google_client_id)}" placeholder="1234567890-xxxx.apps.googleusercontent.com" />
          </div>

          <div class="field">
            <label class="field-label"><span>Google Client Secret</span><span class="hint">${s.has_google_client_secret ? "Saved" : "Not set"}</span></label>
            <input type="password" name="google_client_secret" placeholder="${s.has_google_client_secret ? "•••••••• (leave blank to keep existing)" : "GOCSPX-..."}" />
          </div>
        </div>

        <div class="card card-pad">
          <h2 class="card-title" style="margin-bottom:6px;">2. AI / LLM Configuration</h2>
          <p class="hint" style="margin-bottom:14px;">Run a local model with Ollama on your Mac (free) or enter a cloud API key.</p>

          <div class="field" style="margin-bottom:12px;">
            <label class="field-label">Model Preset</label>
            <select id="llm-preset">
              ${presets.map((p) => `<option value="${esc(p.value)}" ${matchedPreset === p.value ? "selected" : ""}>${esc(p.label)}</option>`).join("")}
              <option value="__custom__" ${matchedPreset === "__custom__" ? "selected" : ""}>Custom LiteLLM model string</option>
            </select>
          </div>

          <div class="field" style="margin-bottom:12px;">
            <label class="field-label">LLM Model Identifier</label>
            <input type="text" name="llm_model" id="llm-model-input" value="${esc(s.llm_model)}" placeholder="e.g. ollama/qwen2.5:3b" />
          </div>

          <div class="field" style="margin-bottom:12px;">
            <label class="field-label">Ollama Base URL</label>
            <input type="text" name="ollama_api_base" value="${esc(s.ollama_api_base)}" placeholder="http://127.0.0.1:11434" />
          </div>

          <div class="grid-3" style="margin-bottom:0;gap:10px;">
            <div class="field">
              <label class="field-label">OpenAI Key</label>
              <input type="password" name="openai_api_key" placeholder="${s.has_openai_key ? "•••• saved" : "sk-..."}" />
            </div>
            <div class="field">
              <label class="field-label">Anthropic Key</label>
              <input type="password" name="anthropic_api_key" placeholder="${s.has_anthropic_key ? "•••• saved" : "sk-ant-..."}" />
            </div>
            <div class="field">
              <label class="field-label">Gemini Key</label>
              <input type="password" name="gemini_api_key" placeholder="${s.has_gemini_key ? "•••• saved" : "AIza..."}" />
            </div>
          </div>
        </div>
      </div>

      <div class="card card-pad">
        <h2 class="card-title" style="margin-bottom:12px;">3. Mac Paths &amp; App Data</h2>
        <div class="grid-2" style="margin-bottom:0;">
          <div class="field">
            <label class="field-label"><span>FFmpeg Binary Path (optional override)</span><span class="hint">${s.ffmpeg_detected ? "Detected" : "Auto-detect"}</span></label>
            <input type="text" name="ffmpeg_path" value="${esc(s.ffmpeg_path)}" placeholder="${esc(s.ffmpeg_detected || "/opt/homebrew/bin/ffmpeg")}" />
          </div>
          <div class="field">
            <label class="field-label">App Data &amp; Settings File (userData)</label>
            <input type="text" readonly value="${esc(s.settings_file)}" />
          </div>
        </div>
      </div>

      <div style="display:flex;gap:10px;flex-wrap:wrap;">
        <button type="submit" class="btn">Save settings</button>
        <button type="button" class="btn btn-secondary" id="btn-save-connect">Save &amp; Connect Google</button>
      </div>
    </form>
  `;

  document.getElementById("btn-copy-uri").onclick = async () => {
    const uri = document.getElementById("redirect-uri-box").value;
    await navigator.clipboard.writeText(uri).catch(() => {});
    showToast("Redirect URI copied");
  };

  const presetSel = document.getElementById("llm-preset");
  const modelInput = document.getElementById("llm-model-input");
  presetSel.onchange = () => {
    if (presetSel.value !== "__custom__") modelInput.value = presetSel.value;
  };

  const saveForm = async (dismiss = true) => {
    const fd = new FormData(document.getElementById("settings-form"));
    const payload = Object.fromEntries(fd.entries());
    payload.setup_dismissed = dismiss;
    const saved = await api("/api/settings", { method: "POST", body: JSON.stringify(payload) });
    await refreshBootstrap();
    return saved;
  };

  document.getElementById("settings-form").onsubmit = async (e) => {
    e.preventDefault();
    await saveForm(true);
    showToast("Settings saved to app data folder");
    renderSettings(root);
  };

  document.getElementById("btn-save-connect").onclick = async () => {
    const saved = await saveForm(true);
    if (!saved.google_configured) {
      showToast("Enter both Google Client ID and Client Secret first.");
      return;
    }
    desktop.openExternal(`${desktop.apiBase}/auth/google/start`);
  };

  document.getElementById("btn-continue-local").onclick = async () => {
    await api("/api/settings", { method: "POST", body: JSON.stringify({ setup_dismissed: true }) });
    await refreshBootstrap();
    navigate("dashboard");
  };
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
              <td><strong>${esc(j.task_name)}</strong>${j.error ? `<div class="hint" style="color:var(--red-text);">${esc(j.error)}</div>` : ""}</td>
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
  btn.addEventListener("click", () => {
    document.getElementById("create-dropdown").classList.remove("open");
    navigate(btn.getAttribute("data-nav"));
  });
});

document.getElementById("create-menu-btn").addEventListener("click", (e) => {
  e.stopPropagation();
  document.getElementById("create-dropdown").classList.toggle("open");
});
document.addEventListener("click", () => document.getElementById("create-dropdown").classList.remove("open"));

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
  }).catch(() => {});
});

(async function init() {
  await refreshBootstrap();
  if (state.bootstrap?.setup_needed) {
    await navigate("settings");
  } else {
    await navigate("dashboard");
  }
})();
