#!/usr/bin/env python3
"""Storage tiers backed up to the Silver tier (Seagate 8 TB HDD).

    Platinum  ~ (home folder)             internal NVMe (DGX Spark)
    Gold      /mnt/external/micron-x10    Micron X10 4 TB external SSD

Each snapshot holds one folder per tier (<snapshot>/platinum/, <snapshot>/gold/)
plus a .layout.json recording which source each folder came from, so restore and
verify map files back to the right place even if the source list changes later.
Snapshots without .layout.json are the pre-tier layout: the snapshot root is a
copy of ~/projects/ (override: BACKUP_LEGACY_SOURCE).

Override the defaults with a "sources" list in config.json, same shape as
DEFAULT_SOURCES. "mount" means: skip the tier unless that path is a mountpoint,
so an unplugged drive is reported instead of backed up as an empty folder.

CLI (used by backup.sh and copper.sh):
    tiers.py list <config.json>                 name<TAB>path<TAB>mount, one tier per line
    tiers.py write-layout <snapshot> [config]   reads name<TAB>path<TAB>status<TAB>exit lines on stdin
    tiers.py summarize <snapshot>               writes <snapshot>/.changes.json from .changes.txt
    tiers.py backup-dst <config.json>           the backup drive mount point
    tiers.py get <config.json> <key>            a config value (lists: one item per line)
    tiers.py progress-filter <changes.txt> <tier>   split rsync output (see progress_filter)
    tiers.py is-complete <snapshot>             exit 0 if the snapshot finished
"""

import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

DEFAULT_SOURCES = [
    {"name": "platinum", "label": "Platinum", "path": "~", "mount": None,
     "device": "Internal 4 TB NVMe"},
    {"name": "gold", "label": "Gold", "path": "/mnt/external/micron-x10",
     "mount": "/mnt/external/micron-x10", "device": "Micron X10 4 TB NVMe Drive"},
]
# Snapshots made before tiers existed were a copy of this folder (no .layout.json, no tier dirs).
LEGACY_SOURCE = os.path.expanduser(os.environ.get("BACKUP_LEGACY_SOURCE", "~/projects"))
DEFAULT_BACKUP_DST = "/mnt/external/dgx1-backup"
COMPLETE_FILE = ".complete"
INPROGRESS_PREFIX = ".inprogress-"   # hidden work folder of a running (or interrupted) run
LAYOUT_FILE = ".layout.json"
_NAME_RE = re.compile(r"^[a-z0-9_-]+$")


def sources(cfg: dict) -> list[dict]:
    out = []
    for s in cfg.get("sources") or DEFAULT_SOURCES:
        name = str(s.get("name", ""))
        if not _NAME_RE.match(name) or not s.get("path"):
            continue
        out.append({
            "name": name,
            "label": s.get("label") or name.title(),
            "path": os.path.expanduser(str(s["path"])).rstrip("/") or "/",
            "mount": s.get("mount"),
            "device": s.get("device", ""),
        })
    return out


def read_layout(snapshot: Path) -> dict | None:
    f = snapshot / LAYOUT_FILE
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text())
    except Exception:
        return None


def snapshot_tiers(snapshot: Path) -> list[dict]:
    """[{name, path (live source), dir (folder inside the snapshot)}] for one snapshot.

    A legacy snapshot returns a single entry with name None whose dir is the
    snapshot root itself.
    """
    layout = read_layout(snapshot)
    if layout is None:
        # Only a positively identified pre-tier snapshot is mapped onto LEGACY_SOURCE.
        # A snapshot that is merely missing its layout (a partial run) maps to nothing,
        # so it can never be restored over the live tree.
        if is_legacy(snapshot):
            return [{"name": None, "path": LEGACY_SOURCE, "dir": snapshot}]
        return []
    out = []
    for name, info in layout.get("tiers", {}).items():
        d = snapshot / name
        if _NAME_RE.match(name) and d.is_dir():
            out.append({"name": name, "path": info.get("path", ""), "dir": d,
                        "status": info.get("status", "ok"), "exit": info.get("exit")})
    return out


