# Changelog

## 1.3.0 (2026-12-15)

- Machine-specific details are no longer in the repository. Defaults are generic (`/mnt/backup`, `/mnt/ssd`, "External SSD"); the docs use generic drive names. Existing installs that relied on the old defaults should set `backup_dst` and `sources` in `config.json` before upgrading.
- The Physical and Logical page reads this machine's hardware, links and measured speeds from an optional local `site/architecture.json`, and the schedule and retention from `config.json`, through a new `/api/architecture` endpoint.
- `bench/` (storage benchmarks) is no longer tracked.
- Insights: the Live I/O chart adds **1 day**, **1 week** and **1 month** views. Every 5 minutes of I/O is averaged, with its busiest 2-second sample, into `.insights_io.jsonl` (at most 30 days, trimmed daily) and served by `/api/insights/io-history` as 5-minute (day), 30-minute (week) or 2-hour (month) buckets.

## 1.2.0 (2026-12-14)

- Portal: a **Physical and Logical** page (`/architecture`) with the three architecture diagrams, a card per tier (hardware, link, live capacity, measured speed), log-scale performance charts, and the logical layers as searchable text. Linked from the Backup Manager and Insights headers.
- Fix: selective restore compares file contents (`rsync --checksum`), so a file changed in the same second as the backup, at the same size, is no longer skipped.
- The page shows architecture diagrams from a local `docs/diagrams/` folder when one is present; the diagrams themselves are not part of the repository.

## 1.1.1 (2026-12-14)

- Dependencies: FastAPI 0.135.1 → 0.162.5 and Starlette 0.52.1 → 1.7.0, upgraded together (supersedes Dependabot #4 and #6). Pydantic and uvicorn unchanged.
- Tests use `httpx2` for Starlette's test client (Starlette 1.x deprecates `httpx` there).
- Fix: the Storage Insights page threw an error on a fresh install, before the first hourly capacity sample existed.
- CI uses `actions/checkout` and `actions/setup-python` v7.

## 1.1.0 (2026-12-14)

### Easier to deploy
- `install.sh` asks which drive holds the backups and what to protect, writes and validates `config.json`, checks the drive, and starts the portal. Unattended with `--backup-dst`, `--source name=path`, `--yes`; `--no-service` for machines without a systemd user session.
- `uninstall.sh` removes the service and the appliance's cron lines; backups and settings are left alone.
- `config.json` is validated before every backup and by `backup.sh --check` / `tiers.py validate`: unknown keys (typos), a tier that contains or sits inside the backup folder, invalid names, retention values and bandwidth limits.
- `/api/health` reports the version.

### Code
- The portal's self-contained parts moved into a `portal/` package (models, schedule/crontab, request security); `app.py` keeps the job runner and endpoints.
- The pages' CSS and JavaScript moved into `static/`; the portal no longer loads fonts from Google (no outside requests).
- Removed unused endpoints (`/api/config/drives`, `/api/drives`, `/api/cron`).
- Snapshot names, dates and sizes no longer wrap in the table.
- Tests for `copper.sh` (local restic repository) and config validation: 42 tests.

### Project
- Issue forms, pull request template, Dependabot, `.editorconfig`, optional pre-commit hooks, README badges and screenshots.

## 1.0.0 (2026-12-14)

First release prepared for public use.

### Safety
- **Snapshots are atomic.** A run writes to a hidden `.inprogress-<date>/` folder and is renamed to `<date>/` only after every tier finished and `.complete` is written. A dated folder is therefore always a finished snapshot; partial copies are never listed, never become `latest`, and are never used as a hard-link base. Leftovers are removed by the next run, or right after **Stop** in the portal.
- A tier that fails outright (not just unreadable files) means the snapshot is **not kept**.
- Snapshots that merely lack metadata are no longer mistaken for pre-tier ("legacy") snapshots, which could have caused a restore with `--delete` into the wrong folder.
- Restore: `-x` (never crosses into other mounted filesystems), `-H`, uses the **excludes recorded with the snapshot**, uses `--delete` only for tiers that finished cleanly, never rolls back the portal's own settings, and takes the backup drive's lock so a scheduled backup can't run retention underneath it.
- The pre-restore safety snapshot is built hidden and only appears once complete.
- Selective restore matches names literally (`--files-from`), so `[`, `*` and `?` in file names no longer select other files; replaced files are kept in `restore-overwritten/`.
- **Stop** no longer kills the cleanup halfway; stopping a cron-started backup stops the script, not just rsync.
- Eject never falls back to a lazy unmount that reported "safe to unplug" while writes were pending.
- Deleting a snapshot copes with read-only folders and repoints `latest` to the newest *finished* snapshot.
- Retention refuses `keep_days` of 0 or an unknown mode (either could have deleted all history).

### Security
- Portal listens on `127.0.0.1` by default; optional token login; host allowlist against DNS rebinding; every state-changing request needs a custom header (cross-site request protection).
- Schedule input is validated field by field, so a crontab line can no longer be injected.
- A stored SMTP password is never reused for a different mail server.
- Off-site host and path validated, and passed after `--`.
- File names from backups are escaped everywhere they are shown.

### Recovery and browsability
- `recover.sh`: guided, previewing, non-destructive restore onto a new machine, saved on the backup drive with every run.
- Each snapshot records `_system/`: crontab, fstab, enabled user services, Docker compose projects, images and volumes, manually installed packages, machine details, and symlinks that cross tiers.
- `latest` is a relative symlink, so it works wherever the drive is mounted.
- Every run writes `README-FIRST.txt` and `RECOVERY.md` to the top of the drive.
- Portal browser: pages through very large folders, shows symlinks and follows links into another tier's copy, downloads files and whole folders (as .tar).

### Operations
- `backup.log` no longer receives every copied file name (it reached 1.1 GB per full run); itemized changes go only to each snapshot's `.changes.txt`, and progress is throttled.
- `backup.sh --check` shows what a run would do.
- `canary_paths`: folders that must never be empty in a good snapshot.
- Generic `dr-drill.sh` (restores a random sample and compares checksums) with a `site/dr-drill.d/` hook folder.
- Webhook payload includes `text` (Slack) and `content` (Discord).
- Verify streams checksums (no whole-file reads) and skips files changed since the backup instead of failing them.
- Log viewer reads only the end of the log.

### Project
- `install.sh`, systemd unit template, `config.example.json`, pinned requirements, `Makefile`.
- Test suite (37 tests: scripts end to end, retention, portal API, recovery) and CI (ruff, shellcheck, pytest on Python 3.10 and 3.12).
- Documentation set in `docs/`, including the enablement guide and the new-machine recovery guide.
- Paths, hostnames and devices moved to configuration; site-specific hooks moved out of the repository (`site/`, with generic examples in `contrib/`).

## 0.x (2026-03 to 2026-12)

Single-tier rsync snapshots of `~/projects`, the portal, change maps, retention, notifications; December 2026: Platinum/Gold tiers, Storage Insights, storage benchmarks.
