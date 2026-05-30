# Backup Portal v2: Bug Fixes + Feature Additions

> **Status: COMPLETED / HISTORICAL.** Everything in this document has been
> implemented and shipped — the two bug fixes are live in `app.py` (search for
> the `BUG FIX 1` / `BUG FIX 2` comments) and all features are present. The
> line numbers and `/home/adam/backup-portal/` paths below are from the original
> planning snapshot and no longer match the current tree (everything now lives
> in `/home/adam/projects/backup-appliance/`). Kept for design rationale only.

## Overview
Detailed implementation reference for upgrading the DGX Spark Backup Portal with 2 bug fixes and 10 new features.

**Files to modify:**
- `/home/adam/backup-portal/app.py` (currently ~635 lines)
- `/home/adam/backup-portal/index.html` (currently ~811 lines)
- `/home/adam/backup.sh` (currently ~110 lines)

---

## BUG FIX 1: "Data Transferred" Stuck at 1.0 TB

### Problem
During backup, the "Data Transferred" stat shows a value (e.g., 1.0 TB) and stops updating, even though the backup is still running and the Drive Health card shows disk usage growing.

### Root Cause
**Backend** — `app.py` lines 467-469:
```python
progress_data = {
    "bytes_transferred": p.bytes_transferred if p else 0,
    "bytes_human": _human_size(p.bytes_transferred) if p else "0 B",
    ...
}
```
When rsync enters the linking phase (hard-linking unchanged files), it stops emitting progress lines. The `bytes_transferred` value freezes at the last rsync output. The backend detects staleness (`progress_stale` at line 458) and switches `speed` and `eta` to disk-based values, but `bytes_transferred` and `bytes_human` still show the stale rsync value.

Additionally, rsync's `--info=progress2` reports cumulative bytes *scanned*, not just bytes of changed data. For a 1.3 TB source, this can show 1.0 TB even when only ~24 GB of actual data changed.

**Frontend** — `index.html` lines 524-539:
The frontend does switch to `disk_used_human` during linking phase (line 531), but the label remains "Data Transferred" which is confusing.

### Fix

**`app.py` — lines 467-469** — Replace with:
```python
progress_data = {
    "bytes_transferred": disk_size if progress_stale else (p.bytes_transferred if p else 0),
    "bytes_human": _human_size(disk_size) if progress_stale else (_human_size(p.bytes_transferred) if p else "0 B"),
    "percent": p.percent if p else 0,
    "speed": p.speed if (p and not progress_stale) else disk_speed_str,
    "eta": p.eta if (p and not progress_stale) else "--",
    ...
}
```

**`index.html` — around line 531** — Add dynamic label change:
```javascript
// Inside the isLinking branch:
document.querySelector('#stat-bytes').closest('.stat-box')
  .querySelector('.stat-label').textContent = 'Disk Used';

// Inside the else (active transfer) branch:
document.querySelector('#stat-bytes').closest('.stat-box')
  .querySelector('.stat-label').textContent = 'Data Transferred';
```

---

## BUG FIX 2: Progress % Always 0% on Chart

### Problem
The green progress line in the Transfer Speed / Progress % chart always stays flat at 0%.

### Root Cause
**Backend** — `app.py` line 449:
```python
_current_job.disk_progress_history.append({
    "t": round(elapsed, 1),
    "bytes": disk_size,
    "pct": 0,          # ← HARDCODED TO ZERO
    "speed": speed_str,
    "files": 0,
})
```
Line 491 sends `disk_progress_history` (not `progress_history`) to the frontend:
```python
"progress_history": _current_job.disk_progress_history,
```
So the chart always receives `pct: 0` for every data point.

### Fix

**`app.py` — `RunningJob` dataclass (after line 63)** — Add field:
```python
disk_size_at_start: int = 0
```

**`app.py` — `_start_job()` (around line 298)** — Set initial disk size:
```python
job.disk_size_at_start = shutil.disk_usage(str(BACKUP_DST)).used
```

