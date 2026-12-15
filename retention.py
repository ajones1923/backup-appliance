#!/usr/bin/env python3
"""Snapshot retention for the Silver backup tier.

Two passes, both called by backup.sh:

  retention.py space <backup_dst> <config.json> [keep_name]
      Run BEFORE a backup. Deletes the oldest unpinned snapshots until the drive
      has at least retention.min_free_pct percent free (default 10). Full copies of
      Platinum + Gold can approach the backup drive's capacity, so age alone is not
      enough to guarantee room for tonight's snapshot.

  retention.py age <backup_dst> <config.json> [keep_name]
      Run AFTER a backup. Applies the age policy (simple keep_days, or tiered
      daily/weekly/monthly).

  retention.py clean <backup_dst> <config.json> [keep_name]
      Delete leftovers of interrupted runs: hidden .inprogress-* folders (except
      keep_name). Runs at the start of every backup and after the portal stops a job.

Neither pass ever deletes a pinned snapshot, the snapshot `latest` points at, or
keep_name (the snapshot just written). Snapshot age comes from the directory NAME,
not its mtime, which rsync and hard-link churn keep bumping.
"""

import json
import os
import re
import shutil
import stat
import sys
from datetime import datetime
from pathlib import Path

SNAPSHOT_RE = re.compile(r"^(pre-restore-)?(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})$")
DEFAULT_MIN_FREE_PCT = 10
EVENTS_FILE = ".retention-events.json"  # on the backup drive; read by the portal's Silver capacity check
MAX_EVENTS = 100


def log(msg: str):
    print(f"{datetime.now().astimezone():%a %b %d %I:%M:%S %p %Z %Y}: RETENTION - {msg}", flush=True)


def load_config(path: str) -> dict:
    try:
        return json.loads(Path(path).read_text())
    except Exception:
        return {}


def snapshots(dst: Path) -> list[tuple[datetime, Path]]:
    """All snapshot dirs, oldest first."""
    out = []
    for d in dst.iterdir():
        m = SNAPSHOT_RE.match(d.name)
        if not m or not d.is_dir() or d.is_symlink():
            continue
        try:
            out.append((datetime.strptime(m.group(2), "%Y-%m-%d_%H-%M-%S"), d))
        except ValueError:
            continue
    return sorted(out)


from tiers import INPROGRESS_PREFIX  # noqa: E402


def clean_pass(dst: Path, cfg: dict, keep_name: str | None):
    """Remove partial snapshots left by an interrupted or failed run."""
    for d in sorted(dst.iterdir()):
        if d.name.startswith(INPROGRESS_PREFIX) and d.is_dir() and not d.is_symlink() \
                and d.name != keep_name:
            log(f"removing partial snapshot {d.name} (an interrupted or failed run)")
            force_rm(d)


def _int_setting(value, default: int, minimum: int) -> int:
    """A retention number from config, never below `minimum` (a 0 would delete all history)."""
    try:
        return max(minimum, int(value))
    except (TypeError, ValueError):
        return default


def protected(dst: Path, cfg: dict, keep_name: str | None) -> set[str]:
    keep = set(cfg.get("pinned_snapshots", []))
    latest = dst / "latest"
    if latest.is_symlink():
        keep.add(Path(os.readlink(latest)).name)
    if keep_name:
        keep.add(keep_name)
    return keep


def force_rm(path: Path):
    """rmtree that also removes read-only entries (rsync -a preserves source modes)."""
    for root, dirs, _files in os.walk(path):
        for name in [root] + [os.path.join(root, d) for d in dirs]:
            try:
                os.chmod(name, os.stat(name).st_mode | stat.S_IWUSR | stat.S_IXUSR)
            except OSError:
                pass

    def onerror(func, p, _exc):
        try:
            os.chmod(p, stat.S_IRWXU)
            func(p)
        except OSError:
            pass

    shutil.rmtree(str(path), onerror=onerror)


def free_pct(dst: Path) -> float:
    u = shutil.disk_usage(str(dst))
    return u.free / u.total * 100 if u.total else 100.0


