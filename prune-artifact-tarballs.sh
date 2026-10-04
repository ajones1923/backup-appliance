#!/bin/bash
# Prune MAF artifact tarballs (added 2026-08-22).
#
# WHY THE SAFEGUARDS
#   A naive "keep the newest" prune selected a tarball that was still being WRITTEN by the
#   nightly job and put the last complete one on the delete list. So this script refuses to
#   consider any file that is still growing or was touched recently, and verifies that every
#   file it intends to KEEP is a readable archive before it deletes anything.
#
# Deletes nothing unless --apply is passed.
set -uo pipefail
BASE="/home/adam/projects/marketing-assistant/data/backups"
KEEP_DAILY=2          # newest two complete dailies
KEEP_WEEKLY=1
QUIET_SECS=900        # ignore anything modified in the last 15 minutes
APPLY=0; [ "${1:-}" = "--apply" ] && APPLY=1
ts(){ date '+%Y-%m-%d %H:%M:%S'; }
cd "$BASE" || exit 1

is_settled(){ # not recently modified, and not growing
  local f="$1"
  local age=$(( $(date +%s) - $(stat -c %Y "$f") ))
  [ "$age" -lt "$QUIET_SECS" ] && { echo "    SKIP (modified ${age}s ago, may be in progress): $f"; return 1; }
  local a=$(stat -c %s "$f"); sleep 3; local b=$(stat -c %s "$f")
  [ "$a" != "$b" ] && { echo "    SKIP (still growing): $f"; return 1; }
  return 0
}

DELETE=()
for spec in "daily:$KEEP_DAILY" "weekly:$KEEP_WEEKLY"; do
  sub="${spec%%:*}"; keep="${spec##*:}"
  [ -d "$sub" ] || continue
  mapfile -t all < <(ls -t "$sub"/artifacts_*.tar.gz 2>/dev/null)
  settled=()
  for f in "${all[@]}"; do is_settled "$f" && settled+=("$f"); done
  echo "[$(ts)] $sub: ${#all[@]} files, ${#settled[@]} settled, keeping newest $keep"
  # every keeper must be a readable archive, or we do not delete anything in this tier
  ok=1
  for ((i=0;i<keep && i<${#settled[@]};i++)); do
    if tar tzf "${settled[$i]}" >/dev/null 2>&1; then
      echo "    KEEP (verified): ${settled[$i]}"
    else
      echo "    ERROR: intended keeper is not a readable archive: ${settled[$i]}"; ok=0
    fi
  done
  [ "$ok" = "1" ] || { echo "[$(ts)] refusing to prune $sub — no verified keeper"; continue; }
  for ((i=keep;i<${#settled[@]};i++)); do DELETE+=("${settled[$i]}"); done
done

tot=0
echo; echo "[$(ts)] candidates for deletion:"
for f in "${DELETE[@]:-}"; do
  [ -n "$f" ] || continue
  sz=$(stat -c %s "$f"); tot=$((tot+sz))
  printf '    %-52s %6.1f GB\n' "$f" "$(echo "$sz" | awk '{print $1/1073741824}')"
done
printf '[%s] total: %.0f GB across %d files\n' "$(ts)" "$(echo $tot | awk '{print $1/1073741824}')" "${#DELETE[@]}"

[ "${#DELETE[@]}" -eq 0 ] && { echo "[$(ts)] nothing to do"; exit 0; }
[ "$APPLY" = "0" ] && { echo "[$(ts)] DRY RUN — pass --apply to delete"; exit 0; }

# the tree is root-owned, so delete from inside a throwaway root container
printf '%s\n' "${DELETE[@]}" > /tmp/prune_list.txt
docker run --rm -v "$BASE:/b" -v /tmp/prune_list.txt:/list.txt:ro alpine \
  sh -c 'while read -r f; do rm -vf "/b/$f"; done < /list.txt'
echo "[$(ts)] prune complete"
