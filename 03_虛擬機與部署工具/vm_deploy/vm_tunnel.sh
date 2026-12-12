#!/usr/bin/env bash
set -euo pipefail

# Runs inside Ubuntu 22.04 VM as smart-home-tunnel.service
# Priority:
#   1. Tailscale Funnel (fixed .ts.net HTTPS, zero warning page, zero 20k cap, ultra-stable)
#   2. cloudflared quick tunnel (wait up to 20s; ignore api.trycloudflare.com)
#   3. ngrok fallback (if NGROK_AUTHTOKEN is set in .env)
#   4. localhost.run SSH tunnel fallback (when outbound TCP 22 is allowed)

APP_DIR="/opt/smart-weather-home"
DATA_DIR="${APP_DIR}/data"
ENV_FILE="${APP_DIR}/.env"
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

read_env_val() {
  local key="$1"
  if [ ! -f "${ENV_FILE}" ]; then
    return 0
  fi
  grep -E "^[[:space:]]*${key}=" "${ENV_FILE}" | tail -n1 | cut -d'=' -f2- | sed -E 's/^[[:space:]]*["'\'']?|["'\'']?[[:space:]]*$//g' || true
}

publish_url() {
  local url="$1"
  echo "${url}" > "${URL_FILE}"
  echo "[VM Tunnel] Public HTTPS URL: ${url}"
  curl -fsS -X POST http://127.0.0.1:80/api/system/public-url \
    -H "Content-Type: application/json" \
    -d "{\"public_web_url\":\"${url}\",\"auto_sync_webhook\":true}" || true
}

# Priority 1: Tailscale Funnel (if installed, logged in, and Funnel enabled)
if command -v tailscale >/dev/null 2>&1; then
  TS_HOST="$(tailscale status --json 2>/dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print((d.get("Self") or {}).get("DNSName","").rstrip("."))' 2>/dev/null || true)"
  if [ -n "${TS_HOST}" ]; then
    TS_FUNNEL_OUT="$(tailscale funnel status 2>/dev/null || true)"
    if [[ "${TS_FUNNEL_OUT}" != *"Funnel on"* ]]; then
      timeout 12 sudo tailscale funnel --bg 80 >> "${LOG_FILE}" 2>&1 || true
      TS_FUNNEL_OUT="$(tailscale funnel status 2>/dev/null || true)"
    fi
    if [[ "${TS_FUNNEL_OUT}" == *"Funnel on"* ]]; then
      TS_URL="https://${TS_HOST}"
      # Wait up to 20s for TLS certificate & Funnel edge routing to return 200 /health
      TS_OK=0
      for _ in $(seq 1 10); do
        TS_HEALTH="$(curl -fsS -m 5 "${TS_URL}/health" 2>/dev/null || true)"
        if [[ "${TS_HEALTH}" == *'"status"'* ]]; then
          TS_OK=1
          break
        fi
        sleep 2
      done
      if [ "${TS_OK}" -eq 1 ]; then
        echo "[VM Tunnel] Tailscale Funnel active: ${TS_URL}" >> "${LOG_FILE}"
        publish_url "${TS_URL}"
        # Keep service running while Funnel remains enabled
        while true; do
          TS_CHK="$(tailscale funnel status 2>/dev/null || true)"
          if [[ "${TS_CHK}" != *"Funnel on"* ]]; then
            break
          fi
          sleep 30
        done
        echo "[VM Tunnel] Tailscale Funnel stopped; restarting..." >&2
        exit 1
      fi
    fi
  fi
fi

# Priority 2: Try Cloudflare Quick Tunnel (wait up to 20s, ignore api.trycloudflare.com)
cloudflared tunnel --no-autoupdate --protocol http2 --url http://127.0.0.1:80 > "${LOG_FILE}" 2>&1 &
CF_PID=$!
trap 'kill "${CF_PID}" 2>/dev/null || true' EXIT INT TERM

PUBLIC_URL=""
for _ in $(seq 1 40); do
  if [ -f "${LOG_FILE}" ]; then
    PUBLIC_URL="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "${LOG_FILE}" | grep -v '^https://api\.trycloudflare\.com$' | head -n1 || true)"
    if [ -n "${PUBLIC_URL}" ]; then
      break
    fi
  fi
  if ! kill -0 "${CF_PID}" 2>/dev/null; then
    break
  fi
  sleep 0.5
