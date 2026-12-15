# Backup Appliance

[![CI](https://github.com/ajones1923/backup-appliance/actions/workflows/ci.yml/badge.svg)](https://github.com/ajones1923/backup-appliance/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)
![Platform: Ubuntu / DGX OS](https://img.shields.io/badge/platform-Ubuntu%20%7C%20DGX%20OS-76b900.svg)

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

<p align="center">
  <img src="docs/images/portal-snapshots.png" alt="Snapshot list with a per-night change heatmap" width="49%">
  <img src="docs/images/portal-browse.png" alt="Browsing a snapshot; a link into another drive opens that drive's copy in the same backup" width="49%">
</p>

## Architecture

### Physical

One NVIDIA DGX Spark, three storage tiers and one encrypted offsite copy: the hardware, how each drive connects, and what each one measured.

<img src="docs/diagrams/1%20-%20Backup%20Appliance%20-%20Physical%20Architecture.png" alt="Physical architecture: the DGX Spark with Platinum internal NVMe, Gold USB-C SSD at 20 Gbps, Silver 8 TB HDD at 5 Gbps, Copper on Google Drive over the internet, each with measured sequential read and write, random 4K IOPS and read latency" width="100%">

### Logical

Seven layers, four tiers, one rule: never make things worse. The software from the web portal down to the runtime, with Observe and Recover alongside.

<img src="docs/diagrams/2%20-%20Backup%20Appliance%20-%20Logical%20Architecture.png" alt="Logical architecture: Access, Schedule, Engine, Safety Guarantees, On the Backup Drive, Storage Tiers and Runtime layers, with Observe and Recover columns" width="100%">

### Physical and Logical

From live data to a nightly snapshot and an encrypted offsite copy: the data flow on top, the hardware and real transfer rates below.

<img src="docs/diagrams/3%20-%20Backup%20Appliance%20-%20Physical%20and%20Logical%20Architecture.png" alt="Physical and logical architecture: live data on Platinum and Gold, nightly snapshots to Silver, an encrypted offsite copy to Copper, and measured performance per tier" width="100%">

Speeds are fio on one DGX Spark, December 13, 2026, mean of 5 rounds. Copper is designed, not yet connected. The diagrams are rendered from HTML/SVG in [`docs/diagrams/src`](docs/diagrams/src); the portal shows them at `/architecture`. More detail: [docs/architecture.md](docs/architecture.md).

## What You Get

| | |
|---|---|
| `backup.sh` | One snapshot of every configured drive ("tier"), hard-linked against the last one; skips unplugged drives instead of backing up an empty folder; records what a new machine needs (crontab, mounts, services, Docker projects) |
| **Portal** (`app.py`) | Web UI on port 8580: live progress, snapshot browser with downloads, search across all backups, diff between nights, per-night change maps, restore (whole tier or selected files), pin, notes, schedule, notifications |
| **Storage Insights** (`/insights`) | Live I/O per drive, capacity history and fill projections, space map, backup calendar, retention timeline |
| **Physical and Logical** (`/architecture`) | The architecture diagrams, each tier's hardware with live capacity and measured speed, and the software layers |
| `retention.py` | Age policy (simple or daily/weekly/monthly), plus a free-space guard that never deletes the newest, `latest` or pinned backups |
| `copper.sh` | Encrypted offsite copy to Google Drive with restic + rclone, under the provider's daily upload cap |
| `recover.sh` | Guided restore onto a new machine: checks, previews, then copies. Asks before replacing anything |
| `dr-drill.sh` | Monthly proof that backups restore: samples files, restores them to a scratch folder, compares checksums |
| `install.sh` / `uninstall.sh` | Guided setup (or unattended with flags), and a clean removal that leaves backups alone |

## Quick Start

You need an ext4 drive mounted for backups (see [Installation](docs/installation.md), "Prepare the backup drive").

```bash
git clone https://github.com/ajones1923/backup-appliance.git ~/backup-appliance
cd ~/backup-appliance
./install.sh            # asks which drive holds backups and what to protect, then starts the portal
```

Open **http://localhost:8580**, click **Backup Now**, then set a schedule. That's it.

Unattended (for provisioning scripts):
```bash
./install.sh --backup-dst /mnt/backup --source platinum=~ --source gold=/mnt/ssd --yes
```

`./backup.sh --check` shows what a backup would do and validates `config.json` at any time; `./uninstall.sh` removes the service and cron lines but never touches your backups.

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

## Project Layout

```
backup.sh  copper.sh  recover.sh  dr-drill.sh    the scripts cron and you run
tiers.py  retention.py  notify.py                shared by the scripts and the portal
app.py  insights.py  portal/  static/  *.html    the web portal (FastAPI + vanilla JS, no build step)
install.sh  uninstall.sh  deploy/                installation
contrib/                                         database-dump hooks to copy into site/
docs/                                            guides (start with docs/enablement.md)
tests/                                           pytest suite; only ever touches temp folders
```

## Status

Version 1.1. Used nightly on a DGX Spark protecting about 2.4 TB across two drives. See [CHANGELOG.md](CHANGELOG.md).

## License

[Apache License 2.0](LICENSE)
