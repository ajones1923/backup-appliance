let pollInterval = null;
let pendingAction = null;
let activeEventSource = null;
let logOpen = false;
let snapshotList = [];
let offsiteConfigured = false;

// Dark mode
function toggleDark() {
  document.body.classList.toggle('dark');
  const isDark = document.body.classList.contains('dark');
  localStorage.setItem('dark', isDark ? '1' : '0');
  document.getElementById('btn-dark').innerHTML = isDark ? '&#9788;' : '&#9789;';
}
if (localStorage.getItem('dark') === '1') {
  document.body.classList.add('dark');
  document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('btn-dark').innerHTML = '&#9788;';
  });
}

function chartColors() {
  const dark = document.body.classList.contains('dark');
  return { grid: dark ? '#334155' : '#e2e8f0', label: dark ? '#94a3b8' : '#64748b' };
}

async function api(path, opts = {}) {
  // X-Backup-Portal: the server refuses state-changing requests without it, which a page
  // on another site cannot add (cross-site request forgery protection).
  const headers = new Headers(opts.headers || {});
  headers.set('X-Backup-Portal', '1');
  const res = await fetch(path, { ...opts, headers, credentials: 'same-origin' });
  if (!res.ok && res.status !== 202) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || 'Request failed');
  }
  return res.json();
}

