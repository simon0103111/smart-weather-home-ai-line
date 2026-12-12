"""Background scheduler for 06:00 daily morning weather report and calendar due reminders."""

from __future__ import annotations

import gc
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
from itsdangerous import URLSafeSerializer

from config import BASE_DIR, Config, now_taipei
from db import Database
from services.ai_service import AIService
from services.line_service import LineService, build_weather_flex_message
from services.weather_service import WeatherService


class SchedulerService:
    def __init__(
        self,
        db: Database,
        weather_service: WeatherService,
        ai_service: AIService,
        line_service: LineService,
    ) -> None:
        self.db = db
        self.weather_service = weather_service
        self.ai_service = ai_service
        self.line_service = line_service
        self._apscheduler: Any = None
        self._stop_event = threading.Event()
        self._fallback_thread: threading.Thread | None = None
        self._last_weather_refresh_ts: float = 0.0
        self._last_tunnel_check_ts: float = 0.0
        self._tunnel_fail_streak: int = 0
        self._last_daily_maint_date: str = ""
        self.engine_name = "stopped"

    def send_morning_report_for_user(
        self,
        user_id: str,
        city: str,
        station: str = "",
        channel: str = "morning_report",
        push_mode: str = "single",
    ) -> dict[str, Any]:
        """Fetch live weather + user's today events + AI advice and send morning card."""
        settings = self.db.get_settings()
        today_prefix = now_taipei().strftime("%Y-%m-%d")

        weather = self.weather_service.get_weather_and_air(
            city=city, station=station, day="today", force_refresh=True
        )
        today_events = self.db.list_today_events(today_prefix, user_id=user_id if push_mode == "single" else None)
        advice, advice_source = self.ai_service.generate_grounded_advice(
            weather, user_question="早安出門天氣與穿衣提醒", today_events=today_events
        )

        pm25 = weather.get("pm25")
        pm25_text = f"{pm25:.0f} μg/m³ ({weather.get('air_status', '')})" if pm25 is not None else "無資料"
        event_text = (
            "\n📅 今日行程：\n" + "\n".join(f"• {e['remind_at'][-5:]} {e['title']}" for e in today_events[:5])
            if today_events
            else "\n📅 今日暫無排定行程"
        )
        plain_text = (
            f"☀️【早安出門提醒｜{weather['city']}】\n"
            f"天氣：{weather['wx']}\n"
            f"氣溫：{weather['min_temp']:.0f}°C ~ {weather['max_temp']:.0f}°C\n"
            f"降雨機率：{weather['pop']:.0f}%\n"
            f"PM2.5 ({weather['station']})：{pm25_text}\n"
            f"🤖 AI 建議：{advice}"
            f"{event_text}"
        )

        public_url = settings.get("public_web_url") or Config.PUBLIC_WEB_URL
        target_web_url = public_url
        if public_url.startswith("https://") and user_id and push_mode == "single":
            signer = URLSafeSerializer(Config.FLASK_SECRET_KEY, salt="smart-home-user-portal-v1")
            tok = quote(signer.dumps({"uid": user_id.strip()}), safe="")
            target_web_url = f"{public_url}/my?token={tok}"
        flex_msg = build_weather_flex_message(
            weather=weather,
            advice=advice,
            title_prefix="早安出門提醒",
            events=today_events,
            web_url=target_web_url,
        )
        ok, detail = self.line_service.deliver_messages(
            user_id=user_id,
            messages=[flex_msg],
            channel=channel,
            fallback_text=plain_text,
            push_mode=push_mode,
        )
        return {
            "ok": ok,
            "detail": detail,
            "advice": advice,
            "advice_source": advice_source,
            "weather": weather,
            "plain_text": plain_text,
        }

    def send_morning_report(self, channel: str = "morning_report") -> dict[str, Any]:
        """Manual / demo trigger using current web dashboard settings."""
        settings = self.db.get_settings()
        return self.send_morning_report_for_user(
            user_id=settings.get("line_user_id", Config.LINE_USER_ID),
            city=settings.get("city", Config.DEFAULT_CITY),
            station=settings.get("station", ""),
            channel=channel,
            push_mode=settings.get("push_mode", "single"),
        )

    def check_morning_schedule(self) -> int:
        """Check EACH active subscriber's personal morning_time and push individually."""
        now_dt = now_taipei()
        today_str = now_dt.strftime("%Y-%m-%d")
        hhmm = now_dt.strftime("%H:%M")

        settings = self.db.get_settings()
        default_city = settings.get("city", Config.DEFAULT_CITY)
        default_station = settings.get("station", "")
        subs = self.db.list_subscribers(active_only=True)

        sent_count = 0
        for sub in subs:
            target_time = str(sub.get("morning_time") or "").strip()
            last_sent = str(sub.get("last_morning_sent_date") or "").strip()
            if not target_time or target_time.upper() == "OFF":
                continue
            if hhmm == target_time and last_sent != today_str:
                # Mark today first to guarantee zero duplicate sends
                self.db.update_subscriber_prefs(sub["user_id"], last_morning_sent_date=today_str)
                sub_city = sub.get("city") or default_city
                sub_station = sub.get("station") or (default_station if sub_city == default_city else "")
                self.send_morning_report_for_user(
                    user_id=sub["user_id"],
                    city=sub_city,
                    station=sub_station,
                    channel="morning_report",
                    push_mode="single",
                )
                sent_count += 1
        return sent_count

    def check_due_events(self) -> int:
        """Atomically claim due calendar events and push to the event owner (or web push_mode)."""
        now_minute = now_taipei().strftime("%Y-%m-%d %H:%M")
        due_events = self.db.claim_due_events(now_minute)
        if not due_events:
            return 0

        settings = self.db.get_settings()
        default_uid = settings.get("line_user_id", Config.LINE_USER_ID)
        default_city = settings.get("city", Config.DEFAULT_CITY)
        default_station = settings.get("station", "")

        for event in due_events:
            owner_uid = str(event.get("user_id") or "").strip()
            sub = self.db.get_subscriber(owner_uid) if owner_uid else None
            city = (sub.get("city") if sub else None) or default_city
            station = (sub.get("station") if sub else "") or (default_station if city == default_city else "")

            weather = self.weather_service.get_weather_and_air(city=city, station=station)
            pm25 = weather.get("pm25")
            pm25_str = f"{pm25:.0f} μg/m³" if pm25 is not None else "無資料"
            rep_note = (
                "\n🔁 （重複提醒：已自動幫您排好下一次時間！）"
                if event.get("repeat_rule") in ("daily", "weekly")
                else ""
            )
            text = (
                f"⏰【行事曆提醒時間到！】\n"
                f"📌 事項：{event['title']}\n"
                f"🕒 時間：{event['remind_at']}{rep_note}\n"
                f"———————\n"
                f"🌤 順便關心一下 {weather['city']} 天氣：\n"
                f"{weather['wx']}｜{weather['min_temp']:.0f}~{weather['max_temp']:.0f}°C｜"
                f"降雨 {weather['pop']:.0f}%｜PM2.5 {pm25_str}\n"
                f"💡 {weather['rule_advice']}"
            )
            msg_obj: dict[str, Any] = {
                "type": "text",
                "text": text,
                "quickReply": {
                    "items": [
                        {
                            "type": "action",
                            "action": {
                                "type": "postback",
                                "label": "💤 10 分鐘後再提醒",
                                "data": f"action=snooze&event_id={event['id']}&mins=10",
                                "displayText": "延後 10 分鐘再提醒我",
                            },
                        },
                        {
                            "type": "action",
                            "action": {"type": "message", "label": "🌤️ 看詳細天氣", "text": "今天天氣"},
                        },
                        {
                            "type": "action",
                            "action": {"type": "message", "label": "🚪 我出門了", "text": "我出門了"},
                        },
                    ]
                },
            }
            if owner_uid:
                self.line_service.deliver_messages(
                    owner_uid,
                    [msg_obj],
                    channel="calendar_reminder",
                    fallback_text=text,
                    push_mode="single",
                )
            else:
                self.line_service.deliver_messages(
                    default_uid,
                    [msg_obj],
                    channel="calendar_reminder",
                    fallback_text=text,
                )

        return len(due_events)

    def check_extreme_alerts(self) -> int:
        """Hourly proactive alert when PM2.5 >= 54 or PoP >= 70% (max 1 alert per user per day)."""
        today_str = now_taipei().strftime("%Y-%m-%d")
        settings = self.db.get_settings()
        pm25_alert_th = float(settings.get("alert_pm25_threshold", "54") or 54)
        pop_alert_th = float(settings.get("alert_pop_threshold", "70") or 70)
        default_city = settings.get("city", Config.DEFAULT_CITY)
        default_station = settings.get("station", "")

        sent = 0
        for sub in self.db.list_subscribers(active_only=True):
            if not sub.get("alert_enabled", 1):
                continue
            if str(sub.get("last_alert_sent_date") or "") == today_str:
                continue

            city = sub.get("city") or default_city
            station = sub.get("station") or (default_station if city == default_city else "")
            weather = self.weather_service.get_weather_and_air(city=city, station=station)
            pm25 = float(weather.get("pm25") or 0)
            pop = float(weather.get("pop") or 0)

            reasons: list[str] = []
            if pm25 >= pm25_alert_th:
                reasons.append(f"😷 PM2.5 偏高警報：{pm25:.0f} μg/m³（測站：{weather['station']}，建議配戴口罩並開啟空氣清淨機）")
            if pop >= pop_alert_th:
                reasons.append(f"☔ 大雨機率警報：降雨機率高達 {pop:.0f}%（{weather['wx']}，出門務必攜帶雨具）")

            if reasons:
                self.db.update_subscriber_prefs(sub["user_id"], last_alert_sent_date=today_str)
                alert_text = (
                    f"🚨【即時異常氣象／空品警示｜{weather['city']}】\n"
                    + "\n".join(reasons)
                    + "\n（每日最多發送一次異常警示；若不需此提醒可傳「關閉異常警報」）"
                )
                self.line_service.push_text(sub["user_id"], alert_text, channel="extreme_alert")
                sent += 1
        return sent

    def refresh_default_weather(self, force: bool = True) -> None:
        """Fetch latest weather & PM2.5 for the default city and check proactive alerts (hourly)."""
        try:
            settings = self.db.get_settings()
            city = settings.get("city", Config.DEFAULT_CITY)
            station = settings.get("station", "")
            self.weather_service.get_weather_and_air(
                city=city, station=station, day="today", force_refresh=force
            )
            self._last_weather_refresh_ts = time.time()
            self.check_extreme_alerts()
        except Exception as exc:
            self.db.add_log("weather_sync", "每小時更新氣象失敗", "failed", detail=str(exc))

    def daily_maintenance(self) -> None:
        """Daily 04:00 AM in-process memory/cache cleanup & server.log size guard (zero URL change!)."""
        today_str = now_taipei().strftime("%Y-%m-%d")
        if self._last_daily_maint_date == today_str:
            return
        self._last_daily_maint_date = today_str
        try:
            # Prune expired multi-turn AI memory entries
            now_ts = time.time()
            mem = getattr(self.ai_service, "_memory", None)
            if isinstance(mem, dict):
                expired = [k for k, v in mem.items() if (now_ts - float(v.get("ts", 0))) > 600]
                for k in expired:
                    mem.pop(k, None)
            # Trim server.log if larger than 2 MB
            log_path = BASE_DIR / "data" / "server.log"
            if log_path.exists() and log_path.stat().st_size > 2 * 1024 * 1024:
                log_path.write_bytes(log_path.read_bytes()[-128 * 1024 :])
            gc.collect()
            self.db.add_log("maintenance", "每日 04:00 記憶體與紀錄檔自動保養完成（公開網址不變）", "sent")
        except Exception as exc:
            self.db.add_log("maintenance", "每日保養失敗", "failed", detail=str(exc))

    def check_tunnel_health(self) -> bool:
        """Every 5 min verify public Cloudflare Tunnel /health; auto-heal ONLY after 2 consecutive failures."""
        self._last_tunnel_check_ts = time.time()
        settings = self.db.get_settings()
        pub_url = (settings.get("public_web_url") or Config.PUBLIC_WEB_URL or "").strip().rstrip("/")
        if not pub_url.startswith("https://"):
            return True

        try:
            # Zero-quota local check when using ngrok so watchdog never consumes monthly ngrok requests
            if "ngrok" in pub_url.lower():
                r_ng = requests.get("http://127.0.0.1:4040/api/tunnels", timeout=4)
                if 200 <= r_ng.status_code < 300 and pub_url in r_ng.text:
                    self._tunnel_fail_streak = 0
                    return True
            else:
                r = requests.get(
                    f"{pub_url}/health",
                    headers={"ngrok-skip-browser-warning": "true"},
                    timeout=8,
                )
                if 200 <= r.status_code < 300 and r.json().get("status") == "ok":
                    self._tunnel_fail_streak = 0
                    return True
        except Exception:
            pass

        self._tunnel_fail_streak += 1
        if self._tunnel_fail_streak < 2:
            return False

        # Confirmed tunnel outage -> auto-heal cloudflared and sync LINE Webhook!
        self._tunnel_fail_streak = 0
        try:
            # Inside Ubuntu Linux VM: restart systemd tunnel service cleanly!
            if os.name != "nt":
                subprocess.run(
                    ["sudo", "systemctl", "restart", "smart-home-tunnel.service"],
                    capture_output=True,
                    timeout=15,
                    check=False,
                )
                self.db.add_log("tunnel_watchdog", "偵測 VM 通道斷線，已自動重啟 smart-home-tunnel.service", "sent")
                return True

            port_file = BASE_DIR / "data" / "runtime_port.txt"
            port = int(port_file.read_text(encoding="utf-8").strip()) if port_file.exists() else Config.FLASK_PORT
            cf_portable = BASE_DIR.parent / "03_虛擬機與部署工具" / "安裝檔放這裡" / "cloudflared.exe"
            cf_bin = str(cf_portable) if cf_portable.is_file() else (shutil.which("cloudflared") or "")
            if not cf_bin:
                return False

            pids_file = BASE_DIR / "data" / "runtime_pids.json"
            if pids_file.exists():
                old_pid = json.loads(pids_file.read_text(encoding="utf-8")).get("tunnel_pid")
                if old_pid and os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(old_pid), "/T", "/F"], capture_output=True, timeout=6)

            t_out = BASE_DIR / "data" / "cloudflared.log"
            t_err = BASE_DIR / "data" / "cloudflared_err.log"
            t_out.unlink(missing_ok=True)
            t_err.unlink(missing_ok=True)
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(
                [cf_bin, "tunnel", "--protocol", "http2", "--url", f"http://127.0.0.1:{port}"],
                cwd=str(BASE_DIR),
                stdout=open(t_out, "wb"),
                stderr=open(t_err, "wb"),
                creationflags=creationflags,
            )
            new_url = ""
            for _ in range(36):
                time.sleep(0.5)
                for lp in (t_err, t_out):
                    if lp.exists():
                        m = re.search(r"(https://[a-z0-9-]+\.trycloudflare\.com)", lp.read_text(encoding="utf-8", errors="ignore"))
                        if m:
                            new_url = m.group(1)
                            break
                if new_url or proc.poll() is not None:
                    break
            if new_url:
                self.db.set_setting("public_web_url", new_url)
                if pids_file.exists():
                    pids = json.loads(pids_file.read_text(encoding="utf-8"))
                    pids["tunnel_pid"] = proc.pid
                    pids["public_url"] = new_url
                    pids_file.write_text(json.dumps(pids, ensure_ascii=False, indent=2), encoding="utf-8")
                sync = self.line_service.sync_webhook_endpoint(f"{new_url}/callback")
                self.db.add_log("tunnel_watchdog", f"偵測通道斷線，已自動重連並更新 Webhook：{new_url}", "sent", detail=str(sync.get("detail", "")))
                return True
        except Exception as exc:
            self.db.add_log("tunnel_watchdog", "通道自動重連失敗", "failed", detail=str(exc))
        return False

    def tick(self) -> None:
        """Run one scheduler cycle safely."""
        try:
            self.check_morning_schedule()
        except Exception as exc:
            self.db.add_log("scheduler", "早安排程檢查失敗", "failed", detail=str(exc))

        try:
            self.check_due_events()
        except Exception as exc:
            self.db.add_log("scheduler", "行事曆排程檢查失敗", "failed", detail=str(exc))

        # Daily 04:00 AM maintenance + 5-min tunnel watchdog
        now_dt = now_taipei()
        if now_dt.hour == 4 and now_dt.minute == 0:
            self.daily_maintenance()
        if (time.time() - self._last_tunnel_check_ts) >= 60:
            self.check_tunnel_health()

    def start(self) -> None:
        """Start background scheduler via APScheduler (or stdlib daemon thread fallback)."""
        if self.engine_name != "stopped":
            return
        # Fetch weather once asynchronously right on startup so first page load is instant
        threading.Thread(
            target=self.refresh_default_weather,
            kwargs={"force": True},
            daemon=True,
            name="InitialWeatherWarmup",
        ).start()
        try:
            from apscheduler.schedulers.background import BackgroundScheduler  # type: ignore

            scheduler = BackgroundScheduler(timezone="Asia/Taipei")
            scheduler.add_job(self.tick, "interval", seconds=30, id="smart_home_tick", replace_existing=True)
            scheduler.add_job(
                self.refresh_default_weather,
                "interval",
                hours=1,
                id="hourly_weather_refresh",
                replace_existing=True,
            )
            scheduler.start()
            self._apscheduler = scheduler
            self.engine_name = "APScheduler"
        except Exception:
            self._stop_event.clear()

            def _loop() -> None:
                while not self._stop_event.wait(30):
                    self.tick()
                    if time.time() - self._last_weather_refresh_ts >= 3600:
                        self.refresh_default_weather(force=True)

            self._fallback_thread = threading.Thread(target=_loop, daemon=True, name="SmartHomeScheduler")
            self._fallback_thread.start()
            self.engine_name = "ThreadScheduler"

    def shutdown(self) -> None:
        if self._apscheduler is not None:
            self._apscheduler.shutdown(wait=False)
            self._apscheduler = None
        self._stop_event.set()
        self.engine_name = "stopped"
