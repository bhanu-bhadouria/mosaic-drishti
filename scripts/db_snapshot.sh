#!/usr/bin/env bash
# Snapshot the app database into backups/ (pg_dump custom format) and keep the
# newest $SNAPSHOT_KEEP (default 5). Run by `make ingest` before every ingest.
# Usage: scripts/db_snapshot.sh [label]
# pg_dump runs inside the db container, which already has the credentials, so
# no password passes through this shell.
set -euo pipefail
cd "$(dirname "$0")/.."

DIR=backups
KEEP=${SNAPSHOT_KEEP:-5}
mkdir -p "$DIR"
name="$DIR/mosaic_drishti_$(date -u +%Y%m%dT%H%M%SZ)${1:+_$1}.dump"

docker compose exec -T db sh -c \
  'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner' \
  > "$name.partial"
# A dump that pg_restore can't read is no backup: fail before rotating
docker compose exec -T db pg_restore --list < "$name.partial" > /dev/null
mv "$name.partial" "$name"
echo "snapshot: $name ($(du -h "$name" | cut -f1))"

ls -1t "$DIR"/mosaic_drishti_*.dump | tail -n +$((KEEP + 1)) | while read -r old; do
  rm -- "$old"
  echo "removed old snapshot: $old"
done
