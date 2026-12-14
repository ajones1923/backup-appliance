# Troubleshooting

Start with `./backup.sh --check` and the end of the log:
```bash
./backup.sh --check
tail -40 /mnt/external/dgx1-backup/backup.log
```

## Backups

| Symptom | Cause | Fix |
|---|---|---|
| Notification "Backup drive … is not mounted" | Drive unplugged, powered off, or not in `/etc/fstab` | Plug in and power the drive; `sudo mount /mnt/external/dgx1-backup`. Mount by UUID (see installation.md) |
| Exit **3**, "tier skipped" | The Gold drive (or another tier with `mount`) wasn't mounted | Mount it; the next run backs it up again, hard-linked against its last copy |
| Exit **23**, tier "incomplete" | Some folders can't be read by your user, often a container's database folder | The log lists them (`Permission denied`). Add them to `excludes` and dump the database instead (contrib/) |
| Exit **4**, "canary missing" | A folder in `canary_paths` was empty in the snapshot | Check the folder exists and isn't excluded; fix `canary_paths` if it moved |
| "Backup FAILED … no snapshot was kept" | rsync failed outright for a tier (I/O error, disk full, invalid option) | Read the rsync error just above in the log. Disk full: see "Space" below |
| "SKIPPED - Another backup or a restore is already running" | Two runs would overlap | Nothing to do. If no backup is really running: `fuser -v /mnt/external/dgx1-backup/.backup.lock` |
| The first backup is very slow | Millions of small files on a spinning disk; about 50–60 MB/s is normal | Let it finish. Later runs copy only changes |
| Hidden `.inprogress-…` folders on the drive | A run was interrupted | They're removed automatically by the next run. Now: `python3 retention.py clean /mnt/external/dgx1-backup config.json` |
| Moved a big folder between tiers, next backup huge | Hard links work only within a tier's own history | Expected once; plan for the space |

## Space

| Symptom | Fix |
|---|---|
| "Backup history shortened: Silver drive low on space" | The free-space guard deleted old snapshots. Add excludes for large regenerable data (model caches, datasets you can download again), shorten `keep_days`, or use a bigger drive |
| Deleting a snapshot freed little | Normal: unchanged files are shared with other snapshots. Only that night's unique data is freed |
| Drive fuller than expected | Portal → Insights → Space map; and `du -sh /mnt/external/dgx1-backup/latest/*/` |

## Portal

| Symptom | Fix |
|---|---|
| Page doesn't load | `systemctl --user status backup-portal`; `journalctl --user -u backup-portal -n 50` |
| Loads on the Spark, not from another computer | By default it listens on 127.0.0.1 only. Use an SSH tunnel, or see SECURITY.md |
| "Host '…' is not allowed" | You reached it by a name it doesn't know (a Tailscale or DNS name). Add it (the list is added to the defaults): `BACKUP_PORTAL_ALLOWED_HOSTS=name1,name2` |
| "Not signed in" | A token is set: open `/?token=<token>` once |
| "Missing X-Backup-Portal header" | A script is calling the API: add `-H 'X-Backup-Portal: 1'` |
| Stop seems to do nothing | The run stops in seconds; the partial copy is deleted in the background, which takes minutes for millions of files |
| Eject says "Drive is busy, NOT ejected" | Something has files open on the drive (a terminal `cd`-ed into it, a file manager window, a running job). Close it and retry; **don't unplug** |
| SMART data unavailable | The portal needs passwordless `smartctl`: the error message shows the one-line sudoers rule |
| Schedule says "Cron expression must be 5 fields…" | Only digits and `* / , -` are accepted, for example `0 2 * * *` |

## Restore

| Symptom | Fix |
|---|---|
| "This snapshot did not finish, so it cannot be restored as a whole" | Choose another night, or copy single files from it with Browse |
| Restore says "(no deletions: tier was incomplete)" | That night some files couldn't be read, so files missing from the backup aren't deleted from the live tier. Expected |
| Restored a database folder and it won't start | Live database folders are excluded; restore from the database's dump instead |
| Need to undo a restore | Restore from the `pre-restore-…` snapshot it created |

## Copper

| Symptom | Fix |
|---|---|
| `copper.log`: "rclone remote 'copper:' is not configured" | Run `rclone config create copper drive scope=drive.file` |
| "restic init failed" or "repository does not exist" | Drive unreachable, or the remote points at another account. `rclone lsd copper:` should list `copper-backup` |
| `userRateLimitExceeded` / 403 errors | Google's daily upload cap. It resumes next hour; lower `COPPER_BWLIMIT` if it repeats |
| Wrong password | Use the password from your password manager; `RESTIC_PASSWORD_FILE` must point at the right file |

## Recovery (`recover.sh`)

See the table at the end of [recover-on-a-new-dgx-spark.md](recover-on-a-new-dgx-spark.md).
