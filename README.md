# 網際網路設計實習期末報告｜自架 VM 智慧生活與模擬家居 × AI & LINE 個人化推播系統

> **國立高雄科技大學「網際網路設計實習」期末專題完整專案與部署手冊**  
> 本儲存庫為公開展示與同組共享儲存庫（Public Repository，已嚴格排除真實金鑰、資料庫與私人檔案），完整收錄後端程式、一鍵啟動腳本、Wokwi ESP32 模擬電路、Ubuntu VM 部署設定、零基礎原理手冊與期末簡報（PDF / PPTX / HTML）。

---

## ✨ 系統核心特色總覽

1. **🌤️ 即時氣象、36 小時三時段趨勢與環境部 PM2.5**
   - 串接氣象署 `F-C0032-001`（36 小時 3 時段溫度／降雨機率＋雨具指數）與環境部 `aqx_p_432`（全台空氣品質測站），內建 Open-Meteo 雙重備援。
   - 啟動即抓取並每小時背景快取更新，兼顧速度與 API 額度節省。
2. **🎙️ 多模態 AI 助理（自由聊天 ＋ 即時連網搜尋 ＋ 語音辨識 ＋ GPS 定位 ＋ 多輪記憶）**
   - 串接高科大 IAI Hub：`Furen-std`（主模型，附 `Furen-omni` 備援）支援自然語言意圖解析、**自由聊天多輪對話（10 分鐘記憶）**與**資料接地（Grounding）防幻覺建議**。
   - **本地 AI 連上網（免費零金鑰即時連網搜尋）**：透過 `services/web_search_service.py` 整合 Google News 台灣繁體新聞 RSS、繁中維基百科 API 與關鍵字過濾 Bing RSS；當提問含「上網查／最新／新聞／連假／匯率／票價」或勾選強制連網時，由 Ubuntu VM 即時抓回最新網路摘要交給 `Furen-std` 整理並附上參考來源。
   - **LINE 語音輸入**：下載 LINE M4A 語音檔 → `ffmpeg` 降噪正規化轉 16kHz 單聲道 WAV → 高科大 `Asr`（Whisper）轉繁體中文指令。
   - **GPS 位置資訊**：依經緯度以 Haversine 球面距離配對最近環境部測站，附一鍵 Postback 存為個人預設地點。
3. **📅 確定性時間解析、重複行事曆與貪睡延後**
   - 混合式解析：將相對時間加減（如「30 分鐘後出門，10 分鐘前提醒」）、凌晨 `12:40` 防呆、修改最新提醒（「提早 10 分鐘」）與重複規則（`daily` 每天／`weekly` 每週）交由 Python 確定性運算，避免 LLM 算數錯誤。
   - 到點推播與行程卡片皆內建 **`[💤 延後10分]`** 與 **`[🗑️ 刪除]`** Postback 互動鈕；重複行程觸發後自動排好下一次時間。
4. **🏠 每人獨立智慧客廳、個人化溫控門檻與 Wokwi ESP32 雙模擬**
   - 4 項家電：`客廳電燈 (GPIO2)`、`冷氣 (GPIO4 + Servo)`、`空氣清淨機 (GPIO16)`、`除濕機 (GPIO17)`。
   - **每人獨立設定到家／出門家電自動門檻**：好友 A 可設 `26°C` 到家自動開冷氣、好友 B 可設 `27°C`，亦可單獨設定 PM2.5／降雨門檻、到家自動開燈與「出門高溫自動開冷氣（`0`＝全關）」；可透過 LINE 口語（`到家26度開冷氣`、`出門32度開冷氣`）、個人專頁 `/my` 自行設定，管理員也能於 `/admin` 查看與代改所有好友的數值。
   - 資料庫 `user_devices` 表實現**每位好友獨立房間**（互不干擾），管理員本人操作則同步鏡像至公開展示房與 Wokwi 電路。
