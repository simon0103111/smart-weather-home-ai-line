#!/usr/bin/env bash
# SmartWeatherHome Ubuntu VM Status Dashboard (ASCII-safe for VirtualBox tty1 console)

GREEN='\033[1;32m'
RED='\033[1;31m'
CYAN='\033[1;36m'
YELLOW='\033[1;33m'
WHITE='\033[1;37m'
GRAY='\033[0;37m'
NC='\033[0m'

svc_badge() {
  local name="$1"
  if systemctl is-active --quiet "$name"; then
    printf "${GREEN}[OK]${NC} %s" "$name"
  else
    printf "${RED}[DOWN]${NC} %s" "$name"
  fi
}

HOST_NAME="$(hostname)"
OS_DESC="$(lsb_release -ds 2>/dev/null || echo 'Ubuntu 22.04 LTS')"
UP_STR="$(uptime -p 2>/dev/null || echo 'running')"
MEM_STR="$(free -h | awk '/^Mem:/ {print $3 " / " $2}')"
VM_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"

HEALTH_JSON="$(curl -fsS --max-time 2 http://127.0.0.1/health 2>/dev/null || true)"
PUB_URL="(starting tunnel...)"
HOOK_STR="checking..."
AI_MODEL="Furen-std"
SUB_CNT="0"
EV_CNT="0"

if [ -n "$HEALTH_JSON" ]; then
  PUB_URL="$(printf '%s' "$HEALTH_JSON" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('public_web_url') or '(starting tunnel...)')" 2>/dev/null || echo '(starting...)')"
  HOOK_OK="$(printf '%s' "$HEALTH_JSON" | python3 -c "import sys,json; d=json.load(sys.stdin); print('OK' if (d.get('webhook_synced') and d.get('webhook_active')) else 'WAIT')" 2>/dev/null || echo 'WAIT')"
  AI_MODEL="$(printf '%s' "$HEALTH_JSON" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('ai_model') or 'Furen-std')" 2>/dev/null || echo 'Furen-std')"
  if [ "$HOOK_OK" = "OK" ]; then
    HOOK_STR="${GREEN}[OK] Synced & Active${NC}"
  else
    HOOK_STR="${YELLOW}[WAIT] Syncing Webhook...${NC}"
  fi
else
  HOOK_STR="${RED}[OFFLINE] Web service not ready${NC}"
fi

if [ -f /opt/smart-weather-home/data/app.db ]; then
  COUNTS="$(sudo -n sqlite3 /opt/smart-weather-home/data/app.db "SELECT (SELECT count(*) FROM subscribers), (SELECT count(*) FROM events);" 2>/dev/null || sqlite3 /opt/smart-weather-home/data/app.db "SELECT (SELECT count(*) FROM subscribers), (SELECT count(*) FROM events);" 2>/dev/null || echo '0|0')"
  SUB_CNT="${COUNTS%%|*}"
  EV_CNT="${COUNTS##*|}"
fi

echo ""
printf "${CYAN}======================================================================${NC}\n"
printf "${WHITE}  SmartWeatherHome Ubuntu Server VM  ${GREEN}[3-PILLAR LIVE DASHBOARD]${NC}\n"
printf "${GRAY}  Core Pillars: (1) Ubuntu VM  (2) Web & APIs  (3) LINE Push/Webhook${NC}\n"
printf "${CYAN}======================================================================${NC}\n"
printf "  ${WHITE}Host / OS  :${NC} %s  (%s)\n" "$HOST_NAME" "$OS_DESC"
printf "  ${WHITE}Uptime/Mem :${NC} %s  |  RAM: %s  |  VM IP: %s\n" "$UP_STR" "$MEM_STR" "${VM_IP:-N/A}"
printf "  ${WHITE}Services   :${NC} %s   %s   %s\n" "$(svc_badge nginx)" "$(svc_badge smart-home-web)" "$(svc_badge smart-home-tunnel)"
printf "  ${WHITE}Local Web  :${NC} ${CYAN}http://127.0.0.1:8080${NC}  (Windows -> VM nginx :80 -> :8000)\n"
printf "  ${WHITE}Public URL :${NC} ${GREEN}%s${NC}\n" "$PUB_URL"
printf "  ${WHITE}LINE Hook  :${NC} %b  |  AI: %s\n" "$HOOK_STR" "$AI_MODEL"
printf "  ${WHITE}SQLite DB  :${NC} %s LINE Friends  |  %s Calendar Events\n" "$SUB_CNT" "$EV_CNT"
printf "${CYAN}----------------------------------------------------------------------${NC}\n"
printf "  ${YELLOW}Demo Shortcuts (type a word + Enter):${NC}\n"
printf "    ${GREEN}status${NC}  -> Refresh this dashboard\n"
printf "    ${GREEN}log${NC}     -> Live LINE & Web request log (press Ctrl+C to stop)\n"
printf "    ${GREEN}api${NC}     -> Show live /health JSON from VM\n"
printf "    ${GREEN}files${NC}   -> List project files inside /opt/smart-weather-home\n"
printf "${CYAN}======================================================================${NC}\n"
echo ""