**`app.py` — line 449** — Replace `"pct": 0` with computed value:
```python
# Compute progress percentage
rsync_pct = p.percent if (p and now - p.timestamp <= 10) else 0
if rsync_pct == 0 and _current_job.disk_size_at_start > 0:
    source_size = _get_source_size()
    growth = max(0, disk_size - _current_job.disk_size_at_start)
    if source_size > 0:
        rsync_pct = min(99, round(growth / source_size * 100))

_current_job.disk_progress_history.append({
    "t": round(elapsed, 1),
    "bytes": disk_size,
    "pct": rsync_pct,
    "speed": speed_str,
    "files": p.files_transferred if p else 0,
})
```

**Frontend** — No changes needed. The chart already reads `h.pct` correctly (line 411).

---

## FEATURE 1: Snapshot Notes

### Purpose
Add labels/descriptions to snapshots (e.g., "before GPU driver update").

### Backend Changes (`app.py`)

**New constant:**
```python
NOTES_FILE = BACKUP_DST / ".snapshot_notes.json"
```

**New helpers:**
```python
def _load_notes() -> dict:
    if NOTES_FILE.exists():
        try:
            return json.loads(NOTES_FILE.read_text())
        except Exception:
            return {}
    return {}

def _save_notes(notes: dict):
    NOTES_FILE.write_text(json.dumps(notes, indent=2))
```

**New model:**
```python
class NoteRequest(BaseModel):
    note: str
```

**New endpoints:**
```python
@app.put("/api/snapshots/{name}/note")
def set_snapshot_note(name: str, req: NoteRequest):
    _validate_snapshot(name)
    notes = _load_notes()
    notes[name] = req.note
    _save_notes(notes)
    return {"name": name, "note": req.note}

@app.delete("/api/snapshots/{name}/note")
def delete_snapshot_note(name: str):
    _validate_snapshot(name)
    notes = _load_notes()
    notes.pop(name, None)
    _save_notes(notes)
    return {"name": name, "note": None}
```

**Modify `list_snapshots()` (~line 343):**
- Load notes at start: `notes = _load_notes()`
- Add to each snapshot dict: `"note": notes.get(entry.name, "")`

**Modify `delete_snapshot()` (~line 365):**
- After `shutil.rmtree()`: clean up notes for that snapshot

### Frontend Changes (`index.html`)

In `loadSnapshots()`, add an inline editable note per snapshot row:
- Small text input with placeholder "Add note..."
- On blur or Enter keypress, `PUT /api/snapshots/{name}/note`
- Style: subtle, muted text, small font

---

## FEATURE 2: Exclude Patterns

### Purpose
Configure directories/patterns to skip during backup (e.g., `node_modules`, `.venv`).

### Backend Changes (`app.py`)

**New constant:**
```python
CONFIG_FILE = HERE / "config.json"
```

**New helpers:**
```python
def _load_config() -> dict:
    if CONFIG_FILE.exists():
        try:
            return json.loads(CONFIG_FILE.read_text())
        except Exception:
            return {"excludes": []}
    return {"excludes": []}

def _save_config(cfg: dict):
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2))
```

**New model and endpoints:**
```python
class ExcludeRequest(BaseModel):
    patterns: list[str]

@app.get("/api/config/excludes")
def get_excludes():
    return {"patterns": _load_config().get("excludes", [])}

@app.put("/api/config/excludes")
def set_excludes(req: ExcludeRequest):
    cfg = _load_config()
    cfg["excludes"] = req.patterns
    _save_config(cfg)
    return {"patterns": req.patterns}
```

### Backup Script Changes (`backup.sh`)