5. **🔒 嚴格多人隱私隔離、管理員總控台與 200 則官方額度計量**
   - **個人專屬頁 (`/my?token=...`)**：採用 `itsdangerous` 加密簽章 Magic-Link，每位好友只能檢視與操作**自己的**天氣測站、晨報時間（可設 `06:00` / `07:00` / `OFF`）、異常警示開關、個人行事曆與私人智慧客廳。
   - **公共行事曆僅管理員可見**：一般訪客開啟 `/` 看不到公共行事曆，直接存取 `/api/events` 一律回傳 `401 Unauthorized`。
   - **管理員總控台 (`/admin`)**：本機直連 (`127.0.0.1`) 免密，外部手機／學校連線須輸入 `ADMIN_PASSWORD` 登入；可管理全體好友設定並一鍵發 LINE 確認通知，並直接串接 **LINE 官方免費額度 API**（`/v2/bot/message/quota` ＋ `consumption`）即時監控 `已用 / 200 則`。
6. **📱 手機／電腦自動偵測響應式排版（RWD）**
   - `static/device.js` 自動偵測螢幕寬度、觸控指標與 LINE 內建瀏覽器，手機端自動套用 44px 觸控按鈕、單欄表單、橫向 36 小時預報列與 2×2 卡片操作格線。
7. **🛡️ 24/7 長時間穩定運行與熱重載**
   - Windows 防休眠（`SetThreadExecutionState`，允許關螢幕省電但主機不斷線）。
   - `run_hot_reload.py` 檔案異動語法檢查後自動平滑重載 `app.py`（不中斷公開網址）。
   - **每日凌晨 04:00 零斷線保養**（清理記憶體與過大 Log，不換網址）＋ **每 5 分鐘通道健康監控（Watchdog）**（連續 2 次斷線才自動重連 Cloudflare 並重設 LINE Webhook）。

---

## 🏗️ 系統架構圖

```mermaid
flowchart LR
  subgraph Client["前端互動與模擬裝置端 (手機/電腦 RWD)"]
    MY["👤 個人專頁 /my?token="]
    ADM["👑 管理員總控台 /admin"]
    ROOM["🏠 實景客廳 /room?token="]
    WOKWI["⚡ Wokwi ESP32 模擬器"]
  end

  subgraph Server["自架伺服器 (Ubuntu 22.04 VM / Windows 可攜式主機)"]
    WEB["Waitress / nginx + Gunicorn<br/>Flask Web API & 權限隔離"]
    SVC["核心服務層 (services/*.py)<br/>AI / ffmpeg+Asr / 氣象 / GPS / 家居 / LINE"]
    DB["APScheduler 排程 + SQLite (app.db)<br/>subscribers / events / user_devices / settings / push_logs"]
    CF["cloudflared HTTPS Tunnel (HTTP/2)<br/>熱重載守護 + 04:00 保養 + 5 分鐘自癒"]
    WEB --> SVC --> DB
    CF <--> WEB
  end

  subgraph Cloud["雲端與開放資料 API"]
    OD["氣象署 CWA (F-C0032-001)<br/>環境部 MOENV (aqx_p_432)"]
    AI["高科大 IAI Hub<br/>Furen-std / Furen-omni / Asr"]
    LINE["LINE Messaging API<br/>Webhook / Reply / Push / Multicast / Quota"]
    PHONE["📱 多位好友手機 LINE App"]
    LINE <--> PHONE
  end

  Client <--> CF
  SVC <--> OD
  SVC <--> AI
  CF <--> LINE
```

---

## 📁 專案目錄結構