def is_legacy(snapshot: Path) -> bool:
    """A pre-tier snapshot: finished (it has .changes.json, written last by the old script),
    no .layout.json, no .complete marker, and no tier folders."""
    if (snapshot / LAYOUT_FILE).exists() or (snapshot / COMPLETE_FILE).exists():
        return False
    if not (snapshot / ".changes.json").exists():
        return False
    return not any((snapshot / s["name"]).is_dir() for s in DEFAULT_SOURCES)


def is_complete(snapshot: Path) -> bool:
    """True for a snapshot a backup run finished. Current runs write .complete last and only
    then rename the folder from .inprogress-<date>; tiered snapshots from before the marker
    existed count as complete when they have both .layout.json and .changes.json."""
    if (snapshot / COMPLETE_FILE).exists():
        return True
    if (snapshot / LAYOUT_FILE).exists() and (snapshot / ".changes.json").exists():
        return True
    return is_legacy(snapshot)


def change_keys(path: str, tier_names: set[str]) -> tuple[str, str]:
    """(top, sub) grouping for the change map.

    Tiered: platinum/projects/hcls/x -> ("platinum/projects", "hcls").
    Legacy: hcls/sub/x -> ("hcls", "sub").
    """
    parts = Path(path).parts
    if not parts:
        return ".", "(files)"
    if parts[0] in tier_names:
        top = "/".join(parts[:2])
        rest = parts[2:]
    else:
        top = parts[0]
        rest = parts[1:]
    sub = rest[0] if rest else "(files)"
    return top, sub


def parse_change_line(line: str) -> tuple[str, str] | None:
    """(category, path) from one rsync --itemize-changes line, or None."""
    line = line.rstrip("\n")
    if len(line) > 12 and line[0] in "<>ch." and line[1] in "fdLDS":
        action, path = line[:11], line[12:]
    elif line.startswith("*deleting"):
        action, path = "*deleting", line[12:].strip() if len(line) > 12 else ""
    elif line.strip():
        action, path = ">f+++++++++", line.strip()   # plain path
    else:
        return None
    if not path or path.startswith(".changes"):
        return None
    if "*deleting" in action:
        return "deleted", path
    if action[2:].startswith("+"):        # >f+++++++++ / cd+++++++++ = new item
        return "added", path
    return "modified", path


def summarize(snapshot: Path):
    changes_txt = snapshot / ".changes.txt"
    if not changes_txt.exists():
        return
    layout = read_layout(snapshot) or {}
    tier_names = set(layout.get("tiers", {}))
    totals = {"added": 0, "modified": 0, "deleted": 0}
    dirs = defaultdict(lambda: {"added": 0, "modified": 0, "deleted": 0, "bytes": 0})
    with open(changes_txt, errors="replace") as f:
        for line in f:
            parsed = parse_change_line(line)
            if not parsed:
                continue
            cat, path = parsed
            if path.endswith("/"):          # directory entries: not counted as file changes
                continue
            top, _ = change_keys(path, tier_names)
            totals[cat] += 1
            dirs[top][cat] += 1
            if cat != "deleted":
                try:
                    dirs[top]["bytes"] += os.lstat(snapshot / path).st_size
                except OSError:
                    pass
    summary = {
        "total_added": totals["added"],
        "total_modified": totals["modified"],
        "total_deleted": totals["deleted"],
        "total_changed": sum(totals.values()),
        "directories": dict(dirs),
    }
    (snapshot / ".changes.json").write_text(json.dumps(summary, indent=2))


