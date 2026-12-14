#!/bin/bash
# DR drill (Phase-1 P1-6, 2026-06-29) — verify backups are actually RESTORABLE, non-destructively.
#
# The reliability guide's honest gap: there was no tested DR drill, and dead-box recovery is manual.
# This proves the two recovery layers work without touching production:
#   1. the nightly rsync snapshot of /home/adam/projects exists and is fresh
#   2. each named-volume dump (P0-2) extracts cleanly and contains the expected DB structure
# It restores into a SCRATCH dir only — it never writes to a live volume or the live tree.
#
# Usage: ./dr-drill.sh           (verify; exit 0 = all good, non-zero = a check failed)
set -uo pipefail

DUMP_DIR="/home/adam/projects/hcls-ai-factory/backups/volume-dumps"
SNAP_ROOT="/mnt/external/dgx1-backup"
SCRATCH="$(mktemp -d /tmp/dr-drill.XXXXXX)"
FAIL=0
ok(){ printf '  \033[0;32m[OK]\033[0m   %s\n' "$1"; }
bad(){ printf '  \033[0;31m[FAIL]\033[0m %s\n' "$1"; FAIL=1; }
trap 'rm -rf "$SCRATCH"' EXIT

echo "== DR drill =="

# 0) The backup dir must be on the EXTERNAL drive, not a fallback dir on root --
if mountpoint -q "$SNAP_ROOT"; then
  ok "backup target on its own mount: $SNAP_ROOT ($(df -h --output=size "$SNAP_ROOT" | tail -1 | tr -d ' ') drive)"
else
  bad "$SNAP_ROOT is NOT a separate mount — backups may be landing on the root disk (no off-disk copy)"
fi

# 1) Nightly snapshot freshness — sort by the timestamped NAME (hard-link mtimes lie) -
LATEST=$(ls -1d "$SNAP_ROOT"/20*/ 2>/dev/null | sort | tail -1)   # timestamped dirs only (skip lost+found)
if [ -n "${LATEST:-}" ]; then
  bn=$(basename "$LATEST")                       # e.g. 2026-06-29_02-00-01
  dpart=${bn%_*}; tpart=${bn#*_}; tpart=${tpart//-/:}
  snap_epoch=$(date -d "$dpart $tpart" +%s 2>/dev/null || echo 0)
  age_h=$(( ( $(date +%s) - snap_epoch ) / 3600 ))
  if [ "$snap_epoch" -gt 0 ] && [ "$age_h" -le 30 ]; then ok "nightly snapshot fresh (${age_h}h): $bn"
  else bad "nightly snapshot STALE (${age_h}h): $bn"; fi
else
  bad "no nightly snapshot found under $SNAP_ROOT"
fi

# 1b) Every storage tier made it into the newest snapshot ----------------------
if [ -n "${LATEST:-}" ] && [ -f "$LATEST/.layout.json" ]; then
  while IFS=$'\t' read -r tier status src; do
    if [ "$status" = "ok" ] && [ -n "$(ls -A "$LATEST/$tier" 2>/dev/null | head -1)" ]; then
      ok "tier $tier captured in $(basename "$LATEST") (from $src)"
    else
      bad "tier $tier is '$status' in $(basename "$LATEST") (from $src)"
    fi
  done < <(python3 -c "
import json, sys
for k, v in json.load(open(sys.argv[1]))['tiers'].items():
    print(f\"{k}\t{v.get('status')}\t{v.get('path')}\")" "$LATEST/.layout.json")
  mem="$LATEST/platinum/.claude/projects/-home-adam/memory"
  if ls "$mem"/*.md >/dev/null 2>&1; then ok "Claude memory present ($(ls "$mem"/*.md | wc -l) files)"
  else bad "Claude memory missing from $(basename "$LATEST")/platinum"; fi
elif [ -n "${LATEST:-}" ]; then
  bad "$(basename "$LATEST") has no .layout.json (pre-tier snapshot: Platinum/Gold not covered)"
fi

# 2) Named-volume dumps restore + validate (non-destructive) -------------------
verify_dump() { # <tarball> <relative-path-that-must-exist> <label>
  local tar="$1" must="$2" label="$3" dest="$SCRATCH/$(basename "$1" .tar.gz)"
  [ -f "$tar" ] || { bad "$label: dump missing ($tar)"; return; }
  mkdir -p "$dest"
  if tar xzf "$tar" -C "$dest" 2>/dev/null && [ -e "$dest/$must" ]; then
    ok "$label: restores cleanly, '$must' present ($(du -h "$tar" | cut -f1))"
  else
    bad "$label: extract failed or '$must' missing"
  fi
}
verify_dump "$DUMP_DIR/rag-chat-pipeline_milvus_data.tar.gz" "etcd/member" "HCLS Milvus volume"
verify_dump "$DUMP_DIR/monitoring_grafana_data.tar.gz"       "grafana.db"   "Grafana volume"

# 3) Dead-box recovery runbook (documented, for the manual path) ---------------
cat <<'RUNBOOK'

== Dead-Spark recovery runbook (manual) ==
  1. Reinstall OS + Docker on replacement hardware.
  2. Restore the tiers from the Silver drive (Seagate 8 TB HDD):
        rsync -a <silver>/<latest>/platinum/  /home/adam/
        rsync -a <silver>/<latest>/gold/      /mnt/external/micron-x10/   # Micron X10 mounted first
        crontab <silver>/<latest>/_system/crontab.txt
  3. Recreate infra:     (rag-chat) docker compose up -d milvus   # embedEtcd.yaml fix is in the tree
  4. Restore named-volume DBs from the dumps in hcls-ai-factory/backups/volume-dumps/:
        docker volume create rag-chat-pipeline_milvus_data
        docker run --rm -v rag-chat-pipeline_milvus_data:/v -v <dumpdir>:/in alpine \
            sh -c 'cd /v && tar xzf /in/rag-chat-pipeline_milvus_data.tar.gz'
     (repeat for monitoring_grafana_data)
  5. startup.sh --full   # verify N/TOTAL checks pass
RUNBOOK

echo ""
[ "$FAIL" -eq 0 ] && echo "== DR drill PASSED ==" || echo "== DR drill FOUND ISSUES =="
exit $FAIL
