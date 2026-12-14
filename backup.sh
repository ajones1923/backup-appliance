#!/bin/bash
# Nightly backup of the storage tiers onto the Silver tier (Seagate 8 TB HDD).
#
#   Platinum  /home/adam                 internal 4 TB NVMe
#   Gold      /mnt/external/micron-x10   Micron X10 4 TB external SSD
#
# Each run writes ONE snapshot holding a folder per tier:
#   <dst>/<date>/platinum/   <dst>/<date>/gold/   <dst>/<date>/_system/crontab.txt
# Unchanged files are hard links into the newest earlier snapshot of the same tier,
# so only changes use space. Tier list: config.json "sources", defaults in tiers.py.
# Retention: retention.py (free-space guard before the copy, age policy after it).
#
# Exit codes: 0 ok · rsync's code if a tier finished with warnings · 3 a tier was
# skipped (e.g. Gold unplugged) · 1 setup error. Non-zero sends a notification.
set -uo pipefail

BACKUP_DST="${1:-/mnt/external/dgx1-backup}"
SCRIPT_DIR="$(dirname "$(readlink -f "$0")")"
CONFIG="${BACKUP_CONFIG:-$SCRIPT_DIR/config.json}"
DATE=$(date +%Y-%m-%d_%H-%M-%S)
LATEST="$BACKUP_DST/latest"
SNAPSHOT="$BACKUP_DST/$DATE"
LOG="$BACKUP_DST/backup.log"
LOCKFILE="$BACKUP_DST/.backup.lock"

log() { echo "$(date): $*" >> "$LOG"; }
notify() { python3 "$SCRIPT_DIR/notify.py" "$CONFIG" "$1" "$2" 2>/dev/null; }

# The Silver drive must be mounted, or we would fill the root disk instead.
# ($LOG lives on the drive, so report on stderr and by notification.)
if [ "${BACKUP_SKIP_MOUNT_CHECK:-0}" != "1" ] && ! mountpoint -q "$BACKUP_DST"; then
    echo "$(date): ERROR - $BACKUP_DST is not mounted" >&2
    notify "Backup Failed" "Backup drive $BACKUP_DST is not mounted; no snapshot was taken."
    exit 1
fi

# Prevent overlapping runs
exec 200>"$LOCKFILE"
if ! flock -n 200; then
    log "SKIPPED - Another backup is already running"
    exit 0
fi

# Remove a partial snapshot if interrupted
cleanup() {
    log "INTERRUPTED - Cleaning up $SNAPSHOT"
    rm -rf "$SNAPSHOT"
    exit 130
}
trap cleanup TERM INT

# Exclude patterns (anchored to each tier's root when they start with /)
EXCLUDE_ARGS=()
while IFS= read -r pattern; do
    [ -n "$pattern" ] && EXCLUDE_ARGS+=(--exclude="$pattern")
