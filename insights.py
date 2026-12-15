"""Storage insights for the portal's /insights page.

Three background samplers, all cheap and all started once with the app:

  live     every 2 s, /proc/diskstats for each tier's disk -> MB/s, IOPS, busy %.
           Kept in memory for 30 minutes. Every 5 minutes is also averaged (with its peak
           2-second sample) into .insights_io.jsonl, kept 30 days, for the day/week/month views.
  usage    every hour, used/total for Platinum, Gold and Silver -> .insights_usage.json
           (next to app.py, so it survives the Silver drive being unplugged). 180 days.
  space    every 12 hours (or on demand), `du` of Platinum and Gold three levels deep at
           idle I/O priority -> .insights_space.json, with the previous scan kept for growth.

Endpoints: GET /api/insights/live, GET /api/insights/io-history, GET /api/insights/overview, POST /api/insights/scan.
"""
import json
import os
import subprocess
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, HTTPException

router = APIRouter()
HERE = Path(__file__).resolve().parent
USAGE_FILE = HERE / ".insights_usage.json"
SPACE_FILE = HERE / ".insights_space.json"
IO_FILE = HERE / ".insights_io.jsonl"
BENCH_DIR = HERE / "bench" / "page" / "data"

LIVE_INTERVAL = 2.0
LIVE_POINTS = 900            # 30 minutes
IO_STEP = 300                # 5-minute averages on disk
IO_KEEP = 30 * 86400         # at most one month of I/O history
IO_FIELDS = ("r", "w", "ri", "wi", "u")
USAGE_EVERY = 3600
USAGE_KEEP_DAYS = 180
SPACE_EVERY = 12 * 3600
SPACE_DEPTH = 3
SECTOR = 512

_live = deque(maxlen=LIVE_POINTS)
_live_lock = threading.Lock()
_io = deque(maxlen=IO_KEEP // IO_STEP)   # 5-minute rows, newest last; older ones fall off
_io_lock = threading.Lock()
_io_trimmed = {"at": 0.0}
_started = False
_scan_lock = threading.Lock()
_scan_state = {"running": False, "started_at": None, "error": None}
_temps = {}
_devmap = {"at": 0.0, "map": {}}


def _a():
    import app  # the portal module; imported lazily to avoid a circular import
    return app


# ---------------------------------------------------------------- tiers and devices
def tier_list() -> list[dict]:
    """Platinum, Gold (from config) and Silver (the backup drive), with availability."""
    A = _a()
    out = []
    for src in A.tiers.sources(A._load_config()):
        out.append({"name": src["name"], "label": src.get("label", src["name"].title()),
                    "path": src["path"], "mount": src.get("mount"), "device_label": src.get("device", ""),
                    "available": A._tier_available(src), "role": "source"})
    out.append({"name": "silver", "label": "Silver", "path": str(A.BACKUP_DST), "mount": str(A.BACKUP_DST),
                "device_label": A._load_config().get("backup_label", "Backup drive"), "available": A._drive_mounted(), "role": "backup"})
    return out


def _disk_for(path: str) -> str | None:
    """Whole-disk kernel name (nvme0n1, sda) behind a path. Drive letters move on USB replug."""
    try:
        src = subprocess.run(["findmnt", "-no", "SOURCE", "-T", path], capture_output=True, text=True,
                             timeout=5).stdout.strip()
        if not src.startswith("/dev/"):
            return None
        pk = subprocess.run(["lsblk", "-no", "PKNAME", src], capture_output=True, text=True,
                            timeout=5).stdout.strip().splitlines()
        return (pk[0].strip() if pk and pk[0].strip() else Path(src).name)
    except Exception:
        return None


def device_map(max_age: float = 60.0) -> dict:
    now = time.time()
    if now - _devmap["at"] > max_age:
        m = {}
        for t in tier_list():
            if t["available"]:
                d = _disk_for(t["path"])
                if d:
                    m[t["name"]] = d
        _devmap.update(at=now, map=m)
    return _devmap["map"]


def _diskstats() -> dict:
    out = {}
    with open("/proc/diskstats") as f:
        for line in f:
            p = line.split()
            if len(p) >= 13:
                out[p[2]] = (int(p[3]), int(p[5]), int(p[7]), int(p[9]), int(p[12]))
    return out


def _read_temps():
    """NVMe temperature without sudo (hwmon). USB drives need smartctl, so they are skipped."""
    for h in Path("/sys/class/hwmon").glob("hwmon*"):
        try:
            if (h / "name").read_text().strip() == "nvme":
                dev = (h / "device").resolve().name  # nvme0
                _temps[dev] = int((h / "temp1_input").read_text()) / 1000
        except Exception:
            continue


# ---------------------------------------------------------------- samplers
def _io_add(acc: dict | None, point: dict) -> dict:
    """Fold one 2-second sample into the current 5-minute row; write the row out when it ends."""
    m = int(point["t"] // IO_STEP * IO_STEP)
    if acc and acc["t"] != m:
        _io_flush(acc)
        acc = None
    acc = acc or {"t": m, "tiers": {}}
    for name, v in point.items():
        if name == "t":
            continue
        a = acc["tiers"].setdefault(name, {"n": 0, **{k: 0.0 for k in IO_FIELDS}, "pr": 0.0, "pw": 0.0})
        a["n"] += 1
        for k in IO_FIELDS:
            a[k] += v[k]
        a["pr"], a["pw"] = max(a["pr"], v["r"]), max(a["pw"], v["w"])
    return acc


def _io_flush(acc: dict):
    row = {"t": acc["t"]}
    for name, a in acc["tiers"].items():
        n = a["n"] or 1
        row[name] = {**{k: round(a[k] / n, 2) for k in IO_FIELDS}, "pr": a["pr"], "pw": a["pw"]}
    with _io_lock:
        _io.append(row)
    try:
        if time.time() - _io_trimmed["at"] > 86400:
            _io_rewrite()                      # once a day: drop rows past 30 days from the file
        else:
            with open(IO_FILE, "a") as f:
                f.write(json.dumps(row) + "\n")
    except OSError:
        pass


def _io_rewrite():
    cutoff = time.time() - IO_KEEP
    with _io_lock:
        rows = [r for r in _io if r.get("t", 0) >= cutoff]
    tmp = IO_FILE.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r) + "\n" for r in rows))
    tmp.replace(IO_FILE)
    _io_trimmed["at"] = time.time()


