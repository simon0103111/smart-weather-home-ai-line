"""Flask Web Dashboard, Personal Portal (/my), Admin Console (/admin), Room (/room), and LINE Webhook."""

from __future__ import annotations

import atexit
import os
import socket
import sys
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote

_APP_ROOT = str(Path(__file__).resolve().parent)
if _APP_ROOT not in sys.path:
    sys.path.insert(0, _APP_ROOT)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from flask import Flask, jsonify, redirect, render_template, request, session, url_for
from itsdangerous import BadSignature, URLSafeSerializer

from config import Config, TAIWAN_CITIES, normalize_city_name, now_taipei
from db import Database
from services.ai_service import AIService
from services.home_service import HomeService
from services.line_service import (
    LineService,
    attach_quick_reply,
    build_events_flex_message,
    build_weather_flex_message,
    default_weather_quick_replies,
    onboarding_quick_replies,
    verify_line_signature,
)
from services.scheduler_service import SchedulerService
from services.weather_service import WeatherService

app = Flask(__name__)
app.secret_key = Config.FLASK_SECRET_KEY
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0

_token_signer = URLSafeSerializer(Config.FLASK_SECRET_KEY, salt="smart-home-user-portal-v1")

db = Database()
weather_service = WeatherService()
ai_service = AIService()
line_service = LineService(db)
home_service = HomeService(db)
scheduler_service = SchedulerService(db, weather_service, ai_service, line_service)

_scheduler_started = False


def make_user_token(user_id: str) -> str:
    return _token_signer.dumps({"uid": (user_id or "").strip()})


def verify_user_token(token: str | None) -> str | None:
    if not token:
        return None
    try:
        data = _token_signer.loads(token.strip())
        uid = str(data.get("uid", "")).strip()
        return uid or None
    except BadSignature:
        return None


def _personal_urls(public_url: str, user_id: str) -> tuple[str, str]:
    """Return (personal_portal_url, personal_room_url) if public_url & user_id are available."""
    if not public_url or not public_url.startswith("https://") or not user_id:
        return "", ""
    tok = quote(make_user_token(user_id), safe="")
    return f"{public_url}/my?token={tok}", f"{public_url}/room?token={tok}"


def ensure_scheduler_started() -> None:
    global _scheduler_started
    if _scheduler_started:
        return
    if os.environ.get("DISABLE_SCHEDULER") == "1":
        return
    scheduler_service.start()
    _scheduler_started = True


atexit.register(scheduler_service.shutdown)
if __name__ != "__main__":
    ensure_scheduler_started()


def build_help_text() -> str:
    return (
        "👋 您好！我是【智慧生活與模擬家居管家】，支援文字、語音與定位：\n"
        "1️⃣ 查天氣與 36 小時趨勢：「今天天氣」、「那明天呢？」、「台北要帶傘嗎」\n"
        "2️⃣ 🎙️ 直接按麥克風「用語音說」就能查天氣或建立行事曆！\n"
        "3️⃣ 📍 點左下角「＋ → 位置資訊」自動找離你最近的空氣測站！\n"
        "4️⃣ 🔁 單次／重複提醒：「30分鐘後出門，10分鐘前提醒」、「每天晚上10點提醒吃藥」、「每週一早上8點提醒開會」\n"
        "5️⃣ ⏰ 個人設定與家電門檻：「每天早上7點推播」、「我的設定」、「到家26度開冷氣」、「出門32度開冷氣」\n"
        "6️⃣ 🏠 智慧家居聯動：「我到家了」、「我出門了」、「開冷氣」、「關燈」\n"
        "7️⃣ 🤖 自由 AI 對話與即時連網：直接聊天問答，或說「上網查今天新聞」、「幫我查 2026 台灣連假」"
    )


def _parse_optional_float(body: dict[str, Any], key: str, lo: float, hi: float) -> float | None:
    if key not in body or body[key] is None or str(body[key]).strip() == "":
        return None
    try:
        val = float(body[key])
    except (TypeError, ValueError):
        return None
    return max(lo, min(hi, val))


