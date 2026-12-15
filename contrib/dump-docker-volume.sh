#!/bin/bash
# Archive Docker named volumes into a backed-up folder, before the nightly backup.
# Named volumes live under /var/lib/docker, which no tier covers. Stop the service that
# writes to a volume first if it is a database (or dump it with its own tool instead).
# Restore:  docker volume create <vol> &&
#           docker run --rm -v <vol>:/v -v "$OUT":/in alpine sh -c 'cd /v && tar xzf /in/<vol>.tar.gz'
set -uo pipefail
OUT="${OUT:-$HOME/projects/docker-volume-dumps}"   # must be inside a backed-up tier
VOLUMES=("$@")                                     # volume names as arguments
[ "${#VOLUMES[@]}" -gt 0 ] || { echo "usage: $0 <volume> [<volume> ...]"; exit 2; }
mkdir -p "$OUT"
fail=0
for v in "${VOLUMES[@]}"; do
    docker volume inspect "$v" >/dev/null 2>&1 || { echo "$(date): skip $v (no such volume)"; continue; }
    if docker run --rm -v "$v":/v:ro -v "$OUT":/out alpine sh -c "cd /v && tar czf /out/$v.tar.gz.tmp ." \
       && mv "$OUT/$v.tar.gz.tmp" "$OUT/$v.tar.gz"; then
        echo "$(date): $v -> $OUT/$v.tar.gz ($(du -h "$OUT/$v.tar.gz" | cut -f1))"
    else
        echo "$(date): ERROR archiving $v"; rm -f "$OUT/$v.tar.gz.tmp"; fail=1
    fi
done
exit $fail
