"""Shared fixtures: a fake backup drive and fake tiers in a temp folder.

Nothing here touches the real drives, crontab or config: every script and the portal
are pointed at temp paths through BACKUP_CONFIG / BACKUP_DST / BACKUP_SKIP_MOUNT_CHECK.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture
def site(tmp_path):
    """A tiny two-tier setup: platinum + gold sources, an empty backup drive, a config."""
    plat, gold, dst = tmp_path / "plat", tmp_path / "gold", tmp_path / "dst"
    (plat / "projects" / "app" / "data" / "pgdata").mkdir(parents=True)
    (plat / ".cache").mkdir()
    (gold / "ai" / "x").mkdir(parents=True)
    dst.mkdir()
    (plat / "projects" / "app" / "f.txt").write_text("hello")
    (plat / "projects" / "app" / "data" / "pgdata" / "db").write_text("live db")
    (plat / ".cache" / "c").write_text("cache")
    (gold / "ai" / "x" / "big.bin").write_bytes(os.urandom(4096))
    (plat / "projects" / "linked").symlink_to(gold / "ai" / "x")
    cfg = {
        "backup_dst": str(dst),
        "sources": [{"name": "platinum", "path": str(plat)},
                    {"name": "gold", "path": str(gold)}],
        "excludes": ["/projects/app/data/pgdata", "/.cache/"],
        "canary_paths": ["platinum/projects"],
        "retention": {"mode": "simple", "keep_days": 30, "min_free_pct": 0},
        "pinned_snapshots": [],
    }
    config = tmp_path / "config.json"
    config.write_text(json.dumps(cfg))
    env = {**os.environ, "BACKUP_CONFIG": str(config), "BACKUP_SKIP_MOUNT_CHECK": "1"}
    env.pop("BACKUP_DST", None)
    yield {"tmp": tmp_path, "plat": plat, "gold": gold, "dst": dst, "config": config,
           "cfg": cfg, "env": env}
    # Tests create unreadable folders (and backups preserve their modes): make everything
    # removable again so pytest can clean up its temp folder.
    subprocess.run(["chmod", "-R", "u+rwX", str(tmp_path)], capture_output=True)


def run_backup(site, *args, check=False):
    return subprocess.run([str(ROOT / "backup.sh"), *args], env=site["env"],
                          capture_output=True, text=True, timeout=120, check=check)


def snapshots(dst: Path) -> list[Path]:
    return sorted(p for p in dst.iterdir() if p.name[:2] == "20")
