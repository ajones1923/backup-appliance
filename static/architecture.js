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
// fio, Dec 13, 2026, mean of 5 rounds (bench/storage-tier-bench.sh). Values in bytes/s, IOPS and seconds.
const TIERS = [
  { key: 'platinum', name: 'Platinum', role: 'Live Data, Fastest', icon: 'cpu', api: 'Platinum',
    hw: 'Samsung 4 TB NVMe, internal', link: 'PCIe, inside the Spark', 
    perf: { read: 13.2e9, write: 3.8e9, iops: 1.46e6, lat: 211e-6 } },
  { key: 'gold', name: 'Gold', role: 'Live Data, Portable', icon: 'hard-drive', api: 'Gold',
    hw: 'Micron X10 Pro 4 TB SSD', link: 'USB-C, 20 Gbps', 
    perf: { read: 1.47e9, write: 1.31e9, iops: 53e3, lat: 162e-6 } },
  { key: 'silver', name: 'Silver', role: 'Nightly Backup, 30 Nights', icon: 'server', api: null,
    hw: 'Seagate 8 TB HDD', link: 'USB, 5 Gbps', mount: 'The backup drive, mounted by UUID',
    perf: { read: 198e6, write: 176e6, iops: 341, lat: 8.6e-3 } },
  { key: 'copper', name: 'Copper', role: 'Encrypted Offsite Copy', icon: 'cloud', api: null, designed: true,
    hw: 'Google Drive, 5 TB plan', link: 'Internet, restic encryption', mount: 'rclone remote "copper"' },
];

function fmtBytes(n) {
  const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0;
  while (n >= 1000 && i < u.length - 1) { n /= 1000; i++; }
  return `${n >= 100 || i === 0 ? Math.round(n) : n.toFixed(n >= 10 ? 1 : 2)} ${u[i]}`;
}
const fmtRate = (n) => `${fmtBytes(n)}/s`;
function fmtIops(n) { return n >= 1e6 ? `${(n / 1e6).toFixed(2)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}K` : String(Math.round(n)); }
function fmtLat(s) { return s >= 1e-3 ? `${(s * 1e3).toFixed(1)} ms` : `${Math.round(s * 1e6)} µs`; }

function renderTiers(cap) {
  $('arch-tiers').innerHTML = TIERS.map((t) => {
    const c = cap[t.key];
    const capHtml = c
      ? `<div class="cap"><span>${esc(fmtBytes(c.used))} of ${esc(fmtBytes(c.total))} used · ${Math.round(c.used / c.total * 100)}%</span>
         <div class="trk"><div style="width:${Math.min(100, c.used / c.total * 100).toFixed(1)}%"></div></div></div>`
      : t.designed ? '' : '<div class="cap"><span>Capacity unavailable (drive not mounted?)</span></div>';
    const body = t.perf
      ? `<div class="metrics">
           <div><b>${fmtRate(t.perf.read)}</b><span>Sequential Read</span></div>
           <div><b>${fmtRate(t.perf.write)}</b><span>Sequential Write</span></div>
           <div><b>${fmtIops(t.perf.iops)}</b><span>Random 4K Read IOPS</span></div>
           <div><b>${fmtLat(t.perf.lat)}</b><span>Read Latency, QD1</span></div></div>`
      : `<div class="plan">Built and scheduled hourly; waiting on a one-time Google sign-in. Everything is encrypted on this box before upload, so Google never sees file names or contents.</div>`;
    return `<section class="card atier" style="${tierVars(t.key)}">
      <div class="hd"><div class="badge">${icon(t.icon)}</div>
        <div><h3>${esc(t.name)}</h3><div class="role">${esc(t.role)}</div></div>
        ${t.designed ? '<span class="tag">Designed</span>' : ''}</div>
      <dl><dt>Hardware</dt><dd>${esc(t.hw)}</dd><dt>Link</dt><dd>${esc(t.link)}</dd><dt>Location</dt><dd>${esc((c && c.path) || t.mount || '—')}</dd></dl>
      ${capHtml}${body}</section>`;
  }).join('');
}

async function getJSON(path) {
  try { const r = await fetch(path, { credentials: 'same-origin' }); return r.ok ? r.json() : null; } catch { return null; }
}
async function loadCapacity() {
  const [tiers, silver] = await Promise.all([getJSON('/api/tiers'), getJSON('/api/disk')]);
  const cap = {};
  for (const t of tiers || []) if (t.available && t.total) cap[t.name] = { used: t.used, total: t.total, path: t.path };
  if (silver && silver.total) cap.silver = { used: silver.used, total: silver.total };
  renderTiers(cap);
}
renderTiers({});
loadCapacity();
setInterval(loadCapacity, 60000);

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
  const rows = TIERS.filter((t) => t.perf);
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
  $('inuse').innerHTML = [
    ['gold', '1.6 TB in 52 min', 'Platinum to Gold move over 20 Gbps USB-C, about 510 MB/s with millions of files.'],
    ['silver', 'About 56 MB/s', 'First full copy to Silver. Small files keep a hard drive well below its 176 MB/s sequential write.'],
    ['silver', 'About 2.4 TB', 'One full copy of Platinum and Gold, about 30% of Silver. Later nights add only what changed.'],
  ].map(([t, b, s]) => `<div style="${tierVars(t)}"><b>${esc(b)}</b><span>${esc(s)}</span></div>`).join('');
}
renderPerf();

// ---------- logical layers (top of the list = top of the stack) ----------
const C = (tier, ic, title, sub) => ({ tier, ic, title, sub });
const LAYERS = [
  ['Access', [C('app', 'app-window', 'Backup Manager', 'Port 8580: browse, restore'),
    C('app', 'chart-line', 'Storage Insights', 'Live I/O, capacity, space map'),
    C('app', 'terminal', 'Command Line', 'backup.sh --check, recover.sh'),
    C('app', 'lock', 'Request Guard', 'Localhost or token, host allowlist')]],
  ['Schedule', [C('other', 'database', 'Database Dumps', '01:30, before the backup'),
    C('app', 'calendar-clock', 'Nightly Snapshot', '02:00, every tier'),
    C('copper', 'cloud', 'Copper Upload', 'Hourly check, runs when due'),
    C('app', 'list-checks', 'DR Drill', 'Monthly restore test')]],
  ['Engine', [C('app', 'copy', 'backup.sh', 'rsync --link-dest'),
    C('app', 'layers', 'tiers.py', 'Tiers, change maps'),
    C('app', 'history', 'retention.py', 'Space guard, 30 days'),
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
  ['Storage Tiers', [C('platinum', 'cpu', 'Platinum: Internal NVMe', 'Live data · 13.2 GB/s read'),
    C('gold', 'hard-drive', 'Gold: Micron X10 SSD', 'Live data · 1.47 GB/s read'),
    C('silver', 'server', 'Silver: Seagate 8 TB HDD', '30 nights · 198 MB/s read'),
    C('copper', 'cloud', 'Copper: Google Drive', 'Encrypted offsite · designed')], true],
  ['Runtime', [C('other', 'cpu', 'NVIDIA DGX OS', 'Ubuntu 24.04, Arm64'),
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
