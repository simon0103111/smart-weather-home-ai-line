"""Automated unit tests for core backend modules (zero network required)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import TAIPEI_TZ, normalize_city_name
from db import Database
from services.ai_service import AIService, strip_thinking_and_extract_json
from services.home_service import HomeService
from services.line_service import build_weather_flex_message, verify_line_signature
from services.scheduler_service import SchedulerService
from services.weather_service import build_rule_based_advice


class _StubWeatherService:
    def get_weather_and_air(self, city=None, station=None, day="today", force_refresh=False):
        return {
            "city": normalize_city_name(city, default="高雄市"),
            "day": day,
            "day_label": "明天" if day == "tomorrow" else "今天",
            "wx": "晴時多雲",
            "ci": "悶熱",
            "min_temp": 25.0,
            "max_temp": 31.0,
            "pop": 70.0,
            "station": station or "左營",
            "pm25": 42.0,
            "aqi": 115.0,
            "air_status": "對敏感族群不健康",
            "air_color": "#e86f2c",
            "weather_source": "stub",
            "air_source": "stub",
            "updated_at": "2026-11-27 06:00:00",
            "rule_advice": "降雨機率高，出門務必帶傘。",
        }


class _StubAIService(AIService):
    def __init__(self) -> None:
        super().__init__()
        self.api_key = ""  # Force deterministic fallback in offline tests


class _StubLineService:
    def __init__(self) -> None:
        self.sent_pushes: list[tuple[str, str]] = []

    def push_messages(self, user_id, messages, channel="push", fallback_text=""):
        self.sent_pushes.append((channel, fallback_text))
        return True, "stub ok"

    def push_text(self, user_id, text, channel="push"):
        self.sent_pushes.append((channel, text))
        return True, "stub ok"

    def deliver_messages(self, user_id, messages, channel="push", fallback_text="", push_mode=None):
        self.sent_pushes.append((channel, fallback_text))
        return True, "stub ok"


class CoreModulesTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self._tmp.name) / "test.db")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_city_normalization(self) -> None:
        self.assertEqual(normalize_city_name("高雄"), "高雄市")
        self.assertEqual(normalize_city_name("台北市"), "臺北市")
        self.assertEqual(normalize_city_name("台中明天會下雨嗎"), "臺中市")
        self.assertEqual(normalize_city_name("", default="高雄市"), "高雄市")

    def test_database_defaults_and_atomic_event_claim(self) -> None:
        settings = self.db.get_settings()
        self.assertEqual(settings["city"], "高雄市")
        self.assertEqual(settings["morning_time"], "06:00")

        ev = self.db.add_event("交網設報告", "2026-11-27 06:00", source="web")
        self.assertEqual(ev["is_notified"], 0)

        # First claim returns the due event and marks is_notified=1
        first = self.db.claim_due_events("2026-11-27 06:00")
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]["title"], "交網設報告")

        # Second claim MUST return empty -> prevents duplicate LINE pushes
        second = self.db.claim_due_events("2026-11-27 06:05")
        self.assertEqual(second, [])

    def test_strip_thinking_and_extract_json(self) -> None:
        raw = '<think>計算明天日期...</think>\n```json\n{"intent":"create_event","title":"開會","remind_at":"2026-11-28 15:00"}\n```'
        parsed = strip_thinking_and_extract_json(raw)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["intent"], "create_event")
        self.assertEqual(parsed["remind_at"], "2026-11-28 15:00")

    def test_ai_fallback_intent_parser(self) -> None:
        ai = _StubAIService()
        now_dt = datetime(2026, 11, 27, 20, 0, tzinfo=TAIPEI_TZ)

        res1 = ai.parse_user_intent("5分鐘後提醒我收衣服", default_city="高雄市", now_dt=now_dt)
        self.assertEqual(res1["intent"], "create_event")
        self.assertEqual(res1["remind_at"], "2026-11-27 20:05")

        res2 = ai.parse_user_intent("明天台北會下雨嗎", default_city="高雄市", now_dt=now_dt)
        self.assertEqual(res2["intent"], "query_weather")
        self.assertEqual(res2["city"], "臺北市")
        self.assertEqual(res2["day"], "tomorrow")

        res3 = ai.parse_user_intent("我到家了", default_city="高雄市", now_dt=now_dt)
        self.assertEqual(res3["intent"], "home_arrive")

    def test_midnight_clock_advance_reminder_and_shift_update(self) -> None:
        ai = _StubAIService()
        # Scenario 1: At 00:38 (midnight), "我12:40的時候要出門提醒我，然後順便發一下天氣預報" -> 00:40 + weather
        midnight_now = datetime(2026, 11, 28, 0, 38, tzinfo=TAIPEI_TZ)
        r1 = ai.parse_user_intent(
            "我12:40的時候要出門提醒我，然後順便發一下天氣預報",
            default_city="高雄市",
            now_dt=midnight_now,
        )
        self.assertEqual(r1["intent"], "create_event")
        self.assertEqual(r1["remind_at"], "2026-11-28 00:40")
        self.assertTrue(r1["include_weather"])

        # Scenario 2: At 00:41, "我30分鐘後要出門幫我設一個30分鐘後要出門，然後是10分鐘前的提醒" -> event 01:11, remind 01:01
        now2 = datetime(2026, 11, 28, 0, 41, tzinfo=TAIPEI_TZ)
        r2 = ai.parse_user_intent(
            "我30分鐘後要出門幫我設一個30分鐘後要出門，然後是10分鐘前的提醒",
            default_city="高雄市",
            now_dt=now2,
        )
        self.assertEqual(r2["intent"], "create_event")
        self.assertEqual(r2["event_time"], "2026-11-28 01:11")
        self.assertEqual(r2["remind_at"], "2026-11-28 01:01")
        self.assertEqual(r2["advance_minutes"], 10)

        # Scenario 3: "幫我把提醒提早10分鐘" -> update_event shift -10
        r3 = ai.parse_user_intent("幫我把提醒提早10分鐘", default_city="高雄市", now_dt=now2)
        self.assertEqual(r3["intent"], "update_event")
        self.assertEqual(r3["shift_minutes"], -10)

        # Scenario 4: Per-user morning push time & city
        r4 = ai.parse_user_intent("每天早上7點推播", default_city="高雄市", now_dt=now2)
        self.assertEqual(r4["intent"], "set_my_prefs")
        self.assertEqual(r4["morning_time"], "07:00")

        r5 = ai.parse_user_intent("每天早上8點半台北報天氣", default_city="高雄市", now_dt=now2)
        self.assertEqual(r5["intent"], "set_my_prefs")
        self.assertEqual(r5["morning_time"], "08:30")
        self.assertEqual(r5["city"], "臺北市")

        r6 = ai.parse_user_intent("關閉晨報", default_city="高雄市", now_dt=now2)
        self.assertEqual(r6["intent"], "set_my_prefs")
        self.assertEqual(r6["morning_time"], "OFF")

    def test_per_user_independent_morning_times(self) -> None:
        self.db.upsert_subscriber("U_USER_A", display_name="小明")
        self.db.upsert_subscriber("U_USER_B", display_name="小美")
        self.db.update_subscriber_prefs("U_USER_A", morning_time="06:00", city="高雄市")
        self.db.update_subscriber_prefs("U_USER_B", morning_time="07:00", city="臺北市")
        self.assertEqual(self.db.get_subscriber("U_USER_A")["morning_time"], "06:00")
        self.assertEqual(self.db.get_subscriber("U_USER_B")["morning_time"], "07:00")
        self.assertEqual(self.db.get_subscriber("U_USER_B")["city"], "臺北市")

    def test_recurring_events_snooze_memory_per_user_room_and_extreme_alerts(self) -> None:
        # 1. Per-user private smart home isolation
        home = HomeService(self.db)
        home.set_device("living_light", True, user_id="U_A")
        home.set_device("living_light", False, user_id="U_B")
        w = _StubWeatherService().get_weather_and_air("高雄市")
        self.assertTrue(home.get_wokwi_payload(w, user_id="U_A")["light"])
        self.assertFalse(home.get_wokwi_payload(w, user_id="U_B")["light"])

        # 2. Multi-turn 5-min conversation memory: "台中天氣" -> "那明天呢？"
        ai = _StubAIService()
        ai.remember_context("U_A", last_city="臺中市", last_day="today")
        follow = ai.parse_user_intent("那明天呢？", default_city="高雄市", user_id="U_A")
        self.assertEqual(follow["intent"], "query_weather")
        self.assertEqual(follow["city"], "臺中市")
        self.assertEqual(follow["day"], "tomorrow")

        # 3. Recurring reminders parsing (daily & weekly) + auto next occurrence on claim
        now_dt = datetime(2026, 11, 28, 1, 20, tzinfo=TAIPEI_TZ)
        rd = ai.parse_user_intent("每天晚上10點提醒我吃藥", default_city="高雄市", now_dt=now_dt)
        self.assertEqual(rd["intent"], "create_event")
        self.assertEqual(rd["repeat_rule"], "daily")
        rw = ai.parse_user_intent("每週一早上8點提醒開會", default_city="高雄市", now_dt=now_dt)
        self.assertEqual(rw["intent"], "create_event")
        self.assertEqual(rw["repeat_rule"], "weekly")

        ev = self.db.add_event("吃維他命", "2026-11-28 01:00", user_id="U_A", repeat_rule="daily")
        claimed = self.db.claim_due_events("2026-11-28 01:20")
        self.assertEqual(len(claimed), 1)
        pending_after = self.db.list_events(include_notified=False, user_id="U_A")
        self.assertEqual(len(pending_after), 1)
        self.assertEqual(pending_after[0]["remind_at"], "2026-11-29 01:00")

        # 4. Snooze
        snoozed = self.db.snooze_event(ev["id"], minutes=10)
        self.assertIsNotNone(snoozed)
        self.assertEqual(snoozed["is_notified"], 0)

        # 5. Proactive extreme weather/air alert with daily cooldown (fires once, not twice)
        self.db.upsert_subscriber("U_ALERT", display_name="警報測試")
        line_stub = _StubLineService()
        sched = SchedulerService(self.db, _StubWeatherService(), ai, line_stub)
        first_alerts = sched.check_extreme_alerts()
        self.assertGreaterEqual(first_alerts, 1)
        second_alerts = sched.check_extreme_alerts()
        self.assertEqual(second_alerts, 0)

    def test_line_signature_verification(self) -> None:
        secret = "test_channel_secret_123"
        body = b'{"events":[]}'
        sig = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
        self.assertTrue(verify_line_signature(body, sig, channel_secret=secret))
        self.assertFalse(verify_line_signature(body, "bad_sig", channel_secret=secret))

    def test_home_arrival_automation_and_wokwi_payload(self) -> None:
        home = HomeService(self.db)
        weather = _StubWeatherService().get_weather_and_air("高雄市")
        result = home.activate_home_arrival_mode(weather)
        self.assertIn("冷氣：已開啟", result["summary"])
        self.assertIn("空氣清淨機：已開啟", result["summary"])
        self.assertIn("除濕機：已開啟", result["summary"])

        wokwi = home.get_wokwi_payload(weather)
        self.assertTrue(wokwi["light"])
        self.assertTrue(wokwi["ac"])
        self.assertTrue(wokwi["purifier"])
        self.assertTrue(wokwi["dehumidifier"])

        home.activate_away_mode()
        wokwi_off = home.get_wokwi_payload(weather)
        self.assertFalse(wokwi_off["light"])
        self.assertFalse(wokwi_off["ac"])

    def test_per_user_home_thresholds_and_ai_web_chat(self) -> None:
        home = HomeService(self.db)
        self.db.upsert_subscriber("U_TEMP_A", display_name="A同學")
        self.db.upsert_subscriber("U_TEMP_B", display_name="B同學")
        # User A wants AC at 26°C (and away AC at 30°C); User B wants AC at 27°C (away all off)
        self.db.update_subscriber_prefs("U_TEMP_A", temp_threshold=26.0, away_temp_threshold=30.0)
        self.db.update_subscriber_prefs("U_TEMP_B", temp_threshold=27.0, away_temp_threshold=0.0)

        mild_weather = {"city": "高雄市", "max_temp": 26.5, "min_temp": 23.0, "pm25": 20.0, "pop": 10.0}
        home.activate_home_arrival_mode(mild_weather, user_id="U_TEMP_A")
        home.activate_home_arrival_mode(mild_weather, user_id="U_TEMP_B")
        self.assertTrue(home.get_wokwi_payload(mild_weather, user_id="U_TEMP_A")["ac"])
        self.assertFalse(home.get_wokwi_payload(mild_weather, user_id="U_TEMP_B")["ac"])

        hot_weather = {"city": "高雄市", "max_temp": 31.0, "min_temp": 26.0, "pm25": 20.0, "pop": 10.0}
        home.activate_away_mode(user_id="U_TEMP_A", weather=hot_weather)
        home.activate_away_mode(user_id="U_TEMP_B", weather=hot_weather)
        self.assertTrue(home.get_wokwi_payload(hot_weather, user_id="U_TEMP_A")["ac"])
        self.assertFalse(home.get_wokwi_payload(hot_weather, user_id="U_TEMP_A")["light"])
        self.assertFalse(home.get_wokwi_payload(hot_weather, user_id="U_TEMP_B")["ac"])

        # Natural language threshold & live web chat intent parsing
        ai = _StubAIService()
        p1 = ai.fallback_parse_intent("到家26度開冷氣", default_city="高雄市")
        self.assertEqual(p1["intent"], "set_my_prefs")
        self.assertEqual(p1["temp_threshold"], 26.0)

        p2 = ai.fallback_parse_intent("出門32度開冷氣", default_city="高雄市")
        self.assertEqual(p2["intent"], "set_my_prefs")
        self.assertEqual(p2["away_temp_threshold"], 32.0)

        p3 = ai.fallback_parse_intent("上網查 2026 台灣連假", default_city="高雄市")
        self.assertEqual(p3["intent"], "ai_chat")
        self.assertTrue(p3["force_web"])

        # Grounded AI chat with stubbed web search & LLM
        ai.web_search.search = lambda q, max_results=4: [
            {"title": "2026 台灣行事曆 - 連假整理", "snippet": "2026 年共有多個連假", "url": "https://example.com", "source": "網路搜尋"}
        ]
        ai._chat = lambda messages, temperature=0.2, timeout=None: ("2026 年有多個國定連假可供安排旅遊。", "Furen-std")
        chat_out = ai.chat_with_optional_web("上網查 2026 台灣連假", user_id="U_TEMP_A", force_web=True)
        self.assertTrue(chat_out["used_web"])
        self.assertIn("已即時連網參考", chat_out["reply_text"])
        self.assertIn("2026 台灣行事曆", chat_out["reply_text"])

    def test_flex_message_and_scheduler_due_push(self) -> None:
        weather = _StubWeatherService().get_weather_and_air("高雄市")
        advice = build_rule_based_advice(weather)
        flex = build_weather_flex_message(weather, advice, web_url="https://example.trycloudflare.com")
        self.assertEqual(flex["type"], "flex")
        self.assertIn("高雄市", flex["altText"])

        line_stub = _StubLineService()
        sched = SchedulerService(self.db, _StubWeatherService(), _StubAIService(), line_stub)
        self.db.add_event("過期測試行程", "2020-01-01 00:00", source="test")
        count = sched.check_due_events()
        self.assertEqual(count, 1)
        self.assertEqual(len(line_stub.sent_pushes), 1)
        # Running again sends 0 duplicates
        self.assertEqual(sched.check_due_events(), 0)

    def test_weekday_and_advance_push_schedule_parsing(self) -> None:
        ai = _StubAIService()
        # Saturday 2026-12-12 22:19 -> upcoming Friday is 2026-12-18
        now_sat = datetime(2026, 12, 12, 22, 19, tzinfo=TAIPEI_TZ)

        res1 = ai.fallback_parse_intent(
            "我在這禮拜五的下午1點半有課，那你可以幫我設一個1點半往前推20分鐘的鬧鐘嗎",
            default_city="高雄市",
            now_dt=now_sat,
        )
        self.assertEqual(res1["intent"], "create_event")
        self.assertEqual(res1["title"], "有課")
        self.assertEqual(res1["event_time"], "2026-12-18 13:30")
        self.assertEqual(res1["remind_at"], "2026-12-18 13:10")
        self.assertEqual(res1["advance_minutes"], 20)

        res2 = ai.fallback_parse_intent(
            "下禮拜二早上八點半開會，提早半小時叫我",
            default_city="高雄市",
            now_dt=now_sat,
        )
        self.assertEqual(res2["intent"], "create_event")
        self.assertEqual(res2["title"], "開會")
        self.assertEqual(res2["event_time"], "2026-12-15 08:30")
        self.assertEqual(res2["remind_at"], "2026-12-15 08:00")
        self.assertEqual(res2["advance_minutes"], 30)

        res3 = ai.fallback_parse_intent(
            "明天下午三點提醒我交報告",
            default_city="高雄市",
            now_dt=now_sat,
        )
        self.assertEqual(res3["intent"], "create_event")
        self.assertEqual(res3["title"], "交報告")
        self.assertEqual(res3["remind_at"], "2026-12-13 15:00")

        res4 = ai.fallback_parse_intent(
            "我這禮拜五有課時間是下午一點半，那我希望你可以幫我設一個行事曆，是在我上課前的20分鐘提醒我。",
            default_city="高雄市",
            now_dt=now_sat,
        )
        self.assertEqual(res4["intent"], "create_event")
        self.assertEqual(res4["title"], "有課")
        self.assertEqual(res4["event_time"], "2026-12-18 13:30")
        self.assertEqual(res4["remind_at"], "2026-12-18 13:10")
        self.assertEqual(res4["advance_minutes"], 20)

        res5 = ai.fallback_parse_intent(
            "我下禮拜五有課,時間是下午的1點半,那我希望你可以幫我設一個行事曆,是在我上課前20分鐘提醒我要上課了",
            default_city="高雄市",
            now_dt=now_sat,
        )
        self.assertEqual(res5["intent"], "create_event")
        self.assertEqual(res5["title"], "有課")
        self.assertEqual(res5["event_time"], "2026-12-18 13:30")
        self.assertEqual(res5["remind_at"], "2026-12-18 13:10")
        self.assertEqual(res5["advance_minutes"], 20)


if __name__ == "__main__":
    unittest.main()