// Escape text before injecting into innerHTML. Backed-up file paths and names
// are attacker-controllable (anything inside the repos being backed up), so
// every such string must pass through here.
function escapeHtml(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

function formatElapsed(seconds) {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}h ${m}m ${s}s`;
  return m > 0 ? `${m}m ${s}s` : `${s}s`;
}

function formatDate(iso) {
  return new Date(iso).toLocaleString('en-US', {
    month: 'short', day: 'numeric', year: 'numeric',
    hour: 'numeric', minute: '2-digit'
  });
}

function showToast(msg, type = 'success') {
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.className = `toast visible ${type}`;
  setTimeout(() => t.className = 'toast', 3000);
}

function humanBytes(b) {
  if (b < 1024) return b + ' B';
  if (b < 1048576) return (b / 1024).toFixed(1) + ' KB';
  if (b < 1073741824) return (b / 1048576).toFixed(1) + ' MB';
  if (b < 1099511627776) return (b / 1073741824).toFixed(1) + ' GB';
  return (b / 1099511627776).toFixed(1) + ' TB';
}

// --- Health ---
async function loadHealth() {
  try {
    const h = await api('/api/health');
    const el = document.getElementById('health-status');
    el.innerHTML = `<span class="status-dot ${h.status}"></span> ${h.drive_mounted ? 'Drive mounted' : 'Drive not mounted'}`;
  } catch { }
}

// --- Disk ---
async function loadDisk() {
  try {
    const d = await api('/api/disk');
    document.getElementById('disk-total').textContent = d.total_human;
    document.getElementById('disk-used').textContent = d.used_human;
    document.getElementById('disk-free').textContent = d.free_human;
    const bar = document.getElementById('disk-bar');
    bar.style.width = d.percent_used + '%';
    bar.className = 'progress-fill ' + (d.percent_used > 90 ? 'red' : d.percent_used > 70 ? 'amber' : 'green');
  } catch { }
}

// --- SMART ---
async function loadSmart() {
  try {
    const s = await api('/api/drive/smart');
    let html = '<div class="smart-grid">';
    if (s.health) {
      const cls = s.health === 'PASSED' ? 'smart-ok' : 'smart-bad';
      html += `<div class="smart-item"><div class="smart-label">Health</div><div class="smart-value ${cls}">${s.health}</div></div>`;
    }
    if (s.temperature_c !== undefined) {
      const cls = s.temperature_c > 55 ? 'smart-bad' : s.temperature_c > 45 ? 'smart-warn' : 'smart-ok';
      html += `<div class="smart-item"><div class="smart-label">Temperature</div><div class="smart-value ${cls}">${s.temperature_c}&deg;C</div></div>`;
    }
    if (s.power_on_hours !== undefined) {
      html += `<div class="smart-item"><div class="smart-label">Power-On Hours</div><div class="smart-value">${s.power_on_hours.toLocaleString()}</div></div>`;
    }
    if (s.reallocated_sectors !== undefined) {
      const cls = s.reallocated_sectors > 0 ? 'smart-warn' : 'smart-ok';
      html += `<div class="smart-item"><div class="smart-label">Reallocated Sectors</div><div class="smart-value ${cls}">${s.reallocated_sectors}</div></div>`;
    }
    if (s.model) {
      html += `<div class="smart-item"><div class="smart-label">Model</div><div class="smart-value" style="font-size:12px">${s.model}</div></div>`;
    }
    html += '</div>';
    document.getElementById('smart-section').innerHTML = html;
  } catch {
    document.getElementById('smart-section').innerHTML =
      '<div style="font-size:11px;color:var(--text-muted);margin-top:8px;font-style:italic">SMART monitoring not configured</div>';
  }
}

// --- Storage Trend ---
async function loadTrend() {
  try {
    const history = await api('/api/disk/history');
    if (!history || history.length < 2) {
      document.getElementById('trend-card').style.display = 'none';
      return;
    }
    document.getElementById('trend-card').style.display = 'block';
    drawTrendChart(history);
  } catch {
    document.getElementById('trend-card').style.display = 'none';
  }
}

function drawTrendChart(history) {
  const canvas = document.getElementById('trend-chart');
  const ctx = canvas.getContext('2d');
  const cc = chartColors();
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  canvas.width = rect.width * dpr;
  canvas.height = 160 * dpr;
  ctx.scale(dpr, dpr);
  const W = rect.width;
  const H = 160;
  const pad = { top: 10, right: 16, bottom: 28, left: 60 };
  const gW = W - pad.left - pad.right;
  const gH = H - pad.top - pad.bottom;

  ctx.clearRect(0, 0, W, H);

  const total = history[0].total;
  const usedVals = history.map(h => h.used);
  const times = history.map(h => new Date(h.timestamp).getTime());
  const minT = Math.min(...times);
  const maxT = Math.max(...times);
  const tRange = maxT - minT || 1;

  // Grid
  ctx.strokeStyle = cc.grid;
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const y = pad.top + (gH / 4) * i;
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(pad.left + gW, y);
    ctx.stroke();
  }

  // Y labels
  ctx.fillStyle = cc.label;
  ctx.font = '10px Inter, sans-serif';
  ctx.textAlign = 'right';
  for (let i = 0; i <= 4; i++) {
    const y = pad.top + (gH / 4) * i;
    const val = total * (1 - i / 4);
    ctx.fillText(humanBytes(val), pad.left - 6, y + 3);
  }

  // X labels
  ctx.textAlign = 'center';
  const xSteps = Math.min(6, history.length);
  for (let i = 0; i <= xSteps; i++) {
    const t = minT + (tRange / xSteps) * i;
    const x = pad.left + (gW / xSteps) * i;
    const d = new Date(t);
    ctx.fillText(`${d.getMonth()+1}/${d.getDate()}`, x, H - 4);
  }

  function xPos(t) { return pad.left + ((t - minT) / tRange) * gW; }
  function yPos(v) { return pad.top + gH - (v / total) * gH; }

  // Capacity line
  ctx.setLineDash([4, 4]);
  ctx.strokeStyle = '#ef4444';
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(pad.left, yPos(total));
  ctx.lineTo(pad.left + gW, yPos(total));
  ctx.stroke();
  ctx.setLineDash([]);

  // Usage line
  ctx.beginPath();
  ctx.moveTo(xPos(times[0]), yPos(usedVals[0]));
  for (let i = 1; i < usedVals.length; i++) {
    ctx.lineTo(xPos(times[i]), yPos(usedVals[i]));
  }
  ctx.strokeStyle = '#3b82f6';
  ctx.lineWidth = 2;
  ctx.stroke();

  // Fill under
  ctx.lineTo(xPos(times[times.length - 1]), pad.top + gH);
  ctx.lineTo(xPos(times[0]), pad.top + gH);
  ctx.closePath();
  ctx.fillStyle = 'rgba(59, 130, 246, 0.1)';
  ctx.fill();

  // Projection line
  if (history.length >= 2) {
    const first = usedVals[0];
    const last = usedVals[usedVals.length - 1];
    const growth = last - first;
    const elapsed = maxT - minT;
    if (growth > 0 && elapsed > 0) {
      const rate = growth / elapsed; // bytes per ms
      const remaining = total - last;
      const msToFull = remaining / rate;
      const fullDate = new Date(maxT + msToFull);
      // Draw projection
      ctx.setLineDash([6, 4]);
      ctx.strokeStyle = '#ef4444';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(xPos(maxT), yPos(last));
      const projX = Math.min(pad.left + gW, xPos(maxT + msToFull));
      ctx.lineTo(projX, yPos(total));
      ctx.stroke();
      ctx.setLineDash([]);
      document.getElementById('trend-info').textContent =
        `Estimated full: ${fullDate.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })} at current growth rate`;
    } else {
      document.getElementById('trend-info').textContent = 'Usage stable or decreasing';
    }
  }
}

// --- Silver free-space check ---
function renderSilverCapacity(c) {
  const box = document.getElementById('idle-silver-box');
  const detail = document.getElementById('idle-silver-detail');
  if (!c) { box.style.display = 'none'; detail.style.display = 'none'; return; }
  box.style.display = '';
  box.className = 'stat-box protection-' + ({ ok: 'green', warning: 'amber', critical: 'red' }[c.status] || 'green');
  document.getElementById('idle-silver').textContent = c.label;
  document.getElementById('idle-silver-sub').textContent = c.headroom <= 0 ? `Below the ${c.min_free_pct}% guard` :
    c.days_to_guard != null ? `${c.headroom_human} before pruning · ~${Math.round(c.days_to_guard)}d`
                            : `${c.headroom_human} before pruning`;
  box.title = `History kept: ${c.history_days} of ${c.keep_days} days (${c.snapshot_count} snapshots)` +
    (c.growth_per_day_human ? `\nRecent growth: ${c.growth_per_day_human}` : '');

  const pct = (b) => Math.max(0, Math.min(100, b / c.total * 100));
  const used = Math.max(0, 100 - c.free_pct), reserve = pct(c.reserve);  // used = not free (incl. any root-reserved blocks)
  const free = Math.max(0, 100 - used - reserve);
  const bar = document.getElementById('idle-silver-bar');
  bar.innerHTML = `<span class="seg-used" style="width:${used}%"></span>` +
    `<span class="seg-free" style="width:${free}%"></span>` +
    `<span class="seg-reserve" style="width:${Math.min(reserve, 100 - used)}%"></span>` +
    (c.full_copy > 0 ? `<span class="mark-full" style="left:calc(${pct(c.full_copy)}% - 1px)"></span>` : '');
  bar.setAttribute('aria-label', `Silver: ${c.free_pct}% free; a full copy of the sources needs ${c.full_copy_human} of ${c.usable_human} usable`);
  const srcs = c.sources.map(s => `${s.label} ${s.used_human}`).join(' + ');
  document.getElementById('idle-silver-legend').innerHTML =
    `<span><i style="background:var(--primary)"></i>Used ${escapeHtml(String(Math.round(used)))}%</span>` +
    `<span><i style="background:var(--warning);opacity:.7"></i>Kept free (${c.min_free_pct}% guard)</span>` +
    `<span><i style="background:var(--text);width:2px"></i>Full copy of sources (at most): ${escapeHtml(c.full_copy_human)}` +
    (srcs ? ` (${escapeHtml(srcs)})` : '') + `, ${c.full_copy_pct ?? '?'}% of usable</span>` +
    `<span>History: ${c.history_days} of ${c.keep_days} days</span>`;
  document.getElementById('idle-silver-issues').innerHTML =
    c.issues.map(i => `<li class="${i.level}">${escapeHtml(i.message)}</li>`).join('');
  detail.style.display = 'block';
}

// --- Idle Dashboard ---
async function loadIdleDashboard() {
  try {
    const d = await api('/api/dashboard');

    document.getElementById('idle-snapshots').textContent = d.total_snapshots;
    document.getElementById('idle-latest').textContent = d.latest_backup || 'None';
    document.getElementById('idle-source').textContent = d.source_size_human;
    if (d.tiers) {
      d.tiers.forEach(t => { TIER_PATHS[t.name] = `${t.label} — ${t.path}`; });
      const sub = document.getElementById('idle-source-sub');
      sub.textContent = d.tiers.map(t => t.available ? t.label : `${t.label} (unplugged)`).join(' + ');
      sub.title = d.tiers.map(t => `${t.label}: ${t.path}` + (t.used_human ? ` (${t.used_human} used)` : '')
        + (t.last_backup ? ` · last backup ${t.last_backup.status}` : '')).join('\n');
      sub.style.color = d.tiers.some(t => !t.available) ? 'var(--danger, #dc2626)' : '';
    }
    document.getElementById('idle-footprint').textContent = d.backup_footprint_human;
    document.getElementById('idle-footprint-sub').textContent = d.disk_percent + '% of drive';

    document.getElementById('idle-disk-used').textContent = d.disk_used_human;
    document.getElementById('idle-disk-pct').textContent = d.disk_percent + '% of ' + d.disk_total_human;
    document.getElementById('idle-disk-free').textContent = d.disk_free_human;

    // Next backup countdown
    if (d.next_backup) {
      const diffMs = new Date(d.next_backup) - new Date();
      const diffMins = Math.max(0, Math.round(diffMs / 60000));
      let rel;
      if (diffMins < 60) rel = 'in ' + diffMins + 'm';
      else if (diffMins < 1440) {
        const h = Math.floor(diffMins / 60), m = diffMins % 60;
        rel = m > 0 ? 'in ' + h + 'h ' + m + 'm' : 'in ' + h + 'h';
      } else rel = 'in ' + Math.floor(diffMins / 1440) + 'd';
      document.getElementById('idle-next').textContent = rel;
      document.getElementById('idle-next-sub').textContent = d.next_backup_human;
    } else {
      document.getElementById('idle-next').textContent = 'N/A';
      document.getElementById('idle-next-sub').textContent = d.schedule_enabled ? '' : 'Not scheduled';
    }

    // Protection status (color-coded)
    const protBox = document.getElementById('idle-protection-box');
    protBox.className = 'stat-box protection-' + d.protection_status;
    document.getElementById('idle-protection').textContent = d.protection_label;
    renderSilverCapacity(d.silver);
    document.getElementById('idle-protection-sub').textContent =
      d.latest_backup && d.latest_backup !== 'N/A' ? d.latest_backup : '';

    // Dedup savings
    if (d.dedup_ratio > 1) {
      document.getElementById('idle-dedup').style.display = 'block';
      document.getElementById('idle-dedup-ratio').textContent = d.dedup_ratio + 'x dedup ratio';
      document.getElementById('idle-dedup-detail').textContent =
        ' \u2014 ' + d.dedup_apparent_human + ' apparent across ' + d.dedup_snap_count + ' snapshots, ' + d.dedup_savings_human + ' saved via hard links';
    } else {
      document.getElementById('idle-dedup').style.display = 'none';
    }

    // Change activity chart
    if (d.change_series && d.change_series.length > 0) {
      drawIdleChart(d.change_series);
    }
  } catch(e) { /* idle dashboard is supplementary */ }
}

function drawIdleChart(series) {
  const canvas = document.getElementById('idle-chart');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const cc = chartColors();
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  if (rect.width === 0) return; // not visible yet
  canvas.width = rect.width * dpr;
  canvas.height = 180 * dpr;
  ctx.scale(dpr, dpr);
  const W = rect.width, H = 180;
  const pad = {top: 10, right: 16, bottom: 28, left: 60};
  const gW = W - pad.left - pad.right;
  const gH = H - pad.top - pad.bottom;

  ctx.clearRect(0, 0, W, H);

  if (!series || series.length === 0) {
    ctx.fillStyle = '#94a3b8';
    ctx.font = '13px Inter, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText('No change data available', W / 2, H / 2);
    return;
  }

  const maxVal = Math.max(...series.map(s => s.added + s.modified + s.deleted), 1);
  const barCount = series.length;
  const barGap = 4;
  const barWidth = Math.max(8, (gW / barCount) - barGap);
  const totalBarSpace = barCount * (barWidth + barGap) - barGap;
  const offsetX = pad.left + (gW - totalBarSpace) / 2;

  // Grid lines
  ctx.strokeStyle = cc.grid;
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const y = pad.top + (gH / 4) * i;
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(pad.left + gW, y);
    ctx.stroke();
  }

  // Y-axis labels
  ctx.fillStyle = cc.label;
  ctx.font = '10px Inter, sans-serif';
  ctx.textAlign = 'right';
  for (let i = 0; i <= 4; i++) {
    const y = pad.top + (gH / 4) * i;
    const val = maxVal * (1 - i / 4);
    ctx.fillText(maxVal >= 10000 ? (val / 1000).toFixed(0) + 'k' : val.toFixed(0), pad.left - 6, y + 3);
  }

  const colors = {added: '#22c55e', modified: '#3b82f6', deleted: '#ef4444'};

  // Stacked bars
  for (let i = 0; i < barCount; i++) {
    const s = series[i];
    const x = offsetX + i * (barWidth + barGap);
    let yBottom = pad.top + gH;

    for (const key of ['added', 'modified', 'deleted']) {
      const val = s[key];
      if (val <= 0) continue;
      const barH = (val / maxVal) * gH;
      const yTop = yBottom - barH;
      ctx.fillStyle = colors[key];
      ctx.fillRect(x, yTop, barWidth, barH);
      yBottom = yTop;
    }

    // X-axis label
    ctx.fillStyle = cc.label;
    ctx.font = '10px Inter, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(s.label, x + barWidth / 2, H - 4);
  }
}

// --- Snapshots ---
async function loadSnapshots() {
  try {
    const snaps = await api('/api/snapshots');
    snapshotList = snaps;
    // Check offsite config
    try {
      const offsite = await api('/api/config/offsite');
      offsiteConfigured = !!(offsite && offsite.host);
    } catch { offsiteConfigured = false; }

    const container = document.getElementById('snapshots-container');
    if (snaps.length === 0) {
      container.innerHTML = '<div class="empty">No snapshots yet. Run a backup to create one.</div>';
      return;
    }
    let html = '<table><thead><tr><th>Snapshot</th><th>Date</th><th>Size</th><th>Note</th><th>Actions</th></tr></thead><tbody>';
    for (const s of snaps) {
      let badges = '';
      if (s.is_latest) badges += '<span class="badge">latest</span>';
      if (s.is_pre_restore) badges += '<span class="badge badge-pre-restore">pre-restore</span>';
      if (s.verification === 'pass') badges += '<span class="badge badge-verified" title="Verified">&#10003;</span>';
      else if (s.verification === 'fail') badges += '<span class="badge badge-verify-fail" title="Verification failed">&#10007;</span>';
      if (s.pinned) badges += '<span class="badge badge-pre-restore" title="Pinned">&#128204;</span>';

      const pinLabel = s.pinned ? 'Unpin' : 'Pin';
      const pinStyle = s.pinned ? 'background:#fef3c7;border-color:#f59e0b;color:#92400e' : '';
      let actions = `
        <button class="btn-outline btn-sm" style="${pinStyle}" onclick="togglePin('${s.name}', ${!s.pinned})">${pinLabel}</button>
        <button class="btn-outline btn-sm" onclick="toggleChangeMap('${s.name}')">Changes</button>
        <button class="btn-outline btn-sm" onclick="openBrowser('${s.name}')">Browse</button>
        <button class="btn-outline btn-sm" onclick="verifySnapshot('${s.name}')">Verify</button>
        <button class="btn-outline btn-sm" onclick="promptRestore('${s.name}')">Restore</button>`;
      if (offsiteConfigured) {
        actions += `<button class="btn-outline btn-sm" onclick="syncOffsite('${s.name}')">Off-site</button>`;
      }
      actions += `<button class="btn-danger btn-sm" onclick="promptDelete('${s.name}')">Delete</button>`;

      const noteVal = escapeHtml(s.note || '');
      html += `<tr>
        <td class="snap-name">${s.name}${badges}</td>
        <td class="snap-date">${formatDate(s.date)}</td>
        <td class="snap-size">${s.size_human || '...'}${s.total_size_human && s.total_size_human !== s.size_human ? `<div style="font-size:11px;color:#64748b">of ${s.total_size_human}</div>` : ''}</td>
        <td><input class="note-input" type="text" placeholder="Add note..." value="${noteVal}" onblur="saveNote('${s.name}', this.value)" onkeydown="if(event.key==='Enter')this.blur()"></td>
        <td class="snapshot-actions">${actions}</td>
      </tr>
      <tr><td colspan="5" style="padding:0;border:none;">
        <div class="change-map" id="changemap-${s.name}"></div>
      </td></tr>`;
    }
    html += '</tbody></table>';
    container.innerHTML = html;
  } catch { }
}

// --- Save note ---
async function saveNote(name, note) {
  try {
    await api(`/api/snapshots/${name}/note`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ note }),
    });
  } catch { }
}

async function togglePin(name, pin) {
  try {
    await api(`/api/snapshots/${name}/pin`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pinned: pin }),
    });
    showToast(pin ? 'Snapshot pinned' : 'Snapshot unpinned');
    loadSnapshots();
  } catch (e) { showToast(e.message, 'error'); }
}

// --- Verify snapshot ---
function verifySnapshot(name) {
  // Show live progress in the modal
  document.getElementById('modal-title').textContent = 'Verifying ' + name;
  document.getElementById('modal-confirm-btn').style.display = 'none';
  const msgEl = document.getElementById('modal-message');
  msgEl.innerHTML = `
    <div style="margin-bottom:12px">
      <div style="display:flex;justify-content:space-between;font-size:13px;margin-bottom:4px">
        <span id="verify-status">Scanning files...</span>
        <span id="verify-count">0 / ?</span>
      </div>
      <div class="progress-bar"><div class="progress-fill green" id="verify-bar" style="width:0%"></div></div>
    </div>
    <div id="verify-log" style="font-family:monospace;font-size:11px;max-height:200px;overflow-y:auto;background:#f8fafc;border-radius:4px;padding:8px"></div>
  `;
  document.getElementById('modal-overlay').classList.add('active');

  const log = document.getElementById('verify-log');
  const es = new EventSource('/api/snapshots/' + name + '/verify/stream');
  activeEventSource = es;

  es.onmessage = function(e) {
    const d = JSON.parse(e.data);

    if (d.done) {
      es.close();
      activeEventSource = null;
      document.getElementById('verify-status').textContent =
        d.status === 'pass' ? 'All checks passed' : d.failed + ' file(s) failed';
      document.getElementById('verify-count').textContent = d.checked + ' / ' + d.checked;
      document.getElementById('verify-bar').style.width = '100%';
      document.getElementById('verify-bar').className =
        'progress-fill ' + (d.status === 'pass' ? 'green' : 'red');
      loadSnapshots();
      return;
    }

    if (d.total) {
      document.getElementById('verify-count').textContent = d.checked + ' / ' + d.total;
      document.getElementById('verify-bar').style.width = (d.checked / d.total * 100) + '%';
    }

    if (d.file) {
      const icon = d.result === 'pass' ? '<span style="color:#22c55e">&#10003;</span>' : '<span style="color:#ef4444">&#10007;</span>';
      const shortFile = d.file.length > 60 ? '...' + d.file.slice(-57) : d.file;
      log.innerHTML += icon + ' ' + escapeHtml(shortFile) + '<br>';
      log.scrollTop = log.scrollHeight;
      document.getElementById('verify-status').textContent =
        'Checking files... (' + d.passed + ' pass, ' + d.failed + ' fail)';
    }
  };

  es.onerror = function() {
    es.close();
    activeEventSource = null;
    document.getElementById('verify-status').textContent = 'Connection lost';
  };
}

// --- Off-site sync ---
async function syncOffsite(name) {
  try {
    await api(`/api/snapshots/${name}/offsite`, { method: 'POST' });
    showToast('Off-site sync started');
    checkJob();
  } catch (e) {
    showToast(e.message, 'error');
  }
}

// --- Schedule ---
let currentSchedule = null;

async function loadSchedule() {
  try {
    const s = await api('/api/schedule');
    currentSchedule = s;
    const dot = document.getElementById('schedule-dot');
    const label = document.getElementById('schedule-label');
    const next = document.getElementById('schedule-next');

    if (s.configured && s.enabled) {
      dot.className = 'status-dot ok';
      label.textContent = s.human_schedule || s.cron_expression || 'Scheduled';
      if (s.next_run) {
        const diffMs = new Date(s.next_run) - new Date();
        const diffMins = Math.round(diffMs / 60000);
        let rel;
        if (diffMins < 60) rel = `in ${diffMins}m`;
        else if (diffMins < 1440) {
          const h = Math.floor(diffMins / 60), m = diffMins % 60;
          rel = m > 0 ? `in ${h}h ${m}m` : `in ${h}h`;
        } else rel = `in ${Math.floor(diffMins / 1440)}d`;
        next.textContent = `Next: ${rel}`;
      } else {
        next.textContent = '';
      }
    } else if (s.configured && !s.enabled) {
      dot.className = 'status-dot degraded';
      label.textContent = 'Schedule: paused';
      next.textContent = '';
    } else {
      dot.className = 'status-dot degraded';
      label.textContent = 'Schedule: not set';
      next.textContent = 'Click to configure';
    }
  } catch {
    document.getElementById('schedule-dot').className = 'status-dot degraded';
    document.getElementById('schedule-label').textContent = 'Schedule: error';
    document.getElementById('schedule-next').textContent = '';
  }
}

function openScheduler() {
  pendingAction = null;
  document.getElementById('modal-title').textContent = 'Backup Schedule';
  document.getElementById('modal-message').textContent = '';
  document.getElementById('modal-confirm-btn').style.display = 'none';

  const s = currentSchedule || {};
  const activePreset = s.preset || '';
  const isEnabled = s.enabled !== false;

  let html = '';

  // Enable/disable toggle
  html += '<div class="toggle-row">';
  html += '<div><div class="toggle-label">Automatic Backups</div>';
  html += '<div class="toggle-sub">When enabled, backups run on the schedule below</div></div>';
  html += '<label class="toggle-switch">';
  html += `<input type="checkbox" id="sched-enabled" ${isEnabled ? 'checked' : ''} onchange="onScheduleToggle()">`;
  html += '<div class="toggle-track"></div>';
  html += '<div class="toggle-thumb"></div>';
  html += '</label></div>';

  // Frequency presets
  html += `<div class="settings-section" id="sched-options" style="opacity:${isEnabled ? '1' : '0.5'};pointer-events:${isEnabled ? 'auto' : 'none'}">`;
  html += '<h4>Frequency</h4>';
  html += '<div class="preset-grid">';
  const presets = [
    { id: 'every_2h', label: 'Every 2 hours' },
    { id: 'every_4h', label: 'Every 4 hours' },
    { id: 'every_6h', label: 'Every 6 hours' },
    { id: 'every_12h', label: 'Every 12 hours' },
    { id: 'daily', label: 'Daily' },
    { id: 'weekly', label: 'Weekly' },
    { id: 'custom', label: 'Custom' },
  ];
  for (const p of presets) {
    const active = activePreset === p.id ? ' active' : '';
    html += `<div class="preset-chip${active}" onclick="selectPreset('${p.id}')" id="preset-${p.id}">${p.label}</div>`;
  }
  html += '</div>';

  // Time picker (for daily/weekly)
  const curTime = s.time || '02:00';
  html += `<div class="sched-field-row" id="sched-time-row" style="display:none">`;
  html += `<label>Time:</label>`;
  html += `<input type="time" id="sched-time" value="${curTime}">`;
  html += '</div>';

  // Day picker (for weekly)
  const curDay = s.day_of_week != null ? s.day_of_week : 0;
  html += '<div class="sched-field-row" id="sched-day-row" style="display:none">';
  html += '<label>Day:</label>';
  html += '<select id="sched-day">';
  const days = ['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'];
  for (let i = 0; i < days.length; i++) {
    html += `<option value="${i}"${i === curDay ? ' selected' : ''}>${days[i]}</option>`;
  }
  html += '</select></div>';

  // Custom cron input
  const curCron = s.cron_expression || '0 */2 * * *';
  html += '<div class="sched-field-row" id="sched-custom-row" style="display:none">';
  html += '<label>Cron:</label>';
  html += `<input type="text" id="sched-cron" value="${escapeHtml(curCron)}" placeholder="min hour dom month dow" style="flex:1;font-family:'SF Mono','Fira Code',monospace">`;
  html += '</div>';
  html += '<div id="sched-cron-help" style="display:none;font-size:11px;color:var(--text-muted);margin-top:4px;margin-left:58px">Format: minute(0-59) hour(0-23) day(1-31) month(1-12) weekday(0-6, 0=Sun)</div>';

  html += '</div>'; // end sched-options

  // Buttons
  html += '<div style="display:flex;gap:8px;margin-top:16px">';
  html += '<button class="btn-primary" onclick="saveSchedule()">Save Schedule</button>';
  if (s.configured) {
    html += '<button class="btn-outline" onclick="removeSchedule()" style="color:var(--danger)">Remove Schedule</button>';
  }
  html += '</div>';

  // Summary
  if (s.configured && s.cron_expression) {
    html += `<div class="sched-summary">Current cron: <strong>${escapeHtml(s.cron_expression)}</strong></div>`;
  }

  document.getElementById('modal-body').innerHTML = html;
  document.getElementById('modal-overlay').classList.add('visible');

  // Show fields for current preset
  if (activePreset) updatePresetUI(activePreset);
}

function selectPreset(id) {
  document.querySelectorAll('.preset-chip').forEach(c => c.classList.remove('active'));
  document.getElementById('preset-' + id).classList.add('active');
  updatePresetUI(id);
}

function updatePresetUI(preset) {
  document.getElementById('sched-time-row').style.display = (preset === 'daily' || preset === 'weekly') ? 'flex' : 'none';
  document.getElementById('sched-day-row').style.display = preset === 'weekly' ? 'flex' : 'none';
  document.getElementById('sched-custom-row').style.display = preset === 'custom' ? 'flex' : 'none';
  document.getElementById('sched-cron-help').style.display = preset === 'custom' ? 'block' : 'none';
}

function onScheduleToggle() {
  const enabled = document.getElementById('sched-enabled').checked;
  const opts = document.getElementById('sched-options');
  opts.style.opacity = enabled ? '1' : '0.5';
  opts.style.pointerEvents = enabled ? 'auto' : 'none';
}

async function saveSchedule() {
  const activeChip = document.querySelector('.preset-chip.active');
  if (!activeChip) { showToast('Select a frequency', 'error'); return; }
  const preset = activeChip.id.replace('preset-', '');
  const enabled = document.getElementById('sched-enabled').checked;
  const body = { preset, enabled };

  if (preset === 'daily' || preset === 'weekly') {
    body.time = document.getElementById('sched-time').value;
    if (!body.time) { showToast('Select a time', 'error'); return; }
  }
  if (preset === 'weekly') {
    body.day_of_week = parseInt(document.getElementById('sched-day').value);
  }
  if (preset === 'custom') {
    body.cron_expression = document.getElementById('sched-cron').value.trim();
    if (!body.cron_expression) { showToast('Enter a cron expression', 'error'); return; }
  }

  try {
    await api('/api/schedule', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    showToast('Schedule saved');
    closeModal();
    loadSchedule();
  } catch (e) { showToast(e.message, 'error'); }
}

async function removeSchedule() {
  try {
    await api('/api/schedule', { method: 'DELETE' });
    showToast('Schedule removed');
    closeModal();
    loadSchedule();
  } catch (e) { showToast(e.message, 'error'); }
}

// --- Chart Drawing ---
function parseSpeed(speedStr) {
  if (!speedStr) return 0;
  const m = speedStr.match(/([\d.]+)\s*(B|KB|MB|GB|TB)\/s/i);
  if (!m) return 0;
  const val = parseFloat(m[1]);
  const unit = m[2].toUpperCase();
  const mult = { B: 1, KB: 1024, MB: 1048576, GB: 1073741824, TB: 1099511627776 };
  return val * (mult[unit] || 1);
}

function drawChart(history) {
  const canvas = document.getElementById('chart');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const cc = chartColors();
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  canvas.width = rect.width * dpr;
  canvas.height = 180 * dpr;
  ctx.scale(dpr, dpr);
  const W = rect.width;
  const H = 180;
  const pad = { top: 10, right: 50, bottom: 28, left: 60 };
  const gW = W - pad.left - pad.right;
  const gH = H - pad.top - pad.bottom;

  ctx.clearRect(0, 0, W, H);

  if (!history || history.length < 2) {
    ctx.fillStyle = '#94a3b8';
    ctx.font = '13px Inter, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText('Waiting for data...', W / 2, H / 2);
    return;
  }

  const speeds = history.map(p => parseSpeed(p.speed) / 1048576);
  const pcts = history.map(p => p.pct || 0);
  const times = history.map(p => p.t);
  const maxSpeed = Math.max(...speeds, 1);
  const maxTime = Math.max(...times);
  const minTime = Math.min(...times);
  const timeRange = maxTime - minTime || 1;

  // Grid lines
  ctx.strokeStyle = cc.grid;
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const y = pad.top + (gH / 4) * i;
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(pad.left + gW, y);
    ctx.stroke();
  }

  // Y-axis labels (speed)
  ctx.fillStyle = cc.label;
  ctx.font = '10px Inter, sans-serif';
  ctx.textAlign = 'right';
  for (let i = 0; i <= 4; i++) {
    const y = pad.top + (gH / 4) * i;
    const val = maxSpeed * (1 - i / 4);
    let label;
    if (maxSpeed >= 1024) label = (val / 1024).toFixed(1) + ' GB/s';
    else label = val.toFixed(0) + ' MB/s';
    ctx.fillText(label, pad.left - 6, y + 3);
  }

  // Y-axis labels (percentage, right side)
  ctx.textAlign = 'left';
  for (let i = 0; i <= 4; i++) {
    const y = pad.top + (gH / 4) * i;
    ctx.fillText((100 - i * 25) + '%', pad.left + gW + 6, y + 3);
  }

  // X-axis labels (time)
  ctx.textAlign = 'center';
  const xSteps = Math.min(6, history.length);
  for (let i = 0; i <= xSteps; i++) {
    const t = minTime + (timeRange / xSteps) * i;
    const x = pad.left + (gW / xSteps) * i;
    const m = Math.floor(t / 60);
    const s = Math.floor(t % 60);
    ctx.fillText(m > 0 ? `${m}m${s}s` : `${s}s`, x, H - 4);
  }

  function xPos(t) { return pad.left + ((t - minTime) / timeRange) * gW; }
  function ySpeed(s) { return pad.top + gH - (s / maxSpeed) * gH; }
  function yPct(p) { return pad.top + gH - (p / 100) * gH; }

  // Draw speed line (filled area)
  ctx.beginPath();
  ctx.moveTo(xPos(times[0]), ySpeed(speeds[0]));
  for (let i = 1; i < speeds.length; i++) {
    ctx.lineTo(xPos(times[i]), ySpeed(speeds[i]));
  }
  ctx.strokeStyle = '#3b82f6';
  ctx.lineWidth = 2;
  ctx.stroke();

  // Fill under speed line
  ctx.lineTo(xPos(times[times.length - 1]), pad.top + gH);
  ctx.lineTo(xPos(times[0]), pad.top + gH);
  ctx.closePath();
  ctx.fillStyle = 'rgba(59, 130, 246, 0.1)';
  ctx.fill();

  // Draw percentage line
  ctx.beginPath();
  ctx.moveTo(xPos(times[0]), yPct(pcts[0]));
  for (let i = 1; i < pcts.length; i++) {
    ctx.lineTo(xPos(times[i]), yPct(pcts[i]));
  }
  ctx.strokeStyle = '#22c55e';
  ctx.lineWidth = 2;
  ctx.stroke();
}

// --- Jobs ---
async function checkJob() {
  try {
    const j = await api('/api/jobs/current');
    const monitor = document.getElementById('job-monitor');
    const btnBackup = document.getElementById('btn-backup');
    const btnStop = document.getElementById('btn-stop');

    if (j.running) {
      monitor.classList.add('active');
      document.getElementById('idle-dashboard').style.display = 'none';
      btnBackup.disabled = true;
      btnStop.style.display = 'inline-block';

      // Phase badge
      const phaseEl = document.getElementById('job-phase');
      phaseEl.textContent = j.phase.charAt(0).toUpperCase() + j.phase.slice(1);
      phaseEl.className = `job-phase phase-${j.phase}`;

      // Job type
      const typeLabel = j.job_type === 'backup' ? 'Backup' :
                        j.job_type === 'offsite_sync' ? `Off-site: ${j.snapshot}` :
                        `Restore: ${j.snapshot}`;
      document.getElementById('job-type-label').textContent = typeLabel;

      // Elapsed
      document.getElementById('job-elapsed').textContent = formatElapsed(j.elapsed_seconds);

      // Progress data
      const pbar = document.getElementById('job-pct-bar');
      if (j.progress) {
        const p = j.progress;
        const isLinking = j.phase === 'linking' || p.stale;

        // Progress bar
        if (isLinking) {
          document.getElementById('job-transferred').textContent = p.disk_used_human + ' on disk';
          document.getElementById('job-pct').textContent = 'Linking files...';
          pbar.style.width = '100%';
          pbar.className = 'progress-fill blue pulsing';
        } else {
          document.getElementById('job-transferred').textContent = p.bytes_human;
          document.getElementById('job-pct').textContent = p.percent + '%';
          pbar.style.width = p.percent + '%';
          pbar.className = 'progress-fill blue';
        }

        // Row 1: Speed, Avg Speed, Data Written, ETA
        document.getElementById('stat-speed').textContent = isLinking ? p.disk_speed : p.speed;
        document.getElementById('stat-avg-speed').textContent = p.avg_speed || '--';

        if (isLinking) {
          document.getElementById('stat-bytes-label').textContent = 'Disk Used';
          document.getElementById('stat-bytes').textContent = p.disk_used_human;
          document.getElementById('stat-bytes-sub').textContent = '';
        } else {
          document.getElementById('stat-bytes-label').textContent = 'Data Written';
          document.getElementById('stat-bytes').textContent = p.session_written_human || '--';
          document.getElementById('stat-bytes-sub').textContent =
            p.source_size_human ? `of ~${p.source_size_human} source` : '';
        }

        document.getElementById('stat-eta').textContent = p.eta_human || '--';
        document.getElementById('job-eta-header').textContent =
          p.eta_human && p.eta_human !== '--' ? `~${p.eta_human} remaining` : '';

        // Row 2: Files, Duration, Disk Used, Disk Free
        document.getElementById('stat-files-done').textContent = p.files_transferred.toLocaleString();
        document.getElementById('stat-files-sub').textContent =
          p.files_total > 0
            ? `of ${p.files_total.toLocaleString()} (${p.files_remaining.toLocaleString()} left)`
            : '';
        document.getElementById('stat-duration').textContent = formatElapsed(j.elapsed_seconds);
        document.getElementById('stat-disk-used').textContent = p.disk_used_human || '--';
        document.getElementById('stat-disk-pct').textContent =
          p.disk_pct_used ? `${p.disk_pct_used}% of drive` : '';
        document.getElementById('stat-disk-free').textContent = p.disk_free_human || '--';
      } else {
        document.getElementById('job-transferred').textContent = '--';
        document.getElementById('job-pct').textContent = '--';
        pbar.style.width = '0%';
        pbar.className = 'progress-fill blue';
        document.getElementById('stat-speed').textContent = '--';
        document.getElementById('stat-avg-speed').textContent = '--';
        document.getElementById('stat-bytes').textContent = '--';
        document.getElementById('stat-bytes-sub').textContent = '';
        document.getElementById('stat-bytes-label').textContent = 'Data Written';
        document.getElementById('stat-eta').textContent = '--';
        document.getElementById('job-eta-header').textContent = '';
        document.getElementById('stat-duration').textContent = formatElapsed(j.elapsed_seconds);
        document.getElementById('stat-files-done').textContent = '--';
        document.getElementById('stat-files-sub').textContent = '';
        document.getElementById('stat-disk-used').textContent = '--';
        document.getElementById('stat-disk-pct').textContent = '';
        document.getElementById('stat-disk-free').textContent = '--';
      }

      // Chart
      drawChart(j.progress_history);

      // Raw output
      document.getElementById('job-output').textContent = (j.output_tail || []).join('\n');
      const outputEl = document.getElementById('job-output');
      outputEl.scrollTop = outputEl.scrollHeight;

      if (!pollInterval) startPolling();
    } else {
      btnBackup.disabled = false;
      btnStop.style.display = 'none';
      if (j.completed) {
        document.getElementById('job-phase').textContent = 'Done';
        document.getElementById('job-phase').className = 'job-phase phase-done';
        document.getElementById('job-elapsed').textContent = formatElapsed(j.elapsed_seconds);

        if (j.progress_history && j.progress_history.length > 1) {
          drawChart(j.progress_history);
        }

        stopPolling();
        if (j.exit_code === 0) {
          showToast(`${j.job_type} completed successfully`);
        } else {
          showToast(`${j.job_type} finished with warnings (exit ${j.exit_code})`, 'error');
        }
        loadSnapshots();
        loadDisk();
        loadTrend();

        setTimeout(() => {
          monitor.classList.remove('active');
          document.getElementById('idle-dashboard').style.display = 'block';
          loadIdleDashboard();
        }, 10000);
      } else {
        monitor.classList.remove('active');
        document.getElementById('idle-dashboard').style.display = 'block';
        loadIdleDashboard();
      }
    }
  } catch { }
}

function startPolling() {
  if (pollInterval) clearInterval(pollInterval);
  pollInterval = setInterval(() => { checkJob(); loadDisk(); }, 1000);
}
function stopPolling() { clearInterval(pollInterval); pollInterval = null; }

function toggleJobOutput() {
  document.getElementById('job-output').classList.toggle('visible');
}

// --- Stop Job ---
function promptStop() {
  pendingAction = () => doStop();
  document.getElementById('modal-title').textContent = 'Stop current job?';
  document.getElementById('modal-message').textContent =
    'This will terminate the running backup/restore. Any partial snapshot may be left behind.';
  document.getElementById('modal-body').innerHTML = '';
  document.getElementById('modal-confirm-btn').style.display = 'inline-block';
  document.getElementById('modal-confirm-btn').textContent = 'Stop';
  document.getElementById('modal-overlay').classList.add('visible');
}

async function doStop() {
  try {
    await api('/api/jobs/stop', { method: 'POST' });
    showToast('Job stopped');
    document.getElementById('btn-stop').style.display = 'none';
    document.getElementById('btn-backup').disabled = false;
    stopPolling();
    document.getElementById('job-monitor').classList.remove('active');
    loadSnapshots();
    loadDisk();
  } catch (e) {
    showToast(e.message, 'error');
  }
}

// --- Backup ---
async function startBackup() {
  try {
    document.getElementById('btn-backup').disabled = true;
    await api('/api/backup', { method: 'POST' });
    showToast('Backup started');
    checkJob();
  } catch (e) {
    showToast(e.message, 'error');
    document.getElementById('btn-backup').disabled = false;
  }
}

async function searchFiles() {
  const q = document.getElementById('file-search').value.trim();
  const el = document.getElementById('search-results');
  if (!q || q.length < 2) { el.style.display = 'none'; return; }
  el.style.display = 'block';
  el.innerHTML = '<div style="padding:8px;color:var(--text-muted);font-size:12px">Searching...</div>';
  try {
    const data = await api('/api/search?q=' + encodeURIComponent(q));
    if (data.results.length === 0) {
      el.innerHTML = '<div style="padding:8px;color:var(--text-muted);font-size:12px">No results found</div>';
      return;
    }
    let html = '<div style="font-size:12px;color:var(--text-muted);margin-bottom:6px">' + data.total + ' result(s)</div>';
    html += '<div style="max-height:250px;overflow-y:auto;font-size:12px;font-family:monospace;background:var(--bg);border-radius:4px;padding:8px;margin-bottom:12px">';
    for (const r of data.results) {
      const color = r.change_type === 'added' ? 'var(--success)' : r.change_type === 'deleted' ? 'var(--danger)' : 'var(--primary)';
      html += '<div style="padding:2px 0"><span style="color:' + color + ';font-weight:600">' + r.change_type[0].toUpperCase() + '</span> <span style="color:var(--text-muted)">' + escapeHtml(r.snapshot) + '</span> ' + escapeHtml(r.path) + '</div>';
    }
    html += '</div>';
    el.innerHTML = html;
  } catch (e) { el.innerHTML = '<div style="color:var(--danger);font-size:12px;padding:8px">' + escapeHtml(e.message) + '</div>'; }
}

async function estimateBackup() {
  const btn = document.getElementById('btn-estimate');
  btn.disabled = true;
  btn.textContent = 'Estimating...';
  try {
    const d = await api('/api/backup/estimate', { method: 'POST' });
    showToast(`${d.files_to_transfer.toLocaleString()} files, ${d.total_human} to transfer`);
  } catch (e) {
    showToast(e.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = 'Estimate';
  }
}

// --- Restore ---
// Filled from /api/dashboard (config.json "sources"): tier name -> "Label — /path"
let TIER_PATHS = {};
function promptRestore(name) {
  const snap = snapshotList.find(s => s.name === name);
  const snapTiers = (snap && snap.tiers) || [];
  pendingAction = () => doRestore(name, snapTiers.length
    ? snapTiers.filter(t => document.getElementById(`restore-tier-${t}`)?.checked) : null);
  document.getElementById('modal-title').textContent = 'Restore from snapshot?';
  document.getElementById('modal-message').textContent = snapTiers.length
    ? `Choose the tiers to restore. A safety snapshot of each chosen tier is taken first; then it is overwritten with its state from ${name}. Excluded paths (live databases, caches) are left alone. Undo by restoring the pre-restore snapshot.`
    : `This is a pre-tier snapshot of your projects folder. A safety snapshot is taken first; then that folder is overwritten with the state from ${name}. Undo by restoring the pre-restore snapshot.`;
  document.getElementById('modal-body').innerHTML = snapTiers.map(t =>
    `<label style="display:block;margin:6px 0"><input type="checkbox" id="restore-tier-${t}" checked> ${escapeHtml(TIER_PATHS[t] || t)}</label>`
  ).join('');
  document.getElementById('modal-confirm-btn').style.display = 'inline-block';
  document.getElementById('modal-confirm-btn').textContent = 'Restore';
  document.getElementById('modal-overlay').classList.add('visible');
}

async function doRestore(name, tiers) {
  if (tiers && !tiers.length) { showToast('Select at least one tier', 'error'); return; }
  try {
    await api(`/api/restore/${name}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(tiers ? { confirm: true, tiers } : { confirm: true }),
    });
    showToast('Restore started (safety snapshot created)');
    checkJob();
  } catch (e) {
    showToast(e.message, 'error');
  }
}

