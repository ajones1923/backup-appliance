'use strict';
// ------------------------------------------------------------------ helpers
const $ = (id) => document.getElementById(id);
const TIER_ORDER = ['platinum', 'gold', 'silver'];
const tc = (n) => `var(--t-${n})`;
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
function fmtBytes(b, d = 1) {
  if (b == null || isNaN(b)) return '–';
  const a = Math.abs(b), u = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  let i = 0, v = a;
  while (v >= 1000 && i < u.length - 1) { v /= 1000; i++; }
  return (b < 0 ? '−' : '') + (i === 0 ? v.toFixed(0) : v.toFixed(v >= 100 ? 0 : d)) + ' ' + u[i];
}
function fmtRate(mbps) {
  if (mbps == null) return '–';
  if (mbps >= 1000) return (mbps / 1000).toFixed(2) + ' GB/s';
  if (mbps >= 100) return mbps.toFixed(0) + ' MB/s';
  if (mbps >= 1) return mbps.toFixed(1) + ' MB/s';
  if (mbps > 0) return (mbps * 1000).toFixed(0) + ' KB/s';
  return '0 MB/s';
}
function fmtNum(n) {
  if (n == null) return '–';
  if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M';
  if (n >= 1e4) return (n / 1e3).toFixed(1) + 'K';
  return Math.round(n).toLocaleString();
}
function fmtDur(s) {
  if (s == null) return '–';
  s = Math.round(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h}h ${String(m).padStart(2, '0')}m` : m ? `${m}m` : `${s}s`;
}
function ago(ts) {
  const s = (Date.now() - new Date(ts).getTime()) / 1000;
  if (s < 90) return 'just now';
  if (s < 5400) return Math.round(s / 60) + ' min ago';
  if (s < 172800) return Math.round(s / 3600) + ' h ago';
  return Math.round(s / 86400) + ' days ago';
}
const fmtDate = (d, o = { month: 'short', day: 'numeric' }) => new Date(d).toLocaleDateString('en-US', o);
const fmtTime = (d) => new Date(d).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
async function api(path, opts = {}) {
  const headers = new Headers(opts.headers || {});
  headers.set('X-Backup-Portal', '1');   // cross-site request protection (see SECURITY.md)
  const r = await fetch(path, { ...opts, headers, credentials: 'same-origin' });
  if (!r.ok) throw new Error(`${r.status} ${path}`);
  return r.json();
}
function niceMax(v) {
  if (v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v))), f = v / p;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p;
}
const STATUS = {
  ok: { cls: 'good', icon: '✓', label: 'Completed' },
  warning: { cls: 'warning', icon: '!', label: 'Completed with warnings' },
  critical: { cls: 'critical', icon: '✕', label: 'Failed or incomplete' },
  running: { cls: 'running', icon: '↻', label: 'Running now' },
  legacy: { cls: 'good', icon: '✓', label: 'Completed (pre-tier layout)' },
};
const statusColor = (s) => `var(--${(STATUS[s] || STATUS.critical).cls === 'good' ? 'good' : (STATUS[s] || STATUS.critical).cls})`;

// tooltip
const tip = $('tip');
function showTip(html, ev) {
  tip.innerHTML = html; tip.style.display = 'block';
  const pad = 14, w = tip.offsetWidth, h = tip.offsetHeight;
  let x = ev.clientX + pad, y = ev.clientY + pad;
  if (x + w > innerWidth - 8) x = ev.clientX - w - pad;
  if (y + h > innerHeight - 8) y = ev.clientY - h - pad;
  tip.style.left = Math.max(8, x) + 'px'; tip.style.top = Math.max(8, y) + 'px';
}
const hideTip = () => { tip.style.display = 'none'; };

// ------------------------------------------------------------------ state
const S = { live: [], hist: null, labels: {}, temps: {}, win: 600, capDays: 30, ov: null, job: null,
  spaceTier: null, spacePath: [], lastLive: 0 };

// ------------------------------------------------------------------ status strip
function renderStrip() {
  const ov = S.ov, job = S.job, items = [];
  if (job && job.running) {
    const p = job.progress || {};
    const what = job.job_type === 'restore' ? 'Restoring' : 'Backing up to Silver';
    items.push({ cls: 'running', icon: '↻', title: `${what}${p.percent != null ? ` · ${p.percent}%` : ''}`,
      body: [p.bytes_human && `${p.bytes_human} copied`, p.speed && p.speed !== 'calculating...' && p.speed,
             p.eta && p.eta !== '--' && `about ${p.eta} left`, job.started_at && `started ${fmtTime(job.started_at)}`]
             .filter(Boolean).join(' · '), progress: p.percent });
  } else if (ov) {
    const done = ov.snapshots.filter((s) => s.status !== 'running' && !s.pre_restore);
    const last = done[done.length - 1];
    if (last) {
      const st = STATUS[last.status] || STATUS.critical;
      items.push({ cls: st.cls, icon: st.icon, title: `Last backup ${ago(last.end || last.start)}`,
        body: `${st.label}${last.duration_s ? ` in ${fmtDur(last.duration_s)}` : ''}` +
              (ov.schedule && ov.schedule.next_run ? ` · next ${fmtDate(ov.schedule.next_run)} ${fmtTime(ov.schedule.next_run)}` : '') });
    } else {
      items.push({ cls: 'warning', icon: '!', title: 'No completed backup on Silver yet',
        body: ov.schedule && ov.schedule.next_run ? `Next run ${fmtDate(ov.schedule.next_run)} ${fmtTime(ov.schedule.next_run)}` : 'No schedule set' });
    }
  }
  if (ov) {
    for (const t of ov.tiers) {
      if (!t.available) {
        items.push({ cls: t.role === 'backup' ? 'critical' : 'warning', icon: '!', title: `${t.label} is unplugged`,
          body: t.role === 'backup' ? 'Backups cannot run until it is back.' : 'Its files are skipped by tonight\'s backup.' });
        continue;
      }
      const pct = (t.total - t.free) / t.total * 100;
      if (t.role === 'source' && pct >= 85) {
        items.push({ cls: pct >= 92 ? 'critical' : 'warning', icon: pct >= 92 ? '✕' : '!',
          title: `${t.label} is ${pct.toFixed(0)}% full`, body: `${fmtBytes(t.free)} free of ${fmtBytes(t.total)}. Move data to Gold or clean up.` });
      }
    }
    if (ov.silver) {
      const s = ov.silver, cls = { ok: 'good', warning: 'warning', critical: 'critical' }[s.status];
      items.push({ cls, icon: cls === 'good' ? '✓' : cls === 'warning' ? '!' : '✕', title: `Silver capacity: ${s.label}`,
        body: s.issues.length ? s.issues[0].message : `${fmtBytes(s.headroom)} free before old snapshots are pruned.` });
    }
    const hot = ov.tiers.find((t) => t.temp_c != null);
    if (hot) items.push({ cls: hot.temp_c >= 70 ? 'critical' : hot.temp_c >= 60 ? 'warning' : 'good', icon: hot.temp_c >= 60 ? '!' : '✓',
      title: `${hot.label} drive at ${hot.temp_c.toFixed(0)} °C`, body: hot.temp_c >= 70 ? 'Hot. Check airflow around the Spark.' : 'Within normal range.' });
  }
  $('strip').innerHTML = items.map((i) => `<div class="chip ${i.cls}"><div class="ic" aria-hidden="true">${i.icon}</div><div><b>${esc(i.title)}</b><span>${esc(i.body || '')}</span>${i.progress != null ? `<div class="pbar"><div style="width:${i.progress}%"></div></div>` : ''}</div></div>`).join('');
}

// ------------------------------------------------------------------ tier cards
function ring(pct, color, reservePct) {
  const r = 40, c = 2 * Math.PI * r, used = Math.max(0, Math.min(100, pct));
  const res = reservePct ? `<circle cx="50" cy="50" r="${r}" fill="none" stroke="var(--warning)" stroke-width="10" stroke-dasharray="${c * reservePct / 100} ${c}" stroke-dashoffset="${-c * (100 - reservePct) / 100}" transform="rotate(-90 50 50)" opacity=".45"/>` : '';
  return `<svg width="100" height="100" viewBox="0 0 100 100" role="img" aria-label="${used.toFixed(0)}% used">
    <circle cx="50" cy="50" r="${r}" fill="none" stroke="var(--grid)" stroke-width="10"/>${res}
    <circle cx="50" cy="50" r="${r}" fill="none" stroke="${color}" stroke-width="10" stroke-linecap="round"
      stroke-dasharray="${c * used / 100} ${c}" transform="rotate(-90 50 50)" style="transition:stroke-dasharray .8s"/>
    <text x="50" y="50" text-anchor="middle" class="val" style="font-size:19px;font-weight:700">${used.toFixed(0)}%</text>
    <text x="50" y="66" text-anchor="middle" style="font-size:10.5px">used</text></svg>`;
}
function renderTiers() {
  const ov = S.ov; if (!ov) return;
  const last = S.live[S.live.length - 1] || {};
  $('tiers').innerHTML = TIER_ORDER.map((name) => {
    const t = ov.tiers.find((x) => x.name === name); if (!t) return '';
    const hw = (t.bench && t.bench.hardware) || {};
    const lv = last[name];
    const pct = t.available && t.total ? (t.total - t.free) / t.total * 100 : 0;
    let tag = '';
    if (!t.available) tag = '<span class="tag critical">✕ Unplugged</span>';
    else if (name === 'silver' && ov.silver) tag = `<span class="tag ${{ ok: 'good', warning: 'warning', critical: 'critical' }[ov.silver.status]}">${ov.silver.status === 'ok' ? '✓' : '!'} ${esc(ov.silver.label)}</span>`;
    else if (pct >= 92) tag = '<span class="tag critical">✕ Nearly full</span>';
    else if (pct >= 85) tag = '<span class="tag warning">! Filling up</span>';
    const role = name === 'platinum' ? 'Working tier' : name === 'gold' ? 'Fast external tier' : 'Backup tier';
    const bmR = t.bench && t.bench.seq_read_1m && t.bench.seq_read_1m.mbps;
    const bmW = t.bench && t.bench.seq_write_1m && t.bench.seq_write_1m.mbps;
    const meter = (lbl, v, max) => max ? `<div class="meter"><span>${lbl}</span><div class="trk"><div style="width:${Math.min(100, (v || 0) / max * 100)}%"></div></div><em>${((v || 0) / max * 100).toFixed((v || 0) / max < .1 ? 1 : 0)}%</em></div>` : '';
    return `<article class="card tier ${t.available ? '' : 'unplugged'}" style="--tc:${tc(name)}">
      <div class="tier-top">${ring(pct, tc(name), name === 'silver' && ov.silver ? ov.silver.min_free_pct : 0)}
        <div style="min-width:0">
          <div class="tier-name">${esc(t.label)} ${tag}</div>
          <div class="tier-dev">${esc(t.device_label)}${hw.link ? ' · ' + esc(hw.link.replace(' (32 GT/s per lane)', '')) : ''}</div>
          <div class="tier-dev">${role}${t.temp_c != null ? ` · ${t.temp_c.toFixed(0)} °C` : ''}${t.disk ? ` · /dev/${esc(t.disk)}` : ''}</div>
          <div class="tier-cap">${t.available ? `<b>${fmtBytes(t.free)}</b> free of ${fmtBytes(t.total)}${t.total - t.used - t.free > 1e10 ? ` <span class="note" title="ext4 reserves blocks for root; they count as used here, as df shows them">(${fmtBytes(t.total - t.used - t.free)} reserved)</span>` : ''}` : 'Not connected'}</div>
        </div></div>
      <div class="live-nums">
        <div><b>${lv ? fmtRate(lv.r) : '–'}</b><span>Read</span></div>
        <div><b>${lv ? fmtRate(lv.w) : '–'}</b><span>Write</span></div>
        <div><b>${lv ? fmtNum(lv.ri + lv.wi) : '–'}</b><span>IOPS</span></div>
        <div><b>${lv ? lv.u.toFixed(0) + '%' : '–'}</b><span>Busy</span></div>
      </div>
      ${meter('Read vs max', lv && lv.r, bmR)}${meter('Write vs max', lv && lv.w, bmW)}
      <div class="note" style="margin-top:4px">${bmR ? `Measured max: ${fmtRate(bmR)} read · ${fmtRate(bmW)} write · ${fmtNum(t.bench.rand_read_4k_q32t4 && t.bench.rand_read_4k_q32t4.iops)} random-read IOPS` : ''}</div>
      <div class="spark" id="spark-${name}"></div>
    </article>`;
  }).join('');
  TIER_ORDER.forEach((n) => sparkline(n));
}
function sparkline(name) {
  const el = $('spark-' + name); if (!el) return;
  const W = el.clientWidth || 300, H = 50, TOP = 16, now = Date.now() / 1000, span = 120;
  const pts = S.live.filter((p) => p.t >= now - span && p[name]);
  if (pts.length < 2) { el.innerHTML = ''; return; }
  const max = Math.max(1, ...pts.map((p) => p[name].r + p[name].w));
  const x = (t) => (t - (now - span)) / span * W, y = (v) => H - 2 - v / max * (H - TOP - 2);
  const d = pts.map((p, i) => `${i ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(p[name].r + p[name].w).toFixed(1)}`).join('');
  el.innerHTML = `<svg width="${W}" height="${H}" role="img" aria-label="${esc(name)} total throughput, last 2 minutes">
    <path d="${d}L${x(pts[pts.length - 1].t)},${H}L${x(pts[0].t)},${H}Z" fill="${tc(name)}" opacity=".14"/>
    <path d="${d}" fill="none" stroke="${tc(name)}" stroke-width="2" stroke-linejoin="round"/>
    <text x="${W}" y="10" text-anchor="end">last 2 min · peak ${fmtRate(max)}</text></svg>`;
}

// ------------------------------------------------------------------ live I/O (mirrored areas)
function renderLive() {
  const el = $('live'), W = el.clientWidth || 900, PH = 92, gap = 14, L = 76, R = 112;
  const long = S.win > 1800, h = S.hist, step = long && h ? h.step : 2;
  $('live-sub').textContent = long
    ? `Read above the line, write below, as ${step >= 3600 ? step / 3600 + '-hour' : step / 60 + '-minute'} averages; the thin line is the busiest 2 seconds in each. Kept for 30 days.` +
      (h && h.first && h.first > Date.now() / 1000 - S.win + step ? ` History starts ${fmtDate(h.first * 1000)}, ${fmtTime(h.first * 1000)}.` : '')
    : 'Read above the line, write below, sampled every 2 seconds. Each tier has its own scale, shown on the right; hover to compare all three at one moment.';
  const src = long ? (h && h.win === S.win ? h.points : []) : S.live;
  const tiers = TIER_ORDER.filter((n) => src.some((p) => p[n]));
  if (!tiers.length) {
    el.innerHTML = `<div class="empty">${long ? (h && h.win === S.win ? 'No history yet. The day, week and month views fill in as the portal runs.' : 'Loading history…') : 'Collecting samples…'}</div>`;
    return;
  }
  // history buckets are stamped with their start; plot them at their middle
  const pts = long ? src.map((p) => ({ ...p, t: p.t + step / 2 })) : src;
  const now = long ? Date.now() / 1000 : (S.live.length ? S.live[S.live.length - 1].t : Date.now() / 1000), t0 = now - S.win;
  const H = tiers.length * (PH + gap) + 22, iw = W - L - R;
  const x = (t) => L + (t - t0) / S.win * iw;
  let svg = `<svg width="${W}" height="${H}" role="img" aria-label="Live read and write throughput per tier">`;
  tiers.forEach((n, i) => {
    const top = i * (PH + gap), mid = top + PH / 2;
    const max = niceMax(Math.max(0.5, ...pts.map((p) => p[n] ? Math.max(p[n].pr ?? p[n].r, p[n].pw ?? p[n].w) : 0)));
    const y = (v) => Math.min(v, max) / max * (PH / 2 - 4);
    let up = '', dn = '', pkU = '', pkD = '', seg = [];
    const line = (sign, k) => seg.map((p, j) => `${j ? 'L' : 'M'}${x(p.t).toFixed(1)},${(mid + sign * y(p[n][k])).toFixed(1)}`).join('');
    const flush = () => {
      if (seg.length > 1) {
        up += `M${x(seg[0].t)},${mid}` + seg.map((p) => `L${x(p.t).toFixed(1)},${(mid - y(p[n].r)).toFixed(1)}`).join('') + `L${x(seg[seg.length - 1].t)},${mid}Z`;
        dn += `M${x(seg[0].t)},${mid}` + seg.map((p) => `L${x(p.t).toFixed(1)},${(mid + y(p[n].w)).toFixed(1)}`).join('') + `L${x(seg[seg.length - 1].t)},${mid}Z`;
        if (long) { pkU += line(-1, 'pr'); pkD += line(1, 'pw'); }
      }
      seg = [];
    };
    let prevT = null;
    for (const p of pts) {
      if (!p[n]) { flush(); prevT = null; continue; }
      if (prevT != null && p.t - prevT > (long ? step * 1.5 : 7)) flush();
      seg.push(p); prevT = p.t;
    }
    flush();
    const lv = pts.length && pts[pts.length - 1][n];
    svg += `<g>
      <line x1="${L}" x2="${W - R}" y1="${top}" y2="${top}" stroke="var(--grid)"/>
      <line x1="${L}" x2="${W - R}" y1="${top + PH}" y2="${top + PH}" stroke="var(--grid)"/>
      <path d="${up}" fill="${tc(n)}" opacity=".9"/>
      <path d="${dn}" fill="${tc(n)}" opacity=".38"/>
      ${long ? `<path d="${pkU}" fill="none" stroke="${tc(n)}" stroke-width="1" opacity=".55"/><path d="${pkD}" fill="none" stroke="${tc(n)}" stroke-width="1" opacity=".35"/>` : ''}
      <line x1="${L}" x2="${W - R}" y1="${mid}" y2="${mid}" class="axis"/>
      <text x="0" y="${mid - 6}" class="lbl">${esc(S.labels[n] || n)}</text>
      <text x="0" y="${mid + 10}">${lv ? lv.u.toFixed(0) + (long ? '% busy avg' : '% busy') : ''}</text>
      <text x="${W - R + 8}" y="${top + 11}">↑ read ${fmtRate(max)}</text>
      <text x="${W - R + 8}" y="${mid + 4}" class="val">${lv ? fmtRate(lv.r) : ''}</text>
      <text x="${W - R + 8}" y="${mid + 18}" class="val" opacity=".75">${lv ? fmtRate(lv.w) : ''}</text>
      <text x="${W - R + 8}" y="${top + PH - 3}">↓ write ${fmtRate(max)}</text></g>`;
  });
  const minGap = long ? 96 : 80, steps = [15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 172800, 345600, 604800];
  const ticks = steps.find((st) => st / S.win * iw >= minGap) || 604800;
  const off = new Date().getTimezoneOffset() * 60;   // align hour and day ticks to local time
  const tickLbl = (t) => S.win > 86400
    ? (ticks > 86400 ? fmtDate(t * 1000) : ticks === 86400 ? fmtDate(t * 1000, { weekday: 'short', month: 'short', day: 'numeric' }) : `${fmtDate(t * 1000, { weekday: 'short' })} ${fmtTime(t * 1000)}`)
    : fmtTime(t * 1000);
  for (let t = Math.ceil((t0 - off) / ticks) * ticks + off; t <= now; t += ticks) {
    svg += `<text x="${x(t)}" y="${H - 4}" text-anchor="middle">${tickLbl(t)}</text>`;
  }
  svg += `<line id="live-x" x1="0" x2="0" y1="0" y2="${H - 18}" stroke="var(--text)" stroke-width="1" opacity="0"/>
    <rect x="${L}" y="0" width="${iw}" height="${H - 18}" fill="transparent" id="live-hit"/></svg>`;
  el.innerHTML = svg;
  const hit = $('live-hit'), xl = $('live-x');
  hit.addEventListener('mousemove', (ev) => {
    const bx = ev.clientX - hit.getBoundingClientRect().left + L;
    const t = t0 + (bx - L) / iw * S.win;
    let best = null; for (const p of pts) if (!best || Math.abs(p.t - t) < Math.abs(best.t - t)) best = p;
    if (!best) return;
    xl.setAttribute('x1', x(best.t)); xl.setAttribute('x2', x(best.t)); xl.setAttribute('opacity', '.4');
    if (long) {
      const a = (best.t - step / 2) * 1000, b = a + step * 1000;
      showTip(`<h4>${fmtDate(a, { weekday: 'short', month: 'short', day: 'numeric' })}, ${fmtTime(a)} to ${fmtTime(b)}</h4><table>
        <tr><td></td><td>Read avg</td><td>Write avg</td><td>Peak read</td><td>Peak write</td><td>IOPS</td><td>Busy</td></tr>` +
        tiers.map((n) => best[n] ? `<tr><td><span class="sw" style="background:${tc(n)}"></span>${esc(S.labels[n] || n)}</td><td>${fmtRate(best[n].r)}</td><td>${fmtRate(best[n].w)}</td><td>${fmtRate(best[n].pr)}</td><td>${fmtRate(best[n].pw)}</td><td>${fmtNum(best[n].ri + best[n].wi)}</td><td>${best[n].u.toFixed(0)}%</td></tr>` : '').join('') + '</table>', ev);
      return;
    }
    showTip(`<h4>${new Date(best.t * 1000).toLocaleTimeString('en-US')}</h4><table>
      <tr><td></td><td>Read</td><td>Write</td><td>IOPS</td><td>Busy</td></tr>` +
      tiers.map((n) => best[n] ? `<tr><td><span class="sw" style="background:${tc(n)}"></span>${esc(S.labels[n] || n)}</td><td>${fmtRate(best[n].r)}</td><td>${fmtRate(best[n].w)}</td><td>${fmtNum(best[n].ri + best[n].wi)}</td><td>${best[n].u.toFixed(0)}%</td></tr>` : '').join('') + '</table>', ev);
  });
  hit.addEventListener('mouseleave', () => { xl.setAttribute('opacity', '0'); hideTip(); });
}

// ------------------------------------------------------------------ capacity over time
function linfit(pts) {
  const n = pts.length; if (n < 2) return null;
  let sx = 0, sy = 0, sxx = 0, sxy = 0;
  for (const [x, y] of pts) { sx += x; sy += y; sxx += x * x; sxy += x * y; }
  const d = n * sxx - sx * sx; if (!d) return null;
  const m = (n * sxy - sx * sy) / d; return { m, b: (sy - m * sx) / n };
}
function renderCapacity() {
  const ov = S.ov; if (!ov) return;
  const el = $('cap'), W = el.clientWidth || 560, H = 250, L = 38, R = 96, T = 10, B = 24;
  const now = Date.now(), t0 = now - S.capDays * 864e5;
  const series = {};
  for (const n of TIER_ORDER) {
    series[n] = (ov.usage_history[n] || []).map(([ts, u, tot]) => [new Date(ts).getTime(), u / tot * 100, u, tot]).filter((p) => p[0] >= t0);
    const live = ov.tiers.find((t) => t.name === n);
    if (live && live.available) series[n].push([now, (live.total - live.free) / live.total * 100, live.total - live.free, live.total]);
  }
  const have = TIER_ORDER.filter((n) => series[n].length);
  const first = Math.min(...have.map((n) => series[n][0][0]));
  const span = Math.max(now - first, 3600e3);
  const x0 = Math.max(t0, now - Math.max(span * 1.05, 864e5)), x1 = now + (now - x0) * 0.25;
  const x = (t) => L + (t - x0) / (x1 - x0) * (W - L - R), y = (v) => T + (100 - v) / 100 * (H - T - B);
  let svg = `<svg width="${W}" height="${H}" role="img" aria-label="Percent of each drive in use over time"><g class="grid">`;
  for (const v of [0, 25, 50, 75, 100]) svg += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${v}%</text>`;
  svg += `</g><line x1="${x(now)}" x2="${x(now)}" y1="${T}" y2="${H - B}" stroke="var(--line)" stroke-dasharray="2 3"/>
    <text x="${x(now)}" y="${H - 8}" text-anchor="middle">now</text>
    <text x="${L}" y="${H - 8}">${fmtDate(x0)}</text><text x="${W - R}" y="${H - 8}" text-anchor="end">${fmtDate(x1)}</text>`;
  if (ov.silver) {
    const g = 100 - ov.silver.min_free_pct;
    svg += `<line x1="${L}" x2="${W - R}" y1="${y(g)}" y2="${y(g)}" stroke="var(--warning)" stroke-dasharray="5 4"/>
      <text x="${L + 4}" y="${y(g) - 4}">Silver pruning starts at ${g}%</text>`;
  }
  const notes = [], ends = [];
  for (const n of have) {
    const s = series[n];
    const d = s.map((p, i) => `${i ? 'L' : 'M'}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join('');
    svg += `<path d="${d}" fill="none" stroke="${tc(n)}" stroke-width="2.2" stroke-linejoin="round"/>`;
    const lastP = s[s.length - 1];
    svg += `<circle cx="${x(lastP[0])}" cy="${y(lastP[1])}" r="4.5" fill="${tc(n)}" stroke="var(--card)" stroke-width="2"/>`;
    const recent = s.filter((p) => p[0] >= now - 7 * 864e5).map((p) => [(p[0] - now) / 864e5, p[1]]);
    const spanH = recent.length ? (-recent[0][0]) * 24 : 0;
    const fit = spanH >= 12 ? linfit(recent) : null;
    const label = S.labels[n] || n;
    if (fit && fit.m > 0.01) {
      const daysTo = (100 - lastP[1]) / fit.m;
      const tEnd = Math.min(x1, now + daysTo * 864e5);
      svg += `<path d="M${x(now)},${y(lastP[1])}L${x(tEnd)},${y(lastP[1] + fit.m * (tEnd - now) / 864e5)}" stroke="${tc(n)}" stroke-dasharray="4 4" stroke-width="1.6" fill="none"/>`;
      notes.push(`<b>${esc(label)}</b> grows ${fit.m.toFixed(2)} points/day (${fmtBytes(fit.m / 100 * lastP[3])}/day): full in about ${daysTo < 1 ? '<1' : Math.round(daysTo)} days.`);
    } else if (fit) {
      notes.push(`<b>${esc(label)}</b> is flat or shrinking over the last 7 days.`);
    }
    ends.push({ n, y: y(lastP[1]), txt: `${label} ${lastP[1].toFixed(0)}%` });
  }
  ends.sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 14) ends[i].y = ends[i - 1].y + 14;
  for (const e of ends) svg += `<text x="${W - R + 8}" y="${e.y + 4}" class="lbl" style="font-size:11.5px">${esc(e.txt)}</text>`;
  svg += `<line id="cap-x" y1="${T}" y2="${H - B}" stroke="var(--text)" opacity="0"/><rect id="cap-hit" x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}" fill="transparent"/></svg>`;
  el.innerHTML = svg;
  // Oldest hourly sample across the tiers shown; a fresh install may have none yet.
  const firstSamples = have.map((n) => (ov.usage_history[n] || [])[0]).filter(Boolean)
    .map((p) => new Date(p[0]).getTime()).filter((t) => !Number.isNaN(t));
  const oldest = firstSamples.length ? Math.min(...firstSamples) : Date.now();
  if (!notes.length) notes.push(`Collecting hourly samples since ${fmtDate(oldest)} ${fmtTime(oldest)}. Growth projections appear after about 12 hours of history.`);
  $('cap-notes').innerHTML = notes.join('<br>');
  const hit = $('cap-hit'), xl = $('cap-x');
  hit.addEventListener('mousemove', (ev) => {
    const bx = ev.clientX - hit.getBoundingClientRect().left + L, t = x0 + (bx - L) / (W - L - R) * (x1 - x0);
    if (t > now) { hideTip(); xl.setAttribute('opacity', 0); return; }
    xl.setAttribute('x1', bx); xl.setAttribute('x2', bx); xl.setAttribute('opacity', .35);
    const rows = have.map((n) => {
      let b = null; for (const p of series[n]) if (!b || Math.abs(p[0] - t) < Math.abs(b[0] - t)) b = p;
      return b ? `<tr><td><span class="sw" style="background:${tc(n)}"></span>${esc(S.labels[n] || n)}</td><td>${b[1].toFixed(1)}%</td><td>${fmtBytes(b[2])} used</td></tr>` : '';
    }).join('');
    showTip(`<h4>${fmtDate(t)} ${fmtTime(t)}</h4><table>${rows}</table>`, ev);
  });
  hit.addEventListener('mouseleave', () => { xl.setAttribute('opacity', 0); hideTip(); });
}

// ------------------------------------------------------------------ backups: calendar + recent runs
function renderBackups() {
  const ov = S.ov; if (!ov) return;
  const snaps = ov.snapshots.filter((s) => !s.pre_restore);
  const byDay = {};
  const rank = { critical: 0, warning: 1, legacy: 2, ok: 3, running: 4 };
  for (const s of snaps) {
    const k = s.start.slice(0, 10);
    if (!byDay[k] || rank[s.status] > rank[byDay[k].status]) byDay[k] = s;
  }
  const C = 17, G = 3, today = new Date(); today.setHours(0, 0, 0, 0);
  const start = new Date(today); start.setDate(start.getDate() - 7 * 11 - ((today.getDay() + 6) % 7));
  const weeks = 12, W = 34 + weeks * (C + G), H = 7 * (C + G) + 18;
  let svg = `<svg width="${W}" height="${H}" role="img" aria-label="Backup status by day, last 12 weeks">`;
  ['Mon', '', 'Wed', '', 'Fri', '', 'Sun'].forEach((d, i) => { if (d) svg += `<text x="0" y="${18 + i * (C + G) + C - 4}">${d}</text>`; });
  const cells = []; let lastLbl = -9;
  for (let w = 0; w < weeks; w++) {
    for (let d = 0; d < 7; d++) {
      const day = new Date(start); day.setDate(start.getDate() + w * 7 + d);
      if (day > today) continue;
      const k = `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, '0')}-${String(day.getDate()).padStart(2, '0')}`;
      const s = byDay[k], cx = 34 + w * (C + G), cy = 18 + d * (C + G);
      if (d === 0 && (day.getDate() <= 7 || w === 0) && w - lastLbl >= 3) { svg += `<text x="${cx}" y="10">${fmtDate(day, { month: 'short' })}</text>`; lastLbl = w; }
      const st = s && (STATUS[s.status] || STATUS.critical);
      svg += `<rect class="cell" data-k="${k}" x="${cx}" y="${cy}" width="${C}" height="${C}" rx="3" fill="${s ? statusColor(s.status) : 'var(--grid)'}"/>`;
      if (st) svg += `<text x="${cx + C / 2}" y="${cy + C / 2 + 4}" text-anchor="middle" style="fill:${s.status === 'warning' ? '#0b0b0b' : '#fff'};font-size:10px;font-weight:700;pointer-events:none">${st.icon}</text>`;
      cells.push([k, s, day]);
    }
  }
  svg += '</svg>';
  const legend = `<div class="legend" style="flex-direction:column;gap:6px">` +
    ['ok', 'warning', 'critical', 'running'].map((k) => `<span><i style="background:${statusColor(k)}"></i>${STATUS[k].icon} ${STATUS[k].label}</span>`).join('') +
    `<span><i style="background:var(--grid)"></i>No backup that day</span></div>`;
  $('cal').innerHTML = `<div>${svg}</div>${legend}`;
  $('cal').querySelectorAll('rect.cell').forEach((r) => {
    r.addEventListener('mousemove', (ev) => {
      const [k, s, day] = cells.find((c) => c[0] === r.dataset.k);
      if (!s) { showTip(`<h4>${fmtDate(day, { weekday: 'short', month: 'short', day: 'numeric' })}</h4>No backup`, ev); return; }
      const st = STATUS[s.status] || STATUS.critical;
      const tiers = Object.entries(s.tiers || {}).map(([n, v]) => `<tr><td>${esc(S.labels[n] || n)}</td><td>${esc(v.status)}${v.exit ? ` (exit ${v.exit})` : ''}</td></tr>`).join('');
      showTip(`<h4>${st.icon} ${st.label}</h4><table><tr><td>Started</td><td>${fmtDate(s.start)} ${fmtTime(s.start)}</td></tr>
        <tr><td>Took</td><td>${s.status === 'running' ? fmtDur((Date.now() - new Date(s.start)) / 1000) + ' so far' : fmtDur(s.duration_s)}</td></tr>
        ${s.added != null ? `<tr><td>Changes</td><td>+${fmtNum(s.added)} · ~${fmtNum(s.modified)} · −${fmtNum(s.deleted)} files</td></tr>` : ''}${tiers}</table>`, ev);
    });
    r.addEventListener('mouseleave', hideTip);
  });

  // recent runs: duration bars
  const runs = snaps.slice(-14);
  const el = $('runs');
  if (!runs.length) { el.innerHTML = '<div class="empty">No backups on Silver yet.</div>'; return; }
  const W2 = el.clientWidth || 520, H2 = 150, L = 34, B = 28, T = 16;
  const durs = runs.map((s) => s.status === 'running' ? (Date.now() - new Date(s.start)) / 1000 : (s.duration_s || 0));
  const maxH = niceMax(Math.max(...durs) / 3600 || 1);
  const bw = Math.min(34, (W2 - L) / runs.length - 6);
  const y = (h) => T + (1 - h / maxH) * (H2 - T - B);
  let s2 = `<svg width="${W2}" height="${H2}" role="img" aria-label="Duration of recent backups"><defs>
    <pattern id="stripe" width="6" height="6" patternTransform="rotate(45)" patternUnits="userSpaceOnUse"><rect width="3" height="6" fill="var(--running)"/></pattern></defs><g class="grid">`;
  for (const f of [0, .5, 1]) s2 += `<line x1="${L}" x2="${W2}" y1="${y(maxH * f)}" y2="${y(maxH * f)}"/><text x="${L - 6}" y="${y(maxH * f) + 4}" text-anchor="end">${+(maxH * f).toFixed(1)}h</text>`;
  s2 += '</g>';
  runs.forEach((s, i) => {
    const cx = L + 6 + i * ((W2 - L) / runs.length), h = durs[i] / 3600, st = STATUS[s.status] || STATUS.critical;
    s2 += `<rect data-i="${i}" class="run" x="${cx}" y="${y(h)}" width="${bw}" height="${Math.max(2, y(0) - y(h))}" rx="4"
      fill="${s.status === 'running' ? 'url(#stripe)' : 'var(--muted)'}" opacity="${s.status === 'running' ? 1 : .55}"/>
      <text x="${cx + bw / 2}" y="${y(h) - 4}" text-anchor="middle" style="fill:${statusColor(s.status)};font-weight:700">${st.icon}</text>
      <text x="${cx + bw / 2}" y="${H2 - 12}" text-anchor="middle">${fmtDate(s.start, { month: 'numeric', day: 'numeric' })}</text>`;
  });
  s2 += '</svg>';
  el.innerHTML = `<div class="note" style="margin-bottom:4px">Duration of the last ${runs.length} backup${runs.length > 1 ? 's' : ''} (striped = running now)</div>` + s2;
  el.querySelectorAll('rect.run').forEach((r) => {
    r.addEventListener('mousemove', (ev) => {
      const s = runs[+r.dataset.i], st = STATUS[s.status] || STATUS.critical;
      showTip(`<h4>${st.icon} ${fmtDate(s.start)} ${fmtTime(s.start)}</h4>${st.label}<br>${s.status === 'running' ? 'Running for ' + fmtDur(durs[+r.dataset.i]) : 'Took ' + fmtDur(s.duration_s)}` +
        (s.added != null ? `<br>+${fmtNum(s.added)} added · ${fmtNum(s.modified)} modified · ${fmtNum(s.deleted)} deleted` : ''), ev);
    });
    r.addEventListener('mouseleave', hideTip);
  });
}

// ------------------------------------------------------------------ space map (squarified treemap)
function squarify(items, x, y, w, h) {
  const out = [], total = items.reduce((a, b) => a + b.size, 0);
  if (!total) return out;
  const scale = (w * h) / total;
  let rest = items.map((it) => ({ ...it, area: it.size * scale })), rx = x, ry = y, rw = w, rh = h;
  const worst = (row, side) => {
    const s = row.reduce((a, b) => a + b.area, 0), mx = Math.max(...row.map((r) => r.area)), mn = Math.min(...row.map((r) => r.area));
    return Math.max(side * side * mx / (s * s), (s * s) / (side * side * mn));
  };
  while (rest.length) {
    const side = Math.min(rw, rh); let row = [rest[0]], i = 1;
    while (i < rest.length && worst([...row, rest[i]], side) <= worst(row, side)) { row.push(rest[i]); i++; }
    rest = rest.slice(i);
    const s = row.reduce((a, b) => a + b.area, 0);
    if (rw >= rh) {
      const cw = s / rh; let cy = ry;
      for (const r of row) { const ch = r.area / cw; out.push({ ...r, x: rx, y: cy, w: cw, h: ch }); cy += ch; }
      rx += cw; rw -= cw;
    } else {
      const ch = s / rw; let cx = rx;
      for (const r of row) { const cw = r.area / ch; out.push({ ...r, x: cx, y: ry, w: cw, h: ch }); cx += cw; }
      ry += ch; rh -= ch;
    }
  }
  return out;
}
function renderSpace() {
  const ov = S.ov; if (!ov) return;
  const sp = ov.space || {}, tiersAvail = TIER_ORDER.filter((n) => sp.tiers && sp.tiers[n]);
  const scanning = ov.scan && ov.scan.running;
  $('scan-btn').disabled = !!scanning;
  $('scan-info').textContent = scanning ? `Scanning now (started ${ago(ov.scan.started_at * 1000)})…` :
    sp.scanned_at ? `Scanned ${ago(sp.scanned_at)}${sp.duration_s ? ` in ${fmtDur(sp.duration_s)}` : ''}` : '';
  if (!tiersAvail.length) {
    $('space-tabs').innerHTML = ''; $('crumbs').innerHTML = ''; $('growers').innerHTML = '';
    $('tm').innerHTML = `<div class="empty">${scanning ? 'The first scan is running. On 3 TB it takes a few minutes; this fills in when it finishes.' : 'No scan yet. The first runs about 90 seconds after the portal starts, or press Rescan.'}</div>`;
    return;
  }
  if (!S.spaceTier || !tiersAvail.includes(S.spaceTier)) { S.spaceTier = tiersAvail[0]; S.spacePath = []; }
  $('space-tabs').innerHTML = tiersAvail.map((n) => `<button class="btn" data-t="${n}" style="${n === S.spaceTier ? `border-color:${tc(n)};box-shadow:inset 0 -2px 0 ${tc(n)}` : ''}">${esc(S.labels[n] || n)} · ${fmtBytes(sp.tiers[n].total)}</button>`).join('');
  $('space-tabs').querySelectorAll('button').forEach((b) => b.onclick = () => { S.spaceTier = b.dataset.t; S.spacePath = []; renderSpace(); });
  const tier = sp.tiers[S.spaceTier], prev = (ov.space_previous || {})[S.spaceTier] || {};
  let node = tier.tree; const chain = [node];
  for (const name of S.spacePath) { const c = (node.children || []).find((k) => k.name === name); if (!c) break; node = c; chain.push(c); }
  $('crumbs').innerHTML = chain.map((c, i) => i === chain.length - 1 ? `<b>${esc(i ? c.name : c.path)}</b> · ${fmtBytes(c.size)}` : `<a data-d="${i}">${esc(i ? c.name : c.path)}</a>`).join(' / ');
  $('crumbs').querySelectorAll('a').forEach((a) => a.onclick = () => { S.spacePath = S.spacePath.slice(0, +a.dataset.d); renderSpace(); });
  const el = $('tm'), W = el.clientWidth || 800, H = Math.max(300, Math.min(460, W * 0.5));
  const kids = (node.children || []).filter((c) => c.size > 0).sort((a, b) => b.size - a.size);
  if (!kids.length) { el.innerHTML = '<div class="empty">No folders below this level in the scan.</div>'; }
  else {
    const rects = squarify(kids, 0, 0, W, H);
    const maxS = kids[0].size;
    let svg = `<svg width="${W}" height="${H}" class="tm" role="img" aria-label="Folder sizes in ${esc(node.path)}">`;
    rects.forEach((r, i) => {
      const op = r.other ? 0.35 : 0.5 + 0.5 * Math.sqrt(r.size / maxS);
      const delta = prev[r.path] != null ? r.size - prev[r.path] : null;
      svg += `<rect data-i="${i}" x="${r.x}" y="${r.y}" width="${Math.max(0, r.w)}" height="${Math.max(0, r.h)}" rx="4" fill="${tc(S.spaceTier)}" opacity="${op.toFixed(2)}" style="${r.children ? '' : 'cursor:default'}"/>`;
      if (r.w > 64 && r.h > 34) {
        const maxCh = Math.floor((r.w - 12) / 6.6), nm = r.name.length > maxCh ? r.name.slice(0, maxCh - 1) + '…' : r.name;
        svg += `<text x="${r.x + 7}" y="${r.y + 17}" class="big">${esc(nm)}</text><text x="${r.x + 7}" y="${r.y + 31}">${fmtBytes(r.size)}${delta != null && Math.abs(delta) > 1e9 ? ` · ${delta > 0 ? '+' : '−'}${fmtBytes(Math.abs(delta))}` : ''}</text>`;
      }
    });
    el.innerHTML = svg + '</svg>';
    el.querySelectorAll('rect').forEach((rc) => {
      const r = rects[+rc.dataset.i];
      rc.addEventListener('mousemove', (ev) => {
        const delta = prev[r.path] != null ? r.size - prev[r.path] : null;
        showTip(`<h4>${esc(r.other ? r.name : r.path)}</h4><table><tr><td>Size</td><td>${fmtBytes(r.size, 2)}</td></tr>
          <tr><td>Share of ${esc(S.labels[S.spaceTier])}</td><td>${(r.size / tier.total * 100).toFixed(1)}%</td></tr>
          <tr><td>Share of this folder</td><td>${(r.size / node.size * 100).toFixed(1)}%</td></tr>
          ${delta != null ? `<tr><td>Since last scan</td><td class="${delta > 0 ? 'up' : 'down'}">${delta >= 0 ? '+' : '−'}${fmtBytes(Math.abs(delta))}</td></tr>` : ''}
          </table>${r.children && r.children.length ? '<div class="note">Click to open</div>' : ''}`, ev);
      });
      rc.addEventListener('mouseleave', hideTip);
      rc.addEventListener('click', () => { if (r.children && r.children.length) { S.spacePath.push(r.name); hideTip(); renderSpace(); } });
    });
  }
  // top growers across the tier (paths present in both scans)
  const cur = {};
  (function walk(n, d) { if (d > 0 && !n.other) cur[n.path] = n.size; if (d < 2) (n.children || []).forEach((c) => walk(c, d + 1)); })(tier.tree, 0);
  const deltas = Object.keys(cur).filter((p) => prev[p] != null).map((p) => [p, cur[p] - prev[p]]).filter(([, d]) => Math.abs(d) >= 1e8);
  deltas.sort((a, b) => b[1] - a[1]);
  const root = tier.root.replace(/\/$/, '');
  const short = (p) => p.startsWith(root + '/') ? p.slice(root.length + 1) : p;
  const biggest = (tier.tree.children || []).filter((c) => !c.other).slice(0, 6);
  $('growers').innerHTML = `<h3>Largest folders</h3><ul>${biggest.map((c) => `<li><span>${esc(c.name)}</span><b>${fmtBytes(c.size)}</b></li>`).join('')}</ul>` +
    `<h3 style="margin-top:14px">Changed since last scan</h3>` +
    (sp.previous_at ? (deltas.length ? `<ul>${deltas.slice(0, 6).map(([p, d]) => `<li><span title="${esc(p)}">${esc(short(p))}</span><b class="${d > 0 ? 'up' : 'down'}">${d > 0 ? '+' : '−'}${fmtBytes(Math.abs(d))}</b></li>`).join('')}</ul>` :
      '<div class="note">Nothing changed by more than 100 MB.</div>') + `<div class="note" style="margin-top:4px">Compared with ${fmtDate(sp.previous_at)} ${fmtTime(sp.previous_at)}</div>` :
      '<div class="note">Appears after the second scan.</div>');
}

// ------------------------------------------------------------------ retention timeline
function renderRetention() {
  const ov = S.ov; if (!ov) return;
  const el = $('ret'), snaps = ov.snapshots, ret = ov.retention || {};
  if (!snaps.length) { el.innerHTML = '<div class="empty">No snapshots on Silver yet.</div>'; return; }
  const simple = (ret.mode || 'simple') === 'simple', keep = +(ret.keep_days || 30);
  $('ret-sub').textContent = simple ?
    `Each bar runs from when a snapshot was taken to when the ${keep}-day policy removes it. Pinned snapshots are kept until you unpin them. If Silver drops below ${ret.min_free_pct ?? 10}% free, the oldest go sooner.` :
    'Tiered policy: daily snapshots for a week, Sundays for a month, the 1st of each month for a year. Pinned snapshots are kept until you unpin them.';
  const now = Date.now(), W = el.clientWidth || 1000, L = 150, R = 20, row = 15;
  const starts = snaps.map((s) => new Date(s.start).getTime());
  const x0 = Math.min(...starts, now - keep * 864e5) - 864e5, x1 = now + (simple ? keep : 30) * 864e5;
  const x = (t) => L + (t - x0) / (x1 - x0) * (W - L - R);
  const shown = snaps.slice(-40), H = shown.length * row + 34;
  let svg = `<svg width="${W}" height="${H}" role="img" aria-label="Snapshot ages and planned removal dates">`;
  for (let t = Math.ceil(x0 / (7 * 864e5)) * 7 * 864e5; t < x1; t += 7 * 864e5) {
    svg += `<line x1="${x(t)}" x2="${x(t)}" y1="0" y2="${H - 22}" stroke="var(--grid)"/><text x="${x(t)}" y="${H - 6}" text-anchor="middle">${fmtDate(t)}</text>`;
  }
  svg += `<line x1="${x(now)}" x2="${x(now)}" y1="0" y2="${H - 22}" stroke="var(--text)" stroke-width="1.5"/><text x="${x(now)}" y="${H - 6}" text-anchor="middle" class="lbl" style="font-size:11px">Today</text>`;
  shown.forEach((s, i) => {
    const y = i * row + 6, t = new Date(s.start).getTime(), st = STATUS[s.status] || STATUS.critical;
    const exp = s.pinned ? x1 : simple ? t + keep * 864e5 : null;
    const col = s.pre_restore ? 'var(--t-gold)' : 'var(--t-platinum)';
    if (exp) svg += `<rect x="${x(t)}" y="${y + 2}" width="${Math.max(2, x(exp) - x(t))}" height="${row - 6}" rx="3" fill="${col}" opacity="${s.pinned ? .9 : .45}"/>`;
    if (s.pinned) svg += `<text x="${x1 - 4}" y="${y + row - 5}" text-anchor="end" style="fill:#fff;font-weight:600;font-size:10px">pinned</text>`;
    svg += `<circle cx="${x(t)}" cy="${y + row / 2 - 1}" r="4" fill="${statusColor(s.status)}" stroke="var(--card)" stroke-width="1.5"/>
      <text x="${L - 8}" y="${y + row - 5}" text-anchor="end" style="${s.latest ? 'fill:var(--text);font-weight:600' : ''}">${esc(s.pre_restore ? 'pre-restore ' + fmtDate(t) : fmtDate(t, { month: 'short', day: 'numeric', year: 'numeric' }))}${s.latest ? ' (latest)' : ''}</text>
      <rect class="rhit" data-i="${i}" x="0" y="${y}" width="${W}" height="${row}" fill="transparent"/>`;
  });
  el.innerHTML = svg + '</svg>' + `<div class="legend"><span><i style="background:var(--t-platinum);opacity:.45"></i>Nightly snapshot</span><span><i style="background:var(--t-gold);opacity:.45"></i>Safety snapshot taken before a restore</span><span><i style="background:var(--t-platinum)"></i>Pinned</span></div>`;
  el.querySelectorAll('.rhit').forEach((r) => {
    r.addEventListener('mousemove', (ev) => {
      const s = shown[+r.dataset.i], st = STATUS[s.status] || STATUS.critical, t = new Date(s.start).getTime();
      const left = simple && !s.pinned ? Math.ceil((t + keep * 864e5 - now) / 864e5) : null;
      showTip(`<h4>${esc(s.name)}</h4>${st.icon} ${st.label}<br>` + (s.pinned ? 'Pinned: kept until unpinned' : left != null ? `Removed in about ${left} day${left === 1 ? '' : 's'} (${fmtDate(t + keep * 864e5)})` : 'Kept per tiered policy') +
        (s.duration_s ? `<br>Took ${fmtDur(s.duration_s)}` : ''), ev);
    });
    r.addEventListener('mouseleave', hideTip);
  });
}

// ------------------------------------------------------------------ polling
let liveFails = 0;
async function pollLive() {
  try {
    const since = S.live.length ? S.live[S.live.length - 1].t : 0;
    const d = await api(`/api/insights/live?since=${since}&window=1800`);
    S.labels = { ...S.labels, ...d.labels }; S.temps = d.temps;
    S.live.push(...d.points);
    const cut = d.now - 1800; while (S.live.length && S.live[0].t < cut) S.live.shift();
    S.lastLive = Date.now(); liveFails = 0;
    $('live-ind').classList.remove('stale'); $('live-txt').textContent = 'Live';
    if (S.win <= 1800) renderLive();
    renderTiers();
  } catch (e) {
    if (++liveFails > 2) { $('live-ind').classList.add('stale'); $('live-txt').textContent = 'Disconnected, retrying…'; }
  }
}
async function pollHist() {
  if (S.win <= 1800) return;
  const win = S.win;
  try {
    const d = await api(`/api/insights/io-history?window=${win}`);
    if (win !== S.win) return;
    S.labels = { ...S.labels, ...d.labels };
    S.hist = { ...d, win };
    renderLive();
  } catch (e) { console.error(e); }
}
async function pollOverview() {
  try { S.ov = await api('/api/insights/overview'); for (const t of S.ov.tiers) S.labels[t.name] = t.label; renderStrip(); renderTiers(); renderCapacity(); renderBackups(); renderSpace(); renderRetention(); }
  catch (e) { console.error(e); }
}
async function pollJob() {
  try { S.job = await api('/api/insights/job'); renderStrip(); } catch (e) { /* keep last */ }
}
function every(fn, ms) { fn(); return setInterval(() => { if (!document.hidden) fn(); }, ms); }

$('win-ctrl').querySelectorAll('button').forEach((b) => b.onclick = () => {
  S.win = +b.dataset.w; $('win-ctrl').querySelectorAll('button').forEach((x) => x.classList.toggle('on', x === b));
  renderLive(); pollHist();
});
$('cap-ctrl').querySelectorAll('button').forEach((b) => b.onclick = () => {
  S.capDays = +b.dataset.d; $('cap-ctrl').querySelectorAll('button').forEach((x) => x.classList.toggle('on', x === b)); renderCapacity();
});
$('scan-btn').onclick = async () => {
  $('scan-btn').disabled = true;
  try { await api('/api/insights/scan', { method: 'POST' }); } catch (e) { /* already running */ }
  setTimeout(pollOverview, 800);
};
let rz; addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(() => { renderLive(); renderTiers(); renderCapacity(); renderBackups(); renderSpace(); renderRetention(); }, 150); });
document.addEventListener('visibilitychange', () => { if (!document.hidden) { pollLive(); pollHist(); pollOverview(); pollJob(); } });

every(pollOverview, 60000);
every(pollLive, 2000);
every(pollHist, 60000);
every(pollJob, 5000);
