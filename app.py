#!/usr/bin/env python3
"""DGX Spark Backup Portal — simple backup/restore web UI."""

import fcntl
from contextlib import asynccontextmanager
import hashlib
import hmac
import json
import os
import shlex
import socket
import stat as _stat
import pty
import random
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

import retention
import tiers

# --- Configuration ---
# The backup drive (Silver) holds snapshots of every source tier listed in config.json
# "sources" (defaults in tiers.py: Platinum = home folder, Gold = external SSD).
# Settings come from config.json; BACKUP_CONFIG / BACKUP_DST / BACKUP_SKIP_MOUNT_CHECK
# env overrides exist for tests. Network settings: see SECURITY.md.
HERE = Path(__file__).resolve().parent
CONFIG_FILE = Path(os.environ.get("BACKUP_CONFIG", str(HERE / "config.json")))
def _read_config_file() -> dict:
    try:
        return json.loads(CONFIG_FILE.read_text())
    except Exception:
        return {}
BACKUP_DST = Path(tiers.backup_dst(_read_config_file()))
LOCK_FILE = BACKUP_DST / ".backup.lock"
BACKUP_SCRIPT = HERE / "backup.sh"
BACKUP_LOG = BACKUP_DST / "backup.log"
SNAPSHOT_PATTERN = re.compile(r"^(pre-restore-)?\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}$")
PORT = int(os.environ.get("BACKUP_PORTAL_PORT", "8580"))
HOST = os.environ.get("BACKUP_PORTAL_HOST", "127.0.0.1")
# Optional shared secret. When set, every /api call needs it (cookie set by visiting
# /?token=<secret> once, or an "Authorization: Bearer <secret>" header).
PORTAL_TOKEN = os.environ.get("BACKUP_PORTAL_TOKEN", "")
_SKIP_MOUNT_CHECK = os.environ.get("BACKUP_SKIP_MOUNT_CHECK") == "1"
# rsync exit codes that still mean "the copy is good": 0 ok, 24 files vanished mid-copy
_RSYNC_OK = (0, 24)
NOTES_FILE = BACKUP_DST / ".snapshot_notes.json"
DISK_HISTORY_FILE = BACKUP_DST / ".disk_history.json"

# rsync --info=progress2 output pattern:
# "  1,234,567,890  45%  123.45MB/s    0:01:23  (xfr#1234, to-chk=5678/12345)"
RSYNC_PROGRESS_RE = re.compile(
    r"([\d,]+)\s+(\d+)%\s+([\d.]+\S+/s)\s+(\S+)\s+(?:\(xfr#(\d+),\s*to-chk=(\d+)/(\d+)\))?"
)

# --- Models ---
class RestoreRequest(BaseModel):
    confirm: bool = False
    tiers: list[str] | None = None  # None = every tier in the snapshot

class NoteRequest(BaseModel):
    note: str

class ExcludeRequest(BaseModel):
    patterns: list[str]

class OffsiteConfig(BaseModel):
    host: str
    path: str
    port: int = 22

class DriveConfig(BaseModel):
    primary: str = "/mnt/external/dgx1-backup"
    secondary: str | None = None
    mode: str = "alternate"  # alternate | manual

class SelectiveRestoreRequest(BaseModel):
    paths: list[str]
    confirm: bool = False

class PinRequest(BaseModel):
    pinned: bool

class ScheduleRequest(BaseModel):
    preset: str  # "every_2h"|"every_4h"|"every_6h"|"every_12h"|"daily"|"weekly"|"custom"
    cron_expression: str | None = None
    time: str | None = None       # "HH:MM" for daily/weekly
    day_of_week: int | None = None  # 0=Sun..6=Sat for weekly
    enabled: bool = True

@dataclass
class ProgressPoint:
    timestamp: float
    bytes_transferred: int
    percent: int
    speed: str
    eta: str
    files_transferred: int
    files_remaining: int
    files_total: int

@dataclass
class RunningJob:
    process: subprocess.Popen
    job_type: str  # "backup" | "restore" | "offsite_sync"
    started_at: datetime
    snapshot: str | None = None
    output_lines: list[str] = field(default_factory=list)
    progress: ProgressPoint | None = None
    progress_history: list[dict] = field(default_factory=list)
    phase: str = "initializing"  # initializing, scanning, transferring, finalizing, pruning, done
    disk_progress_history: list[dict] = field(default_factory=list)
    last_disk_size: int = 0
    last_disk_speed: float = 0.0
    last_disk_check: float = 0.0
    disk_size_at_start: int = 0

# --- State ---
_current_job: RunningJob | None = None
_job_lock = threading.Lock()
_size_cache: dict[str, int] = {}
_size_inflight: set[str] = set()

# External job tracking (for backups started outside the portal)
@dataclass
class ExternalJob:
    pid: int
    snapshot_name: str
    snapshot_path: Path
    detected_at: datetime
    source_size: int  # estimated total size of source
    size_history: list[dict] = field(default_factory=list)
    last_size: int = 0
    last_speed: float = 0.0  # bytes/sec

_external_job: ExternalJob | None = None
_external_lock = threading.RLock()  # re-entrant: job_status holds it while calling _update_external_job
_source_size_estimate: int = 0  # cached source size

# --- Config helpers ---
def _load_config() -> dict:
    if CONFIG_FILE.exists():
        try:
            return json.loads(CONFIG_FILE.read_text())
        except Exception:
            return {}
    return {}

def _save_config(cfg: dict):
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2))

def _load_notes() -> dict:
    if NOTES_FILE.exists():
        try:
            return json.loads(NOTES_FILE.read_text())
        except Exception:
            return {}
    return {}

def _save_notes(notes: dict):
    NOTES_FILE.write_text(json.dumps(notes, indent=2))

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

# --- Notifications ---
def _send_notification(subject: str, body: str):
    """Send failure notification via email and/or webhook. Never raises.

    Delegates to the shared notify module (also used by backup.sh) so the
    email/webhook logic lives in exactly one place.
    """
    try:
        from notify import send_notification as _send
        _send(_load_config().get("notifications", {}), subject, body)
    except Exception:
        pass

# --- Source size estimation ---
def _get_source_size() -> int:
    """Get or cache the source directory size (non-blocking)."""
    global _source_size_estimate
    if _source_size_estimate > 0:
        return _source_size_estimate
    for entry in sorted(BACKUP_DST.iterdir(), reverse=True):
        if entry.is_dir() and SNAPSHOT_PATTERN.match(entry.name):
            cached = _size_cache.get(entry.name)
            if cached:
                # _size_cache stores (unique_bytes, total_bytes) tuples; the
                # total apparent size of any snapshot ~= full source size.
                val = cached[1] if isinstance(cached, tuple) else cached
                if val:
                    _source_size_estimate = val
                    return val
    # No measured snapshot yet: sum the used space of each source's filesystem
    # (an over-estimate for Platinum, whose filesystem also holds the OS).
    total, seen = 0, set()
    for src in tiers.sources(_load_config()):
        try:
            dev = os.stat(src["path"]).st_dev
            if dev in seen:
                continue
            seen.add(dev)
            total += shutil.disk_usage(src["path"]).used
        except OSError:
            continue
    _source_size_estimate = total or 3_000_000_000_000
    return _source_size_estimate

# --- External rsync detection ---
def _detect_external_rsync() -> ExternalJob | None:
    """Detect rsync processes writing to our backup destination."""
    global _external_job
    try:
        # Use pgrep -x to match only processes named "rsync", then get their cmdlines
        result = subprocess.run(
            ["pgrep", "-x", "rsync"],
            capture_output=True, text=True, timeout=5
        )
        if result.returncode != 0 or not result.stdout.strip():
            return None
        for pid_str in result.stdout.strip().splitlines():
            try:
                pid = int(pid_str.strip())
                cmdline_path = Path(f"/proc/{pid}/cmdline")
                if not cmdline_path.exists():
                    continue
                cmdline = cmdline_path.read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="replace")
                if str(BACKUP_DST) not in cmdline:
                    continue
                for token in cmdline.split():
                    if token.startswith("-") or str(BACKUP_DST) not in token:
                        continue
                    p = Path(token.rstrip("/"))
                    # <dst>/<snapshot>/ (legacy) or <dst>/<snapshot>/<tier>/ (tiered)
                    for snap_path in (p, p.parent):
                        snap_name = snap_path.name.removeprefix(tiers.INPROGRESS_PREFIX)
                        if (snap_path.parent == BACKUP_DST and SNAPSHOT_PATTERN.match(snap_name)
                                and snap_path.exists()):
                            return ExternalJob(
                                pid=pid,
                                snapshot_name=snap_name,
                                snapshot_path=snap_path,
                                detected_at=datetime.now(),
                                source_size=_get_source_size(),
                            )
            except (ValueError, OSError):
                continue
    except Exception:
        pass
    return None

def _get_snapshot_size_fast(path: Path) -> int:
    """Get snapshot size using drive's used space (instant, no du)."""
    try:
        usage = shutil.disk_usage(str(BACKUP_DST))
        return usage.used
    except Exception:
        return 0

def _update_external_job():
    """Update external job size tracking."""
    global _external_job
    with _external_lock:
        if _external_job is None:
            return
        try:
            os.kill(_external_job.pid, 0)
        except ProcessLookupError:
            _external_job = None
            return
        current_size = _get_snapshot_size_fast(_external_job.snapshot_path)
        elapsed = (datetime.now() - _external_job.detected_at).total_seconds()
        if _external_job.last_size > 0 and _external_job.size_history:
            last_t = _external_job.size_history[-1]["t"]
            dt = elapsed - last_t
            if dt > 0:
                _external_job.last_speed = (current_size - _external_job.last_size) / dt
        _external_job.last_size = current_size
        _external_job.size_history.append({
            "t": round(elapsed, 1),
            "bytes": current_size,
            "pct": round(current_size / _external_job.source_size * 100) if _external_job.source_size else 0,
            "speed": _human_size(int(_external_job.last_speed)) + "/s" if _external_job.last_speed > 0 else "calculating...",
            "files": 0,
        })
        if len(_external_job.size_history) > 1800:
            _external_job.size_history = _external_job.size_history[-1200:]

# --- Helpers ---
def _validate_snapshot(name: str) -> Path:
    if not SNAPSHOT_PATTERN.match(name):
        raise HTTPException(400, "Invalid snapshot name format")
    path = BACKUP_DST / name
    if not path.exists() or not path.is_dir():
        raise HTTPException(404, "Snapshot not found")
    return path