```text
SmartWeatherHome_Portable/
├── README.md                                  # 本完整使用與部署手冊
├── .gitignore                                 # 安全忽略規則（排除 .env、SQLite、大型執行檔與 seed.iso）
├── 00_點這裡一鍵啟動/
│   ├── 01_一鍵全自動啟動_網頁+免費內網穿透.bat   # Windows 一鍵啟動（熱重載 + Cloudflare + 自動同步 Webhook）
│   ├── 02_一鍵停止所有背景服務.bat               # 一鍵乾淨關閉背景伺服器與穿透通道
│   ├── 03_一鍵建立或開啟Ubuntu虛擬機(F槽).bat     # 自動匯入 Ubuntu 22.04 OVA 與 seed.iso
│   ├── 04_一鍵測試全部API連線.bat                # 一鍵檢測所有外部 API 金鑰是否有效
│   └── scripts/                               # 對應 PowerShell 腳本 (launch_all / stop_all / smart_vm / test_all_apis)
├── 01_專案程式碼/
│   ├── app.py                                 # Flask 主程式、LINE Webhook、分權路由與 REST API
│   ├── config.py                              # 環境變數讀取、台灣 22 縣市正規化與預設參數
│   ├── db.py                                  # SQLite 資料層（含自動遷移、原子領取與分戶隔離）
│   ├── run_hot_reload.py                      # Windows 熱重載、防休眠、04:00 保養與通道監控守護程式
│   ├── requirements.txt                       # Python 套件清單
│   ├── .env.example                           # 環境變數設定範本（部署時請複製為 .env）
│   ├── 測試API連線.py                           # API 連線快速診斷腳本
│   ├── services/
│   │   ├── ai_service.py                      # 高科大 AI 意圖解析、接地建議、ffmpeg+Asr 語音辨識、5 分鐘記憶
│   │   ├── weather_service.py                 # 氣象署 36h、環境部 PM2.5、Haversine 最近測站、Open-Meteo 備援
│   │   ├── line_service.py                    # HMAC 驗簽、Flex/Quick Reply/Postback、Multicast、官方額度查詢
│   │   ├── home_service.py                    # 4 台智慧家電門檻聯動（支援個人隔離房與展示房鏡像）
│   │   ├── scheduler_service.py               # 每人晨報排程、重複提醒、極端警報、04:00 保養、5 分鐘通道自癒
│   │   └── rich_menu_builder.py               # Pillow 自動繪製 2500×1686 六宮格圖文選單
│   ├── templates/
│   │   ├── index.html                         # 公開操作首頁（公共行事曆僅管理員可見）
│   │   ├── my_portal.html                     # 個人加密 Magic-Link 專屬頁（/my?token=...）
│   │   ├── room.html                          # 全螢幕動態智慧客廳模擬器（支援公開／個人模式）
│   │   ├── admin.html                         # 管理員總控台（全體好友管理 + 200 則官方額度儀表板）
│   │   └── admin_login.html                   # 外部裝置管理員密碼登入頁
│   ├── static/
│   │   ├── style.css                          # 全站樣式＋手機/電腦響應式 RWD 規則
│   │   ├── app.js                             # 首頁互動邏輯
│   │   └── device.js                          # 自動偵測手機／電腦裝置切換工具
│   └── tests/
│       ├── test_core.py                       # 核心服務單元測試（時間運算、重複提醒、記憶、警報、家電）
│       └── test_flask_e2e.py                  # Flask 端對端測試（權限隔離、401/403、個人專頁、額度 API）
├── 02_Wokwi模擬智慧家居/
│   ├── sketch.ino                             # ESP32 韌體（輪詢 /api/home/status 驅動 LED/Servo/OLED）
│   ├── diagram.json                           # Wokwi 電路接線圖
│   ├── libraries.txt                          # Arduino 相依套件
│   └── Wokwi操作教學.txt                       # Wokwi 模擬器操作步驟
├── 03_虛擬機與部署工具/
│   ├── vm_deploy/                             # Ubuntu 22.04 自動部署腳本、nginx 設定與 systemd service
│   └── VM映像檔放這裡/說明_*.txt                # VirtualBox 設定說明
└── 04_期末報告與企劃文件/
    ├── 01_專題實作總清單.txt
    ├── 02_提供給AI生成程式_需求填寫表.txt
    └── 網際網路設計報告/
        ├── 00_專題企劃與討論精華.md
        ├── report_slides.html                 # 10 頁簡報原始網頁
        ├── 智慧生活與模擬家居_AI_LINE推播系統_期末報告.pdf
        └── 智慧生活與模擬家居_AI_LINE推播系統_期末報告.pptx
```

