#!/usr/bin/env bash
# Read-only network check on the MPP Linux server.
# It answers one question: can this server reach Telegram and the Cloudflare
# Worker directly, or does it need a local tunnel?
#
# Usage: bash deploy/linux/check-network.sh
set -uo pipefail

APP_DIR="/opt/mpp"
WORKER_URL="${MPP_CLOUD_URL:-https://mpp-hybrid.alinaziri1381.workers.dev}"

http_code() {
    curl -sS -m 10 -o /dev/null -w '%{http_code}' "$1" 2>/dev/null || true
}

reachable() {
    local code="$1"
    [[ "$code" =~ ^[1-4][0-9][0-9]$ ]]
}

echo "== Python =="
if [[ -x "$APP_DIR/.venv/bin/python" ]]; then
    "$APP_DIR/.venv/bin/python" --version
else
    echo "virtualenv missing: run deploy/linux/install.sh first"
fi

echo "== Telegram Bot API (direct) =="
TG_CODE="$(http_code https://api.telegram.org/)"
echo "https://api.telegram.org/ -> HTTP ${TG_CODE:-000}"

echo "== Cloudflare Worker =="
WORKER_CODE="$(http_code "${WORKER_URL%/}/health")"
echo "${WORKER_URL%/}/health -> HTTP ${WORKER_CODE:-000}"

PROXY_URL=""
if [[ -f "$APP_DIR/.env" ]]; then
    PROXY_URL="$(grep -E '^MPP_TELEGRAM_PROXY=' "$APP_DIR/.env" | tail -1 | cut -d= -f2- || true)"
fi
if [[ -n "$PROXY_URL" ]]; then
    echo "== Configured proxy listener =="
    echo "MPP_TELEGRAM_PROXY is set in .env (masked scheme/host only):"
    echo "  $(echo "$PROXY_URL" | sed -E 's|(socks5h?|https?)://[^@/]*@|\1://***@|')"
    HOSTPORT="$(echo "$PROXY_URL" | sed -E 's|^[a-z0-9]+://([^@/]*@)?||; s|/.*$||')"
    HP_HOST="${HOSTPORT%:*}"
    HP_PORT="${HOSTPORT##*:}"
    if timeout 3 bash -c "</dev/tcp/${HP_HOST:-127.0.0.1}/${HP_PORT:-10808}" 2>/dev/null; then
        echo "local listener ${HP_HOST}:${HP_PORT} is accepting connections"
    else
        echo "WARNING: local listener ${HP_HOST}:${HP_PORT} is NOT listening"
    fi
fi

echo
if reachable "$TG_CODE"; then
    echo "RESULT: Telegram is reachable DIRECTLY from this server."
    echo "        Use direct mode: python deploy/linux/prepare_settings.py config/settings.toml"
elif [[ -n "$PROXY_URL" ]]; then
    echo "RESULT: direct Telegram fails and MPP_TELEGRAM_PROXY is set."
    echo "        Make sure the local tunnel listener is running, then use proxy mode."
else
    echo "RESULT: Telegram is NOT reachable directly (HTTP ${TG_CODE:-000})."
    echo "        This server needs a local tunnel: install xray/sing-box, import the"
    echo "        owner's profile, expose SOCKS5 on 127.0.0.1:10808, then run:"
    echo "        python deploy/linux/prepare_settings.py --mode proxy \\"
    echo "            --proxy-url socks5h://127.0.0.1:10808 config/settings.toml"
    echo "        and add MPP_TELEGRAM_PROXY=socks5h://127.0.0.1:10808 to .env"
fi
if ! reachable "$WORKER_CODE"; then
    echo "WARNING: the Cloudflare Worker is not reachable (HTTP ${WORKER_CODE:-000})."
    echo "         Cloud sync and webhooks will fail until it answers."
fi