Before the rsync commands (~line 22), add exclude pattern reading:
```bash
EXCLUDE_FILE="/home/adam/backup-portal/config.json"
EXCLUDE_ARGS=""
if [ -f "$EXCLUDE_FILE" ]; then
    EXCLUDES=$(python3 -c "
import json
try:
    cfg = json.load(open('$EXCLUDE_FILE'))
    for p in cfg.get('excludes', []):
        print(p)
except: pass
" 2>/dev/null)
    while IFS= read -r pattern; do
        [ -n "$pattern" ] && EXCLUDE_ARGS="$EXCLUDE_ARGS --exclude=$pattern"
    done <<< "$EXCLUDES"
fi
```

Then add `$EXCLUDE_ARGS` to both rsync invocations (lines 23 and 27).

### Frontend Changes (`index.html`)

- Add a "Settings" button (gear icon) in the actions bar
- Settings modal with:
  - List of current exclude patterns with "X" delete buttons
  - Input field + "Add" button for new patterns
  - Suggested patterns as quick-add chips: `node_modules`, `__pycache__`, `.venv`, `*.pyc`, `.git`

---

## FEATURE 3: Storage Trend Chart

### Purpose
Graph disk usage over time to predict when the drive will be full.

### Backend Changes (`app.py`)

**New constant:**
```python
DISK_HISTORY_FILE = BACKUP_DST / ".disk_history.json"
```

**New helpers:**
```python
def _load_disk_history() -> list[dict]:
    if DISK_HISTORY_FILE.exists():
        try:
            return json.loads(DISK_HISTORY_FILE.read_text())
        except Exception:
            return []
    return []

def _save_disk_history(history: list):
    DISK_HISTORY_FILE.write_text(json.dumps(history))

def _record_disk_usage():
    """Record current disk usage to history file."""
    try:
        usage = shutil.disk_usage(str(BACKUP_DST))
        history = _load_disk_history()
        history.append({
            "timestamp": datetime.now().isoformat(),
            "total": usage.total,
            "used": usage.used,
            "free": usage.free,
        })
        if len(history) > 365:
            history = history[-365:]
        _save_disk_history(history)
    except Exception:
        pass
```

**Call `_record_disk_usage()`** in `job_status()` when a job completes (~line 419, when `rc is not None`).

**New endpoint:**
```python
@app.get("/api/disk/history")
def disk_history():
    return _load_disk_history()
```

### Frontend Changes (`index.html`)

New "Storage Trend" card below Drive Health:
- Canvas chart: X-axis = date, Y-axis = used space (TB)
- Solid line showing actual usage over time
- Dashed projection line extrapolating to full capacity
- Label: "Estimated full: [date]" (or "N/A" if usage is stable/decreasing)
- Load data from `GET /api/disk/history` on page load

---

## FEATURE 4: Pre-restore Snapshot

### Purpose
Automatically take a safety snapshot before restoring, so the user can undo a restore.

### Backend Changes (`app.py`)

**Modify `start_restore()` (~line 393):**

Before starting the restore rsync, create a pre-restore snapshot:
```python
@app.post("/api/restore/{name}")
def start_restore(name: str, req: RestoreRequest):
    if not req.confirm:
        raise HTTPException(400, "Restore requires confirm=true")
    path = _validate_snapshot(name)

    # Create pre-restore safety snapshot
    pre_name = f"pre-restore-{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}"
    pre_path = BACKUP_DST / pre_name

    latest = BACKUP_DST / "latest"
    link_args = ["--link-dest", str(latest.resolve())] if latest.is_symlink() else []

    result = subprocess.run(
        ["rsync", "-a", "--no-inc-recursive", *link_args,
         str(BACKUP_SRC), str(pre_path)],
        capture_output=True, text=True, timeout=600
    )
    if result.returncode not in (0, 24):
        raise HTTPException(500, f"Failed to create safety snapshot: {result.stderr[:200]}")

    # Mark as pre-restore
    (pre_path / ".pre_restore_marker").write_text(
        json.dumps({"restoring_from": name, "created_at": datetime.now().isoformat()})
    )

    # Now start the actual restore
    job = _start_job("restore", [...], snapshot=name)
    return JSONResponse(status_code=202, content={
        "job_type": "restore", "snapshot": name,
        "pre_restore_snapshot": pre_name,
        "started_at": job.started_at.isoformat(),
    })
```