// --- Delete ---
function promptDelete(name) {
  pendingAction = () => doDelete(name);
  document.getElementById('modal-title').textContent = 'Delete snapshot?';
  document.getElementById('modal-message').textContent =
    `Snapshot ${name} will be permanently deleted. This cannot be undone.`;
  document.getElementById('modal-body').innerHTML = '';
  document.getElementById('modal-confirm-btn').style.display = 'inline-block';
  document.getElementById('modal-confirm-btn').textContent = 'Delete';
  document.getElementById('modal-overlay').classList.add('visible');
}

async function doDelete(name) {
  try {
    await api(`/api/snapshots/${name}`, { method: 'DELETE' });
    showToast('Snapshot deleted');
    loadSnapshots();
    loadDisk();
  } catch (e) {
    showToast(e.message, 'error');
  }
}

// --- Eject Drive ---
function promptEject() {
  pendingAction = () => doEject();
  document.getElementById('modal-title').textContent = 'Safely Eject Drive?';
  document.getElementById('modal-message').textContent =
    'This will sync and unmount the external drive. Make sure no backup or restore is running.';
  document.getElementById('modal-body').innerHTML = '';
  document.getElementById('modal-confirm-btn').style.display = 'inline-block';
  document.getElementById('modal-confirm-btn').textContent = 'Eject';
  document.getElementById('modal-overlay').classList.add('visible');
}

