"""NKUST IAI Hub LLM client (Furen-std primary, Furen-omni fallback) with exact Python time math."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import requests

from config import BASE_DIR, Config, normalize_city_name, now_taipei
from services.weather_service import build_rule_based_advice
from services.web_search_service import WebSearchService, needs_web_search

WEEKDAY_ZH = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
WEEKDAY_MAP = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}


def strip_thinking_and_extract_json(raw_text: str) -> dict[str, Any] | None:
    """Clean <think> tags or markdown code fences and parse the first JSON object."""
    if not raw_text:
        return None
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL | re.IGNORECASE)
    cleaned = cleaned.strip()

    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None

    candidate = cleaned[start : end + 1]
    try:
        parsed = json.loads(candidate)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def strip_thinking_text(raw_text: str) -> str:
    """Remove optional reasoning tags from model text output."""
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text or "", flags=re.DOTALL | re.IGNORECASE)
    return cleaned.strip()


def _has_weather_request(msg: str) -> bool:
    low = msg.lower()
    return any(k in low for k in ("天氣", "氣象", "預報", "下雨", "帶傘", "pm2.5", "pm25", "空氣"))


def _parse_zh_number(token: str | None) -> int | None:
    """Parse Arabic digits or spoken Traditional Chinese numbers (0~59) into an integer."""
    if not token:
        return None
    s = str(token).strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if s == "半":
        return 30
    digits = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if s in digits:
        return digits[s]
    if s == "十":
        return 10
    if "十" in s:
        parts = s.split("十", 1)
        tens = digits.get(parts[0], 1) if parts[0] else 1
        ones = digits.get(parts[1], 0) if parts[1] else 0
        return tens * 10 + ones
    return None


def _extract_advance_minutes(msg: str) -> int:
    """Extract advance-reminder offset in minutes (e.g. '10分鐘前', '上課前的20分鐘', '往前推20分鐘', '提早半小時')."""
    text = msg or ""
    # 1. Explicit minutes before / advance / push-earlier ("10分鐘前", "前20分鐘", "前的20分鐘", "提早20分鐘", "往前推20分鐘")
    m_min = re.search(
        r"(?:(\d{1,3}|[一二兩两三四五六七八九十]+)\s*分鐘前"
        r"|(?:提早|提前|往前(?:推|提早|提前|移|調)?|(?<!以)前的?)\s*(\d{1,3}|[一二兩两三四五六七八九十]+)\s*分鐘)",
        text,
    )
    if m_min:
        val = _parse_zh_number(m_min.group(1) or m_min.group(2))
        if val is not None and 0 < val <= 1440:
            return val
    # 2. Half hour before / advance
    if re.search(r"(?:半(?:個)?小時前|(?:提早|提前|往前(?:推|提早|提前|移|調)?|(?<!以)前的?)\s*半(?:個)?小時)", text):
        return 30
    # 3. Hours before / advance
    m_hr = re.search(
        r"(?:(\d{1,2}|[一二兩两三四五六七八九十]+)\s*(?:個)?小時前"
        r"|(?:提早|提前|往前(?:推|提早|提前|移|調)?|(?<!以)前的?)\s*(\d{1,2}|[一二兩两三四五六七八九十]+)\s*(?:個)?小時)",
        text,
    )
    if m_hr:
        val = _parse_zh_number(m_hr.group(1) or m_hr.group(2))
        if val is not None and 0 < val <= 24:
            return val * 60
    return 0


def _resolve_weekday_date(now_dt: datetime, scope: str, wd_char: str) -> datetime:
    """Resolve '(這/本/下)?(禮拜/星期/週)X' into the intended upcoming date (never past)."""
    target_wd = WEEKDAY_MAP[wd_char]
    cur_wd = now_dt.weekday()
    if scope.startswith("下"):
        # Next week's target weekday (Mon=0..Sun=6 relative to next Monday)
        days_ahead = (7 - cur_wd) + target_wd
    else:
        # "這禮拜X" / "禮拜X": upcoming occurrence (0..6 days ahead)
        days_ahead = (target_wd - cur_wd) % 7
    return now_dt + timedelta(days=days_ahead)


def _clean_event_title(raw_title: str) -> str:
    title = (raw_title or "").strip(" ：:，,。！？!?的")
    # Strip trailing instruction clauses like "，那你可以幫我設一個1點半往前推20分鐘的鬧鐘嗎" or "然後順便發一下天氣預報"
    title = re.sub(
        r"(?:[，,。！？!?]|那你|你可以|請幫我|幫我設|設一個|設個|設定一個|然後|順便|並且|並|且|往前(?:推|移|調)?\d*|提前\d*|提早\d*).*",
        "",
        title,
    )
    title = re.sub(r"(?:提醒我?|幫我設.*|設一個.*|的鬧鐘|鬧鐘|的提醒)$", "", title)
    title = title.strip(" ：:，,。！？!?要的嗎呢")
    return title or "提醒事項"


def _compute_reminder_time(
    now_dt: datetime,
    raw_msg: str,
    offset_minutes: int | None = None,
    event_time_str: str | None = None,
    advance_minutes: int = 0,
) -> tuple[datetime | None, datetime | None]:
    """Compute exact (event_dt, remind_dt) in Python so LLM never fails clock math."""
    event_dt: datetime | None = None
    adv = max(0, min(1440, int(advance_minutes or 0)))

    if offset_minutes is not None and offset_minutes > 0:
        event_dt = now_dt + timedelta(minutes=int(offset_minutes))
    elif event_time_str and re.match(r"^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}$", event_time_str.strip()):
        naive = datetime.strptime(event_time_str.strip(), "%Y-%m-%d %H:%M")
        event_dt = naive.replace(tzinfo=now_dt.tzinfo)

        # Taiwan midnight rule: at 00:xx (上午 12:xx), user saying "12:40" without "中午" means 00:40!
        if (
            now_dt.hour == 0
            and event_dt.date() == now_dt.date()
            and event_dt.hour == 12
            and "中午" not in raw_msg
            and "下午" not in raw_msg
        ):
            midnight_candidate = event_dt.replace(hour=0)
            if midnight_candidate >= now_dt - timedelta(minutes=1):
                event_dt = midnight_candidate

    if event_dt is None:
        return None, None

    remind_dt = event_dt - timedelta(minutes=adv)
    return event_dt, remind_dt


class AIService:
    def __init__(self) -> None:
        self.base_url = Config.AI_API_BASE_URL.rstrip("/")
        self.api_key = Config.AI_API_KEY
        self.primary_model = Config.AI_MODEL_NAME
        self.fallback_model = Config.AI_FALLBACK_MODEL
        self.timeout = Config.AI_TIMEOUT_SECONDS
        # Per-user short-term multi-turn context (TTL: 5 minutes) & free-chat history (TTL: 10 minutes)
        self._memory: dict[str, dict[str, Any]] = {}
        self._chat_history: dict[str, dict[str, Any]] = {}
        self.web_search = WebSearchService()

    def remember_context(self, user_id: str, **fields: Any) -> None:
        uid = (user_id or "default").strip() or "default"
        ctx = self._memory.get(uid, {})
        ctx.update({k: v for k, v in fields.items() if v is not None})
        ctx["ts"] = time.time()
        self._memory[uid] = ctx

    def get_recent_context(self, user_id: str, ttl_seconds: int = 300) -> dict[str, Any]:
        uid = (user_id or "default").strip() or "default"
        ctx = self._memory.get(uid)
        if not ctx or (time.time() - float(ctx.get("ts", 0))) > ttl_seconds:
            return {}
        return dict(ctx)

    @staticmethod
    def _find_ffmpeg() -> str | None:
        """Locate ffmpeg executable from PATH, portable drive tools folder, or common Windows WinGet paths."""
        found = shutil.which("ffmpeg")
        if found:
            return found
        portable_cand = BASE_DIR.parent / "03_虛擬機與部署工具" / "安裝檔放這裡" / "ffmpeg.exe"
        if portable_cand.is_file():
            return str(portable_cand)
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            winget_root = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
            if winget_root.exists():
                for cand in winget_root.glob("Gyan.FFmpeg*/*/bin/ffmpeg.exe"):
                    if cand.is_file():
                        return str(cand)
        return None

    @classmethod
    def _convert_audio_to_wav(cls, audio_bytes: bytes, src_ext: str = ".m4a") -> bytes | None:
        """Convert LINE M4A/AAC voice audio to 16kHz mono PCM WAV required by NKUST Whisper Asr."""
        if not audio_bytes:
            return None
        if audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE":
            return audio_bytes
        ffmpeg_bin = cls._find_ffmpeg()
        if not ffmpeg_bin:
            return None
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                in_path = Path(tmpdir) / f"input{src_ext}"
                out_path = Path(tmpdir) / "output.wav"
                in_path.write_bytes(audio_bytes)
                proc = subprocess.run(
                    [
                        ffmpeg_bin,
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-i",
                        str(in_path),
                        "-af",
                        "highpass=f=80,lowpass=f=7600,dynaudnorm=f=150:g=15",
                        "-ar",
                        "16000",
                        "-ac",
                        "1",
                        "-c:a",
                        "pcm_s16le",
                        "-f",
                        "wav",
                        str(out_path),
                    ],
                    capture_output=True,
                    timeout=15,
                    check=False,
                )
                if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 44:
                    return out_path.read_bytes()
        except Exception:
            pass
        return None

    def transcribe_audio(
        self, audio_bytes: bytes, filename: str = "voice.m4a"
    ) -> tuple[str | None, str]:
        """Convert LINE M4A voice message to 16kHz WAV and transcribe via NKUST IAI Hub Asr (Whisper)."""
        if not self.api_key or not self.base_url or not audio_bytes:
            return None, "missing_key_or_audio"
        ext = Path(filename).suffix.lower() or ".m4a"
        wav_bytes = self._convert_audio_to_wav(audio_bytes, src_ext=ext)
        if wav_bytes:
            upload_file = ("voice.wav", wav_bytes, "audio/wav")
        else:
            upload_file = (filename, audio_bytes, "audio/m4a")

        def _call_asr(use_short_prompt: bool) -> tuple[str | None, str]:
            form: dict[str, str] = {
                "model": "Asr",
                "language": "zh",
                "temperature": "0",
                "response_format": "json",
            }
            if use_short_prompt:
                # Keep prompt minimal ("繁體中文"); long prompts poison Whisper decoder on short clips
                form["prompt"] = "繁體中文"
            resp = requests.post(
                f"{self.base_url}/audio/transcriptions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                files={"file": upload_file},
                data=form,
                timeout=25,
            )
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:160]}"
            text = str(resp.json().get("text", "")).strip()
            cleaned = re.sub(r"^[\s.,!?;:。，！？；：\-_]+|[\s.,!?;:。，！？；：\-_]+$", "", text)
            return (cleaned or None), "Asr"

        try:
            text, info = _call_asr(use_short_prompt=True)
            # If result is suspiciously short (<= 1 char), retry once without prompt for safety
            if info == "Asr" and (not text or len(text) <= 1):
                retry_text, retry_info = _call_asr(use_short_prompt=False)
                if retry_info == "Asr" and retry_text and len(retry_text) > len(text or ""):
                    text, info = retry_text, retry_info
            if info == "Asr" and text:
                corrected = self.correct_voice_transcript(text)
                if corrected and corrected != text:
                    return corrected, "Asr+AI"
            return text, info
        except Exception as exc:
            return None, str(exc)

    def correct_voice_transcript(self, raw_text: str) -> str:
        """Use NKUST LLM (Furen-std) to fix Mandarin ASR homophone typos without altering meaning or numbers."""
        src = (raw_text or "").strip()
        if not src or len(src) < 3 or not self.api_key or not self.base_url:
            return src
        system_prompt = (
            "你是台灣繁體中文語音辨識（Whisper ASR）錯別字校正員。\n"
            "任務：根據語意與台灣日常用語，只修正明顯的同音錯別字並補上自然標點符號。\n"
            "常見語音誤辨範例：\n"
            "- 「下午1點半游客」→「下午1點半有課」\n"
            "- 「幫我射一個鬧鐘」→「幫我設一個鬧鐘」\n"
            "- 「開慧」→「開會」、「提行」→「提醒」、「出們」→「出門」、「冷器」→「冷氣」、「除濕雞」→「除濕機」\n"
            "嚴格規則：\n"
            "1. 絕對不可更改任何數字、時間、日期、星期幾或原意。\n"
            "2. 絕對不可回答使用者的問題，也不要加任何解釋、引號或前綴。\n"
            "3. 若原句已經正確無誤，原樣輸出即可。"
        )
        corrected, _ = self._chat(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": src},
            ],
            temperature=0.0,
            timeout=15.0,
        )
        if not corrected:
            return src
        cleaned = corrected.strip().strip("「」\"'")
        # Sanity check: reject if LLM answered the question instead of proofreading
        if not cleaned or len(cleaned) > max(len(src) * 2 + 12, 120) or "\n" in cleaned:
            return src
        return cleaned

    def _chat(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.2,
        timeout: float | None = None,
    ) -> tuple[str | None, str]:
        """Call NKUST IAI Hub /v1/chat/completions with automatic fallback model."""
        if not self.api_key or not self.base_url:
            return None, "missing_key"

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        models_to_try = [self.primary_model]
        if self.fallback_model and self.fallback_model != self.primary_model:
            models_to_try.append(self.fallback_model)

        req_timeout = timeout if timeout is not None else self.timeout
        last_err = "unknown"
        for model_name in models_to_try:
            try:
                resp = requests.post(
                    url,
                    headers=headers,
                    json={
                        "model": model_name,
                        "messages": messages,
                        "temperature": temperature,
                    },
                    timeout=req_timeout,
                )
                resp.raise_for_status()
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
                return strip_thinking_text(content), model_name
            except Exception as exc:
                last_err = f"{model_name}: {exc}"
                continue
        return None, last_err

    def _parse_deterministic_schedule(
        self, msg: str, now_dt: datetime
    ) -> dict[str, Any] | None:
        """Exact Python parser for per-user morning time/city, relative offsets, advance notices, and shift/cancel edits."""
        # 0. Per-user personal morning push time / city settings:
        #    e.g. "每天早上7點推播", "晨報改07:30", "設定早上8點半報天氣", "關閉晨報", "我的城市改台北", "我的設定"
        if msg in ("我的設定", "個人設定", "查看設定", "晨報時間"):
            return {"intent": "get_my_prefs", "parser": "rule_exact"}

        if any(k in msg for k in ("關閉晨報", "取消晨報", "停止晨報", "不要早安", "關閉早安")):
            return {"intent": "set_my_prefs", "morning_time": "OFF", "parser": "rule_exact"}

        if any(k in msg for k in ("關閉異常警報", "關閉天氣警報", "關閉警示", "不要警報")):
            return {"intent": "set_my_prefs", "alert_enabled": False, "parser": "rule_exact"}
        if any(k in msg for k in ("開啟異常警報", "開啟天氣警報", "開啟警示")):
            return {"intent": "set_my_prefs", "alert_enabled": True, "parser": "rule_exact"}

        # 0b. Recurring reminders: "每天晚上10點提醒我吃藥", "每週一早上8點提醒開會"
        m_weekly = re.search(
            r"每(?:個)?(?:週|周|禮拜|星期)([一二三四五六日天])\s*(早上|上午|中午|下午|晚上)?\s*(\d{1,2})\s*(?:[:：](\d{2})|點\s*(半|\d{1,2})?)",
            msg,
        )
        if m_weekly and any(k in msg for k in ("提醒", "行程", "行事曆", "開會", "吃藥", "報告", "運動", "打卡")):
            target_wd = WEEKDAY_MAP[m_weekly.group(1)]
            period = m_weekly.group(2) or ""
            hh = int(m_weekly.group(3))
            mm = int(m_weekly.group(4)) if m_weekly.group(4) else (
                30 if m_weekly.group(5) == "半" else (int(m_weekly.group(5)) if m_weekly.group(5) and m_weekly.group(5).isdigit() else 0)
            )
            if period in ("下午", "晚上") and 1 <= hh <= 11:
                hh += 12
            days_ahead = (target_wd - now_dt.weekday()) % 7
            cand_date = (now_dt + timedelta(days=days_ahead)).date()
            event_dt = datetime(cand_date.year, cand_date.month, cand_date.day, hh, mm, tzinfo=now_dt.tzinfo)
            if event_dt <= now_dt:
                event_dt += timedelta(days=7)
            tail = msg[m_weekly.end() :]
            tail = re.sub(r"^(?:分)?(?:提醒我?|要|去)", "", tail.strip())
            return {
                "intent": "create_event",
                "title": _clean_event_title(tail),
                "event_time": event_dt.strftime("%Y-%m-%d %H:%M"),
                "remind_at": event_dt.strftime("%Y-%m-%d %H:%M"),
                "advance_minutes": 0,
                "repeat_rule": "weekly",
                "include_weather": _has_weather_request(msg),
                "parser": "rule_exact",
            }

        m_daily = re.search(
            r"(?:每天|每日)\s*(早上|上午|中午|下午|晚上)?\s*(\d{1,2})\s*(?:[:：](\d{2})|點\s*(半|\d{1,2})?)",
            msg,
        )
        if m_daily and "提醒" in msg and not any(k in msg for k in ("晨報", "早安", "報天氣", "推播")):
            period = m_daily.group(1) or ""
            hh = int(m_daily.group(2))
            mm = int(m_daily.group(3)) if m_daily.group(3) else (
                30 if m_daily.group(4) == "半" else (int(m_daily.group(4)) if m_daily.group(4) and m_daily.group(4).isdigit() else 0)
            )
            if period in ("下午", "晚上") and 1 <= hh <= 11:
                hh += 12
            event_dt = datetime(now_dt.year, now_dt.month, now_dt.day, hh, mm, tzinfo=now_dt.tzinfo)
            if event_dt <= now_dt:
                event_dt += timedelta(days=1)
            tail = msg[m_daily.end() :]
            tail = re.sub(r"^(?:分)?(?:提醒我?|要|去)", "", tail.strip())
            return {
                "intent": "create_event",
                "title": _clean_event_title(tail),
                "event_time": event_dt.strftime("%Y-%m-%d %H:%M"),
                "remind_at": event_dt.strftime("%Y-%m-%d %H:%M"),
                "advance_minutes": 0,
                "repeat_rule": "daily",
                "include_weather": _has_weather_request(msg),
                "parser": "rule_exact",
            }

        if any(k in msg for k in ("晨報", "早安", "每天", "每日")) and any(
            k in msg for k in ("點", ":", "：", "推播", "提醒", "報天氣", "設定", "改")
        ):
            m_hm = re.search(r"(下午|晚上)?\s*(\d{1,2})\s*[:：]\s*(\d{2})", msg)
            m_zh = re.search(r"(下午|晚上)?\s*(\d{1,2})\s*點\s*(半|\d{1,2})?", msg)
            hh, mm = None, 0
            if m_hm:
                hh, mm = int(m_hm.group(2)), int(m_hm.group(3))
                if m_hm.group(1) and 1 <= hh <= 11:
                    hh += 12
            elif m_zh:
                hh = int(m_zh.group(2))
                if m_zh.group(1) and 1 <= hh <= 11:
                    hh += 12
                tail = m_zh.group(3)
                mm = 30 if tail == "半" else (int(tail) if tail and tail.isdigit() else 0)
            if hh is not None and 0 <= hh <= 23 and 0 <= mm <= 59:
                city_cand = normalize_city_name(msg, default="")
                return {
                    "intent": "set_my_prefs",
                    "morning_time": f"{hh:02d}:{mm:02d}",
                    "city": city_cand if city_cand else "",
                    "parser": "rule_exact",
                }

        if any(k in msg for k in ("我的城市", "預設城市", "地區改", "城市改")):
            city_cand = normalize_city_name(msg, default="")
            if city_cand:
                return {"intent": "set_my_prefs", "city": city_cand, "parser": "rule_exact"}

        # 1. Modify latest reminder: "幫我把提醒提早10分鐘" / "延後15分鐘" / "往前推10分鐘"
        shift_earlier = re.search(r"(?:提早|提前|往前(?:推|移|調)?)\s*(\d+)\s*分鐘", msg)
        shift_later = re.search(r"(?:延後|往後(?:推|移|調)?|推遲|晚)\s*(\d+)\s*分鐘", msg)
        has_future_offset = bool(re.search(r"(\d+|[一二兩两三四五六七八九十]+)\s*(?:分鐘|小時|個小時)後", msg))
        has_clock_time = bool(re.search(r"(?:\d{1,2}|[一二兩两三四五六七八九十]+)\s*(?:[:：]\s*\d{2}|點)", msg))

        if (shift_earlier or shift_later) and not has_future_offset and not has_clock_time:
            if any(k in msg for k in ("提醒", "鬧鐘", "行程", "剛剛", "把", "改", "調")):
                mins = int((shift_earlier or shift_later).group(1))
                delta = -mins if shift_earlier else mins
                return {
                    "intent": "update_event",
                    "shift_minutes": delta,
                    "parser": "rule_exact",
                }

        # 2. Delete / cancel latest reminder: "取消剛剛的提醒" / "刪除最後一個提醒"
        if any(k in msg for k in ("取消", "刪除", "刪掉")) and any(k in msg for k in ("提醒", "鬧鐘", "行程", "剛剛")):
            return {"intent": "delete_event", "parser": "rule_exact"}

        # 3. Relative duration + optional advance notice:
        #    e.g. "我30分鐘後要出門，然後是10分鐘前的提醒" or "2小時後開會，提早15分鐘提醒"
        offset_mins: int | None = None
        m_min = re.search(r"(\d+|[一二兩两三四五六七八九十]+)\s*分鐘後", msg)
        m_hr = re.search(r"(\d+|[一二兩两三四五六七八九十]+)\s*(?:個)?小時後", msg)
        if m_min:
            offset_mins = _parse_zh_number(m_min.group(1))
        elif m_hr:
            hr_val = _parse_zh_number(m_hr.group(1))
            offset_mins = (hr_val * 60) if hr_val else None

        adv_mins = _extract_advance_minutes(msg)

        if offset_mins is not None and offset_mins > 0:
            event_dt, remind_dt = _compute_reminder_time(
                now_dt, msg, offset_minutes=offset_mins, advance_minutes=adv_mins
            )
            assert event_dt is not None and remind_dt is not None

            # Extract clean title after "X分鐘後"
            after_offset = re.split(r"(?:\d+|[一二兩两三四五六七八九十]+)\s*(?:分鐘|個?小時)後", msg, maxsplit=1)[1]
            after_offset = re.sub(r"^(?:提醒我?|要|去)", "", after_offset.strip())
            title = _clean_event_title(after_offset)
            return {
                "intent": "create_event",
                "title": title,
                "event_time": event_dt.strftime("%Y-%m-%d %H:%M"),
                "remind_at": remind_dt.strftime("%Y-%m-%d %H:%M"),
                "advance_minutes": adv_mins,
                "include_weather": _has_weather_request(msg),
                "parser": "rule_exact",
            }

        # 4a. Weekday or relative day + explicit clock time (offline fallback; LLM handles complex natural speech first!):
        #     Supports separated day & time like "我這禮拜五有課，時間是下午的1點半，上課前20分鐘提醒我"
        schedule_triggers = ("提醒", "鬧鐘", "叫我", "行程", "行事曆", "設一個", "設個", "幫我設", "有課", "上課", "開會", "出門", "報告", "考試", "吃藥", "看醫生", "聚餐")
        m_clock_only = re.search(
            r"(早上|上午|中午|下午|晚上|凌晨|傍晚)?\s*的?\s*"
            r"(\d{1,2}|[一二兩两三四五六七八九十]{1,3})\s*"
            r"(?:[:：]\s*(\d{2})|點\s*(半|\d{1,2}|[一二三四五六七八九十]{1,3})?\s*分?)",
            msg,
        )
        if m_clock_only and any(k in msg for k in schedule_triggers):
            # Search for day/weekday anywhere in the sentence (even if separated by "有課，時間是...")
            m_day_any = re.search(
                r"(今天|今日|明天|明日|後天|後日|大後天|(?:這|本|這個|下|下個)?(?:禮拜|星期|週|周)[一二三四五六日天])",
                msg,
            )
            day_token = (m_day_any.group(1) if m_day_any else "").strip()
            period = (m_clock_only.group(1) or "").strip()
            hour = _parse_zh_number(m_clock_only.group(2))
            if m_clock_only.group(3) is not None:
                minute = int(m_clock_only.group(3))
            elif m_clock_only.group(4) is not None:
                minute = _parse_zh_number(m_clock_only.group(4))
            else:
                minute = 0

            if hour is not None and minute is not None and 0 <= hour <= 23 and 0 <= minute <= 59:
                if period in ("下午", "晚上", "傍晚") and 1 <= hour <= 11:
                    hour += 12
                elif period == "中午" and 1 <= hour <= 10:
                    hour += 12
                elif period == "凌晨" and hour == 12:
                    hour = 0
                elif not day_token and not period and hour == 12 and now_dt.hour == 0:
                    hour = 0

                explicit_day = bool(day_token)
                if day_token in ("", "今天", "今日"):
                    target_dt_base = now_dt
                elif day_token in ("明天", "明日"):
                    target_dt_base = now_dt + timedelta(days=1)
                elif day_token in ("後天", "後日"):
                    target_dt_base = now_dt + timedelta(days=2)
                elif day_token == "大後天":
                    target_dt_base = now_dt + timedelta(days=3)
                else:
                    m_wd = re.search(r"(這|本|這個|下|下個)?(?:禮拜|星期|週|周)([一二三四五六日天])", day_token)
                    target_dt_base = (
                        _resolve_weekday_date(now_dt, m_wd.group(1) or "", m_wd.group(2))
                        if m_wd
                        else now_dt
                    )

                event_dt = datetime(
                    target_dt_base.year,
                    target_dt_base.month,
                    target_dt_base.day,
                    hour,
                    minute,
                    tzinfo=now_dt.tzinfo,
                )
                # If weekday matched today's weekday but time already passed, advance to next week
                if explicit_day and re.search(r"(?:禮拜|星期|週|周)", day_token) and event_dt <= now_dt:
                    event_dt += timedelta(days=7)
                # If no day specified and time already passed earlier today, check +12h else tomorrow
                elif not explicit_day and event_dt < now_dt:
                    if not period and 1 <= hour <= 11 and event_dt + timedelta(hours=12) >= now_dt:
                        event_dt = event_dt + timedelta(hours=12)
                    elif not period or event_dt < now_dt:
                        event_dt = event_dt + timedelta(days=1)

                remind_dt = event_dt - timedelta(minutes=adv_mins)
                # Extract title: check text after clock first, then text between day and clock (e.g. "這禮拜五[有課]時間是下午1點半")
                after_clock = msg[m_clock_only.end() :]
                after_clock = re.sub(r"^(?:的時候|時|分|整)?(?:請?幫我)?(?:提醒我?|叫我|要|去)?", "", after_clock.strip())
                cand_after = _clean_event_title(after_clock)
                title = cand_after
                if (
                    cand_after == "提醒事項"
                    or any(w in cand_after for w in ("我希望", "那我", "你可以", "幫我"))
                ) and m_day_any and m_day_any.end() < m_clock_only.start():
                    mid = msg[m_day_any.end() : m_clock_only.start()]
                    mid = re.sub(r"(?:時間是|的時間|的時候|在|是|的).*$", "", mid).strip(" ，,。的")
                    if mid:
                        title = _clean_event_title(mid)

                # Mark as "rule_schedule" (not "rule_exact") when sentence is complex so LLM refines title & semantics first!
                is_simple_colon = bool(
                    not explicit_day and m_clock_only.group(3) is not None and len(msg) <= 28
                )
                return {
                    "intent": "create_event",
                    "title": title,
                    "event_time": event_dt.strftime("%Y-%m-%d %H:%M"),
                    "remind_at": remind_dt.strftime("%Y-%m-%d %H:%M"),
                    "advance_minutes": adv_mins,
                    "include_weather": _has_weather_request(msg),
                    "parser": "rule_exact" if is_simple_colon else "rule_schedule",
                }

        return None

    def _parse_personal_home_thresholds(self, msg: str) -> dict[str, Any] | None:
        """Parse personal arrival/away temperature, PM2.5, rain%, and auto-light preferences."""
        low = msg.lower()
        # Away auto-AC temperature: "出門32度開冷氣", "離家30度開冷氣", "關閉出門開冷氣"
        if any(k in msg for k in ("關閉出門開冷氣", "取消出門開冷氣", "關閉離家開冷氣", "出門不要開冷氣")):
            return {"intent": "set_my_prefs", "away_temp_threshold": 0.0, "parser": "rule_exact"}

        m_away_temp = re.search(
            r"(?:出門|離家).*?(\d{2}(?:\.\d)?)\s*(?:度|°c|c).*?(?:冷氣|空調)?|(?:出門|離家)(?:自動)?(?:開)?(?:冷氣|空調)(?:溫度|門檻)?(?:設|改|調)?(?:為|成|到)?\s*(\d{2}(?:\.\d)?)\s*(?:度|°c|c)?",
            low,
        )
        if m_away_temp:
            val = float(m_away_temp.group(1) or m_away_temp.group(2))
            if 16.0 <= val <= 40.0:
                return {"intent": "set_my_prefs", "away_temp_threshold": val, "parser": "rule_exact"}

        # Arrival auto-light toggle: "關閉到家開燈", "到家不要開燈", "開啟到家開燈"
        if any(k in msg for k in ("關閉到家開燈", "到家不要開燈", "進門不要開燈", "關閉進門開燈")):
            return {"intent": "set_my_prefs", "home_auto_light": False, "parser": "rule_exact"}
        if any(k in msg for k in ("開啟到家開燈", "到家自動開燈", "開啟進門開燈")):
            return {"intent": "set_my_prefs", "home_auto_light": True, "parser": "rule_exact"}

        # Arrival auto-AC temperature: "到家26度開冷氣", "進門26度開冷氣", "冷氣26度自動開", "設定冷氣溫度27度"
        m_temp = re.search(
            r"(?:到家|進門|回家).*?(\d{2}(?:\.\d)?)\s*(?:度|°c|c).*?(?:冷氣|空調)|(?:冷氣|空調)(?:自動開|溫度|門檻)?(?:設|改|調|為|成|到)?\s*(\d{2}(?:\.\d)?)\s*(?:度|°c|c)?(?:自動開|開)?|(?:設定|改|調)(?:我的)?(?:冷氣|空調)(?:自動開啟)?(?:溫度|門檻)(?:為|成|到)?\s*(\d{2}(?:\.\d)?)",
            low,
        )
        if m_temp and any(k in msg for k in ("冷氣", "空調")) and any(
            k in msg for k in ("度", "溫度", "門檻", "自動", "到家", "進門", "回家", "設定", "改", "調")
        ):
            val = float(m_temp.group(1) or m_temp.group(2) or m_temp.group(3))
            if 16.0 <= val <= 38.0:
                return {"intent": "set_my_prefs", "temp_threshold": val, "parser": "rule_exact"}

        # Arrival PM2.5 threshold: "PM2.5 30開清淨機", "清淨機門檻改30"
        m_pm = re.search(
            r"(?:pm2\.?5|清淨機|空氣清淨)(?:門檻|數值)?(?:設|改|調|超過|大於|>=|≥)?\s*(\d{1,3})\s*(?:開清淨機|自動開)?",
            low,
        )
        if m_pm and any(k in msg for k in ("清淨", "門檻", "設定", "改", "自動")):
            val = float(m_pm.group(1))
            if 5.0 <= val <= 200.0:
                return {"intent": "set_my_prefs", "pm25_threshold": val, "parser": "rule_exact"}

        # Arrival rain% threshold: "降雨50%開除濕機", "除濕機門檻改50"
        m_pop = re.search(
            r"(?:降雨(?:機率)?|除濕機)(?:門檻)?(?:設|改|調|超過|大於|>=|≥)?\s*(\d{1,3})\s*%?\s*(?:開除濕機|自動開)?",
            low,
        )
        if m_pop and any(k in msg for k in ("除濕", "門檻", "設定", "改", "自動")):
            val = float(m_pop.group(1))
            if 10.0 <= val <= 100.0:
                return {"intent": "set_my_prefs", "pop_threshold": val, "parser": "rule_exact"}

        return None

    def fallback_parse_intent(
        self, text: str, default_city: str, now_dt: datetime | None = None
    ) -> dict[str, Any]:
        """Deterministic rule parser used for instant commands and AI API fallback."""
        now_dt = now_dt or now_taipei()
        msg = (text or "").strip()

        # Check personal arrival/away threshold settings BEFORE generic arrival/control commands
        th_pref = self._parse_personal_home_thresholds(msg)
        if th_pref:
            return th_pref

        if any(k in msg for k in ("我到家", "到家了", "回家模式", "準備回家")):
            return {"intent": "home_arrive", "parser": "rule"}

        if any(k in msg for k in ("我出門", "出門了", "離家模式", "全部關閉", "全關")):
            return {"intent": "home_leave", "parser": "rule"}

        # Single device manual control
        device_map = {
            "客廳燈": "living_light",
            "電燈": "living_light",
            "燈": "living_light",
            "冷氣": "air_conditioner",
            "空調": "air_conditioner",
            "清淨機": "air_purifier",
            "空氣清淨": "air_purifier",
            "除濕機": "dehumidifier",
            "除濕": "dehumidifier",
        }
        for keyword, dev_id in device_map.items():
            if keyword in msg:
                if any(w in msg for w in ("關", "停", "off", "OFF")):
                    return {
                        "intent": "home_control",
                        "device": dev_id,
                        "action": "off",
                        "parser": "rule",
                    }
                if any(w in msg for w in ("開", "啟", "on", "ON")):
                    return {
                        "intent": "home_control",
                        "device": dev_id,
                        "action": "on",
                        "parser": "rule",
                    }

        sched = self._parse_deterministic_schedule(msg, now_dt)
        if sched:
            return sched

        if any(k in msg for k in ("行程", "行事曆", "待辦", "提醒列表")):
            return {"intent": "list_events", "parser": "rule"}

        if _has_weather_request(msg) or any(k in msg for k in ("穿什麼", "溫度", "幾度")):
            day = "tomorrow" if "明天" in msg or "明日" in msg else "today"
            city = normalize_city_name(msg, default=default_city)
            return {
                "intent": "query_weather",
                "city": city,
                "day": day,
                "question": msg,
                "parser": "rule",
            }

        if any(k in msg.lower() for k in ("help", "指令", "功能", "說明", "怎麼用", "使用說明", "選單")):
            return {"intent": "help", "parser": "rule"}

        web_needed, _ = needs_web_search(msg)
        if web_needed:
            return {"intent": "ai_chat", "force_web": True, "question": msg, "parser": "rule_chat"}

        return {"intent": "ai_chat", "force_web": False, "question": msg, "parser": "rule_chat"}

    def parse_user_intent(
        self,
        text: str,
        default_city: str = "高雄市",
        now_dt: datetime | None = None,
        user_id: str = "",
    ) -> dict[str, Any]:
        """Combine exact Python time math, 5-min multi-turn memory, and NKUST AI."""
        now_dt = now_dt or now_taipei()
        msg = (text or "").strip()
        recent = self.get_recent_context(user_id) if user_id else {}
        effective_city = default_city

        # Multi-turn follow-up detection: e.g. "那明天呢？", "要帶傘嗎？", "空氣好嗎？"
        explicit_city = normalize_city_name(msg, default="")
        if not explicit_city and recent.get("last_city"):
            if any(k in msg for k in ("那明天", "明天呢", "那今天", "要帶傘", "會下雨", "空氣", "PM2.5", "pm2.5", "那邊", "那裡")):
                effective_city = recent["last_city"]
                if msg in ("那明天呢", "那明天呢？", "明天呢", "明天呢？"):
                    return {
                        "intent": "query_weather",
                        "city": effective_city,
                        "day": "tomorrow",
                        "question": f"{effective_city}明天天氣如何",
                        "parser": "memory_followup",
                    }

        rule_result = self.fallback_parse_intent(msg, effective_city, now_dt)

        # Fast-path unambiguous commands AND exact Python math schedules (100% immune to LLM arithmetic bugs!)
        if msg in ("天氣", "今天天氣", "明天天氣", "PM2.5", "pm2.5", "我到家了", "我出門了", "行程", "指令", "說明", "使用說明"):
            return rule_result
        if rule_result.get("parser") == "rule_exact":
            return rule_result
        if rule_result.get("intent") in ("home_arrive", "home_leave", "home_control", "list_events", "help"):
            return rule_result
        # Fast-path explicit web search requests ("上網查...", "查一下...", "幫我找...") directly to live web AI chat!
        if rule_result.get("intent") == "ai_chat" and rule_result.get("force_web"):
            return rule_result

        weekday = WEEKDAY_ZH[now_dt.weekday()]
        now_label = f"{now_dt.strftime('%Y-%m-%d %H:%M')} ({weekday})"
        # Inject a 14-day calendar lookup table with explicit week labels (本週 / 下週 / 下下週)
        cur_mon = (now_dt - timedelta(days=now_dt.weekday())).date()
        cal_entries = []
        for d in range(14):
            dt_d = now_dt + timedelta(days=d)
            wk_diff = (dt_d.date() - cur_mon).days // 7
            wk_tag = "本週" if wk_diff == 0 else ("下週" if wk_diff == 1 else "下下週")
            rel_tag = "今天" if d == 0 else ("明天" if d == 1 else ("後天" if d == 2 else ""))
            wd_short = WEEKDAY_ZH[dt_d.weekday()][-1]
            cal_entries.append(f"{rel_tag}{dt_d.strftime('%Y-%m-%d')}({wk_tag}{wd_short})")
        cal_table = "、".join(cal_entries)

        system_prompt = (
            "你是台灣智慧生活管家的精準意圖解析器。請只輸出一個合法 JSON 物件，不要任何解釋或額外文字。\n"
            f"現在台灣時間（24小時制）是：{now_label}，預設城市是：{effective_city}。\n"
            f"未來 14 天日期對照表（請直接查表，切勿自己心算日期）：\n{cal_table}\n"
            "可用 intent 類型：\n"
            '1. 建立行事曆提醒／鬧鐘：{"intent":"create_event","title":"簡短明確的事件名稱(2~12字)","event_time":"YYYY-MM-DD HH:MM 或留空","offset_minutes":0,"advance_minutes":0,"include_weather":false}\n'
            "   ★ 嚴格規則：\n"
            "   - title 必須是「具體要做的事」（例：「上課」「開會」「交報告」「吃藥」「出門」），絕不可填「那我希望」「幫我設」「提醒」等廢話！\n"
            "   - 請直接對照上方 14 天日期表填入正確的 YYYY-MM-DD 與 24 小時制 HH:MM（下午1點半 = 13:30，晚上8點 = 20:00）。\n"
            "   - 若今天已過該星期幾（例如今天週六，使用者說「這禮拜五」或「下禮拜五」），一律查表取「未來最近的那個星期五」。\n"
            "   - offset_minutes 只能用於「從現在起 X 分鐘／小時後」（例：「30分鐘後出門」→ offset_minutes=30）。只要句子裡有明確日期或幾點幾分，offset_minutes 必須填 0！\n"
            "   - advance_minutes 用於所有提前提醒說法：「上課前20分鐘」「上課前的20分鐘」「往前推20分鐘」「提早半小時」「10分鐘前」→ event_time 填原訂活動時間（如 13:30），advance_minutes 填 20（切勿自己減時間，交給後端精準減法！）。\n"
            "   - 若現在是凌晨 00:xx，使用者說「12:40」且未提中午，代表 00:40（不是 12:40）。\n"
            "   - 若同句要求順便查/發天氣預報，include_weather 設為 true。\n"
            '2. 修改最新一筆提醒時間：{"intent":"update_event","shift_minutes":-10,"new_remind_at":""}（提早填負數、延後填正數）\n'
            '3. 取消最新一筆提醒：{"intent":"delete_event"}\n'
            '4. 查詢天氣/空氣/穿衣：{"intent":"query_weather","city":"官方縣市名(含市或縣，用臺不用台)","day":"today或tomorrow","question":"原問題"}\n'
            '5. 回家模式：{"intent":"home_arrive"}\n'
            '6. 離家模式：{"intent":"home_leave"}\n'
            '7. 控制單一家電：{"intent":"home_control","device":"living_light或air_conditioner或air_purifier或dehumidifier","action":"on或off"}\n'
            '8. 查看行程：{"intent":"list_events"}\n'
            '9. 一般自由聊天、日常問答、知識查詢、翻譯寫作或即時新聞/網路搜尋：{"intent":"ai_chat","force_web":false,"question":"原問題"}\n'
            '10. 查詢本機器人操作指令或使用說明：{"intent":"help"}'
        )

        raw_reply, model_used = self._chat(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": msg},
            ],
            temperature=0.05,
            timeout=max(20.0, float(self.timeout)),
        )
        parsed = strip_thinking_and_extract_json(raw_reply or "")
        if not parsed or "intent" not in parsed:
            return rule_result

        intent = str(parsed.get("intent", "help"))
        if intent == "create_event":
            ev_time_str = str(parsed.get("event_time") or parsed.get("remind_at") or "").strip()
            offset_val = int(parsed.get("offset_minutes") or 0) or None
            # Guard 1: if explicit event_time is provided, NEVER let offset_minutes override it!
            if ev_time_str and re.match(r"^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}$", ev_time_str):
                offset_val = None
            adv_val = int(parsed.get("advance_minutes") or 0) or _extract_advance_minutes(msg)
            event_dt, remind_dt = _compute_reminder_time(
                now_dt,
                msg,
                offset_minutes=offset_val,
                event_time_str=ev_time_str,
                advance_minutes=adv_val,
            )
            if event_dt is None or remind_dt is None:
                return rule_result
            # Guard 2: Verify AM/PM when user explicitly said 下午/晚上/傍晚 near the clock time
            if offset_val is None and 1 <= event_dt.hour <= 11 and any(k in msg for k in ("下午", "晚上", "傍晚")) and not any(k in msg for k in ("早上", "上午", "凌晨")):
                event_dt = event_dt.replace(hour=event_dt.hour + 12)
                remind_dt = event_dt - timedelta(minutes=adv_val)
            # Guard 3: If user mentioned a single specific weekday and LLM's date landed on a different weekday, snap to rule_schedule's exact date!
            wd_matches = re.findall(r"(?:這|本|這個|下|下個)?(?:禮拜|星期|週|周)([一二三四五六日天])", msg)
            if len(wd_matches) == 1 and event_dt.weekday() != WEEKDAY_MAP[wd_matches[0]]:
                m_wd_full = re.search(r"(這|本|這個|下|下個)?(?:禮拜|星期|週|周)([一二三四五六日天])", msg)
                if m_wd_full:
                    fixed_day = _resolve_weekday_date(now_dt, m_wd_full.group(1) or "", m_wd_full.group(2))
                    event_dt = event_dt.replace(year=fixed_day.year, month=fixed_day.month, day=fixed_day.day)
                    if event_dt <= now_dt:
                        event_dt += timedelta(days=7)
                    remind_dt = event_dt - timedelta(minutes=adv_val)
            # Guard 4: Detect if LLM accidentally pre-subtracted advance_minutes from event_time
            if adv_val > 0 and rule_result.get("intent") == "create_event" and rule_result.get("event_time"):
                rule_ev = datetime.strptime(rule_result["event_time"], "%Y-%m-%d %H:%M").replace(tzinfo=now_dt.tzinfo)
                if event_dt == rule_ev - timedelta(minutes=adv_val):
                    event_dt = rule_ev
                    remind_dt = event_dt - timedelta(minutes=adv_val)
            return {
                "intent": "create_event",
                "title": _clean_event_title(str(parsed.get("title") or "提醒事項")),
                "event_time": event_dt.strftime("%Y-%m-%d %H:%M"),
                "remind_at": remind_dt.strftime("%Y-%m-%d %H:%M"),
                "advance_minutes": adv_val,
                "include_weather": bool(parsed.get("include_weather")) or _has_weather_request(msg),
                "parser": f"ai:{model_used}",
            }

        if intent == "update_event":
            return {
                "intent": "update_event",
                "shift_minutes": int(parsed.get("shift_minutes") or 0),
                "new_remind_at": str(parsed.get("new_remind_at") or "").strip(),
                "parser": f"ai:{model_used}",
            }

        if intent == "query_weather":
            return {
                "intent": "query_weather",
                "city": normalize_city_name(parsed.get("city"), default=effective_city),
                "day": "tomorrow" if parsed.get("day") == "tomorrow" else "today",
                "question": msg,
                "parser": f"ai:{model_used}",
            }

        parsed["parser"] = f"ai:{model_used}"
        return parsed

    def generate_grounded_advice(
        self,
        weather: dict[str, Any],
        user_question: str = "",
        today_events: list[dict[str, Any]] | None = None,
    ) -> tuple[str, str]:
        """Generate grounded outfit/umbrella/home advice using ONLY real Open Data JSON."""
        fallback_text = weather.get("rule_advice") or build_rule_based_advice(weather)
        events_summary = "無排定行程"
        if today_events:
            events_summary = "、".join(
                f"{e['remind_at'][-5:]} {e['title']}" for e in today_events[:5]
            )

        grounded_context = {
            "city": weather.get("city"),
            "day": weather.get("day_label", "今天"),
            "weather": weather.get("wx"),
            "min_temp_c": weather.get("min_temp"),
            "max_temp_c": weather.get("max_temp"),
            "rain_probability_pct": weather.get("pop"),
            "station": weather.get("station"),
            "pm25_ug_m3": weather.get("pm25"),
            "aqi": weather.get("aqi"),
            "air_status": weather.get("air_status"),
            "today_events": events_summary,
        }

        system_prompt = (
            "你是親切、專業的台灣智慧生活與出門小管家。請務必「嚴格根據」提供的真實氣象與空品 JSON 數據回答，"
            "不可編造數據。請用繁體中文回覆 2～3 句精簡實用的建議（總字數 110 字以內），包含穿衣、是否帶傘/口罩、"
            "以及若有高溫/高PM2.5/高降雨時提醒家電開關；若有今日行程也自然提醒。"
        )
        user_prompt = (
            f"真實觀測與預報資料：{json.dumps(grounded_context, ensure_ascii=False)}\n"
            f"使用者問題：{user_question or '請給我今日早安出門與居家建議'}"
        )

        reply, model_used = self._chat(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.35,
        )
        if reply:
            return reply[:260], f"ai:{model_used}"
        return fallback_text, "rule_fallback"

    def _get_chat_history(self, user_id: str, ttl_seconds: int = 600) -> list[dict[str, str]]:
        uid = (user_id or "default").strip() or "default"
        entry = self._chat_history.get(uid)
        if not entry or (time.time() - float(entry.get("ts", 0))) > ttl_seconds:
            return []
        return list(entry.get("messages", []))[-6:]

    def _append_chat_history(self, user_id: str, user_msg: str, assistant_msg: str) -> None:
        uid = (user_id or "default").strip() or "default"
        hist = self._get_chat_history(uid)
        hist.append({"role": "user", "content": user_msg[:300]})
        hist.append({"role": "assistant", "content": assistant_msg[:450]})
        self._chat_history[uid] = {"ts": time.time(), "messages": hist[-6:]}

    def chat_with_optional_web(
        self,
        text: str,
        user_id: str = "",
        default_city: str = "高雄市",
        force_web: bool = False,
    ) -> dict[str, Any]:
        """General conversational AI reply with automatic live internet search grounding."""
        msg = (text or "").strip()
        now_dt = now_taipei()
        weekday = WEEKDAY_ZH[now_dt.weekday()]
        now_label = f"{now_dt.strftime('%Y-%m-%d %H:%M')} ({weekday})"

        auto_web, clean_q = needs_web_search(msg)
        should_search = bool(force_web or auto_web)
        search_results: list[dict[str, str]] = []
        if should_search:
            search_results = self.web_search.search(clean_q or msg, max_results=4)

        system_prompt = (
            "你是「智慧生活小管家」AI 助理，個性親切、自然、條理清晰，一律使用繁體中文（台灣用語）回答。\n"
            f"現在台灣時間是：{now_label}，使用者預設縣市：{default_city}。\n"
            "回答原則：\n"
            "1. 簡潔實用（適合手機 LINE 閱讀，建議 80～260 字以內，必要時條列重點）。\n"
            "2. 若下方有提供『即時網路搜尋結果』，請務必優先根據搜尋結果整理回答，不要編造搜尋結果未出現的新聞或數據。\n"
            "3. 若未提供搜尋結果且問題涉及最新即時資訊（如即時股價、剛發生的突發新聞），請誠實提醒可輸入「上網查＋關鍵字」讓我即時聯網查詢。"
        )

        messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        messages.extend(self._get_chat_history(user_id))

        if search_results:
            ctx_lines = [
                f"[{idx + 1}] ({r['source']}) {r['title']}：{r['snippet']}"
                for idx, r in enumerate(search_results)
            ]
            user_content = (
                f"【即時網路搜尋結果】\n" + "\n".join(ctx_lines) + f"\n\n【使用者問題】\n{msg}"
            )
        else:
            user_content = msg
        messages.append({"role": "user", "content": user_content})

        reply, model_used = self._chat(messages, temperature=0.5, timeout=max(14.0, float(self.timeout)))

        if reply:
            final_text = reply[:650]
            if search_results:
                src_lines = [f"• {r['title'][:42]}" for r in search_results[:3]]
                final_text += "\n\n🌐 已即時連網參考：\n" + "\n".join(src_lines)
            self._append_chat_history(user_id, msg, reply)
            return {
                "reply_text": final_text,
                "used_web": bool(search_results),
                "sources": search_results[:3],
                "model": f"ai:{model_used}",
            }

        # Graceful fallback if school AI API times out
        if search_results:
            lines = [f"🌐 AI 忙碌中，先為您整理即時連網搜尋結果："]
            for r in search_results[:3]:
                lines.append(f"• 【{r['source']}】{r['title']}\n  {r['snippet'][:95]}")
            return {
                "reply_text": "\n".join(lines),
                "used_web": True,
                "sources": search_results[:3],
                "model": "web_fallback",
            }

        return {
            "reply_text": "🤖 嗨！我目前暫時連不上學校 AI 伺服器，稍後再試一次，或先輸入「今天天氣」、「行程」、「我到家了」、「上網查＋關鍵字」喔！",
            "used_web": False,
            "sources": [],
            "model": "fallback",
        }
