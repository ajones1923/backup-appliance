#!/bin/bash
# Backup /home/adam/projects to external drive with 30-day retention
# Uses rsync with hard links — only changed files use extra space
set -uo pipefail

BACKUP_SRC="/home/adam/projects/"
BACKUP_DST="${1:-/mnt/external/dgx1-backup}"
DATE=$(date +%Y-%m-%d_%H-%M-%S)
LATEST="$BACKUP_DST/latest"
SNAPSHOT="$BACKUP_DST/$DATE"
LOG="$BACKUP_DST/backup.log"
RETENTION_DAYS=30  # default, overridden by config
LOCKFILE="$BACKUP_DST/.backup.lock"
SCRIPT_DIR="$(dirname "$(readlink -f "$0")")"

# Check drive is mounted
if ! mountpoint -q "$BACKUP_DST"; then
    echo "$(date): ERROR - $BACKUP_DST is not mounted" >> "$LOG"
    exit 1
fi

# Prevent overlapping runs using flock
exec 200>"$LOCKFILE"
if ! flock -n 200; then
    echo "$(date): SKIPPED - Another backup is already running" >> "$LOG"
    exit 0
fi

# Clean up partial snapshot on interruption
cleanup() {
    echo "$(date): INTERRUPTED - Cleaning up $SNAPSHOT" >> "$LOG"
    rm -rf "$SNAPSHOT"
    exit 130
}
trap cleanup TERM INT

