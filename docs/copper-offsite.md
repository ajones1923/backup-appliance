# Copper: Encrypted Offsite Copy

Silver protects you from a dead drive or a deleted file. It doesn't protect you from losing everything at the desk at once: fire, theft, flood, a power surge. **Copper** is a second copy of the same data in Google Drive, encrypted on your machine before it leaves, so Google stores only unreadable data.

| | |
|---|---|
| Tool | [restic](https://restic.net), through [rclone](https://rclone.org)'s Google Drive connection |
| What it copies | the live tiers (same list and excludes as the Silver backup) |
| When | hourly cron; it does real work at most once every 20 hours, and never while Silver is backing up |
| Speed | limited to 8 MiB/s, about 720 GB/day, under Google Drive's 750 GB/day per-account upload cap |
| First upload | days, not hours: about 1 day per 700 GB, or longer if your upload bandwidth is lower |
| After that | only changes (restic deduplicates), usually minutes |
| Keeps | 14 daily, 8 weekly, 12 monthly snapshots; cleanup (`prune`) on Sundays |

## Why restic, and Why Encryption

- **Millions of small files.** Google Drive creates only a few files per second. restic packs files into large chunks, so a 6-million-file backup becomes a few hundred thousand chunks.
- **The provider holds no key.** With plain Drive, Google holds the keys. With restic, a stolen Google login, a leaked token or a content scan reveals nothing.
- **The `drive.file` scope** limits rclone's token to the files rclone itself created. The token stored on the machine can't read the rest of your Drive.

## Set Up

1. **Install the tools** into `~/.local/bin`:
   - restic: https://github.com/restic/restic/releases (`linux_arm64` for a DGX Spark)
   - rclone: https://rclone.org/downloads/ (`linux-arm64`)
   - Check each download against its published SHA-256.
2. **Connect Google Drive.** This opens a browser to sign in:
   ```bash
   rclone config create copper drive scope=drive.file
   ```
   On a machine without a browser, add `config_is_local=false` and follow the `rclone authorize` instructions it prints.
3. **Create the password file**, then store the password **outside the machine** (password manager, plus paper in a safe place):
   ```bash
   mkdir -p ~/.config/restic && chmod 700 ~/.config/restic
   ( umask 077; python3 -c "import secrets; print(secrets.token_urlsafe(32))" > ~/.config/restic/copper.pass )
   cat ~/.config/restic/copper.pass        # copy it to your password manager now
   ```
   > **Without this password the offsite copy can't be restored.** Nobody can recover it for you.
4. **Schedule it** (`crontab -e`):
   ```cron
   15 * * * * /path/to/backup-appliance/copper.sh
   ```
5. **Start the first upload now** instead of waiting for the hour, and watch it:
   ```bash
   ./copper.sh --force &
   tail -f copper.log
   ```

## Day to Day

| Question | Answer |
|---|---|
| Is it working? | `tail copper.log`: look for a recent "Copper backup completed" |
| How far is the first upload? | `cat .copper_status.json` (`percent_done`, `seconds_remaining`) |
| What snapshots exist? | `RESTIC_REPOSITORY=rclone:copper:copper-backup RESTIC_PASSWORD_FILE=~/.config/restic/copper.pass restic snapshots` |
| How much space in Drive? | `rclone about copper:` |
| Is the data intact? | monthly: `restic check --read-data-subset=5%` with the same variables |
| Failed? | You get a notification (same channel as Silver). It retries every hour and resumes without re-uploading |

## Settings (Environment Variables of `copper.sh`)

| Variable | Default | |
|---|---|---|
| `RESTIC_REPOSITORY` | `rclone:copper:copper-backup` | where the repository lives |
| `RESTIC_PASSWORD_FILE` | `~/.config/restic/copper.pass` | the encryption password |
| `COPPER_BWLIMIT` | `8M` | upload limit per second |
| `COPPER_MIN_HOURS` | `20` | minimum hours between successful runs |

## Restore

See [disaster-recovery.md](disaster-recovery.md), "Restore from Copper".
