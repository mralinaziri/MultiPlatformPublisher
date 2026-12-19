#!/usr/bin/env bash
# Install MPP on Debian/Ubuntu (Linux server) into /opt/mpp.
#
# Usage:
#   sudo bash deploy/linux/install.sh            # install and enable, do not start
#   sudo bash deploy/linux/install.sh --start    # install and start the service
#
# The project files must already be in /opt/mpp (see docs/DEPLOY_LINUX_FA.md).
# This script installs packages, creates the `mpp` system user, creates the
# virtualenv with the dependencies, installs the systemd service and the daily
# backup timer. It never touches data/, config/ or .env except permissions.
set -euo pipefail

APP_DIR="/opt/mpp"
APP_USER="mpp"
DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
START=0

for arg in "$@"; do
    case "$arg" in
        --start) START=1 ;;
        -h|--help)
            sed -n '2,12p' "${BASH_SOURCE[0]}"
            exit 0
            ;;
        *)
            echo "unknown argument: $arg" >&2
            exit 2
            ;;
    esac
done

if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
    echo "run as root: sudo bash $0" >&2
    exit 1
fi
if ! command -v apt-get >/dev/null 2>&1; then
    echo "this installer targets Debian/Ubuntu (apt-get not found)." >&2
    exit 1
fi
if [[ ! -f "$APP_DIR/pyproject.toml" || ! -f "$APP_DIR/mpp/cli.py" ]]; then
    echo "project files not found in $APP_DIR." >&2
    echo "Extract mpp-server-bundle.tar.gz there first (see docs/DEPLOY_LINUX_FA.md)." >&2
    exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y --no-install-recommends \
    python3 python3-venv python3-pip sqlite3 ca-certificates curl rsync

PYTHON_BIN=""
for candidate in python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
        if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
            PYTHON_BIN="$(command -v "$candidate")"
            break
        fi
    fi
done
if [[ -z "$PYTHON_BIN" ]]; then
    cat >&2 <<'EOF'
Python 3.11 or newer is required.
On Ubuntu 22.04 add the deadsnakes PPA and install python3.11 + python3.11-venv,
or use Ubuntu 24.04 / Debian 12 which ship Python 3.12 / 3.11.
EOF
    exit 1
fi
echo "using $("$PYTHON_BIN" --version) at $PYTHON_BIN"

if ! id -u "$APP_USER" >/dev/null 2>&1; then
    useradd --system --home-dir "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER"
fi

# Dependencies are pinned in requirements.txt. Install them first, then the
# local package without dependency resolution so nothing unpinned is pulled.
"$PYTHON_BIN" -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/python" -m pip install --upgrade pip
"$APP_DIR/.venv/bin/python" -m pip install --no-cache-dir -r "$APP_DIR/requirements.txt"
(
    cd "$APP_DIR"
    "$APP_DIR/.venv/bin/python" -m pip install --no-deps -e .
)

mkdir -p "$APP_DIR/data" "$APP_DIR/data/keys" "$APP_DIR/data/backups" "$APP_DIR/logs"
chown -R "$APP_USER:$APP_USER" "$APP_DIR"
chmod 750 "$APP_DIR"
[[ -f "$APP_DIR/.env" ]] && chmod 600 "$APP_DIR/.env"
[[ -f "$APP_DIR/config/settings.toml" ]] && chmod 600 "$APP_DIR/config/settings.toml"

install -m 0644 "$DEPLOY_DIR/mpp.service" /etc/systemd/system/mpp.service
install -m 0644 "$DEPLOY_DIR/mpp-backup.service" /etc/systemd/system/mpp-backup.service
install -m 0644 "$DEPLOY_DIR/mpp-backup.timer" /etc/systemd/system/mpp-backup.timer
install -m 0755 "$DEPLOY_DIR/backup.sh" /usr/local/bin/mpp-backup.sh
mkdir -p /var/backups/mpp
chmod 700 /var/backups/mpp

systemctl daemon-reload
systemctl enable mpp.service
systemctl enable --now mpp-backup.timer

echo
echo "installed."
if [[ ! -f "$APP_DIR/config/settings.toml" ]]; then
    echo "NEXT: put config/settings.toml in $APP_DIR/config/ (from the migration bundle)."
fi
if [[ ! -f "$APP_DIR/.env" ]] || ! grep -q '^MPP_MASTER_KEY=.\+' "$APP_DIR/.env"; then
    echo "NEXT: put the master key into $APP_DIR/.env (deploy/linux/import-key.py)."
fi
echo "NEXT: edit $APP_DIR/config/settings.toml for server mode (deploy/linux/prepare_settings.py)."
echo "NEXT: test connectivity (deploy/linux/check-network.sh)."
if [[ "$START" -eq 1 ]]; then
    systemctl restart mpp.service
    echo "service started: systemctl status mpp"
else
    echo "NEXT: sudo systemctl start mpp   (or re-run this script with --start)"
fi