def _io_load():
    """Read the saved rows back in at start-up and rewrite the file without rows past 30 days."""
    cutoff = time.time() - IO_KEEP
    rows = []
    try:
        with open(IO_FILE) as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get("t", 0) >= cutoff:
                    rows.append(r)
    except OSError:
        return
    with _io_lock:
        _io.extend(rows)
    try:
        _io_rewrite()
    except OSError:
        pass


def io_buckets(rows: list[dict], t0: float, step: int) -> list[dict]:
    """Average saved rows into step-second buckets; peaks stay peaks. Bucket t = its start."""
    out, cur = [], None
    for r in rows:
        if r["t"] < t0:
            continue
        b = int(t0 + (r["t"] - t0) // step * step)
        if not cur or cur["t"] != b:
            cur = {"t": b, "_n": {}}
            out.append(cur)
        for name, v in r.items():
            if name == "t":
                continue
            a = cur.setdefault(name, {**{k: 0.0 for k in IO_FIELDS}, "pr": 0.0, "pw": 0.0})
            cur["_n"][name] = cur["_n"].get(name, 0) + 1
            for k in IO_FIELDS:
                a[k] += v.get(k, 0)
            a["pr"], a["pw"] = max(a["pr"], v.get("pr", 0)), max(a["pw"], v.get("pw", 0))
    for b in out:
        for name, n in b.pop("_n").items():
            b[name] = {k: (round(x / n, 2) if k in IO_FIELDS else x) for k, x in b[name].items()}
    return out


def _live_loop():
    prev, prev_t = None, None
    minute = None
    while True:
        try:
            dm = device_map()
            now = time.time()
            stats = _diskstats()
            if prev is not None:
                dt = now - prev_t
                point = {"t": round(now, 1)}
                for name, dev in dm.items():
                    a, b = prev.get(dev), stats.get(dev)
                    if not a or not b or dt <= 0:
                        continue
                    point[name] = {
                        "r": round((b[1] - a[1]) * SECTOR / dt / 1e6, 2),
                        "w": round((b[3] - a[3]) * SECTOR / dt / 1e6, 2),
                        "ri": round((b[0] - a[0]) / dt, 1),
                        "wi": round((b[2] - a[2]) / dt, 1),
                        "u": round(min(100.0, (b[4] - a[4]) / (dt * 1000) * 100), 1),
                    }
                with _live_lock:
                    _live.append(point)
                minute = _io_add(minute, point)
            prev, prev_t = stats, now
            if int(now) % 30 < LIVE_INTERVAL:
                _read_temps()
        except Exception:
            pass
        time.sleep(LIVE_INTERVAL)


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text()) if path.exists() else default
    except Exception:
        return default