**Update `SNAPSHOT_PATTERN` (line 25):**
```python
SNAPSHOT_PATTERN = re.compile(r"^(pre-restore-)?\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}$")
```

**Modify `list_snapshots()`:**
- Check for `.pre_restore_marker` file in each snapshot
- Add `"is_pre_restore": True/False` to response

### Frontend Changes (`index.html`)

- Show amber "pre-restore" badge next to pre-restore snapshots
- Update `promptRestore()` message: "A safety snapshot of the current state will be created first. You can undo by restoring from the pre-restore snapshot."

---

## FEATURE 5: Backup Verification

### Purpose
Spot-check random files after backup to confirm integrity via checksum comparison.

### Backend Changes (`app.py`)

**New function:**
```python
import hashlib
import random

def _verify_snapshot(snapshot_path: Path, num_files: int = 20) -> dict:
    """Spot-check random files by comparing SHA-256."""
    all_files = []
    for root, dirs, files in os.walk(snapshot_path):
        dirs[:] = [d for d in dirs if not d.startswith('.')]
        for f in files:
            if f.startswith('.changes') or f.startswith('.pre_restore') or f.startswith('.verification'):
                continue
            full = Path(root) / f
            rel = full.relative_to(snapshot_path)
            src = BACKUP_SRC / rel
            if src.exists() and src.is_file():
                all_files.append((full, src, str(rel)))

    if not all_files:
        return {"checked": 0, "passed": 0, "failed": 0, "errors": [], "status": "no_files"}

    sample = random.sample(all_files, min(num_files, len(all_files)))
    passed, failed, errors = 0, 0, []

    for snap_file, src_file, rel in sample:
        try:
            snap_hash = hashlib.sha256(snap_file.read_bytes()).hexdigest()
            src_hash = hashlib.sha256(src_file.read_bytes()).hexdigest()
            if snap_hash == src_hash:
                passed += 1
            else:
                failed += 1
                errors.append({"file": rel, "reason": "checksum_mismatch"})
        except Exception as e:
            failed += 1
            errors.append({"file": rel, "reason": str(e)})

    return {
        "checked": len(sample), "passed": passed, "failed": failed,
        "errors": errors, "status": "pass" if failed == 0 else "fail",
    }
```

**New endpoint:**
```python
@app.post("/api/snapshots/{name}/verify")
def verify_snapshot(name: str):
    path = _validate_snapshot(name)
    result = _verify_snapshot(path)
    # Store results
    (path / ".verification.json").write_text(json.dumps(result, indent=2))
    return result
```

**Auto-verify on completion:** In `job_status()` when backup completes, spawn a background thread:
```python
if _current_job.job_type == "backup":
    latest = BACKUP_DST / "latest"
    if latest.is_symlink():
        snap = latest.resolve()
        threading.Thread(target=lambda: _verify_snapshot(snap), daemon=True).start()
```

**Include in snapshot list:** Check for `.verification.json` and include status in response.

### Frontend Changes (`index.html`)

- Small status indicator per snapshot: green checkmark (pass), red warning (fail), gray dash (not verified)
- "Verify" button per snapshot row
- Expandable details showing checked/passed/failed counts and error list

---

## FEATURE 6: Snapshot Diff Viewer

### Purpose
Compare changes between any two snapshots (not just vs. previous).

### Backend Changes (`app.py`)

