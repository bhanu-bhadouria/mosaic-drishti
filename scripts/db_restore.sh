#!/usr/bin/env bash
# Restore the app database from a snapshot: make restore SNAPSHOT=backups/<file>.dump
# Takes a "pre-restore" snapshot of the current state first, so a restore can
# itself be undone. Runs in one transaction: it fully succeeds or changes nothing.
set -euo pipefail
cd "$(dirname "$0")/.."

SNAPSHOT=${1:-}
if [ -z "$SNAPSHOT" ] || [ ! -f "$SNAPSHOT" ]; then
  echo "usage: make restore SNAPSHOT=backups/<file>.dump (no such file: '$SNAPSHOT')" >&2
  ls -1t backups/*.dump 2>/dev/null | sed 's/^/  /' >&2 || true
  exit 1
fi

# Copy first: the pre-restore snapshot's rotation could remove the original
copy=$(mktemp)
trap 'rm -f "$copy"' EXIT
cp "$SNAPSHOT" "$copy"
docker compose exec -T db pg_restore --list < "$copy" > /dev/null

scripts/db_snapshot.sh pre-restore
docker compose exec -T db sh -c \
  'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --single-transaction' \
  < "$copy"
echo "restored: $SNAPSHOT"
