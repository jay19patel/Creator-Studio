/* Creative Studio pack runtime: builds every scene of window.PACK and one paused GSAP timeline for HyperFrames.
   Deterministic: no Math.random, no wall clock; every motion is placed on the timeline at an absolute time. */
(function () {
  const P = window.PACK;
  const POST = P.format === 'post';
  const tl = gsap.timeline({ paused: true });
  const root = document.getElementById('root');
  const D = (s) => (POST ? Math.min(s, 0.25) : s);  // carousel slides: everything lands fast before the still
  const FX = P.fx || '';  // a look's extra layer (director.py LOOKS "fx"): '' changes nothing

  const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const rich = (s) => esc(s).replace(/\*([^*]+)\*/g, '<em>$1</em>');
  const plain = (s) => String(s || '').replace(/\*/g, '');
  function rng(seed) { return () => { seed |= 0; seed = (seed + 0x6D2B79F5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }
  const IN = { autoAlpha: 1, y: 0, x: 0, scale: 1, filter: 'blur(0px)', duration: D(0.55), ease: 'power3.out' };
  function pop(t, at, from) { tl.fromTo(t, Object.assign({ autoAlpha: 0, y: 34, filter: 'blur(10px)' }, from || {}), Object.assign({}, IN), at); }
  function words(s) {  // "Make it *safe*" -> word spans, starred words in <em>
    const src = String(s || ''); const re = /\*([^*]+)\*|([^\s*]+)/g; let m, html = '', end = 0;
    while ((m = re.exec(src))) {
      const gap = m.index > end && /\s/.test(src.slice(end, m.index)) ? ' ' : '';  // "*code*?" keeps the ? attached
      const parts = m[1] ? m[1].split(/\s+/).map((w) => `<span class="w"><em>${esc(w)}</em></span>`) : [`<span class="w">${esc(m[2])}</span>`];
      html += (html ? gap : '') + parts.join(' '); end = m.index + m[0].length;
    }
    return html;
  }
  function typeW(node, n, at, cps) { tl.to(node, { width: n + 'ch', duration: D(Math.min(n / (cps || 18), 1.6)), ease: `steps(${Math.max(1, n)})` }, at); }
  function typeChars(node, text, at, cps) {  // any font: reveal characters one by one
    const spans = [...String(text)].map((ch) => { const s = el('span', null); s.textContent = ch; s.style.display = 'none'; node.appendChild(s); return s; });
    spans.forEach((s, k) => tl.set(s, { display: 'inline' }, at + (POST ? 0 : k / (cps || 14))));
  }
  function blink(node, a, b) { if (POST) return; for (let t = a; t < b - 0.5; t += 1) tl.set(node, { opacity: 0 }, t + 0.5).set(node, { opacity: 1 }, t + 1); }
  function countUp(node, value, at, dur, from) {
    const m = String(value).match(/^([^\d-]*)(-?[\d.,]+)(.*)$/);
    if (!m) { node.textContent = value; return; }
    const num = parseFloat(m[2].replace(/,/g, '')); const dec = (m[2].split('.')[1] || '').length;
    const pre = el('span', null, esc(m[1])); const mid = el('span'); const post = el('span', null, esc(m[3]));
    node.textContent = ''; node.append(pre, mid, post);
    const obj = { v: from || 0 };
    mid.textContent = fmt(obj.v);
    function fmt(v) { const s = v.toFixed(dec); return m[2].includes(',') ? Number(s).toLocaleString('en-IN', { minimumFractionDigits: dec }) : s; }
    // textContent tween with snap is seek-safe (no callbacks needed)
    tl.fromTo(mid, { textContent: from || 0 }, { textContent: num, duration: D(dur), ease: 'power2.out', snap: { textContent: dec ? 0.1 : 1 } }, at);
  }

  // ---------- background ----------
  const bg = el('div', 'bg'); root.appendChild(bg);
  const blobs = [['#c9d8ff', 0.1, 0.15, 0.55], ['#e3d4ff', 0.75, 0.1, 0.5], ['#cfe9ff', 0.6, 0.75, 0.6], ['#ffe1d6', 0.05, 0.8, 0.35]];
  blobs.forEach(([c, x, y, s], k) => {
    const b = el('div', 'blob'); const size = Math.max(P.w, P.h) * s;
    Object.assign(b.style, { background: c, width: size + 'px', height: size + 'px', left: (x * P.w - size / 2) + 'px', top: (y * P.h - size / 2) + 'px' });
    bg.appendChild(b);
    if (!POST) tl.to(b, { x: (k % 2 ? -1 : 1) * P.w * 0.08, y: (k < 2 ? 1 : -1) * P.h * 0.06, duration: 9 + k * 2, ease: 'sine.inOut', repeat: Math.ceil(P.end / (9 + k * 2)), yoyo: true }, 0);
  });

  // ---------- look fx ----------
  const arcs = [], stars = [];
  if (FX === 'tempo') root.appendChild(el('div', 'halftone'));
  if (FX === 'glow') {  // drifting dust and one floating light, like a lens in a dark room
    const dust = el('div', 'dust'); root.appendChild(dust); const r = rng(1234);
    for (let k = 0; k < 70; k++) {
      const d = el('i'); const size = 2 + r() * 5;
      Object.assign(d.style, { width: size + 'px', height: size + 'px', left: (r() * P.w) + 'px', top: (r() * P.h) + 'px', opacity: (0.15 + r() * 0.45).toFixed(2) });
      if (size > 5.5) d.style.filter = 'blur(2px)';
      dust.appendChild(d);
      const dx = (r() - 0.5) * 120, dy = -(60 + r() * 160);
      if (!POST) tl.to(d, { x: dx, y: dy, duration: P.end, ease: 'none' }, 0);
    }
    const orb = el('div', 'orb'); root.appendChild(orb);
    if (!POST) tl.to(orb, { y: 46, x: -20, duration: 3.2, ease: 'sine.inOut', repeat: Math.ceil(P.end / 3.2), yoyo: true }, 0);
  }
  const STAR = (() => {  // a 14-point burst; the outline is roughened so it looks hand cut
    const pts = []; for (let k = 0; k < 28; k++) { const rr = k % 2 ? 31 : 50, an = (k / 28) * Math.PI * 2; pts.push(`${(Math.sin(an) * rr).toFixed(1)},${(-Math.cos(an) * rr).toFixed(1)}`); }
    return `<svg viewBox="-60 -60 120 120"><defs><filter id="rough" x="-20%" y="-20%" width="140%" height="140%"><feTurbulence type="fractalNoise" baseFrequency="0.09" numOctaves="2" seed="7"/><feDisplacementMap in="SourceGraphic" scale="3.2"/></filter></defs>`
      + `<polygon class="fill" points="${pts.join(' ')}"/><polygon class="edge" points="${pts.join(' ')}" filter="url(#rough)"/></svg>`;
  })();
  function arcify(node, at) {  // the kicker on an arc, letters bouncing up one by one (placed by layoutFx)
    const text = node.textContent; node.textContent = ''; node.classList.add('arc');
    [...text].forEach((ch) => { const s = el('span', 'ch'); const i = el('i'); i.textContent = ch; s.appendChild(i); node.appendChild(s); });
    tl.fromTo(node.querySelectorAll('i'), { opacity: 0, y: 40, scale: 0.2 }, { opacity: 1, y: 0, scale: 1, duration: D(0.5), ease: 'back.out(3)', stagger: POST ? 0 : Math.min(0.04, 0.9 / Math.max(1, text.length)) }, at);
    arcs.push(node);
  }
  function bounceTitle(title, at) {  // letters jump in; an emphasised word gets a white handwritten copy over it
    const chars = [];
    title.querySelectorAll('.w').forEach((w) => {
      const host = w.querySelector('em') || w; const word = host.textContent; host.textContent = '';
      [...word].forEach((ch) => { const c = el('span', 'c'); c.textContent = ch; host.appendChild(c); chars.push(c); });
      if (host !== w && /[^\d\s%.,+-]/.test(word)) { const hand = el('span', 'hand'); hand.textContent = word; host.appendChild(hand); }  // a number reads best alone
    });
    const st = POST ? 0 : Math.min(0.035, 0.8 / Math.max(1, chars.length));
    tl.fromTo(chars, { opacity: 0, y: 80, scaleY: 0.2 }, { opacity: 1, y: 0, scaleY: 1, duration: D(0.5), ease: 'back.out(2.4)', stagger: st }, at);
    const t = at + st * chars.length + (POST ? 0 : 0.15);
    title.querySelectorAll('.hand').forEach((h) => tl.fromTo(h, { xPercent: -50, yPercent: -50, rotation: -16, scale: 0, opacity: 0 },
      { xPercent: -50, yPercent: -50, rotation: -6, scale: 1, opacity: 1, duration: D(0.45), ease: 'back.out(2.6)' }, t));
  }
  function typed(head, s, i, a, b) {  // the narration typed as it is spoken, a glowing dot at its edge; 2 lines a page
    const ws = (s.say || []).filter((w) => String(w[0]).trim()); if (!ws.length) return;
    const box = el('div', 'say'); box.appendChild(el('div', 'hud', i ? `[ step ${i} ]` : '[ start ]'));
    const pages = [[]]; let n = 0;
    ws.forEach((w) => { const len = String(w[0]).length + 1; if (pages[pages.length - 1].length && n + len > 58) { pages.push([]); n = 0; } pages[pages.length - 1].push(w); n += len; });
    const lines = el('div', 'lines'); box.appendChild(lines);
    pages.forEach((pg, p) => {
      const line = el('div', 'line'); lines.appendChild(line);
      const from = p ? Math.max(a, pg[0][1] - 0.05) : a;
      tl.set(line, { display: 'block' }, from);
      if (p + 1 < pages.length) tl.set(line, { display: 'none' }, Math.max(from + 0.1, pages[p + 1][0][1] - 0.05));
      pg.forEach((w, k) => {
        const t0 = Math.min(Math.max(w[1], from), b - 0.2), t1 = Math.max(t0 + 0.05, Math.min(w[2], b - 0.1));
        const txt = (k ? ' ' : '') + String(w[0]);
        [...txt].forEach((ch, c) => { const sp = el('span'); sp.textContent = ch; sp.style.display = 'none'; line.appendChild(sp); tl.set(sp, { display: 'inline' }, POST ? from : t0 + (t1 - t0) * c / txt.length); });
      });
      line.appendChild(el('span', 'dot'));
    });
    box.appendChild(el('div', 'foot', `<i></i><span>${esc(P.handle || '')}</span>`));
    head.appendChild(box); pop(box, a + 0.15, { y: 14 });
  }
  function layoutFx() {  // needs real glyph widths, so it runs again once the fonts load
    arcs.forEach((node) => {
      const spans = [...node.children]; if (!spans.length) return;
      const ws = spans.map((s) => s.offsetWidth); const total = ws.reduce((x, y) => x + y, 0);
      const R = Math.max(280, total / 1.6), W = node.clientWidth; let s = -total / 2, low = 0;
      spans.forEach((sp, k) => {
        const phi = (s + ws[k] / 2) / R; s += ws[k];
        const y = 10 + R * (1 - Math.cos(phi)); low = Math.max(low, y);
        Object.assign(sp.style, { left: (W / 2 + R * Math.sin(phi)) + 'px', top: y + 'px', transform: `translate(-50%, 0) rotate(${(phi * 180 / Math.PI).toFixed(2)}deg)` });
      });
      node.style.height = (low + spans[0].offsetHeight + 6) + 'px';
    });
    stars.forEach(([ring, head, title]) => { ring.style.top = (head.offsetTop + title.offsetTop + title.offsetHeight / 2 - ring.offsetHeight / 2) + 'px'; });
  }

  function moodLayer(mood, seed) {
    const m = el('div', 'moodbg');
    if (mood === 'dark') m.appendChild(el('div', 'arc'));
    if (mood === 'sky') {
      const r = rng(seed + 7);
      for (let k = 0; k < 9; k++) {
        const c = el('div', 'cloud'); const w = P.w * (0.25 + r() * 0.35); const h = w * (0.35 + r() * 0.2);
        Object.assign(c.style, { width: w + 'px', height: h + 'px', left: (r() * P.w - w / 2) + 'px', top: (P.h * (0.55 + r() * 0.5) - h / 2) + 'px' });
        m.appendChild(c);
      }
    }
    return m;
  }

  // ---------- components ----------
  const C = {};
  C.terminal = (f, d, c) => {
    const card = el('div', 'card term', `<div class="bar"><i></i><i></i><i></i><span>${esc(d.path || '~')}</span></div>`);
    const body = el('div', 'tb'); card.appendChild(body); f.appendChild(card); pop(card, c.t0);
    const cur = el('span', 'cursor');
    d.lines.forEach((ln, k) => {
      const row = el('div', 'tl' + (ln.cmd ? '' : ' out')); body.appendChild(row);
      if (ln.cmd) {
        row.innerHTML = '<span class="pr">$</span> '; const tx = el('span', 'type'); tx.textContent = ln.text; row.appendChild(tx);
        typeW(tx, ln.text.length, c.cue(k));
      } else { row.textContent = ln.text; tl.fromTo(row, { opacity: 0 }, { opacity: 1, duration: D(0.3) }, c.cue(k)); }
    });
    (body.lastChild || body).appendChild(cur); blink(cur, c.t0, c.end);
  };
  C.question = (f, d, c) => {
    const card = el('div', 'card question', `<div class="label">${esc(d.label || 'QUESTION')}</div>`);
    const q = el('div', 'q', plain(d.text).split(/\s+/).map((w) => `<span>${esc(w)}</span>`).join(' '));
    const ans = el('div', 'ans', '&gt;&nbsp;'); const cur = el('span', 'cursor'); ans.appendChild(cur);
    card.append(q, ans); f.appendChild(card); pop(card, c.t0);
    tl.fromTo(q.children, { opacity: 0, y: 10 }, { opacity: 1, y: 0, duration: D(0.3), stagger: POST ? 0 : 0.12 }, c.t0 + 0.3);
    blink(cur, c.t0, c.end);
  };
  C.checklist = (f, d, c) => {
    const card = el('div', 'card list'); if (d.title) card.appendChild(el('div', 'label', esc(d.title)));
    d.items.forEach((it, k) => {
      const row = el('div', 'row ' + it.mark, `<div class="ico ${it.mark}">${it.mark === 'ok' ? '✓' : it.mark === 'bad' ? '✕' : '•'}</div><span>${rich(it.text)}</span>`);
      card.appendChild(row); pop(row, c.cue(k), { y: 18, x: -20 });
      tl.fromTo(row.firstChild, { scale: 0.4 }, { scale: 1, duration: D(0.35), ease: 'back.out(3)' }, c.cue(k) + 0.1);
    });
    f.appendChild(card); pop(card, c.t0 - 0.1);
  };
  C.status = (f, d, c) => {
    const card = el('div', 'card list status');
    const st = el('div', 'st', `<b>✳</b><span class="shimmer">${esc(d.text)}</span>`); card.appendChild(st);
    const rows = d.items.map((t, k) => {
      const row = el('div', 'row', `<div class="spin"></div><span>${esc(t)}</span>`); card.appendChild(row); pop(row, c.cue(k), { y: 14 });
      const ok = el('div', 'ico ok', '✓'); ok.style.display = 'none'; row.insertBefore(ok, row.firstChild);
      const nxt = k + 1 < d.items.length ? c.cue(k + 1) : c.cue(k) + 1.2;
      if (!POST) tl.to(row.querySelector('.spin'), { rotation: 360 * Math.max(1, Math.round((nxt - c.cue(k)) * 1.5)), duration: Math.max(0.3, nxt - c.cue(k)), ease: 'none' }, c.cue(k));
      tl.set(row.querySelector('.spin'), { display: 'none' }, POST ? c.cue(k) : nxt - 0.05).set(ok, { display: 'grid' }, POST ? c.cue(k) : nxt - 0.05);
      return row;
    });
    if (!POST) tl.fromTo(st.querySelector('.shimmer'), { backgroundPosition: '200% 0' }, { backgroundPosition: '-200% 0', duration: 1.6, repeat: Math.max(0, Math.floor((c.end - c.t0) / 1.6)), ease: 'none' }, c.t0);
    if (d.done) { const p = el('div', 'pill donepill', `● ${esc(d.done)}`); card.appendChild(p); pop(p, (rows.length ? c.cue(rows.length - 1) : c.t0) + (POST ? 0.1 : 1.3), { scale: 0.8 }); }
    f.appendChild(card); pop(card, c.t0 - 0.1);
  };
  C.compare = (f, d, c) => {
    const wrap = el('div', 'compare');
    const L = el('div', 'card col l', `<h3>${esc(d.left)}</h3>`); const R = el('div', 'card col r', `<h3>${esc(d.right)}</h3>`);
    wrap.append(L, R); f.appendChild(wrap); pop(L, c.t0); pop(R, c.t0 + 0.15);
    let k = 0;
    d.left_items.forEach((t) => { const r = el('div', 'row', `<div class="ico bad">✕</div><span class="mute">${esc(t)}</span>`); L.appendChild(r); pop(r, c.cue(k++), { y: 12 }); });
    d.right_items.forEach((t) => { const r = el('div', 'row', `<div class="ico ok">✓</div><span>${esc(t)}</span>`); R.appendChild(r); pop(r, c.cue(k++), { y: 12 }); });
  };
  C.flow = (f, d, c) => {
    const wrap = el('div', 'flow'); const NW = 240, WW = 170;
    d.nodes.forEach((n, k) => { if (k) wrap.appendChild(el('div', 'wire')); const nd = el('div', 'card node', esc(n)); wrap.appendChild(nd); pop(nd, c.cue(k), { y: 20 }); });
    f.appendChild(wrap);
    const cx = (k) => k * (NW + WW) + NW / 2; const last = d.nodes.length - 1;
    const x0 = cx(0) + NW / 2, x1 = cx(last) - NW / 2;
    const req = el('div', 'pk req'), rep = el('div', 'pk rep'); wrap.append(req, rep);
    req.style.marginTop = '-31px'; rep.style.marginTop = '5px'; req.style.left = rep.style.left = x0 + 'px';
    const X = (px) => px - x0;  // packets sit at x0 and move by transform
    const a = c.cue(d.nodes.length - 1) + 0.4, b = c.end - 0.4; const span = Math.max(1.2, Math.min(2.4, (b - a) / (d.fail ? 2 : 3)));
    const loops = POST ? 0 : Math.max(1, Math.floor((b - a) / span) - (d.fail ? 1 : 0));
    for (let k = 0; k < loops; k++) {
      const t = a + k * span;
      tl.fromTo(req, { x: 0, opacity: 1 }, { x: X(x1), duration: span * 0.42, ease: 'power1.inOut' }, t).set(req, { opacity: 0 }, t + span * 0.42);
      tl.fromTo(rep, { x: X(x1), opacity: 1 }, { x: 0, duration: span * 0.42, ease: 'power1.inOut' }, t + span * 0.5).set(rep, { opacity: 0 }, t + span * 0.92);
    }
    if (d.fail) {
      const t = POST ? c.t0 : a + loops * span; const mid = (x0 + x1) / 2;
      const x = el('div', 'x', '✕'); x.style.left = mid + 'px'; x.style.top = '50%'; wrap.appendChild(x);
      const cap = el('div', 'cap', esc(d.fail)); wrap.appendChild(cap);
      if (!POST) {
        tl.fromTo(req, { x: 0, opacity: 1 }, { x: X(x1), duration: span * 0.42, ease: 'power1.inOut' }, t).set(req, { opacity: 0 }, t + span * 0.42);
        tl.fromTo(rep, { x: X(x1), opacity: 1 }, { x: X(mid), duration: span * 0.25, ease: 'power1.in' }, t + span * 0.5).to(rep, { opacity: 0, scale: 0.3, duration: 0.15 }, t + span * 0.75);
      }
      const tx = POST ? t : t + span * 0.75;
      tl.fromTo(x, { opacity: 0, scale: 1.8 }, { opacity: 1, scale: 1, duration: D(0.3), ease: 'back.out(3)' }, tx);
      tl.fromTo(cap, { opacity: 0, y: 10 }, { opacity: 1, y: 0, duration: D(0.3) }, tx + 0.15);
    }
  };
  C.number = (f, d, c) => {
    const w = el('div', 'number' + (d.bad ? ' bad' : '')); const big = el('div', 'big'); w.append(big);
    if (d.label) w.appendChild(el('div', 'lbl', esc(d.label)));
    f.appendChild(w); big.textContent = d.value; pop(w, c.t0, { scale: 0.9 });
    countUp(big, d.value, c.t0 + 0.1, 1.4);
  };
  C.grid = (f, d, c) => {
    const total = Math.max(1, Math.min(1000, d.total)), marked = Math.max(0, Math.min(total, d.marked));
    const cols = total > 400 ? 40 : total > 100 ? 20 : 10; const size = cols === 40 ? 19 : cols === 20 ? 36 : 64;
    const w = el('div', 'grid'); const cells = el('div', 'cells'); cells.style.gridTemplateColumns = `repeat(${cols}, ${size}px)`;
    const all = []; for (let k = 0; k < total; k++) { const i = el('i'); i.style.width = i.style.height = size + 'px'; cells.appendChild(i); all.push(i); }
    const r = rng(total * 31 + marked); const idx = all.map((_, k) => k); for (let k = idx.length - 1; k > 0; k--) { const j = Math.floor(r() * (k + 1)); [idx[k], idx[j]] = [idx[j], idx[k]]; }
    const hot = idx.slice(0, marked).sort((a, b) => a - b).map((k) => all[k]);
    const stat = el('div', 'stat', `<b>0</b><span>/ ${total.toLocaleString('en-IN')} ${esc(d.label || '')}</span>`);
    w.append(cells, stat); f.appendChild(w);
    const span = Math.max(1, c.end - c.t0);
    const fill = POST ? 0.01 : Math.min(2.6, span * 0.35);
    tl.to(all, { backgroundColor: getComputedStyle(document.body).getPropertyValue('--accent').trim() || '#2f6bff', duration: 0.05, stagger: fill / total }, c.t0);
    const t1 = c.t0 + fill + (POST ? 0 : 0.3);
    if (hot.length) tl.to(hot, { backgroundColor: getComputedStyle(document.body).getPropertyValue('--red').trim() || '#e5484d', duration: 0.08, stagger: POST ? 0 : Math.min(2.4, span * 0.3) / hot.length }, t1);
    pop(stat, t1, { y: 20 }); countUp(stat.querySelector('b'), String(marked), t1 + 0.1, POST ? 0.2 : Math.min(2.2, span * 0.3));
  };
  C.table = (f, d, c) => {
    const card = el('div', 'card table'); if (d.title) card.appendChild(el('div', 'label', esc(d.title)));
    d.rows.forEach((r, k) => {
      const row = el('div', 'r', `<span class="k">${esc(r.k)}</span><span>${esc(r.v)}</span>`); card.appendChild(row); pop(row, c.cue(k), { y: 12 });
      if (r.hit) { tl.set(row, { className: 'r hit' }, c.cue(k) + (POST ? 0.05 : 0.6)); if (!POST) tl.fromTo(row, { scale: 1 }, { scale: 1.03, duration: 0.15, yoyo: true, repeat: 1 }, c.cue(k) + 0.6); }
    });
    f.appendChild(card); pop(card, c.t0 - 0.1);
  };
  const initials = (t) => (String(t || '').match(/[A-Za-z\u0900-\u097f]+/g) || []).slice(0, 2).map((w) => w[0].toUpperCase()).join('');
  C.messages = (f, d, c) => {
    const w = el('div', 'msgs');
    d.items.forEach((m, k) => {
      const card = el('div', 'card msg', `<div class="av">${esc(initials(m.sub) || initials(m.title) || '•')}</div><div><div class="t">${esc(m.title)}</div>${m.sub ? `<div class="s">${esc(m.sub)}</div>` : ''}</div>`);
      if (m.badge) card.appendChild(el('div', 'badge', esc(m.badge)));
      w.appendChild(card); pop(card, c.cue(k), { y: 40 });
      if (m.alert) {
        const t = c.cue(k) + (POST ? 0.05 : 0.5);
        tl.to(card, { borderColor: getComputedStyle(document.body).getPropertyValue('--red').trim(), duration: D(0.25) }, t);
        if (m.badge) tl.to(card.querySelector('.badge'), { opacity: 1, duration: D(0.2) }, t);
        if (!POST) tl.to(card, { x: -10, duration: 0.05, repeat: 5, yoyo: true }, t);
      }
    });
    f.appendChild(w);
  };
  C.comment = (f, d, c) => {
    const w = el('div', 'comment');
    const av = el('div', 'avatar', P.logo ? `<img src="${esc(P.logo)}" alt="">` : esc((P.brand || 'B').slice(0, 1).toUpperCase()));
    const prof = el('div', 'card prof'); prof.appendChild(av);
    prof.appendChild(el('div', 'who', `<b>${esc(P.handle)}</b><span>${esc(P.brand || '')}</span>`));
    prof.appendChild(el('div', 'pill follow', 'Follow'));
    const box = el('div', 'box'); const cur = el('span', 'cursor');
    const btn = el('div', 'pill btn', `Comment “${esc(d.text)}”`);
    w.append(prof, box, btn); f.appendChild(w);
    pop(prof, c.t0); pop(box, c.t0 + 0.3); typeChars(box, d.text, c.t0 + 0.8, 10); box.appendChild(cur); blink(cur, c.t0, c.end);
    pop(btn, c.t0 + (POST ? 0.3 : 0.8 + d.text.length / 10), { scale: 0.85 });
    if (!POST) tl.to(btn, { scale: 0.93, duration: 0.14, yoyo: true, repeat: 3 }, c.t0 + 1.6 + d.text.length / 10);
  };
  C.words = (f, d, c) => {
    const w = el('div', 'words'); const col = el('div', 'col'); const arrow = el('div', 'arrow', '→');
    const lines = d.items.map((t) => { const l = el('div', 'ln', rich(t)); col.appendChild(l); return l; });
    w.append(col, arrow); f.appendChild(w); pop(arrow, c.t0, { x: -20 });
    const LH = 84;
    lines.forEach((l, k) => {
      const t = POST ? c.t0 : c.cue(k);
      if (k) tl.to(col, { y: -k * LH, duration: D(0.45), ease: 'power3.inOut' }, t);
      tl.to(l, { opacity: 1, filter: 'blur(0px)', duration: D(0.35) }, t);
      if (k && !POST) tl.to(lines[k - 1], { opacity: 0.18, filter: 'blur(2px)', duration: 0.35 }, t);
    });
    if (POST) lines.forEach((l, k) => { if (k !== lines.length - 1) tl.set(l, { opacity: 0.18, filter: 'blur(2px)' }, c.t0 + 0.3); });
  };
  C.file = (f, d, c) => {
    const card = el('div', 'card file', `<div class="mark">✳</div><h3>${esc(d.title)}</h3>`);
    const lines = el('div', 'lines'); card.appendChild(lines);
    (d.lines.length ? d.lines : ['', '', '', '', '', '']).forEach((t, k) => {
      const r = t ? el('div', null, esc(t)) : el('div', 'bar'); if (!t) r.style.width = (55 + ((k * 37) % 40)) + '%'; lines.appendChild(r);
      tl.fromTo(r, { opacity: 0 }, { opacity: 1, duration: D(0.3) }, c.t0 + 0.4 + (POST ? 0 : k * 0.12));
    });
    f.appendChild(card); pop(card, c.t0, { y: 80 });
    if (!POST) tl.to(card, { y: -14, duration: 1.8, yoyo: true, repeat: Math.max(0, Math.floor((c.end - c.t0) / 1.8)), ease: 'sine.inOut' }, c.t0 + 0.6);
  };
  C.menu = (f, d, c) => {
    const card = el('div', 'card menu'); let sel = null;
    d.items.forEach((it, k) => {
      const row = el('div', 'it', `<b>${esc(it.title)}${it.isnew ? ' <span class="new">NEW</span>' : ''}</b>${it.sub ? `<span>${esc(it.sub)}</span>` : ''}`);
      card.appendChild(row); pop(row, c.t0 + (POST ? 0 : 0.2 + k * 0.08), { y: 10 }); if (it.sel) sel = row;
    });
    f.appendChild(card); pop(card, c.t0, { y: 30, scale: 0.96 });
    if (sel) {
      const ptr = el('div', 'ptr', '<svg viewBox="0 0 24 24" width="40" height="40"><path d="M4 2l15 9-7 1.6L9 20z" fill="#111" stroke="#fff" stroke-width="1.5"/></svg>');
      card.appendChild(ptr);
      const t = c.cue(0) + (POST ? 0 : 0.6);
      ptr.style.left = '560px'; ptr.style.top = '-30px';
      tl.fromTo(ptr, { x: 0, y: 0, opacity: 0 }, { x: -140, y: sel.offsetTop + 60, opacity: 1, duration: D(0.8), ease: 'power2.inOut' }, t);
      tl.set(sel, { className: 'it sel' }, t + (POST ? 0 : 0.85));
      if (!POST) tl.fromTo(ptr, { scale: 1 }, { scale: 0.85, duration: 0.1, yoyo: true, repeat: 1 }, t + 0.8);
    }
  };
  const HUES = [['#0f172a', '#334155'], ['#7c2d12', '#ea580c'], ['#1e3a8a', '#3b82f6'], ['#064e3b', '#10b981'], ['#4c1d95', '#a855f7'], ['#831843', '#ec4899']];
  C.screens = (f, d, c) => {
    const w = el('div', 'screens'); f.appendChild(w);
    const n = Math.max(3, d.items.length || 0); const cards = [];
    for (let k = 0; k < n; k++) {
      const s = el('div', 'scr'); const img = (d.imgs || [])[k];
      if (img) s.innerHTML = `<img src="${esc(img)}" alt="">`;
      else { const [a, b] = HUES[k % HUES.length]; s.innerHTML = `<div class="nav"><i></i><i></i><i></i></div><div class="hero" style="background:linear-gradient(135deg, ${a}, ${b})"><b>${esc(d.items[k] || '')}</b><span></span></div>`; }
      w.appendChild(s); cards.push(s);
    }
    const tag = el('div', 'tag'); w.appendChild(tag);
    const place = (focus, at, dur) => cards.forEach((s, k) => {
      const o = k - focus; tl.to(s, { x: o * 300, z: -Math.abs(o) * 260, rotateY: -o * 22, scale: o === 0 ? 1.12 : 0.92, zIndex: 20 - Math.abs(o), duration: D(dur), ease: 'power3.inOut' }, at);
    });
    cards.forEach((s, k) => tl.fromTo(s, { autoAlpha: 0, y: 120 }, { autoAlpha: 1, y: 0, duration: D(0.6), ease: 'power3.out' }, c.t0 + (POST ? 0 : k * 0.08)));
    place(Math.floor((n - 1) / 2), c.t0, 0.01);
    const labels = d.items.length ? d.items : [''];
    labels.forEach((t, k) => {
      const at = POST ? c.t0 + 0.1 : c.cue(k);
      if (!POST) place(Math.min(k, n - 1), at, 0.7);
      tl.set(tag, { textContent: t || ' ', autoAlpha: t ? 1 : 0 }, at + (POST ? 0 : 0.3));
      if (!POST && t) tl.fromTo(tag, { scale: 0.9 }, { scale: 1, duration: 0.3, ease: 'back.out(2)' }, at + 0.3);
    });
    if (POST) place(Math.floor((n - 1) / 2), c.t0 + 0.05, 0.01);
  };
  C.device = (f, d, c) => {
    const w = el('div', 'device'); const lid = el('div', 'lid'); const sc = el('div', 'scrn'); lid.appendChild(sc);
    if (d.img) sc.innerHTML = `<img src="${esc(d.img)}" alt="">`;
    else {
      const app = el('div', 'app', `<div class="side">${'<i></i>'.repeat(7)}</div>`); const main = el('div', 'main', `<h4>${esc(d.title)}</h4>`);
      d.rows.forEach((r, k) => { const rw = el('div', 'rw', `<i></i>${esc(r)}`); main.appendChild(rw); pop(rw, c.cue(k), { y: 14 }); });
      app.appendChild(main); sc.appendChild(app);
    }
    w.append(lid, el('div', 'base')); f.appendChild(w);
    tl.fromTo(w, { autoAlpha: 0, y: 90, scale: 0.92, rotateX: 12, transformPerspective: 1600 }, { autoAlpha: 1, y: 0, scale: 1, rotateX: 0, duration: D(0.9), ease: 'power3.out' }, c.t0);
    if (!POST) tl.to(w, { y: -12, duration: 2.2, yoyo: true, repeat: Math.max(0, Math.floor((c.end - c.t0) / 2.2)), ease: 'sine.inOut' }, c.t0 + 0.9);
    d.pills.forEach((p, k) => {
      const pill = el('div', 'side-pill', esc(p)); pill.style.left = k % 2 ? 'auto' : '-40px'; pill.style.right = k % 2 ? '-40px' : 'auto'; pill.style.top = (120 + k * 70) + 'px';
      w.appendChild(pill); pop(pill, c.t0 + 0.6 + (POST ? 0 : k * 0.5), { x: k % 2 ? 40 : -40 });
    });
  };
  C.brand = (f, d, c) => {
    const w = el('div', 'brand'); const logo = el('div', 'logo', P.logo ? `<img src="${esc(P.logo)}" alt="">` : '✳');
    const h = el('h2', null, esc(d.name || P.brand)); const tag = String(d.tagline || '').trim().split(/\s+/); const lastW = tag.pop() || '';
    const p = el('p', null, `${esc(tag.join(' '))} <em>${esc(lastW)}</em>`);
    w.append(logo, h, p); f.appendChild(w);
    tl.fromTo(logo, { autoAlpha: 0, scale: 0.3, rotation: -90 }, { autoAlpha: 1, scale: 1, rotation: 0, duration: D(0.8), ease: 'back.out(1.6)' }, c.t0);
    pop(h, c.t0 + 0.35); pop(p, c.t0 + 0.7, { y: 10 });
    tl.fromTo(p.querySelector('em'), { clipPath: 'inset(0 100% 0 0)' }, { clipPath: 'inset(0 0% 0 0)', duration: D(0.9), ease: 'power2.inOut' }, c.t0 + 1.1);
    if (!POST) tl.to(logo, { rotation: 90, duration: Math.max(1, c.end - c.t0 - 1), ease: 'none' }, c.t0 + 0.8);
  };

  // ---------- neon looks (fx marker and iso) ----------
  const NEON = FX === 'marker' || FX === 'iso';
  const ICONS = [  // the picture that goes with a line: the first match in its words
    [/(code|python|script|function|\bapi\b|terminal|command|program|docker|github|deploy)/, '<path d="M8 6l-6 6 6 6M16 6l6 6-6 6M14 4l-4 16"/>'],
    [/(₹|paisa|paise|rupee|rupay|money|cost|price|kharch|kamai|salary|budget)/, '<path d="M7 4h11M7 9h11M7 4h4a4.5 4.5 0 0 1 0 9H7l8 8"/>'],
    [/(profit|loss|trad|market|stock|chart|growth|views|backtest|percent|invest)/, '<path d="M3 20h18M4 15l5-5 4 3 7-8M15 5h5v5"/>'],
    [/(secur|password|safe|lock|privacy|secret|key\b|hack)/, '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4M12 15v2"/>'],
    [/(galat|error|bug|problem|mistake|warning|khatra|risk|fraud|fail|danger)/, '<path d="M12 3L2 20h20zM12 10v4M12 17v.5"/>'],
    [/(photo|camera|image|picture|tasveer|scan)/, '<path d="M3 8h4l2-3h6l2 3h4v11H3z"/><circle cx="12" cy="13" r="3.6"/>'],
    [/(fasal|kisan|patt[aeo]|crop|plant|leaf|khet|nature|health|beemar)/, '<path d="M5 20c0-10 5-15 15-15 0 10-5 14-12 14M5 20c2-5 5-8 9-10"/>'],
    [/(database|\bdata\b|\bsql\b|table|record|storage|backup)/, '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>'],
    [/(cloud|server|aws|azure|host)/, '<path d="M7 19a5 5 0 0 1-.5-10A6 6 0 0 1 18 10a4.5 4.5 0 0 1 0 9z"/>'],
    [/(internet|website|\bweb\b|online|network|browser|duniya|world)/, '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18"/>'],
    [/(comment|message|\bchat|poocho|batao|hindi|bhasha|language|whatsapp|question|sawaal)/, '<path d="M4 4h16v12H10l-5 5v-5H4z"/>'],
    [/(setting|setup|install|config|tool|machine|system)/, '<circle cx="12" cy="12" r="3.5"/><path d="M12 2v4M12 18v4M2 12h4M18 12h4M5 5l3 3M16 16l3 3M19 5l-3 3M8 16l-3 3"/>'],
    [/(second|minute|\btime\b|jaldi|roz|daily|ghant|calendar)/, '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l4 2"/>'],
    [/(expert|\buser|\blog\b|customer|team|dost|viewer|student)/, '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-5 4-7 8-7s8 2 8 7"/>'],
    [/(file|document|report|news|article|notes?\b|list\b|seekh|learn|book)/, '<path d="M6 2h9l4 4v16H6zM9 10h7M9 14h7M9 18h4"/>'],
    [/(phone|mobile|\bapp\b)/, '<rect x="7" y="2" width="10" height="20" rx="2.5"/><path d="M11 18.5h2"/>'],
    [/(sahi|done|jawab|answer|result|ready|correct)/, '<path d="M4 13l5 5L20 6"/>'],
  ];
  const SPARK = '<path d="M12 2l2.6 7.4L22 12l-7.4 2.6L12 22l-2.6-7.4L2 12l7.4-2.6z"/>';
  const iconFor = (text) => (ICONS.find(([re]) => re.test(String(text).toLowerCase())) || [0, SPARK])[1];
  const said = (s) => (s.say || []).map((w) => w[0]).join(' ') || plain(s.title);
  const whole = (text, s) => (said(s).includes(plain(text)) ? said(s) : plain(text));  // a graphic's text may be the line cut short
  const hotWords = (s) => (s.stack || []).flatMap((p) => p.lines.filter((l) => l.style === 'caps' || l.style === 'serif').map((l) => l.text));

  // The rooms of the marker look, painted once per scene on a canvas (a filter per frame would be slow).
  const ROOMS = [['weave', [27, 36, 38]], ['paper', [240, 239, 236]], ['topo', [11, 24, 43]], ['concrete', [30, 31, 34]], ['grid', [36, 72, 164]], ['leather', [62, 34, 26]], ['moss', [30, 66, 50]]];
  function room(kind, base, seed) {
    const w = P.w / 2, h = P.h / 2, cv = el('canvas', 'room'); cv.width = w; cv.height = h;
    const g = cv.getContext('2d'), im = g.createImageData(w, h), r = rng(seed * 97 + 13);
    const N = 64, lat = Float32Array.from({ length: N * N }, () => r());
    const noise = (x, y) => {
      const xi = Math.floor(x), yi = Math.floor(y), u = x - xi, v = y - yi, su = u * u * (3 - 2 * u), sv = v * v * (3 - 2 * v);
      const at = (i, j) => lat[((j % N) + N) % N * N + ((i % N) + N) % N];
      return (at(xi, yi) * (1 - su) + at(xi + 1, yi) * su) * (1 - sv) + (at(xi, yi + 1) * (1 - su) + at(xi + 1, yi + 1) * su) * sv;
    };
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      const grain = r() - 0.5; let d = grain * 14 + (noise(x / 90, y / 90) - 0.5) * 22;
      if (kind === 'weave') { const cx = Math.floor(x / 14), cy = Math.floor(y / 14); d += ((cx + cy) % 2 ? x % 7 : y % 7) < 2 ? -13 : 7; }
      if (kind === 'leather') d += Math.abs(noise(x / 7, y / 7) - 0.5) < 0.06 ? -20 : 5;
      if (kind === 'moss') d += (noise(x / 60, y / 3) - 0.5) * 34;
      if (kind === 'grid') d += x % 60 < 1 || y % 60 < 1 ? 34 : 0;
      if (kind === 'topo') { const f = (noise(x / 95, y / 95) * 9) % 1; d += f < 0.055 ? 46 : 0; }
      if (kind === 'paper') d = grain * 9 + (noise(x / 6, y / 6) > 0.86 ? -7 : 0);
      const o = (y * w + x) * 4; im.data[o] = base[0] + d; im.data[o + 1] = base[1] + d; im.data[o + 2] = base[2] + d; im.data[o + 3] = 255;
    }
    g.putImageData(im, 0, 0);
    if (kind === 'concrete') for (let k = 0; k < 9; k++) {
      g.strokeStyle = `rgba(255,255,255,${(0.05 + r() * 0.1).toFixed(2)})`; g.lineWidth = 0.7;
      const x = r() * w, y = r() * h; g.beginPath(); g.moveTo(x, y); g.lineTo(x + 80 + r() * 160, y - r() * 60); g.stroke();
    }
    return cv;
  }
  const FIRST_ROOM = [...String(P.topic || '')].reduce((n, ch) => n + ch.charCodeAt(0), 0);  // videos start in different rooms

  const stacks = [];
  function neonStack(s, a, b) {  // the spoken words as a stack: small line, neon key word, closing line
    const box = el('div', 'stack');
    (s.stack || []).forEach((p, k, all) => {
      const ph = el('div', 'ph'); box.appendChild(ph);
      const from = k ? p.start : a, to = k + 1 < all.length ? all[k + 1].start : b;
      tl.set(ph, { autoAlpha: 1 }, from); if (k + 1 < all.length) tl.set(ph, { autoAlpha: 0 }, to);
      p.lines.forEach((l) => {
        const row = el('div', `ln2 ${l.style}`, String(l.text).split(/\s+/).map((w) => `<span>${esc(w)}</span>`).join(' ')); ph.appendChild(row); stacks.push(row);
        const at = Math.max(from, Math.min(l.at - 0.06, to - 0.2));
        tl.fromTo(row.children, { opacity: 0, x: -14, filter: 'blur(12px)' }, { opacity: 1, x: 0, filter: 'blur(0px)', duration: 0.28, stagger: 0.07, ease: 'power2.out' }, at);
      });
    });
    return box;
  }
  function turning(icon, at, b, big) {  // a thick glossy icon tile turning on itself, then caught by four neon corners
    const box = el('div', 'prop' + (big ? ' big' : '')), tile = el('div', 'tile');
    for (let k = 0; k < 9; k++) { const p = el('div', 'slab', k === 8 || !k ? `<svg viewBox="0 0 24 24">${icon}</svg>` : ''); p.style.transform = `translateZ(${(k - 4) * 5}px)${k ? '' : ' rotateY(180deg)'}`; tile.appendChild(p); }
    box.appendChild(tile);
    ['tl', 'tr', 'bl', 'br'].forEach((c) => { const m = el('i', c); box.appendChild(m); const x = c[1] === 'l' ? -90 : 90, y = c[0] === 't' ? -70 : 70; tl.fromTo(m, { x, y, opacity: 0 }, { x: 0, y: 0, opacity: 1, duration: 0.45, ease: 'back.out(1.6)' }, at + 0.55); });
    tl.fromTo(tile, { scale: 0.2, opacity: 0 }, { scale: 1, opacity: 1, duration: 0.5, ease: 'back.out(1.8)' }, at);
    tl.fromTo(tile, { rotationY: -70 }, { rotationY: -70 + Math.max(90, (b - at) * 80), duration: Math.max(0.1, b - at), ease: 'none' }, at);
    return box;
  }
  const marked = (text, hot) => {  // the sentence with its key words ready for the marker pen
    const keys = hot.flatMap((t) => t.toLowerCase().split(/\s+/)).map((t) => t.replace(/[^\p{L}\p{M}\p{N}]/gu, '')).filter((t) => t.length > 2);
    return plain(text).split(/\s+/).map((w) => (keys.includes(w.toLowerCase().replace(/[^\p{L}\p{M}\p{N}]/gu, '')) ? `<mark><i></i><b>${esc(w)}</b></mark>` : esc(w))).join(' ');
  };
  function notes(f, rows, c, label) {  // a page of notes: the marker swipes over the key words while the page creeps closer
    const card = el('div', 'card notes', label ? `<div class="label">${esc(label)}</div>` : '');
    rows.forEach((html, k) => { const p = el('p', null, html); card.appendChild(p); if (rows.length > 1) pop(p, c.cue(k), { y: 14 }); });
    f.appendChild(card); pop(card, c.t0 - 0.3, { y: 60, scale: 0.94 });
    rows.forEach((_, k) => card.querySelectorAll('p')[k].querySelectorAll('mark i').forEach((m, j) => tl.fromTo(m, { scaleX: 0 }, { scaleX: 1, duration: 0.35, ease: 'power2.inOut' }, (rows.length > 1 ? c.cue(k) : c.t0) + 0.35 + j * 0.45)));
  }
  const MARKER = {
    question: (f, d, c, s) => notes(f, [marked(whole(d.text, s), hotWords(s))], c, d.label || P.topic),
    words: (f, d, c, s) => (d.items.length < 2 ? MARKER.question(f, { text: d.items[0] }, c, s) : notes(f, d.items.map((t) => marked(t, hotWords(s).concat(t.split(/\s+/).sort((x, y) => y.length - x.length)[0]))), c, P.topic)),
  };

  // Isometric drawings for the tutorial look: [x, y, z] in a flat world, seen from above at 30 degrees.
  const COL = { orange: '#ff9a2e', blue: '#2f9bff', green: '#35e0a1', yellow: '#ffd23f', pink: '#ff4d8d' };
  const pt = (x, y, z) => `${((x - y) * 0.866).toFixed(1)},${((x + y) * 0.5 - z).toFixed(1)}`;
  function cube(x, y, z, w, h, col, k) {  // a square box, base w, height h, lower corner of its middle at z; k = how bright
    const a = w / 2, mix = (p) => `color-mix(in srgb, ${col} ${Math.round(p * k)}%, #050a18)`, st = `stroke:${col};stroke-width:2.5;stroke-linejoin:round`;
    return `<polygon points="${pt(x - a, y + a, z)} ${pt(x + a, y + a, z)} ${pt(x + a, y + a, z + h)} ${pt(x - a, y + a, z + h)}" style="fill:${mix(48)};${st}"/>`
      + `<polygon points="${pt(x + a, y - a, z)} ${pt(x + a, y + a, z)} ${pt(x + a, y + a, z + h)} ${pt(x + a, y - a, z + h)}" style="fill:${mix(32)};${st}"/>`
      + `<polygon points="${pt(x - a, y - a, z + h)} ${pt(x + a, y - a, z + h)} ${pt(x + a, y + a, z + h)} ${pt(x - a, y + a, z + h)}" style="fill:${mix(85)};${st}"/>`;
  }
  function platform(col, icon) {  // three glowing steps with the line's icon standing on a block
    const node = el('div', 'plat'); node.style.setProperty('--c', col);
    const top = `<g transform="matrix(.866 .5 -.866 .5 0 -128) scale(4.2) translate(-12 -12)" style="fill:none;stroke:#fff;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round">${icon}</g>`;
    node.innerHTML = `<svg class="ring" viewBox="-230 -130 460 260"><ellipse rx="215" ry="118"/></svg><svg class="burst" viewBox="-230 -130 460 260"><ellipse rx="215" ry="118"/></svg>`
      + `<svg class="solid" viewBox="-230 -230 460 400">${cube(0, 0, 0, 230, 22, col, 0.55)}${cube(0, 0, 22, 176, 20, col, 0.7)}${cube(0, 0, 42, 126, 86, col, 1.1)}${top}</svg>`;
    return node;
  }
  function land(node, at) {  // drops in from above and sends out one ring
    tl.fromTo(node.querySelector('.solid'), { y: -260, opacity: 0, filter: 'blur(8px)' }, { y: 0, opacity: 1, filter: 'blur(0px)', duration: 0.4, ease: 'power3.in' }, at);
    tl.fromTo(node.querySelector('.ring'), { opacity: 0 }, { opacity: 0.8, duration: 0.2 }, at);
    tl.fromTo(node.querySelector('.burst'), { scale: 0.6, opacity: 0 }, { scale: 0.7, opacity: 1, duration: 0.05 }, at + 0.38).to(node.querySelector('.burst'), { scale: 1.5, opacity: 0, duration: 0.6, ease: 'power2.out' }, at + 0.43);
  }
  const tag = (text, col) => { const t = el('div', 'tag3', esc(text)); t.style.setProperty('--c', col); return t; };
  function board(f, labels, c, cols, fail) {  // 1 to 4 platforms in a zigzag; small cubes travel from one to the next
    const n = labels.length, W = 1000, gap = 250, wrap = el('div', 'board'); wrap.style.cssText = `width:${W}px;height:${430 + (n - 1) * gap}px`; f.appendChild(wrap);
    const X = (k) => (n === 1 ? 500 : k % 2 ? 735 : 265), Y = (k) => 220 + k * gap;
    const wires = labels.slice(1).map((_, k) => `<line x1="${X(k)}" y1="${Y(k)}" x2="${X(k + 1)}" y2="${Y(k + 1)}"/>`).join('');
    wrap.innerHTML = `<svg class="wires" viewBox="0 0 ${W} ${430 + (n - 1) * gap}">${wires}</svg>`;
    labels.forEach((text, k) => {
      const col = cols[k % cols.length], node = platform(col, iconFor(text)); Object.assign(node.style, { left: X(k) + 'px', top: Y(k) + 'px' }); wrap.appendChild(node);
      const t = tag(text, col); node.appendChild(t); const at = k ? c.cue(k) : c.t0 - 0.3;
      land(node, at); tl.fromTo(t, { opacity: 0, scale: 0.6 }, { opacity: 1, scale: 1, duration: 0.3, ease: 'back.out(2)' }, at + 0.42);
      if (!k) return;
      const from = at + 0.8, loops = Math.min(8, Math.floor((c.end - from - 0.2) / 0.55));
      for (let j = 0; j < loops; j++) {
        const pk = el('div', 'cubelet', `<svg viewBox="-30 -40 60 60">${cube(0, 0, 0, 26, 24, fail && k === n - 1 ? COL.pink : COL.green, 1)}</svg>`); Object.assign(pk.style, { left: X(k - 1) + 'px', top: Y(k - 1) + 'px' }); wrap.appendChild(pk);
        tl.fromTo(pk, { x: 0, y: 0, opacity: 0 }, { x: (X(k) - X(k - 1)) * 0.5, y: gap * 0.5, opacity: 1, duration: 0.45, ease: 'none' }, from + j * 0.55).to(pk, { x: X(k) - X(k - 1), y: gap, opacity: 0, duration: 0.45, ease: 'none' }, from + j * 0.55 + 0.45);
      }
    });
    if (fail) { const x = tag(fail, COL.pink); x.classList.add('fail'); wrap.appendChild(x); pop(x, c.cue(n - 1) + 0.9, { scale: 0.7 }); }
  }
  function tower(f, items, c, bad) {  // one block per point, stacked as each is said, with its label beside it
    const H = 118, n = items.length, wrap = el('div', 'tower'); wrap.style.cssText = `width:980px;height:${n * H + 250}px`; f.appendChild(wrap);
    const pal = [COL.blue, COL.green, COL.yellow, COL.orange, COL.pink, COL.blue];
    items.forEach((text, k) => {
      const col = bad[k] ? COL.pink : pal[k % 5], y = (n - 1 - k) * H, b = el('div', 'block', `<svg viewBox="-190 -240 380 360">${cube(0, 0, 0, 190, 104, col, 1)}<g transform="matrix(.866 .5 -.866 .5 0 -104) scale(4) translate(-12 -12)" style="fill:none;stroke:#fff;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round">${iconFor(text)}</g></svg>`);
      b.style.cssText = `top:${y}px;z-index:${k + 1};--c:${col}`; wrap.appendChild(b);
      const lab = el('div', 'blab', `<i>${bad[k] ? '✕' : '✓'}</i><span>${esc(text)}</span>`); lab.style.cssText = `top:${y + 186}px;--c:${col}`; wrap.appendChild(lab);
      const at = k ? c.cue(k) : c.t0 - 0.3;
      tl.fromTo(b, { y: -300, opacity: 0, filter: 'blur(8px)' }, { y: 0, opacity: 1, filter: 'blur(0px)', duration: 0.4, ease: 'bounce.out' }, at);
      tl.fromTo(lab, { x: 60, opacity: 0 }, { x: 0, opacity: 1, duration: 0.35, ease: 'power3.out' }, at + 0.25);
    });
  }
  function under(draw, icon, col) {  // a panel on top, one platform under it
    return (f, d, c) => { const box = el('div', 'panel'); f.appendChild(box); draw(box, d, c); const p = platform(col, icon); box.appendChild(p); land(p, c.t0); };
  }
  const list = (items, bad) => (f, c) => (items.length > 1 ? tower(f, items.slice(0, 5), c, bad || []) : board(f, items, c, [COL.blue]));
  const ISO = {
    checklist: (f, d, c) => list(d.items.map((i) => i.text), d.items.map((i) => i.mark === 'bad'))(f, c),
    status: (f, d, c) => list(d.items.length ? d.items : [d.text])(f, c),
    words: (f, d, c) => list(d.items.map(plain))(f, c),
    menu: (f, d, c) => list(d.items.map((i) => i.title))(f, c),
    messages: (f, d, c) => list(d.items.map((i) => i.title), d.items.map((i) => i.alert))(f, c),
    flow: (f, d, c) => board(f, d.nodes, c, [COL.orange, COL.blue, COL.green, COL.yellow], d.fail),
    compare: (f, d, c) => { const box = el('div', 'panel'); f.appendChild(box); board(box, [d.left, d.right], { ...c, cue: () => c.t0 + 0.4 }, [COL.orange, COL.blue]); if (d.left_items.length || d.right_items.length) C.compare(box, { ...d, left: '', right: '' }, c); },
    question: (f, d, c, s) => under((b) => { const card = el('div', 'card ask', `<div class="label">${esc(d.label || P.topic)}</div><p>${esc(whole(d.text, s))}</p>`); b.appendChild(card); pop(card, c.t0 - 0.2, { y: 40 }); }, iconFor(said(s)), COL.blue)(f, d, c),
    comment: (f, d, c) => {
      const w = el('div', 'saveit', `<svg viewBox="0 0 100 130"><path d="M6 6h88v116L50 90 6 122z"/></svg><h3>Comment <em>“${esc(d.text)}”</em></h3><p>${esc(P.handle ? `+ Follow ${P.handle}` : '+ Follow')}</p>`); f.appendChild(w);
      tl.fromTo(w.children[0], { y: 260, scale: 0.2, opacity: 0 }, { y: 0, scale: 1, opacity: 1, duration: 0.6, ease: 'back.out(1.7)' }, c.t0 - 0.3);
      tl.to(w.children[0], { scale: 1.07, duration: 0.5, yoyo: true, repeat: Math.max(1, Math.floor((c.end - c.t0) / 0.5) - 1), ease: 'sine.inOut' }, c.t0 + 0.4);
      pop(w.children[1], c.t0 + 0.2); pop(w.children[2], c.t0 + 0.6);
    },
  };
  function streaks(sc, a, b, seed) {  // navy night with slow diagonal light and dust
    const r = rng(seed + 41), box = el('div', 'night'); sc.appendChild(box);
    let lines = ''; for (let k = 0; k < 16; k++) { const x = r() * 1300 - 200, y = r() * 1000 - 100, l = 120 + r() * 380; lines += `<line x1="${x}" y1="${y}" x2="${x + l}" y2="${y + l * 0.55}" stroke="${r() > 0.5 ? COL.orange : COL.blue}" opacity="${(0.12 + r() * 0.25).toFixed(2)}"/>`; }
    for (let k = 0; k < 40; k++) lines += `<circle cx="${r() * 1080}" cy="${r() * 1920}" r="${1 + r() * 2}" fill="#9cc8ff" opacity="${(0.15 + r() * 0.4).toFixed(2)}"/>`;
    box.innerHTML = `<svg viewBox="0 0 1080 1920">${lines}</svg>`;
    tl.fromTo(box.firstChild, { x: -50, y: -28 }, { x: 40, y: 22, duration: b - a, ease: 'none' }, a);
  }
  function neonScene(sc, head, s, i, a, b, last) {  // background, header and picture of one scene; returns [stage, fit]
    const iso = FX === 'iso' || !!s.step, text = said(s), split = s.layout === 'split';
    sc.classList.add(iso ? 'iso' : 'mk');
    const layer = el('div', 'backdrop'); sc.prepend(layer);
    if (iso) streaks(layer, a, b, i);
    else {
      const [kind, base] = ROOMS[(FIRST_ROOM + i) % ROOMS.length]; layer.appendChild(room(kind, base, i + 1)); if (kind === 'paper') sc.classList.add('day');
      const g = hotWords(s)[0]; if (g && !split) { const gh = el('div', 'ghost', esc(g.toLowerCase())); layer.appendChild(gh); tl.fromTo(gh, { x: 40 }, { x: -60, duration: b - a, ease: 'none' }, a); }
    }
    const v = s.visual || { type: 'question', text, label: P.topic };
    if (iso) {
      const key = (hotWords(s)[0] || '').toUpperCase(), end = last && v.type === 'comment';
      const pill = el('div', 'pill3', esc(end ? 'SAVE + FOLLOW' : s.step ? `STEP ${s.step}${key ? ` · ${key}` : ''}` : P.topic));
      pill.style.setProperty('--c', end ? COL.yellow : [COL.blue, COL.orange, COL.yellow, COL.green][(s.step || i) % 4]);
      head.appendChild(pill); pop(pill, a + 0.05, { y: -20 });
    }
    head.appendChild(neonStack(s, a, b));
    const stage = el('div', 'stage'), fit = el('div', 'fit'); stage.appendChild(fit); sc.appendChild(stage);
    const cues = s.cues || [], t0 = a + 0.45;
    const c = { t0, end: b, cue: (k) => (k < cues.length ? cues[k] : (cues.length ? cues[cues.length - 1] + (k - cues.length + 1) * 0.5 : t0 + k * 0.5)) };
    if (!iso && split && v.type === 'flow') { v.type = 'question'; v.text = text; }  // three boxes in a row are too small there
    const own = (iso ? ISO : MARKER)[v.type];
    if (own) own(fit, v, c, s);
    else if (iso && C[v.type]) under(C[v.type], iconFor(text), COL.blue)(fit, v, c);
    else C[v.type](fit, v, c);
    if (!iso && !split && v.type !== 'comment') sc.appendChild(turning(iconFor(text), a + 0.35, b, v.type === 'question'));
    tl.fromTo(stage, { scale: 1 }, { scale: 1.05, duration: b - a, ease: 'none' }, a);  // the camera never stands still
    return [stage, fit];
  }

  // ---------- scenes ----------
  if (POST) {
    const bar = el('div', 'topbar', `<span>${esc(P.topbar || '')}</span><span>${esc(P.handle)}</span>`); root.appendChild(bar);
  } else root.appendChild(el('div', 'handle', esc(P.handle)));
  const dots = POST ? el('div', 'dots') : null; if (dots) { P.scenes.forEach(() => dots.appendChild(el('i'))); root.appendChild(dots); }
  const fits = [];
  P.scenes.forEach((s, i) => {
    const sc = el('section', `scene ${s.visual ? '' : 'novis'} ${plain(s.title).trim() || !s.visual ? '' : 'notitle'} kind-${s.kind || 'beat'} mood-${s.mood || 'base'} ${s.layout === 'split' ? 'split' : ''}`);
    if (s.mood === 'dark' || s.mood === 'sky') sc.appendChild(moodLayer(s.mood, i));
    const head = el('div', 'head');
    if (s.kicker) head.appendChild(el('div', 'kicker', esc(s.kicker)));
    const title = el('h1', 'title', words(s.title)); head.appendChild(title);
    if (s.body) head.appendChild(el('p', 'body', rich(s.body)));
    sc.appendChild(head);
    if (s.kind === 'cover' && POST) sc.appendChild(el('div', 'swipe', 'Swipe →'));
    root.appendChild(sc);
    const a = s.start, b = s.end, last = i === P.scenes.length - 1;
    if (POST) { tl.set(sc, { autoAlpha: 1 }, a); if (!last) tl.set(sc, { autoAlpha: 0 }, b); }
    else {
      const M = {  // how scenes change; the Director varies it per video (director.py LOOKS)
        blur: [{ filter: 'blur(14px)', scale: 1.02 }, { filter: 'blur(14px)', scale: 0.98 }],
        rise: [{ y: 140 }, { y: -140 }],
        slide: [{ x: 260 }, { x: -260 }],
        zoom: [{ scale: 0.8 }, { scale: 1.2 }],
        punch: [{ filter: 'blur(22px)', scale: 1.12 }, { filter: 'blur(26px)', scale: 1.55 }],
      }[P.motion || 'blur'];
      const rest = { x: 0, y: 0, scale: 1, filter: 'blur(0px)' };
      tl.fromTo(sc, { ...rest, autoAlpha: 0, ...M[0] }, { ...rest, autoAlpha: 1, duration: 0.45, ease: 'power2.out' }, a);
      if (!last) tl.to(sc, { autoAlpha: 0, ...M[1], duration: 0.3, ease: 'power2.in' }, b - 0.3);
    }
    if (NEON) { head.textContent = ''; fits.push(neonScene(sc, head, s, i, a, b, last)); return; }
    if (dots) { tl.set(dots.children[i], { className: 'on' }, a); if (!last) tl.set(dots.children[i], { className: '' }, b); }
    const kick = head.querySelector('.kicker');
    if (kick && FX === 'tempo') arcify(kick, a + 0.05); else if (kick) pop(kick, a + 0.05, { y: 12 });
    const shown = plain(s.title).trim() && !(s.layout === 'split' && s.visual);  // .split:not(.novis) hides the head
    if (FX === 'tempo' && shown) {
      const ring = el('div', 'star', STAR); sc.appendChild(ring); stars.push([ring, head, title]);
      tl.fromTo(ring, { scale: 0, rotation: -40 }, { scale: 1, rotation: 0, duration: D(0.6), ease: 'back.out(1.8)' }, a + 0.05);
      if (!POST) tl.fromTo(ring.firstChild, { rotation: 0 }, { rotation: 20 + 10 * (b - a), duration: b - a, ease: 'none' }, a);
    }
    if (FX === 'tempo') bounceTitle(title, a + 0.12);
    else tl.fromTo(title.querySelectorAll('.w'), { opacity: 0, y: 22, filter: 'blur(12px)' },
      { opacity: 1, y: 0, filter: 'blur(0px)', duration: D(0.5), stagger: POST ? 0 : Math.min(0.09, 0.9 / Math.max(1, title.querySelectorAll('.w').length)), ease: 'power3.out' }, a + 0.12);
    if (FX === 'glow' && s.layout !== 'split') typed(head, s, i, a, b);
    const body = head.querySelector('.body'); if (body) pop(body, a + 0.3, { y: 12 });
    if (s.visual && C[s.visual.type]) {
      const stage = el('div', 'stage'); const fit = el('div', 'fit'); stage.appendChild(fit); sc.appendChild(stage);
      const cues = s.cues || []; const t0 = a + (POST ? 0.15 : 0.5);
      const ctx = { t0, end: b, cue: (k) => (k < cues.length ? cues[k] : (cues.length ? cues[cues.length - 1] + (k - cues.length + 1) * 0.5 : t0 + k * 0.5)) };
      C[s.visual.type](fit, s.visual, ctx); fits.push([stage, fit]);
    }
  });
  if (FX === 'tempo' && !POST) {  // every cut: one white frame, one accent frame
    const fl = el('div', 'flash'); root.appendChild(fl);
    const acc = getComputedStyle(document.body).getPropertyValue('--accent').trim() || '#ff2b3a';
    P.scenes.slice(1).forEach((s) => tl.set(fl, { opacity: 0.9, backgroundColor: '#ffffff' }, s.start)
      .set(fl, { opacity: 0.55, backgroundColor: acc }, s.start + 1 / 30).set(fl, { opacity: 0 }, s.start + 2 / 30));
  }
  if (!POST) tl.set({}, {}, P.end);
  else tl.set({}, {}, P.end);

  function refit() {  // scale each visual to its stage (cards are designed ~900 px wide)
    layoutFx();
    stacks.forEach((row) => { row.style.fontSize = ''; const w = row.scrollWidth, max = 960; if (w > max) row.style.fontSize = (parseFloat(getComputedStyle(row).fontSize) * max / w) + 'px'; });
    fits.forEach(([stage, fit]) => {
      const s = Math.min(stage.closest('.split') ? 1.7 : 1.3, stage.clientWidth / Math.max(1, fit.scrollWidth), stage.clientHeight / Math.max(1, fit.scrollHeight));
      fit.style.transform = `translate(-50%, -50%) scale(${s.toFixed(4)})`;
    });
  }
  refit();
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(refit);
  window.__timelines = window.__timelines || {};
  window.__timelines['root'] = tl;
})();
