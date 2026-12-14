#!/bin/bash
# dr-drill.sh: prove the backups can actually be restored, without touching anything live.
#
# Checks, in order:
#   1. the backup drive is its own mounted drive (not a folder on the internal disk)
#   2. the newest snapshot is fresh (default: under 30 hours old; DRILL_MAX_AGE_HOURS)
#   3. it finished (.complete), every tier in it is "ok", and canary folders are not empty
#   4. a random sample of files (DRILL_SAMPLE, default 25) restores into a scratch folder,
#      and each restored file has the same SHA-256 as the backup copy, and as the live file
#      when the live file has not changed since the backup
#   5. no partial snapshot from an interrupted run has been lying around for over a day
#   6. every executable in site/dr-drill.d/ (your own checks, e.g. database dumps restore)
#
# Usage: ./dr-drill.sh          exit 0 = all good, 1 = a check failed
# The scratch folder is deleted at the end. Nothing is written to the live tiers or the backup.
set -uo pipefail

SCRIPT_DIR="$(dirname "$(readlink -f "$0")")"
CONFIG="${BACKUP_CONFIG:-$SCRIPT_DIR/config.json}"
DST="${1:-$(python3 "$SCRIPT_DIR/tiers.py" backup-dst "$CONFIG")}"
MAX_AGE_H="${DRILL_MAX_AGE_HOURS:-30}"
SAMPLE="${DRILL_SAMPLE:-25}"
SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/dr-drill.XXXXXX")"
FAIL=0
ok()   { printf '  \033[0;32m[OK]\033[0m   %s\n' "$1"; }
bad()  { printf '  \033[0;31m[FAIL]\033[0m %s\n' "$1"; FAIL=1; }
note() { printf '  [info] %s\n' "$1"; }
trap 'rm -rf "$SCRATCH"' EXIT
export DRILL_SCRATCH="$SCRATCH" DRILL_DST="$DST"

echo "== DR drill: $DST =="

# 1) backup drive is a separate mount -------------------------------------------------
if [ "${BACKUP_SKIP_MOUNT_CHECK:-0}" = "1" ] || mountpoint -q "$DST"; then
    ok "backup drive mounted at $DST ($(df -h --output=size "$DST" | tail -1 | tr -d ' '))"
else
    bad "$DST is NOT a mounted drive: backups may be landing on the internal disk"
fi

# 2) freshness (by snapshot NAME; hard links make mtimes meaningless) ----------------
LATEST=$(ls -1d "$DST"/20*/ 2>/dev/null | sort | tail -1); LATEST="${LATEST%/}"
if [ -z "$LATEST" ]; then
    bad "no snapshot found in $DST"
    echo; echo "== DR drill FOUND ISSUES =="; exit 1
fi
bn=$(basename "$LATEST"); d=${bn%_*}; t=${bn#*_}
epoch=$(date -d "$d ${t//-/:}" +%s 2>/dev/null || echo 0)
age_h=$(( ($(date +%s) - epoch) / 3600 ))
if [ "$epoch" -gt 0 ] && [ "$age_h" -le "$MAX_AGE_H" ]; then ok "newest snapshot is ${age_h}h old: $bn"
else bad "newest snapshot is ${age_h}h old (limit ${MAX_AGE_H}h): $bn"; fi

# 3) finished, tiers ok, canaries ---------------------------------------------------
if python3 "$SCRIPT_DIR/tiers.py" is-complete "$LATEST"; then ok "$bn finished (.complete)"
else bad "$bn has no completion marker"; fi
if [ -f "$LATEST/.layout.json" ]; then
    while IFS=$'\t' read -r tier status src; do
        if [ "$status" = "ok" ] && [ -n "$(ls -A "$LATEST/$tier" 2>/dev/null | head -1)" ]; then
            ok "tier $tier captured (from $src)"
        else
            bad "tier $tier is '$status' (from $src)"
        fi
    done < <(python3 -c '
import json, sys
for k, v in json.load(open(sys.argv[1]))["tiers"].items():
    print(k, v.get("status"), v.get("path"), sep="\t")' "$LATEST/.layout.json")
fi
while IFS= read -r canary; do
    [ -n "$canary" ] || continue
    if [ -n "$(ls -A "$LATEST/$canary" 2>/dev/null | head -1)" ]; then ok "canary present: $canary"
    else bad "canary missing or empty: $canary"; fi
done < <(python3 "$SCRIPT_DIR/tiers.py" get "$CONFIG" canary_paths)

# 4) restore a random sample and compare checksums ----------------------------------
mapfile -t files < <(find "$LATEST" -mindepth 2 -type f -size -200M -not -path "$LATEST/_system/*" \
                        -readable 2>/dev/null | shuf -n "$SAMPLE" 2>/dev/null)
restored=0; matched_live=0; changed=0
for f in "${files[@]}"; do
    rel="${f#"$LATEST"/}"
    mkdir -p "$SCRATCH/restore/$(dirname "$rel")"
    if ! cp -a "$f" "$SCRATCH/restore/$rel" 2>/dev/null; then bad "could not restore $rel"; continue; fi
    if [ "$(sha256sum < "$f")" != "$(sha256sum < "$SCRATCH/restore/$rel")" ]; then
        bad "restored copy differs from the backup: $rel"; continue
    fi
    restored=$((restored + 1))
    tier="${rel%%/*}"; inner="${rel#*/}"
    src=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["tiers"].get(sys.argv[2],{}).get("path",""))' \
          "$LATEST/.layout.json" "$tier" 2>/dev/null)
    live="$src/$inner"
    if [ -n "$src" ] && [ -f "$live" ]; then
        if [ "$(stat -c '%s %Y' "$f")" = "$(stat -c '%s %Y' "$live")" ]; then
            if [ "$(sha256sum < "$f")" = "$(sha256sum < "$live")" ]; then matched_live=$((matched_live + 1))
            else bad "backup copy differs from an unchanged live file: $rel"; fi
        else
            changed=$((changed + 1))
        fi
    fi
done
[ "${#files[@]}" -gt 0 ] && ok "restored $restored/${#files[@]} sample files intact; $matched_live match the live file, $changed changed since the backup" \
                         || bad "no files found to sample in $bn"

# 5) stale partial snapshots ------------------------------------------------------
stale=$(find "$DST" -maxdepth 1 -name '.inprogress-*' -mmin +1440 2>/dev/null | wc -l)
[ "$stale" -eq 0 ] && ok "no stale partial snapshots" || bad "$stale partial snapshot(s) older than a day; run: python3 retention.py clean $DST $CONFIG"

# 6) site checks ------------------------------------------------------------------
if [ -d "$SCRIPT_DIR/site/dr-drill.d" ]; then
    for hook in "$SCRIPT_DIR"/site/dr-drill.d/*; do
        [ -x "$hook" ] || continue
        echo "-- $(basename "$hook")"
        "$hook" || FAIL=1
    done
fi

echo
[ "$FAIL" -eq 0 ] && echo "== DR drill PASSED ==" || echo "== DR drill FOUND ISSUES =="
exit "$FAIL"
