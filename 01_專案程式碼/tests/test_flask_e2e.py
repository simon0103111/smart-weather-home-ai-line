"""End-to-end Flask API and LINE Webhook integration tests."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

# Disable background thread during test run and isolate SQLite DB
os.environ["DISABLE_SCHEDULER"] = "1"
_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["SQLITE_DB_PATH"] = str(Path(_TMP_DIR.name) / "e2e_test.db")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as app_module  # noqa: E402
from config import Config  # noqa: E402
from db import Database  # noqa: E402

# ALWAYS isolate app_module's DB to temp dir even if config was imported earlier by test_core.py!
_ISOLATED_DB = Database(Path(_TMP_DIR.name) / "e2e_test.db")
app_module.db = _ISOLATED_DB
app_module.home_service.db = _ISOLATED_DB
app_module.line_service.db = _ISOLATED_DB
app_module.scheduler_service.db = _ISOLATED_DB


class FlaskE2ETest(unittest.TestCase):
    def setUp(self) -> None:
        self.client = app_module.app.test_client()

    def test_index_and_health(self) -> None:
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        html = r.data.decode("utf-8")
        self.assertIn("智慧生活與模擬家居", html)
        self.assertIn("內建虛擬 ESP32", html)

        h = self.client.get("/health")
        self.assertEqual(h.status_code, 200)
        payload = h.get_json()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["ai_model"], "Furen-std")

        room = self.client.get("/room")
        self.assertEqual(room.status_code, 200)
        room_html = room.data.decode("utf-8")
        self.assertIn("智慧客廳實景模擬器", room_html)
        self.assertIn("fan-blades", room_html)

    def test_settings_events_and_home_controls(self) -> None:
        # Settings GET & POST
        s = self.client.get("/api/settings").get_json()
        self.assertEqual(s["city"], "高雄市")
        self.assertEqual(s["morning_time"], "06:00")

        # Quick +1 min demo event + list + delete
        ev = self.client.post("/api/events/quick-demo", json={"title": "測試Demo提醒"})
        self.assertEqual(ev.status_code, 201)
        ev_id = ev.get_json()["event"]["id"]
        listed = self.client.get("/api/events").get_json()["events"]
        self.assertTrue(any(item["id"] == ev_id for item in listed))
        self.assertEqual(self.client.delete(f"/api/events/{ev_id}").status_code, 200)

        # Home control + Wokwi status endpoint
        ctrl = self.client.post(
            "/api/home/control", json={"device_id": "living_light", "is_on": True}
        )
        self.assertEqual(ctrl.status_code, 200)
        status = self.client.get("/api/home/status")
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.headers.get("Access-Control-Allow-Origin"), "*")
        self.assertTrue(status.get_json()["light"])

        # Away mode turns everything off
        self.client.post("/api/home/control", json={"mode": "home_leave"})
        self.assertFalse(self.client.get("/api/home/status").get_json()["light"])

    def test_line_callback_signature_enforcement(self) -> None:
        body = json.dumps({"events": []}).encode("utf-8")
        bad = self.client.post(
            "/callback",
            data=body,
            content_type="application/json",
            headers={"X-Line-Signature": "invalid"},
        )
        self.assertEqual(bad.status_code, 400)

        if Config.LINE_CHANNEL_SECRET:
            sig = base64.b64encode(
                hmac.new(Config.LINE_CHANNEL_SECRET.encode("utf-8"), body, hashlib.sha256).digest()
            ).decode("utf-8")
            good = self.client.post(
                "/callback",
                data=body,
                content_type="application/json",
                headers={"X-Line-Signature": sig},
            )
            self.assertEqual(good.status_code, 200)

    def test_admin_access_isolation_for_external_visitors(self) -> None:
        ext_headers = {"CF-Connecting-IP": "1.2.3.4", "X-Forwarded-For": "1.2.3.4"}
        # Unauthenticated external visitor blocked from /admin and /api/admin/overview
        r_page = self.client.get("/admin", headers=ext_headers)
        self.assertEqual(r_page.status_code, 302)
        self.assertIn("/admin/login", r_page.headers.get("Location", ""))

        r_api = self.client.get("/api/admin/overview", headers=ext_headers)
        self.assertEqual(r_api.status_code, 401)

        # Public calendar HTML and /api/events are STRICTLY admin-only for external visitors
        ext_home = self.client.get("/", headers=ext_headers).data.decode("utf-8")
        self.assertNotIn("公共行事曆提醒", ext_home)
        self.assertIn("個人專屬頁面入口", ext_home)
        self.assertEqual(self.client.get("/api/events", headers=ext_headers).status_code, 401)
        self.assertEqual(self.client.get("/api/admin/quota", headers=ext_headers).status_code, 401)
        self.assertEqual(
            self.client.post("/api/events", json={"title": "偷建", "remind_at": "2026-12-01 10:00"}, headers=ext_headers).status_code,
            401,
        )
        self.assertEqual(self.client.post("/api/events/quick-demo", json={}, headers=ext_headers).status_code, 401)
        self.assertEqual(self.client.delete("/api/events/1", headers=ext_headers).status_code, 401)

        # Public settings never expose line_user_id to external visitors
        pub_s = self.client.get("/api/settings", headers=ext_headers).get_json()
        self.assertNotIn("line_user_id", pub_s)

        # After logging in with ADMIN_PASSWORD, external admin gets full access including public calendar
        login = self.client.post(
            "/admin/login",
            data={"password": Config.ADMIN_PASSWORD},
            headers=ext_headers,
        )
        self.assertEqual(login.status_code, 302)
        ok_api = self.client.get("/api/admin/overview", headers=ext_headers)
        self.assertEqual(ok_api.status_code, 200)
        self.assertIn("subscribers", ok_api.get_json())
        self.assertEqual(self.client.get("/api/events", headers=ext_headers).status_code, 200)
        q_resp = self.client.get("/api/admin/quota", headers=ext_headers)
        self.assertEqual(q_resp.status_code, 200)
        self.assertIn("limit", q_resp.get_json())
        self.assertIn("used", q_resp.get_json())
        self.assertIn("remaining", q_resp.get_json())
        adm_home = self.client.get("/", headers=ext_headers).data.decode("utf-8")
        self.assertIn("公共行事曆提醒", adm_home)

    def test_personal_portal_token_and_private_room(self) -> None:
        # Forged/missing token rejected
        self.assertEqual(self.client.get("/my").status_code, 403)
        self.assertEqual(self.client.get("/api/my/prefs?token=badtoken").status_code, 403)

        # Valid signed token accesses ONLY that user's prefs, calendar, and private room
        tok = app_module.make_user_token("U_PORTAL_TEST")
        my_resp = self.client.get(f"/my?token={tok}")
        self.assertEqual(my_resp.status_code, 200)
        self.assertIn("/admin", my_resp.data.decode("utf-8"))
        self.assertEqual(self.client.get(f"/room?token={tok}").status_code, 200)

        p = self.client.post(
            f"/api/my/prefs?token={tok}",
            json={"city": "臺中市", "station": "西屯", "morning_time": "07:30", "alert_enabled": True},
        )
        self.assertEqual(p.status_code, 200)
        self.assertEqual(p.get_json()["subscriber"]["city"], "臺中市")

        ev = self.client.post(
            f"/api/my/events?token={tok}",
            json={"title": "個人重複吃藥", "remind_at": "2026-12-01 22:00", "repeat_rule": "daily"},
        )
        self.assertEqual(ev.status_code, 201)
        ev_id = ev.get_json()["event"]["id"]
        sn = self.client.post(f"/api/my/events/{ev_id}/snooze?token={tok}")
        self.assertEqual(sn.status_code, 200)

        # User B and public events MUST NOT appear in User A's personal calendar
        app_module.db.add_event("管理員公用活動", "2026-12-02 09:00", user_id="")
        tok_b = app_module.make_user_token("U_PORTAL_OTHER")
        self.client.post(
            f"/api/my/events?token={tok_b}",
            json={"title": "B的私人行程", "remind_at": "2026-12-02 10:00"},
        )
        a_titles = [e["title"] for e in self.client.get(f"/api/my/events?token={tok}").get_json()["events"]]
        self.assertIn("個人重複吃藥", a_titles)
        self.assertNotIn("管理員公用活動", a_titles)
        self.assertNotIn("B的私人行程", a_titles)

        # Private room toggle does NOT flip shared demo room
        self.client.post("/api/home/control", json={"token": tok, "device_id": "air_conditioner", "is_on": True})
        priv_st = self.client.get(f"/api/home/status?token={tok}").get_json()
        demo_st = self.client.get("/api/home/status").get_json()
        self.assertTrue(priv_st["ac"])
        self.assertEqual(priv_st["room_scope"], "personal")
        self.assertFalse(demo_st["ac"])

    def test_admin_per_friend_calendar_crud_and_isolation(self) -> None:
        ext_headers = {"CF-Connecting-IP": "1.2.3.4", "X-Forwarded-For": "1.2.3.4"}
        app_module.db.upsert_subscriber("U_FRIEND_A", display_name="好友A")
        app_module.db.upsert_subscriber("U_FRIEND_B", display_name="好友B")

        # External non-admin blocked from viewing or creating per-friend events
        self.assertEqual(self.client.get("/api/admin/subscribers/U_FRIEND_A/events", headers=ext_headers).status_code, 401)
        self.assertEqual(
            self.client.post(
                "/api/admin/subscribers/U_FRIEND_A/events",
                json={"title": "偷塞行程", "remind_at": "2026-12-03 09:00"},
                headers=ext_headers,
            ).status_code,
            401,
        )

        # Login as admin and verify /admin UI renders filter + add form
        self.client.post("/admin/login", data={"password": Config.ADMIN_PASSWORD}, headers=ext_headers)
        adm_html = self.client.get("/admin", headers=ext_headers).data.decode("utf-8")
        self.assertIn("adminEventFilterUser", adm_html)
        self.assertIn("adminAddEventForm", adm_html)

        # Admin adds separate events for Friend A, Friend B, and shared
        ev_a = self.client.post(
            "/api/admin/subscribers/U_FRIEND_A/events",
            json={"title": "好友A專屬提醒", "remind_at": "2026-12-03 08:30", "repeat_rule": "daily"},
            headers=ext_headers,
        )
        self.assertEqual(ev_a.status_code, 201)
        ev_a_id = ev_a.get_json()["event"]["id"]

        self.client.post(
            "/api/admin/subscribers/U_FRIEND_B/events",
            json={"title": "好友B專屬提醒", "remind_at": "2026-12-03 09:30"},
            headers=ext_headers,
        )
        app_module.db.add_event("公用行程", "2026-12-03 10:00", user_id="")

        # Querying Friend A returns ONLY Friend A's event
        a_res = self.client.get("/api/admin/subscribers/U_FRIEND_A/events", headers=ext_headers)
        self.assertEqual(a_res.status_code, 200)
        a_titles = [e["title"] for e in a_res.get_json()["events"]]
        self.assertEqual(a_titles, ["好友A專屬提醒"])

        # Friend A's own /my portal also sees the admin-created event
        tok_a = app_module.make_user_token("U_FRIEND_A")
        my_a_titles = [e["title"] for e in self.client.get(f"/api/my/events?token={tok_a}").get_json()["events"]]
        self.assertIn("好友A專屬提醒", my_a_titles)

        # Admin deletes Friend A's event
        del_r = self.client.delete(f"/api/admin/events/{ev_a_id}", headers=ext_headers)
        self.assertEqual(del_r.status_code, 200)
        a_after = self.client.get("/api/admin/subscribers/U_FRIEND_A/events", headers=ext_headers).get_json()["events"]
        self.assertEqual(a_after, [])

        # Friend A updates own personal arrival/away temperature via /api/my/prefs
        p_a = self.client.post(
            f"/api/my/prefs?token={tok_a}",
            json={"temp_threshold": 26, "away_temp_threshold": 31, "home_auto_light": False},
        )
        self.assertEqual(p_a.status_code, 200)
        self.assertEqual(p_a.get_json()["effective_home_prefs"]["temp_threshold"], 26.0)
        self.assertEqual(p_a.get_json()["effective_home_prefs"]["away_temp_threshold"], 31.0)
        self.assertFalse(p_a.get_json()["effective_home_prefs"]["home_auto_light"])

        # Admin can view all friends' thresholds in /api/admin/overview and modify Friend B's threshold
        p_b = self.client.post(
            "/api/admin/subscribers/U_FRIEND_B",
            json={"temp_threshold": 27.5, "pm25_threshold": 30},
            headers=ext_headers,
        )
        self.assertEqual(p_b.status_code, 200)
        self.assertEqual(p_b.get_json()["effective_home_prefs"]["temp_threshold"], 27.5)
        ov_subs = {
            s["user_id"]: s["effective_home_prefs"]
            for s in self.client.get("/api/admin/overview", headers=ext_headers).get_json()["subscribers"]
        }
        self.assertEqual(ov_subs["U_FRIEND_A"]["temp_threshold"], 26.0)
        self.assertEqual(ov_subs["U_FRIEND_B"]["temp_threshold"], 27.5)


if __name__ == "__main__":
    unittest.main()
