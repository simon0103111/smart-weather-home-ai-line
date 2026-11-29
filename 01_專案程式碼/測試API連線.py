"""One-click live connectivity check for CWA, MOENV, NKUST IAI Hub, and LINE API."""

from __future__ import annotations

import sys
from pathlib import Path
import requests

_APP_ROOT = str(Path(__file__).resolve().parent)
if _APP_ROOT not in sys.path:
    sys.path.insert(0, _APP_ROOT)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from config import Config
from services.ai_service import AIService
from services.weather_service import WeatherService


def main() -> None:
    print("========================================")
    print("  專題外部 API 一鍵連線診斷工具")
    print("========================================\n")

    # 1. Weather & Air Quality
    print("[1/4] 測試中央氣象署 (CWA) 與環境部 (MOENV) - 高雄市 ...")
    ws = WeatherService()
    data = ws.get_weather_and_air(city=Config.DEFAULT_CITY, station=Config.DEFAULT_STATION, force_refresh=True)
    print(f"  氣象來源：{data['weather_source']} | 天氣：{data['wx']} | {data['min_temp']}~{data['max_temp']}°C | 降雨：{data['pop']}%")
    print(f"  空品來源：{data['air_source']} | 測站：{data['station']} | PM2.5：{data['pm25']} | AQI：{data['aqi']} ({data['air_status']})\n")

    # 2. NKUST IAI Hub Models list
    print("[2/4] 測試高科大 IAI Hub 可用模型清單 (/v1/models) ...")
    if not Config.AI_API_KEY:
        print("  ⚠️ 未設定 AI_API_KEY")
    else:
        try:
            r = requests.get(
                f"{Config.AI_API_BASE_URL}/models",
                headers={"Authorization": f"Bearer {Config.AI_API_KEY}", "accept": "application/json"},
                timeout=8,
            )
            print(f"  HTTP {r.status_code}")
            if r.status_code == 200:
                models = [m.get("id") for m in r.json().get("data", [])]
                print(f"  此金鑰可用模型：{models}")
            else:
                print(f"  回應內容：{r.text[:200]}")
        except Exception as exc:
            print(f"  ❌ 連線失敗：{exc}")
    print()

    # 3. NKUST IAI Hub Chat Completion
    print(f"[3/4] 測試高科大 AI 對話 ({Config.AI_MODEL_NAME}) ...")
    ai = AIService()
    advice, src = ai.generate_grounded_advice(data, user_question="今天高雄出門需要帶傘嗎？")
    print(f"  建議來源：{src}")
    print(f"  AI 回覆：{advice}\n")

    # 4. LINE Bot Info
    print("[4/4] 測試 LINE Messaging API Channel Access Token ...")
    if not Config.LINE_CHANNEL_ACCESS_TOKEN:
        print("  ⚠️ 未設定 LINE_CHANNEL_ACCESS_TOKEN")
    else:
        try:
            r = requests.get(
                "https://api.line.me/v2/bot/info",
                headers={"Authorization": f"Bearer {Config.LINE_CHANNEL_ACCESS_TOKEN}"},
                timeout=8,
            )
            if r.status_code == 200:
                info = r.json()
                print(f"  ✅ LINE Bot 連線成功！名稱：{info.get('displayName')} (basicId: {info.get('basicId')})")
            else:
                print(f"  ❌ HTTP {r.status_code}: {r.text[:200]}")
        except Exception as exc:
            print(f"  ❌ 連線失敗：{exc}")

    print("\n診斷完成！")


if __name__ == "__main__":
    main()