def _lock_busy() -> bool:
    """True while backup.sh (or a portal restore) holds the backup drive's lock."""
    try:
        with open(LOCK_FILE, "a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(f, fcntl.LOCK_UN)
    except OSError:
        return False
    return False

class _DriveLock:
    """Hold the backup drive's lock for a short operation (delete, eject), or 409."""
    def __enter__(self):
        self.f = open(LOCK_FILE, "a")
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.f.close()
            raise HTTPException(409, "A backup or restore is running; try again when it has finished")
        return self
    def __exit__(self, *exc):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()

def _complete_snapshots() -> list[Path]:
    """Finished, date-named snapshots (not pre-restore), newest first."""
    out = [e for e in BACKUP_DST.iterdir()
           if e.is_dir() and not e.is_symlink() and e.name[:2] == "20"
           and SNAPSHOT_PATTERN.match(e.name) and tiers.is_complete(e)]
    return sorted(out, key=lambda e: e.name, reverse=True)

def _repoint_latest():
    """`latest` -> newest finished snapshot, as a RELATIVE link (works on any mount point)."""
    latest = BACKUP_DST / "latest"
    snaps = _complete_snapshots()
    tmp = BACKUP_DST / ".latest.tmp"
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    if snaps:
        tmp.symlink_to(snaps[0].name)
        os.replace(tmp, latest)
    elif latest.is_symlink():
        latest.unlink()

def _human_size(nbytes: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(nbytes) < 1024:
            return f"{nbytes:.1f} {unit}"
        nbytes /= 1024
    return f"{nbytes:.1f} PB"

def _drive_mounted() -> bool:
    return _SKIP_MOUNT_CHECK or os.path.ismount(str(BACKUP_DST))

def _excludes() -> list[str]:
    return list(_load_config().get("excludes", []))

def _exclude_args() -> list[str]:
    out = []
    for p in _excludes():
        out.extend(["--exclude", p])
    return out

def _snapshot_tiers(snap: Path, wanted: list[str] | None = None) -> list[dict]:
    """Tiers stored in a snapshot: [{name, path (live source), dir (in snapshot)}]."""
    found = tiers.snapshot_tiers(snap)
    if wanted is not None:
        unknown = set(wanted) - {t["name"] for t in found}
        if unknown:
            raise HTTPException(400, f"Snapshot has no tier(s): {', '.join(sorted(map(str, unknown)))}")
        found = [t for t in found if t["name"] in wanted]
    for t in found:
        if not t["path"]:
            raise HTTPException(500, f"Snapshot does not record a source path for tier {t['name']}")
    return found

def _split_tier_path(snap: Path, rel: str) -> tuple[dict, str]:
    """Map a snapshot-relative path to (tier, path relative to that tier)."""
    parts = Path(rel).parts
    for t in tiers.snapshot_tiers(snap):
        if t["name"] is None:                      # legacy: root = projects
            return t, rel
        if parts and parts[0] == t["name"]:
            return t, str(Path(*parts[1:])) if len(parts) > 1 else ""
    raise HTTPException(400, f"Path is not inside a tier folder: {rel}")

def _source_for(snap: Path, file_in_snapshot: Path) -> Path | None:
    """Live source path for a file inside a snapshot, or None (metadata, unknown tier)."""
    rel = file_in_snapshot.relative_to(snap)
    try:
        t, inner = _split_tier_path(snap, str(rel))
    except HTTPException:
        return None
    return Path(t["path"]) / inner if inner else None

# --- Schedule / crontab helpers ---
_CRON_MARKER = "# backup-portal-scheduler"
_PRESET_CRONS = {
    "every_2h": "0 */2 * * *",
    "every_4h": "0 */4 * * *",
    "every_6h": "0 */6 * * *",
    "every_12h": "0 */12 * * *",
}
# One cron field: digits, *, ranges, steps and lists only. No @macros, %, newlines or words,
# so a schedule can never smuggle a command into the crontab.
_CRON_FIELD_RE = re.compile(r"^[0-9*/,-]{1,40}$")
_DOW_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]

def _parse_time_str(time_str: str | None) -> tuple[int, int]:
    if not time_str:
        raise HTTPException(400, "Time is required for this preset (format: HH:MM)")
    parts = time_str.split(":")
    if len(parts) != 2:
        raise HTTPException(400, "Time must be HH:MM format")
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        raise HTTPException(400, "Time values must be numeric (HH:MM)")
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise HTTPException(400, "Invalid time values")
    return hour, minute

def _preset_to_cron(req: ScheduleRequest) -> str:
    if req.preset == "custom":
        if not req.cron_expression:
            raise HTTPException(400, "Custom preset requires cron_expression")
        parts = req.cron_expression.strip().split()
        if len(parts) != 5 or not all(_CRON_FIELD_RE.match(p) for p in parts):
            raise HTTPException(400, "Cron expression must be 5 fields of digits, *, /, - and , "
                                     "(min hour day-of-month month day-of-week), e.g. 0 2 * * *")
        return " ".join(parts)
    if req.preset in _PRESET_CRONS:
        return _PRESET_CRONS[req.preset]
    if req.preset == "daily":
        hour, minute = _parse_time_str(req.time)
        return f"{minute} {hour} * * *"
    if req.preset == "weekly":
        hour, minute = _parse_time_str(req.time)
        dow = req.day_of_week if req.day_of_week is not None else 0
        if not (0 <= dow <= 6):
            raise HTTPException(400, "day_of_week must be 0-6")
        return f"{minute} {hour} * * {dow}"
    raise HTTPException(400, f"Unknown preset: {req.preset}")

def _match_cron_field(field_expr: str, value: int) -> bool:
    if field_expr == "*":
        return True
    for part in field_expr.split(","):
        if "/" in part:
            base, step = part.split("/", 1)
            step = int(step)
            start = 0 if base == "*" else int(base)
            if step > 0 and value >= start and (value - start) % step == 0:
                return True
        elif "-" in part:
            lo, hi = part.split("-", 1)
            if int(lo) <= value <= int(hi):
                return True
        else:
            if int(part) == value:
                return True
    return False

def _compute_next_run(cron_expr: str) -> str | None:
    """Compute next run time from a 5-field cron expression."""
    try:
        parts = cron_expr.strip().split()
        if len(parts) != 5:
            return None
        min_f, hour_f, dom_f, month_f, dow_f = parts
        now = datetime.now()
        candidate = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
        for _ in range(10080):  # scan up to 7 days
            cron_dow = (candidate.weekday() + 1) % 7  # convert Mon=0 to Sun=0
            if (_match_cron_field(min_f, candidate.minute) and
                _match_cron_field(hour_f, candidate.hour) and
                _match_cron_field(dom_f, candidate.day) and
                _match_cron_field(month_f, candidate.month) and
                _match_cron_field(dow_f, cron_dow)):
                return candidate.isoformat()
            candidate += timedelta(minutes=1)
        return None
    except Exception:
        return None

def _humanize_cron(cron_expr: str) -> str:
    parts = cron_expr.strip().split()
    if len(parts) != 5:
        return cron_expr
    minute, hour, dom, month, dow = parts
    if dom == "*" and month == "*" and dow == "*":
        if minute == "0" and hour.startswith("*/"):
            return f"Every {hour.split('/')[1]} hours"
        if hour != "*" and minute != "*" and not hour.startswith("*/"):
            try:
                h, m = int(hour), int(minute)
                ampm = "AM" if h < 12 else "PM"
                h12 = h % 12 or 12
                return f"Daily at {h12}:{m:02d} {ampm}"
            except ValueError:
                pass
    if dom == "*" and month == "*" and dow != "*":
        try:
            d, h, m = int(dow), int(hour), int(minute)
            ampm = "AM" if h < 12 else "PM"
            h12 = h % 12 or 12
            return f"Weekly on {_DOW_NAMES[d]} at {h12}:{m:02d} {ampm}"
        except (ValueError, IndexError):
            pass
    return cron_expr

def _read_crontab() -> list[str]:
    try:
        result = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=5)
        if result.returncode != 0:
            return []
        return result.stdout.splitlines()
    except Exception:
        return []

def _write_crontab(lines: list[str]):
    content = "\n".join(lines) + "\n"
    proc = subprocess.run(
        ["crontab", "-"], input=content, capture_output=True, text=True, timeout=5
    )
    if proc.returncode != 0:
        raise HTTPException(500, f"Failed to write crontab: {proc.stderr.strip()}")

def _get_backup_cron_line(lines: list[str]) -> tuple[int | None, str | None]:
    """Find the backup-portal-managed cron line."""
    # Only the line carrying our marker: never touch another tool's backup.sh job.
    for i, line in enumerate(lines):
        if line.rstrip().endswith(_CRON_MARKER):
            return i, line
    return None, None

def _get_latest_target() -> str | None:
    latest = BACKUP_DST / "latest"
    if latest.is_symlink():
        return latest.resolve().name
    return None

def _parse_progress(line: str) -> ProgressPoint | None:
    m = RSYNC_PROGRESS_RE.search(line)
    if not m:
        return None
    bytes_transferred = int(m.group(1).replace(",", ""))
    percent = int(m.group(2))
    speed = m.group(3)
    eta = m.group(4)
    files_xfr = int(m.group(5)) if m.group(5) else 0
    files_remaining = int(m.group(6)) if m.group(6) else 0
    files_total = int(m.group(7)) if m.group(7) else 0
    return ProgressPoint(
        timestamp=time.time(),
        bytes_transferred=bytes_transferred,
        percent=percent,
        speed=speed,
        eta=eta,
        files_transferred=files_xfr,
        files_remaining=files_remaining,
        files_total=files_total,
    )

## _read_output replaced by _read_pty_output (defined after _start_job)

def _read_pty_output(fd: int, job: RunningJob):
    """Background thread to read from pty file descriptor."""
    buf = b""
    try:
        while True:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            # Split on \r or \n
            while b"\r" in buf or b"\n" in buf:
                r_idx = buf.find(b"\r")
                n_idx = buf.find(b"\n")
                if r_idx == -1:
                    idx = n_idx
                elif n_idx == -1:
                    idx = r_idx
                else:
                    idx = min(r_idx, n_idx)
                line = buf[:idx].decode("utf-8", errors="replace").strip()
                buf = buf[idx + 1:]
                if not line:
                    continue
                job.output_lines.append(line)
                if len(job.output_lines) > 500:
                    job.output_lines = job.output_lines[-300:]
                p = _parse_progress(line)
                if p:
                    job.progress = p
                    job.phase = "transferring"
                    if (not job.progress_history
                            or p.timestamp - job.progress_history[-1]["t"] >= 2):
                        job.progress_history.append({
                            "t": round(p.timestamp - job.started_at.timestamp(), 1),
                            "bytes": p.bytes_transferred,
                            "pct": p.percent,
                            "speed": p.speed,
                            "files": p.files_transferred,
                        })
                        if len(job.progress_history) > 1800:
                            job.progress_history = job.progress_history[-1200:]
                elif "building file list" in line.lower() or "scanning" in line.lower():
                    job.phase = "scanning"
                elif "deleting" in line.lower():
                    job.phase = "finalizing"
    finally:
        os.close(fd)

def _start_job(job_type: str, cmd: list[str], snapshot: str | None = None, env: dict | None = None):
    global _current_job
    with _job_lock:
        if _current_job and _current_job.process.poll() is None:
            raise HTTPException(409, f"A {_current_job.job_type} is already running")
        if not _drive_mounted():
            raise HTTPException(503, "Backup drive is not mounted")
        # Use a pseudo-terminal so rsync outputs progress in real-time
        master_fd, slave_fd = pty.openpty()
        proc = subprocess.Popen(
            cmd, stdout=slave_fd, stderr=slave_fd, close_fds=True,
            start_new_session=True, env=env,
        )
        os.close(slave_fd)  # parent doesn't need the slave side
        job = RunningJob(
            process=proc,
            job_type=job_type,
            started_at=datetime.now(),
            snapshot=snapshot,
            disk_size_at_start=shutil.disk_usage(str(BACKUP_DST)).used,
        )
        reader = threading.Thread(target=_read_pty_output, args=(master_fd, job), daemon=True)
        reader.start()
        _current_job = job
    return job

def _compute_size(name: str, path: Path):
    """Compute snapshot's unique size and total apparent size in background."""
    try:
        # Unique size: files with link count == 1 (exclusive to this snapshot)
        result = subprocess.run(
            ["find", str(path), "-type", "f", "-links", "1", "-printf", "%s\\n"],
            capture_output=True, text=True, timeout=300,
        )
        unique = 0
        if result.returncode == 0:
            unique = sum(int(ln) for ln in result.stdout.strip().splitlines() if ln)
        # Total apparent size
        result2 = subprocess.run(
            ["du", "-sb", str(path)], capture_output=True, text=True, timeout=300,
        )
        total = 0
        if result2.returncode == 0:
            parts = result2.stdout.split()
            if parts:
                try:
                    total = int(parts[0])
                except ValueError:
                    pass
        # Store both: use unique as primary, total as secondary
        _size_cache[name] = (unique, total)
    except Exception:
        _size_cache[name] = None
    finally:
        _size_inflight.discard(name)