**New endpoint:**
```python
@app.get("/api/snapshots/diff")
def snapshot_diff(from_snap: str, to_snap: str):
    from_path = _validate_snapshot(from_snap)
    to_path = _validate_snapshot(to_snap)

    result = subprocess.run(
        ["rsync", "-a", "--dry-run", "--itemize-changes", "--delete",
         f"{from_path}/", f"{to_path}/"],
        capture_output=True, text=True, timeout=120
    )

    added, modified, deleted = [], [], []
    for line in result.stdout.splitlines():
        line = line.strip()
        if len(line) < 12:
            continue
        action = line[:11]
        path = line[12:] if len(line) > 12 else ''
        if not path:
            continue
        if '*deleting' in action:
            deleted.append(path)
        elif action[0] == '>' or '+' in action:
            added.append(path)
        elif action[0] in '<.c':
            modified.append(path)

    return {
        "from": from_snap, "to": to_snap,
        "added": added[:500], "modified": modified[:500], "deleted": deleted[:500],
        "total_added": len(added), "total_modified": len(modified),
        "total_deleted": len(deleted),
        "truncated": len(added) > 500 or len(modified) > 500 or len(deleted) > 500,
    }
```

### Frontend Changes (`index.html`)

- "Compare Snapshots" button (in actions bar or as a separate card)
- Modal with two dropdown selectors populated with snapshot names
- "Compare" button triggers `GET /api/snapshots/diff?from=X&to=Y`
- Tabbed results panel: Added (green) / Modified (amber) / Deleted (red)
- Scrollable file lists with counts in tab headers

---

## FEATURE 7: Selective Restore

### Purpose
Restore a single file or directory instead of the entire projects directory.

### Backend Changes (`app.py`)

**New browse endpoint:**
```python
@app.get("/api/snapshots/{name}/browse")
def browse_snapshot(name: str, path: str = ""):
    snap_path = _validate_snapshot(name)
    browse_path = (snap_path / path).resolve()

    # Security: path must stay within snapshot
    if not str(browse_path).startswith(str(snap_path.resolve())):
        raise HTTPException(400, "Path traversal not allowed")
    if not browse_path.exists():
        raise HTTPException(404, "Path not found")

    if browse_path.is_file():
        stat = browse_path.stat()
        return {"type": "file", "name": browse_path.name,
                "size": stat.st_size, "size_human": _human_size(stat.st_size)}

    entries = []
    for entry in sorted(browse_path.iterdir()):
        if entry.name.startswith('.'):
            continue
        stat = entry.stat()
        entries.append({
            "name": entry.name,
            "type": "dir" if entry.is_dir() else "file",
            "size": stat.st_size if entry.is_file() else None,
            "size_human": _human_size(stat.st_size) if entry.is_file() else None,
        })
    return {"type": "dir", "path": path, "entries": entries}
```

**New selective restore endpoint:**
```python
class SelectiveRestoreRequest(BaseModel):
    paths: list[str]
    confirm: bool = False

@app.post("/api/restore/{name}/selective")
def start_selective_restore(name: str, req: SelectiveRestoreRequest):
    if not req.confirm:
        raise HTTPException(400, "Requires confirm=true")
    snap_path = _validate_snapshot(name)

    # Validate paths
    for p in req.paths:
        target = (snap_path / p).resolve()
        if not str(target).startswith(str(snap_path.resolve())):
            raise HTTPException(400, f"Invalid path: {p}")
        if not target.exists():
            raise HTTPException(404, f"Not found: {p}")

    # Build rsync include/exclude args
    include_args = []
    for p in req.paths:
        include_args.extend(["--include", p, "--include", f"{p}/**"])
    include_args.extend(["--exclude", "*"])

    cmd = ["rsync", "-a", "--info=progress2", "--no-inc-recursive",
           *include_args, f"{snap_path}/", str(BACKUP_SRC)]

    job = _start_job("restore", cmd, snapshot=name)
    return JSONResponse(status_code=202, content={
        "job_type": "selective_restore", "snapshot": name,
        "paths": req.paths, "started_at": job.started_at.isoformat(),
    })
```

### Frontend Changes (`index.html`)

- "Browse" button per snapshot row
- File browser modal:
  - Breadcrumb navigation at top
  - Directory listing (folders first, then files) with expand arrows
  - Lazy-load subdirectories via `GET /api/snapshots/{name}/browse?path=subdir`
  - Checkboxes next to each item
  - "Restore Selected" button at bottom
  - Confirmation dialog before executing

