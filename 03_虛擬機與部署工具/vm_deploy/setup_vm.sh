#!/usr/bin/env bash
set -euo pipefail

# ================================================================
# Ubuntu Server 22.04 LTS 虛擬機一鍵部署腳本
# 執行方式：將 01_專案程式碼 複製到 VM 內後，執行：
#   sudo bash setup_vm.sh /path/to/01_專案程式碼
# ================================================================

SRC_DIR="${1:-$(pwd)}"
APP_DIR="/opt/smart-weather-home"
RUN_USER="${SUDO_USER:-$USER}"

echo "=== [1/6] 更新系統並安裝必要套件 (python3-venv, nginx, ffmpeg, curl, sqlite3) ==="
apt-get update -y
apt-get install -y python3 python3-venv python3-pip nginx ffmpeg sqlite3 curl ca-certificates

echo "=== [2/6] 同步專案檔案至 ${APP_DIR} ==="
mkdir -p "${APP_DIR}"
cp -a "${SRC_DIR}/." "${APP_DIR}/"
chown -R "${RUN_USER}:${RUN_USER}" "${APP_DIR}"

echo "=== [3/6] 建立 Python 虛擬環境並安裝依賴 ==="
sudo -u "${RUN_USER}" python3 -m venv "${APP_DIR}/.venv"
sudo -u "${RUN_USER}" "${APP_DIR}/.venv/bin/pip" install --upgrade pip
sudo -u "${RUN_USER}" "${APP_DIR}/.venv/bin/pip" install -r "${APP_DIR}/requirements.txt"

echo "=== [4/6] 設定 nginx (:80 -> 127.0.0.1:8000) ==="
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cp "${SCRIPT_DIR}/nginx_smart_home.conf" /etc/nginx/sites-available/smart-home
ln -sf /etc/nginx/sites-available/smart-home /etc/nginx/sites-enabled/smart-home
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl enable --now nginx
systemctl reload nginx

echo "=== [5/6] 設定 systemd 開機自動啟動 (gunicorn -w 1 --threads 4) ==="
sed "s/^User=.*/User=${RUN_USER}/" "${SCRIPT_DIR}/smart-home-web.service" > /etc/systemd/system/smart-home-web.service
systemctl daemon-reload
systemctl enable --now smart-home-web.service

echo "=== [6/6] 安裝 cloudflared (若尚未安裝) ==="
if ! command -v cloudflared >/dev/null 2>&1; then
  curl -fsSL -o /tmp/cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
  dpkg -i /tmp/cloudflared.deb || apt-get install -f -y
  rm -f /tmp/cloudflared.deb
fi

echo ""
echo "================================================================"
echo "  ✅ 部署完成！"
echo "  1. 確認 .env 金鑰已放入：${APP_DIR}/.env"
echo "  2. 檢查服務狀態：sudo systemctl status smart-home-web"
echo "  3. 查看 VM 區網 IP：hostname -I"
echo "  4. 取得公開 HTTPS 網址（供 LINE Webhook 與 Wokwi）："
echo "     cloudflared tunnel --url http://127.0.0.1:80"
echo "================================================================"