def record_space_event(dst: Path, cfg: dict, event: dict):
    """Remember that the free-space guard deleted history, and say so by email/webhook."""
    f = dst / EVENTS_FILE
    try:
        events = json.loads(f.read_text()) if f.exists() else []
    except Exception:
        events = []
    events = (events + [event])[-MAX_EVENTS:]
    try:
        f.write_text(json.dumps(events, indent=1))
    except OSError as e:
        log(f"WARN - could not write {f}: {e}")
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from notify import send_notification
        removed = ", ".join(event["removed"]) or "none"
        body = (f"The Silver backup drive dropped below {event['min_free_pct']:g}% free "
                f"({event['free_pct_before']:.1f}%), so the oldest snapshots were deleted to make room.\n\n"
                f"Removed: {removed}\nFree afterwards: {event['free_pct_after']:.1f}%\n\n"
                "Backup history is now shorter than the age policy. Free space on Silver, "
                "add excludes, or lower the retention period.")
        if event.get("still_low"):
            body += "\n\nWARNING: still below the threshold after removing every unprotected snapshot."
        send_notification(cfg.get("notifications", {}), "Backup history shortened: Silver drive low on space", body)
    except Exception:
        pass


def space_pass(dst: Path, cfg: dict, keep_name: str | None):
    clean_pass(dst, cfg, keep_name)   # partial snapshots go first: they are never restorable
    try:
        min_free = min(90.0, max(0.0, float(cfg.get("retention", {}).get("min_free_pct", DEFAULT_MIN_FREE_PCT))))
    except (TypeError, ValueError):
        min_free = float(DEFAULT_MIN_FREE_PCT)
    before = free_pct(dst)
    if before >= min_free:
        return
    keep = protected(dst, cfg, keep_name)
    removed = []
    for _dt, d in snapshots(dst):
        if free_pct(dst) >= min_free:
            break
        if d.name in keep:
            continue
        log(f"free space {free_pct(dst):.1f}% < {min_free:g}% - removing oldest snapshot {d.name}")
        force_rm(d)
        removed.append(d.name)
    after = free_pct(dst)
    if after < min_free:
        log(f"WARN - still only {after:.1f}% free after pruning every unprotected snapshot")
    record_space_event(dst, cfg, {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "min_free_pct": min_free, "free_pct_before": round(before, 2), "free_pct_after": round(after, 2),
        "removed": removed, "still_low": after < min_free,
    })


def age_pass(dst: Path, cfg: dict, keep_name: str | None):
    ret = cfg.get("retention", {})
    mode = ret.get("mode", "simple")
    if mode not in ("simple", "tiered"):
        log(f"WARN - unknown retention mode {mode!r}; nothing deleted")
        return
    keep_days = _int_setting(ret.get("keep_days"), 30, 1)
    t = ret.get("tiered", {}) or {}
    all_d = _int_setting(t.get("all_days"), 7, 1)
    weekly_d = _int_setting(t.get("weekly_days"), 30, all_d)
    monthly_d = _int_setting(t.get("monthly_days"), 365, weekly_d)
    keep = protected(dst, cfg, keep_name)
    now = datetime.now()
    for dt, d in snapshots(dst):
        if d.name in keep:
            continue
        age = (now - dt).days
        if mode == "tiered":
            if age <= all_d:
                continue
            if age <= weekly_d and dt.weekday() == 6:      # keep Sundays
                continue
            if weekly_d < age <= monthly_d and dt.day == 1:  # keep 1st of month
                continue
        elif age <= keep_days:
            continue
        log(f"removing {d.name} (age {age}d, mode {mode})")
        force_rm(d)


def main(argv: list[str]) -> int:
    passes = {"space": space_pass, "age": age_pass, "clean": clean_pass}
    if len(argv) < 4 or argv[1] not in passes:
        print(__doc__, file=sys.stderr)
        return 2
    dst, cfg = Path(argv[2]), load_config(argv[3])
    keep_name = argv[4] if len(argv) > 4 else None
    passes[argv[1]](dst, cfg, keep_name)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
