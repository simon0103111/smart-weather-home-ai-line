"""Application configuration and Taiwan city normalization helpers."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
TAIPEI_TZ = timezone(timedelta(hours=8))


def _load_env_file(env_path: Path) -> None:
    """Load key=value pairs from .env without hard dependency on python-dotenv."""
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(env_path, override=False)
        return
    except ImportError:
        pass

    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


_load_env_file(BASE_DIR / ".env")


def now_taipei() -> datetime:
    """Return current timezone-aware datetime in Asia/Taipei (UTC+8)."""
    return datetime.now(TAIPEI_TZ)


def _resolve_db_path(raw_path: str) -> Path:
    path = Path(raw_path)
    if not path.is_absolute():
        path = BASE_DIR / path
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


class Config:
    LINE_CHANNEL_ACCESS_TOKEN: str = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    LINE_CHANNEL_SECRET: str = os.getenv("LINE_CHANNEL_SECRET", "").strip()
    LINE_USER_ID: str = os.getenv("LINE_USER_ID", "").strip()

    AI_API_BASE_URL: str = os.getenv(
        "AI_API_BASE_URL", "https://www.iai.nkust.edu.tw/aihub/v1"
    ).rstrip("/")
    AI_API_KEY: str = os.getenv("AI_API_KEY", "").strip()
    AI_MODEL_NAME: str = os.getenv("AI_MODEL_NAME", "Furen-std").strip() or "Furen-std"
    AI_FALLBACK_MODEL: str = (
        os.getenv("AI_FALLBACK_MODEL", "Furen-omni").strip() or "Furen-omni"
    )
    AI_TIMEOUT_SECONDS: float = float(os.getenv("AI_TIMEOUT_SECONDS", "20"))

    CWA_API_KEY: str = os.getenv("CWA_API_KEY", "").strip()
    MOENV_API_KEY: str = os.getenv("MOENV_API_KEY", "").strip()

    DEFAULT_CITY: str = os.getenv("DEFAULT_CITY", "高雄市").strip() or "高雄市"
    DEFAULT_STATION: str = os.getenv("DEFAULT_STATION", "左營").strip()
    DEFAULT_MORNING_TIME: str = (
        os.getenv("DEFAULT_MORNING_TIME", "06:00").strip() or "06:00"
    )

    FLASK_HOST: str = os.getenv("FLASK_HOST", "127.0.0.1").strip()
    FLASK_PORT: int = int(os.getenv("FLASK_PORT", "8080"))
    FLASK_SECRET_KEY: str = os.getenv(
        "FLASK_SECRET_KEY", "smart-weather-home-portable-key"
    )
    ADMIN_PASSWORD: str = os.getenv("ADMIN_PASSWORD", "nkust2026").strip() or "nkust2026"
    SQLITE_DB_PATH: Path = _resolve_db_path(os.getenv("SQLITE_DB_PATH", "data/app.db"))
    PUBLIC_WEB_URL: str = os.getenv("PUBLIC_WEB_URL", "").strip().rstrip("/")


# Official Taiwan city/county names required by CWA & MOENV APIs, plus lat/lon for fallback
TAIWAN_CITIES: dict[str, tuple[float, float]] = {
    "高雄市": (22.6273, 120.3014),
    "臺北市": (25.0330, 121.5654),
    "新北市": (25.0120, 121.4657),
    "桃園市": (24.9936, 121.3010),
    "臺中市": (24.1477, 120.6736),
    "臺南市": (22.9997, 120.2270),
    "基隆市": (25.1276, 121.7392),
    "新竹市": (24.8138, 120.9675),
    "新竹縣": (24.8387, 121.0177),
    "苗栗縣": (24.5602, 120.8214),
    "彰化縣": (24.0518, 120.5161),
    "南投縣": (23.9609, 120.9718),
    "雲林縣": (23.7092, 120.4313),
    "嘉義市": (23.4801, 120.4491),
    "嘉義縣": (23.4518, 120.2555),
    "屏東縣": (22.5519, 120.5487),
    "宜蘭縣": (24.7021, 121.7377),
    "花蓮縣": (23.9871, 121.6015),
    "臺東縣": (22.7583, 121.1444),
    "澎湖縣": (23.5711, 119.5793),
    "金門縣": (24.4493, 118.3767),
    "連江縣": (26.1505, 119.9499),
}

_CITY_ALIASES: dict[str, str] = {
    "高雄": "高雄市",
    "台北": "臺北市",
    "台北市": "臺北市",
    "臺北": "臺北市",
    "新北": "新北市",
    "桃園": "桃園市",
    "台中": "臺中市",
    "台中市": "臺中市",
    "臺中": "臺中市",
    "台南": "臺南市",
    "台南市": "臺南市",
    "臺南": "臺南市",
    "基隆": "基隆市",
    "新竹": "新竹市",
    "苗栗": "苗栗縣",
    "彰化": "彰化縣",
    "南投": "南投縣",
    "雲林": "雲林縣",
    "嘉義": "嘉義市",
    "屏東": "屏東縣",
    "宜蘭": "宜蘭縣",
    "花蓮": "花蓮縣",
    "台東": "臺東縣",
    "台東縣": "臺東縣",
    "臺東": "臺東縣",
    "澎湖": "澎湖縣",
    "金門": "金門縣",
    "馬祖": "連江縣",
    "連江": "連江縣",
}


def normalize_city_name(raw_city: str | None, default: str | None = None) -> str:
    """Normalize user-entered city strings (e.g. '高雄', '台北市') to official CWA names."""
    fallback = Config.DEFAULT_CITY if default is None else default
    if not raw_city:
        return fallback
    cleaned = raw_city.strip().replace("台", "臺")
    if cleaned in TAIWAN_CITIES:
        return cleaned
    if raw_city.strip() in _CITY_ALIASES:
        return _CITY_ALIASES[raw_city.strip()]
    if cleaned in _CITY_ALIASES:
        return _CITY_ALIASES[cleaned]
    for official in TAIWAN_CITIES:
        if official in cleaned or official[:2] in cleaned:
            return official
    return fallback
