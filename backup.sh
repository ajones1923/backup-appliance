#!/bin/bash
# backup.sh: one snapshot of every storage tier onto the backup drive (Silver).
#
#   Platinum  ~ (home folder)            internal NVMe
#   Gold      /mnt/external/micron-x10   external SSD (skipped, not emptied, when unplugged)
#   Silver    backup_dst in config.json  this script's destination (default /mnt/external/dgx1-backup)
#
# Each run writes ONE snapshot named after its start time, holding a folder per tier:
#   <dst>/<date>/platinum/  <dst>/<date>/gold/  <dst>/<date>/_system/  .layout.json  .complete
# Unchanged files are hard links into the newest earlier snapshot of the same tier, so
# only changes use space. Tier list: config.json "sources" (defaults in tiers.py).
#
# A run works in a hidden <dst>/.inprogress-<date>/ folder and renames it to <date>/ only
# after every tier finished and .complete is written. So a folder with a date name is
# always a finished snapshot; an interrupted or failed run leaves only the hidden folder,
# which the next run (or the portal's Stop) deletes. `latest` is a RELATIVE symlink to the
# newest finished snapshot, so it also works when the drive is mounted somewhere else.
#
# Usage:  backup.sh [--check] [<backup_dst>]
#   --check   show what would be backed up and whether everything is ready; copy nothing
#
# Exit codes: 0 ok · 3 a tier was skipped (e.g. Gold unplugged) · 23 some files could not
#   be read (snapshot kept, tier marked "incomplete") · other rsync code: a tier failed
#   (snapshot NOT kept) · 1 setup error · 130 interrupted. Non-zero (except 130) notifies.
set -uo pipefail

SCRIPT_DIR="$(dirname "$(readlink -f "$0")")"
CONFIG="${BACKUP_CONFIG:-$SCRIPT_DIR/config.json}"
CHECK=0
[ "${1:-}" = "--check" ] && { CHECK=1; shift; }
BACKUP_DST="${1:-$(python3 "$SCRIPT_DIR/tiers.py" backup-dst "$CONFIG")}"
BACKUP_DST="${BACKUP_DST%/}"
DATE=$(date +%Y-%m-%d_%H-%M-%S)
SNAPSHOT="$BACKUP_DST/$DATE"
WORK="$BACKUP_DST/.inprogress-$DATE"
LATEST="$BACKUP_DST/latest"
LOG="$BACKUP_DST/backup.log"
LOCKFILE="$BACKUP_DST/.backup.lock"

log() { echo "$(date): $*" >> "$LOG"; }
notify() { python3 "$SCRIPT_DIR/notify.py" "$CONFIG" "$1" "$2" 2>/dev/null; }
cfg_list() { python3 "$SCRIPT_DIR/tiers.py" get "$CONFIG" "$1"; }

# The backup drive must be mounted, or we would fill the internal disk instead.
# ($LOG lives on the drive, so report on stderr and by notification.)
if [ "${BACKUP_SKIP_MOUNT_CHECK:-0}" != "1" ] && ! mountpoint -q "$BACKUP_DST"; then
    echo "$(date): ERROR - $BACKUP_DST is not mounted" >&2
    [ "$CHECK" -eq 1 ] && exit 1
    notify "Backup Failed" "Backup drive $BACKUP_DST is not mounted; no snapshot was taken."
    exit 1
fi

# Exclude patterns (anchored to each tier's root when they start with /)
EXCLUDE_ARGS=()
while IFS= read -r pattern; do
    [ -n "$pattern" ] && EXCLUDE_ARGS+=(--exclude="$pattern")
done < <(cfg_list excludes)

# Bandwidth limit from the environment (portal) or config
BWLIMIT_ARGS=()
BWLIMIT_VAL="${BWLIMIT:-$(cfg_list bwlimit | head -1)}"
[ -n "$BWLIMIT_VAL" ] && BWLIMIT_ARGS=(--bwlimit="$BWLIMIT_VAL")

# Refuse a config with errors (wrong place, self-backup, bad options) before touching anything
if ! VALIDATION=$(python3 "$SCRIPT_DIR/tiers.py" validate "$CONFIG"); then
    echo "$VALIDATION" >&2
    [ "$CHECK" -eq 1 ] && exit 1
    log "ERROR - config.json has errors; no backup taken: $(echo "$VALIDATION" | grep '^error' | paste -sd';')"
    notify "Backup Failed" "config.json has errors, so no backup was taken: $VALIDATION"
    exit 1
fi

