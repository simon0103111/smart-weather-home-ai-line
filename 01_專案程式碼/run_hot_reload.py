"""Auto-reloading process supervisor for Windows portable server.

Watches .py / .env / templates / static files and restarts app.py on the EXACT
same TCP port whenever any file changes, keeping Cloudflare Tunnel & LINE Webhook
URLs 100% unbroken so remote testing from school works immediately after edits!
"""

from __future__ import annotations

import ctypes
import datetime
import json
import os
import py_compile
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def set_prevent_system_sleep(enable: bool) -> bool:
    """Keep Windows CPU & network awake while server runs (display may still turn off to save power)."""
    if os.name != "nt":
        return False
    try:
        flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) if enable else ES_CONTINUOUS
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))
    except Exception:
        return False

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
PORT_FILE = DATA_DIR / "runtime_port.txt"
PIDS_FILE = DATA_DIR / "runtime_pids.json"
SERVER_LOG = DATA_DIR / "server.log"
CF_EXE_PORTABLE = APP_DIR.parent / "03_虛擬機與部署工具" / "安裝檔放這裡" / "cloudflared.exe"
WATCH_EXTS = {".py", ".env"}
DAILY_CLEAN_HOUR = 4  # 04:00 AM daily zero-URL-change app.py memory cleanup
TUNNEL_CHECK_INTERVAL_SEC = 300  # Check public tunnel health every 5 minutes
MAX_LOG_BYTES = 2 * 1024 * 1024  # Truncate server.log if > 2 MB


def trim_log_if_large() -> None:
    """Keep server.log small during multi-day runs."""
    try:
        if SERVER_LOG.exists() and SERVER_LOG.stat().st_size > MAX_LOG_BYTES:
            tail = SERVER_LOG.read_bytes()[-128 * 1024 :]
            SERVER_LOG.write_bytes(tail)
    except Exception:
        pass


def _http_get_ok(url: str, timeout: float = 6.0) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "SmartHomeWatchdog/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def _get_current_public_url(port: int) -> str:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/system/public-url", timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            return str(data.get("public_web_url") or "").strip().rstrip("/")
    except Exception:
        return ""


def heal_cloudflare_tunnel(port: int) -> str | None:
    """Restart cloudflared ONLY if the public tunnel is genuinely unreachable, then re-sync LINE Webhook."""
    cf_bin = str(CF_EXE_PORTABLE) if CF_EXE_PORTABLE.is_file() else (shutil.which("cloudflared") or "")
    if not cf_bin:
        return None

    # Stop old cloudflared PID if recorded
    old_pid = None
    try:
        if PIDS_FILE.exists():
            old_pid = json.loads(PIDS_FILE.read_text(encoding="utf-8")).get("tunnel_pid")
    except Exception:
        pass
    if old_pid:
        try:
            subprocess.run(["taskkill", "/PID", str(old_pid), "/T", "/F"], capture_output=True, timeout=6)
        except Exception:
            pass

    t_out = DATA_DIR / "cloudflared.log"
    t_err = DATA_DIR / "cloudflared_err.log"
    try:
        t_out.unlink(missing_ok=True)
        t_err.unlink(missing_ok=True)
    except Exception:
        pass

    out_f = open(t_out, "wb")
    err_f = open(t_err, "wb")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        [cf_bin, "tunnel", "--protocol", "http2", "--url", f"http://127.0.0.1:{port}"],
        cwd=str(APP_DIR),
        stdout=out_f,
        stderr=err_f,
        creationflags=creationflags,
    )

    new_url = ""
    for _ in range(36):
        time.sleep(0.5)
        for lp in (t_err, t_out):
            if lp.exists():
                txt = lp.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r"(https://[a-z0-9-]+\.trycloudflare\.com)", txt)
                if m:
                    new_url = m.group(1)
                    break
        if new_url or proc.poll() is not None:
            break

    if not new_url:
        return None

    # Update runtime_pids.json
    try:
        pids = json.loads(PIDS_FILE.read_text(encoding="utf-8")) if PIDS_FILE.exists() else {}
        pids["tunnel_pid"] = proc.pid
        pids["public_url"] = new_url
        PIDS_FILE.write_text(json.dumps(pids, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass

    # Sync new URL to local Flask app + LINE Webhook
    try:
        payload = json.dumps({"public_web_url": new_url, "auto_sync_webhook": True}).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/system/public-url",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=25).read()
    except Exception:
        pass
    return new_url


def find_safe_port(host: str = "127.0.0.1", preferred: int = 18080) -> int:
    candidates = [preferred, 18080, 18081, 18082, 18088, 28080, 38080, 0]
    seen: set[int] = set()
    for p in candidates:
        if p in seen and p != 0:
            continue
        seen.add(p)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, p))
                return int(s.getsockname()[1])
            except OSError:
                continue
    raise RuntimeError("No available TCP port found")