# --- Backup verification ---
def _verify_candidates(snapshot_path: Path) -> list[tuple[Path, Path, str]]:
    """(file in snapshot, live source file, display path) for every comparable file.

    Hidden directories are skipped to keep the walk affordable; a file whose source
    is gone (deleted since, or its tier unplugged) is not a candidate.
    """
    out = []
    for t in tiers.snapshot_tiers(snapshot_path):
        for root, dirs, files in os.walk(t["dir"]):
            dirs[:] = [d for d in dirs if not d.startswith('.')
                       and not (t["name"] is None and Path(root) == snapshot_path and d == "_system")]
            for f in files:
                if Path(root) == snapshot_path and f.startswith('.'):
                    continue  # snapshot metadata (.changes.*, .layout.json, ...)
                full = Path(root) / f
                src = Path(t["path"]) / full.relative_to(t["dir"])
                if src.is_file():
                    out.append((full, src, str(full.relative_to(snapshot_path))))
    return out

def _sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()   # streams; no whole-file read

def _compare_file(snap_file: Path, src_file: Path) -> str:
    """"pass", "changed_since" (the live file was modified after the backup, which is not
    a backup fault), or a failure reason."""
    try:
        s, l = snap_file.stat(), src_file.stat()
        if s.st_mtime_ns != l.st_mtime_ns or s.st_size != l.st_size:
            return "changed_since"
        return "pass" if _sha256(snap_file) == _sha256(src_file) else "checksum_mismatch"
    except Exception as e:
        return str(e)

def _verify_snapshot(snapshot_path: Path, num_files: int = 20) -> dict:
    """Spot-check random files by comparing SHA-256 checksums."""
    all_files = _verify_candidates(snapshot_path)

    if not all_files:
        return {"checked": 0, "passed": 0, "failed": 0, "errors": [], "status": "no_files"}

    sample = random.sample(all_files, min(num_files, len(all_files)))
    passed, failed, errors = 0, 0, []

    for snap_file, src_file, rel in sample:
        r = _compare_file(snap_file, src_file)
        if r == "pass":
            passed += 1
        elif r != "changed_since":
            failed += 1
            errors.append({"file": rel, "reason": r})

    result = {
        "checked": len(sample), "passed": passed, "failed": failed,
        "errors": errors, "status": "pass" if failed == 0 else "fail",
    }
    # Store results
    try:
        (snapshot_path / ".verification.json").write_text(json.dumps(result, indent=2))
    except Exception:
        pass
    return result

# --- SMART monitoring ---
def _get_smart_data() -> dict | None:
    """Get SMART data from the external drive."""
    try:
        # Drive letters move when USB drives are replugged: resolve the disk behind the mount.
        src = subprocess.run(["findmnt", "-no", "SOURCE", str(BACKUP_DST)],
                             capture_output=True, text=True, timeout=5).stdout.strip()
        if not src:
            return None
        disk = subprocess.run(["lsblk", "-no", "PKNAME", src],
                              capture_output=True, text=True, timeout=5).stdout.strip()
        device = f"/dev/{disk}" if disk else src
        result = subprocess.run(
            ["sudo", "-n", "/usr/sbin/smartctl", "-a", device],
            capture_output=True, text=True, timeout=10
        )
        if result.returncode > 2:
            return None

        data = {}
        for line in result.stdout.splitlines():
            lower = line.lower()
            if "overall-health" in lower or "smart overall" in lower:
                data["health"] = "PASSED" if "PASSED" in line else "FAILED"
            elif "temperature_celsius" in lower or ("temperature" in lower and ":" in line):
                parts = line.split()
                for p in parts:
                    if p.isdigit() and 10 < int(p) < 100:
                        data["temperature_c"] = int(p)
                        break
            elif "power_on_hours" in lower:
                parts = line.split()
                for p in parts:
                    if p.isdigit() and int(p) > 0:
                        data["power_on_hours"] = int(p)
                        break
            elif "reallocated_sector" in lower:
                parts = line.split()
                if parts and parts[-1].isdigit():
                    data["reallocated_sectors"] = int(parts[-1])
            elif "device model" in lower or "model number" in lower:
                data["model"] = line.split(":", 1)[-1].strip()
            elif "serial number" in lower:
                data["serial"] = line.split(":", 1)[-1].strip()
        return data
    except Exception:
        return None

# --- Tier helpers ---
def _tier_available(src: dict) -> bool:
    if not Path(src["path"]).is_dir():
        return False
    return _SKIP_MOUNT_CHECK or not src.get("mount") or os.path.ismount(src["mount"])

def _newest_tier_dir(tier_name: str, exclude: Path | None = None) -> Path | None:
    """Newest regular snapshot that contains this tier (for --link-dest / estimates)."""
    best = None
    for e in BACKUP_DST.iterdir():
        if (e.is_dir() and not e.is_symlink() and e.name[:2] == "20"
                and SNAPSHOT_PATTERN.match(e.name) and e != exclude and (e / tier_name).is_dir()):
            if best is None or e.name > best.name:
                best = e
    return best / tier_name if best else None

def _tiers_status() -> list[dict]:
    latest = BACKUP_DST / "latest"
    last = {}
    if _drive_mounted() and latest.is_symlink():
        last = (tiers.read_layout(latest.resolve()) or {}).get("tiers", {})
    out = []
    for src in tiers.sources(_load_config()):
        avail = _tier_available(src)
        row = {**src, "available": avail, "last_backup": last.get(src["name"])}
        if avail:
            u = shutil.disk_usage(src["path"])
            row.update(total=u.total, used=u.used, free=u.free,
                       used_human=_human_size(u.used), total_human=_human_size(u.total))
        out.append(row)
    return out

def _silver_capacity() -> dict:
    """Will Silver keep holding Platinum + Gold with the history the age policy promises?

    Checks, worst first:
      - free space below the retention guard (the next backup deletes history first)
      - a full copy of the sources no longer fits above the guard
      - the guard deleted snapshots recently (history is shorter than keep_days)
      - a full copy uses most of the usable space, or recent growth reaches the guard soon
    The full-copy figure is the sources' used space: an upper bound, since excludes are not subtracted.
    """
    cfg = _load_config()
    ret = {**_DEFAULT_RETENTION, **cfg.get("retention", {})}
    min_free = float(ret.get("min_free_pct", 10))
    keep_days = int(ret.get("keep_days", 30)) if ret.get("mode", "simple") == "simple" \
        else int(ret.get("tiered", {}).get("monthly_days", 365))
    u = shutil.disk_usage(str(BACKUP_DST))
    reserve = int(u.total * min_free / 100)
    usable = u.total - reserve            # what backups may fill before the guard starts deleting
    headroom = u.free - reserve           # room left before the guard starts deleting
    free_pct = u.free / u.total * 100 if u.total else 100.0

    srcs, unplugged = [], []
    for t in _tiers_status():
        if t.get("available") and t.get("used") is not None:
            srcs.append({"label": t["label"], "used": t["used"], "used_human": _human_size(t["used"])})
        else:
            unplugged.append(t["label"])
    full_copy = sum(s["used"] for s in srcs)
    full_copy_pct = round(full_copy / usable * 100, 1) if usable > 0 else None

    # Growth of Silver's used space over the last 14 days of history (pruning dips ignored)
    growth_per_day = None
    days_to_guard = None
    cutoff = datetime.now() - timedelta(days=14)
    hist = []
    for h in _load_disk_history():
        try:
            ts = datetime.fromisoformat(h["timestamp"])
        except (KeyError, ValueError):
            continue
        if ts >= cutoff:
            hist.append((ts, h["used"]))
    if len(hist) >= 2:
        span_days = (hist[-1][0] - hist[0][0]).total_seconds() / 86400
        if span_days >= 1:
            grew = sum(max(0, b[1] - a[1]) for a, b in zip(hist, hist[1:]))
            growth_per_day = int(grew / span_days)
            if growth_per_day > 0:
                days_to_guard = max(0, round(headroom / growth_per_day, 1))

    # History depth and recent pruning by the free-space guard
    snaps = []
    pinned = set(cfg.get("pinned_snapshots", []))
    for e in BACKUP_DST.iterdir():
        m = SNAPSHOT_PATTERN.match(e.name)
        if m and e.is_dir() and not e.is_symlink() and e.name not in pinned:
            try:
                snaps.append(datetime.strptime(e.name.removeprefix("pre-restore-"), "%Y-%m-%d_%H-%M-%S"))
            except ValueError:
                pass
    history_days = round((datetime.now() - min(snaps)).total_seconds() / 86400, 1) if snaps else 0
    events = []
    ef = BACKUP_DST / ".retention-events.json"
    if ef.exists():
        try:
            events = json.loads(ef.read_text())
        except Exception:
            events = []
    recent = []
    for ev in events:
        try:
            if datetime.fromisoformat(ev["time"]).replace(tzinfo=None) >= datetime.now() - timedelta(days=30):
                recent.append(ev)
        except (KeyError, ValueError):
            continue
    last_prune = recent[-1] if recent else None

    issues = []  # (level, message)
    if free_pct < min_free:
        issues.append(("critical", f"Only {free_pct:.1f}% free, below the {min_free:g}% guard. "
                                   "The next backup deletes the oldest snapshots first."))
    if usable > 0 and full_copy > usable:
        issues.append(("critical", f"A full copy of the sources (up to {_human_size(full_copy)}) may no longer fit in the "
                                   f"{_human_size(usable)} usable above the guard."))
    if last_prune:
        n = sum(len(ev.get("removed", [])) for ev in recent)
        issues.append(("warning", f"The free-space guard deleted {n} snapshot{'s' if n != 1 else ''} in the last "
                                  f"30 days (last on {last_prune['time'][:10]}), so history is shorter than "
                                  f"{keep_days} days."))
    if full_copy_pct is not None and 80 <= full_copy_pct <= 100:
        issues.append(("warning", f"A full copy of the sources needs up to {full_copy_pct:.0f}% of the usable space, "
                                  "leaving little room for history."))
    if days_to_guard is not None and days_to_guard < 14 and free_pct >= min_free:
        issues.append(("warning", f"At the recent growth of {_human_size(growth_per_day)}/day, the guard starts "
                                  f"deleting history in about {days_to_guard:g} days."))
    if unplugged:
        issues.append(("info", f"{' and '.join(unplugged)} not plugged in, so the full-copy figure leaves "
                               f"{'it' if len(unplugged) == 1 else 'them'} out."))
    levels = [lvl for lvl, _ in issues]
    status = "critical" if "critical" in levels else "warning" if "warning" in levels else "ok"
    return {
        "status": status,
        "label": {"ok": "Healthy", "warning": "Watch", "critical": "Low"}[status],
        "issues": [{"level": lvl, "message": msg} for lvl, msg in issues],
        "total": u.total, "used": u.used, "free": u.free, "free_pct": round(free_pct, 1),
        "min_free_pct": min_free, "reserve": reserve, "usable": usable,
        "headroom": headroom, "headroom_human": _human_size(max(0, headroom)),
        "usable_human": _human_size(usable), "free_human": _human_size(u.free),
        "full_copy": full_copy, "full_copy_human": _human_size(full_copy), "full_copy_pct": full_copy_pct,
        "sources": srcs, "unplugged": unplugged,
        "growth_per_day": growth_per_day,
        "growth_per_day_human": _human_size(growth_per_day) + "/day" if growth_per_day else None,
        "days_to_guard": days_to_guard,
        "keep_days": keep_days, "history_days": history_days, "snapshot_count": len(snaps),
        "last_prune": last_prune, "prunes_30d": len(recent),
    }

def _steps_script(steps: list[tuple[str, list[str]]]) -> list[str]:
    """bash command running each (label, argv) in order; stops at the first real failure."""
    import shlex
    lines = ["set -uo pipefail", "worst=0"]
    for label, argv in steps:
        lines += [
            f"echo {shlex.quote(label)}",
            " ".join(shlex.quote(a) for a in argv),
            "rc=$?",
            'if [ "$rc" -ne 0 ] && [ "$rc" -ne 24 ]; then echo "FAILED (rsync exit $rc)"; exit "$rc"; fi',
        ]
    lines.append('echo "Done."')
    return ["/bin/bash", "-c", "\n".join(lines)]

