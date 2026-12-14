# Installation

Set up the appliance on a DGX Spark (or any Ubuntu 22.04/24.04 machine) with one or more drives to protect and one external drive to back up to.

**Time:** about 30 minutes, plus the first backup (hours: it's a full copy).

## Requirements

| | |
|---|---|
| OS | Ubuntu 22.04 or 24.04 (DGX OS on a DGX Spark is Ubuntu 24.04) |
| Tools | `bash`, `rsync`, `python3` ≥ 3.10, `python3-venv`, `cron`, `flock` (all standard on Ubuntu) |
| Backup drive | ext4, at least **1.5×** the data you're protecting (2× is comfortable) |
| Optional | `smartmontools` (drive health), `restic` + `rclone` (Copper offsite), `fio` (benchmarks) |

## 1. Prepare the Backup Drive

> **Formatting erases the drive.** Check the device name twice.

1. Find the drive. It's the one with the right size and the `usb` transport:
   ```bash
   lsblk -o NAME,SIZE,TRAN,MODEL,LABEL,FSTYPE,MOUNTPOINT
   ```
2. Partition and format it, replacing `sdX` with the drive's name, for example `sda`:
   ```bash
   sudo parted /dev/sdX --script mklabel gpt mkpart primary ext4 0% 100%
   sudo mkfs.ext4 -L "Backup HDD" /dev/sdX1
   ```
3. Mount it **by UUID**. Device names like `/dev/sda` change when drives are replugged, and a backup written to the wrong disk is the worst kind of failure:
   ```bash
   UUID=$(sudo blkid -s UUID -o value /dev/sdX1)
   sudo mkdir -p /mnt/external/dgx1-backup
   echo "UUID=$UUID /mnt/external/dgx1-backup ext4 defaults,nofail,x-systemd.device-timeout=10s 0 2" | sudo tee -a /etc/fstab
   sudo systemctl daemon-reload && sudo mount /mnt/external/dgx1-backup
   sudo chown "$USER": /mnt/external/dgx1-backup
   ```
   `nofail` lets the machine boot when the drive is unplugged; the backup then refuses to run and notifies you, rather than writing to the internal disk.

Do the same for any **extra source drive** (for example a "Gold" SSD at `/mnt/external/micron-x10`).

## 2. Install the Appliance

```bash
git clone https://github.com/ajones1923/backup-appliance.git ~/projects/backup-appliance
cd ~/projects/backup-appliance
./install.sh
```

`install.sh`:
- creates `venv/` and installs the pinned Python dependencies
- copies `config.example.json` to `config.json` if you don't have one
- installs the `backup-portal` systemd **user** service, listening on `127.0.0.1:8580`
- prints the crontab lines it recommends. It doesn't edit your crontab; the portal's **Schedule** card does that.

Then allow your user services to keep running when you're logged out:
```bash
sudo loginctl enable-linger "$USER"
```

## 3. Configure

Edit `config.json`; [configuration.md](configuration.md) describes every key. At minimum:

- **`sources`**: the drives to protect. Default: your home folder ("platinum") and `/mnt/external/micron-x10` ("gold"). Remove `gold` if you don't have that drive.
- **`excludes`**: live database folders and caches to skip. **Every running database must be excluded and dumped by its own job instead**; see [configuration.md](configuration.md), "Databases".

Check the result without copying anything:
```bash
./backup.sh --check
```

## 4. Open the Portal

On the Spark: **http://localhost:8580**

From another computer, use an SSH tunnel, so the portal is never exposed on the network:
```bash
ssh -L 8580:localhost:8580 <user>@<spark-ip>     # then open http://localhost:8580
```
To serve it on your LAN instead, see [SECURITY.md](../SECURITY.md) first: the portal has no login, and it can delete backups and overwrite files.

## 5. Take the First Backup and Schedule the Rest

1. In the portal, click **Backup Now**. The first run copies everything. Later runs copy only changes.
2. Open **Schedule**, choose **Daily at 02:00** (or what suits you) and save.
3. Optional: set up **Notifications** (email or webhook) and click **Send test**.

## 6. Optional: Copper (Offsite, Encrypted)

See [copper-offsite.md](copper-offsite.md).

## Uninstall

```bash
systemctl --user disable --now backup-portal
rm ~/.config/systemd/user/backup-portal.service
crontab -l | grep -v -e backup-portal-scheduler -e copper.sh | crontab -
```
Your backups on the drive stay where they are.
