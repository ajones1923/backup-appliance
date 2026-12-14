#!/usr/bin/env python3
"""Storage tiers backed up to the Silver tier (Seagate 8 TB HDD).

    Platinum  /home/adam                  internal 4 TB NVMe (DGX Spark)
    Gold      /mnt/external/micron-x10    Micron X10 4 TB external SSD

Each snapshot holds one folder per tier (<snapshot>/platinum/, <snapshot>/gold/)
plus a .layout.json recording which source each folder came from, so restore and
verify map files back to the right place even if the source list changes later.
Snapshots without .layout.json are the pre-tier layout: the snapshot root is a
copy of /home/adam/projects/.

Override the defaults with a "sources" list in config.json, same shape as
DEFAULT_SOURCES. "mount" means: skip the tier unless that path is a mountpoint,
so an unplugged drive is reported instead of backed up as an empty folder.

CLI (used by backup.sh):
    tiers.py list <config.json>        name<TAB>path<TAB>mount, one tier per line
    tiers.py write-layout <snapshot>   reads name<TAB>path<TAB>status<TAB>exit lines on stdin
    tiers.py summarize <snapshot>      writes <snapshot>/.changes.json from .changes.txt
"""

import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

DEFAULT_SOURCES = [
    {"name": "platinum", "label": "Platinum", "path": "/home/adam", "mount": None,
     "device": "Internal 4 TB NVMe"},
    {"name": "gold", "label": "Gold", "path": "/mnt/external/micron-x10",
     "mount": "/mnt/external/micron-x10", "device": "Micron X10 4 TB NVMe Drive"},
]
LEGACY_SOURCE = "/home/adam/projects"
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
            "path": str(s["path"]).rstrip("/") or "/",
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
        return [{"name": None, "path": LEGACY_SOURCE, "dir": snapshot}]
    out = []
    for name, info in layout.get("tiers", {}).items():
        d = snapshot / name
        if _NAME_RE.match(name) and d.is_dir():
            out.append({"name": name, "path": info.get("path", ""), "dir": d})
    return out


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


def write_layout(snapshot: Path, rows: list[str]):
    tiers = {}
    for row in rows:
        f = row.rstrip("\n").split("\t")
        if len(f) < 4 or not _NAME_RE.match(f[0]):
            continue
        tiers[f[0]] = {"path": f[1], "status": f[2],
                       "exit": int(f[3]) if f[3].lstrip("-").isdigit() else None}
    (snapshot / LAYOUT_FILE).write_text(json.dumps({"layout": "tiered", "tiers": tiers}, indent=2))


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
        write_layout(Path(arg), sys.stdin.readlines())
    elif cmd == "summarize":
        summarize(Path(arg))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
