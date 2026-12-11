"""Automated tests for standalone Google Calendar + Apple iPhone Calendar (.ics) + iOS Notes test app."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

TEST_ROOT = Path(__file__).resolve().parents[1]
if str(TEST_ROOT) not in sys.path:
    sys.path.insert(0, str(TEST_ROOT))

_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["GOOGLE_CLIENT_ID"] = "test-client-id.apps.googleusercontent.com"
os.environ["GOOGLE_CLIENT_SECRET"] = "test-client-secret"

import app as sync_app_module  # noqa: E402

sync_app_module.DATA_DIR = Path(_TMP_DIR.name)
sync_app_module.EVENTS_FILE = Path(_TMP_DIR.name) / "sample_events.json"
sync_app_module.TOKEN_STORE_FILE = Path(_TMP_DIR.name) / "google_tokens.json"
sync_app_module.TUNNEL_URL_FILE = Path(_TMP_DIR.name) / "tunnel_url.txt"


class _FakeResp:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = str(payload)

    def json(self) -> dict:
        return self._payload


class StandaloneSyncAppTest(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["GOOGLE_CLIENT_ID"] = "test-client-id.apps.googleusercontent.com"
        os.environ["GOOGLE_CLIENT_SECRET"] = "test-client-secret"
        sync_app_module.EVENTS_FILE.unlink(missing_ok=True)
        sync_app_module.TOKEN_STORE_FILE.unlink(missing_ok=True)
        self.client = sync_app_module.app.test_client()

    def test_iphone_detection_and_5_default_events(self) -> None:
        ios_ua = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1"
        r = self.client.get("/", headers={"User-Agent": ios_ua})
        self.assertEqual(r.status_code, 200)
        html = r.data.decode("utf-8")
        self.assertIn("iPhone / iPad (iOS)", html)
        self.assertIn("chkApple", html)
        self.assertIn("chkGoogle", html)
        self.assertIn("chkNotes", html)

        evs = self.client.get("/api/events").get_json()["events"]
        self.assertEqual(len(evs), 5)

    def test_ics_export_and_selective_ids(self) -> None:
        r_all = self.client.get("/api/calendar.ics")
        self.assertEqual(r_all.status_code, 200)
        self.assertIn("text/calendar", r_all.content_type)
        ics_all = r_all.data.decode("utf-8")
        self.assertIn("BEGIN:VCALENDAR", ics_all)
        self.assertEqual(ics_all.count("BEGIN:VEVENT"), 5)
        self.assertIn("RRULE:FREQ=DAILY;COUNT=30", ics_all)
        self.assertIn("BEGIN:VALARM", ics_all)

        r_two = self.client.get("/api/calendar.ics?ids=1,3")
        ics_two = r_two.data.decode("utf-8")
        self.assertEqual(ics_two.count("BEGIN:VEVENT"), 2)

    def test_ios_notes_shortcut_json(self) -> None:
        r = self.client.get("/api/ios-notes.json")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["count"], 5)
        self.assertIn("智慧生活小管家", data["plain_text"])

    def test_google_oauth_flow_and_insert_events_mocked(self) -> None:
        # 1. Start OAuth -> redirects to accounts.google.com with CSRF state
        auth_resp = self.client.get("/auth/google")
        self.assertEqual(auth_resp.status_code, 302)
        loc = auth_resp.headers["Location"]
        self.assertIn("accounts.google.com/o/oauth2/v2/auth", loc)
        state = parse_qs(urlparse(loc).query)["state"][0]

        # 2. Invalid state rejected cleanly
        bad_cb = self.client.get("/auth/google/callback?code=fake&state=wrong")
        self.assertEqual(bad_cb.status_code, 302)
        self.assertEqual(self.client.post("/api/sync/google", json={}).status_code, 401)

        # 3. Valid callback exchanges code & stores refreshable token
        with patch("calendar_sync.requests.post") as mock_post, patch("calendar_sync.requests.get") as mock_get:
            mock_post.return_value = _FakeResp(
                200,
                {"access_token": "ya29.test_access", "refresh_token": "1//test_refresh", "expires_in": 3600},
            )
            mock_get.return_value = _FakeResp(200, {"email": "simon.test@gmail.com"})
            cb = self.client.get(f"/auth/google/callback?code=authcode123&state={state}")
            self.assertEqual(cb.status_code, 302)

            # 4. Batch insert all 5 sample events into primary Google Calendar
            mock_post.return_value = _FakeResp(
                201,
                {"id": "gcal_evt_1", "htmlLink": "https://calendar.google.com/event?eid=1"},
            )
            sync_resp = self.client.post("/api/sync/google", json={})
            self.assertEqual(sync_resp.status_code, 200)
            payload = sync_resp.get_json()
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["created_count"], 5)
            self.assertEqual(payload["email"], "simon.test@gmail.com")


if __name__ == "__main__":
    unittest.main()
