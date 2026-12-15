// Physical and Logical page: the three architecture diagrams, the four tiers with live capacity,
// measured performance, and the logical layers as native, searchable HTML.
'use strict';

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const icon = (name) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${(window.ARCH_ICONS || {})[name] || ''}</svg>`;
const tierVars = (t) => `--tc:var(--a-${t});--tbg:var(--a-${t}-bg)`;

// ---------- diagrams ----------
const VIEWS = {
  physical: { alt: 'Backup Appliance physical architecture',
    sub: 'One NVIDIA DGX Spark, three storage tiers, one encrypted offsite copy: the hardware, how each drive connects, and what each one measured.' },
  logical: { alt: 'Backup Appliance logical architecture',
    sub: 'Seven layers, four tiers, one rule: never make things worse. The software, from the web portal down to the runtime, with Observe and Recover alongside.' },
  combined: { alt: 'Backup Appliance physical and logical architecture',
    sub: 'From live data to a nightly snapshot and an encrypted offsite copy: the data flow on top, the hardware and real transfer rates below.' },
};
function showView(v) {
  if (!VIEWS[v]) v = 'physical';
  const src = `/architecture/diagram/${v}.png`;
  $('diagram').src = src; $('diagram').alt = VIEWS[v].alt;
  $('diagram-link').href = src; $('btn-full').href = src;
  $('btn-dl').href = src; $('btn-dl').download = `backup-appliance-${v}.png`;
  $('view-sub').textContent = VIEWS[v].sub;
  document.querySelectorAll('#view-ctrl button').forEach((b) => {
    const on = b.dataset.v === v; b.classList.toggle('on', on); b.setAttribute('aria-selected', on);
  });
  if (location.hash !== `#${v}`) history.replaceState(null, '', `#${v}`);
}
document.querySelectorAll('#view-ctrl button').forEach((b) => b.addEventListener('click', () => showView(b.dataset.v)));
$('diagram').addEventListener('error', () => {
  $('diagram-link').hidden = true; $('diagram-missing').hidden = false;
  document.querySelector('.diagram-actions').hidden = true;
});
$('diagram').addEventListener('load', () => {
  $('diagram-link').hidden = false; $('diagram-missing').hidden = true;
  document.querySelector('.diagram-actions').hidden = false;
});
showView(location.hash.slice(1));

// ---------- tiers ----------
// Generic roles only. This machine's hardware, links and measured speeds come from
// /api/architecture (config.json and the local site/architecture.json), never from the repo.
const TIERS = [
  { key: 'platinum', name: 'Platinum', role: 'Live Data, Fastest', icon: 'cpu', hw: 'Internal drive', link: 'Inside the machine' },
  { key: 'gold', name: 'Gold', role: 'Live Data, Portable', icon: 'hard-drive', hw: 'External SSD', link: 'USB' },
  { key: 'silver', name: 'Silver', role: 'Nightly Backup', icon: 'server', hw: 'Backup drive', link: 'USB', mount: 'The backup drive' },
  { key: 'copper', name: 'Copper', role: 'Encrypted Offsite Copy', icon: 'cloud', hw: 'Google Drive', link: 'Internet, restic encryption', mount: 'rclone remote "copper"', offsite: true },
];
let SITE = { tiers: {}, measured: [] };
const tierOf = (key) => Object.assign({}, TIERS.find((t) => t.key === key), (SITE.tiers || {})[key] || {});

function fmtBytes(n) {
  const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0;
  while (n >= 1000 && i < u.length - 1) { n /= 1000; i++; }
  return `${n >= 100 || i === 0 ? Math.round(n) : n.toFixed(n >= 10 ? 1 : 2)} ${u[i]}`;
}
const fmtRate = (n) => `${fmtBytes(n)}/s`;
function fmtIops(n) { return n >= 1e6 ? `${(n / 1e6).toFixed(2)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}K` : String(Math.round(n)); }
function fmtLat(s) { return s >= 1e-3 ? `${(s * 1e3).toFixed(1)} ms` : `${Math.round(s * 1e6)} µs`; }

