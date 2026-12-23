#!/bin/sh
# One backup: database (pg_dump custom format) + knowledge uploads (tar.gz), with checksums.
# Runs in the `backup` service (see docker-compose.yml); also usable by hand:
#   docker compose exec backup /scripts/backup.sh
set -eu
DIR=${BACKUP_DIR:-/backups}
KEEP_DAYS=${BACKUP_KEEP_DAYS:-14}
STAMP=$(date -u +%Y%m%d-%H%M%S)
mkdir -p "$DIR"
DUMP="$DIR/supportbot-$STAMP.dump"
pg_dump -h "${PGHOST:-postgres}" -U "${PGUSER:-postgres}" -d "${PGDATABASE:-supportbot}" -Fc -Z 6 -f "$DUMP.part"
mv "$DUMP.part" "$DUMP"
# Row counts of every table at backup time (used by verify.sh). Superusers bypass RLS.
psql -h "${PGHOST:-postgres}" -U "${PGUSER:-postgres}" -d "${PGDATABASE:-supportbot}" -At -c "
  SELECT 'SELECT ''' || tablename || ''', count(*) FROM ' || quote_ident(tablename) || ';' FROM pg_tables WHERE schemaname = 'public' ORDER BY 1" \
  | psql -h "${PGHOST:-postgres}" -U "${PGUSER:-postgres}" -d "${PGDATABASE:-supportbot}" -At -F ' ' > "$DUMP.counts"
if [ -d /data/uploads ]; then
  tar -czf "$DIR/uploads-$STAMP.tar.gz" -C /data uploads
fi
( cd "$DIR" && sha256sum "supportbot-$STAMP.dump" $( [ -f "uploads-$STAMP.tar.gz" ] && echo "uploads-$STAMP.tar.gz" ) > "supportbot-$STAMP.sha256" )
find "$DIR" -maxdepth 1 -type f \( -name 'supportbot-*' -o -name 'uploads-*' \) -mtime +"$KEEP_DAYS" -delete
echo "backup ok: $DUMP ($(du -h "$DUMP" | cut -f1))"
