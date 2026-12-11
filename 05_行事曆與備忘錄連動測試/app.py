"""Standalone test web app for syncing 5 sample items to Google Calendar, Apple iPhone Calendar (.ics/webcal), and iPhone Notes (Shortcuts)."""

from __future__ import annotations

import json
import os
import secrets
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, redirect, render_template, request, session
from werkzeug.middleware.proxy_fix import ProxyFix

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

load_dotenv(dotenv_path=BASE_DIR / ".env", override=False)

from calendar_sync import (  # noqa: E402
    GoogleCalendarClient,
    build_default_sample_events,
    build_google_template_url,
    build_ics_calendar,
    build_ios_notes_payload,
    now_taipei,
)

DATA_DIR = BASE_DIR / "data"
EVENTS_FILE = DATA_DIR / "sample_events.json"
TOKEN_STORE_FILE = DATA_DIR / "google_tokens.json"
TUNNEL_URL_FILE = DATA_DIR / "tunnel_url.txt"

app = Flask(__name__, template_folder=str(BASE_DIR / "templates"))
app.secret_key = os.getenv("FLASK_SECRET_KEY", "calendar-sync-standalone-test-key")
# Respect X-Forwarded-Proto / X-Forwarded-Host from ngrok & cloudflared so OAuth redirect_uri uses https://!
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)  # type: ignore[method-assign]


def get_google_client() -> GoogleCalendarClient:
    return GoogleCalendarClient(
        client_id=os.getenv("GOOGLE_CLIENT_ID", ""),
        client_secret=os.getenv("GOOGLE_CLIENT_SECRET", ""),
        token_store_path=TOKEN_STORE_FILE,
    )


