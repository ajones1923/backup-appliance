# Enablement Guide

A self-paced course for anyone who runs this appliance or might one day have to recover from it: the owner, a colleague covering for them, or a family member holding the backup drive.

**Time:** about 90 minutes: 30 minutes reading, 60 minutes of hands-on labs.
**You need:** access to the DGX Spark (or any machine running the appliance) and the portal at http://localhost:8580.

By the end you'll be able to:
1. Explain what's backed up, where, how often, and for how long.
2. Find and restore any file from any night.
3. Tell a healthy system from a failing one in under a minute.
4. Recover the whole machine onto a new DGX Spark, using only the backup drive.
5. Know when to use the offsite copy, and what you need to open it.

---

## Part 1: Concepts (15 Minutes)

### 1.1 Four Tiers, Named After Metals

| Tier | What | Role | Changes |
|---|---|---|---|
| **Platinum** | Internal NVMe in the Spark: home folder, projects | **Live data** (fastest) | constantly |
| **Gold** | External SSD (Micron X10): large project data | **Live data** | constantly |
| **Silver** | External 8 TB HDD | **Backup** of Platinum + Gold, one folder per night | nightly at 02:00 |
| **Copper** | Google Drive, encrypted | **Offsite backup** of Platinum + Gold | once a day |

Platinum and Gold are the data you work on. Silver and Copper exist only to get it back.

### 1.2 The 3-2-1 Rule

Professionals keep **3** copies of important data, on **2** kinds of storage, with **1** copy somewhere else. Here:

| Copy | Where | Protects against |
|---|---|---|
| 1. Live (Platinum/Gold) | the Spark | n/a |
| 2. Silver | on the desk | deleted files, broken projects, a dead Spark or SSD, ransomware (older nights) |
| 3. Copper | Google's data centers | **everything at the desk being lost at once** |

### 1.3 What a "Snapshot" Is

Every night the backup creates **one folder** on Silver, named after the time it started:

```
2026-12-15_02-00-01/        ← year-month-day_hour-minute-second
├── platinum/               ← the whole home folder, as it was at that moment
├── gold/                   ← the whole external SSD
└── _system/                ← how the machine was set up (jobs, drives, services)
```

**Each folder is a complete copy.** To get something back, open the folder for the right night and copy the file out. You never need to combine several nights.

### 1.4 Why 30 Complete Copies Fit on One Drive

Files that didn't change since the night before aren't copied again. The new folder gets a **hard link**: a second name for the same data already on the drive. So:
- night 1 costs the full size (about 2.4 TB here)
- each later night costs only what changed (often a few GB)
- every folder still looks and behaves like a full copy

> **Consequence to remember:** deleting one night's folder frees only what was unique to that night, not 2.4 TB.

### 1.5 What Is Not Backed Up, on Purpose

| Not backed up | Why | How it's protected instead |
|---|---|---|
| Live database folders (`data/pgdata`, `data/milvus`, …) | Copying a running database produces a copy that may not start | Each database exports itself nightly into a backed-up folder (`data/backups/`) |
| Caches (`.cache`) | Rebuilt automatically | n/a |
| Docker images and volumes | Live outside the home folder | Images are re-downloaded; important volumes are exported nightly |
| The operating system | Comes with the new Spark | `_system/` records what to set up again |

The list lives in `config.json` → `excludes`.

### 1.6 Retention: How Long Backups Are Kept

- **30 days** of nightly backups (setting: `keep_days`).
- **Pinned** backups are kept forever. Pin a backup before any big change.
- If the drive gets **over 90% full**, the oldest unpinned backups are removed first, and you're notified.
- The newest backup is never deleted automatically.

### 1.7 Safety Rules Built Into the Software

You don't have to remember these, but they explain what you'll see:
- **A backup only appears once it's complete.** While running, it's a hidden `.inprogress-…` folder. If it's interrupted, that folder is discarded. So every dated folder you see is trustworthy.
- **Restoring takes a safety copy first** (`pre-restore-…`), so a restore can be undone.
- **The recovery tool previews before it copies,** and asks before replacing anything.

---

## Part 2: Tour of the Portal (15 Minutes)

Open **http://localhost:8580**.

| Area | Look for | Healthy |
|---|---|---|
| **Drive Health** | used and free space, drive temperature and SMART status | under 90% used, SMART "PASSED" |
| **Backup Overview** | last backup time, next scheduled run, Platinum and Gold status | last backup under 26 h ago; both tiers ✔ |
| **Active Job** | appears only while something runs: phase, %, speed, time left | n/a |
| **Snapshots** | one row per night, newest first | a row for every night |
| **Backup Log** | the last lines of `backup.log` | ends with "Backup completed" |

Then open **http://localhost:8580/insights**: live disk activity, how full each drive is over time, what's using the space, and a calendar of backup results (green = good).

**The 60-second health check:**
1. Backup Overview says last backup **today** (or last night).
2. Snapshots has no gaps in the last week.
3. Insights calendar is green.
4. Drive Health is under 90%.

All four true: you're protected.

---

## Part 3: Hands-On Labs (60 Minutes)

Every lab is safe: nothing in it changes your live files unless the lab says so.

### Lab 1: Find a File From Last Week (10 min)
1. In **Snapshots**, click **Browse** on the backup from about 7 days ago.
2. Go to `platinum` → `projects` → any project → any file.
3. Click **⬇** to download that night's version.
4. Back in Snapshots, use **Search** (at least 2 letters of a file name) to find which nights contain that file.

✔ **You've learned:** every night is a complete, browsable copy.