done < <(python3 -c "
import json, sys
try:
    for p in json.load(open(sys.argv[1])).get('excludes', []):
        print(p)
except Exception:
    pass
" "$CONFIG" 2>/dev/null)

# Bandwidth limit from environment (portal) or config
BWLIMIT_ARGS=()
BWLIMIT_VAL="${BWLIMIT:-$(python3 -c "
import json, sys
try:
    v = json.load(open(sys.argv[1])).get('bwlimit')
    if v: print(v)
except Exception:
    pass
" "$CONFIG" 2>/dev/null)}"
[ -n "$BWLIMIT_VAL" ] && BWLIMIT_ARGS=(--bwlimit="$BWLIMIT_VAL")

log "Backup started -> $SNAPSHOT"

# Free-space guard: make room BEFORE copying, never by deleting the newest snapshot.
python3 "$SCRIPT_DIR/retention.py" space "$BACKUP_DST" "$CONFIG" >> "$LOG" 2>&1

if ! mkdir -p "$SNAPSHOT"; then
    log "ERROR - Cannot create $SNAPSHOT"
    exit 1
fi
: > "$SNAPSHOT/.changes.txt"

FINAL=0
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

    # Hard-link against the newest earlier snapshot that has this tier, so a night
    # where Gold was unplugged does not force a full re-copy of Gold the next night.
    PREV=$(ls -1d "$BACKUP_DST"/20*/"$name" 2>/dev/null | sort | tail -1)
    LINK_ARGS=()
    [ -n "$PREV" ] && LINK_ARGS=(--link-dest="$PREV")
    log "$name: $src/ -> $SNAPSHOT/$name/ (link-dest: ${PREV:-none, full copy})"

    # -x: stay on the tier's own filesystem. Progress goes to stdout (portal + log);
    # the itemized changes are tagged with the tier name and appended to .changes.txt.
    { rsync -a -x --info=progress2 --no-inc-recursive --itemize-changes \
          "${LINK_ARGS[@]}" "${EXCLUDE_ARGS[@]}" "${BWLIMIT_ARGS[@]}" \
          "$src/" "$SNAPSHOT/$name/" 2>&1 \
        | tee /dev/fd/3 \
        | tr '\r' '\n' \
        | grep -aE '^([<>ch.][fdLDS]|\*deleting)' \
        | sed -E "s|^(.{11}) |\1 $name/|" >> "$SNAPSHOT/.changes.txt"; } 3>&1
    rc=${PIPESTATUS[0]}

    case "$rc" in
        0|24) status=ok ;;        # 24 = files vanished mid-copy: normal for live data
        *)    status=warning; FINAL=$rc
              log "WARN - $name: rsync exited $rc (some files were not copied; see errors above)" ;;
    esac
    LAYOUT_ROWS+="$name"$'\t'"$src"$'\t'"$status"$'\t'"$rc"$'\n'
done < <(python3 "$SCRIPT_DIR/tiers.py" list "$CONFIG")

printf '%s' "$LAYOUT_ROWS" | python3 "$SCRIPT_DIR/tiers.py" write-layout "$SNAPSHOT"

# Machine state that is not a file in a tier
mkdir -p "$SNAPSHOT/_system"
crontab -l > "$SNAPSHOT/_system/crontab.txt" 2>/dev/null || true

# Prove the irreplaceable part (Claude memory) actually landed
MEM="$SNAPSHOT/platinum/.claude/projects/-home-adam/memory"
if [ -d "$SNAPSHOT/platinum" ]; then
    if [ -d "$MEM" ] && [ "$(ls -1 "$MEM"/*.md 2>/dev/null | wc -l)" -gt 0 ]; then
        log "platinum: Claude memory captured ($(ls -1 "$MEM"/*.md | wc -l) files)"
    else
        log "ERROR - Claude memory directory NOT captured in platinum"
    fi
fi

python3 "$SCRIPT_DIR/tiers.py" summarize "$SNAPSHOT" 2>>"$LOG"

trap - TERM INT

# Point `latest` here only if at least one tier has content
if [ -n "$(find "$SNAPSHOT" -mindepth 2 -maxdepth 2 -not -path "$SNAPSHOT/_system/*" 2>/dev/null | head -1)" ]; then
    rm -f "$LATEST"
    ln -s "$SNAPSHOT" "$LATEST"
else
    log "WARNING - Snapshot $SNAPSHOT has no tier content, removing it"
    rm -rf "$SNAPSHOT"
fi

# Age-based retention (never removes pinned, `latest`, or this snapshot)
python3 "$SCRIPT_DIR/retention.py" age "$BACKUP_DST" "$CONFIG" "$DATE" >> "$LOG" 2>&1

if [ "$FINAL" -eq 0 ]; then
    log "Backup completed -> $SNAPSHOT"
else
    log "Backup finished with warnings (exit $FINAL) -> $SNAPSHOT"
    notify "Backup Failed" "Backup to $SNAPSHOT exited with code $FINAL. Check $LOG."
fi

exit "$FINAL"
