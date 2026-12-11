"""Pure-Python calendar & notes sync helpers: RFC 5545 .ics, Google OAuth2 + Calendar v3, and iOS Shortcuts JSON."""

from __future__ import annotations

import json
import secrets
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

TAIPEI_TZ = timezone(timedelta(hours=8))

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"
GOOGLE_CAL_EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
GOOGLE_CAL_SCOPES = (
    "https://www.googleapis.com/auth/calendar.events "
    "https://www.googleapis.com/auth/userinfo.email"
)


def now_taipei() -> datetime:
    return datetime.now(TAIPEI_TZ)


def build_default_sample_events(base_dt: datetime | None = None) -> list[dict[str, Any]]:
    """Build 5 realistic sample schedule items relative to current Taipei time."""
    now = base_dt or now_taipei()
    day1 = (now + timedelta(days=1)).replace(hour=8, minute=30, second=0, microsecond=0)
    day2 = (now + timedelta(days=2)).replace(hour=14, minute=0, second=0, microsecond=0)
    day_daily = now.replace(hour=21, minute=0, second=0, microsecond=0)
    if day_daily <= now:
        day_daily += timedelta(days=1)
    day3 = (now + timedelta(days=3)).replace(hour=10, minute=0, second=0, microsecond=0)
    day5 = (now + timedelta(days=5)).replace(hour=18, minute=0, second=0, microsecond=0)

    return [
        {
            "id": 1,
            "title": "☀️ 出門帶傘與天氣檢查提醒",
            "start_at": day1.strftime("%Y-%m-%d %H:%M"),
            "duration_minutes": 30,
            "location": "高雄市",
            "description": "【測試行程 1】檢查今日氣溫與降雨機率，並決定是否啟動智慧家居。",
            "repeat_rule": "",
        },
        {
            "id": 2,
            "title": "📚 網際網路設計實習專題討論",
            "start_at": day2.strftime("%Y-%m-%d %H:%M"),
            "duration_minutes": 60,
            "location": "高科大實驗室",
            "description": "【測試行程 2】組員討論簡報內容與 VM + LINE Demo 流程。",
            "repeat_rule": "",
        },
        {
            "id": 3,
            "title": "💊 每日睡前保養與吃維他命提醒",
            "start_at": day_daily.strftime("%Y-%m-%d %H:%M"),
            "duration_minutes": 15,
            "location": "家裡",
            "description": "【測試行程 3】每日重複提醒測試（RFC 5545 / Google RRULE daily）。",
            "repeat_rule": "daily",
        },
        {
            "id": 4,
            "title": "🎤 期末報告簡報上台排練",
            "start_at": day3.strftime("%Y-%m-%d %H:%M"),
            "duration_minutes": 90,
            "location": "教室",
            "description": "【測試行程 4】對照 10 頁簡報逐頁演練口語講稿與現場操作。",
            "repeat_rule": "",
        },
        {
            "id": 5,
            "title": "🚀 專題總驗收與系統備份",
            "start_at": day5.strftime("%Y-%m-%d %H:%M"),
            "duration_minutes": 60,
            "location": "線上 / GitHub",
            "description": "【測試行程 5】執行全站測試並確認隨身硬碟與 GitHub 同步完成。",
            "repeat_rule": "",
        },
    ]


def _escape_ics_text(text: str) -> str:
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", "\\n")
        .replace(",", "\\,")
        .replace(";", "\\;")
    )


def _fold_ics_line(line: str) -> str:
    """Fold lines safely to keep strict RFC 5545 compatibility across iOS/macOS Calendar."""
    if len(line.encode("utf-8")) <= 74:
        return line
    out: list[str] = []
    cur = ""
    for ch in line:
        if len((cur + ch).encode("utf-8")) > 72:
            out.append(cur)
            cur = " " + ch
        else:
            cur += ch
    if cur:
        out.append(cur)
    return "\r\n".join(out)


