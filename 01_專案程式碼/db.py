"""SQLite persistence layer for settings, per-user events, per-user smart home, subscribers, and logs."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from config import Config, now_taipei

DEFAULT_DEVICES: list[tuple[str, str]] = [
    ("living_light", "客廳電燈"),
    ("air_conditioner", "冷氣"),
    ("air_purifier", "空氣清淨機"),
    ("dehumidifier", "除濕機"),
]


class Database:
    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else Config.SQLITE_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def init_db(self) -> None:
        now_str = now_taipei().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    remind_at TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'web',
                    user_id TEXT NOT NULL DEFAULT '',
                    repeat_rule TEXT NOT NULL DEFAULT '',
                    is_notified INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS devices (
                    device_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    is_on INTEGER NOT NULL DEFAULT 0,
                    mode TEXT NOT NULL DEFAULT 'manual',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS user_devices (
                    user_id TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    is_on INTEGER NOT NULL DEFAULT 0,
                    mode TEXT NOT NULL DEFAULT 'manual',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, device_id)
                );

                CREATE TABLE IF NOT EXISTS push_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel TEXT NOT NULL,
                    target_id TEXT NOT NULL DEFAULT '',
                    message TEXT NOT NULL,
                    status TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS subscribers (
                    user_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL DEFAULT '',
                    city TEXT NOT NULL DEFAULT '高雄市',
                    station TEXT NOT NULL DEFAULT '',
                    morning_time TEXT NOT NULL DEFAULT '06:00',
                    last_morning_sent_date TEXT NOT NULL DEFAULT '',
                    alert_enabled INTEGER NOT NULL DEFAULT 1,
                    last_alert_sent_date TEXT NOT NULL DEFAULT '',
                    temp_threshold REAL DEFAULT NULL,
                    pm25_threshold REAL DEFAULT NULL,
                    pop_threshold REAL DEFAULT NULL,
                    home_auto_light INTEGER NOT NULL DEFAULT 1,
                    away_temp_threshold REAL NOT NULL DEFAULT 0,
                    active INTEGER NOT NULL DEFAULT 1,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL
                );
                """
            )

            # Safe schema migrations for existing databases
            ev_cols = {r["name"] for r in conn.execute("PRAGMA table_info(events)").fetchall()}
            if "user_id" not in ev_cols:
                conn.execute("ALTER TABLE events ADD COLUMN user_id TEXT NOT NULL DEFAULT ''")
            if "repeat_rule" not in ev_cols:
                conn.execute("ALTER TABLE events ADD COLUMN repeat_rule TEXT NOT NULL DEFAULT ''")

            sub_cols = {r["name"] for r in conn.execute("PRAGMA table_info(subscribers)").fetchall()}
            if "city" not in sub_cols:
                conn.execute(
                    f"ALTER TABLE subscribers ADD COLUMN city TEXT NOT NULL DEFAULT '{Config.DEFAULT_CITY}'"
                )
            if "station" not in sub_cols:
                conn.execute("ALTER TABLE subscribers ADD COLUMN station TEXT NOT NULL DEFAULT ''")
            if "morning_time" not in sub_cols:
                conn.execute(
                    f"ALTER TABLE subscribers ADD COLUMN morning_time TEXT NOT NULL DEFAULT '{Config.DEFAULT_MORNING_TIME}'"
                )
            if "last_morning_sent_date" not in sub_cols:
                conn.execute(
                    "ALTER TABLE subscribers ADD COLUMN last_morning_sent_date TEXT NOT NULL DEFAULT ''"
                )
            if "alert_enabled" not in sub_cols:
                conn.execute("ALTER TABLE subscribers ADD COLUMN alert_enabled INTEGER NOT NULL DEFAULT 1")
            if "last_alert_sent_date" not in sub_cols:
                conn.execute(
                    "ALTER TABLE subscribers ADD COLUMN last_alert_sent_date TEXT NOT NULL DEFAULT ''"
                )
            if "temp_threshold" not in sub_cols:
                conn.execute("ALTER TABLE subscribers ADD COLUMN temp_threshold REAL DEFAULT NULL")
            if "pm25_threshold" not in sub_cols:
                conn.execute("ALTER TABLE subscribers ADD COLUMN pm25_threshold REAL DEFAULT NULL")
            if "pop_threshold" not in sub_cols:
                conn.execute("ALTER TABLE subscribers ADD COLUMN pop_threshold REAL DEFAULT NULL")
            if "home_auto_light" not in sub_cols:
                conn.execute("ALTER TABLE subscribers ADD COLUMN home_auto_light INTEGER NOT NULL DEFAULT 1")
            if "away_temp_threshold" not in sub_cols:
                conn.execute("ALTER TABLE subscribers ADD COLUMN away_temp_threshold REAL NOT NULL DEFAULT 0")

            if Config.LINE_USER_ID:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO subscribers
                        (user_id, display_name, city, station, morning_time, last_morning_sent_date,
                         alert_enabled, last_alert_sent_date, active, first_seen_at, last_seen_at)
                    VALUES (?, '主帳號(預設)', ?, ?, ?, '', 1, '', 1, ?, ?)
                    """,
                    (
                        Config.LINE_USER_ID,
                        Config.DEFAULT_CITY,
                        Config.DEFAULT_STATION,
                        Config.DEFAULT_MORNING_TIME,
                        now_str,
                        now_str,
                    ),
                )

            default_settings = {
                "city": Config.DEFAULT_CITY,
                "station": Config.DEFAULT_STATION,
                "morning_time": Config.DEFAULT_MORNING_TIME,
                "line_user_id": Config.LINE_USER_ID,
                "push_mode": "single",
                "temp_threshold": "28",
                "pm25_threshold": "35",
                "pop_threshold": "60",
                "alert_pm25_threshold": "54",
                "alert_pop_threshold": "70",
                "last_morning_sent_date": "",
            }
            for key, value in default_settings.items():
                conn.execute(
                    """
                    INSERT OR IGNORE INTO settings (key, value, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    (key, value, now_str),
                )

            for device_id, name in DEFAULT_DEVICES:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO devices (device_id, name, is_on, mode, updated_at)
                    VALUES (?, ?, 0, 'manual', ?)
                    """,
                    (device_id, name, now_str),
                )

    # ---------- Settings ----------
    def get_settings(self) -> dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        data = {row["key"]: row["value"] for row in rows}
        if not data.get("line_user_id") and Config.LINE_USER_ID:
            data["line_user_id"] = Config.LINE_USER_ID
        return data

    def set_setting(self, key: str, value: str) -> None:
        now_str = now_taipei().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (key, str(value), now_str),
            )

    def update_settings(self, updates: dict[str, str]) -> dict[str, str]:
        for key, value in updates.items():
            self.set_setting(key, value)
        return self.get_settings()

    # ---------- Calendar Events (with recurring & snooze) ----------
    def add_event(
        self,
        title: str,
        remind_at: str,
        source: str = "web",
        user_id: str = "",
        repeat_rule: str = "",
    ) -> dict[str, Any]:
        now_str = now_taipei().strftime("%Y-%m-%d %H:%M:%S")
        rule = repeat_rule if repeat_rule in ("", "daily", "weekly") else ""
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO events (title, remind_at, source, user_id, repeat_rule, is_notified, created_at)
                VALUES (?, ?, ?, ?, ?, 0, ?)
                """,
                (title.strip(), remind_at.strip(), source, (user_id or "").strip(), rule, now_str),
            )
            event_id = cursor.lastrowid
            row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        return dict(row)

    def get_event(self, event_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        return dict(row) if row else None

    def list_events(
        self, include_notified: bool = True, user_id: str | None = None, include_shared: bool = False
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_notified:
            clauses.append("is_notified = 0")
        if user_id:
            if include_shared:
                clauses.append("(user_id = ? OR user_id = '')")
            else:
                clauses.append("user_id = ?")
            params.append(user_id.strip())
        where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        query = f"SELECT * FROM events{where_sql} ORDER BY is_notified ASC, remind_at ASC, id DESC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def list_today_events(self, date_prefix: str, user_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if user_id:
                rows = conn.execute(
                    """
                    SELECT * FROM events
                    WHERE remind_at LIKE ? AND user_id = ?
                    ORDER BY remind_at ASC
                    """,
                    (f"{date_prefix}%", user_id.strip()),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM events
                    WHERE remind_at LIKE ?
                    ORDER BY remind_at ASC
                    """,
                    (f"{date_prefix}%",),
                ).fetchall()
        return [dict(row) for row in rows]

    def delete_event(self, event_id: int, user_id: str | None = None) -> bool:
        with self._connect() as conn:
            if user_id:
                cursor = conn.execute(
                    "DELETE FROM events WHERE id = ? AND user_id = ?",
                    (event_id, user_id.strip()),
                )
            else:
                cursor = conn.execute("DELETE FROM events WHERE id = ?", (event_id,))
        return cursor.rowcount > 0

    def get_latest_pending_event(self, user_id: str | None = None) -> dict[str, Any] | None:
        with self._connect() as conn:
            if user_id:
                row = conn.execute(
                    """
                    SELECT * FROM events
                    WHERE is_notified = 0 AND user_id = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (user_id.strip(),),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM events WHERE is_notified = 0 ORDER BY id DESC LIMIT 1"
                ).fetchone()
        return dict(row) if row else None

    def update_event_remind_at(self, event_id: int, new_remind_at: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE events SET remind_at = ?, is_notified = 0 WHERE id = ?",
                (new_remind_at.strip(), event_id),
            )
            if cursor.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        return dict(row) if row else None

    def snooze_event(self, event_id: int, minutes: int = 10) -> dict[str, Any] | None:
        ev = self.get_event(event_id)
        if not ev:
            return None
        now_dt = now_taipei()
        try:
            cur_dt = datetime.strptime(ev["remind_at"], "%Y-%m-%d %H:%M").replace(tzinfo=now_dt.tzinfo)
        except ValueError:
            cur_dt = now_dt
        base_dt = max(cur_dt, now_dt)
        new_str = (base_dt + timedelta(minutes=max(1, minutes))).strftime("%Y-%m-%d %H:%M")
        return self.update_event_remind_at(event_id, new_str)

    def claim_due_events(self, now_minute_str: str) -> list[dict[str, Any]]:
        """Atomically claim due events and auto-schedule next occurrence for daily/weekly rules."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM events
                WHERE is_notified = 0 AND remind_at <= ?
                ORDER BY remind_at ASC
                """,
                (now_minute_str,),
            ).fetchall()
            due = [dict(row) for row in rows]
            if due:
                ids = [item["id"] for item in due]
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f"UPDATE events SET is_notified = 1 WHERE id IN ({placeholders})",
                    ids,
                )
                now_str = now_taipei().strftime("%Y-%m-%d %H:%M:%S")
                for item in due:
                    rule = item.get("repeat_rule") or ""
                    if rule in ("daily", "weekly"):
                        try:
                            orig_dt = datetime.strptime(item["remind_at"], "%Y-%m-%d %H:%M")
                            delta = timedelta(days=1 if rule == "daily" else 7)
                            next_dt = orig_dt + delta
                            # Advance until strictly after now_minute_str
                            now_naive = datetime.strptime(now_minute_str, "%Y-%m-%d %H:%M")
                            while next_dt <= now_naive:
                                next_dt += delta
                            conn.execute(
                                """
                                INSERT INTO events (title, remind_at, source, user_id, repeat_rule, is_notified, created_at)
                                VALUES (?, ?, ?, ?, ?, 0, ?)
                                """,
                                (
                                    item["title"],
                                    next_dt.strftime("%Y-%m-%d %H:%M"),
                                    item["source"],
                                    item.get("user_id", ""),
                                    rule,
                                    now_str,
                                ),
                            )
                        except ValueError:
                            pass
        return due

    # ---------- Smart Home Devices (Global Demo Room + Per-User Private Room) ----------
    def _ensure_user_devices(self, conn: sqlite3.Connection, user_id: str) -> None:
        now_str = now_taipei().strftime("%Y-%m-%d %H:%M:%S")
        for device_id, name in DEFAULT_DEVICES:
            conn.execute(
                """
                INSERT OR IGNORE INTO user_devices (user_id, device_id, name, is_on, mode, updated_at)
                VALUES (?, ?, ?, 0, 'manual', ?)
                """,
                (user_id, device_id, name, now_str),
            )

    def list_devices(self, user_id: str | None = None) -> list[dict[str, Any]]:
        uid = (user_id or "").strip()
        with self._connect() as conn:
            if uid:
                self._ensure_user_devices(conn, uid)
                rows = conn.execute(
                    "SELECT * FROM user_devices WHERE user_id = ? ORDER BY rowid ASC", (uid,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM devices ORDER BY rowid ASC").fetchall()
        return [
            {
                "device_id": row["device_id"],
                "name": row["name"],
                "is_on": bool(row["is_on"]),
                "mode": row["mode"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def set_device_state(
        self,
        device_id: str,
        is_on: bool,
        mode: str = "manual",
        user_id: str | None = None,
        mirror_to_demo: bool = False,
    ) -> dict[str, Any] | None:
        now_str = now_taipei().strftime("%Y-%m-%d %H:%M:%S")
        uid = (user_id or "").strip()
        with self._connect() as conn:
            if uid:
                self._ensure_user_devices(conn, uid)
                cursor = conn.execute(
                    """
                    UPDATE user_devices
                    SET is_on = ?, mode = ?, updated_at = ?
                    WHERE user_id = ? AND device_id = ?
                    """,
                    (1 if is_on else 0, mode, now_str, uid, device_id),
                )
                if cursor.rowcount == 0:
                    return None
                if mirror_to_demo:
                    conn.execute(
                        "UPDATE devices SET is_on = ?, mode = ?, updated_at = ? WHERE device_id = ?",
                        (1 if is_on else 0, mode, now_str, device_id),
                    )
                row = conn.execute(
                    "SELECT * FROM user_devices WHERE user_id = ? AND device_id = ?",
                    (uid, device_id),
                ).fetchone()
            else:
                cursor = conn.execute(
                    "UPDATE devices SET is_on = ?, mode = ?, updated_at = ? WHERE device_id = ?",
                    (1 if is_on else 0, mode, now_str, device_id),
                )
                if cursor.rowcount == 0:
                    return None
                row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
        return {
            "device_id": row["device_id"],
            "name": row["name"],
            "is_on": bool(row["is_on"]),
            "mode": row["mode"],
            "updated_at": row["updated_at"],
        }

    # ---------- Logs ----------
    def add_log(
        self,
        channel: str,
        message: str,
        status: str,
        target_id: str = "",
        detail: str = "",
    ) -> None:
        now_str = now_taipei().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO push_logs (channel, target_id, message, status, detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (channel, target_id, message[:500], status, detail[:300], now_str),
            )

    def list_logs(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM push_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    # ---------- LINE Subscribers ----------
    def upsert_subscriber(self, user_id: str, display_name: str = "", active: bool = True) -> None:
        uid = (user_id or "").strip()
        if not uid:
            return
        now_str = now_taipei().strftime("%Y-%m-%d %H:%M:%S")
        settings = self.get_settings()
        def_city = settings.get("city", Config.DEFAULT_CITY)
        def_station = settings.get("station", "")
        def_time = settings.get("morning_time", Config.DEFAULT_MORNING_TIME)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO subscribers
                    (user_id, display_name, city, station, morning_time, last_morning_sent_date,
                     alert_enabled, last_alert_sent_date, active, first_seen_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?, '', 1, '', ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    display_name = CASE WHEN excluded.display_name != '' THEN excluded.display_name ELSE subscribers.display_name END,
                    active = excluded.active,
                    last_seen_at = excluded.last_seen_at
                """,
                (
                    uid,
                    display_name.strip(),
                    def_city,
                    def_station,
                    def_time,
                    1 if active else 0,
                    now_str,
                    now_str,
                ),
            )

    def get_subscriber(self, user_id: str) -> dict[str, Any] | None:
        uid = (user_id or "").strip()
        if not uid:
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM subscribers WHERE user_id = ?", (uid,)).fetchone()
        return dict(row) if row else None

    def delete_subscriber(self, user_id: str) -> bool:
        uid = (user_id or "").strip()
        if not uid:
            return False
        with self._connect() as conn:
            conn.execute("DELETE FROM user_devices WHERE user_id = ?", (uid,))
            conn.execute("DELETE FROM events WHERE user_id = ?", (uid,))
            cur = conn.execute("DELETE FROM subscribers WHERE user_id = ?", (uid,))
        return cur.rowcount > 0

    def get_effective_home_prefs(self, user_id: str | None = None) -> dict[str, Any]:
        """Resolve per-user home automation thresholds, falling back to global settings if unset."""
        settings = self.get_settings()
        def_temp = float(settings.get("temp_threshold", "28") or 28)
        def_pm25 = float(settings.get("pm25_threshold", "35") or 35)
        def_pop = float(settings.get("pop_threshold", "60") or 60)
        sub = self.get_subscriber(user_id) if user_id else None
        if not sub:
            return {
                "temp_threshold": def_temp,
                "pm25_threshold": def_pm25,
                "pop_threshold": def_pop,
                "home_auto_light": True,
                "away_temp_threshold": 0.0,
            }
        return {
            "temp_threshold": float(sub["temp_threshold"]) if sub.get("temp_threshold") is not None else def_temp,
            "pm25_threshold": float(sub["pm25_threshold"]) if sub.get("pm25_threshold") is not None else def_pm25,
            "pop_threshold": float(sub["pop_threshold"]) if sub.get("pop_threshold") is not None else def_pop,
            "home_auto_light": bool(sub.get("home_auto_light", 1)),
            "away_temp_threshold": float(sub.get("away_temp_threshold") or 0.0),
        }

    def update_subscriber_prefs(
        self,
        user_id: str,
        morning_time: str | None = None,
        city: str | None = None,
        station: str | None = None,
        last_morning_sent_date: str | None = None,
        alert_enabled: bool | None = None,
        last_alert_sent_date: str | None = None,
        display_name: str | None = None,
        active: bool | None = None,
        temp_threshold: float | None = None,
        pm25_threshold: float | None = None,
        pop_threshold: float | None = None,
        home_auto_light: bool | None = None,
        away_temp_threshold: float | None = None,
    ) -> dict[str, Any] | None:
        uid = (user_id or "").strip()
        if not uid:
            return None
        if not self.get_subscriber(uid):
            self.upsert_subscriber(uid)

        updates: list[str] = []
        params: list[Any] = []
        if morning_time is not None:
            updates.append("morning_time = ?")
            params.append(morning_time.strip())
        if city is not None:
            updates.append("city = ?")
            params.append(city.strip())
        if station is not None:
            updates.append("station = ?")
            params.append(station.strip())
        if last_morning_sent_date is not None:
            updates.append("last_morning_sent_date = ?")
            params.append(last_morning_sent_date.strip())
        if alert_enabled is not None:
            updates.append("alert_enabled = ?")
            params.append(1 if alert_enabled else 0)
        if last_alert_sent_date is not None:
            updates.append("last_alert_sent_date = ?")
            params.append(last_alert_sent_date.strip())
        if display_name is not None:
            updates.append("display_name = ?")
            params.append(display_name.strip())
        if active is not None:
            updates.append("active = ?")
            params.append(1 if active else 0)
        if temp_threshold is not None:
            updates.append("temp_threshold = ?")
            params.append(float(temp_threshold))
        if pm25_threshold is not None:
            updates.append("pm25_threshold = ?")
            params.append(float(pm25_threshold))
        if pop_threshold is not None:
            updates.append("pop_threshold = ?")
            params.append(float(pop_threshold))
        if home_auto_light is not None:
            updates.append("home_auto_light = ?")
            params.append(1 if home_auto_light else 0)
        if away_temp_threshold is not None:
            updates.append("away_temp_threshold = ?")
            params.append(max(0.0, float(away_temp_threshold)))

        if not updates:
            return self.get_subscriber(uid)

        params.append(uid)
        with self._connect() as conn:
            conn.execute(f"UPDATE subscribers SET {', '.join(updates)} WHERE user_id = ?", params)
        return self.get_subscriber(uid)

    def list_subscribers(self, active_only: bool = True) -> list[dict[str, Any]]:
        sql = "SELECT * FROM subscribers"
        if active_only:
            sql += " WHERE active = 1"
        sql += " ORDER BY last_seen_at DESC"
        with self._connect() as conn:
            rows = conn.execute(sql).fetchall()
        return [dict(row) for row in rows]
