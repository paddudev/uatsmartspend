#!/usr/bin/env bash
# Nightly PostgreSQL backup. Run as the postgres user, e.g. in /etc/cron.d/smartspend-backup:
#   0 2 * * * postgres /opt/smartspend/deploy/backup-db.sh
# Restore: pg_restore --no-owner --clean -d smartspend /var/backups/smartspend/<file>.dump
set -euo pipefail

DB="${DB_NAME:-smartspend}"
DIR="${BACKUP_DIR:-/var/backups/smartspend}"
KEEP_DAYS="${KEEP_DAYS:-14}"

mkdir -p "$DIR"
file="$DIR/${DB}_$(date +%Y%m%d_%H%M).dump"
pg_dump -Fc "$DB" > "$file.tmp"
mv "$file.tmp" "$file"
find "$DIR" -name "${DB}_*.dump" -mtime +"$KEEP_DAYS" -delete
echo "Backup written: $file"