def build_ics_calendar(
    events: list[dict[str, Any]],
    cal_name: str = "智慧生活小管家｜測試行事曆",
) -> str:
    """Generate RFC 5545 UTF-8 .ics payload supported natively by iPhone Safari, Apple Calendar, and Google Calendar."""
    now_utc = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//NKUST SmartWeatherHome//Calendar Sync Test//ZH-TW",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape_ics_text(cal_name)}",
        "X-WR-TIMEZONE:Asia/Taipei",
        "BEGIN:VTIMEZONE",
        "TZID:Asia/Taipei",
        "BEGIN:STANDARD",
        "DTSTART:19700101T000000",
        "TZOFFSETFROM:+0800",
        "TZOFFSETTO:+0800",
        "TZNAME:CST",
        "END:STANDARD",
        "END:VTIMEZONE",
    ]

    for ev in events:
        start_naive = datetime.strptime(ev["start_at"], "%Y-%m-%d %H:%M")
        dur = max(10, int(ev.get("duration_minutes") or 30))
        end_naive = start_naive + timedelta(minutes=dur)
        uid = f"smart-home-test-{ev['id']}-{start_naive.strftime('%Y%m%d%H%M')}@nkust.local"

        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uid}",
                f"DTSTAMP:{now_utc}",
                f"DTSTART;TZID=Asia/Taipei:{start_naive.strftime('%Y%m%dT%H%M%S')}",
                f"DTEND;TZID=Asia/Taipei:{end_naive.strftime('%Y%m%dT%H%M%S')}",
                f"SUMMARY:{_escape_ics_text(ev['title'])}",
                f"DESCRIPTION:{_escape_ics_text(ev.get('description') or '')}",
                f"LOCATION:{_escape_ics_text(ev.get('location') or '')}",
                "STATUS:CONFIRMED",
            ]
        )
        rep = str(ev.get("repeat_rule") or "").lower()
        if rep == "daily":
            lines.append("RRULE:FREQ=DAILY;COUNT=30")
        elif rep == "weekly":
            lines.append("RRULE:FREQ=WEEKLY;COUNT=12")
        lines.extend(
            [
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{_escape_ics_text(ev['title'])}",
                "TRIGGER:-PT10M",
                "END:VALARM",
                "END:VEVENT",
            ]
        )

    lines.append("END:VCALENDAR")
    folded = [_fold_ics_line(line) for line in lines]
    return "\r\n".join(folded) + "\r\n"


def build_google_template_url(ev: dict[str, Any]) -> str:
    """Zero-OAuth fallback URL that opens Google Calendar directly with pre-filled event details."""
    start_naive = datetime.strptime(ev["start_at"], "%Y-%m-%d %H:%M")
    end_naive = start_naive + timedelta(minutes=max(10, int(ev.get("duration_minutes") or 30)))
    dates = f"{start_naive.strftime('%Y%m%dT%H%M%S')}/{end_naive.strftime('%Y%m%dT%H%M%S')}"
    params = {
        "action": "TEMPLATE",
        "text": ev["title"],
        "dates": dates,
        "ctz": "Asia/Taipei",
        "details": ev.get("description") or "",
        "location": ev.get("location") or "",
    }
    if str(ev.get("repeat_rule") or "").lower() == "daily":
        params["recur"] = "RRULE:FREQ=DAILY;COUNT=30"
    elif str(ev.get("repeat_rule") or "").lower() == "weekly":
        params["recur"] = "RRULE:FREQ=WEEKLY;COUNT=12"
    return "https://calendar.google.com/calendar/render?" + urllib.parse.urlencode(params)


