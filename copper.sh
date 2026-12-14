#!/bin/bash
# Copper tier: encrypted offsite copy of Platinum + Gold in Google Drive (restic over rclone).
#
#   Platinum  ~ (home folder)            internal NVMe
#   Gold      /mnt/external/micron-x10   Micron X10 4 TB external SSD
#   Silver    /mnt/external/dgx1-backup  local snapshots (backup.sh)
#   Copper    rclone remote "copper:"    Google Drive, restic repo, encrypted client-side
#
# Reads the live tiers (same tier list and excludes as backup.sh), so restic can use
# the previous Copper snapshot as parent and only reads files whose size or mtime changed.
# Everything is encrypted on the Spark before upload; Google only sees random data.
# The repository password is in ~/.config/restic/copper.pass. WITHOUT IT THE BACKUP
# CANNOT BE RESTORED. Keep a copy in a password manager and on paper, off the Spark.
#
# Runs from cron every hour and exits at once unless a run is due:
#   - never while backup.sh is writing to Silver (shares its lock),
#   - never twice at once (own lock),
#   - at most once per COPPER_MIN_HOURS (default 20) after a successful run.
# The first upload takes days (Google caps uploads at 750 GB/day per account; the
# rclone bandwidth limit keeps under it). An interrupted run resumes: restic reuses
# the data it already uploaded.
#
# Usage: copper.sh            run if due
#        copper.sh --force    run now (still respects the locks)
# Exit codes: 0 ok or not due · restic's code on failure (sends a notification).
set -uo pipefail

SCRIPT_DIR="$(dirname "$(readlink -f "$0")")"
CONFIG="${BACKUP_CONFIG:-$SCRIPT_DIR/config.json}"
SILVER_LOCK="${COPPER_SILVER_LOCK:-$(python3 "$SCRIPT_DIR/tiers.py" backup-dst "$CONFIG")/.backup.lock}"
LOCKFILE="${COPPER_LOCK:-$SCRIPT_DIR/.copper.lock}"
STATE="${COPPER_STATE:-$SCRIPT_DIR/.copper_state.json}"
STATUS="${COPPER_STATUS:-$SCRIPT_DIR/.copper_status.json}"
LOG="${COPPER_LOG:-$SCRIPT_DIR/copper.log}"
MIN_HOURS="${COPPER_MIN_HOURS:-20}"

export PATH="$HOME/.local/bin:$PATH"
export RESTIC_REPOSITORY="${RESTIC_REPOSITORY:-rclone:copper:copper-backup}"
export RESTIC_PASSWORD_FILE="${RESTIC_PASSWORD_FILE:-$HOME/.config/restic/copper.pass}"
# 8 MiB/s is about 720 GB/day, under Google Drive's 750 GB/day upload cap.
BWLIMIT="${COPPER_BWLIMIT:-8M}"
RCLONE_ARGS="serve restic --stdio --bwlimit $BWLIMIT --drive-use-trash=false --tpslimit 8"

log() { echo "$(date): $*" >> "$LOG"; }
notify() { python3 "$SCRIPT_DIR/notify.py" "$CONFIG" "$1" "$2" 2>/dev/null; }
restic_() { restic -o rclone.args="$RCLONE_ARGS" "$@"; }

FORCE=0
[ "${1:-}" = "--force" ] && FORCE=1

exec 201>"$LOCKFILE"
flock -n 201 || exit 0

# Don't compete with the Silver backup for the disks.
if [ -e "$SILVER_LOCK" ]; then
    exec 202<"$SILVER_LOCK"
    flock -n 202 || exit 0
    flock -u 202
fi

if [ "$FORCE" -eq 0 ] && [ -f "$STATE" ]; then
    due=$(python3 - "$STATE" "$MIN_HOURS" <<'EOF'
import json, sys, time
try:
    last = json.load(open(sys.argv[1])).get("last_success_epoch", 0)
except Exception:
    last = 0
print(1 if time.time() - last >= float(sys.argv[2]) * 3600 else 0)
EOF
)
    [ "$due" = "1" ] || exit 0
fi

for need in restic rclone; do
    command -v "$need" >/dev/null || { log "ERROR - $need not found"; exit 1; }
done
if [ "${RESTIC_REPOSITORY#rclone:copper:}" != "$RESTIC_REPOSITORY" ] && ! rclone listremotes 2>/dev/null | grep -qx "copper:"; then
    log "SKIPPED - rclone remote 'copper:' is not configured (run: rclone config create copper drive scope=drive.file)"
    exit 0
fi
[ -s "$RESTIC_PASSWORD_FILE" ] || { log "ERROR - password file $RESTIC_PASSWORD_FILE missing"; exit 1; }

