# Recovering Onto a New DGX Spark

**Use this guide when:** your DGX Spark died, was replaced, or was wiped, and you have the backup drive (the **Seagate 8 TB, "Silver"**).

**What you'll end up with:** the new Spark set up like the old one: your files, projects, settings, scheduled jobs and background services, as of the night of the backup you choose.

**Time needed:** about 1 hour of hands-on work, plus copying time. Copying runs at roughly 150 MB per second, so 1 TB takes about 2 hours.

**Will this damage the backup?** No. You'll connect the backup drive **read-only**, so nothing on it can change.

> **The one thing to know first:** when you set up the new Spark, **create the same user name as on the old one**. The backup remembers where every file lived: if your projects were in `/home/alex/projects`, create the user `alex`. With the same user name, everything goes back to exactly the same place, and your apps, scripts and shortcuts keep working.

---

## The Big Picture

The backup drive holds one folder per night. Each one is a **complete copy** of the Spark from that night:

```
Seagate 8 TB HDD
├── latest                   → shortcut to the newest backup
├── 2026-12-15_02-00-01      ← one complete backup (year-month-day_hour-minute-second)
│   ├── platinum             ← the Spark's internal drive: your home folder
│   ├── gold                 ← the Micron X10 external SSD
│   └── _system              ← notes for rebuilding: scheduled jobs, drive mounts, services
├── 2026-12-16_02-00-01
└── backup.log               ← history of every backup
```

Recovery happens in this order:

| Step | What happens | Time |
|---|---|---|
| 1 | Set up the new Spark with the same user name | 20 min |
| 2 | Connect the backup drive and look around | 5 min |
| 3 | Make the backup drive read-only | 2 min |
| 4 | Check that everything is ready | 2 min |
| 5 | Copy your home folder back (Platinum) | copying time |
| 6 | Reconnect or rebuild the Micron X10 (Gold) | 5 min, or copying time |
| 7 | Turn your scheduled jobs and services back on | 10 min |
| 8 | Start your AI factories again | 10–30 min |
| 9 | Turn the backups back on | 5 min |

**Only need a few files, not a whole recovery?** Do Step 2, then drag what you need out of the backup in the Files app. That's all.

---

## Step 1: Set Up the New Spark

1. Unbox the Spark, connect it, and switch it on.
2. Follow NVIDIA's first-boot setup (language, network, time zone, account).
3. **When asked for your account, use the same user name as on the old Spark.** The password can be different.
4. Finish the setup and install any updates it offers. Restart if it asks.

> **Why it matters:** the first user created on a Spark gets user number 1000. The backup stores file owners by that number, so the first user on the new Spark automatically owns all the restored files. A different name still works, but your projects would end up under a different folder, and anything that refers to the old folder (scripts, settings, scheduled jobs) would break.

## Step 2: Connect the Backup Drive and Look Around

1. Plug the Seagate's **power adapter** into the wall. This drive needs wall power.
2. Connect its USB cable to the Spark.
3. Open the **Files** app. **"Seagate 8 TB HDD"** appears in the left sidebar; click it.
4. Open the newest dated folder (or **latest**), then **platinum**, then **projects**. Your projects are there, as they were on the night of that backup.

You can open, read and copy files right here. The rest of this guide puts **everything** back at once.

## Step 3: Make the Backup Drive Read-Only

The Files app opens the drive in a mode that allows changes. Switch it to read-only, so nothing in the recovery can alter your backup.

1. Open **Terminal**: press the Super (Windows) key, type `Terminal`, and press Enter.
2. Copy and paste these lines, one at a time, pressing Enter after each. Type your password when asked; nothing appears while you type, which is normal.

```bash
sudo umount "/media/$USER/Seagate 8 TB HDD"
sudo mkdir -p /mnt/external/dgx1-backup
sudo mount -o ro LABEL="Seagate 8 TB HDD" /mnt/external/dgx1-backup
ls /mnt/external/dgx1-backup
```

The last line lists the backup folders. The drive is now connected read-only at `/mnt/external/dgx1-backup`, the same place it lived on the old Spark.

