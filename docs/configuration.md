# Configuration Reference

Everything lives in **`config.json`** next to `app.py`. Start from `config.example.json`. The portal edits most keys for you; this page documents them all. `config.json` is in `.gitignore`, because it holds site-specific paths and possibly an SMTP password.

Check a config at any time with `./backup.sh --check` (or `python3 tiers.py validate config.json`). Unknown keys are reported as warnings, because a typo in a key name silently means "use the default". Errors (a tier that would back up the backup folder, invalid names, retention below one day, an invalid bandwidth limit) stop backups until fixed.

Environment overrides (mainly for tests): `BACKUP_CONFIG` (path to config.json), `BACKUP_DST` (backup drive mount), `BACKUP_SKIP_MOUNT_CHECK=1` (allow a non-mountpoint destination, tests only).

## Full Example

```json
{
  "backup_dst": "/mnt/backup",
  "sources": [
    {"name": "platinum", "label": "Platinum", "path": "~", "device": "Internal NVMe"},
    {"name": "gold", "label": "Gold", "path": "/mnt/ssd",
     "mount": "/mnt/ssd", "device": "External SSD"}
  ],
  "excludes": [
    "/.cache/",
    "/.local/share/Trash/",
    "/projects/myapp/data/pgdata",
    "/lost+found"
  ],
  "retention": {"mode": "simple", "keep_days": 30, "min_free_pct": 10},
  "pinned_snapshots": [],
  "schedule": {"preset": "daily", "time": "02:00", "enabled": true},
  "bwlimit": null,
  "auto_verify": true,
  "notifications": {
    "email": {"enabled": false, "smtp_host": "", "smtp_port": 587, "use_tls": true,
              "smtp_user": "", "smtp_pass": "", "from_addr": "", "to_addr": ""},
    "webhook": {"enabled": false, "url": ""}
  }
}
```

## Keys

### `backup_dst`
Mount point of the backup drive (Silver). Default `/mnt/backup`. **Must be a mountpoint**: if the drive is unplugged, the backup refuses to run instead of filling the internal disk.

### `sources`: What to Back Up
A list of tiers. Each snapshot gets one folder per tier, named after `name`.

| Field | Required | Meaning |
|---|---|---|
| `name` | yes | Folder name inside each snapshot. Lowercase letters, digits, `-`, `_`. **Don't rename a tier after backups exist**: the next run can't hard-link against the old name and makes a full copy |
| `path` | yes | Folder to back up. `~` expands to the user's home |
| `mount` | no | If set, the tier is **skipped** (and the run reports exit code 3) when this path isn't a mounted drive |
| `label`, `device` | no | Display names in the portal |

Default (when `sources` is absent): your home folder as `platinum`, plus `/mnt/ssd` as `gold`.

Each tier is copied with `rsync -x`: **other drives mounted inside a tier aren't followed**. A symlink from one tier into another is stored as a link and listed in `_system/cross-tier-links.txt`.

### `excludes`: What to Skip
rsync exclude patterns. A pattern **starting with `/` is anchored to the root of each tier**: `/projects/app/data/pgdata` skips `<tier>/projects/app/data/pgdata` in every tier that has it. Patterns without a leading `/` match anywhere (`*.tmp`, `node_modules/`).

**Databases.** Never let a running database's data directory be copied file by file: the copy can be inconsistent and fail to start after a restore. For each one:
1. add its data directory to `excludes`
2. schedule a dump (`pg_dump`, Milvus backup, `redis-cli --rdb`, `docker run --rm -v vol:/v … tar`) into a folder that **is** backed up, **before** the nightly backup starts

`contrib/` has working examples for Postgres, Milvus and Docker named volumes.

**Unreadable folders.** Folders owned by another user (often a container's database directory) can't be read by the backup and end the run with rsync code 23, reported as a failure. Exclude them, and dump them as above.

### `retention`
| Field | Default | Meaning |
|---|---|---|
| `mode` | `simple` | `simple` or `tiered` |
| `keep_days` | 30 | `simple`: delete snapshots older than this |
| `tiered.all_days` | 7 | `tiered`: keep every snapshot this recent |
| `tiered.weekly_days` | 30 | `tiered`: then keep one per week up to this age |
| `tiered.monthly_days` | 365 | `tiered`: then keep one per month up to this age |
| `min_free_pct` | 10 | Before each run, delete the oldest snapshots until at least this % of the drive is free |

Snapshot age comes from its **name**, not file dates.

### `pinned_snapshots`
Snapshot names that retention never deletes. Use the **Pin** button in the portal.

### `schedule`
Written by the portal's **Schedule** card, which also writes one crontab line tagged `# backup-portal-scheduler`. Presets: `every_2h`, `every_4h`, `every_6h`, `every_12h`, `daily`, `weekly`, `custom` (`cron_expression`). `enabled: false` comments the crontab line out, keeping the schedule.

### `bwlimit`
rsync `--bwlimit` value (for example `"100M"`) to keep the backup from saturating a drive you're working on. `null` = unlimited.

### `auto_verify`
After a portal-started backup, compare a sample of files against the source.

### `notifications`
Failures only. `email` uses SMTP with STARTTLS (`use_tls`). The password is stored in **plain text** in `config.json`, which should be mode `600`; prefer an app-specific password. `webhook` POSTs JSON `{"subject", "body", "timestamp", "text", "content"}` to `url`. `text` is what Slack incoming webhooks display, `content` is what Discord's display, and the rest is for your own receivers.

## This Machine's Details (`site/architecture.json`)

Optional, and kept out of git (`site/` is ignored). The **Physical and Logical** page (`/architecture`) shows generic tier descriptions unless this file adds your own hardware, links and measured speeds. Speeds are bytes per second, IOPS and seconds; tiers without `perf` are left out of the charts.

```json
{
  "benchmark": "fio on this machine, mean of 5 rounds",
  "tiers": {
    "platinum": {"hw": "Internal 2 TB NVMe", "link": "PCIe",
                 "perf": {"read": 7.0e9, "write": 5.0e9, "iops": 1.0e6, "lat": 80e-6}},
    "silver":   {"hw": "External 8 TB HDD", "link": "USB, 5 Gbps"},
    "copper":   {"status": "Connected"}
  },
  "measured": [["silver", "About 100 MB/s", "First full copy to the backup drive."]]
}
```

Diagrams for the page go in `docs/diagrams/` (also ignored) as `1 - … Physical Architecture.png`, `2 - … Logical Architecture.png` and `3 - … Physical and Logical Architecture.png`; see `DIAGRAMS` in `app.py` for the exact names.

## Copper Settings
Copper (offsite) is configured by environment variables of `copper.sh`. See [copper-offsite.md](copper-offsite.md).
