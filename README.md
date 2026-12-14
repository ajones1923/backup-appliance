# Backup Appliance

**Nightly, browsable, versioned backups of a workstation's drives onto one external disk, with an encrypted offsite copy, a web portal, and a guided restore onto new hardware.** Built for the NVIDIA DGX Spark; runs on any Ubuntu machine.

```
   Platinum (internal NVMe, ~)        Gold (external SSD)
              \                         /
               ▼  nightly: rsync --link-dest, one folder per night
        Silver (external HDD): 2026-12-15_02-00-01/  2026-12-16_02-00-01/  …  latest →
               │
               ▼  daily: restic, encrypted on the machine before upload
        Copper (Google Drive): offsite, unreadable to the provider
```

## Why

- **Every backup is a plain folder tree.** No archive format, no catalog, no special software to read it. Plug the drive into any Linux machine and copy files out.
- **30 nights of history for little more than the space of one copy.** Unchanged files are hard links into the previous night.
- **Built not to make things worse.** An interrupted or failed run can't become a "backup" (runs write to a hidden folder and are renamed only when complete). Restores take a safety snapshot first, never cross into other filesystems, and never delete what the backup couldn't read.
- **Recovery is written for the worst day.** A step-by-step guide in plain language, and a `recover.sh` saved on the backup drive itself, so a new machine needs nothing from the internet to get started.

## What You Get

| | |
|---|---|
| `backup.sh` | One snapshot of every configured drive ("tier"), hard-linked against the last one; skips unplugged drives instead of backing up an empty folder; records what a new machine needs (crontab, mounts, services, Docker projects) |
| **Portal** (`app.py`) | Web UI on port 8580: live progress, snapshot browser with downloads, search across all backups, diff between nights, per-night change maps, restore (whole tier or selected files), pin, notes, schedule, notifications |
| **Storage Insights** (`/insights`) | Live I/O per drive, capacity history and fill projections, space map, backup calendar, retention timeline |
| `retention.py` | Age policy (simple or daily/weekly/monthly), plus a free-space guard that never deletes the newest, `latest` or pinned backups |
| `copper.sh` | Encrypted offsite copy to Google Drive with restic + rclone, under the provider's daily upload cap |
| `recover.sh` | Guided restore onto a new machine: checks, previews, then copies. Asks before replacing anything |
| `dr-drill.sh` | Monthly proof that backups restore: samples files, restores them to a scratch folder, compares checksums |

## Quick Start

```bash
git clone https://github.com/ajones1923/backup-appliance.git ~/projects/backup-appliance
cd ~/projects/backup-appliance
./install.sh                 # venv, config.json, portal service on 127.0.0.1:8580
$EDITOR config.json          # what to back up and what to skip
./backup.sh --check          # what tonight's backup would do; copies nothing
```
Open **http://localhost:8580**, click **Backup Now**, then set a schedule. Full walkthrough: [docs/installation.md](docs/installation.md).

## Documentation

| If you want to… | Read |
|---|---|
| Understand the appliance in 30 minutes | [Enablement guide](docs/enablement.md) |
| Install it | [Installation](docs/installation.md) |
| Configure tiers, excludes, retention, notifications | [Configuration](docs/configuration.md) |
| Use it day to day | [Operations](docs/operations.md) |
| **Recover onto a new DGX Spark** | [**Recovering onto a new DGX Spark**](docs/recover-on-a-new-dgx-spark.md) |
| Handle any failure, from one file to a house fire | [Disaster recovery plan](docs/disaster-recovery.md) |
| Set up the encrypted offsite copy | [Copper offsite](docs/copper-offsite.md) |
| Fix a problem | [Troubleshooting](docs/troubleshooting.md) · [FAQ](docs/faq.md) |
| Change the code | [Architecture](docs/architecture.md) · [Contributing](CONTRIBUTING.md) |
| Expose the portal on a network | [Security](SECURITY.md) |

## Requirements

Ubuntu 22.04 or 24.04 (DGX OS works), Python ≥ 3.10, rsync, cron, and an ext4 backup drive at least 1.5× the size of what you protect. Optional: smartmontools (drive health), restic + rclone (offsite), fio (benchmarks in `bench/`).

## Status

Version 1.0. Used nightly on a DGX Spark protecting ~2.4 TB across two drives. See [CHANGELOG.md](CHANGELOG.md).

## License

[Apache License 2.0](LICENSE)
