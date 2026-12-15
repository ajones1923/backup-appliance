"""Portal (app.py) API: security guard, schedule validation, browse, delete, restore."""
import importlib
import json
import os
import sys
import time

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from conftest import run_backup, snapshots

H = {"X-Backup-Portal": "1"}


@pytest.fixture
def portal(site, monkeypatch):
    for k, v in site["env"].items():
        if k.startswith("BACKUP_"):
            monkeypatch.setenv(k, v)
    monkeypatch.setenv("INSIGHTS_DISABLE", "1")
    monkeypatch.delenv("BACKUP_PORTAL_TOKEN", raising=False)
    monkeypatch.delenv("BACKUP_PORTAL_ALLOWED_HOSTS", raising=False)
    for m in ("app", "insights", "portal", "portal.security", "portal.schedule", "portal.models"):
        sys.modules.pop(m, None)
    app = importlib.import_module("app")
    with TestClient(app.app) as client:
        yield app, client


def wait_job(client, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        j = client.get("/api/jobs/current").json()
        if not j.get("running"):
            return j
        time.sleep(0.3)
    raise AssertionError("job did not finish")


def test_state_changing_request_needs_header(portal):
    _, c = portal
    assert c.post("/api/backup").status_code == 403
    assert c.put("/api/config/bwlimit", json={"bwlimit": None}).status_code == 403


def test_unknown_host_refused(portal):
    _, c = portal
    assert c.get("/api/health", headers={"Host": "evil.example"}).status_code == 403


def test_token_required_when_configured(site, monkeypatch, portal):
    app, _ = portal
    monkeypatch.setattr(app.security, "PORTAL_TOKEN", "s3cret")
    with TestClient(app.app) as c:
        assert c.get("/api/health").status_code == 401
        assert c.get("/api/health", headers={"Authorization": "Bearer s3cret"}).status_code == 200
        c.get("/?token=s3cret")                              # sets the cookie
        assert c.get("/api/health").status_code == 200


@pytest.mark.parametrize("expr", [
    "@hourly sh -c id #", "0 2 * * * ; rm -rf /", "0 2 * *", "0 2 * * * *", "0 2 * * mon%",
    "0 2 * * *\n@daily x"])
def test_cron_injection_rejected(portal, expr):
    app, _ = portal
    with pytest.raises(HTTPException):
        app._preset_to_cron(app.ScheduleRequest(preset="custom", cron_expression=expr))


def test_valid_cron_accepted(portal):
    app, _ = portal
    assert app._preset_to_cron(app.ScheduleRequest(preset="custom", cron_expression="0 */4 * * 1-5")) == "0 */4 * * 1-5"


def test_retention_cannot_be_set_to_zero(portal):
    _, c = portal
    assert c.put("/api/config/retention", json={"keep_days": 0}, headers=H).status_code == 400
    assert c.put("/api/config/retention", json={"mode": "everything"}, headers=H).status_code == 400
    assert c.put("/api/config/retention", json={"keep_days": 14}, headers=H).status_code == 200


def test_smtp_password_not_sent_to_new_server(portal, site):
    _, c = portal
    cfg = json.loads(site["config"].read_text())
    cfg["notifications"] = {"email": {"smtp_host": "mail.good", "smtp_user": "me", "smtp_pass": "pw"}}
    site["config"].write_text(json.dumps(cfg))
    r = c.put("/api/config/notifications", headers=H,
              json={"email": {"smtp_host": "mail.evil", "smtp_user": "me", "smtp_pass": "***"}})
    assert r.status_code == 400


def test_browse_paging_links_and_traversal(portal, site):
    _, c = portal
    run_backup(site, check=True)
    name = snapshots(site["dst"])[0].name
    r = c.get(f"/api/snapshots/{name}/browse", params={"path": "platinum/projects"}).json()
    link = next(e for e in r["entries"] if e["name"] == "linked")
    assert link["type"] == "link" and link["maps_to"] == "gold/ai/x"
    page = c.get(f"/api/snapshots/{name}/browse", params={"path": "platinum/projects", "limit": 1}).json()
    assert len(page["entries"]) == 1 and page["total"] == r["total"]
    for bad in ("../..", "platinum/projects/linked", "/etc"):
        assert c.get(f"/api/snapshots/{name}/browse", params={"path": bad}).status_code == 400
    f = c.get(f"/api/snapshots/{name}/download", params={"path": "platinum/projects/app/f.txt"})
    assert f.status_code == 200 and f.text == "hello"


def test_delete_latest_repoints_relative(portal, site):
    _, c = portal
    run_backup(site, check=True)
    time.sleep(1.1)
    run_backup(site, check=True)
    first, second = [s.name for s in snapshots(site["dst"])]
    assert c.delete(f"/api/snapshots/{second}", headers=H).status_code == 200
    assert os.readlink(site["dst"] / "latest") == first


def test_full_restore_takes_safety_snapshot(portal, site):
    _, c = portal
    run_backup(site, check=True)
    name = snapshots(site["dst"])[0].name
    (site["plat"] / "projects" / "app" / "f.txt").write_text("changed")
    (site["plat"] / "projects" / "app" / "new.txt").write_text("created after")
    r = c.post(f"/api/restore/{name}", json={"confirm": True, "tiers": ["platinum"]}, headers=H)
    assert r.status_code == 202, r.text
    assert wait_job(c)["exit_code"] == 0
    assert (site["plat"] / "projects" / "app" / "f.txt").read_text() == "hello"
    assert not (site["plat"] / "projects" / "app" / "new.txt").exists()
    # excluded live database untouched by --delete
    assert (site["plat"] / "projects" / "app" / "data" / "pgdata" / "db").exists()
    (pre,) = site["dst"].glob("pre-restore-*")
    assert (pre / ".complete").exists()
    assert (pre / "platinum" / "projects" / "app" / "new.txt").exists()


def test_selective_restore_is_literal_and_keeps_replaced(portal, site):
    _, c = portal
    odd = site["plat"] / "projects" / "app" / "we[i]rd*.txt"
    odd.write_text("v1")
    run_backup(site, check=True)
    name = snapshots(site["dst"])[0].name
    odd.write_text("v2")
    sibling = site["plat"] / "projects" / "app" / "weird.txt"
    sibling.write_text("untouched")
    r = c.post(f"/api/restore/{name}/selective", headers=H,
               json={"paths": ["platinum/projects/app/we[i]rd*.txt"], "confirm": True})
    assert r.status_code == 202, r.text
    assert wait_job(c)["exit_code"] == 0
    assert odd.read_text() == "v1" and sibling.read_text() == "untouched"
    assert list((site["dst"] / "restore-overwritten").rglob("we[[]i]rd*.txt"))


def test_architecture_page_and_diagrams(portal):
    app, c = portal
    r = c.get("/architecture")
    assert r.status_code == 200 and "Physical and Logical" in r.text
    for name, fname in app.DIAGRAMS.items():
        r = c.get(f"/architecture/diagram/{name}.png")
        if (app.HERE / "docs" / "diagrams" / fname).is_file():
            assert r.status_code == 200 and r.headers["content-type"] == "image/png"
        else:
            assert r.status_code == 404
    # Only the fixed names are served: no paths from the request.
    assert c.get("/architecture/diagram/..%2F..%2Fconfig.json.png").status_code == 404
    assert c.get("/architecture/diagram/other.png").status_code == 404


def test_architecture_info_is_generic_without_site_file(portal, monkeypatch, tmp_path):
    app, c = portal
    monkeypatch.setattr(app, "SITE_ARCHITECTURE", tmp_path / "missing.json")
    j = c.get("/api/architecture").json()
    assert j["tiers"] == {} and j["measured"] == [] and j["benchmark"] is None
    site = tmp_path / "architecture.json"
    site.write_text('{"benchmark": "fio", "tiers": {"gold": {"hw": "SSD"}}, "measured": [["gold", "1", "x"]]}')
    monkeypatch.setattr(app, "SITE_ARCHITECTURE", site)
    j = c.get("/api/architecture").json()
    assert j["tiers"]["gold"]["hw"] == "SSD" and j["benchmark"] == "fio" and len(j["measured"]) == 1
    site.write_text("not json")
    assert c.get("/api/architecture").json()["tiers"] == {}


def test_io_minutes_average_and_keep_peaks(portal, monkeypatch, tmp_path):
    import insights
    monkeypatch.setattr(insights, "IO_FILE", tmp_path / "io.jsonl")
    insights._io.clear()
    insights._io_trimmed["at"] = 0          # first write rewrites (trims) the file

    s = lambda t, r: {"t": t, "gold": {"r": r, "w": 0, "ri": 1, "wi": 0, "u": 10}}   # noqa: E731
    acc = None
    base = int(time.time() // 300 * 300) - 600
    for t, r in ((0, 10), (2, 30), (298, 20), (300, 99)):           # the first row ends at +300
        acc = insights._io_add(acc, s(base + t, r))
    row = insights._io[-1]
    assert row["t"] == base and row["gold"]["r"] == 20 and row["gold"]["pr"] == 30
    assert json.loads((tmp_path / "io.jsonl").read_text())["gold"]["pr"] == 30
    rows = [{"t": t, "gold": {"r": r, "w": 0, "ri": 0, "wi": 0, "u": 0, "pr": r * 2, "pw": 0}}
            for t, r in ((0, 1), (60, 3), (300, 5))]
    b = insights.io_buckets(rows, 0, 300)
    assert [x["t"] for x in b] == [0, 300]
    assert b[0]["gold"]["r"] == 2 and b[0]["gold"]["pr"] == 6 and b[1]["gold"]["pr"] == 10


def test_io_history_endpoint(portal):
    import insights
    _, c = portal
    insights._io.clear()
    insights._io_trimmed["at"] = time.time()
    now = time.time()
    insights._io.extend({"t": int(now - a), "gold": {"r": 1, "w": 2, "ri": 0, "wi": 0, "u": 5, "pr": 4, "pw": 8}}
                        for a in (90000, 3000, 120))
    d = c.get("/api/insights/io-history?window=86400").json()
    assert d["step"] == 300 and len(d["points"]) == 2     # the 25-hour-old minute is outside the day
    assert c.get("/api/insights/io-history?window=604800").json()["step"] == 1800
    assert c.get("/api/insights/io-history?window=99999999").json()["step"] == 7200   # capped at a month
