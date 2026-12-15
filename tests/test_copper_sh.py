"""copper.sh against a local restic repository (skipped when restic isn't installed)."""
import json
import os
import shutil
import subprocess

import pytest

from conftest import ROOT

RESTIC = shutil.which("restic") or (os.path.expanduser("~/.local/bin/restic")
                                    if os.path.exists(os.path.expanduser("~/.local/bin/restic")) else None)
pytestmark = pytest.mark.skipif(RESTIC is None, reason="restic not installed")


@pytest.fixture
def copper(site):
    t = site["tmp"]
    (t / "pass").write_text("test-password\n")
    env = {**site["env"],
           "PATH": f"{os.path.dirname(RESTIC)}:{os.environ['PATH']}",
           "RESTIC_REPOSITORY": str(t / "repo"), "RESTIC_PASSWORD_FILE": str(t / "pass"),
           "COPPER_SILVER_LOCK": str(t / "silver.lock"), "COPPER_STATE": str(t / "state.json"),
           "COPPER_STATUS": str(t / "status.json"), "COPPER_LOG": str(t / "copper.log"),
           "COPPER_LOCK": str(t / "copper.lock")}
    return site, env


def run(env, *args):
    return subprocess.run([str(ROOT / "copper.sh"), *args], env=env, capture_output=True, text=True, timeout=120)


def restic(env, *args):
    return subprocess.run([RESTIC, *args, "--json"], env=env, capture_output=True, text=True, check=True).stdout


def test_first_run_creates_encrypted_snapshot_with_excludes(copper):
    site, env = copper
    assert run(env).returncode == 0
    snaps = json.loads(restic(env, "snapshots"))
    assert len(snaps) == 1 and set(snaps[0]["tags"]) == {"platinum", "gold"}
    lines = [json.loads(x) for x in restic(env, "ls", "latest").splitlines() if x.strip()]
    paths = [x["path"] for x in lines if x.get("struct_type") == "node"]
    assert any(p.endswith("/f.txt") for p in paths) and any(p.endswith("/big.bin") for p in paths)
    assert not any("pgdata" in p or "/.cache" in p for p in paths)  # config excludes, per tier
    assert json.loads((site["tmp"] / "state.json").read_text())["restic_exit"] == 0


def test_not_due_then_forced(copper):
    _site, env = copper
    run(env)
    run(env)                                                       # within 20 h: does nothing
    assert len(json.loads(restic(env, "snapshots"))) == 1
    run(env, "--force")
    assert len(json.loads(restic(env, "snapshots"))) == 2


def test_waits_while_silver_backup_runs(copper):
    site, env = copper
    with open(site["tmp"] / "silver.lock", "w") as lock:
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert run(env, "--force").returncode == 0
    assert not (site["tmp"] / "repo").exists()
