# Disaster Recovery Plan

What to do for each kind of failure, from "I deleted one file" to "everything at the desk is gone". Find your situation in the first table and follow its link.

## The Four Tiers

| Tier | What it is | Where it lives | Protected by |
|---|---|---|---|
| **Platinum** | Internal NVMe: home folder, projects, models | inside the DGX Spark | Silver (nightly), Copper (daily, offsite) |
| **Gold** | Micron X10 external SSD: large working data | on the desk, USB | Silver (nightly), Copper (daily, offsite) |
| **Silver** | Seagate 8 TB HDD: the local backups | on the desk, USB | Copper holds an independent copy of the same data |
| **Copper** | Encrypted offsite copy | Google Drive | Silver holds the same data locally |

**Rule of thumb:** restore from **Silver** whenever you can, because it's local and fast, about 150 MB/s. Use **Copper** only when Silver is gone or doesn't have what you need; it's limited by your internet download speed.

## Which Situation Are You In?

| Situation | Data you need is on | Go to |
|---|---|---|
| Deleted or broke a few files or a folder | Silver | [A. Get back a few files](#a-get-back-a-few-files) |
| A project is badly broken; want it as it was last night | Silver | [B. Roll a project back](#b-roll-a-project-back) |
| The Micron X10 (Gold) died | Silver | [C. Replace the Gold drive](#c-replace-the-gold-drive) |
| The DGX Spark died or was replaced | Silver | [recover-on-a-new-dgx-spark.md](recover-on-a-new-dgx-spark.md) |
| The Seagate (Silver) died | Nothing lost yet | [D. Replace the backup drive](#d-replace-the-backup-drive) |
| Spark **and** Silver lost together (fire, theft, flood, power surge) | Copper | [E. Restore from Copper](#e-restore-from-copper) |
| Ransomware or a bad script damaged files, and last night's backup copied the damage | An older Silver backup | [F. Go back further](#f-go-back-further) |

---

## A. Get Back a Few Files

**From the portal**, the easiest way:
1. Open the backup portal (`http://<spark-ip>:8580`), find the backup from the right night and click **Browse**.
2. Tick the files or folders you want and click **Restore selected**. They're copied back to their original place.

**From the Files app:** open **Seagate 8 TB HDD** → the dated folder → `platinum` or `gold`, and drag the files out. That's a copy, so the backup stays as it is.

**From Terminal:**
```bash
cp -a "/mnt/external/dgx1-backup/latest/platinum/projects/myproject/notes.md" ~/projects/myproject/
```

**Don't know which night has the version you want?** Use **Search** in the portal to find a file by name across all backups, or **Diff** to see what changed between two nights.

## B. Roll a Project Back

To put one project back exactly as it was on a given night (removing files created since then):

1. Stop the project's containers: `docker compose down` in its folder.
2. Preview:
   ```bash
   rsync -aHn --delete -i /mnt/external/dgx1-backup/<night>/platinum/projects/<project>/ ~/projects/<project>/ | less
   ```
   Lines starting with `*deleting` are files created after that night; they'll be removed.
3. Do it: run the same command without `n` (`-aH --delete`).
4. Start the containers again.

The portal's **Restore** does this for whole drives, and first takes a **safety backup** (`pre-restore-…`) of everything it's about to overwrite, so you can undo it.

## C. Replace the Gold Drive

1. Buy a replacement SSD of at least 4 TB.
2. Follow [recover-on-a-new-dgx-spark.md](recover-on-a-new-dgx-spark.md), **Step 6, "If the Micron X10 is lost or broken"**. It formats the new drive, mounts it at `/mnt/external/micron-x10` and restores the Gold tier onto it.
3. Update `/etc/fstab` to the new drive's UUID: replace the old Micron line, keeping the same mount point.
4. Start any AI factories that keep their data on Gold.

## D. Replace the Backup Drive

Nothing is lost: your data is still live on Platinum and Gold, and Copper holds an offsite copy. You've lost your local history of older versions.

1. Buy a replacement of **at least 8 TB**. It must hold a full copy of Platinum plus Gold, with room to spare.
2. Format it as ext4 and mount it at `/mnt/external/dgx1-backup` by UUID. See [installation.md](installation.md), "Prepare the backup drive".
3. In the portal, click **Backup Now**. The first backup is a full copy; at about 56 MB/s on an HDD with millions of small files, it can take 12 hours or more.
4. Check that the nightly schedule is on.

## E. Restore From Copper

**You need:**
- the **Copper password**, from your password manager (the restic repository password)
- access to the **Google account** that holds the backup
- a Linux machine, ideally the new DGX Spark, with internet access

**1. Install the tools** (one time):
```bash
mkdir -p ~/.local/bin
# restic: https://github.com/restic/restic/releases  (linux_arm64 for a DGX Spark)
# rclone: https://rclone.org/downloads/              (linux-arm64)
# or, from Ubuntu's packages (older, but fine for a restore):
sudo apt install restic rclone
```

**2. Connect to Google Drive** (opens a browser to sign in):
```bash
rclone config create copper drive scope=drive.file
```
> `drive.file` lets rclone see only the files that rclone created. The backup was created by rclone, so this normally works on a new machine too. **If step 3 says the repository doesn't exist**, reconnect with read-only access to the whole Drive and try again:
> `rclone config delete copper && rclone config create copper drive scope=drive.readonly`

**3. Point restic at the backup and enter the password:**
```bash
export RESTIC_REPOSITORY=rclone:copper:copper-backup
read -rs -p "Copper password: " RESTIC_PASSWORD; export RESTIC_PASSWORD; echo
restic snapshots
```
You'll see one line per daily backup, tagged `platinum,gold`.

**4. Restore.** Everything from the newest backup, into a staging folder first:
```bash
restic restore latest --target ~/copper-restore
```
Restoring 2+ TB over the internet takes a long time: roughly 1 day per TB at 100 Mbit/s. **To restore just what you need first:**
```bash
restic restore latest --target ~/copper-restore --include /home/<user>/projects/<project>
```
**To browse before restoring:**
```bash
mkdir -p ~/copper-browse && restic mount ~/copper-browse   # then open ~/copper-browse in Files; Ctrl+C to stop
```

**5. Move the files into place.** The restore recreates the full original paths under `~/copper-restore` (for example `~/copper-restore/home/<user>/projects/...`). Copy them into place with `rsync -aH`, then continue with [recover-on-a-new-dgx-spark.md](recover-on-a-new-dgx-spark.md) from **Step 6**.

## F. Go Back Further

Silver keeps **30 days** of nightly backups by default (see the portal's **Retention** setting), plus any you've **pinned**. Copper keeps 14 daily, 8 weekly and 12 monthly backups.

1. Find the last good night. In the portal, open **Changes** on each recent backup. A night with unusually many modified files, or modified file names you don't recognize, is when the damage happened. Use the night **before** it.
2. **Pin that backup** in the portal right away, so retention can't delete it while you work.
3. Restore from it using A, B or the new-Spark guide, with `--snapshot <night>`.

---

## Practice Before You Need It

A backup you've never restored from is a guess. Twice a year:

- [ ] Restore one project to a scratch folder from Silver and open it (`dr-drill.sh` automates a non-destructive check).
- [ ] Run `restic snapshots` against Copper with the password from your password manager, to confirm the password works.
- [ ] Read through [recover-on-a-new-dgx-spark.md](recover-on-a-new-dgx-spark.md), so the steps are familiar.
- [ ] Check that the printed or saved copy of this plan is up to date.
