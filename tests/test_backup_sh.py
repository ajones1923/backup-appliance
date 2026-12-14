"""backup.sh end to end on temp folders."""
import json
import os
import signal
import subprocess
import time

from conftest import ROOT, run_backup, snapshots


def test_check_mode_copies_nothing(site):
    r = run_backup(site, "--check")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "platinum" in r.stdout and "gold" in r.stdout
    assert snapshots(site["dst"]) == []


def test_first_run_makes_complete_snapshot(site):
    r = run_backup(site)
    assert r.returncode == 0, r.stdout + r.stderr
    (snap,) = snapshots(site["dst"])
    assert (snap / ".complete").exists()
    assert (snap / "platinum" / "projects" / "app" / "f.txt").read_text() == "hello"
    assert (snap / "gold" / "ai" / "x" / "big.bin").exists()
    # excludes are anchored to each tier root
    assert not (snap / "platinum" / "projects" / "app" / "data" / "pgdata").exists()
    assert not (snap / "platinum" / ".cache").exists()
    # latest is RELATIVE, so the drive can be mounted anywhere
    assert os.readlink(site["dst"] / "latest") == snap.name
    layout = json.loads((snap / ".layout.json").read_text())
    assert layout["tiers"]["platinum"]["status"] == "ok"
    assert layout["excludes"] == site["cfg"]["excludes"]
    # system inventory and drive-root recovery docs
    assert (snap / "_system" / "README.txt").exists()
    assert "gold/ai/x" in (snap / "_system" / "cross-tier-links.txt").read_text()
    assert (site["dst"] / "RECOVERY.md").exists() and (site["dst"] / "recover.sh").exists()
    assert not list(site["dst"].glob(".inprogress-*"))


def test_second_run_hard_links_unchanged_files(site):
    run_backup(site, check=True)
    time.sleep(1.1)
    run_backup(site, check=True)
    a, b = snapshots(site["dst"])
    fa, fb = a / "gold/ai/x/big.bin", b / "gold/ai/x/big.bin"
    assert os.stat(fa).st_ino == os.stat(fb).st_ino


def test_skipped_tier_exit_3_snapshot_kept(site):
    site["gold"].rename(site["tmp"] / "gold-unplugged")
    r = run_backup(site)
    assert r.returncode == 3
    (snap,) = snapshots(site["dst"])
    assert (snap / "platinum").is_dir() and not (snap / "gold").exists()
    assert json.loads((snap / ".layout.json").read_text())["tiers"]["gold"]["status"] == "skipped"


def test_unreadable_files_exit_23_tier_incomplete(site):
    locked = site["plat"] / "projects" / "locked"
    locked.mkdir()
    (locked / "s").write_text("secret")
    locked.chmod(0)
    try:
        r = run_backup(site)
    finally:
        locked.chmod(0o755)
    assert r.returncode == 23
    (snap,) = snapshots(site["dst"])
    assert json.loads((snap / ".layout.json").read_text())["tiers"]["platinum"]["status"] == "incomplete"


def test_failed_tier_is_not_kept(site):
    cfg = json.loads(site["config"].read_text())
    cfg["bwlimit"] = "not-a-number"            # rsync refuses -> exit 1 for every tier
    site["config"].write_text(json.dumps(cfg))
    r = run_backup(site)
    assert r.returncode != 0
    assert snapshots(site["dst"]) == []
    assert not (site["dst"] / "latest").exists()


def test_interrupted_run_leaves_only_hidden_partial_then_cleaned(site):
    run_backup(site, check=True)
    good = snapshots(site["dst"])[0].name
    (site["plat"] / "projects" / "huge").write_bytes(os.urandom(64 << 20))
    env = {**site["env"], "BWLIMIT": "4M"}     # ~16 s copy: always interrupted mid-run
    p = subprocess.Popen([str(ROOT / "backup.sh")], env=env, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)
    os.killpg(p.pid, signal.SIGTERM)
    assert p.wait(timeout=30) == 130
    assert [s.name for s in snapshots(site["dst"])] == [good]          # no new dated folder
    assert os.readlink(site["dst"] / "latest") == good
    assert list(site["dst"].glob(".inprogress-*"))                     # partial is hidden
    (site["plat"] / "projects" / "huge").unlink()
    time.sleep(1.1)
    run_backup(site, check=True)                                        # next run cleans it
    assert not list(site["dst"].glob(".inprogress-*"))


def test_missing_canary_is_reported(site):
    cfg = json.loads(site["config"].read_text())
    cfg["canary_paths"] = ["platinum/does-not-exist"]
    site["config"].write_text(json.dumps(cfg))
    r = run_backup(site)
    assert r.returncode == 4
    assert "canary missing" in (site["dst"] / "backup.log").read_text()
