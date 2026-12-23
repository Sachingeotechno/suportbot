#!/bin/sh
# Backup service entrypoint: first backup shortly after start, then every BACKUP_INTERVAL_HOURS.
set -u
sleep "${BACKUP_FIRST_DELAY_S:-60}"
while true; do
  /scripts/backup.sh || echo "backup FAILED" >&2
  sleep $(( ${BACKUP_INTERVAL_HOURS:-24} * 3600 ))
done