---

## FEATURE 8: Drive Health / SMART Monitoring

### Purpose
Monitor external drive health (temperature, errors, wear) to warn before failure.

### Prerequisite (One-time Manual Setup)
```bash
echo 'adam ALL=(root) NOPASSWD: /usr/sbin/smartctl' | sudo tee /etc/sudoers.d/backup-portal
```
The user must run this command since it requires sudo with password.

### Backend Changes (`app.py`)

**New function:**
```python
def _get_smart_data() -> dict | None:
    try:
        result = subprocess.run(
            ["sudo", "-n", "/usr/sbin/smartctl", "-a", "/dev/sda"],
            capture_output=True, text=True, timeout=10
        )
        if result.returncode > 2:
            return None

        data = {"attributes": {}}
        for line in result.stdout.splitlines():
            lower = line.lower()
            if "overall-health" in lower or "smart overall" in lower:
                data["health"] = "PASSED" if "PASSED" in line else "FAILED"
            elif "Temperature_Celsius" in line or "Temperature" in line:
                parts = line.split()
                for p in parts:
                    if p.isdigit() and 10 < int(p) < 100:
                        data["temperature_c"] = int(p)
                        break
            elif "Power_On_Hours" in line:
                parts = line.split()
                for p in parts:
                    if p.isdigit() and int(p) > 0:
                        data["power_on_hours"] = int(p)
                        break
            elif "Reallocated_Sector" in line:
                parts = line.split()
                data["reallocated_sectors"] = int(parts[-1]) if parts[-1].isdigit() else 0
            elif "Device Model" in line or "Model Number" in line:
                data["model"] = line.split(":", 1)[-1].strip()
            elif "Serial Number" in line:
                data["serial"] = line.split(":", 1)[-1].strip()
        return data
    except Exception:
        return None
```

**New endpoint:**
```python
@app.get("/api/drive/smart")
def drive_smart():
    data = _get_smart_data()
    if data is None:
        raise HTTPException(503, "SMART unavailable — run: echo 'adam ALL=(root) NOPASSWD: /usr/sbin/smartctl' | sudo tee /etc/sudoers.d/backup-portal")
    return data
```

### Frontend Changes (`index.html`)

Enhance Drive Health card:
- Below disk usage bar, add "Drive Status" subsection
- Show: Health (PASSED/FAILED), Temp (°C), Power-On Hours, Reallocated Sectors, Model
- Color coding: green for healthy, amber for warning thresholds, red for critical
- If 503 response, show small italicized setup instructions

---

## FEATURE 9: Off-site Copy

### Purpose
Rsync snapshots to a remote server for disaster recovery.

### Backend Changes (`app.py`)

**Config** — stored in `config.json` under `offsite` key:
```json
{
  "offsite": {
    "host": "user@remote-host",
    "path": "/backup/dgx-spark",
    "port": 22
  }
}
```

**New model:**
```python
class OffsiteConfig(BaseModel):
    host: str
    path: str
    port: int = 22
```

**New endpoints:**
```python
@app.get("/api/config/offsite")
def get_offsite():
    return _load_config().get("offsite", {})

@app.put("/api/config/offsite")
def set_offsite(req: OffsiteConfig):
    cfg = _load_config()
    cfg["offsite"] = req.dict()
    _save_config(cfg)
    return cfg["offsite"]

@app.post("/api/snapshots/{name}/offsite")
def sync_offsite(name: str):
    path = _validate_snapshot(name)
    offsite = _load_config().get("offsite")
    if not offsite:
        raise HTTPException(400, "Off-site not configured")

    remote = f"{offsite['host']}:{offsite['path']}/{name}/"
    cmd = ["rsync", "-a", "--info=progress2", "--no-inc-recursive",
           "-e", f"ssh -p {offsite.get('port', 22)} -o StrictHostKeyChecking=accept-new",
           f"{path}/", remote]

    job = _start_job("offsite_sync", cmd, snapshot=name)
    return JSONResponse(status_code=202, content={
        "job_type": "offsite_sync", "snapshot": name,
        "destination": remote, "started_at": job.started_at.isoformat(),
    })
```

