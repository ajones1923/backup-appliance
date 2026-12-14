# contrib: Pre-Backup Hooks for Live Databases

The nightly backup copies files. A database that is **running** while its files are copied can end up inconsistent in the backup and refuse to start after a restore. The appliance therefore excludes live database folders (see `excludes` in [config.json](../docs/configuration.md)). Each database must **dump itself** into a folder that *is* backed up, shortly **before** the backup runs.

These scripts are working, generic examples. Copy one into `site/` (ignored by git, for your machine's own scripts), set the variables at the top, and schedule it about 30 minutes before the backup:

```cron
30 1 * * *  /path/to/backup-appliance/site/dump-postgres.sh >> /path/to/backup-appliance/site/dump.log 2>&1
```

| Script | For | Produces |
|---|---|---|
| `dump-postgres.sh` | PostgreSQL in a Docker container | `<name>_<date>.dump` (`pg_dump -Fc`), keeps the newest N |
| `dump-docker-volume.sh` | Any Docker **named volume** (these live in `/var/lib/docker`, outside every tier) | `<volume>.tar.gz`, written atomically |

After adding a dump, also:
1. add the database's live data folder to `excludes`
2. add a check to `site/dr-drill.d/` that the dump restores (see `dr-drill.sh`)
