"""LINE Messaging API service (HMAC-SHA256 verification, Push, Reply, Flex Message)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from typing import Any

import requests

from config import Config, now_taipei
from db import Database

LINE_PUSH_URL = "https://api.line.me/v2/bot/message/push"
LINE_MULTICAST_URL = "https://api.line.me/v2/bot/message/multicast"
LINE_BROADCAST_URL = "https://api.line.me/v2/bot/message/broadcast"
LINE_QUOTA_URL = "https://api.line.me/v2/bot/message/quota"
LINE_QUOTA_CONSUMPTION_URL = "https://api.line.me/v2/bot/message/quota/consumption"
LINE_PROFILE_URL = "https://api.line.me/v2/bot/profile/{user_id}"
LINE_CONTENT_URL = "https://api-data.line.me/v2/bot/message/{message_id}/content"
LINE_REPLY_URL = "https://api.line.me/v2/bot/message/reply"
LINE_WEBHOOK_ENDPOINT_URL = "https://api.line.me/v2/bot/channel/webhook/endpoint"
LINE_WEBHOOK_TEST_URL = "https://api.line.me/v2/bot/channel/webhook/test"
LINE_RICHMENU_URL = "https://api.line.me/v2/bot/richmenu"
LINE_RICHMENU_UPLOAD_URL = "https://api-data.line.me/v2/bot/richmenu/{rich_menu_id}/content"
LINE_RICHMENU_DEFAULT_URL = "https://api.line.me/v2/bot/user/all/richmenu/{rich_menu_id}"


def verify_line_signature(body: bytes, signature: str | None, channel_secret: str | None = None) -> bool:
    """Verify X-Line-Signature header using HMAC-SHA256 + Base64."""
    secret = (channel_secret if channel_secret is not None else Config.LINE_CHANNEL_SECRET).strip()
    if not secret or not signature:
        return False
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode("utf-8")
    return hmac.compare_digest(expected, signature.strip())


def build_weather_flex_message(
    weather: dict[str, Any],
    advice: str,
    title_prefix: str = "早安出門提醒",
    events: list[dict[str, Any]] | None = None,
    web_url: str = "",
) -> dict[str, Any]:
    """Build a polished LINE Flex Message bubble card for weather + PM2.5 + AI advice."""
    city = weather.get("city", "高雄市")
    day_label = weather.get("day_label", "今天")
    wx = weather.get("wx", "-")
    min_t = weather.get("min_temp", "-")
    max_t = weather.get("max_temp", "-")
    pop = weather.get("pop", "-")
    pm25 = weather.get("pm25")
    pm25_str = f"{pm25:.0f} μg/m³" if isinstance(pm25, (int, float)) else "無資料"
    air_status = weather.get("air_status", "普通")
    air_color = weather.get("air_color", "#06a34b")
    station = weather.get("station", city)

    body_contents: list[dict[str, Any]] = [
        {
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {
                    "type": "text",
                    "text": f"{min_t:.0f}° ~ {max_t:.0f}°C"
                    if isinstance(min_t, (int, float)) and isinstance(max_t, (int, float))
                    else f"{min_t}° ~ {max_t}°C",
                    "size": "xxl",
                    "weight": "bold",
                    "color": "#135d7f",
                    "flex": 3,
                },
                {
                    "type": "text",
                    "text": f"☔ {pop:.0f}%" if isinstance(pop, (int, float)) else f"☔ {pop}%",
                    "size": "lg",
                    "weight": "bold",
                    "color": "#e86f2c",
                    "align": "end",
                    "gravity": "center",
                    "flex": 2,
                },
            ],
        },
        {
            "type": "text",
            "text": f"{day_label}天氣：{wx} ｜ {weather.get('rain_gear', '')}".strip(" ｜"),
            "size": "sm",
            "color": "#444444",
            "margin": "sm",
            "wrap": True,
        },
        {
            "type": "box",
            "layout": "horizontal",
            "margin": "md",
            "paddingAll": "10px",
            "backgroundColor": "#f4f7f9",
            "cornerRadius": "8px",
            "contents": [
                {
                    "type": "text",
                    "text": f"PM2.5 ({station})：{pm25_str}",
                    "size": "sm",
                    "color": "#222222",
                    "flex": 3,
                    "wrap": True,
                },
                {
                    "type": "text",
                    "text": air_status,
                    "size": "sm",
                    "weight": "bold",
                    "color": air_color,
                    "align": "end",
                    "flex": 2,
                    "wrap": True,
                },
            ],
        },
        {
            "type": "box",
            "layout": "vertical",
            "margin": "md",
            "paddingAll": "10px",
            "backgroundColor": "#e7f7ee",
            "cornerRadius": "8px",
            "contents": [
                {
                    "type": "text",
                    "text": "🤖 AI 智慧建議",
                    "size": "xs",
                    "weight": "bold",
                    "color": "#067a36",
                },
                {
                    "type": "text",
                    "text": advice,
                    "size": "sm",
                    "color": "#222222",
                    "margin": "xs",
                    "wrap": True,
                },
            ],
        },
    ]

    timeline = weather.get("timeline") or []
    if timeline:
        tl_rows: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": "🕒 未來 36 小時分段趨勢",
                "size": "xs",
                "weight": "bold",
                "color": "#135d7f",
                "margin": "xs",
            }
        ]
        for slot in timeline[:3]:
            tl_rows.append(
                {
                    "type": "box",
                    "layout": "horizontal",
                    "margin": "xs",
                    "contents": [
                        {
                            "type": "text",
                            "text": str(slot.get("label", "")),
                            "size": "xs",
                            "color": "#475569",
                            "flex": 3,
                        },
                        {
                            "type": "text",
                            "text": f"{slot.get('min_temp', 0):.0f}~{slot.get('max_temp', 0):.0f}°C",
                            "size": "xs",
                            "weight": "bold",
                            "color": "#1e293b",
                            "flex": 3,
                            "align": "center",
                        },
                        {
                            "type": "text",
                            "text": f"☔{slot.get('pop', 0):.0f}%",
                            "size": "xs",
                            "weight": "bold",
                            "color": "#e86f2c" if (slot.get("pop", 0) or 0) >= 50 else "#0f766e",
                            "flex": 2,
                            "align": "end",
                        },
                    ],
                }
            )
        body_contents.append(
            {
                "type": "box",
                "layout": "vertical",
                "margin": "md",
                "paddingAll": "9px",
                "backgroundColor": "#f8fafc",
                "cornerRadius": "8px",
                "contents": tl_rows,
            }
        )

    if events:
        event_lines = "\n".join(f"• {e['remind_at'][-5:]} {e['title']}" for e in events[:4])
        body_contents.append(
            {
                "type": "box",
                "layout": "vertical",
                "margin": "md",
                "contents": [
                    {
                        "type": "text",
                        "text": "📅 今日行事曆提醒",
                        "size": "xs",
                        "weight": "bold",
                        "color": "#135d7f",
                    },
                    {
                        "type": "text",
                        "text": event_lines,
                        "size": "sm",
                        "color": "#333333",
                        "margin": "xs",
                        "wrap": True,
                    },
                ],
            }
        )

    bubble: dict[str, Any] = {
        "type": "bubble",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#135d7f",
            "paddingAll": "14px",
            "contents": [
                {
                    "type": "text",
                    "text": f"{title_prefix}｜{city}",
                    "color": "#ffffff",
                    "weight": "bold",
                    "size": "md",
                }
            ],
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "contents": body_contents,
        },
    }

    if web_url and web_url.startswith("https://"):
        bubble["footer"] = {
            "type": "box",
            "layout": "vertical",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#06c755",
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": "開啟智慧家居與行事曆面板",
                        "uri": web_url,
                    },
                }
            ],
        }

    alt_text = f"【{title_prefix}｜{city}】{wx} {min_t}~{max_t}°C 降雨{pop}% PM2.5:{pm25_str}"
    return {
        "type": "flex",
        "altText": alt_text[:390],
        "contents": bubble,
    }


def attach_quick_reply(message: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any]:
    """Attach LINE Quick Reply bubbles to any message object safely."""
    out = dict(message)
    if items:
        out["quickReply"] = {"items": items[:13]}
    return out


def default_weather_quick_replies() -> list[dict[str, Any]]:
    return [
        {"type": "action", "action": {"type": "message", "label": "🌧️ 那明天呢？", "text": "那明天呢？"}},
        {"type": "action", "action": {"type": "message", "label": "📅 我的行程", "text": "行程"}},
        {"type": "action", "action": {"type": "message", "label": "🏠 我到家了", "text": "我到家了"}},
        {"type": "action", "action": {"type": "location", "label": "📍 傳定位查最近測站"}},
        {"type": "action", "action": {"type": "message", "label": "⚙️ 我的設定", "text": "我的設定"}},
    ]


def onboarding_quick_replies() -> list[dict[str, Any]]:
    return [
        {"type": "action", "action": {"type": "message", "label": "⏰ 設早上 07:00", "text": "每天早上7點推播"}},
        {"type": "action", "action": {"type": "message", "label": "⏰ 設早上 08:00", "text": "每天早上8點推播"}},
        {"type": "action", "action": {"type": "message", "label": "🌤️ 今日天氣", "text": "今天天氣"}},
        {"type": "action", "action": {"type": "location", "label": "📍 傳定位設測站"}},
        {"type": "action", "action": {"type": "message", "label": "⚙️ 我的設定", "text": "我的設定"}},
    ]


def build_events_flex_message(
    events: list[dict[str, Any]], personal_url: str = ""
) -> dict[str, Any]:
    """Build interactive LINE Flex Card for pending calendar reminders with Snooze/Delete buttons."""
    rows: list[dict[str, Any]] = []
    for ev in events[:6]:
        rep = ev.get("repeat_rule") or ""
        rep_badge = " 🔁每天" if rep == "daily" else (" 🔁每週" if rep == "weekly" else "")
        rows.append(
            {
                "type": "box",
                "layout": "vertical",
                "margin": "md",
                "paddingAll": "10px",
                "backgroundColor": "#f8fafc",
                "cornerRadius": "8px",
                "contents": [
                    {
                        "type": "text",
                        "text": f"📌 {ev['title']}{rep_badge}",
                        "weight": "bold",
                        "size": "sm",
                        "color": "#1f2328",
                        "wrap": True,
                    },
                    {
                        "type": "text",
                        "text": f"🕒 {ev['remind_at']}",
                        "size": "xs",
                        "color": "#475569",
                        "margin": "xs",
                    },
                    {
                        "type": "box",
                        "layout": "horizontal",
                        "spacing": "sm",
                        "margin": "sm",
                        "contents": [
                            {
                                "type": "button",
                                "style": "secondary",
                                "height": "sm",
                                "action": {
                                    "type": "postback",
                                    "label": "💤 延後10分",
                                    "data": f"action=snooze&event_id={ev['id']}&mins=10",
                                    "displayText": f"將「{ev['title']}」延後10分鐘",
                                },
                            },
                            {
                                "type": "button",
                                "style": "secondary",
                                "color": "#fee2e2",
                                "height": "sm",
                                "action": {
                                    "type": "postback",
                                    "label": "🗑️ 刪除",
                                    "data": f"action=delete_event&event_id={ev['id']}",
                                    "displayText": f"刪除行程「{ev['title']}」",
                                },
                            },
                        ],
                    },
                ],
            }
        )

    bubble: dict[str, Any] = {
        "type": "bubble",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#0f766e",
            "paddingAll": "14px",
            "contents": [
                {
                    "type": "text",
                    "text": f"📅 您的待提醒行事曆（共 {len(events)} 筆）",
                    "color": "#ffffff",
                    "weight": "bold",
                    "size": "md",
                }
            ],
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "contents": rows,
        },
    }
    if personal_url and personal_url.startswith("https://"):
        bubble["footer"] = {
            "type": "box",
            "layout": "vertical",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#135d7f",
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": "🌐 開啟我的個人網頁管理",
                        "uri": personal_url,
                    },
                }
            ],
        }

    return {
        "type": "flex",
        "altText": f"📅 您目前有 {len(events)} 筆待提醒行事曆",
        "contents": bubble,
    }


class LineService:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.access_token = Config.LINE_CHANNEL_ACCESS_TOKEN
        self._quota_cache: tuple[float, dict[str, Any]] | None = None

    def invalidate_quota_cache(self) -> None:
        """Clear cached monthly quota so next admin query fetches exact post-push count."""
        self._quota_cache = None

    def get_message_quota(self, force_refresh: bool = False) -> dict[str, Any]:
        """Fetch official LINE monthly push limit & consumption (100% FREE read-only API)."""
        now_ts = time.time()
        if not force_refresh and self._quota_cache and (now_ts - self._quota_cache[0]) < 60:
            cached = dict(self._quota_cache[1])
            cached["cached"] = True
            return cached

        if not self.access_token:
            return {"ok": False, "limit": 200, "used": 0, "remaining": 200, "detail": "尚未設定 Token"}

        auth_headers = {"Authorization": f"Bearer {self.access_token}"}
        try:
            r_limit = requests.get(LINE_QUOTA_URL, headers=auth_headers, timeout=8)
            r_used = requests.get(LINE_QUOTA_CONSUMPTION_URL, headers=auth_headers, timeout=8)
            if r_limit.status_code != 200 or r_used.status_code != 200:
                return {
                    "ok": False,
                    "limit": 200,
                    "used": 0,
                    "remaining": 200,
                    "detail": f"HTTP {r_limit.status_code}/{r_used.status_code}",
                }
            limit_json = r_limit.json()
            used_json = r_used.json()
            q_type = str(limit_json.get("type", "limited"))
            limit_val = int(limit_json.get("value", 200)) if q_type == "limited" else 999999
            used_val = int(used_json.get("totalUsage", 0))
            remaining_val = max(0, limit_val - used_val)
            pct = round((used_val / limit_val) * 100.0, 1) if limit_val > 0 else 0.0
            result = {
                "ok": True,
                "type": q_type,
                "limit": limit_val,
                "used": used_val,
                "remaining": remaining_val,
                "percent": pct,
                "updated_at": now_taipei().strftime("%Y-%m-%d %H:%M:%S"),
                "cached": False,
            }
            self._quota_cache = (now_ts, result)
            return result
        except Exception as exc:
            if self._quota_cache:
                stale = dict(self._quota_cache[1])
                stale["cached"] = True
                return stale
            return {"ok": False, "limit": 200, "used": 0, "remaining": 200, "detail": str(exc)}

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }

    def push_messages(
        self,
        user_id: str,
        messages: list[dict[str, Any]],
        channel: str = "push",
        fallback_text: str = "",
    ) -> tuple[bool, str]:
        target = (user_id or "").strip()
        summary = fallback_text or str(messages[0].get("altText") or messages[0].get("text", ""))
        if not self.access_token or not target:
            detail = "尚未設定 LINE_CHANNEL_ACCESS_TOKEN 或 LINE_USER_ID"
            self.db.add_log(channel, summary, "skipped", target_id=target, detail=detail)
            return False, detail

        try:
            resp = requests.post(
                LINE_PUSH_URL,
                headers=self._headers(),
                json={"to": target, "messages": messages},
                timeout=8,
            )
            if resp.status_code == 200:
                self.invalidate_quota_cache()
                self.db.add_log(channel, summary, "sent", target_id=target, detail="HTTP 200")
                return True, "推播成功"

            # If Flex Message rejected by LINE schema, retry once with plain text
            if fallback_text and messages[0].get("type") == "flex":
                retry = requests.post(
                    LINE_PUSH_URL,
                    headers=self._headers(),
                    json={"to": target, "messages": [{"type": "text", "text": fallback_text[:4900]}]},
                    timeout=8,
                )
                if retry.status_code == 200:
                    self.invalidate_quota_cache()
                    self.db.add_log(
                        channel, fallback_text, "sent", target_id=target, detail="Flex fallback text OK"
                    )
                    return True, "推播成功（純文字備援）"

            detail = f"HTTP {resp.status_code}: {resp.text[:180]}"
            self.db.add_log(channel, summary, "failed", target_id=target, detail=detail)
            return False, detail
        except Exception as exc:
            detail = str(exc)
            self.db.add_log(channel, summary, "failed", target_id=target, detail=detail)
            return False, detail

    def push_text(self, user_id: str, text: str, channel: str = "push") -> tuple[bool, str]:
        return self.push_messages(
            user_id,
            [{"type": "text", "text": text[:4900]}],
            channel=channel,
            fallback_text=text,
        )

    def broadcast_messages(
        self,
        messages: list[dict[str, Any]],
        channel: str = "broadcast",
        fallback_text: str = "",
    ) -> tuple[bool, str]:
        """Broadcast to ALL friends who have added this LINE Official Account."""
        summary = fallback_text or str(messages[0].get("altText") or messages[0].get("text", ""))
        if not self.access_token:
            detail = "尚未設定 LINE_CHANNEL_ACCESS_TOKEN"
            self.db.add_log(channel, summary, "skipped", target_id="ALL_FRIENDS", detail=detail)
            return False, detail
        try:
            resp = requests.post(
                LINE_BROADCAST_URL,
                headers=self._headers(),
                json={"messages": messages},
                timeout=8,
            )
            if resp.status_code == 200:
                self.invalidate_quota_cache()
                self.db.add_log(channel, summary, "sent", target_id="ALL_FRIENDS", detail="Broadcast HTTP 200")
                return True, "已廣播給全部好友！"

            if fallback_text and messages[0].get("type") == "flex":
                retry = requests.post(
                    LINE_BROADCAST_URL,
                    headers=self._headers(),
                    json={"messages": [{"type": "text", "text": fallback_text[:4900]}]},
                    timeout=8,
                )
                if retry.status_code == 200:
                    self.invalidate_quota_cache()
                    self.db.add_log(
                        channel, fallback_text, "sent", target_id="ALL_FRIENDS", detail="Broadcast fallback text OK"
                    )
                    return True, "已廣播給全部好友（純文字備援）"

            detail = f"HTTP {resp.status_code}: {resp.text[:180]}"
            self.db.add_log(channel, summary, "failed", target_id="ALL_FRIENDS", detail=detail)
            return False, detail
        except Exception as exc:
            detail = str(exc)
            self.db.add_log(channel, summary, "failed", target_id="ALL_FRIENDS", detail=detail)
            return False, detail

    def fetch_user_display_name(self, user_id: str) -> str:
        """Fetch a friend's LINE display name for the subscribers list."""
        uid = (user_id or "").strip()
        if not self.access_token or not uid:
            return ""
        try:
            r = requests.get(
                LINE_PROFILE_URL.format(user_id=uid),
                headers={"Authorization": f"Bearer {self.access_token}"},
                timeout=5,
            )
            if r.status_code == 200:
                return str(r.json().get("displayName", ""))
        except Exception:
            pass
        return ""

    def download_message_content(self, message_id: str) -> bytes | None:
        """Download binary audio/image content sent by a LINE user (used for Whisper ASR)."""
        mid = (message_id or "").strip()
        if not self.access_token or not mid:
            return None
        try:
            r = requests.get(
                LINE_CONTENT_URL.format(message_id=mid),
                headers={"Authorization": f"Bearer {self.access_token}"},
                timeout=12,
            )
            if r.status_code == 200:
                return r.content
        except Exception:
            pass
        return None

    def register_subscriber(self, user_id: str, active: bool = True) -> None:
        uid = (user_id or "").strip()
        if not uid:
            return
        name = self.fetch_user_display_name(uid) if active else ""
        self.db.upsert_subscriber(uid, display_name=name, active=active)

    def multicast_messages(
        self,
        user_ids: list[str],
        messages: list[dict[str, Any]],
        channel: str = "multicast",
        fallback_text: str = "",
    ) -> tuple[bool, str]:
        """Instantly push to an explicit list of up to 500 friend userIds (zero broadcast lag!)."""
        clean_ids = list(dict.fromkeys(uid.strip() for uid in user_ids if uid and uid.strip()))[:500]
        summary = fallback_text or str(messages[0].get("altText") or messages[0].get("text", ""))
        if not self.access_token or not clean_ids:
            detail = "尚未設定 Token 或沒有目標好友"
            self.db.add_log(channel, summary, "skipped", target_id="MULTICAST", detail=detail)
            return False, detail
        try:
            resp = requests.post(
                LINE_MULTICAST_URL,
                headers=self._headers(),
                json={"to": clean_ids, "messages": messages},
                timeout=8,
            )
            if resp.status_code == 200:
                self.invalidate_quota_cache()
                detail = f"Multicast 即時群發成功（共 {len(clean_ids)} 人）"
                self.db.add_log(channel, summary, "sent", target_id=f"{len(clean_ids)}位好友", detail=detail)
                return True, detail

            if fallback_text and messages[0].get("type") == "flex":
                retry = requests.post(
                    LINE_MULTICAST_URL,
                    headers=self._headers(),
                    json={"to": clean_ids, "messages": [{"type": "text", "text": fallback_text[:4900]}]},
                    timeout=8,
                )
                if retry.status_code == 200:
                    self.invalidate_quota_cache()
                    detail = f"Multicast 群發成功（共 {len(clean_ids)} 人，純文字備援）"
                    self.db.add_log(channel, fallback_text, "sent", target_id=f"{len(clean_ids)}位好友", detail=detail)
                    return True, detail

            detail = f"HTTP {resp.status_code}: {resp.text[:180]}"
            self.db.add_log(channel, summary, "failed", target_id=f"{len(clean_ids)}位好友", detail=detail)
            return False, detail
        except Exception as exc:
            detail = str(exc)
            self.db.add_log(channel, summary, "failed", target_id="MULTICAST", detail=detail)
            return False, detail

    def deliver_messages(
        self,
        user_id: str,
        messages: list[dict[str, Any]],
        channel: str = "push",
        fallback_text: str = "",
        push_mode: str | None = None,
    ) -> tuple[bool, str]:
        """Send to single user, or to ALL friends (instant Multicast when >=2 tracked, else Broadcast)."""
        mode = push_mode or self.db.get_settings().get("push_mode", "single")
        if mode == "broadcast":
            subs = [s["user_id"] for s in self.db.list_subscribers(active_only=True)]
            if user_id and user_id not in subs:
                subs.append(user_id)
            if len(subs) >= 2:
                return self.multicast_messages(subs, messages, channel=channel, fallback_text=fallback_text)
            return self.broadcast_messages(messages, channel=channel, fallback_text=fallback_text)
        return self.push_messages(user_id, messages, channel=channel, fallback_text=fallback_text)

    def deploy_rich_menu(self, image_path: str) -> dict[str, Any]:
        """Create 3x2 visual Rich Menu, upload PNG image, and set as default for all friends."""
        from services.rich_menu_builder import build_rich_menu_definition, generate_rich_menu_image

        if not self.access_token:
            return {"ok": False, "detail": "尚未設定 LINE_CHANNEL_ACCESS_TOKEN"}

        img_file = generate_rich_menu_image(image_path)
        definition = build_rich_menu_definition()

        try:
            create_resp = requests.post(
                LINE_RICHMENU_URL,
                headers=self._headers(),
                json=definition,
                timeout=10,
            )
            if create_resp.status_code != 200:
                return {"ok": False, "detail": f"建立選單失敗 HTTP {create_resp.status_code}: {create_resp.text[:160]}"}
            rich_menu_id = create_resp.json()["richMenuId"]

            upload_resp = requests.post(
                LINE_RICHMENU_UPLOAD_URL.format(rich_menu_id=rich_menu_id),
                headers={
                    "Authorization": f"Bearer {self.access_token}",
                    "Content-Type": "image/png",
                },
                data=img_file.read_bytes(),
                timeout=20,
            )
            if upload_resp.status_code != 200:
                return {"ok": False, "detail": f"上傳圖片失敗 HTTP {upload_resp.status_code}: {upload_resp.text[:160]}"}

            default_resp = requests.post(
                LINE_RICHMENU_DEFAULT_URL.format(rich_menu_id=rich_menu_id),
                headers={"Authorization": f"Bearer {self.access_token}"},
                timeout=10,
            )
            if default_resp.status_code != 200:
                return {"ok": False, "detail": f"設為預設失敗 HTTP {default_resp.status_code}: {default_resp.text[:160]}"}

            self.db.add_log("rich_menu", f"套用六宮格圖文選單 ({rich_menu_id})", "sent", target_id="ALL_FRIENDS")
            return {
                "ok": True,
                "rich_menu_id": rich_menu_id,
                "image_path": str(img_file),
                "detail": "六宮格圖文選單已成功套用至所有好友！",
            }
        except Exception as exc:
            return {"ok": False, "detail": str(exc)}

    def reply_messages(
        self,
        reply_token: str,
        messages: list[dict[str, Any]],
        fallback_text: str = "",
    ) -> tuple[bool, str]:
        summary = fallback_text or str(messages[0].get("altText") or messages[0].get("text", ""))
        if not self.access_token or not reply_token:
            detail = "缺少 Access Token 或 replyToken"
            self.db.add_log("webhook_reply", summary, "skipped", detail=detail)
            return False, detail

        try:
            resp = requests.post(
                LINE_REPLY_URL,
                headers=self._headers(),
                json={"replyToken": reply_token, "messages": messages},
                timeout=8,
            )
            if resp.status_code == 200:
                self.db.add_log("webhook_reply", summary, "sent", detail="HTTP 200")
                return True, "回覆成功"

            if fallback_text and messages[0].get("type") == "flex":
                retry = requests.post(
                    LINE_REPLY_URL,
                    headers=self._headers(),
                    json={
                        "replyToken": reply_token,
                        "messages": [{"type": "text", "text": fallback_text[:4900]}],
                    },
                    timeout=8,
                )
                if retry.status_code == 200:
                    self.db.add_log("webhook_reply", fallback_text, "sent", detail="Fallback text OK")
                    return True, "回覆成功（純文字備援）"

            detail = f"HTTP {resp.status_code}: {resp.text[:180]}"
            self.db.add_log("webhook_reply", summary, "failed", detail=detail)
            return False, detail
        except Exception as exc:
            detail = str(exc)
            self.db.add_log("webhook_reply", summary, "failed", detail=detail)
            return False, detail

    def reply_text(self, reply_token: str, text: str) -> tuple[bool, str]:
        return self.reply_messages(
            reply_token,
            [{"type": "text", "text": text[:4900]}],
            fallback_text=text,
        )

    def sync_webhook_endpoint(self, webhook_url: str, max_retries: int = 8) -> dict[str, Any]:
        """Wait for Cloudflare DNS propagation, update LINE Webhook URL, and verify connectivity."""
        import time

        url = (webhook_url or "").strip()
        if not self.access_token or not url.startswith("https://"):
            return {"ok": False, "active": False, "detail": "缺少 Access Token 或非 HTTPS 網址"}

        last_detail = "未知錯誤"
        for attempt in range(max_retries):
            try:
                put_resp = requests.put(
                    LINE_WEBHOOK_ENDPOINT_URL,
                    headers=self._headers(),
                    json={"endpoint": url},
                    timeout=8,
                )
                if put_resp.status_code == 200:
                    info_resp = requests.get(
                        LINE_WEBHOOK_ENDPOINT_URL,
                        headers=self._headers(),
                        timeout=8,
                    )
                    info = info_resp.json() if info_resp.status_code == 200 else {}
                    active = bool(info.get("active", False))

                    # Also run official LINE webhook connectivity test
                    test_ok = False
                    try:
                        t_resp = requests.post(
                            LINE_WEBHOOK_TEST_URL,
                            headers=self._headers(),
                            json={"endpoint": url},
                            timeout=8,
                        )
                        if t_resp.status_code == 200:
                            test_ok = bool(t_resp.json().get("success", False))
                    except Exception:
                        pass

                    if active and test_ok:
                        detail = "Webhook 已自動更新、測試通過並啟用！"
                    elif active:
                        detail = "Webhook 已自動更新並啟用（DNS 生效中）"
                    else:
                        detail = "網址已自動更新，請至 LINE Developers Console 開啟「Use webhook」開關（只需開一次）"
                    self.db.add_log("webhook_sync", url, "sent", detail=detail)
                    return {
                        "ok": True,
                        "active": active,
                        "test_ok": test_ok,
                        "endpoint": info.get("endpoint", url),
                        "detail": detail,
                    }

                last_detail = f"HTTP {put_resp.status_code}: {put_resp.text[:150]}"
                # Retry on 400 because newly-created trycloudflare.com DNS takes ~8-12s to propagate
                if put_resp.status_code == 400 and attempt < max_retries - 1:
                    time.sleep(2.5)
                    continue
                break
            except Exception as exc:
                last_detail = str(exc)
                if attempt < max_retries - 1:
                    time.sleep(2.5)
                    continue
                break

        self.db.add_log("webhook_sync", url, "failed", detail=last_detail)
        return {"ok": False, "active": False, "detail": last_detail}