### Frontend Changes (`index.html`)

- Off-site config section in settings modal (host, path, port inputs)
- "Off-site" button per snapshot (only shown when off-site is configured)
- Uses existing job monitor to show sync progress

---

## FEATURE 10: Second Drive Rotation

### Purpose
Support alternating backups between two external drives.

### Backend Changes (`app.py`)

**Config** — stored in `config.json` under `drives` key:
```json
{
  "drives": {
    "primary": "/mnt/external/dgx1-backup",
    "secondary": "/mnt/external/dgx1-backup2",
    "mode": "alternate",
    "last_used": "primary"
  }
}
```

**New endpoint:**
```python
@app.get("/api/drives")
def list_drives():
    cfg = _load_config()
    drive_cfg = cfg.get("drives", {"primary": str(BACKUP_DST)})
    drives = []
    for key in ["primary", "secondary"]:
        path = drive_cfg.get(key)
        if not path:
            continue
        mounted = os.path.ismount(path)
        if mounted:
            usage = shutil.disk_usage(path)
            drives.append({
                "role": key, "path": path, "mounted": True,
                "total": usage.total, "used": usage.used, "free": usage.free,
                "total_human": _human_size(usage.total),
                "used_human": _human_size(usage.used),
                "free_human": _human_size(usage.free),
            })
        else:
            drives.append({"role": key, "path": path, "mounted": False})
    return drives
```

**Dynamic destination:** Modify `start_backup()` to select drive based on rotation config and pass destination to backup script.

### Backup Script Changes (`backup.sh`)

Accept optional destination argument:
```bash
BACKUP_DST="${1:-/mnt/external/dgx1-backup}"
```

### Frontend Changes (`index.html`)

- Drive config section in settings modal (primary path, secondary path, rotation mode)
- Drive Health card shows both drives when configured
- Indicator badge: "Next: Primary" or "Next: Secondary"

---

## Implementation Order

| Priority | Item | Complexity | Files |
|----------|------|-----------|-------|
| 1 | Bug Fix 1: Data Transferred stuck | Low | app.py, index.html |
| 2 | Bug Fix 2: Progress % at 0% | Low | app.py |
| 3 | Feature 1: Snapshot Notes | Low | app.py, index.html |
| 4 | Feature 2: Exclude Patterns | Medium | app.py, backup.sh, index.html |
| 5 | Feature 3: Storage Trend | Medium | app.py, index.html |
| 6 | Feature 4: Pre-restore Snapshot | Medium | app.py, index.html |
| 7 | Feature 5: Backup Verification | Medium | app.py, index.html |
| 8 | Feature 6: Snapshot Diff | Medium | app.py, index.html |
| 9 | Feature 7: Selective Restore | High | app.py, index.html |
| 10 | Feature 8: SMART Monitoring | Medium | app.py, index.html (+ manual sudoers) |
| 11 | Feature 9: Off-site Copy | Medium | app.py, index.html |
| 12 | Feature 10: Drive Rotation | High | app.py, backup.sh, index.html |

## Verification Checklist

1. Start backup → "Data Transferred" updates throughout, chart green line rises
2. Add note to snapshot → persists after refresh
3. Add `node_modules` exclude → next backup skips it
4. Storage trend chart → shows data points after backup completes
5. Trigger restore → pre-restore snapshot appears first
6. Verify snapshot → shows pass/fail indicator
7. Compare two snapshots → diff viewer shows changes
8. Browse snapshot → select and restore single directory
9. Run sudoers command → SMART data appears in dashboard
10. Configure off-site → sync a snapshot to remote
11. Configure second drive → rotation alternates correctly