def handle_user_command(text: str, source_user_id: str = "", force_web: bool = False) -> dict[str, Any]:
    """Shared multi-user command processor for LINE text/voice and Web AI test box."""
    settings = db.get_settings()
    sub = db.get_subscriber(source_user_id) if source_user_id else None
    default_city = (sub.get("city") if sub else None) or settings.get("city", Config.DEFAULT_CITY)
    default_station = (sub.get("station") if sub else "") or (
        settings.get("station", "") if default_city == settings.get("city") else ""
    )
    public_url = settings.get("public_web_url") or Config.PUBLIC_WEB_URL
    my_url, my_room_url = _personal_urls(public_url, source_user_id)

    if force_web:
        parsed: dict[str, Any] = {"intent": "ai_chat", "force_web": True, "question": text, "parser": "web_forced"}
    else:
        parsed = ai_service.parse_user_intent(
            text, default_city=default_city, user_id=source_user_id
        )
    intent = parsed.get("intent", "help")

    if intent == "get_my_prefs":
        target_uid = source_user_id or settings.get("line_user_id", Config.LINE_USER_ID)
        cur = db.get_subscriber(target_uid) if target_uid else None
        hp = db.get_effective_home_prefs(target_uid)
        mt = (cur.get("morning_time") if cur else None) or settings.get("morning_time", "06:00")
        ct = (cur.get("city") if cur else None) or default_city
        st = (cur.get("station") if cur else "") or "自動對應"
        alert_on = bool(cur.get("alert_enabled", 1)) if cur else True
        pending_cnt = len(db.list_events(include_notified=False, user_id=target_uid or None))
        mt_label = "已關閉" if mt.upper() == "OFF" else f"每天 {mt}"
        away_str = f"≥ {hp['away_temp_threshold']:g}°C 維持開冷氣" if hp["away_temp_threshold"] > 0 else "一律全部關閉"
        reply_text = (
            f"⚙️【您的專屬個人設定】\n"
            f"⏰ 專屬早安晨報：{mt_label}\n"
            f"📍 專屬城市／測站：{ct}（{st}）\n"
            f"🚨 異常天氣主動警示：{'開啟中' if alert_on else '已關閉'}\n"
            f"🏠 到家自動門檻：冷氣 ≥ {hp['temp_threshold']:g}°C｜PM2.5 ≥ {hp['pm25_threshold']:g}｜降雨 ≥ {hp['pop_threshold']:g}%｜開燈：{'開' if hp['home_auto_light'] else '關'}\n"
            f"🚪 出門自動規則：{away_str}\n"
            f"📅 待提醒行事曆：{pending_cnt} 筆\n"
            f"💡 可直接說「到家26度開冷氣」、「出門32度開冷氣」、「每天早上7點推播」或點下方專屬網頁修改！"
        )
        if my_url:
            reply_text += f"\n🌐 我的專屬管理頁：{my_url}\n🏠 我的專屬智慧客廳：{my_room_url}"
        msg = attach_quick_reply({"type": "text", "text": reply_text}, onboarding_quick_replies())
        return {"intent": intent, "parsed": parsed, "reply_text": reply_text, "messages": [msg]}

    if intent == "set_my_prefs":
        target_uid = source_user_id or settings.get("line_user_id", Config.LINE_USER_ID)
        new_mt = parsed.get("morning_time")
        new_city = parsed.get("city") or None
        new_alert = parsed.get("alert_enabled") if "alert_enabled" in parsed else None
        new_temp_th = parsed.get("temp_threshold") if "temp_threshold" in parsed else None
        new_pm25_th = parsed.get("pm25_threshold") if "pm25_threshold" in parsed else None
        new_pop_th = parsed.get("pop_threshold") if "pop_threshold" in parsed else None
        new_auto_light = parsed.get("home_auto_light") if "home_auto_light" in parsed else None
        new_away_temp = parsed.get("away_temp_threshold") if "away_temp_threshold" in parsed else None
        updated_sub = db.update_subscriber_prefs(
            target_uid,
            morning_time=new_mt if new_mt else None,
            city=normalize_city_name(new_city) if new_city else None,
            alert_enabled=bool(new_alert) if new_alert is not None else None,
            temp_threshold=float(new_temp_th) if new_temp_th is not None else None,
            pm25_threshold=float(new_pm25_th) if new_pm25_th is not None else None,
            pop_threshold=float(new_pop_th) if new_pop_th is not None else None,
            home_auto_light=bool(new_auto_light) if new_auto_light is not None else None,
            away_temp_threshold=float(new_away_temp) if new_away_temp is not None else None,
        )
        hp = db.get_effective_home_prefs(target_uid)
        mt_val = (updated_sub or {}).get("morning_time", "06:00")
        ct_val = (updated_sub or {}).get("city", default_city)
        al_val = bool((updated_sub or {}).get("alert_enabled", 1))
        mt_label = "已關閉" if mt_val.upper() == "OFF" else f"每天 {mt_val}"
        away_str = f"≥ {hp['away_temp_threshold']:g}°C 開冷氣" if hp["away_temp_threshold"] > 0 else "全部關閉"
        reply_text = (
            f"✅ 已更新您的專屬設定（不影響其他好友）！\n"
            f"⏰ 早安晨報：{mt_label}｜📍 {ct_val}\n"
            f"🚨 異常氣象警示：{'開啟' if al_val else '關閉'}\n"
            f"🏠 到家門檻：冷氣 ≥ {hp['temp_threshold']:g}°C｜PM2.5 ≥ {hp['pm25_threshold']:g}｜降雨 ≥ {hp['pop_threshold']:g}%｜開燈：{'開' if hp['home_auto_light'] else '關'}\n"
            f"🚪 出門規則：{away_str}"
        )
        msg = attach_quick_reply({"type": "text", "text": reply_text}, default_weather_quick_replies())
        return {
            "intent": intent,
            "parsed": parsed,
            "reply_text": reply_text,
            "messages": [msg],
            "subscriber": updated_sub,
        }

    if intent == "create_event":
        title = parsed.get("title", "提醒事項")
        remind_at = parsed.get("remind_at", "")
        event_time = parsed.get("event_time", remind_at)
        adv_mins = int(parsed.get("advance_minutes") or 0)
        repeat_rule = str(parsed.get("repeat_rule") or "")
        include_weather = bool(parsed.get("include_weather"))

        now_dt = now_taipei()
        try:
            rem_dt = datetime.strptime(remind_at, "%Y-%m-%d %H:%M").replace(tzinfo=now_dt.tzinfo)
        except ValueError:
            rem_dt = None

        if rem_dt is None or rem_dt < now_dt - timedelta(minutes=1):
            warn_text = (
                f"⚠️ 計算出的提醒時間（{remind_at or '無效時間'}）已經在過去了！\n"
                f"目前時間是 {now_dt.strftime('%Y-%m-%d %H:%M')}，請再確認一次時間後重新輸入喔。"
            )
            return {
                "intent": "create_event_rejected",
                "parsed": parsed,
                "reply_text": warn_text,
                "messages": [{"type": "text", "text": warn_text}],
            }

        event = db.add_event(
            title=title,
            remind_at=remind_at,
            source="line_ai",
            user_id=source_user_id,
            repeat_rule=repeat_rule,
        )
        adv_note = f"（原訂 {event_time[-5:]}，已設定提前 {adv_mins} 分鐘）\n" if adv_mins > 0 else ""
        rep_note = "🔁 週期：每天重複\n" if repeat_rule == "daily" else ("🔁 週期：每週重複\n" if repeat_rule == "weekly" else "")
        reply_text = (
            f"✅ 已為您建立個人行事曆提醒！\n"
            f"📌 事項：{event['title']}\n"
            f"{adv_note}{rep_note}"
            f"🕒 提醒時間：{event['remind_at']}\n"
            f"（時間到會自動推播通知，並附上最新天氣與 10 分鐘貪睡按鈕！）"
        )
        first_msg = attach_quick_reply(
            {"type": "text", "text": reply_text},
            [
                {"type": "action", "action": {"type": "message", "label": "⏰ 提早 10 分鐘", "text": "幫我把提醒提早10分鐘"}},
                {"type": "action", "action": {"type": "message", "label": "📅 查看我的行程", "text": "行程"}},
                {"type": "action", "action": {"type": "message", "label": "🗑️ 取消剛剛的提醒", "text": "取消剛剛的提醒"}},
            ],
        )
        out_messages: list[dict[str, Any]] = [first_msg]

        if include_weather:
            weather = weather_service.get_weather_and_air(city=default_city, station=default_station)
            advice, _ = ai_service.generate_grounded_advice(weather, user_question=text)
            flex = build_weather_flex_message(
                weather=weather,
                advice=advice,
                title_prefix="順便送上即時天氣",
                web_url=my_url or public_url,
            )
            out_messages.append(flex)
            reply_text += f"\n\n🌤 {weather['city']}：{weather['wx']} {weather['min_temp']:.0f}~{weather['max_temp']:.0f}°C｜降雨 {weather['pop']:.0f}%｜PM2.5 {weather.get('pm25') or '-'} μg/m³"

        return {
            "intent": intent,
            "parsed": parsed,
            "reply_text": reply_text,
            "messages": out_messages,
            "event": event,
        }

    if intent == "update_event":
        latest = db.get_latest_pending_event(user_id=source_user_id or None)
        if not latest:
            reply_text = "📅 目前沒有待推播的行事曆可以修改喔！請先建立一筆提醒。"
            return {"intent": intent, "parsed": parsed, "reply_text": reply_text, "messages": [{"type": "text", "text": reply_text}]}

        now_dt = now_taipei()
        old_str = latest["remind_at"]
        old_dt = datetime.strptime(old_str, "%Y-%m-%d %H:%M").replace(tzinfo=now_dt.tzinfo)
        shift_mins = int(parsed.get("shift_minutes") or 0)
        new_str_raw = str(parsed.get("new_remind_at") or "").strip()

        if new_str_raw and len(new_str_raw) == 16:
            new_dt = datetime.strptime(new_str_raw, "%Y-%m-%d %H:%M").replace(tzinfo=now_dt.tzinfo)
        elif shift_mins != 0:
            new_dt = old_dt + timedelta(minutes=shift_mins)
        else:
            reply_text = "請告訴我要提早或延後幾分鐘，例如：「幫我把提醒提早10分鐘」。"
            return {"intent": intent, "parsed": parsed, "reply_text": reply_text, "messages": [{"type": "text", "text": reply_text}]}

        if new_dt < now_dt - timedelta(minutes=1):
            reply_text = (
                f"⚠️ 調整後的時間（{new_dt.strftime('%Y-%m-%d %H:%M')}）已經早於現在時間（{now_dt.strftime('%H:%M')}），"
                f"因此維持原提醒時間：{old_str}。"
            )
            return {"intent": intent, "parsed": parsed, "reply_text": reply_text, "messages": [{"type": "text", "text": reply_text}]}

        new_str = new_dt.strftime("%Y-%m-%d %H:%M")
        updated = db.update_event_remind_at(latest["id"], new_str)
        action_desc = f"已提早 {abs(shift_mins)} 分鐘" if shift_mins < 0 else (f"已延後 {shift_mins} 分鐘" if shift_mins > 0 else "已更新時間")
        reply_text = (
            f"✅ 已為您調整行事曆提醒（{action_desc}）！\n"
            f"📌 事項：{updated['title']}\n"
            f"🕒 {old_str} → {updated['remind_at']}"
        )
        return {"intent": intent, "parsed": parsed, "reply_text": reply_text, "messages": [{"type": "text", "text": reply_text}], "event": updated}

    if intent == "delete_event":
        latest = db.get_latest_pending_event(user_id=source_user_id or None)
        if not latest:
            reply_text = "📅 目前沒有待提醒的行程可以取消。"
        else:
            db.delete_event(latest["id"])
            reply_text = f"🗑️ 已取消提醒：【{latest['title']}】（原時間：{latest['remind_at']}）。"
        return {"intent": intent, "parsed": parsed, "reply_text": reply_text, "messages": [{"type": "text", "text": reply_text}]}

    if intent == "query_weather":
        city = parsed.get("city", default_city)
        day = parsed.get("day", "today")
        if source_user_id:
            ai_service.remember_context(source_user_id, last_city=city, last_day=day)

        station = default_station if city == default_city else ""
        weather = weather_service.get_weather_and_air(city=city, station=station, day=day)
        today_events = (
            db.list_today_events(now_taipei().strftime("%Y-%m-%d"), user_id=source_user_id or None)
            if day == "today"
            else []
        )
        advice, advice_source = ai_service.generate_grounded_advice(
            weather, user_question=text, today_events=today_events
        )
        pm25 = weather.get("pm25")
        pm25_str = f"{pm25:.0f} μg/m³ ({weather['air_status']})" if pm25 is not None else "無資料"
        reply_text = (
            f"🌤【{weather['city']}{weather['day_label']}天氣與空品】\n"
            f"天氣：{weather['wx']}（{weather['min_temp']:.0f}~{weather['max_temp']:.0f}°C）\n"
            f"降雨機率：{weather['pop']:.0f}%｜{weather.get('rain_gear', '')}\n"
            f"PM2.5（{weather['station']}）：{pm25_str}\n"
            f"🤖 AI 建議：{advice}"
        )
        flex = build_weather_flex_message(
            weather=weather,
            advice=advice,
            title_prefix=f"{weather['day_label']}天氣查詢",
            events=today_events if day == "today" else None,
            web_url=my_url or public_url,
        )
        flex = attach_quick_reply(flex, default_weather_quick_replies())
        return {
            "intent": intent,
            "parsed": parsed,
            "advice_source": advice_source,
            "reply_text": reply_text,
            "messages": [flex],
            "weather": weather,
        }

    if intent == "home_arrive":
        weather = weather_service.get_weather_and_air(city=default_city, station=default_station)
        result = home_service.activate_home_arrival_mode(weather, user_id=source_user_id or None)
        room_hint = f"\n🏠 觀看您的專屬智慧客廳：{my_room_url}" if my_room_url else ""
        reply_text = result["summary"] + "\n📡 實景客廳與模擬裝置已即時同步！" + room_hint
        msg = attach_quick_reply(
            {"type": "text", "text": reply_text},
            [
                {"type": "action", "action": {"type": "message", "label": "🚪 離家全部關閉", "text": "我出門了"}},
                {"type": "action", "action": {"type": "message", "label": "🌤️ 看今日天氣", "text": "今天天氣"}},
            ],
        )
        return {"intent": intent, "parsed": parsed, "reply_text": reply_text, "messages": [msg], "devices": result["devices"]}

    if intent == "home_leave":
        weather = weather_service.get_weather_and_air(city=default_city, station=default_station)
        result = home_service.activate_away_mode(user_id=source_user_id or None, weather=weather)
        reply_text = result["summary"] + "\n📡 實景客廳與模擬家電已即時同步！"
        return {"intent": intent, "parsed": parsed, "reply_text": reply_text, "messages": [{"type": "text", "text": reply_text}], "devices": result["devices"]}

    if intent == "home_control":
        dev_id = parsed.get("device", "")
        is_on = parsed.get("action") == "on"
        updated = home_service.set_device(dev_id, is_on, mode="line_manual", user_id=source_user_id or None)
        if updated:
            state_str = "開啟 🟢" if is_on else "關閉 ⚫"
            room_hint = f"\n🏠 查看客廳：{my_room_url}" if my_room_url else ""
            reply_text = f"🏠 已透過 LINE 將【{updated['name']}】切換為：{state_str}{room_hint}"
        else:
            reply_text = "找不到指定的模擬家電，可控制：客廳電燈、冷氣、空氣清淨機、除濕機。"
        return {"intent": intent, "parsed": parsed, "reply_text": reply_text, "messages": [{"type": "text", "text": reply_text}]}

    if intent == "list_events":
        pending = db.list_events(include_notified=False, user_id=source_user_id or None)
        if not pending:
            reply_text = "📅 目前沒有待提醒的行事曆事項。您可以直接打字或用語音說「明天下午三點提醒我交報告」或「每天晚上10點提醒我吃藥」！"
            msg = attach_quick_reply({"type": "text", "text": reply_text}, default_weather_quick_replies())
            return {"intent": intent, "parsed": parsed, "reply_text": reply_text, "messages": [msg]}

        lines = [f"• {e['remind_at']}  {e['title']}" for e in pending[:10]]
        reply_text = "📅【您的待提醒行事曆清單】\n" + "\n".join(lines)
        flex = attach_quick_reply(
            build_events_flex_message(pending, personal_url=my_url or public_url),
            default_weather_quick_replies(),
        )
        return {"intent": intent, "parsed": parsed, "reply_text": reply_text, "messages": [flex]}

    if intent == "ai_chat":
        chat_res = ai_service.chat_with_optional_web(
            text,
            user_id=source_user_id,
            default_city=default_city,
            force_web=bool(force_web or parsed.get("force_web")),
        )
        reply_text = chat_res["reply_text"]
        msg = attach_quick_reply(
            {"type": "text", "text": reply_text},
            [
                {"type": "action", "action": {"type": "message", "label": "🌤️ 今天天氣", "text": "今天天氣"}},
                {"type": "action", "action": {"type": "message", "label": "🏠 我到家了", "text": "我到家了"}},
                {"type": "action", "action": {"type": "message", "label": "⚙️ 我的設定", "text": "我的設定"}},
                {"type": "action", "action": {"type": "message", "label": "📖 指令說明", "text": "說明"}},
            ],
        )
        return {
            "intent": "ai_chat",
            "parsed": parsed,
            "reply_text": reply_text,
            "used_web": chat_res.get("used_web", False),
            "sources": chat_res.get("sources", []),
            "model": chat_res.get("model", ""),
            "messages": [msg],
        }

    help_text = build_help_text()
    msg = attach_quick_reply({"type": "text", "text": help_text}, onboarding_quick_replies())
    return {"intent": "help", "parsed": parsed, "reply_text": help_text, "messages": [msg]}


