#!/usr/bin/env bash
set -euo pipefail

# ================================================================
# Ubuntu Server 22.04 LTS 虛擬機全自動部署腳本 (Web + API + LINE + Tunnel)
# ================================================================

SRC_DIR="${1:-$(pwd)}"
APP_DIR="/opt/smart-weather-home"
RUN_USER="${SUDO_USER:-ubuntu}"
if ! id "${RUN_USER}" >/dev/null 2>&1; then
  RUN_USER="ubuntu"
fi
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== [1/7] 更新系統並安裝必要套件 (python3-venv, nginx, ffmpeg, sqlite3, curl) ==="
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y python3 python3-venv python3-pip nginx ffmpeg sqlite3 curl ca-certificates fonts-noto-cjk

echo "=== [2/7] 同步專案檔案至 ${APP_DIR} ==="
mkdir -p "${APP_DIR}/vm_deploy" "${APP_DIR}/data"
cp -a "${SRC_DIR}/." "${APP_DIR}/"
cp -a "${SCRIPT_DIR}/." "${APP_DIR}/vm_deploy/"
chmod +x "${APP_DIR}/vm_deploy/vm_tunnel.sh"
chown -R "${RUN_USER}:${RUN_USER}" "${APP_DIR}"

echo "=== [3/7] 建立 Python 虛擬環境並安裝依賴 ==="
if [ ! -x "${APP_DIR}/.venv/bin/python" ]; then
  sudo -u "${RUN_USER}" python3 -m venv "${APP_DIR}/.venv"
fi
sudo -u "${RUN_USER}" "${APP_DIR}/.venv/bin/pip" install --upgrade pip -q
sudo -u "${RUN_USER}" "${APP_DIR}/.venv/bin/pip" install -r "${APP_DIR}/requirements.txt" -q

echo "=== [4/7] 安裝 cloudflared (若尚未安裝) ==="
if ! command -v cloudflared >/dev/null 2>&1; then
  curl -fsSL -o /tmp/cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
  dpkg -i /tmp/cloudflared.deb || apt-get install -f -y
  rm -f /tmp/cloudflared.deb
fi

echo "=== [5/7] 設定 nginx (:80 -> 127.0.0.1:8000) ==="
cp "${SCRIPT_DIR}/nginx_smart_home.conf" /etc/nginx/sites-available/smart-home
ln -sf /etc/nginx/sites-available/smart-home /etc/nginx/sites-enabled/smart-home
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl enable --now nginx
systemctl reload nginx

echo "=== [6/7] 啟用 Flask + APScheduler 系統服務 (smart-home-web.service) ==="
sed "s/^User=.*/User=${RUN_USER}/" "${SCRIPT_DIR}/smart-home-web.service" > /etc/systemd/system/smart-home-web.service
sed "s/^User=.*/User=${RUN_USER}/" "${SCRIPT_DIR}/smart-home-tunnel.service" > /etc/systemd/system/smart-home-tunnel.service
systemctl daemon-reload
systemctl enable --now smart-home-web.service

echo "=== [7/7] 啟用 VM 內建 Cloudflare HTTPS 通道並安裝登入儀表板 ==="
systemctl enable --now smart-home-tunnel.service
if [ -f "${SCRIPT_DIR}/vm_status.sh" ]; then
  install -m 0755 "${SCRIPT_DIR}/vm_status.sh" /usr/local/bin/vm-status
fi
if [ -f "${SCRIPT_DIR}/smart-home-profile.sh" ]; then
  install -m 0644 "${SCRIPT_DIR}/smart-home-profile.sh" /etc/profile.d/99-smart-home-demo.sh
fi
if [ -d /etc/default/grub.d ]; then
  echo 'GRUB_CMDLINE_LINUX_DEFAULT="${GRUB_CMDLINE_LINUX_DEFAULT} tsc=unstable clocksource=acpi_pm"' > /etc/default/grub.d/99-smart-home-clock.cfg
  update-grub >/dev/null 2>&1 || true
fi

echo "=== ✅ Ubuntu VM 全自動部署完成！ ==="
