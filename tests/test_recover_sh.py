"""recover.sh against a backup made by backup.sh."""
import subprocess

from conftest import ROOT, run_backup


def recover(site, *args, **kw):
    return subprocess.run(["bash", str(ROOT / "recover.sh"), *args, "--drive", str(site["dst"])],
                          capture_output=True, text=True, timeout=60, **kw)


def test_check_and_preview_change_nothing(site):
    run_backup(site, check=True)
    target = site["tmp"] / "newhome"
    target.mkdir()
    assert "Found backups" in recover(site, "check").stdout
    r = recover(site, "home", "--to", str(target))
    assert "preview" in r.stdout and not any(target.iterdir())


def test_apply_restores_and_verify_matches(site):
    run_backup(site, check=True)
    target = site["tmp"] / "newhome"
    target.mkdir()
    (target / "keep.txt").write_text("mine")
    r = recover(site, "home", "--to", str(target), "--apply", stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (target / "projects" / "app" / "f.txt").read_text() == "hello"
    assert (target / "keep.txt").read_text() == "mine"           # never deletes
    assert "every file in the backup is present" in recover(site, "verify", "--to", str(target)).stdout


def test_apply_refuses_to_replace_without_consent(site):
    run_backup(site, check=True)
    target = site["tmp"] / "newhome"
    (target / "projects" / "app").mkdir(parents=True)
    (target / "projects" / "app" / "f.txt").write_text("newer local edit")
    r = recover(site, "home", "--to", str(target), "--apply", stdin=subprocess.DEVNULL)
    assert r.returncode != 0
    assert (target / "projects" / "app" / "f.txt").read_text() == "newer local edit"