# Create the repository on first use. `cat config` fails both for "no repo" and for
# network trouble; init then fails harmlessly if the repo exists or Drive is unreachable.
if ! restic_ cat config >/dev/null 2>&1; then
    log "Initialising repository $RESTIC_REPOSITORY"
    if ! restic_ init >> "$LOG" 2>&1; then
        log "ERROR - restic init failed"
        notify "Copper Backup Failed" "Could not reach or create the Copper repository in Google Drive. Check $LOG."
        exit 1
    fi
fi

# Sources and excludes: same tiers and exclude patterns as the Silver backup.
SOURCES=()
TAGS=()
EXCLUDES=()
SKIPPED=""
while IFS=$'\t' read -r name src mnt; do
    [ -n "$name" ] || continue
    if [ -n "$mnt" ] && ! mountpoint -q "$mnt"; then
        log "WARN - $name: $mnt is not mounted, tier skipped"
        SKIPPED+="$name "
        continue
    fi
    [ -d "$src" ] || { log "WARN - $name: $src missing, tier skipped"; SKIPPED+="$name "; continue; }
    SOURCES+=("$src")
    TAGS+=(--tag "$name")
    while IFS= read -r pat; do
        [ -n "$pat" ] || continue
        # Patterns starting with / are anchored to the tier root, as in backup.sh.
        if [ "${pat:0:1}" = "/" ]; then
            EXCLUDES+=(--exclude "${src%/}${pat%/}")
        else
            EXCLUDES+=(--exclude "$pat")
        fi
    done < <(python3 -c "
import json, sys
try:
    [print(p) for p in json.load(open(sys.argv[1])).get('excludes', [])]
except Exception:
    pass
" "$CONFIG")
done < <(python3 "$SCRIPT_DIR/tiers.py" list "$CONFIG")

if [ "${#SOURCES[@]}" -eq 0 ]; then
    log "ERROR - no tier available to back up"
    notify "Copper Backup Failed" "No storage tier was available to back up to Copper."
    exit 1
fi

log "Copper backup started: ${SOURCES[*]} -> $RESTIC_REPOSITORY (bwlimit $BWLIMIT)"
START=$(date +%s)

# --json: progress goes to $STATUS for the portal, summary and errors to the log.
restic_ backup --json --one-file-system --exclude-caches "${TAGS[@]}" "${EXCLUDES[@]}" \
        "${SOURCES[@]}" 2>>"$LOG" \
    | python3 -u -c "
import json, sys, time
status, log = sys.argv[1], sys.argv[2]
last = 0
for line in sys.stdin:
    try:
        m = json.loads(line)
    except Exception:
        continue
    t = m.get('message_type')
    if t == 'status' and time.time() - last >= 5:
        last = time.time()
        m['updated'] = last
        open(status + '.tmp', 'w').write(json.dumps(m))
        __import__('os').replace(status + '.tmp', status)
    elif t in ('summary', 'error'):
        with open(log, 'a') as f:
            f.write(time.strftime('%a %b %d %r %Z %Y') + ': ' + t + ' ' + json.dumps(m) + '\n')
" "$STATUS" "$LOG"
RC=${PIPESTATUS[0]}

# restic exit 3 = snapshot written but some files could not be read.
if [ "$RC" -eq 0 ] || [ "$RC" -eq 3 ]; then
    python3 - "$STATE" "$START" "$RC" "$SKIPPED" <<'EOF'
import json, sys, time
json.dump({"last_success_epoch": time.time(), "last_start_epoch": float(sys.argv[2]),
           "restic_exit": int(sys.argv[3]), "skipped_tiers": sys.argv[4].split()},
          open(sys.argv[1], "w"), indent=2)
EOF
    rm -f "$STATUS"
    log "Copper backup completed (restic exit $RC) in $(( ($(date +%s) - START) / 60 )) min"

    # Retention: 14 daily, 8 weekly, 12 monthly. Pruning rewrites data in Drive, so only on Sundays.
    restic_ forget --keep-daily 14 --keep-weekly 8 --keep-monthly 12 >> "$LOG" 2>&1 \
        || log "WARN - restic forget failed"
    if [ "$(date +%u)" = "7" ]; then
        restic_ prune --max-unused 10% >> "$LOG" 2>&1 || log "WARN - restic prune failed"
    fi
    if [ "$RC" -eq 3 ] || [ -n "$SKIPPED" ]; then
        notify "Copper Backup Warning" "Copper finished, but ${SKIPPED:+tiers skipped: $SKIPPED; }restic exit $RC (some files unreadable). Check $LOG."
    fi
    exit 0
fi

log "ERROR - Copper backup failed (restic exit $RC); the next hourly run resumes where it stopped"
notify "Copper Backup Failed" "Copper (Google Drive) backup exited with code $RC. It will retry within the hour. Check $LOG."
exit "$RC"