def _load_events() -> list[dict[str, Any]]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if EVENTS_FILE.is_file():
        try:
            data = json.loads(EVENTS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                return data
        except Exception:
            pass
    default_list = build_default_sample_events()
    _save_events(default_list)
    return default_list


def _save_events(events: list[dict[str, Any]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    EVENTS_FILE.write_text(json.dumps(events, ensure_ascii=False, indent=2), encoding="utf-8")


def _detect_device(ua: str) -> dict[str, Any]:
    low = (ua or "").lower()
    is_ios = any(k in low for k in ("iphone", "ipad", "ipod"))
    is_android = "android" in low
    is_line = "line/" in low
    label = "📱 iPhone / iPad (iOS)" if is_ios else ("📱 Android 手機" if is_android else "💻 電腦瀏覽器")
    return {
        "is_ios": is_ios,
        "is_android": is_android,
        "is_mobile": is_ios or is_android,
        "is_line_inapp": is_line,
        "label": label,
    }


def _resolve_public_base_url() -> str:
    ngrok_domain = os.getenv("NGROK_DOMAIN", "").strip().removeprefix("https://").removeprefix("http://").strip("/")
    if ngrok_domain:
        return f"https://{ngrok_domain}"
    if TUNNEL_URL_FILE.is_file():
        saved = TUNNEL_URL_FILE.read_text(encoding="utf-8-sig").lstrip("\ufeff").strip().rstrip("/")
        if saved.startswith("https://"):
            return saved
    return request.url_root.rstrip("/")


def _oauth_redirect_uri() -> str:
    base = _resolve_public_base_url()
    # If testing purely locally on loopback, keep exact browser origin so localhost matches Google Console
    host_root = request.url_root.rstrip("/")
    if host_root.startswith(("http://127.0.0.1", "http://localhost")) and not os.getenv("NGROK_DOMAIN", "").strip():
        return f"{host_root}/auth/google/callback"
    return f"{base}/auth/google/callback"


@app.route("/")
def index() -> str:
    events = _load_events()
    gclient = get_google_client()
    user_key = session.get("google_user_key", "")
    g_rec = gclient.get_user_record(user_key) if user_key else None
    dev = _detect_device(request.headers.get("User-Agent", ""))
    public_base = _resolve_public_base_url()
    webcal_url = public_base.replace("https://", "webcal://").replace("http://", "webcal://") + "/api/calendar.ics"
    shortcut_json_url = f"{public_base}/api/ios-notes.json"

    return render_template(
        "test_sync.html",
        events=events,
        device=dev,
        public_base=public_base,
        webcal_url=webcal_url,
        shortcut_json_url=shortcut_json_url,
        oauth_redirect_uri=_oauth_redirect_uri(),
        google_configured=gclient.is_configured,
        google_email=(g_rec or {}).get("email", "") if g_rec else "",
        google_connected=bool(g_rec),
        auth_notice=request.args.get("notice", ""),
    )


@app.route("/health")
def health() -> Any:
    gclient = get_google_client()
    return jsonify(
        {
            "status": "ok",
            "mode": "standalone_calendar_sync_test",
            "time_taipei": now_taipei().strftime("%Y-%m-%d %H:%M:%S"),
            "public_base": _resolve_public_base_url(),
            "oauth_redirect_uri": _oauth_redirect_uri(),
            "google_configured": gclient.is_configured,
        }
    )


@app.route("/api/events", methods=["GET", "POST"])
def api_events() -> Any:
    if request.method == "GET":
        events = _load_events()
        enriched = [{**ev, "google_template_url": build_google_template_url(ev)} for ev in events]
        return jsonify({"ok": True, "events": enriched})

    body = request.get_json(silent=True) or {}
    if body.get("action") == "reset":
        events = build_default_sample_events()
        _save_events(events)
        return jsonify({"ok": True, "events": events})

    title = str(body.get("title", "")).strip()
    start_at = str(body.get("start_at", "")).strip().replace("T", " ")[:16]
    if not title or len(start_at) != 16:
        return jsonify({"ok": False, "error": "請填入行程名稱與正確日期時間"}), 400

    events = _load_events()
    next_id = max((int(e.get("id", 0)) for e in events), default=0) + 1
    new_ev = {
        "id": next_id,
        "title": title,
        "start_at": start_at,
        "duration_minutes": int(body.get("duration_minutes") or 30),
        "location": str(body.get("location", "")).strip(),
        "description": str(body.get("description", "")).strip() or "使用者自訂測試行程",
        "repeat_rule": str(body.get("repeat_rule", "")).strip(),
    }
    events.append(new_ev)
    _save_events(events)
    return jsonify({"ok": True, "event": new_ev, "events": events}), 201


@app.route("/api/events/<int:event_id>", methods=["DELETE"])
def api_delete_event(event_id: int) -> Any:
    events = _load_events()
    filtered = [e for e in events if int(e.get("id", 0)) != event_id]
    if len(filtered) == len(events):
        return jsonify({"ok": False, "error": "找不到該行程"}), 404
    _save_events(filtered)
    return jsonify({"ok": True, "events": filtered})


@app.route("/api/calendar.ics", methods=["GET"])
def api_calendar_ics() -> Response:
    """One-tap Apple iPhone Calendar import & webcal live subscription."""
    events = _load_events()
    ids_param = request.args.get("ids", "").strip()
    if ids_param:
        wanted = {x.strip() for x in ids_param.split(",") if x.strip()}
        events = [e for e in events if str(e.get("id")) in wanted]
    ics_text = build_ics_calendar(events)
    return Response(
        ics_text,
        mimetype="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": 'inline; filename="smart_home_5_events.ics"',
            "Cache-Control": "no-cache, no-store, must-revalidate",
        },
    )


@app.route("/api/ios-notes.json", methods=["GET"])
def api_ios_notes_json() -> Any:
    """Endpoint read by Apple iPhone Shortcuts app to write into Apple Notes / Reminders."""
    events = _load_events()
    ids_param = request.args.get("ids", "").strip()
    if ids_param:
        wanted = {x.strip() for x in ids_param.split(",") if x.strip()}
        events = [e for e in events if str(e.get("id")) in wanted]
    return jsonify(build_ios_notes_payload(events))


@app.route("/auth/google")
def auth_google() -> Any:
    gclient = get_google_client()
    if not gclient.is_configured:
        return redirect("/?notice=" + "尚未在 .env 填入 GOOGLE_CLIENT_ID 與 GOOGLE_CLIENT_SECRET（請先看設定教學 .md）")
    state = secrets.token_urlsafe(24)
    session["google_oauth_state"] = state
    session["google_redirect_uri"] = _oauth_redirect_uri()
    return redirect(gclient.build_auth_url(redirect_uri=session["google_redirect_uri"], state=state))


@app.route("/auth/google/callback")
def auth_google_callback() -> Any:
    err = request.args.get("error")
    if err:
        return redirect("/?notice=" + f"Google 授權已取消或失敗：{err}")
    state = request.args.get("state", "")
    expected_state = session.get("google_oauth_state", "")
    if not state or state != expected_state:
        return redirect("/?notice=" + "OAuth 安全驗證 (state) 過期或無效，請再按一次授權按鈕")

    code = request.args.get("code", "")
    if not code:
        return redirect("/?notice=" + "Google 未回傳授權碼")

    gclient = get_google_client()
    redirect_uri = session.get("google_redirect_uri") or _oauth_redirect_uri()
    rec, detail = gclient.exchange_code(code=code, redirect_uri=redirect_uri)
    if not rec:
        return redirect("/?notice=" + detail)

    session["google_user_key"] = rec.get("email") or ""
    # Auto-sync right after authorization if user chose auto_sync
    return redirect("/?notice=" + f"✅ 已成功授權 Google 日曆（{rec.get('email') or '已登入'}）！現在可以一鍵寫入 5 筆測試行程了！")


@app.route("/auth/google/logout", methods=["POST"])
def auth_google_logout() -> Any:
    session.pop("google_user_key", None)
    return jsonify({"ok": True})


@app.route("/api/sync/google", methods=["POST"])
def api_sync_google() -> Any:
    gclient = get_google_client()
    if not gclient.is_configured:
        return jsonify(
            {
                "ok": False,
                "need_config": True,
                "error": "尚未在 05_行事曆與備忘錄連動測試/.env 設定 GOOGLE_CLIENT_ID 與 GOOGLE_CLIENT_SECRET",
            }
        ), 400

    user_key = session.get("google_user_key", "")
    if not user_key:
        return jsonify({"ok": False, "need_auth": True, "error": "請先點選「使用 Google 帳號授權登入」"}), 401

    body = request.get_json(silent=True) or {}
    events = _load_events()
    wanted_ids = body.get("ids")
    if isinstance(wanted_ids, list) and wanted_ids:
        wanted_set = {str(x) for x in wanted_ids}
        events = [e for e in events if str(e.get("id")) in wanted_set]

    res = gclient.insert_events(user_key=user_key, events=events)
    return jsonify(res), (200 if res.get("ok") else 400)


if __name__ == "__main__":
    from waitress import serve

    port = int(os.getenv("TEST_PORT", "8090"))
    print(f"[Standalone Calendar Sync Test] http://127.0.0.1:{port}", flush=True)
    serve(app, host="127.0.0.1", port=port, threads=6)
