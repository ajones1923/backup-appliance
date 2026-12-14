# DGX Spark Backup & Recovery System

## Step-by-Step Guide: Installation, Configuration, Backups & Restores

---

## Table of Contents

1. [System Overview](#1-system-overview)
2. [Prerequisites](#2-prerequisites)
3. [Installation](#3-installation)
4. [Configuration](#4-configuration)
5. [Running Your First Backup](#5-running-your-first-backup)
6. [Scheduled Backups](#6-scheduled-backups)
7. [Restoring from a Snapshot](#7-restoring-from-a-snapshot)
8. [Managing Snapshots](#8-managing-snapshots)
9. [Understanding the Dashboard](#9-understanding-the-dashboard)
10. [Understanding the Change Map](#10-understanding-the-change-map)
11. [Troubleshooting](#11-troubleshooting)
12. [File Reference](#12-file-reference)

---

## 1. System Overview

The DGX Spark uses a three-tier storage layout, and this appliance protects the two working tiers by copying them to the third:

| Tier | Device | Mounted at | Role |
|---|---|---|---|
| **Platinum** | Internal 4 TB NVMe | `/` (backed up: `/home/adam`) | Hot: OS, projects, models |
| **Gold** | Micron X10 4 TB NVMe Drive (external SSD) | `/mnt/external/micron-x10` | Warm working data |
| **Silver** | Seagate 8 TB HDD (external) | `/mnt/external/dgx1-backup` | Backup of Platinum + Gold |

Each nightly snapshot holds one folder per tier. It uses **rsync with hard links**, so unchanged files point at the previous snapshot and only changes consume space. A web dashboard provides real-time monitoring, manual backup/restore controls, and per-snapshot change visualization. Both external drives are mounted **by UUID** in `/etc/fstab` (never `/dev/sdX`, which changes when drives are replugged).

**Key features:**
- Incremental backups via hard-link deduplication, per tier
- Web dashboard at `http://<dgx-ip>:8580`
- Real-time progress monitoring with speed/throughput charts
- Scheduled backups (configurable from the dashboard; default: daily at 2 AM)
- 30-day retention plus a free-space guard (oldest snapshots are removed first until 10% of Silver is free)
- Per-snapshot change maps showing added/modified/deleted files
- Restore whole tiers (with an automatic safety snapshot first) or selected files
- An unplugged Gold drive is reported (exit 3 + notification), not backed up as empty

**Architecture:**

```
Platinum  /home/adam/                 Gold  /mnt/external/micron-x10/
        \                                 /
         v  rsync --link-dest (per tier) v
Silver  /mnt/external/dgx1-backup/   (Seagate 8 TB HDD)
  ├── 2026-12-14_02-00-01/
  │     ├── platinum/        (copy of /home/adam)
  │     ├── gold/            (copy of the Micron X10)
  │     ├── _system/crontab.txt
  │     └── .layout.json     (which source each folder came from)
  ├── latest -> (symlink to newest)
  └── backup.log
```

Tier definitions live in `tiers.py` (override with a `sources` list in `config.json`). Exclude patterns in `config.json` that start with `/` are anchored to each tier's root, e.g. `/projects/marketing-assistant/data/pgdata` or `/.cache/`. Snapshots taken before December 2026 (on the old WD 6 TB drive) have no `.layout.json`; the dashboard treats their root as a copy of `/home/adam/projects/`.

---

## 2. Prerequisites

- Ubuntu Linux (tested on Ubuntu 24.04, DGX Spark)
- Python 3.12+
- rsync (pre-installed on Ubuntu)
- An external drive formatted as ext4

### Preparing the External Drive

If starting fresh with a new drive:

```bash
# Identify the drive (look for the correct size/device)
lsblk

# Format as ext4 (WARNING: erases all data)
sudo mkfs.ext4 /dev/sda1

# Create mount point
sudo mkdir -p /mnt/external/dgx1-backup

# Mount the drive
sudo mount /dev/sda1 /mnt/external/dgx1-backup

# Take ownership
sudo chown $USER:$USER /mnt/external/dgx1-backup

# Add to fstab for auto-mount on boot
echo '/dev/sda1 /mnt/external/dgx1-backup ext4 defaults,nofail 0 2' | sudo tee -a /etc/fstab
```

Verify:

```bash
df -h /mnt/external/dgx1-backup
# Should show /dev/sda1 with your drive's capacity
```

---

## 3. Installation

### Step 1: Create the Backup Script

```bash
# The backup script should be at /home/adam/projects/backup-appliance/backup.sh
# Make it executable
chmod +x /home/adam/projects/backup-appliance/backup.sh
```

The backup script performs the following operations:
1. Checks the external drive is mounted
2. Creates a timestamped snapshot using rsync with hard links
3. Captures file-level change data (added/modified/deleted)
4. Generates a `.changes.json` summary per snapshot
5. Updates the `latest` symlink
6. Removes snapshots older than 30 days

### Step 2: Install the Web Portal

```bash
# Create the portal directory
mkdir -p /home/adam/projects/backup-appliance
cd /home/adam/projects/backup-appliance

# Create a Python virtual environment
python3 -m venv venv
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

**Dependencies** (in `requirements.txt`):
```
fastapi>=0.115.0
uvicorn[standard]>=0.32.0
```

### Step 3: Test the Portal

```bash
cd /home/adam/projects/backup-appliance
source venv/bin/activate
python3 app.py
```

Open `http://<your-dgx-ip>:8580` in a browser. You should see the dashboard with drive health information. Press `Ctrl+C` to stop the test.

### Step 4: Install as a System Service

This ensures the portal starts on boot and stays running:

```bash
# Create systemd user service directory
mkdir -p ~/.config/systemd/user

# The service file should be at:
# ~/.config/systemd/user/backup-portal.service

# Enable and start the service
systemctl --user daemon-reload
systemctl --user enable backup-portal
systemctl --user start backup-portal

# Allow the service to run after SSH logout
sudo loginctl enable-linger $USER
```

Verify it is running:

```bash
systemctl --user status backup-portal
# Should show "active (running)"

curl http://localhost:8580/api/health
# Should return: {"status":"ok","drive_mounted":true}
```

### Step 5: Set Up Scheduled Backups

```bash
crontab -e
```

Add the following line for backups every 2 hours:

```
0 */2 * * * /home/adam/projects/backup-appliance/backup.sh >> /mnt/external/dgx1-backup/backup.log 2>&1
```

Verify:

```bash
crontab -l
# Should show the backup line
```

---

## 4. Configuration

### Backup Script Settings

Edit `/home/adam/projects/backup-appliance/backup.sh` to change these values:

| Setting | Default | Description |
|---------|---------|-------------|
| `BACKUP_SRC` | `/home/adam/projects/` | Directory to back up |
| `BACKUP_DST` | `/mnt/external/dgx1-backup` | Backup destination on external drive |
| `RETENTION_DAYS` | `30` | Days to keep snapshots before auto-delete |

### Portal Settings

Edit `/home/adam/projects/backup-appliance/app.py` to change:

| Setting | Default | Description |
|---------|---------|-------------|
| `PORT` | `8580` | Web portal port number |
| `BACKUP_SCRIPT` | `/home/adam/projects/backup-appliance/backup.sh` | Path to backup script |

### Backup Frequency

Edit the cron schedule (`crontab -e`):

| Schedule | Cron Expression |
|----------|----------------|
| Every 2 hours | `0 */2 * * *` |
| Every hour | `0 * * * *` |
| Daily at 2 AM | `0 2 * * *` |
| Every 6 hours | `0 */6 * * *` |

### Exclude Patterns

Paths can be excluded from backups via the dashboard (Settings → Excludes) or by
editing the `excludes` list in `config.json`. Patterns are passed to rsync's
`--exclude` and are relative to the source root (`/home/adam/projects/`); a
leading `/` anchors a pattern to that root.

**Excluded by default:** the live Docker-volume directories under
`marketing-assistant/data/`. These belong to running containers (PostgreSQL,
Milvus, Redis, Grafana, Prometheus), are owned by container users and
unreadable by `adam` (which otherwise causes rsync to exit 23), and would be
torn/inconsistent if file-copied while the stack is running. Their data is
instead protected logically via `data/backups/` (`pg_dump` output), which **is**
backed up.

```json
"excludes": [
  "/marketing-assistant/data/pgdata",
  "/marketing-assistant/data/milvus",
  "/marketing-assistant/data/etcd",
  "/marketing-assistant/data/redis",
  "/marketing-assistant/data/grafana",
  "/marketing-assistant/data/prometheus"
]
```

Everything else under `data/` (notably `artifacts/`, ~232 GB) is still backed
up. `config.json` is git-ignored (it also holds notification credentials), so
these settings live only on the appliance — this guide is their record.

### Service Management

```bash
# Restart after configuration changes
systemctl --user restart backup-portal

# Stop the portal
systemctl --user stop backup-portal

# View portal logs
journalctl --user -u backup-portal -f
```

---

## 5. Running Your First Backup

### Option A: From the Web Dashboard

1. Open `http://<your-dgx-ip>:8580` in a browser
2. Click **"Run Backup Now"**
3. The Active Job panel will appear showing:
   - **Phase**: Initializing > Scanning > Transferring > Linking > Done
   - **Progress bar**: Percentage of data transferred
   - **Stats**: Speed, duration, files processed, data transferred
   - **Chart**: Real-time graph of transfer speed and progress
4. Wait for the toast notification: "backup completed successfully"
5. The new snapshot will appear in the Snapshots table

### Option B: From the Command Line

```bash
/home/adam/projects/backup-appliance/backup.sh
```

Monitor progress in the portal or check the log:

```bash
tail -f /mnt/external/dgx1-backup/backup.log
```

### What to Expect

**First backup**: Takes the longest since all files must be copied. For ~1.3 TB of data, expect several hours depending on drive speed.

**Subsequent backups**: Much faster. Only changed files are copied; unchanged files are hard-linked (near-instant). A typical incremental backup with ~24 GB of changes takes 10-30 minutes.

### Understanding Backup Phases

| Phase | What Happens |
|-------|-------------|
| **Initializing** | Backup script starts, validates drive is mounted |
| **Scanning** | rsync builds a list of all files to process |
| **Transferring** | Changed files are being copied to the snapshot |
| **Linking** | Unchanged files are being hard-linked (no data copied) |
| **Finalizing** | Cleanup, symlink update, old snapshot deletion |
| **Done** | Backup complete |

---

## 6. Scheduled Backups

Backups run on a cron schedule managed from the dashboard (Settings → Schedule),
which writes a single `# backup-portal-scheduler` line to your crontab. The
shipped default is **daily at 2 AM**:

```
0 2 * * * /home/adam/projects/backup-appliance/backup.sh >> /mnt/external/dgx1-backup/backup.log 2>&1 # backup-portal-scheduler
```

You can switch to every-2h/4h/6h/12h, weekly, or a custom cron expression from
the dashboard without editing crontab by hand. With hard-link deduplication,
storage usage grows only by the amount of actual data changes between runs.

### Verify Cron is Working

The dashboard shows cron status in the Actions bar:
- Green dot + schedule = configured and active
- Red dot + "not configured" = cron entry missing

From the command line:

```bash
crontab -l | grep backup
```

### View Backup History

Click **"Backup Log"** at the bottom of the dashboard to see timestamps of all completed backups. Each entry shows:

```
Mon Mar  2 14:00:01 2026: Backup started -> /mnt/external/dgx1-backup/2026-03-02_14-00-01
Mon Mar  2 14:12:45 2026: Backup completed -> /mnt/external/dgx1-backup/2026-03-02_14-00-01
```

---

## 7. Restoring from a Snapshot

Restoring overwrites `/home/adam/projects/` with the exact state from a chosen snapshot.

> **WARNING**: Restore uses `rsync --delete`, which will remove files that did not exist at the time of the snapshot. Make sure you want to revert before proceeding.

### From the Web Dashboard

1. Open `http://<your-dgx-ip>:8580`
2. Find the snapshot you want to restore from in the Snapshots table
3. Click **"Restore"** next to that snapshot
4. A confirmation dialog will appear warning you about the overwrite
5. Click **"Restore"** to confirm
6. The Active Job panel will show restore progress
7. Wait for the "restore completed successfully" notification

### From the Command Line

```bash
rsync -a --delete /mnt/external/dgx1-backup/<snapshot-name>/ /home/adam/projects/
```

For example:

```bash
rsync -a --delete /mnt/external/dgx1-backup/2026-03-02_14-16-38/ /home/adam/projects/
```

### After Restoring

- Verify your files are correct in `/home/adam/projects/`
- Restart any services that depend on those files (e.g., Docker containers)
- The restore does not delete any snapshots — you can restore again if needed

---

## 8. Managing Snapshots

### Viewing Snapshots

The Snapshots table shows all available snapshots sorted newest-first:
- **Name**: Timestamp format `YYYY-MM-DD_HH-MM-SS`
- **Date**: Human-readable date
- **Size**: Apparent size (computed in background)
- **Latest badge**: Marks the most recent snapshot

### Deleting a Snapshot

1. Click **"Delete"** next to the snapshot
2. Confirm in the dialog
3. If the deleted snapshot was the latest, the symlink automatically updates to the next newest

From the command line:

```bash
rm -rf /mnt/external/dgx1-backup/<snapshot-name>
```

### Stopping a Running Backup

1. Click the red **"Stop Backup"** button that appears during a running job
2. Confirm in the dialog
3. The backup process and all child processes will be terminated
4. Note: A partial snapshot may be left on disk — you can delete it manually

### Storage Management

The dashboard's **Drive Health** card shows:
- Total, used, and free space
- Color-coded progress bar (green < 70%, amber 70-90%, red > 90%)

With 30-day retention and 12 backups/day, old snapshots are automatically deleted. At typical usage (~24 GB changed per backup), the system uses approximately:
- ~1.3 TB for the base snapshot
- ~24 GB x 12 x 30 = ~8.6 TB for changes (theoretical max)
- In practice, much less due to hard-link deduplication

---

## 9. Understanding the Dashboard

### Layout

```
+---------------------------------------------------+
|  DGX Spark Backup Manager          [Drive Status]  |
+---------------------------------------------------+
|  DRIVE HEALTH                                      |
|  [=========                              ] 15%     |
|  Total: 5.4 TB  |  Used: 745 GB  |  Free: 4.5 TB  |
+---------------------------------------------------+
|  [Run Backup Now] [Stop] [Refresh]  Cron: 0 */2..  |
+---------------------------------------------------+
|  ACTIVE JOB (visible during backup/restore)        |
|  [Transferring]  Backup           elapsed: 3m 42s  |
|  345.2 GB ================================= 26%    |
|  Speed: 120MB/s | Duration: 3m 42s | Files: 1,234  |
|  [--- real-time chart ---]                         |
+---------------------------------------------------+
|  SNAPSHOTS                                         |
|  Name              | Date     | Size | Actions     |
|  2026-03-02_16-00  | Mar 2... | 745G | [C] [R] [D] |
+---------------------------------------------------+
|  BACKUP LOG  (collapsible)                         |
+---------------------------------------------------+
```

### Real-Time Chart

During a backup, the chart shows two metrics:
- **Blue line (left axis)**: Transfer speed in MB/s or GB/s
- **Green line (right axis)**: Overall progress percentage

The chart updates every second and builds a complete picture of backup performance over time.

### Phase Indicators

| Badge Color | Phase | Meaning |
|------------|-------|---------|
| Purple | Initializing | Starting up |
| Yellow | Scanning | Building file list |
| Green | Transferring | Copying changed files |
| Yellow | Linking | Hard-linking unchanged files |
| Purple | Finalizing | Cleanup and symlink update |
| Green | Done | Backup complete |

During the **Linking** phase, the progress bar pulses to indicate the system is actively working even though no new data is being written.

---

## 10. Understanding the Change Map

Each snapshot has a **"Changes"** button that reveals a visual summary of what changed.

### Summary Line

```
+24,567 added  ~1,234 modified  -89 deleted
```

### Block Grid

Each colored block represents a top-level directory:

| Color | Meaning |
|-------|---------|
| Green | Mostly new files added |
| Amber | Mostly files modified |
| Red | Mostly files deleted |

- **Block size** scales with the number of changes (more changes = larger block)
- **Hover** over any block to see: directory name, exact counts (+added, ~modified, -deleted), and total bytes

### Example

```
[  marketing-assistant  ] [  data  ] [ lib ]
[    +500 ~200 -10      ] [ +50 ~30] [~15 ]
```

This tells you at a glance where most changes happened between snapshots.

---

## 11. Troubleshooting

### Portal won't start

```bash
# Check service status
systemctl --user status backup-portal

# Check logs
journalctl --user -u backup-portal --no-pager -n 30

# Common fix: port in use
# Find and kill the process using port 8580
fuser -k 8580/tcp
systemctl --user restart backup-portal
```

### Drive not mounted

```bash
# Check if drive is connected
lsblk | grep sda

# Mount manually
sudo mount /dev/sda1 /mnt/external/dgx1-backup

# Check fstab for auto-mount
grep dgx1-backup /etc/fstab
```

### Backup stuck or hung

```bash
# Check for running rsync processes
pgrep -af rsync

# Kill all backup-related processes
pkill -f "rsync.*dgx1-backup"
pkill -f backup.sh

# Clean up partial snapshot (check which is incomplete)
ls -lt /mnt/external/dgx1-backup/
rm -rf /mnt/external/dgx1-backup/<incomplete-snapshot>
```

### "External backup already running" error

This means an rsync process is running outside the portal's control. Either:
1. Wait for it to finish, or
2. Kill it: `pkill -f "rsync.*dgx1-backup"`

### Portal not accessible from browser

```bash
# Verify portal is running and listening
ss -tlnp | grep 8580

# Should show:
# LISTEN 0.0.0.0:8580

# If not, restart:
systemctl --user restart backup-portal
```

### Cron backups not running

```bash
# Verify cron entry exists
crontab -l | grep backup

# Check cron logs
grep backup /var/log/syslog | tail -10

# Test the script manually
/home/adam/projects/backup-appliance/backup.sh
```

---

## 12. File Reference

All portal files live in `/home/adam/projects/backup-appliance/`:

| File | Purpose |
|------|---------|
| `/home/adam/projects/backup-appliance/backup.sh` | Main backup script (rsync + change tracking + retention) |
| `/home/adam/projects/backup-appliance/app.py` | Web portal backend (FastAPI) |
| `/home/adam/projects/backup-appliance/index.html` | Web portal frontend (HTML/CSS/JS) |
| `/home/adam/projects/backup-appliance/notify.py` | Shared email/webhook notification helper |
| `/home/adam/projects/backup-appliance/config.json` | Portal config (schedule, excludes, retention, notifications) |
| `/home/adam/projects/backup-appliance/requirements.txt` | Python dependencies |
| `/home/adam/projects/backup-appliance/venv/` | Python virtual environment |
| `~/.config/systemd/user/backup-portal.service` | Systemd service definition |
| `/mnt/external/dgx1-backup/` | Backup destination (external drive) |
| `/mnt/external/dgx1-backup/backup.log` | Backup operation log |
| `/mnt/external/dgx1-backup/latest` | Symlink to most recent snapshot |
| `/mnt/external/dgx1-backup/<timestamp>/` | Individual snapshot directories |
| `/mnt/external/dgx1-backup/<timestamp>/.changes.json` | Change summary per snapshot |
| `/mnt/external/dgx1-backup/<timestamp>/.changes.txt` | Raw change list per snapshot |

### API Quick Reference

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/` | Dashboard UI |
| GET | `/api/health` | Health check |
| GET | `/api/disk` | Disk usage |
| GET | `/api/snapshots` | List snapshots |
| GET | `/api/snapshots/{name}/changes` | Snapshot change data |
| DELETE | `/api/snapshots/{name}` | Delete snapshot |
| POST | `/api/backup` | Start backup |
| POST | `/api/restore/{name}` | Start restore (body: `{"confirm":true}`) |
| GET | `/api/jobs/current` | Job status (poll every 1s) |
| POST | `/api/jobs/stop` | Stop running job |
| GET | `/api/logs?tail=N` | Read backup log |
| GET | `/api/cron` | Cron schedule status |

### Network

| Service | Port | URL |
|---------|------|-----|
| Backup Portal | 8580 | `http://192.168.68.107:8580` |