async function doEject() {
  try {
    document.getElementById('btn-eject').disabled = true;
    const res = await api('/api/drive/eject', { method: 'POST' });
    showToast(res.message || 'Drive safely ejected. You can unplug it now.');
    loadDisk();
    loadSnapshots();
  } catch (e) {
    showToast(e.message, 'error');
  } finally {
    document.getElementById('btn-eject').disabled = false;
  }
}

// --- Modal ---
function confirmAction() {
  closeModal();
  if (pendingAction) { pendingAction(); pendingAction = null; }
}
function closeModal() {
  if (activeEventSource) { activeEventSource.close(); activeEventSource = null; }
  document.getElementById('modal-overlay').classList.remove('visible');
  document.getElementById('modal-body').innerHTML = '';
}

// --- Logs ---
function toggleLog() {
  logOpen = !logOpen;
  document.getElementById('log-panel').style.display = logOpen ? 'block' : 'none';
  document.getElementById('log-arrow').classList.toggle('open', logOpen);
  if (logOpen) loadLogs();
}

async function loadLogs() {
  try {
    const l = await api('/api/logs?tail=50');
    document.getElementById('log-content').textContent = l.lines.join('\n') || 'No logs yet.';
  } catch { }
}

// --- Change Map ---
async function toggleChangeMap(name) {
  const el = document.getElementById('changemap-' + name);
  if (el.classList.contains('visible')) {
    el.classList.remove('visible');
    return;
  }
  el.innerHTML = '<div style="padding:12px;color:#64748b;font-size:13px;">Loading changes...</div>';
  el.classList.add('visible');
  try {
    const data = await api(`/api/snapshots/${name}/changes`);
    if (!data.total_changed && !data.directories) {
      el.innerHTML = '<div style="padding:12px;color:#64748b;font-size:13px;">No change data available for this snapshot.</div>';
      return;
    }
    renderChangeMap(el, data);
  } catch (e) {
    el.innerHTML = '<div style="padding:12px;color:#64748b;font-size:13px;">No change data available.</div>';
  }
}

