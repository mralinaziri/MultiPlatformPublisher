#!/usr/bin/env bash
# Start MPP inside a Python host panel (no SSH, no systemd).
#
# Panel Startup Command:
#     bash deploy/panel/start-panel.sh
# (or "bash app/deploy/panel/start-panel.sh" if the archive was unarchived
#  into an "app/" folder by the file manager).
#
# What it does on every start:
#   1. finds Python 3.11+ (system python3, the local .venv, or installs a
#      local Python with the standalone `uv` tool when the image has none);
#   2. installs the pinned runtime requirements into .venv (no pip cache,
#      no yt-dlp / PySide6 / tests / docs, so a small disk stays safe);
#   3. switches settings.toml to direct mode (no proxy) - the server is
#      outside Iran and has no local 127.0.0.1:10808 listener;
#   4. keeps the database on SQLite inside the stable data directory and
#      ignores any panel-provided external database variables;
#   5. checks MPP_MASTER_KEY (from panel variables, .env, or escrow import);
#   6. runs `mpp serve --confirm-live` under a supervisor loop: the engine,
#      web console and /health stay in one process and it restarts after a
#      crash. SIGTERM/SIGINT stop the child cleanly and end the loop.
#
# Environment switches (optional):
#   MPP_PANEL_MODE=direct|keep   keep = do not rewrite settings.toml
#   MPP_DATA_DIR=/path/data      stable data directory (default: APP_DIR/data)
#   MPP_DB_URL=sqlite:///...     override only with MPP_ALLOW_EXTERNAL_DB=1
#   MPP_WEB_ENABLED=0            disable the web console and /health
#   MPP_WEB_HOST=0.0.0.0         web bind address (default 0.0.0.0)
#   MPP_WEB_PORT=8765            web port (default: PORT or 8765)
#   MPP_WEB_TOKEN=<long secret>  required for a non-loopback web bind
#   MPP_HEAVY_WORK=safe|0|1      safe (default): heavy work runs in one bounded
#                                slot (download max 10 MB / 45s, story max 8 MB /
#                                16 MP / 30s); 0 turns it off; 1 removes the caps
#   MPP_HEAVY_MAX_DOWNLOAD_MB    safe download ceiling (default 10, max 50)
#   MPP_HEAVY_MAX_STORY_MB       safe story file ceiling (default 8)
#   MPP_HEAVY_MAX_CONCURRENT     safe heavy slots (default 1, max 4)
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
    log "installing pinned runtime dependencies (one time)"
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

# --- 4) Stable data directory, SQLite database, web settings ---------------
export MPP_ROOT="$APP_DIR"
export MPP_DATA_DIR="${MPP_DATA_DIR:-$APP_DIR/data}"
mkdir -p "$MPP_DATA_DIR" "$MPP_DATA_DIR/keys" "$MPP_DATA_DIR/backups" "$APP_DIR/logs"
if [[ "${MPP_ALLOW_EXTERNAL_DB:-0}" != "1" ]]; then
    # The application is SQLite-only. A database chosen in the panel (e.g.
    # PostgreSQL) stays unused; never let a panel-injected URL break startup.
    export MPP_DB_URL="sqlite:///$MPP_DATA_DIR/mpp.db"
