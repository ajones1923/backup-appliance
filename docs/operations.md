# Operations Guide

Day-to-day use: what to check, how to use the portal, and the routine jobs around it.

## What a Healthy System Looks Like

| Check | Healthy | Where |
|---|---|---|
| Last backup | Finished in the last 26 hours, exit 0 | Portal → Backup Overview |
| Snapshots | One per night going back about 30 days, plus pinned ones | Portal → Snapshots |
| Backup drive space | Under 90% used | Portal → Drive Health; Insights → Silver capacity |
| Gold | Mounted, included in last night's snapshot | Portal → Backup Overview (tier status) |
| Copper | Last upload under 48 hours old | `copper.log`; Insights page (planned) |
| Notifications | Test message arrives | Portal → Settings → Notifications → **Send test** |

**Silence means success.** The appliance notifies you only on failure. Glance at the portal weekly anyway: a broken notification setup is itself a silent failure.

## The Portal

Open **http://localhost:8580** on the Spark, or through an SSH tunnel (see [installation.md](installation.md)). Two pages:

### Backup Manager (`/`)

| Card | What it shows | What you can do |
|---|---|---|
| **Drive Health** | Backup drive size, used and free; SMART status | **Eject** before unplugging |
| **Storage Trend** | Drive usage over time | n/a |
| **Active Job** | A running backup, restore or verify: phase, %, speed, files, time left, live chart. Also shows cron-started runs | **Stop** (the partial snapshot is cleaned up) |
| **Backup Overview** | Last run, next scheduled run, each tier's status | **Backup Now**, **Schedule** |
| **Snapshots** | Every backup, newest first, with size, note and pin | **Browse**, **Changes**, **Verify**, **Restore**, **Pin**, **Note**, **Delete**; **Search** across all; **Diff** two |
| **Backup Log** | Tail of `backup.log` | n/a |

### Storage Insights (`/insights`)

Live I/O per tier (2-second updates), capacity history with fill projections, a map of what's using space (click to drill down), a 12-week backup calendar, and a retention timeline. Everything is sampled in the background; the page never slows the backup down.

## Common Tasks

### Back Up Now
Portal → **Backup Now**. If a scheduled run is already going, you'll see it in **Active Job** instead; two runs never overlap (they share `.backup.lock`).

### Find and Restore a File
1. **Search** (top of Snapshots) by file name, or **Browse** a backup.
2. Tick what you need → **Restore selected**. It's copied back to its original place.
3. Or copy it by hand: `cp -a /mnt/external/dgx1-backup/<night>/platinum/<path> <dest>`.

### See What Changed Last Night
**Changes** on a snapshot: added, modified and deleted counts per folder, plus a heatmap. **Diff** compares any two snapshots.

### Keep a Backup Forever
**Pin** it. Retention never deletes pinned snapshots. Add a **Note** saying why ("before the v2 migration").

### Pause Backups
**Schedule** → turn off. The crontab line is commented out, so turning it back on restores the same schedule. Do this before bulk data moves, and remember to turn it back on.

### Stop a Running Backup
**Active Job** → **Stop**. The run stops within seconds. Its unfinished copy was being written to a hidden `.inprogress-…` folder, so it never appears as a backup; the portal deletes it in the background, which can take a few minutes with millions of files.

### Unplug the Backup Drive Safely
Make sure no job is running → **Drive Health** → **Eject**. Or from Terminal: `sudo umount /mnt/external/dgx1-backup`.

### Move Data Between Tiers
Moving a big folder from Platinum to Gold (or back) makes the next backup copy it in full under the new tier, because hard links only work within a tier's history. Plan for one long night and the extra space. Leaving a symlink at the old location keeps scripts working, and the backup records the link in `_system/cross-tier-links.txt`.

## Routine Jobs (crontab)

| When | Job | Purpose |
|---|---|---|
| Before 02:00 | Your database dumps (see `contrib/`) | Consistent copies of live databases, into backed-up folders |
| 02:00 | `backup.sh` | Nightly snapshot to Silver (`# backup-portal-scheduler`) |
| Hourly :15 | `copper.sh` | Offsite upload when due (exits immediately otherwise) |
| 01:30 | `logrotate -s ~/.config/logrotate.state logrotate.conf` | Keeps `backup.log` under 20 MB × 5 |
| Monthly | `dr-drill.sh` | Non-destructive restore test |

## Logs

| Log | Contains |
|---|---|
| `/mnt/external/dgx1-backup/backup.log` | One line per step of every backup run, retention deletions, errors |
| `<snapshot>/.changes.txt` | Every file added, changed or deleted in that run |
| `copper.log` (repo folder) | Copper runs: start, summary, errors, retention |
| `journalctl --user -u backup-portal` | The portal itself |

## Exit Codes and Notifications

| `backup.sh` exit | Meaning | Notification |
|---|---|---|
| 0 | All tiers backed up | none |
| 3 | A tier was skipped (drive unplugged or missing); the rest was kept | "Backup Warning" |
| 23 | Some files couldn't be read (permissions); kept, tier marked "incomplete" | "Backup Warning" |
| 1 | Setup error (drive not mounted, can't create the snapshot) | "Backup Failed" |
| 4 | A `canary_paths` folder was missing or empty | "Backup Warning" |
| other rsync code | A tier failed; **the run was not kept** | "Backup Failed" |
| 130 | Stopped by you | none |

Exit 24 (files vanished during the copy) is normal on a live system and counts as success.

## Monthly Five-Minute Check

- [ ] Portal: last 30 nights all green
- [ ] Silver under 80% used, or the retention policy is shortening history (Insights → retention timeline)
- [ ] `./dr-drill.sh` passes
- [ ] Copper: `tail copper.log` shows a recent "completed"
- [ ] Notifications: **Send test** arrives
