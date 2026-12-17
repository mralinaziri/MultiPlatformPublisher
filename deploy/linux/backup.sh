#!/usr/bin/env bash
# Daily backup for the MPP Linux server.
# - Uses the SQLite online backup API (safe while the engine is running).
# - Keeps the config, the master key (MPP_MASTER_KEY in .env) and the tunnel
#   profile next to the database. The archive contains secrets: it is 0600
#   inside a 0700 folder, and a copy belongs on another machine.
set -euo pipefail

APP_DIR="/opt/mpp"
BACKUP_DIR="${MPP_BACKUP_DIR:-/var/backups/mpp}"
KEEP="${MPP_BACKUP_KEEP:-14}"
DB="$APP_DIR/data/mpp.db"
STAMP="$(date +%Y%m%d-%H%M%S)"

umask 077
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

if [[ ! -f "$DB" ]]; then
    echo "mpp-backup: database not found: $DB" >&2
    exit 1
fi
if ! command -v sqlite3 >/dev/null 2>&1; then
    echo "mpp-backup: sqlite3 is not installed" >&2
    exit 1
fi

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

# Consistent copy even while the engine holds WAL pages.
sqlite3 "$DB" ".timeout 5000" ".backup '$STAGE/mpp.db'"
[[ -f "$APP_DIR/.env" ]] && cp -p "$APP_DIR/.env" "$STAGE/env"
[[ -f "$APP_DIR/config/settings.toml" ]] && cp -p "$APP_DIR/config/settings.toml" "$STAGE/settings.toml"
[[ -d "$APP_DIR/config/proxy" ]] && cp -rp "$APP_DIR/config/proxy" "$STAGE/proxy"
[[ -d "$APP_DIR/data/keys" ]] && cp -rp "$APP_DIR/data/keys" "$STAGE/keys"

ARCHIVE="$BACKUP_DIR/mpp-$STAMP.tar.gz"
tar -czf "$ARCHIVE" -C "$STAGE" .
chmod 600 "$ARCHIVE"

# Keep the newest $KEEP archives.
find "$BACKUP_DIR" -maxdepth 1 -type f -name 'mpp-*.tar.gz' -printf '%T@ %p\n' \
    | sort -nr | awk -v keep="$KEEP" 'NR > keep {print $2}' \
    | while read -r old; do rm -f -- "$old"; done

echo "mpp-backup: wrote $ARCHIVE"