def _ensure_idle():
    if _current_job and _current_job.process.poll() is None:
        raise HTTPException(409, f"A {_current_job.job_type} is already running")
    if _lock_busy() or _detect_external_rsync():
        raise HTTPException(409, "A backup is running")

def _locked(cmd: list[str]) -> list[str]:
    """Run a job under the backup drive's lock, so cron's backup.sh (same lock) can never
    start retention or a copy while a restore is reading from or writing to the drive."""
    return ["flock", "-n", "-E", "75", str(LOCK_FILE), *cmd]

def _own_state_excludes(tier_path: str) -> list[str]:
    """Exclude the portal's own settings and state when restoring the tier that holds them."""
    try:
        rel = HERE.relative_to(Path(tier_path).resolve())
    except ValueError:
        return []
    out = []
    for f in ("config.json", ".insights_usage.json", ".insights_space.json",
              ".copper_state.json", ".copper_status.json", "copper.log"):
        out += ["--exclude", f"/{rel}/{f}"]
    return out

# --- App ---
@asynccontextmanager
async def _lifespan(_app):
    import insights as _insights
    _insights.start()
    yield

app = FastAPI(title="Backup Appliance Portal")

# --- Request guard (see SECURITY.md) ---
def _allowed_hosts() -> set[str]:
    """Host names this portal answers to. Blocks DNS rebinding: a web page on another
    site cannot reach the portal under a name it controls. Extra names (a Tailscale or
    DNS name) are ADDED with a comma list in BACKUP_PORTAL_ALLOWED_HOSTS; "*" disables the check."""
    extra = {h.strip().lower() for h in os.environ.get("BACKUP_PORTAL_ALLOWED_HOSTS", "").split(",") if h.strip()}
    if "*" in extra:
        return {"*"}
    hosts = {"localhost", "127.0.0.1", "::1", "testserver"} | extra
    hn = socket.gethostname().lower()
    hosts |= {hn, f"{hn}.local"}
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=5).stdout
        hosts |= {ip.lower() for ip in out.split()}
    except Exception:
        pass
    return hosts

_ALLOWED_HOSTS = _allowed_hosts()
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