fi
export PYTHONUNBUFFERED=1
export PYTHONDONTWRITEBYTECODE=1
# Keep glibc malloc and CPU thread pools small; the panel has 512 MB / 35% CPU.
export MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX:-2}"
export MALLOC_TRIM_THRESHOLD_="${MALLOC_TRIM_THRESHOLD_:-131072}"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-1}"
export MKL_NUM_THREADS="${MKL_NUM_THREADS:-1}"
export NUMEXPR_NUM_THREADS="${NUMEXPR_NUM_THREADS:-1}"
export MPP_WEB_MAX_WORKERS="${MPP_WEB_MAX_WORKERS:-6}"
# Bounded logs and backups so a 1 GB disk never fills up over time.
export MPP_LOG_MAX_BYTES="${MPP_LOG_MAX_BYTES:-2000000}"
export MPP_LOG_BACKUP_COUNT="${MPP_LOG_BACKUP_COUNT:-2}"
export MPP_BACKUP_KEEP_DAILY="${MPP_BACKUP_KEEP_DAILY:-2}"
export MPP_BACKUP_KEEP_WEEKLY="${MPP_BACKUP_KEEP_WEEKLY:-1}"
# Safe mode by default on the 512 MB host: one bounded heavy job at a time.
# Larger jobs are refused or handed to the owner PC helper; MPP_HEAVY_WORK=0
# turns heavy work off, MPP_HEAVY_WORK=1 removes the safe caps.
export MPP_HEAVY_WORK="${MPP_HEAVY_WORK:-safe}"
# No core dumps in the 1 GB disk quota.
ulimit -c 0 2>/dev/null || true
export MPP_WEB_ENABLED="${MPP_WEB_ENABLED:-1}"
export MPP_WEB_HOST="${MPP_WEB_HOST:-0.0.0.0}"
export MPP_WEB_PORT="${MPP_WEB_PORT:-${PORT:-${SERVER_PORT:-8765}}}"
if [[ "$MPP_WEB_ENABLED" != "0" ]]; then
    case "$MPP_WEB_HOST" in
        127.0.0.1|localhost|::1) ;;
        *)
            WEB_TOKEN_VALUE="${MPP_WEB_TOKEN:-}"
            if [[ "${#WEB_TOKEN_VALUE}" -lt 16 ]]; then
                log "ERROR: MPP_WEB_TOKEN (at least 16 characters) is required when MPP_WEB_HOST=$MPP_WEB_HOST"
                log "ACTION: set MPP_WEB_TOKEN in the panel Variables, or set MPP_WEB_ENABLED=0."
                exit 1
            fi
            ;;
    esac
fi
log "data: $MPP_DATA_DIR | database: SQLite | web: $MPP_WEB_HOST:$MPP_WEB_PORT"

# --- 5) Master key ---------------------------------------------------------
has_master_key() {
    if [[ -n "${MPP_MASTER_KEY:-}" ]]; then
        return 0
    fi
    [[ -f "$APP_DIR/.env" ]] && grep -q '^MPP_MASTER_KEY=.\+' "$APP_DIR/.env"
}

if ! has_master_key; then
    ESCROW=""
    for candidate in "$APP_DIR/mpp-key-escrow.json" "$APP_DIR/../mpp-key-escrow.json"; do
        if [[ -f "$candidate" ]]; then
            ESCROW="$candidate"
            break
        fi
    done
    if [[ -n "$ESCROW" ]]; then
        if [[ ! -f "$APP_DIR/.env" ]]; then
            cp "$APP_DIR/deploy/linux/mpp.env.example" "$APP_DIR/.env"
            chmod 600 "$APP_DIR/.env" 2>/dev/null || true
        fi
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
if ! has_master_key; then
    log "ERROR: MPP_MASTER_KEY is missing (panel Variables or $APP_DIR/.env)"
    log "On Windows:  mpp.exe key-export mpp-key-escrow.json"
    log "Upload the escrow file into $APP_DIR and start again (auto-import), or set"
    log "MPP_MASTER_KEY directly in the panel Variables."
    exit 1
fi

# --- 6) Engine + web console under a small supervisor ----------------------
CHILD=0
STOPPING=0

on_term() {
    STOPPING=1
    if [[ "$CHILD" -gt 0 ]]; then
        kill -TERM "$CHILD" 2>/dev/null || true
    fi
}
trap on_term TERM INT

BACKOFF=5
log "starting MPP (engine + web console); the panel restarts this script if it exits"
while [[ "$STOPPING" -eq 0 ]]; do
    STARTED_AT="$SECONDS"
    "$PY" -m mpp serve --confirm-live &
    CHILD=$!
    set +e
    wait "$CHILD"
    CODE=$?
    set -e
    CHILD=0
    if [[ "$STOPPING" -ne 0 ]]; then
        break
    fi
    RAN_FOR=$(( SECONDS - STARTED_AT ))
    if [[ "$RAN_FOR" -ge 60 ]]; then
        BACKOFF=5
    fi
    if [[ "$CODE" -eq 137 || "$CODE" -eq 134 ]]; then
        log "engine was killed (code $CODE, likely the memory limit) after ${RAN_FOR}s; restarting in ${BACKOFF}s"
    else
        log "engine exited with code $CODE after ${RAN_FOR}s; restarting in ${BACKOFF}s"
    fi
    set +e
    sleep "$BACKOFF" &
    wait $!
    set -e
    BACKOFF=$(( BACKOFF * 2 ))
    if [[ "$BACKOFF" -gt 60 ]]; then
        BACKOFF=60
    fi
done
trap - TERM INT
if [[ "$CHILD" -gt 0 ]]; then
    kill -TERM "$CHILD" 2>/dev/null || true
fi
log "stopped"