// --- Treemap heatmap ---
function thermalColor(intensity, addRatio, delRatio) {
  // Hue: green(added) → amber(mixed) → red(deleted), modulated by thermal intensity
  let hue;
  if (delRatio > 0.5) hue = 0;          // red
  else if (addRatio > 0.5) hue = 145;   // green
  else hue = 35;                          // amber
  const sat = 70 + intensity * 20;
  const light = 55 - intensity * 15;
  return `hsl(${hue}, ${sat}%, ${light}%)`;
}

function squarify(items, rect) {
  // Squarified treemap layout algorithm
  if (!items.length) return [];
  const rects = [];
  const total = items.reduce((s, i) => s + i.value, 0);
  if (total <= 0) return [];

  let remaining = [...items].sort((a, b) => b.value - a.value);
  let x = rect.x, y = rect.y, w = rect.w, h = rect.h;

  while (remaining.length > 0) {
    const isWide = w >= h;
    const side = isWide ? h : w;
    if (side <= 0) break;

    // Find best row
    let row = [remaining[0]];
    let rowSum = remaining[0].value;
    let remTotal = total > 0 ? remaining.reduce((s, i) => s + i.value, 0) : 0;
    if (remTotal <= 0) break;

    const worst = (row) => {
      const s = row.reduce((a, r) => a + r.value, 0);
      const sideLen = (s / remTotal) * (isWide ? w : h);
      if (sideLen <= 0) return Infinity;
      let mx = 0;
      for (const r of row) {
        const rLen = (r.value / s) * side;
        const aspect = rLen > sideLen ? rLen / sideLen : sideLen / rLen;
        if (aspect > mx) mx = aspect;
      }
      return mx;
    };

    let bestWorst = worst(row);
    for (let i = 1; i < remaining.length; i++) {
      const candidate = [...row, remaining[i]];
      const cw = worst(candidate);
      if (cw <= bestWorst) {
        row = candidate;
        rowSum += remaining[i].value;
        bestWorst = cw;
      } else break;
    }

    // Lay out the row
    const rowFrac = rowSum / remTotal;
    const rowSize = rowFrac * (isWide ? w : h);
    let offset = 0;
    for (const item of row) {
      const itemFrac = item.value / rowSum;
      const itemSize = itemFrac * side;
      if (isWide) {
        rects.push({ item, x: x, y: y + offset, w: rowSize, h: itemSize });
      } else {
        rects.push({ item, x: x + offset, y: y, w: itemSize, h: rowSize });
      }
      offset += itemSize;
    }

    // Shrink remaining area
    if (isWide) { x += rowSize; w -= rowSize; }
    else { y += rowSize; h -= rowSize; }

    remaining = remaining.slice(row.length);
  }
  return rects;
}