def _request_token(request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.cookies.get("bp_token", "")

@app.middleware("http")
async def _guard(request, call_next):
    host = request.headers.get("host", "").lower()
    host = host[1:].split("]")[0] if host.startswith("[") else host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    if "*" not in _ALLOWED_HOSTS and host not in _ALLOWED_HOSTS:
        return JSONResponse(status_code=403, content={
            "detail": f"Host '{host}' is not allowed. Add it to BACKUP_PORTAL_ALLOWED_HOSTS."})
    path = request.url.path
    if PORTAL_TOKEN and path.startswith("/api/"):
        if not hmac.compare_digest(_request_token(request), PORTAL_TOKEN):
            return JSONResponse(status_code=401, content={
                "detail": "Not signed in: open the portal once as /?token=<your token>"})
    # CSRF: a page on another site can make a browser send a simple POST here, but it
    # cannot add a custom header without a CORS preflight, which this portal never allows.
    if request.method not in _SAFE_METHODS and request.headers.get("x-backup-portal") != "1":
        return JSONResponse(status_code=403, content={
            "detail": "Missing X-Backup-Portal: 1 header (cross-site request protection)"})
    return await call_next(request)

def _page(name: str, token: str | None):
    resp = FileResponse(HERE / name, headers={"Cache-Control": "no-cache"})
    if PORTAL_TOKEN and token and hmac.compare_digest(token, PORTAL_TOKEN):
        resp.set_cookie("bp_token", token, httponly=True, samesite="strict", max_age=90 * 86400)
    return resp

@app.get("/")
def serve_frontend(token: str | None = None):
    return _page("index.html", token)

# --- Storage insights (live I/O, capacity history, space map, backup history) ---
import insights  # noqa: E402
app.include_router(insights.router)

app.router.lifespan_context = _lifespan    # start the Insights samplers with the app

@app.get("/insights")
def serve_insights(token: str | None = None):
    return _page("insights.html", token)

@app.get("/api/health")
def health():
    mounted = _drive_mounted()
    return {"status": "ok" if mounted else "degraded", "drive_mounted": mounted}

@app.post("/api/drive/eject")
def eject_drive():
    if not _drive_mounted():
        raise HTTPException(400, "Drive is not mounted")
    if _lock_busy():
        raise HTTPException(409, "Cannot eject while a backup or restore is running")
    # Block if a job is running
    if _current_job and _current_job.process.poll() is None:
        raise HTTPException(409, "Cannot eject while a backup/restore is running")
    ext = _detect_external_rsync()
    if ext:
        raise HTTPException(409, "Cannot eject while an external backup is running")
    # Sync filesystem buffers then unmount
    try:
        subprocess.run(["sync"], timeout=30)
        result = subprocess.run(
            ["umount", str(BACKUP_DST)],
            capture_output=True, text=True, timeout=30
        )
        if result.returncode != 0:
            # Never fall back to a lazy unmount: it reports success while writes are still
            # pending, and unplugging then can corrupt the filesystem. Say what is busy.
            holders = subprocess.run(["fuser", "-vm", str(BACKUP_DST)],
                                     capture_output=True, text=True, timeout=10)
            busy = " ".join((holders.stderr + holders.stdout).split())[:400]
            raise HTTPException(409, f"Drive is busy, NOT ejected; do not unplug. {result.stderr.strip()} {busy}".strip())
        return {"ejected": True, "message": "Drive safely ejected. You can unplug it now."}
    except subprocess.TimeoutExpired:
        raise HTTPException(500, "Unmount timed out — drive may be busy")

@app.get("/api/disk")
def disk_usage():
    if not _drive_mounted():
        raise HTTPException(503, "Backup drive is not mounted")
    usage = shutil.disk_usage(str(BACKUP_DST))
    return {
        "total": usage.total,
        "used": usage.used,
        "free": usage.free,
        "percent_used": round(usage.used / usage.total * 100, 1),
        "total_human": _human_size(usage.total),
        "used_human": _human_size(usage.used),
        "free_human": _human_size(usage.free),
    }

@app.get("/api/tiers")
def tiers_status():
    """Platinum/Gold sources: availability, usage, and how the latest backup went."""
    return _tiers_status()

@app.get("/api/silver-capacity")
def silver_capacity():
    """Silver free-space check: room for a full copy of Platinum + Gold plus the promised history."""
    if not _drive_mounted():
        raise HTTPException(503, "Backup drive is not mounted")
    return _silver_capacity()

@app.get("/api/disk/history")
def disk_history():
    return _load_disk_history()

@app.get("/api/snapshots")
def list_snapshots():
    if not _drive_mounted():
        raise HTTPException(503, "Backup drive is not mounted")
    latest_target = _get_latest_target()
    notes = _load_notes()
    pinned_set = set(_load_config().get("pinned_snapshots", []))
    snapshots = []
    for entry in sorted(BACKUP_DST.iterdir(), reverse=True):
        if entry.is_dir() and SNAPSHOT_PATTERN.match(entry.name):
            size = _size_cache.get(entry.name)
            if size is None and entry.name not in _size_inflight:
                _size_inflight.add(entry.name)
                threading.Thread(
                    target=_compute_size, args=(entry.name, entry), daemon=True
                ).start()
            # Check for pre-restore marker
            is_pre_restore = (entry / ".pre_restore_marker").exists()
            # Check verification status
            verification = None
            vfile = entry / ".verification.json"
            if vfile.exists():
                try:
                    verification = json.loads(vfile.read_text()).get("status")
                except Exception:
                    pass
            # Parse date from name (strip pre-restore- prefix if present)
            date_part = entry.name
            if date_part.startswith("pre-restore-"):
                date_part = date_part[len("pre-restore-"):]
            # size is (unique_bytes, total_bytes) tuple or None
            if isinstance(size, tuple):
                unique_bytes, total_bytes = size
                # Detect if this was a full backup (no modified/deleted in changes)
                is_full = False
                cj = entry / ".changes.json"
                if cj.exists():
                    try:
                        cd = json.loads(cj.read_text())
                        if cd.get("total_modified", 0) == 0 and cd.get("total_deleted", 0) == 0:
                            is_full = True
                    except Exception:
                        pass
                if is_full:
                    # Full backup: show total content size
                    size_bytes = total_bytes
                    size_human = _human_size(total_bytes)
                    total_human = None
                else:
                    # Incremental: show unique data with total as context
                    size_bytes = unique_bytes
                    size_human = _human_size(unique_bytes)
                    total_human = _human_size(total_bytes)
            elif size is not None:
                size_bytes = size
                size_human = _human_size(size)
                total_human = None
            else:
                size_bytes = None
                size_human = None
                total_human = None
            snapshots.append({
                "name": entry.name,
                "date": datetime.strptime(date_part, "%Y-%m-%d_%H-%M-%S").isoformat(),
                "size_bytes": size_bytes,
                "size_human": size_human,
                "total_size_human": total_human,
                "is_latest": entry.name == latest_target,
                "is_pre_restore": is_pre_restore,
                "note": notes.get(entry.name, ""),
                "verification": verification,
                "pinned": entry.name in pinned_set,
                "complete": tiers.is_complete(entry),
                # tier folders in this snapshot; [] for a pre-tier (projects-only) snapshot
                "tiers": [t["name"] for t in tiers.snapshot_tiers(entry) if t["name"]],
            })
    return snapshots

@app.delete("/api/snapshots/{name}")
def delete_snapshot(name: str):
    path = _validate_snapshot(name)
    # Don't delete while a job is running — a backup hard-links against the
    # `latest` target, and removing it (or its source) mid-run corrupts the
    # in-progress snapshot.
    if _current_job and _current_job.process.poll() is None:
        raise HTTPException(409, "Cannot delete a snapshot while a backup/restore is running")
    if _detect_external_rsync():
        raise HTTPException(409, "Cannot delete a snapshot while an external backup is running")
    pinned = set(_load_config().get("pinned_snapshots", []))
    if name in pinned:
        raise HTTPException(403, "Cannot delete a pinned snapshot. Unpin it first.")
    with _DriveLock():
        # Hide it first (one rename), so a slow delete never leaves a half-deleted folder
        # that looks like a snapshot; retention.force_rm copes with read-only directories.
        doomed = BACKUP_DST / f"{tiers.INPROGRESS_PREFIX}deleting-{name}"
        os.rename(path, doomed)
        retention.force_rm(doomed)
        _repoint_latest()
    _size_cache.pop(name, None)
    # Clean up notes
    notes = _load_notes()
    if name in notes:
        del notes[name]
        _save_notes(notes)
    return {"deleted": name}

# --- File search across snapshots ---
@app.get("/api/search")
def search_files(q: str, limit: int = 100):
    if not q or len(q) < 2:
        raise HTTPException(400, "Query must be at least 2 characters")
    if not _drive_mounted():
        raise HTTPException(503, "Backup drive is not mounted")
    results = []
    snapshots = sorted(
        [e for e in BACKUP_DST.iterdir() if e.is_dir() and SNAPSHOT_PATTERN.match(e.name)],
        reverse=True,
    )
    q_lower = q.lower()
    for snap in snapshots:
        changes_txt = snap / ".changes.txt"
        if not changes_txt.exists():
            continue
        try:
            with open(changes_txt) as f:
                for line in f:
                    parsed = tiers.parse_change_line(line)
                    if not parsed:
                        continue
                    change_type, fpath = parsed
                    if q_lower in fpath.lower():
                        results.append({"snapshot": snap.name, "path": fpath, "change_type": change_type})
                        if len(results) >= limit:
                            break
        except Exception:
            continue
        if len(results) >= limit:
            break
    return {"query": q, "total": len(results), "results": results}

# --- Snapshot notes ---
@app.put("/api/snapshots/{name}/note")
def set_snapshot_note(name: str, req: NoteRequest):
    _validate_snapshot(name)
    notes = _load_notes()
    if req.note.strip():
        notes[name] = req.note.strip()
    else:
        notes.pop(name, None)
    _save_notes(notes)
    return {"name": name, "note": req.note.strip()}

@app.delete("/api/snapshots/{name}/note")
def delete_snapshot_note(name: str):
    _validate_snapshot(name)
    notes = _load_notes()
    notes.pop(name, None)
    _save_notes(notes)
    return {"name": name, "note": None}

# --- Snapshot pinning ---
@app.put("/api/snapshots/{name}/pin")
def pin_snapshot(name: str, req: PinRequest):
    _validate_snapshot(name)
    cfg = _load_config()
    pinned = set(cfg.get("pinned_snapshots", []))
    if req.pinned:
        pinned.add(name)
    else:
        pinned.discard(name)
    cfg["pinned_snapshots"] = sorted(pinned)
    _save_config(cfg)
    return {"name": name, "pinned": req.pinned}

# --- Exclude patterns ---
@app.get("/api/config/excludes")
def get_excludes():
    return {"patterns": _load_config().get("excludes", [])}

@app.put("/api/config/excludes")
def set_excludes(req: ExcludeRequest):
    cfg = _load_config()
    cfg["excludes"] = req.patterns
    _save_config(cfg)
    return {"patterns": req.patterns}

# --- Retention config ---
_DEFAULT_RETENTION = {"mode": "simple", "keep_days": 30, "min_free_pct": 10,
                      "tiered": {"all_days": 7, "weekly_days": 30, "monthly_days": 365}}

@app.get("/api/config/retention")
def get_retention():
    cfg = _load_config()
    return {**_DEFAULT_RETENTION, **cfg.get("retention", {})}

@app.put("/api/config/retention")
def set_retention(req: dict):
    cfg = _load_config()
    retention = {**_DEFAULT_RETENTION, **cfg.get("retention", {})}
    if "min_free_pct" in req:
        retention["min_free_pct"] = max(0, min(50, int(req["min_free_pct"])))
    def days(v, lo=1, hi=3650):
        try:
            v = int(v)
        except (TypeError, ValueError):
            raise HTTPException(400, f"Not a number of days: {v!r}")
        if not lo <= v <= hi:
            raise HTTPException(400, f"Days must be between {lo} and {hi} (0 would delete all history)")
        return v
    if "mode" in req:
        if req["mode"] not in ("simple", "tiered"):
            raise HTTPException(400, "mode must be 'simple' or 'tiered'")
        retention["mode"] = req["mode"]
    if "keep_days" in req:
        retention["keep_days"] = days(req["keep_days"])
    if "tiered" in req and isinstance(req["tiered"], dict):
        a = days(req["tiered"].get("all_days", 7))
        w = days(req["tiered"].get("weekly_days", 30), lo=a)
        m = days(req["tiered"].get("monthly_days", 365), lo=w)
        retention["tiered"] = {"all_days": a, "weekly_days": w, "monthly_days": m}
    cfg["retention"] = retention
    _save_config(cfg)
    return retention

# --- Auto-verify config ---
@app.get("/api/config/auto_verify")
def get_auto_verify():
    return {"enabled": _load_config().get("auto_verify", True)}

@app.put("/api/config/auto_verify")
def set_auto_verify(req: dict):
    cfg = _load_config()
    cfg["auto_verify"] = bool(req.get("enabled", True))
    _save_config(cfg)
    return {"enabled": cfg["auto_verify"]}

# --- Bandwidth limit config ---
@app.get("/api/config/bwlimit")
def get_bwlimit():
    return {"bwlimit": _load_config().get("bwlimit")}

@app.put("/api/config/bwlimit")
def set_bwlimit(req: dict):
    cfg = _load_config()
    cfg["bwlimit"] = req.get("bwlimit") or None
    _save_config(cfg)
    return {"bwlimit": cfg["bwlimit"]}

# --- Notification config ---
@app.get("/api/config/notifications")
def get_notifications():
    cfg = _load_config().get("notifications", {})
    # Mask password in response
    result = {
        "email": {**cfg.get("email", {}), "smtp_pass": "***" if cfg.get("email", {}).get("smtp_pass") else ""},
        "webhook": cfg.get("webhook", {}),
    }
    return result

@app.put("/api/config/notifications")
def set_notifications(req: dict):
    cfg = _load_config()
    notif = cfg.get("notifications", {})
    if "email" in req:
        existing_email = notif.get("email", {})
        new_email = req["email"]
        # "***" means "keep the stored password", but only for the same server and user:
        # otherwise anyone who can reach the portal could send it to a server they control.
        if new_email.get("smtp_pass") == "***":
            same = all(new_email.get(k) == existing_email.get(k) for k in ("smtp_host", "smtp_user", "smtp_port"))
            if not same and existing_email.get("smtp_pass"):
                raise HTTPException(400, "The mail server or user changed: enter the password again")
            new_email["smtp_pass"] = existing_email.get("smtp_pass", "")
        notif["email"] = new_email
    if "webhook" in req:
        notif["webhook"] = req["webhook"]
    cfg["notifications"] = notif
    _save_config(cfg)
    return {"saved": True}

@app.post("/api/config/notifications/test")
def test_notification():
    try:
        _send_notification(
            "Backup Portal Test",
            f"This is a test notification from DGX Spark Backup Manager at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}.",
        )
        return {"success": True}
    except Exception as e:
        return {"success": False, "error": str(e)}

# --- Off-site config ---
@app.get("/api/config/offsite")
def get_offsite():
    return _load_config().get("offsite", {})

@app.put("/api/config/offsite")
def set_offsite(req: OffsiteConfig):
    if not re.fullmatch(r"(?:[A-Za-z0-9._-]+@)?[A-Za-z0-9.-]+", req.host) or req.host.startswith("-"):
        raise HTTPException(400, "host must look like user@hostname or hostname")
    if not re.fullmatch(r"/[A-Za-z0-9._/ -]*", req.path) or ".." in req.path:
        raise HTTPException(400, "path must be an absolute path without '..'")
    if not 1 <= req.port <= 65535:
        raise HTTPException(400, "port must be 1-65535")
    cfg = _load_config()
    cfg["offsite"] = req.model_dump()
    _save_config(cfg)
    return cfg["offsite"]

# --- Drive config ---
@app.get("/api/config/drives")
def get_drive_config():
    return _load_config().get("drives", {"primary": str(BACKUP_DST)})

@app.put("/api/config/drives")
def set_drive_config(req: DriveConfig):
    cfg = _load_config()
    cfg["drives"] = req.model_dump()
    _save_config(cfg)
    return cfg["drives"]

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

# --- Backup estimate ---
@app.post("/api/backup/estimate")
def backup_estimate():
    if not _drive_mounted():
        raise HTTPException(503, "Backup drive is not mounted")
    files_to_transfer = total_bytes = total_files = 0
    per_tier = []
    for src in tiers.sources(_load_config()):
        if not _tier_available(src):
            per_tier.append({"name": src["name"], "available": False})
            continue
        # Compare the source with the newest copy of this tier: the diff is what tonight adds
        prev = _newest_tier_dir(src["name"])
        dest = f"{prev}/" if prev else f"{BACKUP_DST}/dry-run-target/{src['name']}/"
        cmd = ["rsync", "-a", "-x", "--dry-run", "--stats", "--no-inc-recursive",
               *_exclude_args(), f"{src['path']}/", dest]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired:
            raise HTTPException(504, f"Estimation timed out on the {src['label']} tier")
        t_files = t_bytes = t_total = 0
        for line in result.stdout.splitlines():
            if "Number of regular files transferred" in line:
                m = re.search(r"([\d,]+)", line.split(":")[-1])
                if m:
                    t_files = int(m.group(1).replace(",", ""))
            elif "Total transferred file size" in line:
                m = re.search(r"([\d,]+)", line.split(":")[-1])
                if m:
                    t_bytes = int(m.group(1).replace(",", ""))
            elif "Number of files" in line and "reg:" in line:
                m = re.search(r"reg:\s*([\d,]+)", line)
                if m:
                    t_total = int(m.group(1).replace(",", ""))
        files_to_transfer += t_files
        total_bytes += t_bytes
        total_files += t_total
        per_tier.append({"name": src["name"], "available": True, "files_to_transfer": t_files,
                         "total_bytes": t_bytes, "total_human": _human_size(t_bytes),
                         "full_copy": prev is None})
    return {
        "files_to_transfer": files_to_transfer,
        "total_bytes": total_bytes,
        "total_human": _human_size(total_bytes),
        "total_files": total_files,
        "tiers": per_tier,
    }

# --- Backup ---
@app.post("/api/backup")
def start_backup():
    ext = _detect_external_rsync()
    if ext:
        raise HTTPException(409, "An external backup is already running")
    cfg = _load_config()
    bwlimit = cfg.get("bwlimit")
    env = None
    if bwlimit:
        env = {**os.environ, "BWLIMIT": bwlimit}
    job = _start_job("backup", ["/bin/bash", str(BACKUP_SCRIPT), str(BACKUP_DST)], env=env)
    return JSONResponse(
        status_code=202,
        content={"job_type": "backup", "started_at": job.started_at.isoformat()},
    )

# --- Restore (with pre-restore safety snapshot) ---
@app.post("/api/restore/{name}")
def start_restore(name: str, req: RestoreRequest):
    """Restore whole tiers from a snapshot (all of them unless req.tiers is given).

    Runs as one background job: first a safety snapshot (pre-restore-<now>) of every
    tier about to be overwritten, then rsync --delete of each tier back to its source.
    Exclude patterns are passed to both, so excluded paths (live databases, caches)
    are neither copied nor deleted.
    """
    if not req.confirm:
        raise HTTPException(400, "Restore requires confirm=true")
    path = _validate_snapshot(name)
    if not tiers.is_complete(path):
        raise HTTPException(409, "This snapshot did not finish, so it cannot be restored as a whole. "
                                 "Copy single files from it with Browse instead.")
    _ensure_idle()
    targets = _snapshot_tiers(path, req.tiers)
    if not targets:
        raise HTTPException(400, "Snapshot contains no tiers to restore")
    for t in targets:
        if not Path(t["path"]).is_dir():
            raise HTTPException(409, f"Restore target {t['path']} is not available (drive unplugged?)")

    pre_name = f"pre-restore-{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}"
    pre_path = BACKUP_DST / pre_name
    # Built under a hidden name and renamed only after every safety copy succeeded, so a
    # failed or stopped safety copy never looks like a usable undo point.
    pre_work = BACKUP_DST / f"{tiers.INPROGRESS_PREFIX}{pre_name}"
    pre_work.mkdir()
    keys = [t["name"] or "projects" for t in targets]   # legacy snapshot -> "projects" folder
    (pre_work / tiers.LAYOUT_FILE).write_text(json.dumps({
        "layout": "tiered", "version": 2, "excludes": _excludes(),
        "tiers": {k: {"path": t["path"], "status": "ok", "exit": 0} for k, t in zip(keys, targets)},
    }, indent=2))
    (pre_work / ".pre_restore_marker").write_text(json.dumps({
        "restoring_from": name, "tiers": keys, "created_at": datetime.now().isoformat()}))

    # The excludes in force when the snapshot was taken (not today's): a path excluded
    # then must not be --deleted now. Plus the portal's own state, so restoring the tier
    # that holds this app does not roll back its settings, pins and schedule.
    excl = []
    for p in tiers.snapshot_excludes(path, _load_config()):
        excl += ["--exclude", p]
    steps = []
    for key, t in zip(keys, targets):
        link = ["--link-dest", str(t["dir"])]   # the snapshot being restored: most files match it
        prev = _newest_tier_dir(key)
        if prev and prev != t["dir"]:
            link += ["--link-dest", str(prev)]
        steps.append((f"Safety snapshot of {t['path']} -> {pre_name}/{key}/",
                      ["rsync", "-a", "-H", "-x", "--info=progress2", "--no-inc-recursive",
                       *link, *excl, f"{t['path']}/", f"{pre_work}/{key}/"]))
    steps.append((f"Safety snapshot complete: {pre_name}",
                  ["bash", "-c", 'date -Iseconds > "$1/.complete" && mv -T "$1" "$2"', "_",
                   str(pre_work), str(pre_path)]))
    for t in targets:
        own = _own_state_excludes(t["path"])
        # --delete only when that tier finished cleanly at backup time: from an
        # "incomplete" tier it would delete live files the backup could not read.
        delete = ["--delete"] if t.get("status", "ok") == "ok" else []
        steps.append((f"Restoring {t['path']} from {name}" + ("" if delete else " (no deletions: tier was incomplete)"),
                      ["rsync", "-a", "-H", "-x", *delete, "--info=progress2", "--no-inc-recursive",
                       *excl, *own, f"{t['dir']}/", f"{t['path']}/"]))
    job = _start_job("restore", _locked(_steps_script(steps)), snapshot=name)
    return JSONResponse(
        status_code=202,
        content={
            "job_type": "restore",
            "snapshot": name,
            "tiers": keys,
            "pre_restore_snapshot": pre_name,
            "started_at": job.started_at.isoformat(),
        },
    )

# --- Selective restore ---
@app.post("/api/restore/{name}/selective")
def start_selective_restore(name: str, req: SelectiveRestoreRequest):
    """Copy chosen files/folders back to their tier's source. Never deletes anything.

    Paths are snapshot-relative as the browser shows them, e.g.
    platinum/projects/hcls-ai-factory/README.md or gold/media.
    """
    if not req.confirm:
        raise HTTPException(400, "Selective restore requires confirm=true")
    snap_path = _validate_snapshot(name)
    _ensure_idle()

    groups: dict[str, tuple[dict, list[str]]] = {}
    for p in req.paths:
        target = (snap_path / p).resolve()
        if not str(target).startswith(str(snap_path.resolve()) + os.sep):
            raise HTTPException(400, f"Invalid path: {p}")
        if not target.exists():
            raise HTTPException(404, f"Not found in snapshot: {p}")
        t, inner = _split_tier_path(snap_path, p)
        if not Path(t["path"]).is_dir():
            raise HTTPException(409, f"Restore target {t['path']} is not available (drive unplugged?)")
        groups.setdefault(str(t["dir"]), (t, []))[1].append(inner)

    import tempfile
    stamp = datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
    steps = []
    for t, inners in groups.values():
        # --files-from takes names literally (no *, ? or [ ] wildcards), unlike --include.
        filt = []
        if "" not in inners:            # "" = the whole tier folder was selected
            lst = tempfile.NamedTemporaryFile("w", prefix="restore-", suffix=".txt", delete=False)
            lst.write("\n".join(inners) + "\n")
            lst.close()
            filt = ["-r", f"--files-from={lst.name}"]
        # Files that get replaced are kept on the backup drive, not lost.
        keep = BACKUP_DST / "restore-overwritten" / stamp / (t["name"] or "projects")
        steps.append((f"Restoring {len(inners)} item(s) to {t['path']} (replaced files kept in {keep})",
                      ["rsync", "-a", "-H", "--info=progress2", "--no-inc-recursive",
                       "--backup", f"--backup-dir={keep}",
                       *filt, *_own_state_excludes(t["path"]), f"{t['dir']}/", f"{t['path']}/"]))

    job = _start_job("restore", _locked(_steps_script(steps)), snapshot=name)
    return JSONResponse(
        status_code=202,
        content={
            "job_type": "selective_restore",
            "snapshot": name,
            "paths": req.paths,
            "started_at": job.started_at.isoformat(),
        },
    )

# --- Browse snapshot ---
def _inside_snapshot(name: str, path: str) -> tuple[Path, Path]:
    """(snapshot dir, resolved target) or 400/404. Symlinks are followed only when they
    stay inside the snapshot, so a link to /etc or to the live drive is never served."""
    snap_path = _validate_snapshot(name)
    root = snap_path.resolve()
    target = (snap_path / path).resolve()
    if target != root and not str(target).startswith(str(root) + os.sep):
        raise HTTPException(400, "Path is outside the snapshot")
    if not target.exists():
        raise HTTPException(404, "Path not found in snapshot")
    return snap_path, target

def _link_in_snapshot(snap: Path, link_target: str) -> str | None:
    """Where an absolute symlink's target lives inside this snapshot, if it points into a
    tier (e.g. /mnt/external/micron-x10/ai/x -> gold/ai/x). Lets the browser follow links
    that, read literally, point at the live drive instead of the copy."""
    if not link_target.startswith("/"):
        return None
    best = None
    for t in tiers.snapshot_tiers(snap):
        src = t["path"].rstrip("/")
        if t["name"] and (link_target == src or link_target.startswith(src + "/")):
            if best is None or len(src) > len(best[0]):
                best = (src, t["name"])
    if not best:
        return None
    rest = link_target[len(best[0]):].lstrip("/")
    return f"{best[1]}/{rest}" if rest else best[1]

@app.get("/api/snapshots/{name}/browse")
def browse_snapshot(name: str, path: str = "", offset: int = 0, limit: int = 500):
    """One folder of a snapshot, a page at a time (folders can hold millions of entries).

    Entries: name, type (dir | file | link | other), size, mtime; links also carry their
    target and, when it points into a tier of this snapshot, `maps_to` (the copy's path).
    """
    snap_path, browse_path = _inside_snapshot(name, path)
    limit = max(1, min(limit, 5000))
    offset = max(0, offset)
    if browse_path.is_file():
        st = browse_path.stat()
        return {"type": "file", "name": browse_path.name, "size": st.st_size,
                "size_human": _human_size(st.st_size), "mtime": st.st_mtime}
    at_root = browse_path == snap_path.resolve()
    try:
        with os.scandir(browse_path) as it:
            names = sorted(e.name for e in it
                           if not (at_root and e.name.startswith(".")))  # snapshot metadata
    except PermissionError:
        raise HTTPException(403, "Permission denied (the backup kept this folder's original permissions)")
    entries = []
    for n in names[offset:offset + limit]:
        full = browse_path / n
        try:
            st = full.lstat()
        except OSError:
            continue
        row = {"name": n, "mtime": st.st_mtime}
        if _stat.S_ISLNK(st.st_mode):
            target = os.readlink(full)
            row.update(type="link", target=target, maps_to=_link_in_snapshot(snap_path, target))
        elif _stat.S_ISDIR(st.st_mode):
            row.update(type="dir")
        elif _stat.S_ISREG(st.st_mode):
            row.update(type="file", size=st.st_size, size_human=_human_size(st.st_size))
        else:
            row.update(type="other")
        entries.append(row)
    entries.sort(key=lambda r: (r["type"] != "dir", r["name"].lower()))
    return {"type": "dir", "path": path, "entries": entries,
            "total": len(names), "offset": offset, "limit": limit}

@app.get("/api/snapshots/{name}/download")
def download_from_snapshot(name: str, path: str):
    """Download one file, or a folder as a .tar stream, straight from a snapshot."""
    _snap, target = _inside_snapshot(name, path)
    if target.is_file():
        return FileResponse(target, filename=target.name)
    if not target.is_dir():
        raise HTTPException(400, "Only files and folders can be downloaded")
    proc = subprocess.Popen(["tar", "-C", str(target.parent), "-cf", "-", "--", target.name],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    def stream():
        try:
            while chunk := proc.stdout.read(1 << 20):
                yield chunk
        finally:
            proc.kill()
            proc.wait()
    safe = re.sub(r'[^A-Za-z0-9._-]', '_', target.name) or "folder"
    return StreamingResponse(stream(), media_type="application/x-tar",
                             headers={"Content-Disposition": f'attachment; filename="{safe}.tar"'})

# --- Job status ---
@app.get("/api/jobs/current")
def job_status():
    global _current_job, _external_job
    # Capture reference to avoid race with other threads
    job = _current_job
    # Check portal-managed job first
    if job is not None:
        rc = job.process.poll()
        if rc is not None:
            # Record disk usage on completion
            _record_disk_usage()
            # Auto-verify backup (if enabled)
            cfg = _load_config()
            if cfg.get("auto_verify", True) and _current_job.job_type == "backup":
                latest = BACKUP_DST / "latest"
                if latest.is_symlink():
                    snap = latest.resolve()
                    threading.Thread(target=_verify_snapshot, args=(snap,), daemon=True).start()
            # Notify on failure
            if rc != 0 and _current_job.job_type == "backup":
                threading.Thread(
                    target=_send_notification,
                    args=("Backup Failed", f"Backup exited with code {rc} after {(datetime.now() - _current_job.started_at).total_seconds():.0f}s."),
                    daemon=True,
                ).start()
            result = {
                "running": False,
                "completed": True,
                "job_type": _current_job.job_type,
                "exit_code": rc,
                "elapsed_seconds": (datetime.now() - _current_job.started_at).total_seconds(),
                "output_tail": _current_job.output_lines[-30:],
                "phase": "done",
                "progress": None,
                "progress_history": _current_job.disk_progress_history or _current_job.progress_history,
            }
            _current_job = None
            return result

        now = time.time()
        elapsed = (datetime.now() - _current_job.started_at).total_seconds()

        # Track disk usage for the chart
        disk_size = _get_snapshot_size_fast(BACKUP_DST)
        if now - _current_job.last_disk_check >= 1:
            if _current_job.last_disk_size > 0:
                dt = now - _current_job.last_disk_check
                _current_job.last_disk_speed = max(0, (disk_size - _current_job.last_disk_size) / dt)
            _current_job.last_disk_size = disk_size
            _current_job.last_disk_check = now
            speed_str = _human_size(int(_current_job.last_disk_speed)) + "/s" if _current_job.last_disk_speed > 0 else "0 B/s"

            # BUG FIX 2: Compute real progress percentage
            p = _current_job.progress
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
            if len(_current_job.disk_progress_history) > 1800:
                _current_job.disk_progress_history = _current_job.disk_progress_history[-1200:]

        p = _current_job.progress
        # Detect if rsync progress has stalled (no update in 10+ seconds)
        progress_stale = (p and now - p.timestamp > 10)

        # Determine phase
        phase = _current_job.phase
        if progress_stale and phase == "transferring":
            phase = "linking"

        # BUG FIX 1: When stale, show disk-based bytes instead of frozen rsync value
        disk_speed_str = _human_size(int(_current_job.last_disk_speed)) + "/s" if _current_job.last_disk_speed > 0 else "0 B/s"

        # Extended metrics
        try:
            du = shutil.disk_usage(str(BACKUP_DST))
            disk_free, disk_total = du.free, du.total
        except Exception:
            disk_free, disk_total = 0, 0

        source_size = _get_source_size()
        session_written = max(0, disk_size - _current_job.disk_size_at_start)
        avg_speed = session_written / elapsed if elapsed > 1 else 0
        avg_speed_str = _human_size(int(avg_speed)) + "/s" if avg_speed > 0 else "--"

        # Compute real pct for ETA (reuse from disk_progress_history)
        hist = _current_job.disk_progress_history
        current_pct = hist[-1]["pct"] / 100 if hist and hist[-1]["pct"] > 0 else 0
        if current_pct == 0 and source_size > 0 and session_written > 0:
            current_pct = min(0.99, session_written / source_size)

        eta_secs = None
        eta_human_str = "--"
        if current_pct > 0.001 and current_pct < 1 and elapsed > 5:
            remaining_time = elapsed * (1 - current_pct) / current_pct
            eta_secs = round(remaining_time)
            eh = int(remaining_time // 3600)
            em = int((remaining_time % 3600) // 60)
            es = int(remaining_time % 60)
            if eh > 0:
                eta_human_str = f"{eh}h {em}m"
            elif em > 0:
                eta_human_str = f"{em}m {es}s"
            else:
                eta_human_str = f"{es}s"

        progress_data = {
            "bytes_transferred": disk_size if progress_stale else (p.bytes_transferred if p else 0),
            "bytes_human": _human_size(disk_size) if progress_stale else (_human_size(p.bytes_transferred) if p else "0 B"),
            "percent": p.percent if p else 0,
            "speed": p.speed if (p and not progress_stale) else disk_speed_str,
            "eta": p.eta if (p and not progress_stale) else "--",
            "files_transferred": p.files_transferred if p else 0,
            "files_remaining": p.files_remaining if p else 0,
            "files_total": p.files_total if p else 0,
            "disk_used": disk_size,
            "disk_used_human": _human_size(disk_size),
            "disk_speed": disk_speed_str,
            "stale": progress_stale,
            # Extended metrics
            "source_size": source_size,
            "source_size_human": _human_size(source_size),
            "session_written": session_written,
            "session_written_human": _human_size(session_written),
            "disk_free": disk_free,
            "disk_free_human": _human_size(disk_free),
            "disk_total": disk_total,
            "disk_pct_used": round(disk_size / disk_total * 100, 1) if disk_total > 0 else 0,
            "avg_speed": avg_speed_str,
            "eta_seconds": eta_secs,
            "eta_human": eta_human_str,
        }

        return {
            "running": True,
            "job_type": _current_job.job_type,
            "snapshot": _current_job.snapshot,
            "started_at": _current_job.started_at.isoformat(),
            "elapsed_seconds": elapsed,
            "output_tail": _current_job.output_lines[-30:],
            "phase": phase,
            "progress": progress_data,
            "progress_history": _current_job.disk_progress_history,
        }

    # Check for external rsync job
    with _external_lock:
        if _external_job is None:
            ext = _detect_external_rsync()
            if ext is None:
                return {"running": False}
            _external_job = ext
        # Verify still running
        try:
            os.kill(_external_job.pid, 0)
        except (ProcessLookupError, PermissionError, OSError):
            ej = _external_job
            _external_job = None
            _record_disk_usage()
            return {
                "running": False,
                "completed": True,
                "job_type": "backup",
                "exit_code": 0,
                "elapsed_seconds": (datetime.now() - ej.detected_at).total_seconds(),
                "output_tail": [f"External backup to {ej.snapshot_name} completed"],
                "phase": "done",
                "progress": None,
                "progress_history": ej.size_history,
                "external": True,
            }
        # Update size tracking
        _update_external_job()
        ej = _external_job
        current_size = ej.last_size
        source_size = ej.source_size
        pct = round(current_size / source_size * 100) if source_size else 0
        elapsed = (datetime.now() - ej.detected_at).total_seconds()
        # Estimate ETA
        eta_str = "--"
        if ej.last_speed > 0 and pct < 100:
            remaining_bytes = source_size - current_size
            eta_secs = remaining_bytes / ej.last_speed
            eta_h = int(eta_secs // 3600)
            eta_m = int((eta_secs % 3600) // 60)
            eta_s = int(eta_secs % 60)
            if eta_h > 0:
                eta_str = f"{eta_h}:{eta_m:02d}:{eta_s:02d}"
            else:
                eta_str = f"{eta_m}:{eta_s:02d}"
        speed_str = _human_size(int(ej.last_speed)) + "/s" if ej.last_speed > 0 else "calculating..."
        return {
            "running": True,
            "job_type": "backup",
            "snapshot": ej.snapshot_name,
            "started_at": ej.detected_at.isoformat(),
            "elapsed_seconds": elapsed,
            "output_tail": [
                f"External backup detected (PID {ej.pid})",
                f"Destination: {ej.snapshot_path}",
                "Progress estimated by monitoring destination size",
            ],
            "phase": "transferring",
            "progress": {
                "bytes_transferred": current_size,
                "bytes_human": _human_size(current_size),
                "percent": min(pct, 99),
                "speed": speed_str,
                "eta": eta_str,
                "files_transferred": 0,
                "files_remaining": 0,
                "files_total": 0,
            },
            "progress_history": ej.size_history,
            "external": True,
        }

def _stop_pid_tree(pid: int, grace: float = 60.0, alive=None):
    """SIGTERM a process (and its group when it leads one), wait for its own cleanup, then
    SIGKILL. backup.sh's trap only logs and exits, so `grace` is rarely needed in full."""
    try:
        pgid = os.getpgid(pid)
    except ProcessLookupError:
        return
    sig_target = (lambda sig: os.killpg(pgid, sig)) if pgid == pid else (lambda sig: os.kill(pid, sig))
    try:
        sig_target(15)
    except (ProcessLookupError, PermissionError):
        return
    def _alive() -> bool:
        if alive is not None:          # our own child: poll() reaps it (kill(0) sees zombies)
            return alive()
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        if not _alive():
            return
        time.sleep(0.2)
    try:
        sig_target(9)
    except (ProcessLookupError, PermissionError):
        pass

def _backup_script_parent(pid: int) -> int | None:
    """The backup.sh process an external rsync belongs to (walks up the parent chain)."""
    for _ in range(6):
        try:
            stat_ = Path(f"/proc/{pid}/stat").read_text()
            pid = int(stat_.rsplit(")", 1)[1].split()[1])
            if pid <= 1:
                return None
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            if str(BACKUP_SCRIPT) in cmd:
                return pid
        except (OSError, ValueError, IndexError):
            return None
    return None

def _clean_partials_later():
    """After a stop: delete the interrupted run's hidden partial snapshot in the background."""
    def run():
        time.sleep(2)
        if _lock_busy():
            return            # something new started; the next backup cleans up instead
        subprocess.run(["python3", str(HERE / "retention.py"), "clean", str(BACKUP_DST), str(CONFIG_FILE)],
                       capture_output=True, timeout=6 * 3600)
    threading.Thread(target=run, daemon=True).start()

@app.post("/api/jobs/stop")
def stop_job():
    global _current_job, _external_job
    # Stop portal-managed job (its own process group: bash script, rsync, filters)
    if _current_job and _current_job.process.poll() is None:
        job = _current_job
        _stop_pid_tree(job.process.pid, alive=lambda: job.process.poll() is None)
        job.process.wait(timeout=10)
        _current_job = None
        if job.job_type == "backup":
            _clean_partials_later()
        return {"stopped": True, "job_type": job.job_type,
                "note": "The partial snapshot is being removed in the background."}
    # Stop a cron-started backup: stop backup.sh itself (not just rsync), so it cannot
    # carry on and finish a truncated snapshot.
    with _external_lock:
        if _external_job:
            script = _backup_script_parent(_external_job.pid)
            if script:
                os.kill(script, 15)           # trap logs and exits once rsync is gone
            _stop_pid_tree(_external_job.pid, grace=10)
            _external_job = None
            _clean_partials_later()
            return {"stopped": True, "job_type": "backup (external)"}
    raise HTTPException(404, "No running job to stop")

def _parse_changes_deep(changes_txt: Path, depth: int = 2) -> dict:
    """Parse .changes.txt into a 2-level tree. Tiered snapshots group by
    tier/top-folder (e.g. platinum/projects) then the next folder down."""
    from collections import defaultdict

    tier_names = set((tiers.read_layout(changes_txt.parent) or {}).get("tiers") or {})
    def make_node():
        return {"added": 0, "modified": 0, "deleted": 0, "children": defaultdict(make_node)}
    tree = defaultdict(make_node)
    try:
        with open(changes_txt, errors="replace") as f:
            for line in f:
                parsed = tiers.parse_change_line(line)
                if not parsed or parsed[1].endswith("/"):   # skip directory entries
                    continue
                cat, fpath = parsed
                top, sub = tiers.change_keys(fpath, tier_names)
                tree[top][cat] += 1
                if depth >= 2:
                    tree[top]["children"][sub][cat] += 1
    except Exception:
        pass

    result = {}
    for top_name, top_data in tree.items():
        node = {k: top_data[k] for k in ("added", "modified", "deleted")}
        if top_data["children"]:
            node["children"] = {
                sub_name: {k: sub_data[k] for k in ("added", "modified", "deleted")}
                for sub_name, sub_data in top_data["children"].items()
            }
        result[top_name] = node
    return result


@app.get("/api/snapshots/{name}/changes")
def snapshot_changes(name: str, depth: int = 2):
    path = _validate_snapshot(name)
    changes_file = path / ".changes.json"
    changes_txt = path / ".changes.txt"

    if not changes_file.exists() and not changes_txt.exists():
        return {"total_changed": 0, "directories": {}, "message": "No change data available"}

    try:
        data = json.loads(changes_file.read_text()) if changes_file.exists() else {
            "total_changed": 0, "total_added": 0, "total_modified": 0,
            "total_deleted": 0, "directories": {},
        }
    except Exception:
        data = {"total_changed": 0, "directories": {}}

    # Add deep tree if .changes.txt exists
    if changes_txt.exists():
        data["tree"] = _parse_changes_deep(changes_txt, depth=depth)

    return data

# --- Backup verification endpoint ---
@app.post("/api/snapshots/{name}/verify")
def verify_snapshot_endpoint(name: str):
    path = _validate_snapshot(name)
    result = _verify_snapshot(path)
    return result

@app.get("/api/snapshots/{name}/verify/stream")
def verify_snapshot_stream(name: str):
    """Stream verification progress via SSE."""
    path = _validate_snapshot(name)

    def generate():
        all_files = _verify_candidates(path)

        num_files = 20
        if not all_files:
            yield f"data: {json.dumps({'done': True, 'checked': 0, 'passed': 0, 'failed': 0, 'status': 'no_files'})}\n\n"
            return

        sample = random.sample(all_files, min(num_files, len(all_files)))
        total = len(sample)
        passed, failed, errors = 0, 0, []

        yield f"data: {json.dumps({'total': total, 'checked': 0, 'status': 'scanning'})}\n\n"

        for i, (snap_file, src_file, rel) in enumerate(sample, 1):
            r = _compare_file(snap_file, src_file)
            if r == "pass":
                passed += 1
                yield f"data: {json.dumps({'file': rel, 'result': 'pass', 'checked': i, 'total': total, 'passed': passed, 'failed': failed})}\n\n"
            elif r == "changed_since":
                yield f"data: {json.dumps({'file': rel, 'result': 'skip', 'reason': 'changed since the backup', 'checked': i, 'total': total, 'passed': passed, 'failed': failed})}\n\n"
            else:
                failed += 1
                errors.append({"file": rel, "reason": r})
                yield f"data: {json.dumps({'file': rel, 'result': 'fail', 'reason': r, 'checked': i, 'total': total, 'passed': passed, 'failed': failed})}\n\n"

        final_status = "pass" if failed == 0 else "fail"
        result = {"checked": total, "passed": passed, "failed": failed, "errors": errors, "status": final_status}
        try:
            (path / ".verification.json").write_text(json.dumps(result, indent=2))
        except Exception:
            pass
        yield f"data: {json.dumps({'done': True, **result})}\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream")

# --- Snapshot diff ---
@app.get("/api/snapshots/diff")
def snapshot_diff(from_snap: str, to_snap: str):
    from_path = _validate_snapshot(from_snap)
    to_path = _validate_snapshot(to_snap)

    # rsync FROM the newer snapshot INTO the older one: what it would add is what
    # to_snap added, what it would delete (*deleting) is what to_snap removed.
    try:
        result = subprocess.run(
            ["rsync", "-a", "--dry-run", "--itemize-changes", "--delete",
             f"{to_path}/", f"{from_path}/"],
            capture_output=True, text=True, timeout=600
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "Comparing these snapshots took more than 10 minutes; "
                                 "compare a narrower pair, or use each snapshot's Changes view")

    # Metadata files to skip
    _skip = {".changes.json", ".changes.txt", ".verification.json", ".pre_restore_marker", ".layout.json"}

    added, modified, deleted = [], [], []
    for line in result.stdout.splitlines():
        line = line.strip()
        if len(line) < 12:
            continue
        action = line[:11]
        fpath = line[12:] if len(line) > 12 else ''
        if not fpath or fpath.rstrip("/") in _skip or Path(fpath).name in _skip:
            continue
        # Skip directory-only entries
        if fpath.endswith("/") or (action[1] == 'd' and not action.startswith("*deleting")):
            continue
        parsed = tiers.parse_change_line(line)
        if not parsed:
            continue
        {"added": added, "modified": modified, "deleted": deleted}[parsed[0]].append(parsed[1])

    # Build directory-level summary
    from collections import defaultdict
    dir_summary = defaultdict(lambda: {"added": 0, "modified": 0, "deleted": 0, "files": []})
    for f in added:
        parts = Path(f).parts
        key = "/".join(parts[:2]) if len(parts) > 2 else (parts[0] if parts else ".")
        dir_summary[key]["added"] += 1
        dir_summary[key]["files"].append(("added", f))
    for f in modified:
        parts = Path(f).parts
        key = "/".join(parts[:2]) if len(parts) > 2 else (parts[0] if parts else ".")
        dir_summary[key]["modified"] += 1
        dir_summary[key]["files"].append(("modified", f))
    for f in deleted:
        parts = Path(f).parts
        key = "/".join(parts[:2]) if len(parts) > 2 else (parts[0] if parts else ".")
        dir_summary[key]["deleted"] += 1
        dir_summary[key]["files"].append(("deleted", f))

    # Sort dirs by total changes descending, limit files per dir
    dirs = []
    for d, v in sorted(dir_summary.items(), key=lambda x: sum([x[1]["added"], x[1]["modified"], x[1]["deleted"]]), reverse=True):
        dirs.append({
            "dir": d,
            "added": v["added"],
            "modified": v["modified"],
            "deleted": v["deleted"],
            "sample_files": [f[1] for f in v["files"][:10]],
        })

    return {
        "from": from_snap, "to": to_snap,
        "total_added": len(added), "total_modified": len(modified),
        "total_deleted": len(deleted),
        "total_changed": len(added) + len(modified) + len(deleted),
        "directories": dirs,
    }

# --- Off-site sync ---
@app.post("/api/snapshots/{name}/offsite")
def sync_offsite(name: str):
    path = _validate_snapshot(name)
    offsite = _load_config().get("offsite")
    if not offsite or not all(k in offsite for k in ("host", "path")):
        raise HTTPException(400, "Off-site destination not fully configured. Go to Settings to set host and path.")

    remote = f"{offsite['host']}:{offsite['path']}/{name}/"
    cmd = ["rsync", "-a", "--info=progress2", "--no-inc-recursive",
           "-e", f"ssh -p {int(offsite.get('port', 22))} -o StrictHostKeyChecking=accept-new",
           "--", f"{path}/", remote]

    job = _start_job("offsite_sync", cmd, snapshot=name)
    return JSONResponse(
        status_code=202,
        content={
            "job_type": "offsite_sync",
            "snapshot": name,
            "destination": remote,
            "started_at": job.started_at.isoformat(),
        },
    )

# --- SMART monitoring ---
@app.get("/api/drive/smart")
def drive_smart():
    data = _get_smart_data()
    if data is None:
        raise HTTPException(503, "SMART data unavailable. Run: echo '" + os.environ.get("USER", "<user>") + " ALL=(root) NOPASSWD: /usr/sbin/smartctl' | sudo tee /etc/sudoers.d/backup-portal")
    return data

# --- Logs ---
@app.get("/api/logs")
def read_logs(tail: int = 100):
    if not BACKUP_LOG.exists():
        return {"lines": [], "total_lines": None}
    tail = max(1, min(int(tail), 5000))
    size = BACKUP_LOG.stat().st_size
    with open(BACKUP_LOG, "rb") as f:
        f.seek(max(0, size - tail * 400))      # ~400 bytes a line is plenty; never read the whole log
        data = f.read().decode("utf-8", errors="replace")
    lines = data.replace("\r", "\n").splitlines()
    if size > tail * 400:
        lines = lines[1:]                      # first line is probably cut
    return {"lines": lines[-tail:], "total_lines": None}

@app.get("/api/schedule")
def get_schedule():
    """Get current backup schedule status."""
    cfg = _load_config()
    schedule_cfg = cfg.get("schedule", {})

    lines = _read_crontab()
    idx, cron_line = _get_backup_cron_line(lines)

    if idx is not None and cron_line is not None:
        stripped = cron_line.strip()
        is_disabled = stripped.startswith("#")
        if is_disabled:
            # Remove comment prefix to parse the cron fields
            stripped = stripped.lstrip("#").strip()
            # Also strip our marker if present
            if _CRON_MARKER.lstrip("#").strip() in stripped:
                stripped = stripped.replace(_CRON_MARKER.lstrip("#").strip(), "").strip()

        # Extract 5 cron fields
        parts = stripped.split()
        cron_expr = " ".join(parts[:5]) if len(parts) >= 5 else None

        next_run = _compute_next_run(cron_expr) if cron_expr and not is_disabled else None

        return {
            "configured": True,
            "enabled": not is_disabled,
            "cron_expression": cron_expr,
            "preset": schedule_cfg.get("preset", "custom"),
            "time": schedule_cfg.get("time"),
            "day_of_week": schedule_cfg.get("day_of_week"),
            "next_run": next_run,
            "cron_line": cron_line.strip(),
            "human_schedule": _humanize_cron(cron_expr) if cron_expr else None,
        }

    return {"configured": False, "enabled": False}

@app.put("/api/schedule")
def set_schedule(req: ScheduleRequest):
    """Set or update the backup schedule."""
    cron_expr = _preset_to_cron(req)

    command = f"{shlex.quote(str(BACKUP_SCRIPT))} >> {shlex.quote(str(BACKUP_LOG))} 2>&1"
    if "%" in command or "\n" in command:
        raise HTTPException(500, "The script or log path contains % or a newline, which cron cannot run")
    if req.enabled:
        new_line = f"{cron_expr} {command} {_CRON_MARKER}"
    else:
        new_line = f"# {cron_expr} {command} {_CRON_MARKER}"

    lines = _read_crontab()
    idx, _ = _get_backup_cron_line(lines)
    if idx is not None:
        lines[idx] = new_line
    else:
        lines.append(new_line)
    _write_crontab(lines)

    # Persist preferences
    cfg = _load_config()
    cfg["schedule"] = {
        "preset": req.preset,
        "cron_expression": cron_expr,
        "time": req.time,
        "day_of_week": req.day_of_week,
        "enabled": req.enabled,
    }
    _save_config(cfg)

    next_run = _compute_next_run(cron_expr) if req.enabled else None
    return {
        "configured": True,
        "enabled": req.enabled,
        "cron_expression": cron_expr,
        "preset": req.preset,
        "next_run": next_run,
        "human_schedule": _humanize_cron(cron_expr),
    }

@app.delete("/api/schedule")
def delete_schedule():
    """Remove the backup schedule entirely."""
    lines = _read_crontab()
    idx, _ = _get_backup_cron_line(lines)
    if idx is not None:
        lines.pop(idx)
        _write_crontab(lines)

    cfg = _load_config()
    cfg.pop("schedule", None)
    _save_config(cfg)

    return {"configured": False, "enabled": False}

@app.get("/api/cron")
def cron_status_legacy():
    """Legacy endpoint for backward compatibility."""
    sched = get_schedule()
    return {
        "configured": sched.get("configured", False),
        "schedule": sched.get("cron_line", ""),
    }

@app.get("/api/dashboard")
def dashboard_summary():
    """Aggregated idle-state dashboard — one call for all overview data."""
    if not _drive_mounted():
        raise HTTPException(503, "Backup drive is not mounted")

    # Snapshot list
    snapshots = sorted(
        [e.name for e in BACKUP_DST.iterdir()
         if e.is_dir() and SNAPSHOT_PATTERN.match(e.name)],
        reverse=True,
    )
    total_snapshots = len(snapshots)
    pinned_set = set(_load_config().get("pinned_snapshots", []))
    pinned_count = len([s for s in snapshots if s in pinned_set])

    # Latest backup age & protection status
    latest_age_seconds = None
    latest_age_human = "N/A"
    protection_status = "none"
    protection_label = "No backups"
    regular = [s for s in snapshots if s[:2] == "20"]
    if regular:
        date_part = regular[0]
        try:
            latest_dt = datetime.strptime(date_part, "%Y-%m-%d_%H-%M-%S")
            delta = datetime.now() - latest_dt
            latest_age_seconds = delta.total_seconds()
            hours = latest_age_seconds / 3600
            if hours < 1:
                latest_age_human = f"{int(latest_age_seconds / 60)}m ago"
            elif hours < 24:
                latest_age_human = f"{int(hours)}h ago"
            elif hours < 48:
                latest_age_human = "1 day ago"
            else:
                latest_age_human = f"{int(hours / 24)}d ago"
            if hours < 6:
                protection_status = "green"
                protection_label = "Fresh"
            elif hours < 24:
                protection_status = "amber"
                protection_label = "Aging"
            else:
                protection_status = "red"
                protection_label = "Overdue"
        except ValueError:
            pass

    # Source size
    source_size = _get_source_size()

    # Disk stats
    usage = shutil.disk_usage(str(BACKUP_DST))

    # Schedule / next backup
    try:
        sched = get_schedule()
        next_backup = sched.get("next_run")
        next_backup_human = sched.get("human_schedule", "Not scheduled")
        schedule_enabled = sched.get("enabled", False)
    except Exception:
        next_backup = None
        next_backup_human = "Not scheduled"
        schedule_enabled = False

    # Deduplication savings
    apparent_total = 0
    dedup_snap_count = 0
    for snap_name in snapshots:
        cached = _size_cache.get(snap_name)
        if isinstance(cached, tuple):
            apparent_total += cached[1]  # total apparent size
            dedup_snap_count += 1
        elif cached is not None:
            apparent_total += cached
            dedup_snap_count += 1
    dedup_ratio = round(apparent_total / usage.used, 1) if usage.used > 0 and apparent_total > usage.used else 1.0
    dedup_savings = max(0, apparent_total - usage.used)

    # Per-snapshot change summaries (last 12, chronological)
    change_series = []
    for snap_name in reversed(snapshots[:12]):
        changes_file = BACKUP_DST / snap_name / ".changes.json"
        entry = {"name": snap_name, "label": snap_name[5:10],
                 "added": 0, "modified": 0, "deleted": 0}
        if changes_file.exists():
            try:
                cdata = json.loads(changes_file.read_text())
                entry["added"] = cdata.get("total_added", 0)
                entry["modified"] = cdata.get("total_modified", 0)
                entry["deleted"] = cdata.get("total_deleted", 0)
            except Exception:
                pass
        change_series.append(entry)

    return {
        "total_snapshots": total_snapshots,
        "pinned_count": pinned_count,
        "latest_backup": latest_age_human,
        "latest_age_seconds": latest_age_seconds,
        "source_size": source_size,
        "source_size_human": _human_size(source_size),
        "backup_footprint": usage.used,
        "backup_footprint_human": _human_size(usage.used),
        "disk_used": usage.used,
        "disk_used_human": _human_size(usage.used),
        "disk_free": usage.free,
        "disk_free_human": _human_size(usage.free),
        "disk_total": usage.total,
        "disk_total_human": _human_size(usage.total),
        "disk_percent": round(usage.used / usage.total * 100, 1) if usage.total > 0 else 0,
        "next_backup": next_backup,
        "next_backup_human": next_backup_human,
        "schedule_enabled": schedule_enabled,
        "protection_status": protection_status,
        "protection_label": protection_label,
        "change_series": change_series,
        "dedup_apparent_total": apparent_total,
        "dedup_apparent_human": _human_size(apparent_total) if apparent_total > 0 else None,
        "dedup_savings": dedup_savings,
        "dedup_savings_human": _human_size(dedup_savings) if dedup_savings > 0 else None,
        "dedup_ratio": dedup_ratio,
        "dedup_snap_count": dedup_snap_count,
        "tiers": _tiers_status(),
        "silver": _silver_capacity(),
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=HOST, port=PORT)
