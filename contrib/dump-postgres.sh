#!/bin/bash
# Dump a PostgreSQL database running in a Docker container, before the nightly backup.
# Custom format (pg_dump -Fc): restore with  pg_restore -d <db> --clean <file>
set -euo pipefail
CONTAINER="${CONTAINER:-my-postgres-1}"      # docker ps name
DB="${DB:-postgres}"
DB_USER="${DB_USER:-postgres}"
OUT="${OUT:-$HOME/projects/myapp/data/backups}"   # must be inside a backed-up tier
KEEP="${KEEP:-7}"                            # dumps to keep

mkdir -p "$OUT"
f="$OUT/${DB}_$(date +%Y%m%d_%H%M%S).dump"
docker exec "$CONTAINER" pg_dump -U "$DB_USER" -Fc "$DB" > "$f.tmp"
[ -s "$f.tmp" ] || { echo "$(date): ERROR empty dump of $DB"; rm -f "$f.tmp"; exit 1; }
mv "$f.tmp" "$f"
ls -1t "$OUT/${DB}"_*.dump | tail -n +$((KEEP + 1)) | xargs -r rm -f
echo "$(date): dumped $DB -> $f ($(du -h "$f" | cut -f1))"