function renderChangeMap(el, data) {
  const tree = data.tree || {};
  const dirs = Object.keys(tree).length ? tree : (data.directories || {});
  const hasTree = Object.keys(tree).length > 0;

  // Header
  let html = '<div class="change-map-header">';
  html += '<h3>Change Heatmap</h3>';
  html += '<div class="change-summary">';
  html += `<span class="added">+${(data.total_added || 0).toLocaleString()} added</span>`;
  html += `<span class="modified">~${(data.total_modified || 0).toLocaleString()} modified</span>`;
  html += `<span class="deleted">-${(data.total_deleted || 0).toLocaleString()} deleted</span>`;
  html += '</div></div>';

  const entries = Object.entries(dirs);
  if (!entries.length) {
    html += '<div style="color:#64748b;font-size:13px;">No changes detected.</div>';
    el.innerHTML = html;
    return;
  }

  // Canvas + tooltip containers
  const canvasId = 'treemap-' + Math.random().toString(36).slice(2, 8);
  html += `<div class="treemap-wrap"><canvas id="${canvasId}"></canvas><div class="treemap-tip" id="${canvasId}-tip" style="display:none"></div></div>`;
  html += '<div class="treemap-legend"><span>Fewer changes</span><div class="treemap-legend-bar"></div><span>More changes</span></div>';
  el.innerHTML = html;

  // Build flat items for treemap (include children as separate items for 2-level view)
  const allItems = [];
  for (const [name, d] of entries) {
    const total = (d.added || 0) + (d.modified || 0) + (d.deleted || 0);
    if (total === 0) continue;
    if (hasTree && d.children && Object.keys(d.children).length > 0) {
      for (const [sub, sd] of Object.entries(d.children)) {
        const st = (sd.added || 0) + (sd.modified || 0) + (sd.deleted || 0);
        if (st > 0) allItems.push({ label: sub, parent: name, value: st, data: sd });
      }
    } else {
      allItems.push({ label: name, parent: null, value: total, data: d });
    }
  }

  if (!allItems.length) return;

  // Draw treemap on canvas
  const canvas = document.getElementById(canvasId);
  const tip = document.getElementById(canvasId + '-tip');
  const dpr = window.devicePixelRatio || 1;
  const cw = canvas.parentElement.clientWidth;
  const ch = Math.max(180, Math.min(320, cw * 0.35));
  canvas.style.height = ch + 'px';
  canvas.width = cw * dpr;
  canvas.height = ch * dpr;
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);

  const maxVal = Math.max(...allItems.map(i => i.value), 1);
  const layoutRects = squarify(allItems, { x: 0, y: 0, w: cw, h: ch });

  // Draw cells
  for (const r of layoutRects) {
    const intensity = Math.pow(r.item.value / maxVal, 0.5); // sqrt scale for better spread
    const d = r.item.data;
    const total = (d.added || 0) + (d.modified || 0) + (d.deleted || 0);
    const addR = total > 0 ? d.added / total : 0;
    const delR = total > 0 ? d.deleted / total : 0;
    const color = thermalColor(intensity, addR, delR);

    ctx.fillStyle = color;
    ctx.fillRect(r.x + 1, r.y + 1, r.w - 2, r.h - 2);

    // Border
    ctx.strokeStyle = 'rgba(255,255,255,0.4)';
    ctx.lineWidth = 1;
    ctx.strokeRect(r.x + 1, r.y + 1, r.w - 2, r.h - 2);

    // Labels (only if cell is large enough)
    if (r.w > 40 && r.h > 24) {
      ctx.fillStyle = 'rgba(255,255,255,0.95)';
      ctx.font = `600 ${r.w > 80 && r.h > 40 ? 11 : 9}px Inter, system-ui, sans-serif`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';

      const label = r.item.label.length > Math.floor(r.w / 6) ? r.item.label.slice(0, Math.floor(r.w / 6)) + '...' : r.item.label;
      const cx = r.x + r.w / 2, cy = r.y + r.h / 2;

      if (r.h > 36) {
        ctx.fillText(label, cx, cy - 6);
        ctx.font = `500 ${r.w > 80 ? 10 : 8}px Inter, system-ui, sans-serif`;
        ctx.fillStyle = 'rgba(255,255,255,0.7)';
        const countStr = total.toLocaleString() + (total === 1 ? ' file' : ' files');
        ctx.fillText(countStr, cx, cy + 8);
      } else {
        ctx.fillText(label, cx, cy);
      }
    }
  }

  // Hover tooltip
  canvas.onmousemove = (e) => {
    const rect = canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    let found = null;
    for (const r of layoutRects) {
      if (mx >= r.x && mx <= r.x + r.w && my >= r.y && my <= r.y + r.h) {
        found = r;
        break;
      }
    }
    if (found) {
      const d = found.item.data;
      const path = found.item.parent ? found.item.parent + '/' + found.item.label : found.item.label;
      let h = `<div class="tip-dir">${escapeHtml(path)}</div>`;
      if (d.added) h += `<span class="tip-added">+${d.added.toLocaleString()} added</span><br>`;
      if (d.modified) h += `<span class="tip-modified">~${d.modified.toLocaleString()} modified</span><br>`;
      if (d.deleted) h += `<span class="tip-deleted">-${d.deleted.toLocaleString()} deleted</span>`;
      if (d.bytes) h += `<br>${humanBytes(d.bytes)}`;
      tip.innerHTML = h;
      tip.style.display = 'block';
      // Position tooltip
      const wrap = canvas.parentElement.getBoundingClientRect();
      let tx = e.clientX - wrap.left + 14;
      let ty = e.clientY - wrap.top;
      if (tx + 180 > wrap.width) tx = e.clientX - wrap.left - 180;
      tip.style.left = tx + 'px';
      tip.style.top = ty + 'px';
    } else {
      tip.style.display = 'none';
    }
  };
  canvas.onmouseleave = () => { tip.style.display = 'none'; };
}

// --- Settings Modal ---
async function openSettings() {
  pendingAction = null;
  document.getElementById('modal-title').textContent = 'Settings';
  document.getElementById('modal-message').textContent = '';
  document.getElementById('modal-confirm-btn').style.display = 'none';

  let html = '';

  // Exclude patterns section
  html += '<div class="settings-section"><h4>Exclude Patterns</h4>';
  html += '<div id="exclude-list"></div>';
  html += '<div class="settings-input-row">';
  html += '<input type="text" id="exclude-input" placeholder="e.g. node_modules">';
  html += '<button class="btn-primary btn-sm" onclick="addExclude()">Add</button>';
  html += '</div>';
  html += '<div style="margin-top:6px">';
  const suggestions = ['node_modules', '__pycache__', '.venv', '*.pyc', '.git', '.DS_Store'];
  for (const s of suggestions) {
    html += `<span class="chip" onclick="addExcludeValue('${s}')">${s}</span>`;
  }
  html += '</div></div>';

  // Off-site config section
  html += '<div class="settings-section"><h4>Off-site Copy</h4>';
  html += '<div class="settings-input-row"><input type="text" id="offsite-host" placeholder="user@remote-host"></div>';
  html += '<div class="settings-input-row"><input type="text" id="offsite-path" placeholder="/backup/path">';
  html += '<input type="number" id="offsite-port" placeholder="22" style="max-width:80px"></div>';
  html += '<button class="btn-primary btn-sm" style="margin-top:6px" onclick="saveOffsite()">Save Off-site Config</button>';
  html += '</div>';

  // Drive rotation section
  html += '<div class="settings-section"><h4>Drive Rotation</h4>';
  html += '<div class="settings-input-row"><input type="text" id="drive-primary" placeholder="Primary: /mnt/external/dgx1-backup"></div>';
  html += '<div class="settings-input-row"><input type="text" id="drive-secondary" placeholder="Secondary path (optional)"></div>';
  html += '<div class="settings-input-row"><select id="drive-mode"><option value="alternate">Alternate</option><option value="manual">Manual</option></select></div>';
  html += '<button class="btn-primary btn-sm" style="margin-top:6px" onclick="saveDrives()">Save Drive Config</button>';
  html += '</div>';

  // Retention policy section
  html += '<div class="settings-section"><h4>Retention Policy</h4>';
  html += '<div style="font-size:12px;color:var(--text-muted);margin-bottom:8px">How long to keep backup snapshots</div>';
  html += '<div class="settings-input-row"><select id="retention-mode" onchange="toggleRetentionMode()">';
  html += '<option value="simple">Simple (keep N days)</option>';
  html += '<option value="tiered">Tiered (daily/weekly/monthly)</option></select></div>';
  html += '<div id="retention-simple"><div class="settings-input-row">';
  html += '<label style="font-size:13px;min-width:80px">Keep days:</label>';
  html += '<input type="number" id="retention-days" value="30" style="max-width:100px"></div></div>';
  html += '<div id="retention-tiered" style="display:none">';
  html += '<div class="settings-input-row"><label style="font-size:13px;min-width:130px">Keep all (days):</label><input type="number" id="retention-all" value="7" style="max-width:80px"></div>';
  html += '<div class="settings-input-row"><label style="font-size:13px;min-width:130px">Then weekly (days):</label><input type="number" id="retention-weekly" value="30" style="max-width:80px"></div>';
  html += '<div class="settings-input-row"><label style="font-size:13px;min-width:130px">Then monthly (days):</label><input type="number" id="retention-monthly" value="365" style="max-width:80px"></div>';
  html += '</div>';
  html += '<button class="btn-primary btn-sm" style="margin-top:6px" onclick="saveRetention()">Save Retention</button></div>';

  // Auto-verify toggle
  html += '<div class="settings-section"><h4>Auto-verify</h4>';
  html += '<div class="toggle-row"><div><div class="toggle-label">Verify after backup</div>';
  html += '<div class="toggle-sub">Spot-check files after each backup completes</div></div>';
  html += '<label class="toggle-switch"><input type="checkbox" id="auto-verify-toggle" checked>';
  html += '<div class="toggle-track"></div><div class="toggle-thumb"></div></label></div></div>';

  // Bandwidth throttling
  html += '<div class="settings-section"><h4>Performance</h4>';
  html += '<div style="font-size:12px;color:var(--text-muted);margin-bottom:8px">Limit rsync bandwidth during backups</div>';
  html += '<div class="settings-input-row">';
  html += '<input type="text" id="bwlimit-input" placeholder="e.g. 100m (leave empty for unlimited)">';
  html += '<button class="btn-primary btn-sm" onclick="saveBwlimit()">Save</button></div></div>';

  // Notifications
  html += '<div class="settings-section"><h4>Failure Notifications</h4>';
  html += '<div style="font-size:12px;color:var(--text-muted);margin-bottom:8px">Get alerted when a backup fails</div>';
  html += '<div style="font-size:11px;font-weight:600;color:var(--text-muted);margin-bottom:4px;text-transform:uppercase;letter-spacing:0.04em">Email</div>';
  html += '<div class="settings-input-row"><input type="text" id="notif-smtp-host" placeholder="SMTP host (e.g. smtp.gmail.com)">';
  html += '<input type="number" id="notif-smtp-port" placeholder="587" style="max-width:80px"></div>';
  html += '<div class="settings-input-row"><input type="text" id="notif-smtp-user" placeholder="SMTP username">';
  html += '<input type="password" id="notif-smtp-pass" placeholder="SMTP password"></div>';
  html += '<div class="settings-input-row"><input type="text" id="notif-from" placeholder="From address (optional)">';
  html += '<input type="text" id="notif-to" placeholder="Recipient email"></div>';
  html += '<div style="font-size:11px;font-weight:600;color:var(--text-muted);margin:12px 0 4px;text-transform:uppercase;letter-spacing:0.04em">Webhook</div>';
  html += '<div class="settings-input-row"><input type="text" id="notif-webhook" placeholder="Webhook URL (optional)"></div>';
  html += '<div style="display:flex;gap:8px;margin-top:8px">';
  html += '<button class="btn-primary btn-sm" onclick="saveNotifications()">Save Notifications</button>';
  html += '<button class="btn-outline btn-sm" onclick="testNotification()">Send Test</button></div></div>';

  document.getElementById('modal-body').innerHTML = html;
  document.getElementById('modal-overlay').classList.add('visible');

  // Load current values
  try {
    const exc = await api('/api/config/excludes');
    renderExcludeList(exc.patterns || []);
  } catch { renderExcludeList([]); }

  try {
    const off = await api('/api/config/offsite');
    if (off.host) document.getElementById('offsite-host').value = off.host;
    if (off.path) document.getElementById('offsite-path').value = off.path;
    if (off.port) document.getElementById('offsite-port').value = off.port;
  } catch { }

  try {
    const drv = await api('/api/config/drives');
    if (drv.primary) document.getElementById('drive-primary').value = drv.primary;
    if (drv.secondary) document.getElementById('drive-secondary').value = drv.secondary;
    if (drv.mode) document.getElementById('drive-mode').value = drv.mode;
  } catch { }

  // Load retention config
  try {
    const ret = await api('/api/config/retention');
    document.getElementById('retention-mode').value = ret.mode || 'simple';
    document.getElementById('retention-days').value = ret.keep_days || 30;
    if (ret.tiered) {
      document.getElementById('retention-all').value = ret.tiered.all_days || 7;
      document.getElementById('retention-weekly').value = ret.tiered.weekly_days || 30;
      document.getElementById('retention-monthly').value = ret.tiered.monthly_days || 365;
    }
    toggleRetentionMode();
  } catch { }

  // Load auto-verify
  try {
    const av = await api('/api/config/auto_verify');
    document.getElementById('auto-verify-toggle').checked = av.enabled !== false;
    document.getElementById('auto-verify-toggle').onchange = saveAutoVerify;
  } catch { }

  // Load bandwidth limit
  try {
    const bw = await api('/api/config/bwlimit');
    if (bw.bwlimit) document.getElementById('bwlimit-input').value = bw.bwlimit;
  } catch { }

  // Load notification config
  try {
    const n = await api('/api/config/notifications');
    const e = n.email || {};
    if (e.smtp_host) document.getElementById('notif-smtp-host').value = e.smtp_host;
    if (e.smtp_port) document.getElementById('notif-smtp-port').value = e.smtp_port;
    if (e.smtp_user) document.getElementById('notif-smtp-user').value = e.smtp_user;
    if (e.smtp_pass) document.getElementById('notif-smtp-pass').value = e.smtp_pass;
    if (e.from_addr) document.getElementById('notif-from').value = e.from_addr;
    if (e.to_addr) document.getElementById('notif-to').value = e.to_addr;
    const w = n.webhook || {};
    if (w.url) document.getElementById('notif-webhook').value = w.url;
  } catch { }
}

