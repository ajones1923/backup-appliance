# Architecture

How the appliance works inside: the tiers, what a snapshot is, how a backup run proceeds, and the safety rules each component follows. Read this before changing the code.

## Diagrams

![Physical architecture](diagrams/1%20-%20Backup%20Appliance%20-%20Physical%20Architecture.png)

![Logical architecture](diagrams/2%20-%20Backup%20Appliance%20-%20Logical%20Architecture.png)

![Physical and logical architecture](diagrams/3%20-%20Backup%20Appliance%20-%20Physical%20and%20Logical%20Architecture.png)

## Design Goals

1. **Every backup is a complete, browsable folder tree.** No proprietary format, no database, no catalog needed to read it. Any Linux machine (`ls`, `cp`, a file manager) can recover files.
2. **Cheap nightly versions.** Unchanged files are hard links into the previous backup, so a night with 20 GB of changes costs 20 GB, not 2.4 TB.
3. **Never make things worse.** A failed or interrupted run can't damage earlier backups, delete the newest good backup, or fill the system disk.
4. **Loud failures, quiet success.** Every failure sends a notification; success sends nothing.
5. **An offsite copy that the cloud provider can't read** (Copper: client-side encrypted).

## The Tiers

```
           ┌────────────────────────────── DGX Spark ───────────────────────────────┐
           │                                                                        │
           │  Platinum  /home/<user>            internal NVMe   hot, live data      │
           │  Gold      /mnt/external/micron-x10   USB SSD       warm, live data     │
           │                                                                        │
           └──────────────┬──────────────────────────────────────┬──────────────────┘
                          │ backup.sh (nightly, rsync --link-dest)│ copper.sh (daily, restic)
                          ▼                                       ▼
           Silver  /mnt/external/dgx1-backup               Copper  Google Drive
           ext4 HDD, one folder per night                  encrypted restic repository
```

Tiers are defined in `tiers.py` (`DEFAULT_SOURCES`) and can be overridden with a `sources` list in `config.json`. A tier with a `mount` value is skipped, not backed up as an empty folder, when that path isn't a mountpoint. This protects against a classic failure: an unplugged drive leaves an empty mount directory, the backup "succeeds", and tomorrow's run hard-links against nothing.

## Snapshot Layout on Silver

```
/mnt/external/dgx1-backup/
├── 2026-12-15_02-00-01/            one snapshot (name = start time, local)
│   ├── platinum/                   full tree of /home/<user>
│   ├── gold/                       full tree of /mnt/external/micron-x10
│   ├── _system/                    machine state that isn't a file in a tier
│   │   ├── README.txt              what this folder is
│   │   ├── crontab.txt             `crontab -l`
│   │   ├── fstab                   /etc/fstab (drive mounts by UUID)
│   │   ├── user-services-enabled.txt   enabled `systemctl --user` units
│   │   ├── docker-compose-projects.txt running compose projects + their folders
│   │   ├── docker-images.txt, docker-volumes.txt
│   │   ├── apt-manual-packages.txt manually installed packages
│   │   ├── cross-tier-links.txt    symlinks in one tier that point into another
│   │   └── machine.txt             OS, DGX release, kernel, GPU, disks
│   ├── .layout.json                tier name → source path and rsync status
│   ├── .changes.txt                rsync --itemize-changes for this run
│   ├── .changes.json               summary of the above, per top-level folder
│   └── .complete                   written just before the folder gets its date name
├── .inprogress-2026-12-16_02-00-01/  a run in progress (or the leftover of an interrupted one)
├── pre-restore-2026-12-16_10-31-07/  safety snapshot taken by the portal before a restore
├── restore-overwritten/<date>/     files a selective restore replaced
├── latest -> 2026-12-15_02-00-01   relative symlink to the newest complete snapshot
├── RECOVERY.md                     copy of docs/recover-on-a-new-dgx-spark.md
├── recover.sh                      copy of the recovery tool, runnable from the drive
├── README-FIRST.txt                what this drive is, in a few lines
├── backup.log                      one line per step of every run (rotated at 20 MB)
├── .backup.lock                    flock held by a running backup.sh
├── .snapshot_notes.json            notes added in the portal
└── .retention-events.json          snapshots deleted by retention, and why
```