# ==================== Admin Auth Helpers ====================
def _is_direct_local_host() -> bool:
    """True ONLY when accessed directly from owner's PC (127.0.0.1 or VirtualBox NAT host 10.0.2.2, never Cloudflare)."""
    if request.headers.get("CF-Connecting-IP"):
        return False
    xff = (request.headers.get("X-Forwarded-For") or "").strip()
    if xff:
        first_ip = xff.split(",")[0].strip()
        return first_ip in ("127.0.0.1", "::1", "10.0.2.2")
    return (request.remote_addr or "") in ("127.0.0.1", "::1", "10.0.2.2")


def is_admin_authenticated() -> bool:
    return bool(session.get("is_admin")) or _is_direct_local_host()


def require_admin(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not is_admin_authenticated():
            return jsonify({"ok": False, "error": "需要管理員權限，請先至 /admin 登入"}), 401
        return fn(*args, **kwargs)

    return wrapper


# ==================== Web Pages ====================
@app.route("/")
def index() -> str:
    return render_template(
        "index.html",
        cities=list(TAIWAN_CITIES.keys()),
        ai_model=Config.AI_MODEL_NAME,
        is_admin=is_admin_authenticated(),
    )


@app.route("/room")
def smart_room() -> str:
    """Smart Living Room simulator: supports personal room (?token=...) OR shared demo room."""
    token = request.args.get("token", "").strip()
    uid = verify_user_token(token)
    sub = db.get_subscriber(uid) if uid else None
    owner_label = (sub.get("display_name") or "個人專屬") if sub else ""
    return render_template(
        "room.html",
        room_token=token if uid else "",
        owner_label=owner_label,
    )


@app.route("/my")
def my_portal() -> Any:
    """Personal signed Magic-Link portal so each friend can manage ONLY their own settings/calendar/room."""
    token = request.args.get("token", "").strip()
    uid = verify_user_token(token)
    if not uid:
        return (
            "<h2>🔒 連結無效或缺少個人憑證</h2>"
            "<p>請在手機 LINE 對機器人輸入「<strong>我的設定</strong>」，點擊專屬連結即可進入您的個人頁面！</p>"
            "<p><a href='/'>返回公共操作首頁</a></p>",
            403,
        )
    sub = db.get_subscriber(uid) or {}
    return render_template(
        "my_portal.html",
        token=token,
        display_name=sub.get("display_name") or "好友",
        cities=list(TAIWAN_CITIES.keys()),
    )


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login() -> Any:
    if is_admin_authenticated():
        return redirect(url_for("admin_panel"))
    error = ""
    if request.method == "POST":
        pwd = str(request.form.get("password", "")).strip()
        if pwd == Config.ADMIN_PASSWORD:
            session["is_admin"] = True
            return redirect(url_for("admin_panel"))
        error = "密碼錯誤，請重新輸入管理員密碼。"
    return render_template("admin_login.html", error=error)


@app.route("/admin/logout", methods=["POST", "GET"])
def admin_logout() -> Any:
    session.pop("is_admin", None)
    return redirect(url_for("index"))


@app.route("/admin")
def admin_panel() -> Any:
    if not is_admin_authenticated():
        return redirect(url_for("admin_login"))
    return render_template(
        "admin.html",
        cities=list(TAIWAN_CITIES.keys()),
        ai_model=Config.AI_MODEL_NAME,
        is_local=_is_direct_local_host(),
    )


@app.route("/health")
def health() -> Any:
    settings = db.get_settings()
    public_url = settings.get("public_web_url") or Config.PUBLIC_WEB_URL
    return jsonify(
        {
            "status": "ok",
            "runtime_env": "Ubuntu Linux VM" if os.name != "nt" else "Windows",
            "hostname": socket.gethostname(),
            "time_taipei": now_taipei().strftime("%Y-%m-%d %H:%M:%S"),
            "scheduler": scheduler_service.engine_name,
            "ai_model": Config.AI_MODEL_NAME,
            "public_web_url": public_url,
            "webhook_synced": settings.get("webhook_synced", "") == "1",
            "webhook_active": settings.get("webhook_active", "") == "1",
            "webhook_detail": settings.get("webhook_detail", ""),
            "has_line_token": bool(Config.LINE_CHANNEL_ACCESS_TOKEN),
            "has_line_secret": bool(Config.LINE_CHANNEL_SECRET),
            "has_ai_key": bool(Config.AI_API_KEY),
            "has_cwa_key": bool(Config.CWA_API_KEY),
            "has_moenv_key": bool(Config.MOENV_API_KEY),
        }
    )


@app.route("/api/system/public-url", methods=["GET", "POST"])
def api_system_public_url() -> Any:
    if request.method == "GET":
        s = db.get_settings()
        return jsonify(
            {
                "public_web_url": s.get("public_web_url") or Config.PUBLIC_WEB_URL,
                "webhook_synced": s.get("webhook_synced", "") == "1",
                "webhook_active": s.get("webhook_active", "") == "1",
                "webhook_detail": s.get("webhook_detail", ""),
            }
        )

    body = request.get_json(silent=True) or {}
    url = str(body.get("public_web_url", "")).strip().rstrip("/")
    auto_sync = bool(body.get("auto_sync_webhook", True))
    db.set_setting("public_web_url", url)

    sync_res: dict[str, Any] = {"ok": False, "active": False, "detail": "未執行同步"}
    if auto_sync and url.startswith("https://"):
        sync_res = line_service.sync_webhook_endpoint(f"{url}/callback")
        db.update_settings(
            {
                "webhook_synced": "1" if sync_res.get("ok") else "0",
                "webhook_active": "1" if sync_res.get("active") else "0",
                "webhook_detail": str(sync_res.get("detail", "")),
            }
        )
    return jsonify({"ok": True, "public_web_url": url, "webhook": sync_res})


# ==================== Personal Portal APIs (/api/my/*) ====================
def _extract_portal_uid() -> str | None:
    tok = request.args.get("token") or (request.get_json(silent=True) or {}).get("token")
    return verify_user_token(tok)


@app.route("/api/my/prefs", methods=["GET", "POST"])
def api_my_prefs() -> Any:
    uid = _extract_portal_uid()
    if not uid:
        return jsonify({"ok": False, "error": "無效的個人憑證"}), 403
    if request.method == "GET":
        sub = db.get_subscriber(uid)
        if not sub:
            db.upsert_subscriber(uid)
            sub = db.get_subscriber(uid)
        return jsonify({"ok": True, "subscriber": sub, "effective_home_prefs": db.get_effective_home_prefs(uid)})

    body = request.get_json(silent=True) or {}
    mt = str(body.get("morning_time", "")).strip() if "morning_time" in body else None
    city = normalize_city_name(body.get("city")) if body.get("city") else None
    station = str(body.get("station", "")).strip() if "station" in body else None
    alert_enabled = bool(body["alert_enabled"]) if "alert_enabled" in body else None
    temp_th = _parse_optional_float(body, "temp_threshold", 16.0, 38.0)
    pm25_th = _parse_optional_float(body, "pm25_threshold", 5.0, 200.0)
    pop_th = _parse_optional_float(body, "pop_threshold", 10.0, 100.0)
    home_auto_light = bool(body["home_auto_light"]) if "home_auto_light" in body else None
    away_temp_th = _parse_optional_float(body, "away_temp_threshold", 0.0, 40.0)
    if mt is not None and mt.upper() != "OFF" and not (len(mt) == 5 and mt[2] == ":"):
        return jsonify({"ok": False, "error": "時間格式需為 HH:MM 或 OFF"}), 400

    updated = db.update_subscriber_prefs(
        uid,
        morning_time=mt,
        city=city,
        station=station,
        alert_enabled=alert_enabled,
        temp_threshold=temp_th,
        pm25_threshold=pm25_th,
        pop_threshold=pop_th,
        home_auto_light=home_auto_light,
        away_temp_threshold=away_temp_th,
    )
    return jsonify({"ok": True, "subscriber": updated, "effective_home_prefs": db.get_effective_home_prefs(uid)})


@app.route("/api/my/events", methods=["GET", "POST"])
def api_my_events() -> Any:
    uid = _extract_portal_uid()
    if not uid:
        return jsonify({"ok": False, "error": "無效的個人憑證"}), 403
    if request.method == "GET":
        evs = db.list_events(include_notified=True, user_id=uid, include_shared=False)
        return jsonify({"ok": True, "events": evs})

    body = request.get_json(silent=True) or {}
    title = str(body.get("title", "")).strip()
    remind_at = str(body.get("remind_at", "")).strip().replace("T", " ")[:16]
    repeat_rule = str(body.get("repeat_rule", "")).strip()
    if not title or len(remind_at) != 16:
        return jsonify({"ok": False, "error": "請填入事項名稱與提醒時間"}), 400
    ev = db.add_event(title=title, remind_at=remind_at, source="my_portal", user_id=uid, repeat_rule=repeat_rule)
    return jsonify({"ok": True, "event": ev}), 201


@app.route("/api/my/events/<int:event_id>", methods=["DELETE"])
def api_my_delete_event(event_id: int) -> Any:
    uid = _extract_portal_uid()
    if not uid:
        return jsonify({"ok": False, "error": "無效的個人憑證"}), 403
    ok = db.delete_event(event_id, user_id=uid)
    return jsonify({"ok": ok}), (200 if ok else 404)


@app.route("/api/my/events/<int:event_id>/snooze", methods=["POST"])
def api_my_snooze_event(event_id: int) -> Any:
    uid = _extract_portal_uid()
    if not uid:
        return jsonify({"ok": False, "error": "無效的個人憑證"}), 403
    ev = db.get_event(event_id)
    if not ev or ev.get("user_id") != uid:
        return jsonify({"ok": False, "error": "找不到您的行程"}), 404
    updated = db.snooze_event(event_id, minutes=10)
    return jsonify({"ok": bool(updated), "event": updated})


# ==================== Weather & Settings APIs ====================
@app.route("/api/weather", methods=["GET"])
def api_weather() -> Any:
    settings = db.get_settings()
    uid = verify_user_token(request.args.get("token"))
    sub = db.get_subscriber(uid) if uid else None
    city = request.args.get("city") or (sub.get("city") if sub else None) or settings.get("city", Config.DEFAULT_CITY)
    station = request.args.get("station")
    if station is None:
        if sub and normalize_city_name(city) == sub.get("city"):
            station = sub.get("station", "")
        elif normalize_city_name(city) == settings.get("city"):
            station = settings.get("station", "")
    day = request.args.get("day", "today")
    refresh = request.args.get("refresh", "0") == "1"
    with_ai = request.args.get("ai", "0") == "1"

    weather = weather_service.get_weather_and_air(
        city=city, station=station or "", day=day, force_refresh=refresh
    )
    if with_ai:
        if uid:
            today_events = db.list_today_events(now_taipei().strftime("%Y-%m-%d"), user_id=uid)
        elif is_admin_authenticated():
            today_events = db.list_today_events(now_taipei().strftime("%Y-%m-%d"))
        else:
            today_events = []
        advice, advice_source = ai_service.generate_grounded_advice(
            weather, today_events=today_events
        )
        weather["ai_advice"] = advice
        weather["advice_source"] = advice_source
    else:
        weather["ai_advice"] = weather["rule_advice"]
        weather["advice_source"] = "rule_instant"
    return jsonify(weather)


@app.route("/api/weather/push-line", methods=["POST"])
@require_admin
def api_weather_push_line() -> Any:
    body = request.get_json(silent=True) or {}
    settings = db.get_settings()
    city = normalize_city_name(body.get("city"), default=settings.get("city", Config.DEFAULT_CITY))
    station = settings.get("station", "") if city == settings.get("city") else ""
    user_id = settings.get("line_user_id", Config.LINE_USER_ID)
    public_url = settings.get("public_web_url") or Config.PUBLIC_WEB_URL
    req_mode = str(body.get("push_mode", "")).strip()
    if req_mode in ("single", "broadcast"):
        db.set_setting("push_mode", req_mode)
        push_mode = req_mode
    else:
        push_mode = settings.get("push_mode", "single")

    weather = weather_service.get_weather_and_air(
        city=city, station=station, day="today", force_refresh=False
    )
    advice, advice_source = ai_service.generate_grounded_advice(
        weather, user_question=f"請整理 {city} 即時天氣與 PM2.5 出門建議"
    )
    pm25 = weather.get("pm25")
    pm25_str = f"{pm25:.0f} μg/m³ ({weather['air_status']})" if pm25 is not None else "無資料"
    plain_text = (
        f"🌤【即時天氣與 PM2.5 推播｜{weather['city']}】\n"
        f"天氣：{weather['wx']}\n"
        f"氣溫：{weather['min_temp']:.0f}°C ~ {weather['max_temp']:.0f}°C\n"
        f"降雨機率：{weather['pop']:.0f}%\n"
        f"PM2.5 ({weather['station']})：{pm25_str}\n"
        f"🤖 AI 建議：{advice}"
    )
    flex_msg = build_weather_flex_message(
        weather=weather,
        advice=advice,
        title_prefix="即時氣象與 PM2.5",
        web_url=public_url,
    )
    ok, detail = line_service.deliver_messages(
        user_id=user_id,
        messages=[flex_msg],
        channel="weather_push",
        fallback_text=plain_text,
        push_mode=push_mode,
    )
    return jsonify(
        {
            "ok": ok,
            "detail": detail,
            "city": weather["city"],
            "push_mode": push_mode,
            "advice_source": advice_source,
            "plain_text": plain_text,
        }
    )


@app.route("/api/line/check-webhook", methods=["POST"])
@require_admin
def api_check_webhook() -> Any:
    public_url = db.get_settings().get("public_web_url") or Config.PUBLIC_WEB_URL
    if not public_url.startswith("https://"):
        return jsonify({"ok": False, "active": False, "detail": "目前尚未取得公開 HTTPS 網址"}), 400
    res = line_service.sync_webhook_endpoint(f"{public_url}/callback", max_retries=2)
    db.update_settings(
        {
            "webhook_synced": "1" if res.get("ok") else "0",
            "webhook_active": "1" if res.get("active") else "0",
            "webhook_detail": str(res.get("detail", "")),
        }
    )
    return jsonify(res)


@app.route("/api/line/setup-richmenu", methods=["POST"])
@require_admin
def api_setup_richmenu() -> Any:
    out_img = Path(__file__).resolve().parent / "data" / "line_rich_menu.png"
    res = line_service.deploy_rich_menu(str(out_img))
    return jsonify(res), (200 if res.get("ok") else 400)


@app.route("/api/settings", methods=["GET", "POST"])
def api_settings() -> Any:
    if request.method == "GET":
        settings = db.get_settings()
        if not is_admin_authenticated():
            return jsonify(
                {
                    "city": settings.get("city", Config.DEFAULT_CITY),
                    "station": settings.get("station", ""),
                    "morning_time": settings.get("morning_time", Config.DEFAULT_MORNING_TIME),
                }
            )
        return jsonify(settings)

    if not is_admin_authenticated():
        return jsonify({"ok": False, "error": "需要管理員權限"}), 401

    body = request.get_json(silent=True) or {}
    updates: dict[str, str] = {}
    if "city" in body:
        updates["city"] = normalize_city_name(body.get("city"))
    if "station" in body:
        updates["station"] = str(body.get("station", "")).strip()
    if "morning_time" in body:
        mt = str(body.get("morning_time", "")).strip()
        if len(mt) == 5 and mt[2] == ":":
            updates["morning_time"] = mt
    if "line_user_id" in body:
        updates["line_user_id"] = str(body.get("line_user_id", "")).strip()
    if "push_mode" in body and body.get("push_mode") in ("single", "broadcast"):
        updates["push_mode"] = str(body["push_mode"])
    for k in ("temp_threshold", "pm25_threshold", "pop_threshold", "alert_pm25_threshold", "alert_pop_threshold"):
        if k in body and str(body[k]).strip():
            updates[k] = str(body[k]).strip()

    saved = db.update_settings(updates)
    owner_uid = saved.get("line_user_id") or Config.LINE_USER_ID
    if owner_uid and ("morning_time" in updates or "city" in updates or "station" in updates):
        db.update_subscriber_prefs(
            owner_uid,
            morning_time=updates.get("morning_time"),
            city=updates.get("city"),
            station=updates.get("station"),
        )
    return jsonify({"ok": True, "settings": saved})


# ==================== Calendar Events APIs (Admin Only) ====================
@app.route("/api/events", methods=["GET", "POST"])
@require_admin
def api_events() -> Any:
    if request.method == "GET":
        return jsonify({"events": db.list_events(include_notified=True)})

    body = request.get_json(silent=True) or {}
    title = str(body.get("title", "")).strip()
    remind_at = str(body.get("remind_at", "")).strip().replace("T", " ")[:16]
    repeat_rule = str(body.get("repeat_rule", "")).strip()
    target_uid = str(body.get("user_id", "")).strip()
    if not title or len(remind_at) != 16:
        return jsonify({"ok": False, "error": "請填入事項名稱與正確提醒時間 (YYYY-MM-DD HH:MM)"}), 400

    event = db.add_event(
        title=title, remind_at=remind_at, source="web", user_id=target_uid, repeat_rule=repeat_rule
    )
    return jsonify({"ok": True, "event": event}), 201


@app.route("/api/events/quick-demo", methods=["POST"])
@require_admin
def api_events_quick_demo() -> Any:
    body = request.get_json(silent=True) or {}
    title = str(body.get("title", "")).strip() or "現場 Demo 行事曆推播測試"
    target_time = (now_taipei() + timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M")
    event = db.add_event(title=title, remind_at=target_time, source="web_demo")
    return jsonify({"ok": True, "event": event}), 201


@app.route("/api/events/<int:event_id>", methods=["DELETE"])
@require_admin
def api_delete_event(event_id: int) -> Any:
    deleted = db.delete_event(event_id)
    return jsonify({"ok": deleted}), (200 if deleted else 404)


# ==================== Admin-Only Management APIs ====================
@app.route("/api/admin/overview", methods=["GET"])
@require_admin
def api_admin_overview() -> Any:
    subs = db.list_subscribers(active_only=False)
    for s in subs:
        s["effective_home_prefs"] = db.get_effective_home_prefs(s["user_id"])
    name_map = {s["user_id"]: (s.get("display_name") or s["user_id"][:10]) for s in subs}
    events = db.list_events(include_notified=True)
    for ev in events:
        uid = ev.get("user_id") or ""
        ev["owner_name"] = name_map.get(uid, "網頁公用") if uid else "網頁公用"
    force_quota = request.args.get("refresh_quota", "0") == "1"
    return jsonify(
        {
            "ok": True,
            "subscribers": subs,
            "events": events,
            "settings": db.get_settings(),
            "logs": db.list_logs(limit=40),
            "quota": line_service.get_message_quota(force_refresh=force_quota),
        }
    )


@app.route("/api/admin/quota", methods=["GET"])
@require_admin
def api_admin_quota() -> Any:
    force = request.args.get("refresh", "0") == "1"
    return jsonify(line_service.get_message_quota(force_refresh=force))


@app.route("/api/admin/subscribers/<user_id>", methods=["POST", "DELETE"])
@require_admin
def api_admin_update_subscriber(user_id: str) -> Any:
    if request.method == "DELETE":
        deleted = db.delete_subscriber(user_id)
        return jsonify({"ok": deleted}), (200 if deleted else 404)
    body = request.get_json(silent=True) or {}
    mt = str(body.get("morning_time", "")).strip() if "morning_time" in body else None
    city = normalize_city_name(body.get("city")) if body.get("city") else None
    station = str(body.get("station", "")).strip() if "station" in body else None
    display_name = str(body.get("display_name")).strip() if "display_name" in body else None
    active = bool(body["active"]) if "active" in body else None
    alert_enabled = bool(body["alert_enabled"]) if "alert_enabled" in body else None
    temp_th = _parse_optional_float(body, "temp_threshold", 16.0, 38.0)
    pm25_th = _parse_optional_float(body, "pm25_threshold", 5.0, 200.0)
    pop_th = _parse_optional_float(body, "pop_threshold", 10.0, 100.0)
    home_auto_light = bool(body["home_auto_light"]) if "home_auto_light" in body else None
    away_temp_th = _parse_optional_float(body, "away_temp_threshold", 0.0, 40.0)
    send_confirm = bool(body.get("send_confirm", False))

    if mt is not None and mt.upper() != "OFF":
        if not (len(mt) == 5 and mt[2] == ":"):
            return jsonify({"ok": False, "error": "時間格式需為 HH:MM 或 OFF"}), 400

    updated = db.update_subscriber_prefs(
        user_id,
        morning_time=mt,
        city=city,
        station=station,
        display_name=display_name,
        active=active,
        alert_enabled=alert_enabled,
        temp_threshold=temp_th,
        pm25_threshold=pm25_th,
        pop_threshold=pop_th,
        home_auto_light=home_auto_light,
        away_temp_threshold=away_temp_th,
    )
    if not updated:
        return jsonify({"ok": False, "error": "找不到該好友"}), 404

    hp = db.get_effective_home_prefs(user_id)
    confirm_result = None
    if send_confirm:
        mt_str = "已關閉" if str(updated["morning_time"]).upper() == "OFF" else f"每天 {updated['morning_time']}"
        away_str = f"≥ {hp['away_temp_threshold']:g}°C 開冷氣" if hp["away_temp_threshold"] > 0 else "全部關閉"
        msg = (
            f"✅【管理員已確認您的個人設定】\n"
            f"👤 對象：{updated['display_name'] or '好友'}\n"
            f"📍 專屬縣市／測站：{updated['city']}（{updated.get('station') or '自動對應'}）\n"
            f"⏰ 早安晨報：{mt_str}\n"
            f"🏠 到家門檻：冷氣 ≥ {hp['temp_threshold']:g}°C｜PM2.5 ≥ {hp['pm25_threshold']:g}｜降雨 ≥ {hp['pop_threshold']:g}%｜開燈：{'開' if hp['home_auto_light'] else '關'}\n"
            f"🚪 出門規則：{away_str}\n"
            f"🚨 異常天氣警示：{'開啟' if updated.get('alert_enabled', 1) else '關閉'}\n"
            f"📌 推播狀態：{'啟用中' if updated['active'] else '已暫停'}"
        )
        ok, detail = line_service.push_text(user_id, msg, channel="admin_confirm")
        confirm_result = {"ok": ok, "detail": detail}

    return jsonify({"ok": True, "subscriber": updated, "effective_home_prefs": hp, "confirm": confirm_result})


@app.route("/api/admin/subscribers/<user_id>/test-push", methods=["POST"])
@require_admin
def api_admin_test_push_subscriber(user_id: str) -> Any:
    sub = db.get_subscriber(user_id)
    if not sub:
        return jsonify({"ok": False, "error": "找不到該好友"}), 404
    res = scheduler_service.send_morning_report_for_user(
        user_id=user_id,
        city=sub.get("city") or Config.DEFAULT_CITY,
        station=sub.get("station") or "",
        channel="admin_test_push",
        push_mode="single",
    )
    return jsonify({"ok": res["ok"], "detail": res["detail"], "city": res["weather"]["city"]})


@app.route("/api/admin/subscribers/<user_id>/events", methods=["GET", "POST"])
@require_admin
def api_admin_subscriber_events(user_id: str) -> Any:
    uid = (user_id or "").strip()
    if uid == "__shared__":
        sub = {"user_id": "", "display_name": "網頁公用"}
        if request.method == "GET":
            events = [e for e in db.list_events(include_notified=True) if not (e.get("user_id") or "").strip()]
            return jsonify({"ok": True, "subscriber": sub, "events": events})
        target_uid = ""
    else:
        sub = db.get_subscriber(uid)
        if not sub:
            return jsonify({"ok": False, "error": "找不到該好友"}), 404
        target_uid = uid

    if request.method == "GET":
        events = db.list_events(include_notified=True, user_id=target_uid, include_shared=False)
        return jsonify({"ok": True, "subscriber": sub, "events": events})

    body = request.get_json(silent=True) or {}
    title = str(body.get("title", "")).strip()
    remind_at = str(body.get("remind_at", "")).strip().replace("T", " ")[:16]
    repeat_rule = str(body.get("repeat_rule", "")).strip().lower()
    if repeat_rule not in ("", "daily", "weekly"):
        return jsonify({"ok": False, "error": "重複規則僅支援單次、daily 或 weekly"}), 400
    if not title or len(remind_at) != 16:
        return jsonify({"ok": False, "error": "請填入行程名稱與正確提醒時間 (YYYY-MM-DD HH:MM)"}), 400

    event = db.add_event(
        title=title,
        remind_at=remind_at,
        source="admin_web",
        user_id=target_uid,
        repeat_rule=repeat_rule,
    )
    return jsonify({"ok": True, "event": event}), 201


@app.route("/api/admin/events/<int:event_id>", methods=["POST", "DELETE"])
@require_admin
def api_admin_manage_event(event_id: int) -> Any:
    if request.method == "DELETE":
        return jsonify({"ok": db.delete_event(event_id)})
    body = request.get_json(silent=True) or {}
    new_time = str(body.get("remind_at", "")).strip().replace("T", " ")[:16]
    if len(new_time) != 16:
        return jsonify({"ok": False, "error": "時間格式錯誤"}), 400
    updated = db.update_event_remind_at(event_id, new_time)
    return jsonify({"ok": bool(updated), "event": updated})


# ==================== Smart Home & Wokwi Sync APIs ====================
@app.route("/api/home/status", methods=["GET"])
def api_home_status() -> Any:
    """Supports both shared demo/Wokwi room (no token) AND personal private room (?token=...)."""
    uid = verify_user_token(request.args.get("token"))
    sub = db.get_subscriber(uid) if uid else None
    settings = db.get_settings()
    city = (sub.get("city") if sub else None) or settings.get("city", Config.DEFAULT_CITY)
    station = (sub.get("station") if sub else "") or (
        settings.get("station", "") if city == settings.get("city") else ""
    )
    weather = weather_service.get_weather_and_air(city=city, station=station)
    payload = home_service.get_wokwi_payload(weather, user_id=uid)
    payload["devices"] = home_service.get_devices(user_id=uid)
    resp = jsonify(payload)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    return resp


@app.route("/api/home/control", methods=["POST"])
def api_home_control() -> Any:
    body = request.get_json(silent=True) or {}
    uid = verify_user_token(body.get("token") or request.args.get("token"))
    sub = db.get_subscriber(uid) if uid else None
    mode = str(body.get("mode", "")).strip()
    settings = db.get_settings()
    city = (sub.get("city") if sub else None) or settings.get("city", Config.DEFAULT_CITY)
    station = (sub.get("station") if sub else "") or (
        settings.get("station", "") if city == settings.get("city") else ""
    )
    user_id = uid or settings.get("line_user_id", Config.LINE_USER_ID)
    notify_line = bool(body.get("notify_line", False)) and (is_admin_authenticated() or bool(uid))

    if mode == "home_arrive":
        weather = weather_service.get_weather_and_air(city=city, station=station)
        result = home_service.activate_home_arrival_mode(weather, user_id=uid)
        if notify_line:
            line_service.deliver_messages(
                user_id,
                [{"type": "text", "text": result["summary"]}],
                channel="home_mode",
                fallback_text=result["summary"],
                push_mode="single" if uid else None,
            )
        return jsonify({"ok": True, **result})

    if mode == "home_leave":
        weather = weather_service.get_weather_and_air(city=city, station=station)
        result = home_service.activate_away_mode(user_id=uid, weather=weather)
        if notify_line:
            line_service.deliver_messages(
                user_id,
                [{"type": "text", "text": result["summary"]}],
                channel="home_mode",
                fallback_text=result["summary"],
                push_mode="single" if uid else None,
            )
        return jsonify({"ok": True, **result})

    device_id = str(body.get("device_id", "")).strip()
    is_on = bool(body.get("is_on", False))
    updated = home_service.set_device(device_id, is_on, mode="web_manual", user_id=uid)
    if not updated:
        return jsonify({"ok": False, "error": "無效的裝置代碼"}), 400
    return jsonify({"ok": True, "device": updated, "devices": home_service.get_devices(user_id=uid)})


# ==================== AI & Demo Push APIs ====================
@app.route("/api/ai/parse", methods=["POST"])
def api_ai_parse() -> Any:
    body = request.get_json(silent=True) or {}
    text = str(body.get("text", "")).strip()
    if not text:
        return jsonify({"ok": False, "error": "請輸入測試句子"}), 400

    uid = verify_user_token(body.get("token") or request.args.get("token"))
    force_web = bool(body.get("force_web", False))
    if uid:
        result = handle_user_command(text, source_user_id=uid, force_web=force_web)
    elif is_admin_authenticated():
        result = handle_user_command(text, force_web=force_web)
    else:
        # Public non-admin sandbox: allow weather/home/AI chat preview, never read/write public calendar DB
        settings = db.get_settings()
        if not force_web:
            parsed = ai_service.parse_user_intent(text, default_city=settings.get("city", Config.DEFAULT_CITY))
            if parsed.get("intent") in ("create_event", "update_event", "delete_event", "list_events", "set_my_prefs", "get_my_prefs"):
                return jsonify(
                    {
                        "ok": True,
                        "intent": parsed.get("intent"),
                        "parsed": parsed,
                        "reply_text": "🔒 行事曆與個人設定為隱私資料，請直接在手機 LINE 輸入指令，或傳「我的設定」開啟您的專屬個人網頁操作喔！",
                    }
                )
        result = handle_user_command(text, force_web=force_web)
    return jsonify(
        {
            "ok": True,
            "intent": result["intent"],
            "parsed": result.get("parsed"),
            "reply_text": result["reply_text"],
            "used_web": result.get("used_web", False),
            "sources": result.get("sources", []),
        }
    )


@app.route("/api/demo/morning-push", methods=["POST"])
@require_admin
def api_demo_morning_push() -> Any:
    result = scheduler_service.send_morning_report(channel="manual_test")
    return jsonify(
        {
            "ok": result["ok"],
            "detail": result["detail"],
            "advice": result["advice"],
            "advice_source": result["advice_source"],
            "plain_text": result["plain_text"],
        }
    )


@app.route("/api/logs", methods=["GET"])
@require_admin
def api_logs() -> Any:
    return jsonify({"logs": db.list_logs(limit=25)})


@app.route("/api/subscribers", methods=["GET"])
@require_admin
def api_subscribers() -> Any:
    subs = db.list_subscribers(active_only=True)
    return jsonify({"count": len(subs), "subscribers": subs})


@app.route("/api/subscribers/<user_id>", methods=["POST"])
@require_admin
def api_update_subscriber(user_id: str) -> Any:
    body = request.get_json(silent=True) or {}
    mt = str(body.get("morning_time", "")).strip() if "morning_time" in body else None
    city = normalize_city_name(body.get("city")) if body.get("city") else None
    if mt is not None and mt.upper() != "OFF":
        if not (len(mt) == 5 and mt[2] == ":"):
            return jsonify({"ok": False, "error": "時間格式需為 HH:MM 或 OFF"}), 400
    updated = db.update_subscriber_prefs(user_id, morning_time=mt, city=city)
    if not updated:
        return jsonify({"ok": False, "error": "找不到該好友"}), 404
    return jsonify({"ok": True, "subscriber": updated})


# ==================== LINE Messaging API Webhook ====================
def _handle_postback(data_str: str, reply_token: str, source_user_id: str) -> None:
    params = {k: v[0] for k, v in parse_qs(data_str or "").items() if v}
    action = params.get("action", "")

    if action == "snooze":
        ev_id = int(params.get("event_id", "0") or 0)
        mins = int(params.get("mins", "10") or 10)
        updated = db.snooze_event(ev_id, minutes=mins)
        if updated:
            text = f"💤 已幫您將【{updated['title']}】延後 {mins} 分鐘！\n🕒 新提醒時間：{updated['remind_at']}"
        else:
            text = "找不到這筆行程，可能已被刪除。"
        line_service.reply_text(reply_token, text)
        return

    if action == "delete_event":
        ev_id = int(params.get("event_id", "0") or 0)
        ok = db.delete_event(ev_id, user_id=source_user_id or None)
        text = "🗑️ 已成功刪除該筆行事曆提醒！" if ok else "找不到該筆行程或已刪除。"
        line_service.reply_text(reply_token, text)
        return

    if action == "set_location":
        city = normalize_city_name(params.get("city"))
        station = params.get("station", "")
        db.update_subscriber_prefs(source_user_id, city=city, station=station)
        text = f"📌 已將您的預設地點設為：【{city}・{station or '自動對應'}站】！\n以後查天氣、早安晨報與異常警報都會自動抓這裡的資料喔！"
        line_service.reply_messages(
            reply_token,
            [attach_quick_reply({"type": "text", "text": text}, default_weather_quick_replies())],
            fallback_text=text,
        )
        return

    line_service.reply_text(reply_token, "已收到您的操作請求！")


@app.route("/callback", methods=["POST"])
def line_callback() -> Any:
    signature = request.headers.get("X-Line-Signature", "")
    raw_body = request.get_data()

    if not verify_line_signature(raw_body, signature):
        return jsonify({"error": "Invalid X-Line-Signature"}), 400

    payload = request.get_json(silent=True) or {}
    events = payload.get("events", [])
    public_url = db.get_settings().get("public_web_url") or Config.PUBLIC_WEB_URL

    for event in events:
        ev_type = event.get("type")
        reply_token = event.get("replyToken", "")
        source_user_id = event.get("source", {}).get("userId", "")

        if ev_type == "unfollow":
            if source_user_id:
                line_service.register_subscriber(source_user_id, active=False)
            continue

        if source_user_id:
            line_service.register_subscriber(source_user_id, active=True)

        if ev_type == "follow":
            my_url, _ = _personal_urls(public_url, source_user_id)
            welcome = (
                "🎉 歡迎加入【智慧生活與模擬家居管家】！\n"
                "• 預設每天 06:00 晨報、高雄市（不影響他人，可隨時更改）\n"
                "• 可直接「打字」、「🎙️ 傳語音」或「📍 傳定位」查最近空氣測站！\n"
                "• 點下方快捷按鈕立即設定你的專屬晨報時間："
            )
            if my_url:
                welcome += f"\n🌐 您的個人專屬頁面：{my_url}"
            line_service.reply_messages(
                reply_token,
                [attach_quick_reply({"type": "text", "text": welcome}, onboarding_quick_replies())],
                fallback_text=welcome,
            )
            continue

        if ev_type == "postback":
            _handle_postback(event.get("postback", {}).get("data", ""), reply_token, source_user_id)
            continue

        if ev_type != "message":
            continue

        message = event.get("message", {})
        msg_type = message.get("type")

        # Feature ⑤: Voice message -> NKUST Whisper ASR -> natural language command!
        if msg_type == "audio":
            audio_bytes = line_service.download_message_content(message.get("id", ""))
            if not audio_bytes:
                line_service.reply_text(reply_token, "⚠️ 無法讀取語音檔案，請再試一次或改用文字輸入。")
                continue
            transcript, asr_info = ai_service.transcribe_audio(audio_bytes)
            if not transcript:
                line_service.reply_text(reply_token, f"⚠️ 語音辨識暫時失敗（{asr_info}），請再試一次或直接打字。")
                continue
            result = handle_user_command(transcript, source_user_id=source_user_id)
            voice_header = {"type": "text", "text": f"🎙️ 語音辨識：「{transcript}」"}
            msgs = [voice_header] + result["messages"][:4]
            line_service.reply_messages(
                reply_token=reply_token,
                messages=msgs,
                fallback_text=f"🎙️ 語音辨識：「{transcript}」\n\n{result['reply_text']}",
            )
            continue

        # Feature ⑥: GPS Location sharing -> nearest county & nearest MOENV air station!
        if msg_type == "location":
            lat = float(message.get("latitude", 22.6273))
            lon = float(message.get("longitude", 120.3014))
            nearest = weather_service.find_nearest_location_and_station(lat, lon)
            city = nearest["city"]
            station = nearest["station"]
            dist_km = nearest.get("distance_km", 0)
            if source_user_id:
                ai_service.remember_context(source_user_id, last_city=city, last_day="today")

            weather = weather_service.get_weather_and_air(city=city, station=station)
            advice, _ = ai_service.generate_grounded_advice(
                weather, user_question=f"我在{city}{station}附近，請給我即時天氣與空品建議"
            )
            my_url, _ = _personal_urls(public_url, source_user_id)
            flex = build_weather_flex_message(
                weather=weather,
                advice=f"📍 距離您最近的測站：{station or city}（約 {dist_km} 公里）\n{advice}",
                title_prefix=f"定位即時氣象｜{station or city}",
                web_url=my_url or public_url,
            )
            loc_quick = [
                {
                    "type": "action",
                    "action": {
                        "type": "postback",
                        "label": f"📌 設為我的預設 ({city})",
                        "data": f"action=set_location&city={quote(city)}&station={quote(station)}",
                        "displayText": f"將 {city}（{station}站）設為我的預設地點",
                    },
                }
            ] + default_weather_quick_replies()[:4]
            flex = attach_quick_reply(flex, loc_quick)
            line_service.reply_messages(
                reply_token=reply_token,
                messages=[flex],
                fallback_text=f"📍 {city}（最近測站：{station}，約 {dist_km}km）\n{weather['wx']} {weather['min_temp']}~{weather['max_temp']}°C｜PM2.5 {weather.get('pm25')}",
            )
            continue

        if msg_type != "text":
            continue

        user_text = message.get("text", "")
        if source_user_id:
            current_uid = db.get_settings().get("line_user_id", "")
            if not current_uid:
                db.set_setting("line_user_id", source_user_id)

        result = handle_user_command(user_text, source_user_id=source_user_id)
        line_service.reply_messages(
            reply_token=reply_token,
            messages=result["messages"],
            fallback_text=result["reply_text"],
        )

    return "OK", 200


def find_available_port(host: str, preferred_port: int) -> int:
    candidates = [preferred_port, 8080, 8088, 18080, 18088, 28080, 38080, 0]
    seen: set[int] = set()
    for port in candidates:
        if port in seen and port != 0:
            continue
        seen.add(port)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((host, port))
                return int(sock.getsockname()[1])
            except OSError:
                continue
    raise RuntimeError("找不到可用的本機網路連接埠")


if __name__ == "__main__":
    ensure_scheduler_started()
    forced = os.environ.get("FORCE_PORT", "").strip()
    port = int(forced) if forced.isdigit() else find_available_port(Config.FLASK_HOST, Config.FLASK_PORT)
    runtime_port_file = Path(__file__).resolve().parent / "data" / "runtime_port.txt"
    runtime_port_file.parent.mkdir(parents=True, exist_ok=True)
    runtime_port_file.write_text(str(port), encoding="utf-8")

    print(f"=== 智慧生活與模擬家居系統啟動中：http://{Config.FLASK_HOST}:{port} ===", flush=True)
    try:
        from waitress import serve  # type: ignore

        print("使用 Waitress 穩定伺服器模式 (threads=8)", flush=True)
        serve(app, host=Config.FLASK_HOST, port=port, threads=8)
    except ImportError:
        app.run(host=Config.FLASK_HOST, port=port, debug=False, threaded=True)
