#!/bin/sh
# Restore a dump into a database (default: a NEW database `supportbot_restore`, live data untouched).
#   docker compose exec backup /scripts/restore.sh                       # latest dump -> supportbot_restore
#   docker compose exec backup /scripts/restore.sh /backups/supportbot-20261208-120000.dump supportbot_restore
# To replace the live database: stop api/worker, restore into `supportbot` with FORCE=1, start them again
# (see README "Hardening (phase 6)" → Backups).
set -eu
DIR=${BACKUP_DIR:-/backups}
DUMP=${1:-$(ls -1t "$DIR"/supportbot-*.dump 2>/dev/null | head -1)}
TARGET=${2:-supportbot_restore}
[ -n "$DUMP" ] && [ -f "$DUMP" ] || { echo "no dump found" >&2; exit 1; }
SUM="${DUMP%.dump}.sha256"
if [ -f "$SUM" ]; then ( cd "$(dirname "$DUMP")" && grep "$(basename "$DUMP")" "$(basename "$SUM")" | sha256sum -c - ); fi
H="-h ${PGHOST:-postgres} -U ${PGUSER:-postgres}"
if [ "$TARGET" = "${PGDATABASE:-supportbot}" ] && [ "${FORCE:-0}" != "1" ]; then
  echo "refusing to overwrite the live database without FORCE=1 (stop api and worker first)" >&2; exit 1
fi
psql $H -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS \"$TARGET\" WITH (FORCE)" -c "CREATE DATABASE \"$TARGET\" OWNER ${APP_DB_USER:-supportbot}"
pg_restore $H -d "$TARGET" --exit-on-error "$DUMP"
echo "restored $DUMP into $TARGET"