function renderTiers(cap) {
  $('arch-tiers').innerHTML = TIERS.map((base) => {
    const t = tierOf(base.key), c = cap[t.key];
    const capHtml = c
      ? `<div class="cap"><span>${esc(fmtBytes(c.used))} of ${esc(fmtBytes(c.total))} used · ${Math.round(c.used / c.total * 100)}%</span>
         <div class="trk"><div style="width:${Math.min(100, c.used / c.total * 100).toFixed(1)}%"></div></div></div>`
      : t.offsite ? '' : '<div class="cap"><span>Capacity unavailable (drive not mounted?)</span></div>';
    const body = t.perf
      ? `<div class="metrics">
           <div><b>${fmtRate(t.perf.read)}</b><span>Sequential Read</span></div>
           <div><b>${fmtRate(t.perf.write)}</b><span>Sequential Write</span></div>
           <div><b>${fmtIops(t.perf.iops)}</b><span>Random 4K Read IOPS</span></div>
           <div><b>${fmtLat(t.perf.lat)}</b><span>Read Latency, QD1</span></div></div>`
      : t.offsite ? `<div class="plan">${esc(t.note || 'Encrypted on this machine before upload, so the provider never sees file names or contents.')}</div>`
      : '<div class="plan">No measured speeds on this machine. See site/architecture.json in the docs.</div>';
    return `<section class="card atier" style="${tierVars(t.key)}">
      <div class="hd"><div class="badge">${icon(t.icon)}</div>
        <div><h3>${esc(t.name)}</h3><div class="role">${esc(t.role)}</div></div>
        ${t.status ? `<span class="tag">${esc(t.status)}</span>` : ''}</div>
      <dl><dt>Hardware</dt><dd>${esc(t.hw)}</dd><dt>Link</dt><dd>${esc(t.link)}</dd><dt>Location</dt><dd>${esc((c && c.path) || t.mount || '—')}</dd></dl>
      ${capHtml}${body}</section>`;
  }).join('');
}

async function getJSON(path) {
  try { const r = await fetch(path, { credentials: 'same-origin' }); return r.ok ? r.json() : null; } catch { return null; }
}
const DEVICE = {};
async function loadCapacity() {
  const [tiers, silver] = await Promise.all([getJSON('/api/tiers'), getJSON('/api/disk')]);
  const cap = {};
  for (const t of tiers || []) {
    if (t.device) DEVICE[t.name] = t.device;
    if (t.available && t.total) cap[t.name] = { used: t.used, total: t.total, path: t.path };
  }
  if (silver && silver.total) cap.silver = { used: silver.used, total: silver.total };
  renderTiers(cap);
}

// ---------- performance (log-scale bars) ----------
const PANELS = [
  { k: 'read', title: 'Sequential Read', hint: 'Higher is better', fmt: fmtRate, lo: 1e8, hi: 1e11, ticks: ['100 MB/s', '1 GB/s', '10 GB/s', '100 GB/s'] },
  { k: 'write', title: 'Sequential Write', hint: 'Higher is better', fmt: fmtRate, lo: 1e8, hi: 1e10, ticks: ['100 MB/s', '1 GB/s', '10 GB/s'] },
  { k: 'iops', title: 'Random 4K Read', hint: 'IOPS, higher is better', fmt: fmtIops, lo: 1e2, hi: 1e7, ticks: ['100', '1K', '10K', '100K', '1M', '10M'] },
  { k: 'lat', title: 'Read Latency', hint: 'One 4 KB request, lower is better', fmt: fmtLat, lo: 1e-4, hi: 1e-1, lower: true, ticks: ['100 µs', '1 ms', '10 ms', '100 ms'] },
];
const tip = $('tip');
function showTip(e, html) { tip.innerHTML = html; tip.style.display = 'block';
  tip.style.left = `${Math.min(e.clientX + 14, innerWidth - 260)}px`; tip.style.top = `${e.clientY + 14}px`; }