if [ "$CHECK" -eq 1 ]; then
    [ -n "$VALIDATION" ] && echo "$VALIDATION"
    echo "Backup drive: $BACKUP_DST ($(df -h --output=avail "$BACKUP_DST" | tail -1 | tr -d ' ') free)"
    echo "Excludes:     ${#EXCLUDE_ARGS[@]} patterns"
    [ -n "$BWLIMIT_VAL" ] && echo "Bandwidth:    $BWLIMIT_VAL"
    echo "Tiers:"
    ok=0
    while IFS=$'\t' read -r name src mnt; do
        [ -n "$name" ] || continue
        if [ -n "$mnt" ] && ! mountpoint -q "$mnt"; then
            echo "  ✘ $name  $src  (not mounted: would be skipped)"; ok=3
        elif [ ! -d "$src" ]; then
            echo "  ✘ $name  $src  (missing: would be skipped)"; ok=3
        else
            prev=$(ls -1d "$BACKUP_DST"/20*/"$name" 2>/dev/null | sort | tail -1)
            echo "  ✔ $name  $src  (base: ${prev:+$(basename "$(dirname "$prev")")}${prev:-none, first run copies everything})"
        fi
    done < <(python3 "$SCRIPT_DIR/tiers.py" list "$CONFIG")
    last=$(ls -1d "$BACKUP_DST"/20*/ 2>/dev/null | sort | tail -1)
    echo "Last snapshot: ${last:+$(basename "$last")}${last:-none}"
    exit "$ok"
fi

# Prevent overlapping runs (the portal takes the same lock for restore, delete and eject)
exec 200>"$LOCKFILE"
if ! flock -n 200; then
    log "SKIPPED - Another backup or a restore is already running"
    exit 0
fi

# Interrupted: leave the hidden work folder for the next run to delete (deleting millions
# of files here would keep the process alive long after it was asked to stop).
on_signal() {
    log "INTERRUPTED - partial snapshot $(basename "$WORK") will be removed by the next run"
    exit 130
}
trap on_signal TERM INT HUP

log "Backup started -> $SNAPSHOT"

# Free-space guard: remove leftovers of interrupted runs, then make room BEFORE copying,
# never by deleting the newest snapshot.
python3 "$SCRIPT_DIR/retention.py" space "$BACKUP_DST" "$CONFIG" >> "$LOG" 2>&1

if ! mkdir -p "$WORK"; then
    log "ERROR - Cannot create $WORK"
    notify "Backup Failed" "Could not create $WORK on the backup drive."
    exit 1
fi
: > "$WORK/.changes.txt"

FINAL=0        # exit code of the run
PROMOTE=1      # keep the snapshot? (no if any tier failed outright)
LAYOUT_ROWS=""
while IFS=$'\t' read -r name src mnt; do
    [ -n "$name" ] || continue
    if [ -n "$mnt" ] && [ "${BACKUP_SKIP_MOUNT_CHECK:-0}" != "1" ] && ! mountpoint -q "$mnt"; then
        log "ERROR - $name: $mnt is not mounted, tier skipped"
        LAYOUT_ROWS+="$name"$'\t'"$src"$'\t'"skipped"$'\t'"-"$'\n'
        [ "$FINAL" -eq 0 ] && FINAL=3
        continue
    fi
    if [ ! -d "$src" ]; then
        log "ERROR - $name: source $src does not exist, tier skipped"
        LAYOUT_ROWS+="$name"$'\t'"$src"$'\t'"skipped"$'\t'"-"$'\n'
        [ "$FINAL" -eq 0 ] && FINAL=3
        continue
    fi

    # Hard-link against the newest earlier FINISHED snapshot that has this tier (date-named
    # folders only; .inprogress-* never matches 20*), so a night where Gold was unplugged
    # does not force a full re-copy of Gold the next night.
    PREV=$(ls -1d "$BACKUP_DST"/20*/"$name" 2>/dev/null | sort | tail -1)
    LINK_ARGS=()
    [ -n "$PREV" ] && LINK_ARGS=(--link-dest="$PREV")
    log "$name: $src/ -> $SNAPSHOT/$name/ (link-dest: ${PREV:-none, full copy})"

    # -x: stay on the tier's own filesystem. -H: keep hard links inside the tier.
    # tiers.py progress-filter sends itemized changes to .changes.txt (tagged with the
    # tier) and throttled progress + errors to stdout (the portal, or backup.log via cron).
    rsync -a -H -x --info=progress2 --no-inc-recursive --itemize-changes \
          "${LINK_ARGS[@]}" "${EXCLUDE_ARGS[@]}" "${BWLIMIT_ARGS[@]}" \
          "$src/" "$WORK/$name/" 2>&1 \
        | python3 "$SCRIPT_DIR/tiers.py" progress-filter "$WORK/.changes.txt" "$name"
    rc=${PIPESTATUS[0]}

    case "$rc" in
        0|24) status=ok ;;           # 24 = files vanished mid-copy: normal for live data
        23)   status=incomplete      # some files unreadable: everything else was copied
              [ "$FINAL" -eq 0 ] || [ "$FINAL" -eq 3 ] && FINAL=23
              log "WARN - $name: rsync exited 23 (some files could not be read; see the errors above). Add them to excludes or fix their permissions." ;;
        *)    status=failed; FINAL=$rc; PROMOTE=0
              log "ERROR - $name: rsync exited $rc; this snapshot will not be kept" ;;
    esac
    LAYOUT_ROWS+="$name"$'\t'"$src"$'\t'"$status"$'\t'"$rc"$'\n'
