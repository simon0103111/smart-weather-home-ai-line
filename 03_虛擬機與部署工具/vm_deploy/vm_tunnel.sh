#!/usr/bin/env bash
set -euo pipefail

# Runs inside Ubuntu 22.04 VM as smart-home-tunnel.service
# Starts cloudflared HTTPS tunnel to local nginx (:80) and auto-syncs LINE Webhook!

APP_DIR="/opt/smart-weather-home"
DATA_DIR="${APP_DIR}/data"
LOG_FILE="${DATA_DIR}/cloudflared_vm.log"
URL_FILE="${DATA_DIR}/public_url.txt"
mkdir -p "${DATA_DIR}"
rm -f "${LOG_FILE}" "${URL_FILE}"

# Wait until local nginx + Flask /health is up
for _ in $(seq 1 40); do
  if curl -fsS http://127.0.0.1:80/health >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

cloudflared tunnel --protocol http2 --url http://127.0.0.1:80 > "${LOG_FILE}" 2>&1 &
CF_PID=$!

cleanup() {
  kill "${CF_PID}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# Extract the trycloudflare.com URL and sync to Flask + LINE Webhook
PUBLIC_URL=""
for _ in $(seq 1 60); do
  if [ -f "${LOG_FILE}" ]; then
    PUBLIC_URL="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "${LOG_FILE}" | head -n1 || true)"
    if [ -n "${PUBLIC_URL}" ]; then
      break
    fi
  fi
  if ! kill -0 "${CF_PID}" 2>/dev/null; then
    echo "cloudflared exited unexpectedly" >&2
    exit 1
  fi
  sleep 0.5
done

if [ -n "${PUBLIC_URL}" ]; then
  echo "${PUBLIC_URL}" > "${URL_FILE}"
  echo "[VM Tunnel] Public HTTPS URL: ${PUBLIC_URL}"
  curl -fsS -X POST http://127.0.0.1:80/api/system/public-url \
    -H "Content-Type: application/json" \
    -d "{\"public_web_url\":\"${PUBLIC_URL}\",\"auto_sync_webhook\":true}" || true
fi

wait "${CF_PID}"