**Snapshot names are the source of truth for time.** Hard links and rsync keep touching directory mtimes, so every component orders snapshots by **name**, never by mtime.

## A Backup Run (`backup.sh`)

```
cron 02:00 ─► backup.sh
  1. Silver mounted?          no → notify, exit 1 (never write to the empty mount dir on /)
  2. flock .backup.lock       held → log SKIPPED, exit 0 (a portal or cron run is active)
  3. retention.py space       remove leftover .inprogress-* folders, then delete the oldest
                              unpinned snapshots until ≥ min_free_pct free
  4. for each tier, into <dst>/.inprogress-<date>/<tier>/:
       mounted?               no → mark "skipped", exit code 3 at the end
       rsync -a -x --link-dest=<newest earlier snapshot that has this tier>
              --exclude … (config.json "excludes", anchored to the tier root)
              <tier>/ → <snapshot>/<tier>/
       rsync exit 0 or 24 (files vanished mid-copy) = ok; 23 (unreadable files) = "incomplete"
       (kept, but restores won't --delete from it); anything else = "failed" (run not kept)
  5. write .layout.json (with tonight's excludes), _system/, check canary_paths, .changes.json
  6. if no tier failed: write .complete, rename to <dst>/<date>/, repoint `latest` (relative)
  7. retention.py age         apply keep_days or the daily/weekly/monthly policy
  8. copy RECOVERY.md, recover.sh and README-FIRST.txt to the drive root
  9. exit 0, or notify with the exit code
```

**Interruption.** Nothing gets a date name until it's finished, so an interrupted run (Stop, `SIGTERM`, power cut, `SIGKILL`) leaves only its hidden `.inprogress-<date>/` folder. Such folders are never listed, never become `latest`, and never serve as a `--link-dest` base (`20*` doesn't match them). The next run, or the portal right after **Stop**, deletes them. The trap only logs and exits, so stopping is immediate even with millions of files.

**Excludes.** Patterns starting with `/` are anchored to each tier's root (`/projects/x/data/pgdata` matches `<tier>/projects/x/data/pgdata` in whichever tier has it). Live database directories are excluded on purpose: a file-level copy of a running Postgres, Milvus or etcd is not crash-consistent. Each such service must write its own dump into a backed-up folder before 02:00 (see `contrib/` for examples).

## Retention (`retention.py`)

Two passes, both called by `backup.sh`:

| Pass | When | Rule |
|---|---|---|
| `space` | before the copy | Delete the **oldest** unpinned snapshots until free space ≥ `retention.min_free_pct` (default 10%) |
| `age` | after the copy | `simple`: delete snapshots older than `keep_days` (default 30). `tiered`: keep N daily, N weekly, N monthly |

Never deleted by either pass: pinned snapshots (`config.json` `pinned_snapshots`), the target of `latest`, and the snapshot just written. Every deletion is appended to `.retention-events.json`, which the portal shows.

## The Portal (`app.py`, `index.html`, `insights.py`, `insights.html`)

A single FastAPI process (`backup-portal.service`, systemd user unit) serving a no-build vanilla-JS UI on port 8580.

