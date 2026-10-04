#!/bin/bash
# Named-volume backup (Phase-0 fix P0-2, 2026-06-29).
#
# The nightly rsync backup (backup.sh) copies /home/adam/projects/ — but Docker NAMED
# volumes live under /var/lib/docker/volumes and are therefore NOT captured. This script
# dumps the critical named-volume databases into the backed-up projects tree as tarballs,
# so the nightly rsync then carries them off-box. Run it BEFORE the 2 AM backup.
#
# Usage: ./backup-volumes.sh            (writes latest dumps, overwriting in place)
set -uo pipefail   # not -e: a failed volume must not skip the verification below

DEST="/home/adam/projects/hcls-ai-factory/backups/volume-dumps"
mkdir -p "$DEST"

# Critical named volumes with no other protection (databases / metadata stores).
# Format: "<docker-volume-name>"
VOLUMES=(
  "rag-chat-pipeline_milvus_data"   # HCLS vector DB + embedded-etcd metadata (the demo RAG store)
  "monitoring_grafana_data"         # Grafana dashboards/history
  "monitoring_prometheus_data"      # Prometheus TSDB (metrics history)
  "docker_etcd-data"                # dgx-spark trio etcd (present even if trio not running)
  "docker_milvus-data"              # dgx-spark trio Milvus
  "docker_minio-data"               # dgx-spark trio MinIO
)
# Missing volumes are skipped automatically (docker volume inspect guard below).

ts() { date '+%Y-%m-%d %H:%M:%S'; }

for vol in "${VOLUMES[@]}"; do
  if ! docker volume inspect "$vol" >/dev/null 2>&1; then
    echo "[$(ts)] SKIP $vol (volume not present)"; continue
  fi
  out="$DEST/${vol}.tar.gz"
  echo "[$(ts)] dumping $vol -> $out"
  # Read-only mount; tar via a throwaway alpine container. Atomic-ish: write to .tmp then mv.
  if docker run --rm -v "${vol}:/v:ro" -v "${DEST}:/out" alpine \
       sh -c "tar czf /out/${vol}.tar.gz.tmp -C /v . && mv /out/${vol}.tar.gz.tmp /out/${vol}.tar.gz"
  then
    echo "[$(ts)] done $vol ($(du -h "$out" 2>/dev/null | cut -f1))"
  else
    echo "[$(ts)] ERROR: dump failed for $vol (continuing so the rest still run)"
    rm -f "$DEST/${vol}.tar.gz.tmp"
  fi
done

# VERIFY — a job that runs, exits 0 and writes nothing is the failure mode that hid here
# for months. Count real output and fail loudly if a dump is missing or implausibly small.
written=0; missing=0
for vol in "${VOLUMES[@]}"; do
  docker volume inspect "$vol" >/dev/null 2>&1 || continue
  f="$DEST/${vol}.tar.gz"
  if [ -s "$f" ] && [ "$(stat -c %s "$f")" -gt 1024 ]; then
    written=$((written+1))
  else
    echo "[$(ts)] ERROR: expected dump missing or too small: $f"; missing=$((missing+1))
  fi
done
echo "[$(ts)] volume dumps written to $DEST ($written ok, $missing missing)"
if [ "$written" -eq 0 ] || [ "$missing" -gt 0 ]; then
  echo "[$(ts)] VOLUME BACKUP FAILED - $missing dump(s) missing, $written written"
  exit 1
fi
echo "[$(ts)] volume dumps verified (picked up by the nightly rsync backup)"