function renderPerf() {
  const rows = TIERS.map((t) => tierOf(t.key)).filter((t) => t.perf);
  $('perf-card').hidden = !rows.length;
  if (!rows.length) return;
  $('perf-sub').textContent = `${SITE.benchmark ? `${SITE.benchmark}. ` : ''}Log scale: each grid line is 10 times the one before it. Hover a bar for the exact value.`;
  $('perf').innerHTML = PANELS.map((p) => {
    const W = 300, rowH = 30, top = 6, left = 70, right = 66, H = top + rows.length * rowH + 20;
    const span = Math.log10(p.hi) - Math.log10(p.lo);
    const x = (v) => left + (Math.log10(Math.max(v, p.lo)) - Math.log10(p.lo)) / span * (W - left - right);
    let grid = '';
  for (let i = 0, d = Math.log10(p.lo); d <= Math.log10(p.hi) + 1e-9; i++, d++) {
      const gx = x(10 ** d);
      grid += `<line x1="${gx}" x2="${gx}" y1="${top - 2}" y2="${top + rows.length * rowH}"/>`;
      grid += `<text x="${gx}" y="${H - 4}" text-anchor="middle" font-size="10">${esc(p.ticks[i])}</text>`;
    }
    const bars = rows.map((t, i) => {
      const y = top + i * rowH + 6, v = t.perf[p.k], bx = x(v);
      return `<g data-t="${t.key}" data-v="${esc(p.fmt(v))}" class="bar">
        <text x="${left - 8}" y="${y + 13}" text-anchor="end" class="lbl" font-size="11.5">${t.name}</text>
        <rect x="${left}" y="${y}" width="${Math.max(2, bx - left)}" height="18" rx="4" fill="var(--a-${t.key})"/>
        <text x="${bx + 6}" y="${y + 13}" class="val" font-size="11.5">${esc(p.fmt(v))}</text></g>`;
    }).join('');
    const vals = rows.map((t) => t.perf[p.k]);
    const ratio = p.lower ? Math.max(...vals) / Math.min(...vals) : Math.max(...vals) / Math.min(...vals);
    const best = rows[vals.indexOf(p.lower ? Math.min(...vals) : Math.max(...vals))].name;
    return `<div><h4>${p.title}</h4><div class="hint">${p.hint}</div>
      <svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="${esc(p.title)} by tier"><g class="grid">${grid}</g>${bars}</svg>
      <div class="ratio"><b>${best}</b> leads; the spread is <b>${Math.round(ratio).toLocaleString()}×</b> fastest to slowest.</div></div>`;
  }).join('');
  $('perf').querySelectorAll('.bar').forEach((g) => {
    g.addEventListener('mousemove', (e) => {
      const p = g.closest('div').querySelector('h4').textContent;
      showTip(e, `<h4>${esc(p)}</h4><span class="sw" style="background:var(--a-${g.dataset.t})"></span>${esc(g.dataset.t[0].toUpperCase() + g.dataset.t.slice(1))}: <b>${g.dataset.v}</b>`);
    });
    g.addEventListener('mouseleave', () => { tip.style.display = 'none'; });
  });
  const m = SITE.measured || [];
  $('inuse-wrap').hidden = !m.length;
  $('inuse').innerHTML = m.map(([t, b, s]) => `<div style="${tierVars(t)}"><b>${esc(b)}</b><span>${esc(s)}</span></div>`).join('');
}
// ---------- logical layers (top of the list = top of the stack) ----------
const C = (tier, ic, title, sub) => ({ tier, ic, title, sub });
function renderLayers() {
const sched = SITE.schedule || {}, keep = SITE.keep_days;
const when = sched.time ? `${sched.time}${sched.enabled === false ? ' (paused)' : ''}, every tier` : 'On your schedule, every tier';
const readOf = (k) => { const t = tierOf(k); return t.perf ? ` · ${fmtRate(t.perf.read)} read` : ''; };
const LAYERS = [
  ['Access', [C('app', 'app-window', 'Backup Manager', 'Port 8580: browse, restore'),
    C('app', 'chart-line', 'Storage Insights', 'Live I/O, capacity, space map'),
    C('app', 'terminal', 'Command Line', 'backup.sh --check, recover.sh'),
    C('app', 'lock', 'Request Guard', 'Localhost or token, host allowlist')]],
  ['Schedule', [C('other', 'database', 'Your Pre-Backup Jobs', 'Database dumps, before the backup'),
    C('app', 'calendar-clock', 'Nightly Snapshot', when),
    C('copper', 'cloud', 'Copper Upload', 'Hourly check, runs when due'),
    C('app', 'list-checks', 'DR Drill', 'Monthly restore test')]],
  ['Engine', [C('app', 'copy', 'backup.sh', 'rsync --link-dest'),
    C('app', 'layers', 'tiers.py', 'Tiers, change maps'),
    C('app', 'history', 'retention.py', keep ? `Space guard, ${keep} days` : 'Age policy and space guard'),
    C('copper', 'key-round', 'copper.sh', 'restic over rclone'),
    C('app', 'bell', 'notify.py', 'Email and webhook')]],
  ['Safety Guarantees', [C('app', 'shield-check', 'Atomic Snapshots', 'Hidden until complete'),
    C('app', 'lock', 'One Drive Lock', 'No overlapping jobs'),
    C('app', 'undo-2', 'Safety Snapshot', 'Before every restore'),
    C('app', 'list-checks', 'Config Validation', 'Before every run'),
    C('app', 'hard-drive', 'Unplugged Drive', 'Skipped, never emptied')]],
  ['On the Backup Drive', [C('silver', 'folder-tree', 'One Folder per Night', 'A complete, browsable copy'),
    C('silver', 'link', 'Hard Links', 'Unchanged files cost no space'),
    C('silver', 'file-text', '_system/', 'Crontab, mounts, services'),
    C('silver', 'archive', 'recover.sh + Guide', 'At the top of the drive')]],
  ['Storage Tiers', [C('platinum', 'cpu', `Platinum: ${tierOf('platinum').hw}`, `Live data${readOf('platinum')}`),
    C('gold', 'hard-drive', `Gold: ${tierOf('gold').hw}`, `Live data${readOf('gold')}`),
    C('silver', 'server', `Silver: ${tierOf('silver').hw}`, `${keep ? `${keep} nights` : 'Nightly snapshots'}${readOf('silver')}`),
    C('copper', 'cloud', `Copper: ${tierOf('copper').hw}`, `Encrypted offsite${tierOf('copper').status ? ` · ${tierOf('copper').status.toLowerCase()}` : ''}`)], true],
  ['Runtime', [C('other', 'cpu', 'Ubuntu / NVIDIA DGX OS', 'Arm64 or x86-64'),
    C('other', 'code', 'Python 3, FastAPI', 'No build step'),
    C('other', 'server', 'systemd + cron', 'User service, no root'),
    C('other', 'workflow', 'rsync, restic, rclone', 'Standard Linux tools')]],
];
const SIDE = [
  ['Observe', [C('app', 'bell', 'Notifications', 'Only when something fails'),
    C('app', 'file-text', 'Logs and Change Maps', 'What changed, every night'),
    C('app', 'list-checks', 'DR Drill Report', 'Restorable, not just present')]],
  ['Recover', [C('app', 'search', 'Browse and Download', 'Any file, any night'),
    C('app', 'undo-2', 'Restore', 'Whole tier or chosen files'),
    C('app', 'server', 'New DGX Spark', 'recover.sh, from the drive'),
    C('copper', 'key-round', 'From Copper', 'restic + the Copper password')]],
];
const card = (c) => `<div class="ic" style="${tierVars(c.tier)}">${icon(c.ic)}<div><b>${esc(c.title)}</b><span>${esc(c.sub)}</span></div></div>`;
$('layers').innerHTML = LAYERS.map(([name, cards, hero]) =>
  `<div class="lrow${hero ? ' hero' : ''}"><h4>${esc(name)}</h4><div class="cards">${cards.map(card).join('')}</div></div>`).join('')
  + `<div class="key">${[['app', 'Backup Appliance'], ['platinum', 'Platinum'], ['gold', 'Gold'], ['silver', 'Silver'], ['copper', 'Copper'], ['other', 'Open-Source Tools']]
    .map(([t, l]) => `<span style="${tierVars(t)}"><i></i>${l}</span>`).join('')}</div>`;
$('side').innerHTML = SIDE.map(([name, cards]) => `<div class="side-col"><h4>${name}</h4>${cards.map(card).join('')}</div>`).join('');
}

// ---------- load ----------
async function loadSite() {
  SITE = (await getJSON('/api/architecture')) || SITE;
  for (const [k, d] of Object.entries(DEVICE)) if (!((SITE.tiers || {})[k] || {}).hw) (SITE.tiers[k] = SITE.tiers[k] || {}).hw = d;
  if (SITE.backup_label && !((SITE.tiers || {}).silver || {}).hw) (SITE.tiers.silver = SITE.tiers.silver || {}).hw = SITE.backup_label;
  $('foot').textContent = SITE.benchmark ? `Speeds: ${SITE.benchmark}.` : '';
  renderPerf(); renderLayers();
}
(async () => { await loadCapacity(); await loadSite(); await loadCapacity(); })();
setInterval(loadCapacity, 60000);