### Lab 2: Restore a File Safely (10 min)
1. Create a test file: `echo "version 1" > ~/projects/restore-lab.txt`
2. Click **Backup Now** and wait for it to finish (minutes, because only changes are copied).
3. Change the file: `echo "version 2" > ~/projects/restore-lab.txt`
4. **Browse** the newest backup → `platinum/projects` → tick `restore-lab.txt` → **Restore Selected**.
5. Check: `cat ~/projects/restore-lab.txt` shows `version 1`.
6. The replaced "version 2" was kept: look in `/mnt/external/dgx1-backup/restore-overwritten/`.
7. Clean up: `rm ~/projects/restore-lab.txt`

✔ **You've learned:** selective restore puts files back in their original place, and keeps what it replaced.

### Lab 3: Read What Changed (5 min)
1. Click **Changes** on last night's backup: the colored blocks show which folders had added (green), modified (amber) or deleted (red) files.
2. Click **Diff**, choose two nights a week apart, and read the summary.

✔ **You've learned:** how to spot an unusual night, for example a script that deleted thousands of files.

### Lab 4: Pin and Note (5 min)
1. **Pin** last night's backup and add the **Note** "Enablement lab".
2. Unpin it again; it would otherwise be kept forever.

✔ **You've learned:** how to protect a known-good backup before a risky change.

### Lab 5: Prove the Backups Restore (10 min)
```bash
cd ~/backup-appliance        # the folder you installed it in
./dr-drill.sh
```
Read each line. It restores a random sample of files into a temporary folder and checks them byte for byte. It ends with **DR drill PASSED**.

✔ **You've learned:** how to prove, not assume, that backups work. Do this monthly.

### Lab 6: Rehearse Recovery Onto a New Spark (15 min)
This is the most important lab. The recovery tool has a **preview mode** that changes nothing, so you can rehearse on the real machine.
```bash
R=/mnt/external/dgx1-backup/recover.sh
bash $R check            # what a new machine would see
bash $R home             # preview: what would be copied where
bash $R system           # preview: the scheduled jobs, drives and services it would restore
```
Then read [recover-on-a-new-dgx-spark.md](recover-on-a-new-dgx-spark.md) from start to finish, matching each step to what you just saw.

✔ **You've learned:** the whole recovery path, with no risk.

### Lab 7: Open the Offsite Copy (5 min, if Copper is set up)
```bash
export RESTIC_REPOSITORY=rclone:copper:copper-backup
read -rs -p "Copper password: " RESTIC_PASSWORD; export RESTIC_PASSWORD; echo
restic snapshots
```
Use the password **from your password manager**, not from the file on the machine. That's the test.

✔ **You've learned:** the offsite copy opens with the password you actually have.

---

## Part 4: Knowledge Check

Answer without looking; answers are below.

1. A file was deleted on Tuesday afternoon. Which backup has it?
2. Why doesn't deleting one backup folder free 2.4 TB?
3. The Postgres data folder is missing from the backup. Is that a problem?
4. The Spark is dead. What must you choose, when setting up the new one, so everything goes back in the same place?
5. A house fire took the Spark and the Seagate. What do you need to recover?
6. You're about to try a risky upgrade. What do you do in the portal first?
7. The portal shows a folder named `pre-restore-2026-12-16_10-31-07`. What is it?
8. How do you know the backups are not just present but **restorable**?

<details><summary>Answers</summary>

1. The one from **Tuesday 02:00** (taken before the deletion), or any earlier night.
2. Unchanged files are hard links shared with other nights. Only data unique to that night is freed.
3. No. Live databases are excluded on purpose; the database's nightly export in `data/backups/` is the copy to restore from.
4. **The same user name** as on the old Spark.
5. The **Copper password** (from your password manager) and access to the **Google account**. See disaster-recovery.md, "Restore from Copper".
6. **Backup Now**, then **Pin** that backup with a note.
7. The automatic safety copy taken just before someone restored from a backup; restore from it to undo that restore.
8. `dr-drill.sh` passes: it restores sample files and compares checksums.

</details>

---

## Part 5: Cheat Sheet

| I want to… | Do this |
|---|---|
| Check health | Portal: last backup today, no gaps, Insights green, drive under 90% |
| Get an old file | Portal → Browse the night → ⬇ (or Restore Selected) |
| Find which night has a file | Portal → Search |
| See what changed | Portal → Changes / Diff |
| Protect a good state | Backup Now → Pin + Note |
| Back up right now | Portal → Backup Now |
| Pause backups | Portal → Schedule → off (turn it back on afterward) |
| Prove restorability | `./dr-drill.sh` |
| Recover onto a new Spark | [recover-on-a-new-dgx-spark.md](recover-on-a-new-dgx-spark.md); tool: `bash /mnt/external/dgx1-backup/recover.sh check` |
| Recover after losing the drive too | [disaster-recovery.md](disaster-recovery.md) → Restore from Copper |
| Something's wrong | [troubleshooting.md](troubleshooting.md) |

## Glossary

| Term | Meaning |
|---|---|
| **Tier** | One drive being backed up (Platinum, Gold) or holding backups (Silver, Copper) |
| **Snapshot** | One night's complete backup folder on Silver |
| **`latest`** | Shortcut to the newest complete snapshot |
| **Hard link** | A second name for the same data on a drive; why unchanged files cost no space |
| **Exclude** | A folder deliberately not backed up (live databases, caches) |
| **Pin** | Keep a snapshot forever |
| **Retention** | The rules for how long snapshots are kept |
| **Safety snapshot** (`pre-restore-…`) | Automatic copy taken before a restore, so it can be undone |
| **Copper / restic** | The encrypted offsite copy, and the tool that makes it |
| **DR drill** | A routine test that backups actually restore |