def _save_json(path: Path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def record_usage():
    import shutil
    sample = {"t": datetime.now().astimezone().isoformat(timespec="seconds"), "tiers": {}}
    for t in tier_list():
        if t["available"]:
            try:
                u = shutil.disk_usage(t["path"])
                sample["tiers"][t["name"]] = {"used": u.used, "total": u.total, "free": u.free}
            except OSError:
                pass
    hist = _load_json(USAGE_FILE, [])
    hist.append(sample)
    cutoff = datetime.now().astimezone() - timedelta(days=USAGE_KEEP_DAYS)
    hist = [h for h in hist if datetime.fromisoformat(h["t"]) >= cutoff]
    _save_json(USAGE_FILE, hist)


def _usage_loop():
    while True:
        try:
            hist = _load_json(USAGE_FILE, [])
            last = datetime.fromisoformat(hist[-1]["t"]).timestamp() if hist else 0
            if time.time() - last >= USAGE_EVERY - 60:
                record_usage()
        except Exception:
            pass
        time.sleep(300)


def _du(path: str) -> dict:
    """{abs_path: bytes} for path and everything up to SPACE_DEPTH below it."""
    cmd = ["nice", "-n", "19", "ionice", "-c3", "du", "-x", "-b", f"--max-depth={SPACE_DEPTH}", path]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=3 * 3600)
    sizes = {}
    for line in res.stdout.splitlines():
        size, _, p = line.partition("\t")
        if size.isdigit():
            sizes[p] = int(size)
    return sizes


def _tree(sizes: dict, root: str, min_frac: float = 0.002, max_children: int = 24) -> dict:
    """Nested {name, size, children} from du output, small entries folded into '(other)'."""
    root = root.rstrip("/") or "/"
    total = sizes.get(root, 0)
    kids = {}
    for p in sizes:
        if p == root:
            continue
        parent = str(Path(p).parent)
        kids.setdefault(parent, []).append(p)

    def build(p, depth):
        node = {"name": Path(p).name or p, "path": p, "size": sizes.get(p, 0)}
        ch = sorted(kids.get(p, []), key=lambda c: -sizes[c])
        if ch and depth < SPACE_DEPTH:
            keep = [c for c in ch[:max_children] if sizes[c] >= total * min_frac]
            node["children"] = [build(c, depth + 1) for c in keep]
            rest = node["size"] - sum(sizes[c] for c in keep)
            if rest > total * min_frac:
                node["children"].append({"name": "(files and small folders)", "path": p + "/…", "size": rest,
                                         "other": True})
        return node

    return build(root, 0)


