"""Weather (CWA F-C0032-001) and Air Quality (MOENV AQX_P_432) with Open-Meteo fallback."""

from __future__ import annotations

import math
import time
from typing import Any

import requests

from config import Config, TAIWAN_CITIES, normalize_city_name, now_taipei

CWA_ENDPOINT = "https://opendata.cwa.gov.tw/api/v1/rest/datastore/F-C0032-001"
MOENV_ENDPOINT = "https://data.moenv.gov.tw/api/v2/aqx_p_432"
OPEN_METEO_WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_AQI_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"

PREFERRED_STATIONS: dict[str, list[str]] = {
    "高雄市": ["左營", "楠梓", "前鎮", "鳳山", "小港", "仁武"],
    "臺北市": ["古亭", "松山", "士林", "萬華", "中山"],
    "臺中市": ["西屯", "忠明", "豐原", "大里"],
    "臺南市": ["臺南", "安南", "善化", "新營"],
    "新北市": ["板橋", "新莊", "三重", "永和"],
    "桃園市": ["桃園", "中壢", "平鎮"],
}


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s in ("-", "ND", "N/A", "null", "None"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _get_ci(record: dict[str, Any], *keys: str, default: str = "") -> Any:
    """Case-insensitive dictionary field lookup for MOENV API variations."""
    lower_map = {k.lower(): v for k, v in record.items()}
    for k in keys:
        if k in record and record[k] not in (None, ""):
            return record[k]
        if k.lower() in lower_map and lower_map[k.lower()] not in (None, ""):
            return lower_map[k.lower()]
    return default


def _aqi_level_info(aqi: float | None, pm25: float | None) -> tuple[str, str]:
    """Return (status_label, badge_color_hex)."""
    if aqi is not None:
        if aqi <= 50:
            return "良好", "#06a34b"
        if aqi <= 100:
            return "普通", "#d99b00"
        if aqi <= 150:
            return "對敏感族群不健康", "#e86f2c"
        return "對所有族群不健康", "#d93025"
    if pm25 is not None:
        if pm25 <= 15.4:
            return "良好", "#06a34b"
        if pm25 <= 35.4:
            return "普通", "#d99b00"
        if pm25 <= 54.4:
            return "對敏感族群不健康", "#e86f2c"
        return "不健康", "#d93025"
    return "無資料", "#6b7280"


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def _slot_label(start_str: str, idx: int) -> str:
    """Turn CWA 12h slot startTime into a concise Traditional Chinese period label."""
    if len(start_str) >= 13:
        mmdd = start_str[5:10].replace("-", "/")
        hh = int(start_str[11:13]) if start_str[11:13].isdigit() else 6
        part = "白天" if 6 <= hh < 18 else "晚間"
        return f"{mmdd} {part}"
    return ["接下來12h", "次12小時", "後12小時"][min(idx, 2)]


def _rain_gear_label(pop: float | None) -> str:
    if pop is None:
        return "視天氣準備"
    if pop >= 60:
        return "☔ 必帶雨具"
    if pop >= 30:
        return "🌂 建議帶折疊傘"
    return "☀️ 免帶傘"


def build_rule_based_advice(weather: dict[str, Any]) -> str:
    """Deterministic grounded advice used as instant tags and AI fallback."""
    tips: list[str] = []
    pop = _safe_float(weather.get("pop"))
    max_t = _safe_float(weather.get("max_temp"))
    min_t = _safe_float(weather.get("min_temp"))
    pm25 = _safe_float(weather.get("pm25"))

    if pop is not None:
        if pop >= 60:
            tips.append("降雨機率高，出門務必帶傘並留意路滑")
        elif pop >= 30:
            tips.append("有機會下雨，建議隨身攜帶折疊傘備用")
        else:
            tips.append("降雨機率低，天氣相對穩定")

    if max_t is not None and min_t is not None:
        if max_t >= 30:
            tips.append("白天炎熱，建議穿輕薄透氣衣物並多補充水分")
        elif min_t <= 17:
            tips.append("早晚偏涼，出門記得加件保暖外套")
        elif max_t - min_t >= 7:
            tips.append("日夜溫差較大，建議洋蔥式穿搭")
        else:
            tips.append("氣溫舒適，一般薄長袖或短袖搭配薄外套即可")

    if pm25 is not None:
        if pm25 >= 35:
            tips.append(f"PM2.5 偏高（{pm25:.0f} μg/m³），外出建議配戴口罩並開啟清淨機")
        elif pm25 >= 16:
            tips.append("空氣品質普通，敏感族群外出可準備口罩")
        else:
            tips.append("空氣品質良好，適合戶外活動")

    return "；".join(tips) + "。" if tips else "今日天氣資訊已更新，祝您出門順利！"


class WeatherService:
    def __init__(self, cache_ttl_seconds: int = 3600) -> None:
        self.cache_ttl_seconds = cache_ttl_seconds
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def get_weather_and_air(
        self,
        city: str | None = None,
        station: str | None = None,
        day: str = "today",
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        official_city = normalize_city_name(city)
        station_name = (station or "").strip()
        cache_key = f"{official_city}|{station_name}|{day}"

        if not force_refresh and cache_key in self._cache:
            ts, cached = self._cache[cache_key]
            if time.time() - ts < self.cache_ttl_seconds:
                return dict(cached)

        weather_part = self._fetch_cwa_weather(official_city, day=day)
        if not weather_part:
            weather_part = self._fetch_open_meteo_weather(official_city, day=day)

        air_part = self._fetch_moenv_air(official_city, preferred_station=station_name)
        if not air_part:
            air_part = self._fetch_open_meteo_air(official_city)

        aqi_val = _safe_float(air_part.get("aqi"))
        pm25_val = _safe_float(air_part.get("pm25"))
        status_label, badge_color = _aqi_level_info(aqi_val, pm25_val)
        if air_part.get("air_status"):
            status_label = str(air_part["air_status"])

        merged: dict[str, Any] = {
            "city": official_city,
            "day": "tomorrow" if day == "tomorrow" else "today",
            "day_label": "明天" if day == "tomorrow" else "今天",
            "wx": weather_part.get("wx", "多雲"),
            "ci": weather_part.get("ci", "舒適"),
            "min_temp": weather_part.get("min_temp", 23.0),
            "max_temp": weather_part.get("max_temp", 29.0),
            "pop": weather_part.get("pop", 20.0),
            "forecast_start": weather_part.get("forecast_start", ""),
            "forecast_end": weather_part.get("forecast_end", ""),
            "timeline": weather_part.get("timeline", []),
            "rain_gear": _rain_gear_label(_safe_float(weather_part.get("pop"))),
            "weather_source": weather_part.get("source", "fallback"),
            "station": air_part.get("station", station_name or official_city),
            "pm25": pm25_val,
            "aqi": aqi_val,
            "air_status": status_label,
            "air_color": badge_color,
            "air_publish_time": air_part.get("publish_time", ""),
            "air_source": air_part.get("source", "fallback"),
            "updated_at": now_taipei().strftime("%Y-%m-%d %H:%M:%S"),
        }
        merged["rule_advice"] = build_rule_based_advice(merged)
        self._cache[cache_key] = (time.time(), dict(merged))
        return merged

    def _fetch_cwa_weather(self, official_city: str, day: str = "today") -> dict[str, Any] | None:
        if not Config.CWA_API_KEY:
            return None
        try:
            resp = requests.get(
                CWA_ENDPOINT,
                params={
                    "Authorization": Config.CWA_API_KEY,
                    "format": "JSON",
                    "locationName": official_city,
                },
                timeout=8,
            )
            resp.raise_for_status()
            payload = resp.json()
            locations = payload.get("records", {}).get("location", [])
            if not locations:
                return None

            elements = {
                el["elementName"]: el.get("time", [])
                for el in locations[0].get("weatherElement", [])
            }
            slot_idx = 1 if day == "tomorrow" else 0
            # CWA F-C0032-001 provides 3 consecutive 12-hour slots (0, 1, 2)
            def _pick(name: str, default: str = "") -> tuple[str, str, str]:
                times = elements.get(name, [])
                if not times:
                    return default, "", ""
                idx = min(slot_idx, len(times) - 1)
                item = times[idx]
                return (
                    str(item.get("parameter", {}).get("parameterName", default)),
                    str(item.get("startTime", "")),
                    str(item.get("endTime", "")),
                )

            wx, start_t, end_t = _pick("Wx", "多雲")
            pop_str, _, _ = _pick("PoP", "0")
            min_t_str, _, _ = _pick("MinT", "22")
            max_t_str, _, _ = _pick("MaxT", "28")
            ci, _, _ = _pick("CI", "舒適")

            # Build all 3 consecutive 12-hour timeline slots (36-hour trend)
            timeline: list[dict[str, Any]] = []
            wx_times = elements.get("Wx", [])
            for i in range(min(3, len(wx_times))):
                def _at(el_name: str, default_val: str = "") -> str:
                    arr = elements.get(el_name, [])
                    if i < len(arr):
                        return str(arr[i].get("parameter", {}).get("parameterName", default_val))
                    return default_val

                st = str(wx_times[i].get("startTime", ""))
                timeline.append(
                    {
                        "label": _slot_label(st, i),
                        "wx": _at("Wx", "多雲"),
                        "pop": _safe_float(_at("PoP", "0")) or 0.0,
                        "min_temp": _safe_float(_at("MinT", "22")) or 22.0,
                        "max_temp": _safe_float(_at("MaxT", "28")) or 28.0,
                        "ci": _at("CI", ""),
                    }
                )

            return {
                "wx": wx,
                "ci": ci,
                "pop": _safe_float(pop_str) or 0.0,
                "min_temp": _safe_float(min_t_str) or 22.0,
                "max_temp": _safe_float(max_t_str) or 28.0,
                "forecast_start": start_t,
                "forecast_end": end_t,
                "timeline": timeline,
                "source": "中央氣象署 CWA",
            }
        except Exception:
            return None

    def _fetch_moenv_air(
        self, official_city: str, preferred_station: str = ""
    ) -> dict[str, Any] | None:
        if not Config.MOENV_API_KEY:
            return None
        try:
            resp = requests.get(
                MOENV_ENDPOINT,
                params={
                    "api_key": Config.MOENV_API_KEY,
                    "limit": 1000,
                    "format": "json",
                },
                timeout=8,
            )
            resp.raise_for_status()
            raw_json = resp.json()
            records = raw_json if isinstance(raw_json, list) else raw_json.get("records", [])
            if not records:
                return None

            city_records = [
                r
                for r in records
                if normalize_city_name(str(_get_ci(r, "County", "county")), default="")
                == official_city
            ]
            if not city_records:
                return None

            chosen = None
            if preferred_station:
                for r in city_records:
                    if preferred_station in str(_get_ci(r, "SiteName", "sitename")):
                        chosen = r
                        break

            if chosen is None:
                priority = PREFERRED_STATIONS.get(official_city, [])
                for pref in priority:
                    for r in city_records:
                        if pref in str(_get_ci(r, "SiteName", "sitename")) and (
                            _safe_float(_get_ci(r, "PM2.5", "pm2.5")) is not None
                        ):
                            chosen = r
                            break
                    if chosen:
                        break

            if chosen is None:
                for r in city_records:
                    if _safe_float(_get_ci(r, "PM2.5", "pm2.5")) is not None:
                        chosen = r
                        break

            if chosen is None:
                chosen = city_records[0]

            return {
                "station": str(_get_ci(chosen, "SiteName", "sitename", default=official_city)),
                "pm25": _safe_float(_get_ci(chosen, "PM2.5", "pm2.5")),
                "aqi": _safe_float(_get_ci(chosen, "AQI", "aqi")),
                "air_status": str(_get_ci(chosen, "Status", "status", default="")),
                "publish_time": str(
                    _get_ci(chosen, "PublishTime", "publishtime", default="")
                ),
                "source": "環境部 MOENV",
            }
        except Exception:
            return None

    def _fetch_open_meteo_weather(
        self, official_city: str, day: str = "today"
    ) -> dict[str, Any]:
        lat, lon = TAIWAN_CITIES.get(official_city, TAIWAN_CITIES["高雄市"])
        try:
            resp = requests.get(
                OPEN_METEO_WEATHER_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weathercode",
                    "timezone": "Asia/Taipei",
                    "forecast_days": 2,
                },
                timeout=6,
            )
            resp.raise_for_status()
            daily = resp.json().get("daily", {})
            idx = 1 if day == "tomorrow" and len(daily.get("time", [])) > 1 else 0
            code = int(daily.get("weathercode", [1])[idx])
            wx = self._wmo_code_to_zh(code)
            return {
                "wx": wx,
                "ci": "備援氣象資料",
                "min_temp": float(daily.get("temperature_2m_min", [23.0])[idx]),
                "max_temp": float(daily.get("temperature_2m_max", [29.0])[idx]),
                "pop": float(daily.get("precipitation_probability_max", [20.0])[idx] or 0),
                "forecast_start": str(daily.get("time", [""])[idx]),
                "forecast_end": "",
                "source": "Open-Meteo 備援",
            }
        except Exception:
            return {
                "wx": "多雲時晴（離線模擬資料）",
                "ci": "舒適至悶熱",
                "min_temp": 24.0,
                "max_temp": 30.0,
                "pop": 30.0,
                "forecast_start": now_taipei().strftime("%Y-%m-%d 06:00:00"),
                "forecast_end": now_taipei().strftime("%Y-%m-%d 18:00:00"),
                "source": "離線模擬備援",
            }

    def _fetch_open_meteo_air(self, official_city: str) -> dict[str, Any]:
        lat, lon = TAIWAN_CITIES.get(official_city, TAIWAN_CITIES["高雄市"])
        try:
            resp = requests.get(
                OPEN_METEO_AQI_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "pm2_5,us_aqi",
                    "timezone": "Asia/Taipei",
                },
                timeout=6,
            )
            resp.raise_for_status()
            cur = resp.json().get("current", {})
            return {
                "station": f"{official_city}(備援)",
                "pm25": _safe_float(cur.get("pm2_5")),
                "aqi": _safe_float(cur.get("us_aqi")),
                "air_status": "",
                "publish_time": str(cur.get("time", "")),
                "source": "Open-Meteo 備援",
            }
        except Exception:
            return {
                "station": f"{official_city}(離線模擬)",
                "pm25": 22.0,
                "aqi": 58.0,
                "air_status": "普通",
                "publish_time": now_taipei().strftime("%Y-%m-%d %H:%M"),
                "source": "離線模擬備援",
            }

    @staticmethod
    def _wmo_code_to_zh(code: int) -> str:
        if code == 0:
            return "晴朗"
        if code in (1, 2):
            return "晴時多雲"
        if code == 3:
            return "陰天"
        if code in (45, 48):
            return "有霧"
        if code in (51, 53, 55, 61, 63, 65, 80, 81, 82):
            return "短暫陣雨"
        if code in (95, 96, 99):
            return "雷陣雨"
        return "多雲"

    def find_nearest_location_and_station(self, lat: float, lon: float) -> dict[str, Any]:
        """Resolve GPS coordinates (from LINE Location) to nearest Taiwan county & MOENV air station."""
        best_station = None
        best_dist = 1e9

        if Config.MOENV_API_KEY:
            try:
                resp = requests.get(
                    MOENV_ENDPOINT,
                    params={"api_key": Config.MOENV_API_KEY, "limit": 1000, "format": "json"},
                    timeout=8,
                )
                resp.raise_for_status()
                raw_json = resp.json()
                records = raw_json if isinstance(raw_json, list) else raw_json.get("records", [])
                for r in records:
                    rlat = _safe_float(_get_ci(r, "latitude", "Latitude"))
                    rlon = _safe_float(_get_ci(r, "longitude", "Longitude"))
                    if rlat is None or rlon is None:
                        continue
                    dist = _haversine_km(lat, lon, rlat, rlon)
                    if dist < best_dist:
                        best_dist = dist
                        best_station = {
                            "city": normalize_city_name(str(_get_ci(r, "County", "county"))),
                            "station": str(_get_ci(r, "SiteName", "sitename")),
                            "distance_km": round(dist, 1),
                        }
            except Exception:
                pass

        if best_station:
            return best_station

        # Fallback: nearest official Taiwan county center
        nearest_city = "高雄市"
        nearest_km = 1e9
        for city_name, (clat, clon) in TAIWAN_CITIES.items():
            d = _haversine_km(lat, lon, clat, clon)
            if d < nearest_km:
                nearest_km = d
                nearest_city = city_name
        return {"city": nearest_city, "station": "", "distance_km": round(nearest_km, 1)}
