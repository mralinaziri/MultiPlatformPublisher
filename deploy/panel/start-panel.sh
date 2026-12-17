#!/usr/bin/env bash
# Start MPP inside a Pterodactyl-style panel (no SSH, no systemd).
#
# Panel Startup Command:
#     bash deploy/panel/start-panel.sh
# (or "bash app/deploy/panel/start-panel.sh" if the archive was unarchived
#  into an "app/" folder by the file manager).
#
# What it does on every start:
#   1. finds Python 3.11+ (system python3, the local .venv, or installs a
#      local Python with the standalone `uv` tool when the image has none);
#   2. installs the slim runtime requirements into .venv (no pip cache,
#      no yt-dlp / PySide6 / tests / docs, so the 1 GB disk stays safe);
#   3. switches settings.toml to direct mode (no proxy) - the server is
#      outside Iran and has no local 127.0.0.1:10808 listener;
#   4. checks that .env has MPP_MASTER_KEY;
#   5. runs the engine in the foreground so the panel console shows the log
#      and restarts it when the process exits.
#
# Environment switches (optional):
#   MPP_PANEL_MODE=direct|keep   keep = do not rewrite settings.toml
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$APP_DIR"

REQ="$APP_DIR/deploy/panel/requirements.txt"
MODE="${MPP_PANEL_MODE:-direct}"
VENV="$APP_DIR/.venv"
UV=""
PY=""

log() { printf '[start-panel] %s\n' "$*"; }

find_system_python() {
    local candidate
    for candidate in python3.12 python3.11 python3; do
        if command -v "$candidate" >/dev/null 2>&1 && \
           "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
            command -v "$candidate"
            return 0
        fi
    done
    return 1
}

find_uv() {
    if command -v uv >/dev/null 2>&1; then
        command -v uv
        return 0
    fi
    if [[ -x "$APP_DIR/.tools/bin/uv" ]]; then
        echo "$APP_DIR/.tools/bin/uv"
        return 0
    fi
    return 1
}

install_uv() {
    mkdir -p "$APP_DIR/.tools/bin"
    if ! command -v curl >/dev/null 2>&1; then
        log "ERROR: Python 3.11+ is missing and curl is not available to install uv."
        log "ACTION: set the panel server image/egg to Python 3.11 or 3.12, then restart."
        log "        Or upload a static uv binary to $APP_DIR/.tools/bin/uv."
        exit 1
    fi
    log "no Python 3.11+ found (image may be Node-only); installing local uv + Python 3.12"
    if ! curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$APP_DIR/.tools/bin" sh; then
        log "ERROR: could not download uv (no outbound HTTPS?)."
        log "ACTION: set the panel server image/egg to Python 3.11 or 3.12."
        exit 1
    fi
}

# --- 1) Python -------------------------------------------------------------
if [[ -x "$VENV/bin/python" ]] && \
   "$VENV/bin/python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    PY="$VENV/bin/python"
elif SYSTEM_PY="$(find_system_python)"; then
    log "system $( "$SYSTEM_PY" --version ) found"
    if "$SYSTEM_PY" -m venv "$VENV" 2>/dev/null; then
        PY="$VENV/bin/python"
    else
        log "python3-venv module is missing; using uv instead"
    fi
fi

if [[ -z "$PY" ]]; then
    if ! UV="$(find_uv)"; then
        install_uv
        UV="$APP_DIR/.tools/bin/uv"
    fi
    if ! "$UV" venv --python 3.12 "$VENV"; then
        log "ERROR: could not create a Python 3.12 virtualenv with uv"
        exit 1
    fi
    PY="$VENV/bin/python"
fi
if UV="$(find_uv)"; then :; else UV=""; fi

FREE_MB="$(df -Pm "$APP_DIR" 2>/dev/null | awk 'NR==2 {print $4}' || true)"
if [[ -n "${FREE_MB:-}" && "$FREE_MB" -lt 150 ]]; then
    log "WARNING: only ${FREE_MB} MB free on disk; MPP needs about 150 MB (venv + database)."
fi

# --- 2) Dependencies -------------------------------------------------------
REQ_STAMP="$VENV/.mpp-requirements.sha"
REQ_HASH="$("$PY" -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$REQ")"
if [[ ! -f "$REQ_STAMP" || "$(cat "$REQ_STAMP")" != "$REQ_HASH" ]]; then
    log "installing runtime dependencies (about 70 MB, one time)"
    if [[ -n "$UV" ]]; then
        "$UV" pip install --python "$PY" --no-cache -r "$REQ"
    else
        "$PY" -m pip install --no-cache-dir -q -r "$REQ"
    fi
    echo "$REQ_HASH" > "$REQ_STAMP"
fi

# --- 3) Configuration: direct mode, no Windows tunnel ----------------------
if [[ ! -f "$APP_DIR/config/settings.toml" ]]; then
    cp "$APP_DIR/config/settings.example.toml" "$APP_DIR/config/settings.toml"
    log "created config/settings.toml from the example"
fi
if [[ "$MODE" == "direct" ]]; then
    "$PY" "$APP_DIR/deploy/linux/prepare_settings.py" "$APP_DIR/config/settings.toml" >/dev/null
    log "settings: direct mode (proxy off)"
fi
if [[ -f "$APP_DIR/.env" ]]; then
    chmod 600 "$APP_DIR/.env" 2>/dev/null || true
fi
chmod 600 "$APP_DIR/config/settings.toml" 2>/dev/null || true

# --- 4) Master key ---------------------------------------------------------
if [[ ! -f "$APP_DIR/.env" ]]; then
    log "ERROR: $APP_DIR/.env is missing"
    log "Copy deploy/linux/mpp.env.example to .env and fill MPP_CLOUD_URL,"
    log "MPP_ENGINE_SECRET and MPP_CLOUD_ADMIN_TOKEN (the panel bundle usually ships it)."
    exit 1
fi
if ! grep -q '^MPP_MASTER_KEY=.\+' "$APP_DIR/.env"; then
    ESCROW="$APP_DIR/mpp-key-escrow.json"
    if [[ -f "$ESCROW" ]]; then
        log "importing the master key from mpp-key-escrow.json"
        if "$PY" "$APP_DIR/deploy/linux/import-key.py" "$ESCROW" "$APP_DIR/.env"; then
            log "key imported; delete mpp-key-escrow.json from the panel files now"
        else
            log "key import failed. If the console cannot ask for the passphrase,"
            log "set MPP_ESCROW_PASSPHRASE as a temporary panel variable, start once, then remove it."
            exit 1
        fi
    fi
fi
if ! grep -q '^MPP_MASTER_KEY=.\+' "$APP_DIR/.env"; then
    log "ERROR: MPP_MASTER_KEY is missing in $APP_DIR/.env"
    log "On Windows:  mpp.exe key-export mpp-key-escrow.json"
    log "Upload the escrow file into $APP_DIR and start again (auto-import), or run:"
    log "  .venv/bin/python deploy/linux/import-key.py mpp-key-escrow.json .env"
    exit 1
fi

# --- 5) Engine -------------------------------------------------------------
export MPP_ROOT="$APP_DIR"
export PYTHONUNBUFFERED=1
log "starting MPP engine in $APP_DIR (single instance lock: data/mpp.lock)"
exec "$PY" -m mpp run --confirm-live
