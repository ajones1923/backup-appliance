"""tiers.py and retention.py units."""
import json
import os
import subprocess
from datetime import datetime, timedelta

import retention
import tiers
from conftest import ROOT


def test_sources_expand_home():
    (src,) = [s for s in tiers.sources({"sources": [{"name": "p", "path": "~/x"}]})]
    assert src["path"] == os.path.expanduser("~/x")


def test_partial_snapshot_maps_to_no_tiers(tmp_path):
    snap = tmp_path / "2026-01-01_02-00-00"
    (snap / "platinum").mkdir(parents=True)          # no layout, no .changes.json
    assert tiers.snapshot_tiers(snap) == []
    assert not tiers.is_complete(snap)


def test_legacy_snapshot_detected_only_when_finished(tmp_path):
    snap = tmp_path / "2025-01-01_02-00-00"
    (snap / "hcls").mkdir(parents=True)
    assert not tiers.is_legacy(snap)
    (snap / ".changes.json").write_text("{}")
    assert tiers.is_legacy(snap) and tiers.is_complete(snap)
    assert tiers.snapshot_tiers(snap)[0]["name"] is None


def test_parse_change_line():
    assert tiers.parse_change_line(">f+++++++++ platinum/a b.txt") == ("added", "platinum/a b.txt")
    assert tiers.parse_change_line(">f.st...... gold/x") == ("modified", "gold/x")
    assert tiers.parse_change_line("*deleting   platinum/old") == ("deleted", "platinum/old")


def test_progress_filter_splits_output(tmp_path):
    changes = tmp_path / "changes.txt"
    raw = (b">f+++++++++ a.txt\r    1,000  10%  1.00MB/s    0:00:09\r"
           b"rsync: opendir failed: Permission denied (13)\n*deleting   old\n"
           b"    9,000 100%  1.00MB/s    0:00:00 (xfr#1, to-chk=0/2)\n")
    out = subprocess.run(["python3", str(ROOT / "tiers.py"), "progress-filter", str(changes), "gold"],
                         input=raw, capture_output=True, check=True).stdout.decode()
    assert "Permission denied" in out and "100%" in out and "a.txt" not in out
    assert changes.read_text().splitlines() == [">f+++++++++ gold/a.txt", "*deleting   gold/old"]


def _snap(dst, days_ago, complete=True):
    d = dst / (datetime.now() - timedelta(days=days_ago)).strftime("%Y-%m-%d_%H-%M-%S")
    (d / "platinum").mkdir(parents=True)
    if complete:
        (d / ".complete").write_text("x")
    return d


def test_age_pass_keeps_pinned_latest_and_recent(tmp_path):
    old, pinned, recent = _snap(tmp_path, 40), _snap(tmp_path, 41), _snap(tmp_path, 1)
    (tmp_path / "latest").symlink_to(recent.name)
    retention.age_pass(tmp_path, {"retention": {"keep_days": 30}, "pinned_snapshots": [pinned.name]}, None)
    assert not old.exists() and pinned.exists() and recent.exists()


def test_zero_keep_days_cannot_wipe_history(tmp_path):
    keep = _snap(tmp_path, 0.5)
    retention.age_pass(tmp_path, {"retention": {"keep_days": 0}}, None)
    assert keep.exists()


def test_unknown_mode_deletes_nothing(tmp_path):
    old = _snap(tmp_path, 400)
    retention.age_pass(tmp_path, {"retention": {"mode": "bogus"}}, None)
    assert old.exists()


def test_clean_pass_removes_partials_with_readonly_dirs(tmp_path):
    part = tmp_path / ".inprogress-2026-01-01_02-00-00" / "platinum" / "ro"
    part.mkdir(parents=True)
    (part / "f").write_text("x")
    part.chmod(0o555)
    keep = tmp_path / ".inprogress-2026-01-02_02-00-00"
    keep.mkdir()
    retention.clean_pass(tmp_path, {}, keep.name)
    assert not (tmp_path / ".inprogress-2026-01-01_02-00-00").exists() and keep.exists()


def test_write_layout_records_excludes(tmp_path):
    tiers.write_layout(tmp_path, ["platinum\t/home/u\tok\t0\n"], {"excludes": ["/x"]})
    d = json.loads((tmp_path / ".layout.json").read_text())
    assert d["excludes"] == ["/x"] and d["tiers"]["platinum"]["status"] == "ok"


def test_validate_catches_typos_and_dangerous_configs(tmp_path):
    home = tmp_path / "home"
    (home / "backup").mkdir(parents=True)
    probs = tiers.validate({
        "backup_dst": str(home / "backup"), "exludes": [],
        "sources": [{"name": "Platinum", "path": str(home)}, {"name": "x", "path": str(home / "backup" / "y")}],
        "retention": {"keep_days": 0}, "bwlimit": "fast"})
    text = "\n".join(f"{lvl}: {m}" for lvl, m in probs)
    assert "unknown setting 'exludes'" in text
    assert "must be lowercase" in text
    assert "would back itself up" in text
    assert "inside the backup drive" in text
    assert "keep_days must be at least 1" in text
    assert "bwlimit 'fast'" in text


def test_validate_accepts_example_config():
    cfg = json.loads((ROOT / "config.example.json").read_text())
    assert [p for p in tiers.validate(cfg, check_paths=False) if p[0] == "error"] == []
