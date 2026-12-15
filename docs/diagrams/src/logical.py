from common import LAYER_CSS, icard, layer, legend, page

H, GAP, TOP = 52, 11, 150
rows = [
    ("Access", [icard("app", "app-window", "Backup Manager", "port 8580: browse, restore"),
                icard("app", "chart-line", "Storage Insights", "live I/O, capacity, space map"),
                icard("app", "terminal", "Command Line", "backup.sh --check, recover.sh"),
                icard("app", "lock", "Request Guard", "localhost or token, host allowlist")]),
    ("Schedule", [icard("other", "database", "Database Dumps", "01:30, before the backup"),
                  icard("app", "calendar-clock", "Nightly Snapshot", "02:00, every tier"),
                  icard("copper", "cloud", "Copper Upload", "hourly check, runs when due"),
                  icard("app", "list-checks", "DR Drill", "monthly restore test")]),
    ("Engine", [icard("app", "copy", "backup.sh", "rsync --link-dest"),
                icard("app", "layers", "tiers.py", "tiers, change maps"),
                icard("app", "history", "retention.py", "space guard, 30 days"),
                icard("copper", "key-round", "copper.sh", "restic over rclone"),
                icard("app", "bell", "notify.py", "email and webhook")]),
    ("Safety<br>Guarantees", [icard("app", "shield-check", "Atomic Snapshots", "hidden until complete"),
                              icard("app", "lock", "One Drive Lock", "no overlapping jobs"),
                              icard("app", "undo-2", "Safety Snapshot", "before every restore"),
                              icard("app", "list-checks", "Config Validation", "before every run"),
                              icard("app", "hard-drive", "Unplugged Drive", "skipped, never emptied")]),
    ("On the<br>Backup Drive", [icard("silver", "folder-tree", "One Folder per Night", "a complete, browsable copy"),
                                icard("silver", "link", "Hard Links", "unchanged files cost no space"),
                                icard("silver", "file-text", "_system/", "crontab, mounts, services"),
                                icard("silver", "archive", "recover.sh + Guide", "at the top of the drive")]),
    ("Storage<br>Tiers", [icard("platinum", "cpu", "Platinum: Internal NVMe", "live data · 13.2 GB/s read"),
                          icard("gold", "hard-drive", "Gold: Micron X10 SSD", "live data · 1.47 GB/s read"),
                          icard("silver", "server", "Silver: Seagate 8 TB HDD", "30 nights · 198 MB/s read"),
                          icard("copper", "cloud", "Copper: Google Drive", "encrypted offsite · designed")]),
    ("Runtime", [icard("other", "cpu", "NVIDIA DGX OS", "Ubuntu 24.04, Arm64"),
                 icard("other", "code", "Python 3, FastAPI", "no build step"),
                 icard("other", "server", "systemd + cron", "user service, no root"),
                 icard("other", "workflow", "rsync, restic, rclone", "standard Linux tools")]),
]
html = [f"<style>{LAYER_CSS}</style>"]
for i, (name, cards) in enumerate(rows):
    top = TOP + i * (H + GAP)
    hero = name.startswith("Storage")
    html.append(layer(top, H, name, cards,
                      "background:linear-gradient(90deg,#EAF1FB,#FBF4DF 40%,#F1F2F4 70%,#FBEDE4);box-shadow:0 0 0 1.6px #2F6FA3 inset" if hero else ""))
    if i:
        html.append(f'<div class="up" style="top:{top - 9.5}px;left:{36 + 112 + 8 + 400}px"></div>')
side_top = TOP
html.append(f'<div class="side" style="top:{side_top}px;height:{3 * (H + GAP) - GAP}px"><h4>Observe</h4>'
            + icard("app", "bell", "Notifications", "only when something fails")
            + icard("app", "file-text", "Logs and Change Maps", "what changed, every night")
            + icard("app", "list-checks", "DR Drill Report", "restorable, not just present")
            + "</div>")
side2 = TOP + 3 * (H + GAP)
html.append(f'<div class="side" style="top:{side2}px;height:{4 * (H + GAP) - GAP}px"><h4>Recover</h4>'
            + icard("app", "search", "Browse and Download", "any file, any night")
            + icard("app", "undo-2", "Restore", "whole tier or chosen files")
            + icard("app", "server", "New DGX Spark", "recover.sh, from the drive")
            + icard("copper", "key-round", "From Copper", "restic + the Copper password")
            + "</div>")
html.append(legend(TOP + 7 * (H + GAP) + 4))
html.append(f'<div class="foot" style="top:{TOP + 7 * (H + GAP) + 28}px">Read speeds: fio, Dec 13, 2026, mean of 5 rounds. '
            'Copper is designed, not yet connected. The appliance is open source (Apache-2.0).</div>')
open("../logical.html", "w").write(page("Backup Appliance: Logical Architecture",
                                        "Seven Layers, Four Tiers, One Rule: Never Make Things Worse",
                                        "".join(html), ""))
print("ok")