done < <(python3 "$SCRIPT_DIR/tiers.py" list "$CONFIG")

printf '%s' "$LAYOUT_ROWS" | python3 "$SCRIPT_DIR/tiers.py" write-layout "$WORK" "$CONFIG"

# --- Machine state that is not a file in a tier: what a new machine needs to be rebuilt ---
SYS="$WORK/_system"
mkdir -p "$SYS"
crontab -l > "$SYS/crontab.txt" 2>/dev/null || true
cp /etc/fstab "$SYS/fstab" 2>/dev/null || true
# Your own enabled services (unit files in ~/.config/systemd/user), not the desktop's defaults
systemctl --user list-unit-files --type=service --state=enabled --no-legend 2>/dev/null \
    | awk '{print $1}' | while read -r unit; do
        [ -f "$HOME/.config/systemd/user/$unit" ] && echo "$unit"
    done > "$SYS/user-services-enabled.txt" || true
if command -v docker >/dev/null 2>&1; then
    docker compose ls --all --format json 2>/dev/null | python3 -c '
import json, sys
try:
    for p in json.load(sys.stdin):
        print(p.get("Name"), p.get("Status"), p.get("ConfigFiles"), sep="\t")
except Exception:
    pass' > "$SYS/docker-compose-projects.txt" 2>/dev/null || true
    docker images --format '{{.Repository}}:{{.Tag}}\t{{.Size}}' > "$SYS/docker-images.txt" 2>/dev/null || true
    docker volume ls --format '{{.Name}}' > "$SYS/docker-volumes.txt" 2>/dev/null || true
fi
command -v apt-mark >/dev/null && apt-mark showmanual > "$SYS/apt-manual-packages.txt" 2>/dev/null || true
{
    echo "hostname:  $(hostname)"
    echo "user:      $USER (uid $(id -u))"
    echo "os:        $(. /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-unknown}")"
    [ -f /etc/dgx-release ] && echo "dgx:       $(grep -E '^DGX_PRETTY_NAME|^DGX_SWBUILD_DATE' /etc/dgx-release | cut -d= -f2 | tr -d '"' | paste -sd' ')"
    echo "kernel:    $(uname -r) ($(uname -m))"
    command -v nvidia-smi >/dev/null && echo "gpu:       $(nvidia-smi --query-gpu=name,driver_version --format=csv,noheader 2>/dev/null | head -1)"
    echo; echo "disks:"; lsblk -o NAME,SIZE,TYPE,FSTYPE,LABEL,UUID,MOUNTPOINT 2>/dev/null | sed 's/^/  /'
} > "$SYS/machine.txt" 2>/dev/null
# Symlinks in one tier that point into another tier's live path. Inside a snapshot such a
# link points at the LIVE drive, not at the copy; this list says where the copy is.
: > "$SYS/cross-tier-links.txt"
while IFS=$'\t' read -r name src mnt; do
    [ -d "$WORK/$name" ] || continue
    while IFS=$'\t' read -r oname osrc omnt; do
        [ "$oname" = "$name" ] && continue
        find "$src" -xdev -type l -lname "$osrc/*" -printf "$name/%P\t-> %l\t(copy: $oname/%l)\n" 2>/dev/null \
            | sed "s|(copy: $oname/$osrc/|(copy: $oname/|" >> "$SYS/cross-tier-links.txt"
    done < <(python3 "$SCRIPT_DIR/tiers.py" list "$CONFIG")