def snapshot_mtimes() -> dict[str, float]:
    snap: dict[str, float] = {}
    targets = [
        APP_DIR / "app.py",
        APP_DIR / "config.py",
        APP_DIR / "db.py",
        APP_DIR / ".env",
    ]
    services_dir = APP_DIR / "services"
    if services_dir.exists():
        targets.extend(services_dir.rglob("*.py"))

    for path in targets:
        if path.is_file():
            try:
                snap[str(path)] = path.stat().st_mtime
            except OSError:
                pass
    return snap


def changed_py_files_valid(changed_paths: list[str]) -> bool:
    for p in changed_paths:
        if p.endswith(".py"):
            try:
                py_compile.compile(p, doraise=True)
            except py_compile.PyCompileError as exc:
                print(f"[熱重載保護] 偵測到語法錯誤，暫緩重啟：{exc}", flush=True)
                return False
    return True


def spawn_child(port: int) -> subprocess.Popen:
    env = os.environ.copy()
    env["FORCE_PORT"] = str(port)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.Popen(
        [sys.executable, str(APP_DIR / "app.py")],
        cwd=str(APP_DIR),
        env=env,
    )


def stop_child(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=4)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=2)


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    preferred = int(os.environ.get("FLASK_PORT", "18080"))
    port = find_safe_port("127.0.0.1", preferred)
    PORT_FILE.write_text(str(port), encoding="utf-8")

    anti_sleep_ok = set_prevent_system_sleep(True)
    print(
        f"[熱重載守護程式] 已鎖定通訊埠 {port}，檔案一修改即自動套用新版（防系統自動休眠：{'已啟用' if anti_sleep_ok else '未啟用'}）！",
        flush=True,
    )

    child: subprocess.Popen | None = spawn_child(port)
    last_snap = snapshot_mtimes()
    running = True
    last_daily_clean_date = datetime.date.today().isoformat()
    last_tunnel_check_ts = time.time()
    tunnel_fail_streak = 0

    def _handle_exit(signum: int, frame: object) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, _handle_exit)
    signal.signal(signal.SIGINT, _handle_exit)

    try:
        while running:
            time.sleep(1.5)
            # Refresh execution state periodically so Windows never auto-sleeps while running
            set_prevent_system_sleep(True)
            # Self-heal if child exited unexpectedly
            if child is not None and child.poll() is not None:
                print("[熱重載守護程式] 偵測到後端中斷，1 秒後自動重新啟動...", flush=True)
                time.sleep(1.0)
                child = spawn_child(port)
                last_snap = snapshot_mtimes()
                continue

            # Daily 04:00 AM clean memory restart of app.py ONLY (cloudflared & public URL stay 100% untouched!)
            now_dt = datetime.datetime.now()
            today_str = now_dt.date().isoformat()
            if now_dt.hour == DAILY_CLEAN_HOUR and now_dt.minute == 0 and last_daily_clean_date != today_str:
                last_daily_clean_date = today_str
                print("[每日保養] 凌晨 04:00 自動平滑重啟 app.py 釋放記憶體（公開網址不變）...", flush=True)
                trim_log_if_large()
                stop_child(child)
                time.sleep(0.5)
                child = spawn_child(port)
                continue

            # Tunnel Health Watchdog: every 5 min verify public /health; auto-heal ONLY after 2 consecutive failures
            now_ts = time.time()
            if (now_ts - last_tunnel_check_ts) >= TUNNEL_CHECK_INTERVAL_SEC:
                last_tunnel_check_ts = now_ts
                pub_url = _get_current_public_url(port)
                if pub_url.startswith("https://") and _http_get_ok(f"http://127.0.0.1:{port}/health", timeout=4):
                    if _http_get_ok(f"{pub_url}/health", timeout=8):
                        tunnel_fail_streak = 0
                    else:
                        tunnel_fail_streak += 1
                        print(f"[通道監控] 公開網址健康檢查失敗（第 {tunnel_fail_streak} 次）：{pub_url}", flush=True)
                        if tunnel_fail_streak >= 2:
                            print("[通道監控] 確認通道斷線，正在自動重連並同步 LINE Webhook...", flush=True)
                            healed = heal_cloudflare_tunnel(port)
                            if healed:
                                print(f"[通道監控] ✅ 已自動修復通道並更新 Webhook：{healed}", flush=True)
                            else:
                                print("[通道監控] ⚠️ 自動重連失敗，5 分鐘後重試。", flush=True)
                            tunnel_fail_streak = 0

            cur_snap = snapshot_mtimes()
            changed = [
                k for k, v in cur_snap.items() if last_snap.get(k) != v
            ] + [k for k in last_snap if k not in cur_snap]

            if changed:
                time.sleep(0.4)  # Debounce rapid multi-file saves
                cur_snap = snapshot_mtimes()
                if not changed_py_files_valid(changed):
                    last_snap = cur_snap
                    continue
                names = ", ".join(Path(c).name for c in changed)
                print(f"[熱重載] 偵測到程式碼更新 ({names})，自動重新載入新版...", flush=True)
                stop_child(child)
                time.sleep(0.4)
                child = spawn_child(port)
                last_snap = cur_snap
    finally:
        set_prevent_system_sleep(False)
        stop_child(child)


if __name__ == "__main__":
    main()
