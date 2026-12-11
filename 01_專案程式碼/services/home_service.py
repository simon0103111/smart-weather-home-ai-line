"""Virtual smart home state management (both Shared Demo Room and Per-User Private Rooms)."""

from __future__ import annotations

from typing import Any

from config import Config
from db import Database


class HomeService:
    def __init__(self, db: Database) -> None:
        self.db = db

    def _should_mirror_demo(self, user_id: str | None) -> bool:
        """Mirror owner's LINE actions to the shared demo projector room automatically."""
        if not user_id:
            return False
        owner = self.db.get_settings().get("line_user_id") or Config.LINE_USER_ID
        return user_id == owner

    def get_devices(self, user_id: str | None = None) -> list[dict[str, Any]]:
        return self.db.list_devices(user_id=user_id)

    def set_device(
        self,
        device_id: str,
        is_on: bool,
        mode: str = "manual",
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        return self.db.set_device_state(
            device_id,
            is_on,
            mode=mode,
            user_id=user_id,
            mirror_to_demo=self._should_mirror_demo(user_id),
        )

    def activate_home_arrival_mode(
        self, weather: dict[str, Any], user_id: str | None = None
    ) -> dict[str, Any]:
        """Turn on living light + weather-triggered appliances using each user's personal thresholds."""
        prefs = self.db.get_effective_home_prefs(user_id=user_id)
        temp_th = float(prefs["temp_threshold"])
        pm25_th = float(prefs["pm25_threshold"])
        pop_th = float(prefs["pop_threshold"])
        auto_light = bool(prefs["home_auto_light"])
        mirror = self._should_mirror_demo(user_id)

        max_temp = float(weather.get("max_temp") or 0)
        pm25 = float(weather.get("pm25") or 0)
        pop = float(weather.get("pop") or 0)

        actions: list[str] = []

        if auto_light:
            self.db.set_device_state(
                "living_light", True, mode="home_arrival", user_id=user_id, mirror_to_demo=mirror
            )
            actions.append("💡 客廳電燈：已開啟（歡迎回家）")
        else:
            self.db.set_device_state(
                "living_light", False, mode="home_arrival", user_id=user_id, mirror_to_demo=mirror
            )
            actions.append("💡 客廳電燈：維持關閉（已關閉到家自動開燈）")

        if max_temp >= temp_th:
            self.db.set_device_state(
                "air_conditioner", True, mode="auto_weather", user_id=user_id, mirror_to_demo=mirror
            )
            actions.append(f"❄️ 冷氣：已開啟（氣溫 {max_temp:.0f}°C ≥ 個人設定 {temp_th:g}°C）")
        else:
            self.db.set_device_state(
                "air_conditioner", False, mode="auto_weather", user_id=user_id, mirror_to_demo=mirror
            )

        if pm25 >= pm25_th:
            self.db.set_device_state(
                "air_purifier", True, mode="auto_weather", user_id=user_id, mirror_to_demo=mirror
            )
            actions.append(f"🌬️ 空氣清淨機：已開啟（PM2.5 {pm25:.0f} ≥ 個人設定 {pm25_th:g}）")
        else:
            self.db.set_device_state(
                "air_purifier", False, mode="auto_weather", user_id=user_id, mirror_to_demo=mirror
            )

        if pop >= pop_th:
            self.db.set_device_state(
                "dehumidifier", True, mode="auto_weather", user_id=user_id, mirror_to_demo=mirror
            )
            actions.append(f"💧 除濕機：已開啟（降雨機率 {pop:.0f}% ≥ 個人設定 {pop_th:g}%）")
        else:
            self.db.set_device_state(
                "dehumidifier", False, mode="auto_weather", user_id=user_id, mirror_to_demo=mirror
            )

        scope_label = "專屬智慧客廳" if user_id else "智慧客廳"
        summary = f"🏠 已啟動「{scope_label}・到家聯動模式」：\n" + "\n".join(actions)
        self.db.add_log("home_mode", summary, "sent", target_id=user_id or "DEMO", detail="狀態已更新")
        return {
            "summary": summary,
            "actions": actions,
            "thresholds": prefs,
            "devices": self.db.list_devices(user_id=user_id),
        }

    def activate_away_mode(
        self, user_id: str | None = None, weather: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        mirror = self._should_mirror_demo(user_id)
        prefs = self.db.get_effective_home_prefs(user_id=user_id)
        away_temp_th = float(prefs.get("away_temp_threshold") or 0.0)
        max_temp = float((weather or {}).get("max_temp") or 0.0)
        keep_ac = away_temp_th > 0 and weather is not None and max_temp >= away_temp_th

        for dev in self.db.list_devices(user_id=user_id):
            dev_id = dev["device_id"]
            if dev_id == "air_conditioner" and keep_ac:
                self.db.set_device_state(
                    dev_id, True, mode="away_auto_temp", user_id=user_id, mirror_to_demo=mirror
                )
            else:
                self.db.set_device_state(
                    dev_id, False, mode="away", user_id=user_id, mirror_to_demo=mirror
                )

        if keep_ac:
            summary = (
                f"🚪 已啟動「離家模式」：客廳電燈、清淨機與除濕機已關閉；\n"
                f"❄️ 冷氣維持開啟（氣溫 {max_temp:.0f}°C ≥ 個人出門自動開啟門檻 {away_temp_th:g}°C）。"
            )
            detail = f"出門溫控開冷氣(≥{away_temp_th:g}°C)"
        else:
            summary = "🚪 已啟動「離家模式」：客廳電燈、冷氣、空氣清淨機與除濕機已全部關閉。"
            detail = "全部關閉"
        self.db.add_log("home_mode", summary, "sent", target_id=user_id or "DEMO", detail=detail)
        return {
            "summary": summary,
            "thresholds": prefs,
            "devices": self.db.list_devices(user_id=user_id),
        }

    def get_wokwi_payload(
        self, weather: dict[str, Any], user_id: str | None = None
    ) -> dict[str, Any]:
        devices = {d["device_id"]: d for d in self.db.list_devices(user_id=user_id)}
        return {
            "light": bool(devices.get("living_light", {}).get("is_on", False)),
            "ac": bool(devices.get("air_conditioner", {}).get("is_on", False)),
            "purifier": bool(devices.get("air_purifier", {}).get("is_on", False)),
            "dehumidifier": bool(devices.get("dehumidifier", {}).get("is_on", False)),
            "city": weather.get("city", "高雄市"),
            "station": weather.get("station", ""),
            "temp_min": weather.get("min_temp", 24),
            "temp_max": weather.get("max_temp", 29),
            "pop": weather.get("pop", 20),
            "pm25": weather.get("pm25") if weather.get("pm25") is not None else 0,
            "aqi": weather.get("aqi") if weather.get("aqi") is not None else 0,
            "wx": weather.get("wx", ""),
            "updated_at": weather.get("updated_at", ""),
            "room_scope": "personal" if user_id else "shared_demo",
        }