done < <(python3 "$SCRIPT_DIR/tiers.py" list "$CONFIG")
cat > "$SYS/README.txt" <<EOF
This folder records the state of $(hostname) at $DATE that is not a file in a tier,
so a new machine can be set up the same way (see RECOVERY.md at the top of the drive,
or run: recover.sh system).

  crontab.txt                  scheduled jobs (crontab -l)
  fstab                        drive mounts (by UUID) from /etc/fstab
  user-services-enabled.txt    background services (systemctl --user) that were enabled
  docker-compose-projects.txt  Docker compose projects and their compose files
  docker-images.txt            Docker images (rebuilt or pulled again; not backed up)
  docker-volumes.txt           Docker named volumes (dump them into a tier to back them up)
  apt-manual-packages.txt      system packages installed by hand
  cross-tier-links.txt         symlinks pointing into another tier, and where the copy is
  machine.txt                  OS, DGX release, kernel, GPU and disks
EOF

# Canary paths: folders that must never be empty in a good snapshot (config "canary_paths",
# relative to the snapshot, e.g. "platinum/projects"). A missing canary is reported loudly.
while IFS= read -r canary; do
    [ -n "$canary" ] || continue
    if [ -d "$WORK/$canary" ] && [ -n "$(ls -A "$WORK/$canary" 2>/dev/null)" ]; then
        log "canary ok: $canary"
    else
        log "ERROR - canary missing or empty in this snapshot: $canary"
        [ "$FINAL" -eq 0 ] && FINAL=4
    fi
done < <(cfg_list canary_paths)

python3 "$SCRIPT_DIR/tiers.py" summarize "$WORK" 2>>"$LOG"

# --- Promote: only a run whose tiers all finished becomes a date-named snapshot ---
if [ "$PROMOTE" -eq 1 ] && [ -z "$(find "$WORK" -mindepth 2 -maxdepth 2 -not -path "$WORK/_system/*" 2>/dev/null | head -1)" ]; then
    log "WARNING - no tier had any content; nothing to keep"
    PROMOTE=0
fi
if [ "$PROMOTE" -eq 1 ]; then
    trap '' TERM INT HUP          # the next three steps must not be split
    date -Iseconds > "$WORK/.complete"
    mv -T "$WORK" "$SNAPSHOT"
    ln -sfn "$DATE" "$BACKUP_DST/.latest.tmp" && mv -Tf "$BACKUP_DST/.latest.tmp" "$LATEST"
    trap on_signal TERM INT HUP
    # Age-based retention (never removes pinned, `latest`, or this snapshot)
    python3 "$SCRIPT_DIR/retention.py" age "$BACKUP_DST" "$CONFIG" "$DATE" >> "$LOG" 2>&1
else
    log "Snapshot NOT kept; the partial copy will be removed by the next run"
fi

# Recovery instructions at the top of the drive, readable on any machine that mounts it
cp -f "$SCRIPT_DIR/docs/recover-on-a-new-dgx-spark.md" "$BACKUP_DST/RECOVERY.md" 2>/dev/null || true
cp -f "$SCRIPT_DIR/recover.sh" "$BACKUP_DST/recover.sh" 2>/dev/null || true
cat > "$BACKUP_DST/README-FIRST.txt" 2>/dev/null <<EOF
This drive holds backups of $(hostname), made by backup-appliance.

  <date>_<time>/   one complete backup per folder, as of that moment (e.g. $DATE)
      platinum/    the home folder ($HOME)
      gold/        the external SSD (/mnt/external/micron-x10), when it was connected
      _system/     notes for rebuilding the machine (scheduled jobs, mounts, services)
  latest           shortcut to the newest backup
  RECOVERY.md      step-by-step: put everything back on a new DGX Spark
  recover.sh       the tool that guide uses: bash recover.sh check

Every dated folder is a full copy: open it and copy files out. Nothing needs to be combined.
EOF

if [ "$PROMOTE" -eq 1 ] && [ "$FINAL" -eq 0 ]; then
    log "Backup completed -> $SNAPSHOT"
elif [ "$PROMOTE" -eq 1 ]; then
    log "Backup finished with warnings (exit $FINAL) -> $SNAPSHOT"
    notify "Backup Warning" "Backup to $SNAPSHOT finished with exit code $FINAL (3 = a drive was skipped, 23 = some files unreadable, 4 = a canary folder was empty). Check $LOG."
else
    [ "$FINAL" -eq 0 ] && FINAL=1
    log "Backup FAILED (exit $FINAL); no snapshot was kept"
    notify "Backup Failed" "Backup run $DATE failed (exit $FINAL) and was not kept. Check $LOG."
fi
exit "$FINAL"
