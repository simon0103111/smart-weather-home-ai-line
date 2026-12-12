"""Generate a crisp 2500x1686 LINE Rich Menu PNG (3x2 grid) using Pillow."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

WIDTH = 2500
HEIGHT = 1686

RICH_MENU_ACTIONS: list[dict[str, Any]] = [
    {
        "title": "今日天氣 & PM2.5",
        "subtitle": "即時溫度 / 降雨 / AI 建議",
        "tag": "WEATHER",
        "bg": "#135d7f",
        "accent": "#38bdf8",
        "text": "今天天氣",
    },
    {
        "title": "查看我的行事曆",
        "subtitle": "待提醒事項清單",
        "tag": "CALENDAR",
        "bg": "#0f766e",
        "accent": "#2dd4bf",
        "text": "行程",
    },
    {
        "title": "我到家了",
        "subtitle": "依氣溫/PM2.5自動開家電",
        "tag": "HOME ON",
        "bg": "#069c47",
        "accent": "#86efac",
        "text": "我到家了",
    },
    {
        "title": "明天天氣預報",
        "subtitle": "提前看明天要不要帶傘",
        "tag": "TOMORROW",
        "bg": "#1e40af",
        "accent": "#93c5fd",
        "text": "明天天氣",
    },
    {
        "title": "離家全部關閉",
        "subtitle": "關閉客廳燈/冷氣/風扇",
        "tag": "HOME OFF",
        "bg": "#334155",
        "accent": "#cbd5e1",
        "text": "我出門了",
    },
    {
        "title": "AI 口語小幫手",
        "subtitle": "打字就能自動建立提醒",
        "tag": "AI HELP",
        "bg": "#d95d1e",
        "accent": "#fdba74",
        "text": "指令",
    },
]


def _load_cjk_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates: list[tuple[str, int]] = [
        (r"C:\Windows\Fonts\msjhbd.ttc", 0),
        (r"C:\Windows\Fonts\msjh.ttc", 0),
        (r"C:\Windows\Fonts\NotoSansTC-VF.ttf", 0),
        ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 3),
        ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 0),
        ("/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc", 3),
        ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 3),
        ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 0),
    ]
    for path, idx in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size, index=idx)
            except Exception:
                continue
    return ImageFont.load_default()


def _draw_icon(draw: ImageDraw.ImageDraw, tag: str, cx: int, cy: int, color: str) -> None:
    """Draw clean geometric vector icons so they render crisply on any OS without emoji font issues."""
    if tag == "WEATHER":
        # Sun + cloud
        draw.ellipse((cx - 88, cy - 82, cx + 10, cy + 16), fill="#fde047")
        draw.rounded_rectangle((cx - 55, cy - 12, cx + 92, cy + 56), radius=34, fill="#ffffff")
        draw.ellipse((cx - 25, cy - 48, cx + 55, cy + 32), fill="#ffffff")
    elif tag == "CALENDAR":
        draw.rounded_rectangle((cx - 72, cy - 68, cx + 72, cy + 68), radius=16, outline="#ffffff", width=10)
        draw.rectangle((cx - 72, cy - 68, cx + 72, cy - 26), fill="#ffffff")
        for gx in (-38, 0, 38):
            for gy in (4, 38):
                draw.rounded_rectangle((cx + gx - 10, cy + gy - 10, cx + gx + 10, cy + gy + 10), radius=4, fill=color)
    elif tag == "HOME ON":
        # House roof + lit bulb dot
        draw.polygon([(cx, cy - 78), (cx - 86, cy - 8), (cx + 86, cy - 8)], fill="#ffffff")
        draw.rounded_rectangle((cx - 60, cy - 12, cx + 60, cy + 68), radius=8, fill="#ffffff")
        draw.ellipse((cx - 22, cy + 6, cx + 22, cy + 50), fill="#facc15")
    elif tag == "TOMORROW":
        # Umbrella
        draw.pieslice((cx - 78, cy - 68, cx + 78, cy + 68), start=180, end=360, fill="#ffffff")
        draw.line((cx, cy - 68, cx, cy + 58), fill="#ffffff", width=10)
        draw.arc((cx, cy + 36, cx + 32, cy + 68), start=0, end=180, fill="#ffffff", width=10)
    elif tag == "HOME OFF":
        # Power symbol
        draw.arc((cx - 58, cy - 52, cx + 58, cy + 64), start=300, end=240, fill="#ffffff", width=12)
        draw.line((cx, cy - 72, cx, cy - 4), fill=color, width=14)
    else:
        # AI Spark / Chat bubble
        draw.rounded_rectangle((cx - 78, cy - 58, cx + 78, cy + 42), radius=24, fill="#ffffff")
        draw.polygon([(cx - 32, cy + 38), (cx - 58, cy + 72), (cx + 4, cy + 38)], fill="#ffffff")
        for dx in (-34, 0, 34):
            draw.ellipse((cx + dx - 10, cy - 18, cx + dx + 10, cy + 2), fill="#d95d1e")


def generate_rich_menu_image(output_path: Path | str) -> Path:
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    img = Image.new("RGB", (WIDTH, HEIGHT), "#0f172a")
    draw = ImageDraw.Draw(img)

    font_tag = _load_cjk_font(34)
    font_title = _load_cjk_font(76)
    font_sub = _load_cjk_font(42)

    cols, rows = 3, 2
    gap = 20
    cell_w = (WIDTH - gap * (cols + 1)) // cols
    cell_h = (HEIGHT - gap * (rows + 1)) // rows

    for idx, item in enumerate(RICH_MENU_ACTIONS):
        c = idx % cols
        r = idx // cols
        x0 = gap + c * (cell_w + gap)
        y0 = gap + r * (cell_h + gap)
        x1 = x0 + cell_w
        y1 = y0 + cell_h
        cx = (x0 + x1) // 2

        # Tile background
        draw.rounded_rectangle((x0, y0, x1, y1), radius=34, fill=item["bg"])
        # Top accent stripe
        draw.rounded_rectangle((x0 + 28, y0 + 24, x1 - 28, y0 + 38), radius=7, fill=item["accent"])

        # Pill label
        pill_text = item["tag"]
        tb = draw.textbbox((0, 0), pill_text, font=font_tag)
        pw = tb[2] - tb[0] + 44
        draw.rounded_rectangle(
            (cx - pw // 2, y0 + 70, cx + pw // 2, y0 + 126),
            radius=28,
            fill="#0b1220",
        )
        draw.text((cx, y0 + 98), pill_text, fill=item["accent"], font=font_tag, anchor="mm")

        # Vector icon
        _draw_icon(draw, item["tag"], cx, y0 + 305, item["accent"])

        # Title & subtitle
        draw.text((cx, y0 + 520), item["title"], fill="#ffffff", font=font_title, anchor="mm")
        draw.text((cx, y0 + 625), item["subtitle"], fill="#e2e8f0", font=font_sub, anchor="mm")

    img.save(out, format="PNG", optimize=True)
    return out


def build_rich_menu_definition() -> dict[str, Any]:
    """Return LINE Messaging API JSON payload matching the exact 3x2 visual grid."""
    col_w = WIDTH // 3
    row_h = HEIGHT // 2
    areas: list[dict[str, Any]] = []
    for idx, item in enumerate(RICH_MENU_ACTIONS):
        c = idx % 3
        r = idx // 3
        areas.append(
            {
                "bounds": {
                    "x": c * col_w,
                    "y": r * row_h,
                    "width": col_w if c < 2 else (WIDTH - 2 * col_w),
                    "height": row_h if r == 0 else (HEIGHT - row_h),
                },
                "action": {
                    "type": "message",
                    "label": item["title"],
                    "text": item["text"],
                },
            }
        )

    return {
        "size": {"width": WIDTH, "height": HEIGHT},
        "selected": True,
        "name": "SmartWeatherHome_Menu_v1",
        "chatBarText": "點此開啟功能選單 ▼",
        "areas": areas,
    }