def build_ios_notes_payload(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Structured JSON tailored for Apple iOS Shortcuts -> Apple Notes / Reminders."""
    lines = ["📅 智慧生活小管家｜同步行程清單（5 筆測試）", f"更新時間：{now_taipei().strftime('%Y-%m-%d %H:%M')}", ""]
    items = []
    for idx, ev in enumerate(events, start=1):
        rep_txt = " (每日重複)" if ev.get("repeat_rule") == "daily" else (
            " (每週重複)" if ev.get("repeat_rule") == "weekly" else ""
        )
        lines.append(f"{idx}. [{ev['start_at']}{rep_txt}] {ev['title']}")
        if ev.get("location"):
            lines.append(f"   📍 地點：{ev['location']}")
        if ev.get("description"):
            lines.append(f"   📝 {ev['description']}")
        items.append(
            {
                "id": ev["id"],
                "title": ev["title"],
                "start_at": ev["start_at"],
                "location": ev.get("location") or "",
                "repeat_rule": ev.get("repeat_rule") or "",
                "line": f"[{ev['start_at']}] {ev['title']}",
            }
        )

    return {
        "ok": True,
        "count": len(items),
        "note_title": f"智慧管家測試行程 ({now_taipei().strftime('%m/%d')})",
        "plain_text": "\n".join(lines),
        "items": items,
    }


class GoogleCalendarClient:
    """Lightweight OAuth2 + Google Calendar v3 client using pure requests (no bloated SDK required)."""

    def __init__(self, client_id: str, client_secret: str, token_store_path: Path) -> None:
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()
        self.token_store_path = token_store_path
        self.token_store_path.parent.mkdir(parents=True, exist_ok=True)

    @property
    def is_configured(self) -> bool:
        return bool(
            self.client_id
            and self.client_secret
            and not self.client_id.startswith("請填入")
            and not self.client_secret.startswith("請填入")
        )

    def _load_store(self) -> dict[str, Any]:
        if not self.token_store_path.is_file():
            return {}
        try:
            data = json.loads(self.token_store_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_store(self, data: dict[str, Any]) -> None:
        self.token_store_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def build_auth_url(self, redirect_uri: str, state: str) -> str:
        params = {
            "client_id": self.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": GOOGLE_CAL_SCOPES,
            "access_type": "offline",
            "include_granted_scopes": "true",
            "prompt": "consent",
            "state": state,
        }
        return f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"

    def exchange_code(self, code: str, redirect_uri: str) -> tuple[dict[str, Any] | None, str]:
        if not self.is_configured:
            return None, "尚未設定 GOOGLE_CLIENT_ID 與 GOOGLE_CLIENT_SECRET"
        resp = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            timeout=12,
        )
        if resp.status_code != 200:
            return None, f"Google Token 交換失敗 (HTTP {resp.status_code}): {resp.text[:180]}"

        tok = resp.json()
        access_token = tok.get("access_token", "")
        email = ""
        if access_token:
            try:
                u = requests.get(
                    GOOGLE_USERINFO_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                    timeout=8,
                )
                if u.status_code == 200:
                    email = str(u.json().get("email") or "")
            except Exception:
                pass

        user_key = email or f"google_{secrets.token_hex(4)}"
        store = self._load_store()
        prev = store.get(user_key, {})
        record = {
            "email": email,
            "access_token": access_token,
            "refresh_token": tok.get("refresh_token") or prev.get("refresh_token", ""),
            "expires_at": time.time() + int(tok.get("expires_in", 3600)) - 60,
            "synced_event_ids": prev.get("synced_event_ids", {}),
            "updated_at": now_taipei().strftime("%Y-%m-%d %H:%M:%S"),
        }
        store[user_key] = record
        self._save_store(store)
        return record, "ok"

    def get_valid_token(self, user_key: str) -> tuple[str | None, str]:
        store = self._load_store()
        rec = store.get(user_key)
        if not rec:
            return None, "尚未完成 Google 帳號授權"
        if float(rec.get("expires_at", 0)) > time.time() and rec.get("access_token"):
            return rec["access_token"], "ok"

        refresh_tok = rec.get("refresh_token", "")
        if not refresh_tok:
            return None, "授權已過期，請重新點選「Google 授權登入」"

        resp = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": refresh_tok,
                "grant_type": "refresh_token",
            },
            timeout=12,
        )
        if resp.status_code != 200:
            return None, f"更新 Google 憑證失敗 (HTTP {resp.status_code})"
        new_tok = resp.json()
        rec["access_token"] = new_tok.get("access_token", "")
        rec["expires_at"] = time.time() + int(new_tok.get("expires_in", 3600)) - 60
        rec["updated_at"] = now_taipei().strftime("%Y-%m-%d %H:%M:%S")
        store[user_key] = rec
        self._save_store(store)
        return rec["access_token"], "ok"

    def get_user_record(self, user_key: str) -> dict[str, Any] | None:
        return self._load_store().get(user_key)

    def insert_events(
        self,
        user_key: str,
        events: list[dict[str, Any]],
    ) -> dict[str, Any]:
        token, err = self.get_valid_token(user_key)
        if not token:
            return {"ok": False, "error": err, "results": []}

        store = self._load_store()
        rec = store.get(user_key, {})
        synced_map: dict[str, str] = rec.get("synced_event_ids", {})

        results: list[dict[str, Any]] = []
        created_count = 0
        for ev in events:
            start_naive = datetime.strptime(ev["start_at"], "%Y-%m-%d %H:%M")
            dur = max(10, int(ev.get("duration_minutes") or 30))
            end_naive = start_naive + timedelta(minutes=dur)
            payload: dict[str, Any] = {
                "summary": ev["title"],
                "location": ev.get("location") or "",
                "description": ev.get("description") or "",
                "start": {"dateTime": start_naive.strftime("%Y-%m-%dT%H:%M:00+08:00"), "timeZone": "Asia/Taipei"},
                "end": {"dateTime": end_naive.strftime("%Y-%m-%dT%H:%M:00+08:00"), "timeZone": "Asia/Taipei"},
                "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 10}]},
            }
            rep = str(ev.get("repeat_rule") or "").lower()
            if rep == "daily":
                payload["recurrence"] = ["RRULE:FREQ=DAILY;COUNT=30"]
            elif rep == "weekly":
                payload["recurrence"] = ["RRULE:FREQ=WEEKLY;COUNT=12"]

            resp = requests.post(
                GOOGLE_CAL_EVENTS_URL,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=payload,
                timeout=12,
            )
            if resp.status_code in (200, 201):
                data = resp.json()
                created_count += 1
                synced_map[str(ev["id"])] = str(data.get("id") or "")
                results.append(
                    {
                        "id": ev["id"],
                        "title": ev["title"],
                        "ok": True,
                        "google_event_id": data.get("id"),
                        "htmlLink": data.get("htmlLink"),
                    }
                )
            else:
                results.append(
                    {
                        "id": ev["id"],
                        "title": ev["title"],
                        "ok": False,
                        "error": f"HTTP {resp.status_code}: {resp.text[:140]}",
                    }
                )

        rec["synced_event_ids"] = synced_map
        store[user_key] = rec
        self._save_store(store)
        return {
            "ok": created_count > 0,
            "created_count": created_count,
            "total": len(events),
            "email": rec.get("email", ""),
            "results": results,
        }