def write_layout(snapshot: Path, rows: list[str], cfg: dict | None = None):
    tiers = {}
    for row in rows:
        f = row.rstrip("\n").split("\t")
        if len(f) < 4 or not _NAME_RE.match(f[0]):
            continue
        tiers[f[0]] = {"path": f[1], "status": f[2],
                       "exit": int(f[3]) if f[3].lstrip("-").isdigit() else None}
    layout = {"layout": "tiered", "version": 2, "tiers": tiers}
    if cfg is not None:
        # The excludes in force tonight: a later restore must not --delete paths that
        # were excluded when this snapshot was taken.
        layout["excludes"] = list(cfg.get("excludes", []))
    (snapshot / LAYOUT_FILE).write_text(json.dumps(layout, indent=2))


def snapshot_excludes(snapshot: Path, cfg: dict) -> list[str]:
    """Excludes recorded at backup time, falling back to the current config."""
    layout = read_layout(snapshot) or {}
    if isinstance(layout.get("excludes"), list):
        return layout["excludes"]
    return list(cfg.get("excludes", []))


def backup_dst(cfg: dict) -> str:
    return os.environ.get("BACKUP_DST") or cfg.get("backup_dst") or DEFAULT_BACKUP_DST


def progress_filter(changes_path: str, tier: str, interval: float = 2.0):
    """Split rsync's combined output (stdin, bytes).

    --itemize-changes lines -> appended to changes_path, prefixed with the tier name.
    --info=progress2 lines  -> stdout, at most one every `interval` seconds (plus the last),
                               each on its own line, so backup.log stays small.
    anything else (errors)  -> stdout unchanged.
    """
    import time
    item_re = re.compile(rb"^([<>ch.][fdLDS][^ ]{9}|\*deleting  ) (.*)$")
    prog_re = re.compile(rb"^\s*[\d,]+\s+\d{1,3}%\s")
    out = sys.stdout.buffer
    last_t, pending = 0.0, None
    with open(changes_path, "ab") as changes:
        buf = b""
        while True:
            chunk = sys.stdin.buffer.read1(65536) if hasattr(sys.stdin.buffer, "read1") else sys.stdin.buffer.read(65536)
            if not chunk:
                break
            buf += chunk
            parts = re.split(rb"[\r\n]", buf)
            buf = parts.pop()
            for line in parts:
                if not line.strip():
                    continue
                m = item_re.match(line)
                if m:
                    changes.write(m.group(1) + b" " + tier.encode() + b"/" + m.group(2) + b"\n")
                elif prog_re.match(line):
                    now = time.monotonic()
                    if now - last_t >= interval:
                        out.write(line + b"\n")
                        out.flush()
                        last_t, pending = now, None
                    else:
                        pending = line
                else:
                    out.write(line + b"\n")
                    out.flush()
        if buf.strip():
            out.write(buf + b"\n")
        if pending:
            out.write(pending + b"\n")
        out.flush()



def _load_config(path: str) -> dict:
    try:
        return json.loads(Path(path).read_text())
    except Exception:
        return {}


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    cmd, arg = argv[1], argv[2]
    if cmd == "list":
        for s in sources(_load_config(arg)):
            print(f"{s['name']}\t{s['path']}\t{s['mount'] or ''}")
    elif cmd == "write-layout":
        cfg = _load_config(argv[3]) if len(argv) > 3 else None
        write_layout(Path(arg), sys.stdin.readlines(), cfg)
    elif cmd == "backup-dst":
        print(backup_dst(_load_config(arg)))
    elif cmd == "progress-filter":
        progress_filter(arg, argv[3] if len(argv) > 3 else "")
    elif cmd == "is-complete":
        return 0 if is_complete(Path(arg)) else 1
    elif cmd == "get":
        # tiers.py get <config.json> <key> : print a list or scalar config value, one per line
        v = _load_config(arg).get(argv[3]) if len(argv) > 3 else None
        for item in (v if isinstance(v, list) else ([] if v is None else [v])):
            print(item)
    elif cmd == "summarize":
        summarize(Path(arg))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