---

## 🚀 快速開始與部署教學

### 步驟 1：建立 `.env` 環境變數檔（必要）
複製 `01_專案程式碼/.env.example` 並重新命名為 `01_專案程式碼/.env`，填入你的真實金鑰（**切勿將 `.env` 提交至 Git**）：

| 變數名稱 | 說明 | 取得來源 |
|---|---|---|
| `LINE_CHANNEL_ACCESS_TOKEN` | LINE Bot 長期存取權杖 | [LINE Developers Console](https://developers.line.biz/console/) → Messaging API |
| `LINE_CHANNEL_SECRET` | Webhook HMAC-SHA256 驗簽密鑰 | LINE Developers Console → Basic settings |
| `LINE_USER_ID` | 管理員主帳號 LINE User ID | LINE Developers Console → Basic settings |
| `AI_API_BASE_URL` | 高科大 IAI Hub 端點 | 預設 `https://www.iai.nkust.edu.tw/aihub/v1` |
| `AI_API_KEY` | 高科大 IAI Hub API Key | 高科大 IAI Hub 平台 |
| `AI_MODEL_NAME` | 主文字模型 | 預設 `Furen-std`（CP 值最高） |
| `AI_FALLBACK_MODEL` | 備援文字模型 | 預設 `Furen-omni` |
| `CWA_API_KEY` | 中央氣象署開放資料授權碼 | [氣象資料開放平臺](https://opendata.cwa.gov.tw/) |
| `MOENV_API_KEY` | 環境部空品開放資料金鑰 | [環境資料開放平臺](https://data.moenv.gov.tw/) |
| `ADMIN_PASSWORD` | 外部手機／電腦登入 `/admin` 密碼 | 預設 `nkust2026`（建議自訂強密碼） |
| `FLASK_SECRET_KEY` | Session 與 Magic-Link 簽章密鑰 | 建議改為任意長亂數字串 |
| `FLASK_PORT` | 本機監聽埠號 | 預設 `8080`（VM NAT `127.0.0.1:8080 → VM:80`，若他機被占用自動改用 `8088`/`18088`） |

---

### 步驟 2A：Windows 本機／可攜式環境啟動

1. **安裝 Python 3.10+ 套件**：
   ```powershell
   cd 01_專案程式碼
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. **安裝外部小工具（供語音轉檔與免費 HTTPS 穿透）**：
   - **ffmpeg**（LINE 語音辨識必備）：`winget install Gyan.FFmpeg.Essentials`（或放入 `03_虛擬機與部署工具/安裝檔放這裡/ffmpeg.exe`）。
   - **cloudflared**（免費內網穿透）：`winget install Cloudflare.cloudflared`（或放入 `03_虛擬機與部署工具/安裝檔放這裡/cloudflared.exe`）。
3. **一鍵啟動**：
   - 雙擊 `00_點這裡一鍵啟動/01_一鍵全自動啟動_網頁+免費內網穿透.bat`
   - 系統會自動：啟動 `run_hot_reload.py`（防休眠 + Waitress）→ 建立 Cloudflare HTTPS 通道 → 自動同步 LINE Webhook URL → 打開管理網頁。
   - 若要停止背景服務，雙擊 `00_點這裡一鍵啟動/02_一鍵停止所有背景服務.bat`。

---

### 步驟 2B：Ubuntu 22.04 Server VM 標準部署

1. 在 VirtualBox 建立 Ubuntu 22.04 LTS（2 vCPU / 2 GB RAM / 20 GB），設定雙網卡：
   - **網卡 1**：NAT（對外連線開放資料、高科大 AI 與 LINE API）
   - **網卡 2**：橋接介面卡（取得教室區網 IP 供瀏覽器存取）
2. 進 VM 後安裝系統相依工具（含語音轉檔必備的 `ffmpeg`）：
   ```bash
   sudo apt update && sudo apt install -y python3-venv python3-pip nginx ffmpeg curl
   ```
3. 執行自動化部署腳本：
   ```bash
   bash 03_虛擬機與部署工具/vm_deploy/setup_vm.sh
   ```
   （自動建立 venv、寫入 `nginx_smart_home.conf` 反向代理 `:80 → :8000` 與 `smart-home-web.service` 開機常駐。）

---

## 📱 LINE 互動指令與 200 則額度對照表

### 常用自然語言／語音／按鈕指令
- **天氣與空品**：`今天天氣`、`明天天氣`、`台北要帶傘嗎`、`PM2.5`、先問「台中天氣」再追問 `那明天呢？`
- **語音直接說**：按住 LINE 麥克風直接說任何查天氣、建提醒或控制家電指令
- **GPS 定位**：點左下角「`＋ → 位置資訊`」或點 Quick Reply「📍 傳送定位」自動找最近測站
- **單次／提前／重複行事曆**：
  - `30分鐘後要出門，10分鐘前提醒`
  - `每天晚上10點提醒我吃藥` ／ `每週一早上8點提醒開會`
  - `幫我把提醒提早10分鐘` ／ `取消剛剛的提醒`
  - `行程`（顯示附 `[💤 延後10分]`、`[🗑️ 刪除]` 按鈕的互動卡片）
- **個人設定**：`我的設定`（取得專屬 `/my?token=...` 網頁連結）、`每天早上7點推播`、`每天早上8點半台北報天氣`、`關閉晨報`、`關閉異常警報`／`開啟異常警報`
- **智慧家居**：`我到家了`、`我出門了`、`開冷氣`、`關冷氣`、`開燈`、`關燈`、`開清淨機`、`開除濕機`

### LINE 免費額度（每月 200 則 Push）對照表

| 功能項目 | 使用的 LINE API | 是否消耗 200 則額度 |
|---|---|:---:|
| 點擊六宮格圖文選單、Quick Reply、Postback 按鈕（延後／刪除／設地點） | Reply API | ✅ **完全免費（無限）** |
| 打字、傳語音、傳 GPS 定位查天氣／建行事曆／改個人設定／控家電 | Reply API | ✅ **完全免費（無限）** |
| 新好友加入自動歡迎訊息 | Reply API | ✅ **完全免費（無限）** |
| 每人每日專屬時間早安晨報推播 | Push API | ⚠️ 扣 1 則／人／日 |
| 行事曆時間到主動提醒 | Push API | ⚠️ 扣 1 則／筆 |
| 極端天候（PM2.5 ≥ 54 或降雨 ≥ 70%）主動警示 | Push API | ⚠️ 最多扣 1 則／人／日 |
| 管理員總控台按「確認通知／測推／全體群發」 | Push / Multicast | ⚠️ 扣 1 則／對象 |
| 管理員查詢本月剩餘額度（`/v2/bot/message/quota`） | Quota API | ✅ **完全免費（不扣）** |

---

## 🌐 網頁分權與主要 API 一覽

| 路由 | 存取權限 | 用途說明 |
|---|---|---|
| `GET /` | 公開（公共行事曆僅管理員可見） | 公開氣象看板、展示用模擬客廳；非管理員顯示個人專屬頁指引 |
| `GET /my?token=...` | 個人加密簽章權杖 | 每位好友獨立個人操作中心（天氣、私人家電、晨報設定、個人行事曆、AI 指令） |
| `GET /room` / `GET /room?token=...` | 公開展示房 ／ 個人專屬房 | 全螢幕動畫智慧客廳模擬器（支援點選家電直接開關） |
| `GET /admin` / `/admin/login` | 本機免密 ／ 外部需密碼 | 管理員總控台：全體好友設定與確認推播、**個別好友獨立行程表檢視／新增／修改／刪除**、200 則官方額度監控、稽核日誌 |
| `GET /health` | 公開 | 健康檢查、排程器狀態、目前公開網址與 Webhook 同步狀態 |
| `GET /api/weather` | 公開（可帶 `?token=`） | 即時氣象、36h 三時段、PM2.5 與可選 AI 建議 |
| `GET /api/home/status` / `POST /api/home/control` | 公開展示房 ／ 帶 `token` 為個人房 | 家電狀態查詢（相容 Wokwi ESP32 JSON 格式）與開關控制 |
| `GET/POST /api/my/prefs`, `/api/my/events` | 個人權杖 (`403` 防護) | 讀寫個人設定、個人重複行事曆與延後 10 分鐘 |
| `GET/POST/DELETE /api/events*` | **嚴格管理員限定 (`401`)** | 公共與全體行事曆管理 |
| `GET/POST /api/admin/subscribers/<user_id>/events` | **嚴格管理員限定 (`401`)** | 管理員單獨檢視並幫指定好友新增個別／重複行事曆 |
| `GET /api/admin/overview`, `/api/admin/quota` | **嚴格管理員限定 (`401`)** | 全體好友、行事曆、稽核日誌與 LINE 官方 200 則額度同步 |
| `POST /callback` | LINE `X-Line-Signature` 驗簽 | LINE Webhook 入口（Text / Audio / Location / Postback / Follow） |

---

## ⚡ Wokwi ESP32 模擬智慧家居設定

1. 前往 [Wokwi ESP32](https://wokwi.com/projects/new/esp32)。
2. 依序貼上 `02_Wokwi模擬智慧家居/` 內的 `sketch.ino`、`diagram.json` 與 `libraries.txt`。
3. 將 `sketch.ino` 內的 `SERVER_URL` 改為你的公開 HTTPS 網址（`https://xxxx.trycloudflare.com/api/home/status`），按 ▶ 啟動模擬即可每 2 秒同步：
   - `GPIO 2` 黃燈：客廳電燈
   - `GPIO 4` 藍燈 ＋ 伺服馬達：冷氣空調（溫度 ≥ 28°C 自動開）
   - `GPIO 16` 綠燈：空氣清淨機（PM2.5 ≥ 35 自動開）
   - `GPIO 17` 橘燈：除濕機（降雨機率 ≥ 60% 自動開）
   - `SSD1306 OLED`：同步顯示城市、溫度、降雨率、PM2.5 與 4 裝置狀態。

---

## 🧪 自動化測試與除錯備忘

執行全部 17 項單元與端對端整合測試（測試強制隔離暫存資料庫，絕不汙染正式 `data/app.db`）：
```powershell
cd 01_專案程式碼
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### 常見問題與實戰排錯紀錄
- **Windows 無法綁定埠 `8000` (`WinError 10013`)**：Windows Hyper-V/WSL 常將 `8000` 列為系統排除埠；本專案於 Ubuntu VM 內部以 nginx `:80 → Gunicorn :8000` 運行，Windows 主機對外轉發則預設使用常見的 **`8080`**（`http://127.0.0.1:8080`），若換到其他電腦遇到 `8080` 被占用會自動退回 `8088` → `18088`。
- **LINE 語音辨識報錯或辨識出亂字**：LINE 語音為 M4A (AAC)，高科大 `Asr` 不直接吃 M4A，且過長 Prompt 會引發短錄音幻覺；程式已內建 `ffmpeg` 降噪轉 16kHz WAV ＋ 精簡 4 字 `繁體中文` Prompt，請確認電腦已安裝 `ffmpeg`。
- **LINE 內網穿透網址剛開機同步失敗**：`trycloudflare.com` DNS 傳播需約 8～12 秒，`line_service.sync_webhook_endpoint()` 已內建自動重試迴圈，並於 `launch_all.ps1` 提供 `localhost.run` SSH 免費備援。
- **長時間掛機省電**：程式啟動時已自動啟用防休眠（`ES_SYSTEM_REQUIRED`），建議直接關閉螢幕電源讓主機背景運行（筆電開整天約 NT$ 1～1.5 元）。
