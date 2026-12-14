# FAQ

**Why rsync snapshots and not restic/Borg/Time Machine for the local backup?**
Because the local backup must be readable with nothing but `ls` and `cp` on the worst day: no repository format, no index, no password, no software version to match. rsync `--link-dest` gives versioned, deduplicated-by-file backups that are plain folders. restic is used where its strengths matter: the offsite copy (encryption, chunking, cloud upload).

**Is the backup drive encrypted?**
No. It's readable on any Linux machine, which is the point for recovery, and a risk if it's stolen. See SECURITY.md for LUKS if that trade-off is wrong for you. The offsite copy (Copper) is always encrypted.

**Can I back up more than two drives?**
Yes. Add entries to `sources` in config.json. Each gets its own folder in every snapshot.

**What if a drive is unplugged on a backup night?**
That tier is skipped (exit code 3, notification), the others are backed up, and the next night it's hard-linked against its last copy, so no full re-copy is needed.

**What happens if the power goes out during a backup?**
The run was writing into a hidden `.inprogress-…` folder. It never becomes a snapshot, and the next run deletes it. All earlier snapshots are untouched.

**How much space will 30 days take?**
One full copy, plus 30 nights of changes. Change maps (portal → Changes) show how much changes per night; Insights → Silver capacity projects it.

**Why are some folders (pgdata, milvus) missing from backups?**
They're live databases, excluded on purpose. A file copy of a running database can be unusable. Each database dumps itself into a backed-up folder instead; see contrib/.

**Can I browse backups from a Windows PC or a Mac?**
The drive is ext4 (Linux), which Windows and macOS can't read without extra software. The supported path is any Linux machine, or a new DGX Spark. In a pinch, a PC started from an Ubuntu USB stick reads it.

**Does restoring delete my newer files?**
A **full tier restore** makes the tier match the backup exactly, so files created after that night are removed. That's why it takes a safety snapshot first. A **selective restore** never deletes, and keeps any file it replaces in `restore-overwritten/`. `recover.sh` never deletes, and asks before replacing.

**Can someone on my network wipe my backups through the portal?**
Not by default: it only listens on the machine itself. If you open it to the network, set a token (SECURITY.md).

**Why does a fresh backup show modified files I didn't touch?**
rsync compares size and modification time. Tools that rewrite files in place (databases, some editors, git gc) change them even if the content looks the same to you.

**How do I move the backup drive to a new mount point?**
Change `backup_dst` in config.json, the crontab line (portal → Schedule → save again), and `logrotate.conf`. Snapshots are portable: `latest` is relative.