> **If the first line says "not mounted"**, that's fine; carry on. **If the third line says "can't find LABEL"**, run `lsblk -f`, find the 7.3 T disk, and use its name instead, for example `sudo mount -o ro /dev/sda1 /mnt/external/dgx1-backup`.

## Step 4: Check That Everything Is Ready

The recovery tool is saved at the top of the backup drive by every backup run, so you don't need to download anything. Run:

```bash
R=/mnt/external/dgx1-backup/recover.sh
bash $R check
```

It prints a checklist. You want to see:

- ✔ **Found backups** on the drive, with the newest date listed.
- ✔ **You are '<your name>' with home /home/<your name>, same as the backup**.
- ✔ **Your user number is 1000**.

A **!** is a warning; the text next to it says what to do. The most common ones on a brand-new Spark:
- "not in the docker group": fixed in Step 7.
- "Gold drive is not mounted": fixed in Step 6.

> **Want an older backup instead of the newest?** Add `--snapshot` and the folder name to every command in Steps 4–7, for example `bash $R check --snapshot 2026-12-14_02-00-01`. Choose an older one if the newest was taken after something went wrong, such as files deleted by mistake or a bad update.

## Step 5: Copy Your Home Folder Back (Platinum)

1. **Preview first.** This shows what would happen without copying anything:
   ```bash
   bash $R home
   ```
   Check the **From** and **To** lines and the size, and that there's enough free space.

2. **Restore:**
   ```bash
   bash $R home --apply
   ```
   - A progress line shows how much is done and the time left.
   - If it says some files **already exist and are different**, that's expected on a new Spark: they're the new machine's default settings files. Type `REPLACE` and press Enter.
   - **You can stop it** with Ctrl+C and run the same command again later. It continues where it left off.

3. When it says **✔ Done**, **restart the Spark** so your desktop and apps pick up your restored settings.

## Step 6: Reconnect or Rebuild the Micron X10 (Gold)

