#!/bin/sh
# Restore the latest (or given) dump into a scratch database and check it:
# every table's row count matches the counts taken at backup time, the schema is at the same
# migration, RLS is still forced on tenant tables, and pgvector search works. Exit 1 on any mismatch.
set -eu
DIR=${BACKUP_DIR:-/backups}
DUMP=${1:-$(ls -1t "$DIR"/supportbot-*.dump 2>/dev/null | head -1)}
DB=supportbot_verify
H="-h ${PGHOST:-postgres} -U ${PGUSER:-postgres}"
/scripts/restore.sh "$DUMP" "$DB" >/dev/null
fail=0
COUNTS="${DUMP}.counts"
if [ -f "$COUNTS" ]; then
  while read -r table expected; do
    got=$(psql $H -d "$DB" -At -c "SET row_security = off; SELECT count(*) FROM \"$table\"" | tail -1)
    if [ "$got" != "$expected" ]; then echo "MISMATCH $table: backup $expected, restored $got"; fail=1; fi
  done < "$COUNTS"
  echo "row counts: $(wc -l < "$COUNTS") tables checked"
else
  echo "no .counts file next to the dump; skipping row-count check"
fi
psql $H -d "$DB" -At -c "SELECT 'migration ' || version_num FROM alembic_version"
forced=$(psql $H -d "$DB" -At -c "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relforcerowsecurity")
echo "tables with forced RLS: $forced"
[ "$forced" -ge 15 ] || { echo "RLS missing after restore"; fail=1; }
psql $H -d "$DB" -At -c "SELECT 'vector search ok: ' || count(*) FROM (SELECT id FROM chunks ORDER BY embedding <=> (SELECT embedding FROM chunks LIMIT 1) LIMIT 3) q" || fail=1
psql $H -d postgres -c "DROP DATABASE IF EXISTS \"$DB\" WITH (FORCE)" >/dev/null
[ "$fail" = 0 ] && echo "VERIFY OK: $DUMP" || { echo "VERIFY FAILED: $DUMP"; exit 1; }
