#!/bin/bash
# Real Milvus backup for the Marketing AI Factory (added 2026-08-22).
#
# WHY THIS EXISTS
#   intel-capture/scripts/backup.sh writes milvus_backup_<date>.json — a 122-byte list of
#   collection NAMES. Its own log says "vector data lives in ../data/milvus — backed up via
#   filesystem", but backup-appliance/config.json EXCLUDES /marketing-assistant/data/milvus
#   (correctly: you cannot rsync a live database consistently). Net effect: the vector store,
#   ~630k embedded chunks, was backed up nowhere.
#
# WHAT THIS DOES
#   MAF's Milvus is standalone with embedded etcd+minio, all state in one bind mount. The only
#   way to get a restorable copy is a cold one, so this stops the container, tars the directory,
#   and starts it again. Downtime is ~1-3 minutes at 01:30, before the 02:00 rsync picks it up.
#
# SAFETY
#   The container is restarted in a trap, so an interrupted or failed run still brings Milvus
#   back. The script fails loudly if the archive is missing or implausibly small.
set -uo pipefail

CONTAINER="intel-capture-milvus-1"
DATA="/home/adam/projects/marketing-assistant/data/milvus"
# data/backups/ is root-owned (written by the containerised backup service), so this script
# - running as adam from cron - cannot create files there; that was the "Cannot write:
# Broken pipe" failure. Use an adam-owned directory inside the rsync'd tree. Deliberately
# not named "milvus", so the /marketing-assistant/data/milvus exclude cannot catch it.
DEST="/home/adam/projects/marketing-assistant/data/vector-backups"
KEEP=3
MIN_BYTES=$((100*1024*1024))   # a real dump is GB-scale; anything under 100 MB is a failure
TS=$(date +%Y%m%d_%H%M%S)
OUT="$DEST/milvus_data_${TS}.tar.gz"
ts(){ date '+%Y-%m-%d %H:%M:%S'; }

started=0
restart_milvus(){
  if [ "$started" = "1" ]; then
    echo "[$(ts)] restarting $CONTAINER"
    docker start "$CONTAINER" >/dev/null 2>&1 || echo "[$(ts)] ERROR: failed to restart $CONTAINER"
  fi
}
trap restart_milvus EXIT INT TERM

docker inspect "$CONTAINER" >/dev/null 2>&1 || { echo "[$(ts)] SKIP: $CONTAINER not present"; exit 0; }
[ -d "$DATA" ] || { echo "[$(ts)] ERROR: $DATA missing"; exit 1; }
mkdir -p "$DEST"

echo "[$(ts)] stopping $CONTAINER for a consistent copy"
docker stop -t 60 "$CONTAINER" >/dev/null || { echo "[$(ts)] ERROR: stop failed"; exit 1; }
started=1

# Milvus writes its embedded etcd/minio state as root, so a host-side tar running as adam
# hits "Permission denied" on ./etcd. Tar inside a throwaway container instead - the same
# approach backup-volumes.sh already uses - so it runs as root and can read everything.
echo "[$(ts)] archiving $DATA -> $OUT (via container, to read root-owned etcd state)"
base=$(basename "$OUT")
docker run --rm -v "$DATA:/v:ro" -v "$DEST:/out" alpine \
  sh -c "tar czf /out/${base}.tmp -C /v . && mv /out/${base}.tmp /out/${base}"
rc=$?

restart_milvus; trap - EXIT INT TERM
sleep 5
if docker ps --format '{{.Names}}' | grep -qx "$CONTAINER"; then
  echo "[$(ts)] $CONTAINER is running again"
else
  echo "[$(ts)] ERROR: $CONTAINER did NOT come back — investigate immediately"
fi

# VERIFY — the whole point. A backup that silently produces nothing is what we are replacing.
if [ "$rc" -ne 0 ] || [ ! -s "$OUT" ]; then
  echo "[$(ts)] MILVUS BACKUP FAILED (tar rc=$rc)"; rm -f "$OUT.tmp"; exit 1
fi
size=$(stat -c %s "$OUT")
if [ "$size" -lt "$MIN_BYTES" ]; then
  echo "[$(ts)] MILVUS BACKUP TOO SMALL: $size bytes (< $MIN_BYTES) — treating as failure"; exit 1
fi
if ! tar tzf "$OUT" >/dev/null 2>&1; then
  echo "[$(ts)] MILVUS BACKUP CORRUPT: archive does not list"; exit 1
fi
echo "[$(ts)] milvus backup OK: $OUT ($(du -h "$OUT" | cut -f1)), archive verified"

ls -t "$DEST"/milvus_data_*.tar.gz 2>/dev/null | tail -n +$((KEEP+1)) | xargs -r rm -v
echo "[$(ts)] done (kept newest $KEEP)"