def run_space_scan():
    if not _scan_lock.acquire(blocking=False):
        return False
    try:
        _scan_state.update(running=True, started_at=time.time(), error=None)
        prev = _load_json(SPACE_FILE, {})
        out = {"scanned_at": None, "duration_s": None, "tiers": {},
               "previous_at": prev.get("scanned_at"), "previous": {}}
        for name, t in (prev.get("tiers") or {}).items():
            out["previous"][name] = t.get("flat", {})
        t0 = time.time()
        for t in tier_list():
            if t["role"] != "source" or not t["available"]:
                continue
            root = t["mount"] or t["path"]
            sizes = _du(root)
            flat = {p: s for p, s in sizes.items() if p.count("/") - root.rstrip("/").count("/") <= 2}
            out["tiers"][t["name"]] = {"root": root, "total": sizes.get(root.rstrip("/") or "/", 0),
                                       "tree": _tree(sizes, root), "flat": flat}
        out["scanned_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        out["duration_s"] = round(time.time() - t0, 1)
        _save_json(SPACE_FILE, out)
        return True
    except Exception as e:
        _scan_state["error"] = str(e)
        return False
    finally:
        _scan_state["running"] = False
        _scan_lock.release()


def _space_loop():
    time.sleep(90)  # let the portal settle first
    while True:
        try:
            data = _load_json(SPACE_FILE, {})
            last = datetime.fromisoformat(data["scanned_at"]).timestamp() if data.get("scanned_at") else 0
            if time.time() - last >= SPACE_EVERY:
                run_space_scan()
        except Exception:
            pass
        time.sleep(1800)


def start():
    global _started
    if _started or os.environ.get("INSIGHTS_DISABLE") == "1":
        return
    _started = True
    _read_temps()
    _io_load()
    for fn in (_live_loop, _usage_loop, _space_loop):
        threading.Thread(target=fn, daemon=True, name=f"insights-{fn.__name__}").start()


# ---------------------------------------------------------------- overview pieces
def _bench() -> dict:
    out = {}
    s = _load_json(BENCH_DIR / "tier_summary.json", {}).get("rows", [])
    hw = _load_json(BENCH_DIR / "tier_hardware.json", {}).get("rows", [])
    for r in s:
        out.setdefault(r["tier"], {})[r["test"]] = {k: r.get(k) for k in ("mbps", "iops", "lat_mean_us", "lat_p99_us")}
    for h in hw:
        out.setdefault(h["tier"], {})["hardware"] = {k: h.get(k) for k in ("model", "media", "link", "interface", "capacity_tb")}
    return out


def _snapshots() -> list[dict]:
    A = _a()
    if not A._drive_mounted():
        return []
    cfg = A._load_config()
    pinned = set(cfg.get("pinned_snapshots", []))
    latest = A._get_latest_target()
    running = None
    try:
        ej = A._external_job or A._detect_external_rsync()
        running = getattr(ej, "snapshot_name", None) if ej else None
    except Exception:
        pass
    out = []
    for e in sorted(A.BACKUP_DST.iterdir()):
        if not (e.is_dir() and not e.is_symlink() and A.SNAPSHOT_PATTERN.match(e.name)):
            continue
        start = datetime.strptime(e.name.removeprefix("pre-restore-"), "%Y-%m-%d_%H-%M-%S")
        layout_f = e / ".layout.json"
        layout = _load_json(layout_f, None)
        changes = _load_json(e / ".changes.json", {})
        tiers = (layout or {}).get("tiers", {})
        if layout is not None:
            statuses = [v.get("status") for v in tiers.values()]
            # ok: every tier copied; warning: a tier skipped (unplugged) or "incomplete"
            # (some files unreadable); critical: nothing usable (all tiers failed or skipped)
            status = "ok" if statuses and all(s == "ok" for s in statuses) else \
                     "critical" if statuses and all(s in ("failed", "skipped") for s in statuses) else "warning"
            end = datetime.fromtimestamp(layout_f.stat().st_mtime)
        elif e.name == running:
            status, end = "running", None
        elif e.name.startswith("pre-restore-"):
            status, end = "ok", None
        else:
            status, end = "legacy" if (e / "projects").is_dir() else "critical", None
        out.append({
            "name": e.name, "start": start.isoformat(), "end": end.isoformat() if end else None,
            "duration_s": (end - start).total_seconds() if end else None,
            "status": status, "pinned": e.name in pinned, "latest": e.name == latest,
            "pre_restore": e.name.startswith("pre-restore-"),
            "tiers": {k: {"status": v.get("status"), "exit": v.get("exit")} for k, v in tiers.items()},
            "added": changes.get("total_added"), "modified": changes.get("total_modified"),
            "deleted": changes.get("total_deleted"),
        })
    return out


def _usage_history() -> dict:
    """{tier: [[iso, used, total], ...]}; Silver is backfilled from the portal's disk history."""
    series = {}
    for h in _load_json(USAGE_FILE, []):
        for name, v in h.get("tiers", {}).items():
            # "in use" = total - free, so ext4's root-reserved blocks count as used, as df shows them
            series.setdefault(name, []).append([h["t"], v["total"] - v.get("free", v["total"] - v["used"]), v["total"]])
    A = _a()
    seen = {s[0][:13] for s in series.get("silver", [])}
    for h in A._load_disk_history():
        ts = h.get("timestamp", "")
        if ts and ts[:13] not in seen and "total" in h and ("free" in h or "used" in h):
            series.setdefault("silver", []).append([ts, h["total"] - h["free"] if "free" in h else h["used"], h["total"]])
    for s in series.values():
        s.sort(key=lambda r: r[0][:19])
    return series


# ---------------------------------------------------------------- endpoints
@router.get("/api/insights/live")
def live(since: float = 0, window: int = 600):
    with _live_lock:
        pts = [p for p in _live if p["t"] > since and p["t"] >= time.time() - window]
    labels = {t["name"]: t["label"] for t in tier_list()}
    return {"interval": LIVE_INTERVAL, "now": time.time(), "devices": device_map(), "labels": labels,
            "temps": {k: v for k, v in _temps.items()}, "points": pts}


@router.get("/api/insights/io-history")
def io_history(window: int = 86400):
    """Averaged I/O: 1 day in 5-minute buckets, 1 week in 30-minute, 1 month in 2-hour."""
    window = max(3600, min(IO_KEEP, window))
    step = 300 if window <= 86400 else 1800 if window <= 7 * 86400 else 7200
    now = time.time()
    t0 = (now - window) // step * step
    with _io_lock:
        rows = list(_io)
    return {"step": step, "now": now, "t0": t0, "first": rows[0]["t"] if rows else None,
            "labels": {t["name"]: t["label"] for t in tier_list()}, "points": io_buckets(rows, t0, step)}


@router.get("/api/insights/overview")
def overview():
    import shutil
    A = _a()
    dm = device_map()
    bench = _bench()
    tiers = []
    for t in tier_list():
        row = {k: t[k] for k in ("name", "label", "path", "device_label", "available", "role")}
        row["disk"] = dm.get(t["name"])
        if t["available"]:
            try:
                u = shutil.disk_usage(t["path"])
                row.update(used=u.used, total=u.total, free=u.free)
            except OSError:
                pass
        if row.get("disk", "").startswith("nvme"):
            row["temp_c"] = _temps.get(row["disk"].rstrip("0123456789").removesuffix("n"))
        row["bench"] = bench.get(t["name"], {})
        tiers.append(row)
    try:
        silver = A._silver_capacity() if A._drive_mounted() else None
    except Exception:
        silver = None
    try:
        sched = A.get_schedule()
    except Exception:
        sched = {}
    cfg = A._load_config()
    ret = {**A._DEFAULT_RETENTION, **cfg.get("retention", {})}
    space = _load_json(SPACE_FILE, {})
    for t in (space.get("tiers") or {}).values():
        t.pop("flat", None)
    prev = space.pop("previous", {}) or {}
    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "tiers": tiers, "silver": silver,
        "schedule": {"next_run": sched.get("next_run"), "human": sched.get("human_schedule"),
                     "enabled": sched.get("enabled")},
        "retention": ret,
        "snapshots": _snapshots(),
        "usage_history": _usage_history(),
        "space": space, "space_previous": prev,
        "scan": {"running": _scan_state["running"], "started_at": _scan_state["started_at"],
                 "error": _scan_state["error"]},
    }