# Read exclude patterns from portal config
EXCLUDE_FILE="$SCRIPT_DIR/config.json"
EXCLUDE_ARGS=()
if [ -f "$EXCLUDE_FILE" ]; then
    while IFS= read -r pattern; do
        [ -n "$pattern" ] && EXCLUDE_ARGS+=(--exclude="$pattern")
    done < <(python3 -c "
import json, sys
try:
    cfg = json.load(open(sys.argv[1]))
    for p in cfg.get('excludes', []):
        print(p)
except: pass
" "$EXCLUDE_FILE" 2>/dev/null)
fi

# Read bandwidth limit from environment or config
BWLIMIT_ARGS=()
if [ -n "${BWLIMIT:-}" ]; then
    BWLIMIT_ARGS=(--bwlimit="$BWLIMIT")
elif [ -f "$EXCLUDE_FILE" ]; then
    BWLIMIT_VAL=$(python3 -c "
import json, sys
try:
    cfg = json.load(open(sys.argv[1]))
    v = cfg.get('bwlimit')
    if v: print(v)
except: pass
" "$EXCLUDE_FILE" 2>/dev/null)
    if [ -n "$BWLIMIT_VAL" ]; then
        BWLIMIT_ARGS=(--bwlimit="$BWLIMIT_VAL")
    fi
fi

echo "$(date): Backup started -> $SNAPSHOT" >> "$LOG"

# Create snapshot directory so .changes.txt redirect works
if ! mkdir -p "$SNAPSHOT"; then
    echo "$(date): ERROR - Cannot create $SNAPSHOT" >> "$LOG"
    exit 1
fi

# Create snapshot using hard links to previous backup
if [ -d "$LATEST" ]; then
    rsync -a --delete --info=progress2 --no-inc-recursive --itemize-changes \
        --link-dest="$LATEST" "${EXCLUDE_ARGS[@]}" "${BWLIMIT_ARGS[@]}" "$BACKUP_SRC" "$SNAPSHOT" \
        2>&1 | tee >(grep '^[<>ch.][fdLDS]' > "$SNAPSHOT/.changes.txt")
    RSYNC_EXIT=${PIPESTATUS[0]}
else
    rsync -a --info=progress2 --no-inc-recursive "${EXCLUDE_ARGS[@]}" "${BWLIMIT_ARGS[@]}" "$BACKUP_SRC" "$SNAPSHOT" \
        2>&1 | tee >(true)
    RSYNC_EXIT=${PIPESTATUS[0]}
    # First backup: all files are new
    find "$SNAPSHOT" -type f | sed "s|$SNAPSHOT/||" > "$SNAPSHOT/.changes.txt"
fi

# ---------------------------------------------------------------------------
# Extra sources outside /home/adam/projects (added 2026-08-22).
#
# BACKUP_SRC covers the projects tree only, so machine state that is small but
# genuinely irreplaceable was being missed: the Claude memory directory (the
# accumulated project knowledge), the crontab, and the systemd user units.
# They land under _system/ inside the snapshot so they never collide with a project.
# ---------------------------------------------------------------------------
SYS_DEST="$SNAPSHOT/_system"
mkdir -p "$SYS_DEST"
for src in "/home/adam/.claude" "/home/adam/.config/systemd/user"; do
    [ -e "$src" ] || continue
    name=$(basename "$src")
    rsync -a --exclude='**/shell-snapshots' --exclude='**/todos' \
          "$src/" "$SYS_DEST/$name/" >/dev/null 2>&1 \
      || echo "$(date): WARN - extra source failed: $src" >> "$LOG"
done
crontab -l > "$SYS_DEST/crontab.txt" 2>/dev/null || true

# Prove the irreplaceable part actually landed, rather than assuming it did.
MEM="$SYS_DEST/.claude/projects/-home-adam/memory"
if [ -d "$MEM" ] && [ "$(ls -1 "$MEM"/*.md 2>/dev/null | wc -l)" -gt 0 ]; then
    echo "$(date): _system captured ($(ls -1 "$MEM"/*.md | wc -l) memory files)" >> "$LOG"
else
    echo "$(date): ERROR - memory directory NOT captured in _system" >> "$LOG"
fi

# Generate change summary as JSON
if [ -f "$SNAPSHOT/.changes.txt" ]; then
    python3 -c "
import json, os, sys
from collections import defaultdict
from pathlib import Path

snapshot_dir = sys.argv[1]
changes_file = sys.argv[2]

changes = {'added': [], 'modified': [], 'deleted': []}
dir_counts = defaultdict(lambda: {'added': 0, 'modified': 0, 'deleted': 0, 'bytes': 0})

for line in open(changes_file):
    line = line.strip()
    if not line:
        continue
    # itemize-changes format: YXcstpoguax path
    if len(line) > 12 and line[0] in '<>ch.' and line[1] in 'fdLDS':
        action = line[:11]
        path = line[12:] if len(line) > 12 else ''
        kind = line[1]
    else:
        # plain path (first backup)
        path = line
        action = '>f+++++++++'
        kind = 'f'

    if not path or path.startswith('.changes'):
        continue

    parts = Path(path).parts
    top_dir = parts[0] if parts else '.'

    if '*deleting' in action:
        changes['deleted'].append(path)
        dir_counts[top_dir]['deleted'] += 1
    elif action[0] == '>' or '+' in action:
        changes['added'].append(path)
        dir_counts[top_dir]['added'] += 1
        fpath = os.path.join(snapshot_dir, path)
        if os.path.isfile(fpath):
            try:
                dir_counts[top_dir]['bytes'] += os.path.getsize(fpath)
            except OSError:
                pass
    else:
        changes['modified'].append(path)
        dir_counts[top_dir]['modified'] += 1
        fpath = os.path.join(snapshot_dir, path)
        if os.path.isfile(fpath):
            try:
                dir_counts[top_dir]['bytes'] += os.path.getsize(fpath)
            except OSError:
                pass

summary = {
    'total_added': len(changes['added']),
    'total_modified': len(changes['modified']),
    'total_deleted': len(changes['deleted']),
    'total_changed': len(changes['added']) + len(changes['modified']) + len(changes['deleted']),
    'directories': dict(dir_counts),
}
json.dump(summary, open(os.path.join(snapshot_dir, '.changes.json'), 'w'), indent=2)
" "$SNAPSHOT" "$SNAPSHOT/.changes.txt" 2>/dev/null
fi

# Disable trap after successful rsync (don't clean up on exit anymore)
trap - TERM INT

# Update latest symlink only if snapshot has content
if [ -d "$SNAPSHOT" ] && [ "$(find "$SNAPSHOT" -maxdepth 1 -not -name '.*' | head -2)" ]; then
    rm -f "$LATEST"
    ln -s "$SNAPSHOT" "$LATEST"
else
    echo "$(date): WARNING - Snapshot $SNAPSHOT is empty, not updating latest symlink" >> "$LOG"
    rmdir "$SNAPSHOT" 2>/dev/null
fi

# Apply retention policy.
# Pruning is keyed off each snapshot's NAME date (not directory mtime, which
# rsync/retention churn keeps bumping). Before removing a tree we force it
# writable: rsync -a preserves read-only source modes, and read-only dirs were
# previously blocking deletion (causing snapshots to accumulate forever).
python3 -c "
import json, sys, os, re, shutil, stat
from datetime import datetime
from pathlib import Path

dst, cfg_file = sys.argv[1], sys.argv[2]
try:
    cfg = json.load(open(cfg_file))
except Exception:
    cfg = {}
pinned = set(cfg.get('pinned_snapshots', []))
ret = cfg.get('retention', {})
mode = ret.get('mode', 'simple')
keep_days = int(ret.get('keep_days', 30))
t = ret.get('tiered', {})
all_d = int(t.get('all_days', 7))
weekly_d = int(t.get('weekly_days', 30))
monthly_d = int(t.get('monthly_days', 365))
pat = re.compile(r'^(pre-restore-)?\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}$')
now = datetime.now()

def force_rm(path):
    # Make the whole tree writable so rmtree can remove read-only entries.
    for root, dirs, files in os.walk(path):
        for name in [root] + [os.path.join(root, d) for d in dirs]:
            try:
                os.chmod(name, os.stat(name).st_mode | stat.S_IWUSR | stat.S_IXUSR)
            except OSError:
                pass
    def onerror(func, p, exc):
        try:
            os.chmod(p, stat.S_IRWXU)
            func(p)
        except OSError:
            pass
    shutil.rmtree(str(path), onerror=onerror)

for d in sorted(Path(dst).iterdir()):
    if not d.is_dir() or not pat.match(d.name): continue
    if d.name in pinned: continue
    name = d.name.replace('pre-restore-', '')
    try:
        dt = datetime.strptime(name, '%Y-%m-%d_%H-%M-%S')
    except ValueError:
        continue
    age = (now - dt).days
    if mode == 'tiered':
        if age <= all_d: continue
        if age <= weekly_d:
            if dt.weekday() == 6: continue   # keep Sundays
        elif age <= monthly_d:
            if dt.day == 1: continue         # keep 1st of month
        # older than monthly -> delete
    else:
        if age <= keep_days: continue
    force_rm(d)
" "$BACKUP_DST" "$EXCLUDE_FILE" 2>/dev/null

if [ "$RSYNC_EXIT" -eq 0 ]; then
    echo "$(date): Backup completed -> $SNAPSHOT" >> "$LOG"
else
    echo "$(date): Backup finished with warnings (exit $RSYNC_EXIT) -> $SNAPSHOT" >> "$LOG"
    # Send failure notification via the shared helper (same logic as the portal).
    python3 "$SCRIPT_DIR/notify.py" "$EXCLUDE_FILE" "Backup Failed" \
        "Backup exited with code $RSYNC_EXIT." 2>/dev/null
fi

exit "$RSYNC_EXIT"