| Area | Endpoints | Notes |
|---|---|---|
| Dashboard | `GET /api/dashboard`, `/api/disk`, `/api/tiers` | Drive health, tier status, last run |
| Snapshots | `GET /api/snapshots`, `DELETE /api/snapshots/{name}`, `PUT …/note`, `PUT …/pin` | Names validated against `SNAPSHOT_PATTERN` |
| Browse and search | `GET /api/snapshots/{name}/browse`, `GET /api/search`, `GET /api/snapshots/diff` | Paths confined to the snapshot |
| Backup and restore | `POST /api/backup`, `POST /api/restore/{name}`, `POST /api/restore/{name}/selective` | Restore takes a `pre-restore-*` safety snapshot first |
| Jobs | `GET /api/jobs/current`, `POST /api/jobs/stop` | Detects cron-started runs ("external jobs") too |
| Schedule | `GET/PUT/DELETE /api/schedule` | Owns one crontab line tagged `# backup-portal-scheduler` |
| Insights | `GET /api/insights/live`, `/overview`, `POST /scan` | Background samplers; never shells out inside a request |

**Job model.** At most one portal job at a time. `backup.sh` and every portal restore hold `.backup.lock` (restores run under `flock`); delete and eject take it too, so retention can never run underneath a restore. The portal detects cron-started runs and shows their progress, parsed from the throttled rsync `--info=progress2` lines in `backup.log`. **Stop** sends `SIGTERM` to the job's process group (for a cron run: to `backup.sh` and its rsync), then removes the hidden partial folder in the background.

**Restore rules.** Restores never cross filesystems (`-x`), keep hard links (`-H`), use the excludes recorded in the snapshot's `.layout.json`, use `--delete` only for tiers whose status was `ok`, and exclude the portal's own `config.json` and state. Whole-tier restores refuse snapshots without `.complete`, and first build a `pre-restore-*` safety snapshot (hidden until complete). Selective restores use `--files-from` (literal names) and keep replaced files in `restore-overwritten/`.

**Security model.** The portal has **no authentication** and can delete snapshots and overwrite live data. Bind it to `127.0.0.1` (the default) or a trusted interface, and reach it through an SSH tunnel or Tailscale. See [SECURITY.md](../SECURITY.md).

## Copper (`copper.sh`)

`restic` over `rclone` to a Google Drive folder. Runs hourly from cron, but does real work only when all of these hold: the Silver lock is free, no Copper run is active, at least 20 h have passed since the last success, and the rclone remote exists. It reads the **live** tiers, not Silver, so that stable paths let restic reuse the previous snapshot as parent (Silver's paths change every night, which would force a full re-read). Uploads are limited to 8 MiB/s, about 720 GB/day, to stay under Google Drive's 750 GB/day cap. Full detail: [copper-offsite.md](copper-offsite.md).

## Recovery (`recover.sh`)

Designed to run **from the backup drive itself** on a new machine, so recovery doesn't depend on GitHub or on anything being installed. Read-only toward the backup; never deletes on the target; asks before replacing files that differ. Reads `.layout.json` to know where each tier belongs, and `_system/` to rebuild crontab, services and mounts.

## Files

| File | Role |
|---|---|
| `backup.sh` | Nightly snapshot of every tier onto Silver |
| `tiers.py` | Tier list, `.layout.json`, change summaries |
| `retention.py` | Free-space and age-based snapshot deletion |
| `copper.sh` | Encrypted offsite copy to Google Drive |
| `recover.sh` | Guided restore onto a new machine |
| `dr-drill.sh` | Non-destructive restore test |
| `notify.py` | Email and webhook notifications (shared by the scripts and the portal) |
| `app.py` | Portal: job runner and API endpoints |
| `portal/models.py`, `portal/schedule.py`, `portal/security.py` | Request and job models; schedule and the one crontab line the portal owns; host, token and cross-site checks |
| `index.html`, `static/portal.{css,js}` | Backup Manager page (no build step) |
| `insights.py`, `insights.html`, `static/insights.{css,js}` | Storage Insights page |
| `install.sh`, `uninstall.sh`, `deploy/` | Guided installation, removal, systemd unit template |
| `contrib/` | Site-specific pre-backup hooks (database dumps), as examples |
| `bench/` | Storage benchmark (fio) and report builders |