done

if [ -n "${PUBLIC_URL}" ]; then
  publish_url "${PUBLIC_URL}"
  wait "${CF_PID}"
  exit $?
fi
kill "${CF_PID}" 2>/dev/null || true
wait "${CF_PID}" 2>/dev/null || true

# Priority 3: Automatic fallback to ngrok (zero Cloudflare 429!)
NGROK_TOKEN="$(read_env_val NGROK_AUTHTOKEN)"
NGROK_DOM="$(read_env_val NGROK_DOMAIN | sed -E 's#^https?://##; s#/+$##')"

if [ -n "${NGROK_TOKEN}" ]; then
  echo "[VM Tunnel] Cloudflare unavailable (429/timeout); falling back to ngrok..." | tee -a "${LOG_FILE}"
  export HOME="${HOME:-/home/ubuntu}"
  export NGROK_AUTHTOKEN="${NGROK_TOKEN}"
  if ! command -v ngrok >/dev/null 2>&1; then
    echo "[VM Tunnel] Installing ngrok CLI..."
    TMP_TGZ="/tmp/ngrok-v3.tgz"
    curl -fsSL "https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-linux-amd64.tgz" -o "${TMP_TGZ}"
    sudo tar -xzf "${TMP_TGZ}" -C /usr/local/bin
    rm -f "${TMP_TGZ}"
  fi
  ngrok config add-authtoken "${NGROK_TOKEN}" >/dev/null 2>&1 || true
  if [ -n "${NGROK_DOM}" ]; then
    ngrok http "--url=${NGROK_DOM}" 80 --log=stdout >> "${LOG_FILE}" 2>&1 &
  else
    ngrok http 80 --log=stdout >> "${LOG_FILE}" 2>&1 &
  fi
  TUN_PID=$!
  trap 'kill "${TUN_PID}" 2>/dev/null || true' EXIT INT TERM

  PUBLIC_URL=""
  for _ in $(seq 1 40); do
    if [ -n "${NGROK_DOM}" ]; then
      PUBLIC_URL="https://${NGROK_DOM}"
      if curl -fsS "http://127.0.0.1:4040/api/tunnels" 2>/dev/null | grep -q "${NGROK_DOM}"; then
        break
      fi
      PUBLIC_URL=""
    else
      PUBLIC_URL="$(curl -fsS "http://127.0.0.1:4040/api/tunnels" 2>/dev/null | grep -oE 'https://[a-zA-Z0-9.-]+\.ngrok(-free)?\.(app|io|dev)' | head -n1 || true)"
      if [ -n "${PUBLIC_URL}" ]; then
        break
      fi
    fi
    if ! kill -0 "${TUN_PID}" 2>/dev/null; then
      break
    fi
    sleep 0.5
  done

  if [ -n "${PUBLIC_URL}" ]; then
    publish_url "${PUBLIC_URL}"
    wait "${TUN_PID}"
    exit $?
  fi
  kill "${TUN_PID}" 2>/dev/null || true
  wait "${TUN_PID}" 2>/dev/null || true
fi

# Priority 4: localhost.run fallback (works when outbound TCP 22 is allowed)
echo "[VM Tunnel] Trying localhost.run fallback..." >> "${LOG_FILE}"
ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=8 \
  -o ServerAliveInterval=30 -o ExitOnForwardFailure=yes -T -R 80:127.0.0.1:80 nokey@localhost.run \
  </dev/null >> "${LOG_FILE}" 2>&1 &
LHR_PID=$!
trap 'kill "${LHR_PID}" 2>/dev/null || true' EXIT INT TERM

PUBLIC_URL=""
for _ in $(seq 1 24); do
  PUBLIC_URL="$(grep -oE 'https://[a-z0-9.-]+\.lhr\.life' "${LOG_FILE}" | head -n1 || true)"
  if [ -n "${PUBLIC_URL}" ]; then
    break
  fi
  if ! kill -0 "${LHR_PID}" 2>/dev/null; then
    break
  fi
  sleep 0.5
done

if [ -n "${PUBLIC_URL}" ]; then
  publish_url "${PUBLIC_URL}"
  wait "${LHR_PID}"
  exit $?
fi
kill "${LHR_PID}" 2>/dev/null || true

echo "[VM Tunnel] All public tunnels unavailable right now; cooling down 25s before retry." >&2
sleep 25
exit 1