@router.post("/api/insights/scan")
def scan():
    if _scan_state["running"]:
        raise HTTPException(409, "A space scan is already running")
    threading.Thread(target=run_space_scan, daemon=True).start()
    return {"started": True}


@router.get("/api/insights/job")
def job():
    """Backup/restore progress for the insights page. Leaves a finished portal job for the main
    page to collect (its completion handler runs once: verify, notify, record disk usage)."""
    A = _a()
    cj = A._current_job
    if cj is not None and cj.process.poll() is not None:
        return {"running": False, "finishing": True}
    try:
        st = A.job_status()
    except Exception:
        return {"running": False}
    if st.get("running") and st.get("external"):
        rp = _rsync_progress(A.BACKUP_LOG)
        if rp:
            st["progress"] = {**(st.get("progress") or {}), **rp}
            st["progress_source"] = "rsync"
    return st


_PROG_RE = None


def _rsync_progress(log: Path) -> dict | None:
    """Last `--info=progress2` line in the backup log: exact bytes, %, rate and ETA from rsync.
    (The portal's own estimate divides Silver's used space by the source filesystems' used space.)"""
    import re
    global _PROG_RE
    if _PROG_RE is None:
        _PROG_RE = re.compile(r"([\d,]+)\s+(\d{1,3})%\s+([\d.]+)([kMG]B)/s\s+(\d+):(\d{2}):(\d{2})( \(xfr#)?")
    try:
        with open(log, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 65536))
            tail = f.read().decode("utf-8", "replace")
        if time.time() - log.stat().st_mtime > 300:
            return None
    except OSError:
        return None
    m = avg = None
    for m in _PROG_RE.finditer(tail):
        if m.group(8):
            avg = m  # lines ending "(xfr#...)" carry elapsed time: use the newest for the average rate
    if not m:
        return None
    # The time is elapsed on lines ending "(xfr#...)" and remaining otherwise, so compute both ourselves.
    done, pct = int(m.group(1).replace(",", "")), int(m.group(2))
    rate = float(m.group(3)) * {"kB": 1e3, "MB": 1e6, "GB": 1e9}[m.group(4)]
    if avg is not None:
        a_secs = int(avg.group(5)) * 3600 + int(avg.group(6)) * 60 + int(avg.group(7))
        if a_secs > 0:
            rate = int(avg.group(1).replace(",", "")) / a_secs  # whole-run average: steadier than rsync's instantaneous rate
    eta = ""
    if 0 < pct < 100 and rate > 0:
        left = (done * 100 / pct - done) / rate
        eta = f"{int(left // 3600)}:{int(left % 3600 // 60):02d}:{int(left % 60):02d}"
    return {"bytes_transferred": done, "bytes_human": f"{done / 1e12:.2f} TB" if done >= 1e12 else f"{done / 1e9:.1f} GB",
            "percent": pct, "speed": f"{rate / 1e6:.1f} MB/s", "speed_bps": rate, "eta": eta or "--"}
