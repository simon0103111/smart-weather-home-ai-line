# 隨身硬碟攜帶版操作手冊｜自架 VM 智慧生活與模擬家居 × AI & LINE 推播系統

全部會點到的按鈕都已經統一整理在 **`00_點這裡一鍵啟動\`** 裡面了，不用再到處找檔案一個一個開！

---

## 🚀 平常操作只要打開 `00_點這裡一鍵啟動\`

裡面只有 4 個超清楚的按鈕：

1. **`01_一鍵全自動啟動_網頁+免費內網穿透.bat`**（最常用！點一次搞定「Ubuntu 虛擬機 ＋ 網頁與 API ＋ LINE 推播」三大核心）
   * **強制經由 VirtualBox Ubuntu 22.04 虛擬機運行**：若電腦尚未安裝 VirtualBox 會自動安裝；首次會自動將 665 MB 官方 Ubuntu OVA 匯入隨身硬碟並掛載 `seed.iso` 完成全自動裝機（nginx + Gunicorn + Flask + ffmpeg + cloudflared）。
   * 啟動後自動透過 SSH 同步最新程式碼至 VM，本機瀏覽器開啟 **`http://127.0.0.1:8080`**（轉發至 VM `:80`，若他機 `8080` 被占用會自動改用 `8088` → `18088`），同時在 VM 內部自動啟動 Cloudflare HTTPS 通道並同步 LINE Webhook URL，並存成 `目前公開網址_點我複製.txt`。
2. **`02_一鍵停止所有背景服務.bat`**
   * 要拔除隨身硬碟前雙擊一下，安全關閉 Windows 防休眠並以 ACPI 安全關機 Ubuntu 虛擬機。
3. **`03_一鍵建立或開啟Ubuntu虛擬機(F槽).bat`**
   * 與 `01` 統一採用全自動 Ubuntu 22.04 虛擬機流程（帳號／密碼：`ubuntu`／`ubuntu`，本機對應網址 **`http://127.0.0.1:8080`**）。
   * 之後插到任何學校電腦（不管變成 `E:\`、`F:\`、`G:\`）：直接雙擊它就自動掛載隨身硬碟裡的虛擬機並開機！
4. **`04_一鍵測試全部API連線.bat`**
   * 一鍵確認中央氣象署、環境部、高科大 IAI (`Furen-std`) 與 LINE Bot (`鹿益發-顧問`) 連線狀態。

---

## 📁 其他資料夾說明
* **`01_專案程式碼/`**：完整 Python Flask + Waitress + APScheduler + SQLite 原始碼與預裝離線套件庫（`wheels/`）。
* **`02_Wokwi模擬智慧家居/`**：`sketch.ino`、`diagram.json`、`libraries.txt`（貼到 https://wokwi.com/ 即可與你的公開 HTTPS 網址同步亮燈、轉動冷氣葉片、顯示 OLED）。
* **`03_虛擬機與部署工具/`**：VirtualBox 安裝檔、Ubuntu 22.04 `.ova`、自動裝機光碟 `seed.iso`、免安裝 `cloudflared.exe` 與 VM 映像檔存放區。
* **`04_期末報告與企劃文件/`**：期末報告 8 頁簡報 PDF、可編輯 HTML、專題總清單與討論精華。