function renderExcludeList(patterns) {
  const el = document.getElementById('exclude-list');
  if (!patterns.length) {
    el.innerHTML = '<div style="font-size:12px;color:var(--text-muted);margin-bottom:4px">No exclude patterns configured</div>';
    return;
  }
  let html = '<ul class="settings-list">';
  for (const p of patterns) {
    html += `<li><span>${p}</span><button class="btn-danger btn-sm" onclick="removeExclude('${p}')">Remove</button></li>`;
  }
  html += '</ul>';
  el.innerHTML = html;
}

async function addExclude() {
  const input = document.getElementById('exclude-input');
  const val = input.value.trim();
  if (!val) return;
  input.value = '';
  await addExcludeValue(val);
}

async function addExcludeValue(val) {
  try {
    const exc = await api('/api/config/excludes');
    const patterns = exc.patterns || [];
    if (!patterns.includes(val)) patterns.push(val);
    await api('/api/config/excludes', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ patterns }),
    });
    renderExcludeList(patterns);
    showToast(`Added exclude: ${val}`);
  } catch (e) { showToast(e.message, 'error'); }
}

async function removeExclude(val) {
  try {
    const exc = await api('/api/config/excludes');
    const patterns = (exc.patterns || []).filter(p => p !== val);
    await api('/api/config/excludes', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ patterns }),
    });
    renderExcludeList(patterns);
    showToast(`Removed exclude: ${val}`);
  } catch (e) { showToast(e.message, 'error'); }
}

async function saveOffsite() {
  try {
    const host = document.getElementById('offsite-host').value.trim();
    const path = document.getElementById('offsite-path').value.trim();
    const port = parseInt(document.getElementById('offsite-port').value) || 22;
    if (!host || !path) { showToast('Host and path are required', 'error'); return; }
    await api('/api/config/offsite', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ host, path, port }),
    });
    showToast('Off-site config saved');
    offsiteConfigured = true;
    loadSnapshots();
  } catch (e) { showToast(e.message, 'error'); }
}

async function saveDrives() {
  try {
    const primary = document.getElementById('drive-primary').value.trim();
    const secondary = document.getElementById('drive-secondary').value.trim();
    const mode = document.getElementById('drive-mode').value;
    if (!primary) { showToast('Primary drive path is required', 'error'); return; }
    await api('/api/config/drives', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ primary, secondary: secondary || null, mode }),
    });
    showToast('Drive config saved');
  } catch (e) { showToast(e.message, 'error'); }
}

function toggleRetentionMode() {
  const mode = document.getElementById('retention-mode').value;
  document.getElementById('retention-simple').style.display = mode === 'simple' ? 'block' : 'none';
  document.getElementById('retention-tiered').style.display = mode === 'tiered' ? 'block' : 'none';
}

async function saveRetention() {
  try {
    const mode = document.getElementById('retention-mode').value;
    const body = { mode, keep_days: parseInt(document.getElementById('retention-days').value) || 30 };
    if (mode === 'tiered') {
      body.tiered = {
        all_days: parseInt(document.getElementById('retention-all').value) || 7,
        weekly_days: parseInt(document.getElementById('retention-weekly').value) || 30,
        monthly_days: parseInt(document.getElementById('retention-monthly').value) || 365,
      };
    }
    await api('/api/config/retention', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    showToast('Retention policy saved');
  } catch (e) { showToast(e.message, 'error'); }
}

async function saveAutoVerify() {
  try {
    const enabled = document.getElementById('auto-verify-toggle').checked;
    await api('/api/config/auto_verify', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled }),
    });
    showToast(enabled ? 'Auto-verify enabled' : 'Auto-verify disabled');
  } catch (e) { showToast(e.message, 'error'); }
}

async function saveBwlimit() {
  try {
    const val = document.getElementById('bwlimit-input').value.trim() || null;
    await api('/api/config/bwlimit', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ bwlimit: val }),
    });
    showToast(val ? 'Bandwidth limit: ' + val : 'Bandwidth unlimited');
  } catch (e) { showToast(e.message, 'error'); }
}