**If you still have the Micron X10 SSD** (it was unplugged from the old Spark and isn't damaged), you don't need to copy anything: it already holds its data.

1. Plug it into the new Spark.
2. Do the "Mount the drives" commands in Step 7A. They connect it at `/mnt/external/micron-x10`, where your projects expect it.

**If the Micron X10 is lost or broken**, put its contents on a replacement SSD of at least 4 TB:

1. Connect the new SSD. **Formatting erases it**, so make sure it's the new one. Find its name with `lsblk -f` (it shows the size, for example `3.6T`, and has no label yet), then format and mount it, replacing `sdX` with that name:
   ```bash
   sudo mkfs.ext4 -L "Micron X10 4 TB" /dev/sdX1
   sudo mkdir -p /mnt/external/micron-x10
   sudo mount LABEL="Micron X10 4 TB" /mnt/external/micron-x10
   sudo chown "$USER": /mnt/external/micron-x10
   ```
   (A brand-new disk may need a partition first: `sudo parted /dev/sdX --script mklabel gpt mkpart primary ext4 0% 100%`, which creates `/dev/sdX1`.)
2. Preview, then restore:
   ```bash
   bash $R gold
   bash $R gold --apply
   ```
3. The new SSD has a different ID (UUID) than the old one. In Step 7A, use the new SSD's UUID in place of the old one: `sudo blkid -s UUID -o value /dev/sdX1` prints it.

**If you have no replacement SSD yet,** restore Gold into a folder on the internal drive instead: `bash $R gold --apply --to ~/gold-restored`. Anything that expects `/mnt/external/micron-x10` (for example a project folder that is a shortcut onto that drive) won't work until it's on its own drive again.

## Step 7: Turn Your Scheduled Jobs and Services Back On

```bash
bash $R system
```

This prints three things:

**A. Admin commands to copy and paste.** They need your password. They:
- set up the backup drive and the Micron X10 to connect automatically at start-up, at the same places as before
- let your account use Docker
- keep your background services running when you're logged out

Paste them one at a time, then **log out and back in** (or restart), so the Docker permission takes effect.

> The backup drive is already connected (read-only, from Step 3), so `mount -a` leaves it as it is. It becomes writable again in Step 9, or at the next restart.

**B and C. Your scheduled jobs and background services.** After the admin steps and logging back in, apply them:
```bash
bash $R system --apply
```
It restores your list of scheduled jobs (crontab) and starts each background service that was running on the old Spark, with a ✔ for each.

## Step 8: Start Your AI Factories Again

Your project files are back, but two things live outside your home folder, so they weren't in the backup:

- **Docker images:** the programs your containers run. They're rebuilt or downloaded again.
- **Docker volumes:** some databases that live inside Docker. They come back from the database exports your projects saved into their own folders each night.

For each AI factory, open its folder and start it the way you normally do, for example:

```bash
cd ~/projects/<factory>/<folder with docker-compose.yml>
docker compose up -d
```

The first start takes longer while images download or build. The list of compose projects that were running when the backup was taken is in `_system/docker-compose-projects.txt` inside the backup, and `bash $R system` prints it too.

**Databases:** the backup skips live database folders on purpose (for example `data/pgdata`, `data/milvus`), because copying a running database can corrupt the copy. Each project keeps its own nightly export, typically in `data/backups/`. Follow that project's restore instructions to load the newest export. Until you do, that project starts with an empty database.

## Step 9: Turn the Backups Back On

1. Remount the backup drive so it can be written to again:
   ```bash
   sudo umount /mnt/external/dgx1-backup && sudo mount /mnt/external/dgx1-backup
   ```
   (The second half uses the line Step 7A added to `/etc/fstab`, which connects the drive with writing allowed.)
2. Start the backup portal. It came back with your home folder; Step 7 started it if it was running before. Open **http://localhost:8580** in a browser.
3. Click **Backup Now** to take a first backup of the new Spark. Your old backups stay on the drive, untouched.
4. Under **Schedule**, make sure the nightly backup is turned **on**.

## Check That It Worked

```bash
bash $R verify
```

It compares every file in the backup with the restored copy and reports ✔ for each drive. Then:

- [ ] Your projects open from `~/projects`
- [ ] `ls /mnt/external/micron-x10` shows the Gold drive's folders
- [ ] `crontab -l` lists your scheduled jobs
- [ ] `docker ps` shows your AI factories running
- [ ] The backup portal at http://localhost:8580 shows the drive and your old backups
- [ ] A new backup finished successfully

---

## If Something Goes Wrong

| Problem | What to do |
|---|---|
| "could not find the backup drive" | Make sure Step 3 worked (`ls /mnt/external/dgx1-backup` lists dated folders), then add `--drive /mnt/external/dgx1-backup` to the command |
| "not enough free space" | The new Spark's internal drive is smaller than the backup, or already partly full. Free up space, or restore Gold to a separate drive (Step 6) |
| "This backup came from /home/<old name>, but you are <new name>" | You chose a different user name in Step 1. Best: create a user with the old name and log in as that user. Or restore into your home anyway with `--to "$HOME"` (old paths in scripts and settings won't match) |
| The copy stopped partway (power cut, Ctrl+C) | Run the same command again. It continues where it stopped |
| "Permission denied" on a few files | They belonged to a background service. Run the same command with `sudo` in front, then `sudo chown -R "$USER": ~/projects` |
| A project's shortcut in `~/projects` doesn't open | It points to the Micron X10. Do Step 6, then Step 7A |
| A project starts with an empty database | Expected. Load its newest export from its `data/backups/` folder (see Step 8) |
| You need a file from an older night | Open that dated folder in the Files app and copy the file out |

## If the Backup Drive Is Also Lost or Broken

Use the offsite copy in Google Drive ("Copper"). It's encrypted, so you'll need the **Copper password** you saved in your password manager. See [disaster-recovery.md](disaster-recovery.md), "Restore from Copper".

---

*Keep this guide somewhere you can reach without the Spark: in the GitHub repository, printed, or in your password manager next to the Copper password. A copy is also saved at the top of the backup drive (`RECOVERY.md`) with every backup.*