async function saveNotifications() {
  try {
    const body = {
      email: {
        enabled: !!(document.getElementById('notif-smtp-host').value.trim() && document.getElementById('notif-to').value.trim()),
        smtp_host: document.getElementById('notif-smtp-host').value.trim(),
        smtp_port: parseInt(document.getElementById('notif-smtp-port').value) || 587,
        smtp_user: document.getElementById('notif-smtp-user').value.trim(),
        smtp_pass: document.getElementById('notif-smtp-pass').value,
        from_addr: document.getElementById('notif-from').value.trim(),
        to_addr: document.getElementById('notif-to').value.trim(),
      },
      webhook: {
        enabled: !!document.getElementById('notif-webhook').value.trim(),
        url: document.getElementById('notif-webhook').value.trim(),
      },
    };
    await api('/api/config/notifications', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    showToast('Notification settings saved');
  } catch (e) { showToast(e.message, 'error'); }
}

async function testNotification() {
  try {
    const r = await api('/api/config/notifications/test', { method: 'POST' });
    showToast(r.success ? 'Test notification sent!' : 'Failed: ' + (r.error || 'unknown'), r.success ? 'success' : 'error');
  } catch (e) { showToast(e.message, 'error'); }
}

// --- Compare Snapshots (Diff Viewer) ---
function openCompare() {
  pendingAction = null;
  document.getElementById('modal-title').textContent = 'Compare Snapshots';
  document.getElementById('modal-message').textContent = '';
  document.getElementById('modal-confirm-btn').style.display = 'none';

  let opts = snapshotList.map(s => `<option value="${s.name}">${s.name}</option>`).join('');
  let html = '<div class="diff-controls">';
  html += `<label>From:</label><select id="diff-from">${opts}</select>`;
  html += `<label>To:</label><select id="diff-to">${opts}</select>`;
  html += '<button class="btn-primary btn-sm" onclick="runDiff()">Compare</button>';
  html += '</div>';
  html += '<div id="diff-results"></div>';

  document.getElementById('modal-body').innerHTML = html;
  // Pre-select second option for "to" if available
  if (snapshotList.length > 1) {
    document.getElementById('diff-to').selectedIndex = 1;
  }
  document.getElementById('modal-overlay').classList.add('visible');
}

async function runDiff() {
  const from = document.getElementById('diff-from').value;
  const to = document.getElementById('diff-to').value;
  if (from === to) { showToast('Select two different snapshots', 'error'); return; }

  const el = document.getElementById('diff-results');
  el.innerHTML = '<div style="padding:12px;color:#64748b;">Comparing...</div>';

  try {
    const d = await api(`/api/snapshots/diff?from_snap=${from}&to_snap=${to}`);

    // --- Summary stats ---
    let html = `<div style="display:flex;gap:16px;margin-bottom:8px;font-size:13px;font-weight:600">
      <span style="color:var(--success)">+${d.total_added.toLocaleString()} added</span>
      <span style="color:var(--primary)">~${d.total_modified.toLocaleString()} modified</span>
      <span style="color:var(--danger)">&minus;${d.total_deleted.toLocaleString()} deleted</span>
      <span style="color:var(--text-muted)">${d.total_changed.toLocaleString()} total</span>
    </div>`;

    // --- Overall proportion bar ---
    if (d.total_changed > 0) {
      const aPct = d.total_added / d.total_changed * 100;
      const mPct = d.total_modified / d.total_changed * 100;
      const dPct = d.total_deleted / d.total_changed * 100;
      html += `<div style="display:flex;height:8px;border-radius:4px;overflow:hidden;margin-bottom:16px">`;
      if (aPct > 0) html += `<div style="width:${aPct}%;background:var(--success)"></div>`;
      if (mPct > 0) html += `<div style="width:${mPct}%;background:var(--primary)"></div>`;
      if (dPct > 0) html += `<div style="width:${dPct}%;background:var(--danger)"></div>`;
      html += `</div>`;
    }

    if (d.directories.length === 0) {
      html += '<div style="color:#64748b;padding:12px">No differences found</div>';
    } else {
      // --- Canvas for horizontal bar chart ---
      const cid = 'diff-chart-' + Date.now();
      html += `<canvas id="${cid}" height="0" style="width:100%;margin-bottom:14px"></canvas>`;

      // --- Directory list with inline bars ---
      const maxDir = d.directories[0] ? d.directories[0].added + d.directories[0].modified + d.directories[0].deleted : 1;
      html += '<div style="max-height:250px;overflow-y:auto">';
      for (const dir of d.directories) {
        const total = dir.added + dir.modified + dir.deleted;
        const barPct = total / maxDir * 100;
        const aPct = dir.added / total * 100;
        const mPct = dir.modified / total * 100;
        const dPct = dir.deleted / total * 100;
        const parts = [];
        if (dir.added) parts.push(`<span style="color:var(--success)">+${dir.added}</span>`);
        if (dir.modified) parts.push(`<span style="color:var(--primary)">~${dir.modified}</span>`);
        if (dir.deleted) parts.push(`<span style="color:var(--danger)">&minus;${dir.deleted}</span>`);

        html += `<div style="margin-bottom:6px">
          <div style="display:flex;justify-content:space-between;align-items:center;cursor:pointer;padding:4px 6px;border-radius:4px;background:#f8fafc"
               onclick="this.nextElementSibling.style.display=this.nextElementSibling.style.display==='none'?'block':'none'">
            <span style="font-weight:600;font-size:12px;min-width:40%">${escapeHtml(dir.dir)}/</span>
            <span style="font-size:11px;white-space:nowrap">${parts.join(' ')}</span>
          </div>
          <div style="height:4px;border-radius:2px;overflow:hidden;display:flex;margin:3px 6px 0;width:${barPct}%">
            ${dir.added ? `<div style="width:${aPct}%;background:var(--success)"></div>` : ''}
            ${dir.modified ? `<div style="width:${mPct}%;background:var(--primary)"></div>` : ''}
            ${dir.deleted ? `<div style="width:${dPct}%;background:var(--danger)"></div>` : ''}
          </div>
          <div style="display:none;padding:4px 0 0 12px;font-size:11px">`;
        for (const f of dir.sample_files) {
          const short = f.length > 80 ? '...' + f.slice(-77) : f;
          html += `<div style="padding:1px 0;color:#475569">${escapeHtml(short)}</div>`;
        }
        if (total > dir.sample_files.length) {
          html += `<div style="color:#94a3b8;padding:2px 0">...and ${total - dir.sample_files.length} more</div>`;
        }
        html += '</div></div>';
      }
      html += '</div>';

      el.innerHTML = html;

      // --- Draw horizontal bar chart on canvas ---
      drawDiffChart(cid, d.directories);
      return;
    }

    el.innerHTML = html;
  } catch (e) {
    el.innerHTML = `<div style="color:#ef4444">${escapeHtml(e.message)}</div>`;
  }
}

function drawDiffChart(canvasId, dirs) {
  const canvas = document.getElementById(canvasId);
  if (!canvas || dirs.length === 0) return;
  const cc = chartColors();
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  const barH = 18, gap = 4, padTop = 4, padLeft = 160, padRight = 60;
  const maxBars = Math.min(dirs.length, 8);
  const H = padTop + maxBars * (barH + gap);
  canvas.style.height = H + 'px';
  canvas.width = rect.width * dpr;
  canvas.height = H * dpr;
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);
  const W = rect.width;
  const barArea = W - padLeft - padRight;

  const maxVal = Math.max(...dirs.slice(0, maxBars).map(d => d.added + d.modified + d.deleted), 1);

  for (let i = 0; i < maxBars; i++) {
    const d = dirs[i];
    const total = d.added + d.modified + d.deleted;
    const y = padTop + i * (barH + gap);
    const w = (total / maxVal) * barArea;

    // Directory label
    ctx.fillStyle = cc.label;
    ctx.font = '11px Inter, sans-serif';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    const label = d.dir.length > 22 ? '...' + d.dir.slice(-19) : d.dir;
    ctx.fillText(label + '/', padLeft - 8, y + barH / 2);

    // Stacked horizontal bar
    let x = padLeft;
    const segments = [
      {val: d.added, color: '#22c55e'},
      {val: d.modified, color: '#3b82f6'},
      {val: d.deleted, color: '#ef4444'},
    ];
    for (const seg of segments) {
      if (seg.val <= 0) continue;
      const sw = (seg.val / total) * w;
      ctx.fillStyle = seg.color;
      ctx.beginPath();
      ctx.roundRect(x, y, Math.max(sw, 2), barH, 3);
      ctx.fill();
      x += sw;
    }

    // Count label
    ctx.fillStyle = cc.label;
    ctx.font = '11px Inter, sans-serif';
    ctx.textAlign = 'left';
    ctx.fillText(total.toLocaleString(), padLeft + w + 6, y + barH / 2);
  }
}

// --- File Browser (Selective Restore) ---
let browserSnap = '';
let browserPath = '';
let browserSelected = new Set();

function openBrowser(name) {
  browserSnap = name;
  browserPath = '';
  browserSelected = new Set();
  pendingAction = null;
  document.getElementById('modal-title').textContent = `Browse: ${name}`;
  document.getElementById('modal-message').textContent = '';
  document.getElementById('modal-confirm-btn').style.display = 'inline-block';
  document.getElementById('modal-confirm-btn').textContent = 'Restore Selected';
  pendingAction = () => doSelectiveRestore();
  document.getElementById('modal-body').innerHTML = '<div style="padding:12px;color:#64748b;">Loading...</div>';
  document.getElementById('modal-overlay').classList.add('visible');
  loadBrowserPath('');
}

async function loadBrowserPath(path, offset = 0) {
  browserPath = path;
  try {
    const data = await api(`/api/snapshots/${encodeURIComponent(browserSnap)}/browse?path=${encodeURIComponent(path)}&offset=${offset}&limit=500`);
    let html = '<div class="browser-breadcrumb">';
    html += `<a data-nav="">root</a>`;
    if (path) {
      const parts = path.split('/');
      for (let i = 0; i < parts.length; i++) {
        const partial = parts.slice(0, i + 1).join('/');
        html += ` / <a data-nav="${escapeHtml(partial)}">${escapeHtml(parts[i])}</a>`;
      }
    }
    html += '</div>';

    html += '<div class="browser-list">';
    const dl = p => `/api/snapshots/${encodeURIComponent(browserSnap)}/download?path=${encodeURIComponent(p)}`;
    for (const entry of data.entries) {   // server sorts: folders first
      const fullPath = path ? `${path}/${entry.name}` : entry.name;
      const checked = browserSelected.has(fullPath) ? 'checked' : '';
      const fp = escapeHtml(fullPath);
      let icon = '&#128196;', nav = '', extra = escapeHtml(entry.size_human || '');
      if (entry.type === 'dir') { icon = '&#128193;'; nav = fp; }
      if (entry.type === 'link') {
        icon = '&#128279;';
        if (entry.maps_to) {
          // A link into another tier: open the copy inside this same snapshot.
          nav = escapeHtml(entry.maps_to);
          extra = `→ ${escapeHtml(entry.maps_to)} (in this backup)`;
        } else {
          extra = `→ ${escapeHtml(entry.target)}`;
        }
      }
      const download = (entry.type === 'file' || entry.type === 'dir')
        ? `<a href="${dl(fullPath)}" title="${entry.type === 'dir' ? 'Download folder as .tar' : 'Download file'}" style="text-decoration:none">&#11015;</a>` : '';
      html += `<div class="browser-item">
        <input type="checkbox" ${checked} data-select="${fp}">
        <span class="browser-icon">${icon}</span>
        <span class="browser-name" ${nav ? `data-nav="${nav}" style="cursor:pointer;color:var(--primary)"` : ''}>${escapeHtml(entry.name)}</span>
        <span class="browser-size">${extra}</span>
        ${download}
      </div>`;
    }
    if (data.total === 0) {
      html += '<div class="browser-item" style="color:var(--text-muted)">Empty folder</div>';
    }
    html += '</div>';
    if (data.total > data.offset + data.entries.length || data.offset > 0) {
      const from = data.offset + 1, to = data.offset + data.entries.length;
      html += `<div style="margin-top:8px;font-size:12px;display:flex;gap:12px;align-items:center">
        <span style="color:var(--text-muted)">${from.toLocaleString()}–${to.toLocaleString()} of ${data.total.toLocaleString()}</span>
        ${data.offset > 0 ? `<a data-page="${Math.max(0, data.offset - data.limit)}" style="cursor:pointer;color:var(--primary)">&larr; Previous</a>` : ''}
        ${to < data.total ? `<a data-page="${to}" style="cursor:pointer;color:var(--primary)">Next &rarr;</a>` : ''}
      </div>`;
    }

    if (browserSelected.size > 0) {
      html += `<div style="margin-top:8px;font-size:12px;color:var(--text-muted)">${browserSelected.size} item(s) selected</div>`;
    }

    const body = document.getElementById('modal-body');
    body.innerHTML = html;
    // Delegate handlers off data-* attributes so paths never enter inline JS.
    body.querySelectorAll('[data-nav]').forEach(el =>
      el.addEventListener('click', () => loadBrowserPath(el.getAttribute('data-nav'))));
    body.querySelectorAll('[data-page]').forEach(el =>
      el.addEventListener('click', () => loadBrowserPath(path, parseInt(el.getAttribute('data-page'), 10))));
    body.querySelectorAll('[data-select]').forEach(el =>
      el.addEventListener('change', () => toggleBrowserSelect(el.getAttribute('data-select'), el.checked)));
  } catch (e) {
    document.getElementById('modal-body').innerHTML = `<div style="color:#ef4444">${escapeHtml(e.message)}</div>`;
  }
}

function toggleBrowserSelect(path, checked) {
  if (checked) browserSelected.add(path);
  else browserSelected.delete(path);
}

async function doSelectiveRestore() {
  if (browserSelected.size === 0) {
    showToast('No items selected', 'error');
    return;
  }
  try {
    await api(`/api/restore/${browserSnap}/selective`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paths: [...browserSelected], confirm: true }),
    });
    showToast('Selective restore started');
    checkJob();
  } catch (e) {
    showToast(e.message, 'error');
  }
}

// --- Init ---
async function refreshAll() {
  await Promise.all([loadHealth(), loadDisk(), loadSnapshots(), loadSchedule(), checkJob(), loadSmart(), loadTrend(), loadIdleDashboard()]);
}

refreshAll();
