# 📅 Google 日曆 ＋ iPhone 行事曆 ＋ 備忘錄連動｜手把手設定與測試指南

這份指南帶你 **0 元免費完成**「Google Cloud OAuth2（你申請一次，全部好友都能點按鈕授權）」＋「ngrok 免費固定網址（手機隨時測也不用重填 Google 後台）」＋「iPhone 實測行事曆與備忘錄」。

> 💡 **快速先測免申請**：如果你等不及申請 Google 憑證，現在直接雙擊 `01_啟動行事曆連動測試(電腦+手機).bat`，把畫面給的公開網址傳到手機 LINE 用 **Safari** 打開，點 **「🍎 一鍵匯入至 iPhone 行事曆 (.ics)」** 就已經能立刻把 5 筆測試行程加進你的 iPhone 內建行事曆！

---

## 步驟一：註冊 ngrok 免費固定 1 個網域（約 2 分鐘，0 元）

有了這組免費靜態網域，以後就算電腦重開，手機測試網址和 Google OAuth 回調網址**永遠固定不變**：

1. 前往 [ngrok 官網註冊頁](https://dashboard.ngrok.com/signup)（可用 Google 帳號一鍵登入，**完全免費、免填信用卡**）。
2. 進到左側選單 **Your Authtoken**，複製你的 `Authtoken`（一長串文字）。
3. 進到左側選單 **Domains**（或 Cloud Edge → Domains）→ 點 **+ New Domain**，免費方案會送你 **1 個永久靜態網域**（例如 `xxxxx.ngrok-free.app`），把它複製下來。
4. 用記事本打開本資料夾的 `.env`，填入那兩行並存檔：
   ```text
   NGROK_AUTHTOKEN="貼上你的_Authtoken"
   NGROK_DOMAIN="貼上你的_xxxxx.ngrok-free.app"
   ```
   *(之後執行 `01_啟動行事曆連動測試(電腦+手機).bat`，系統會自動下載免安裝 `ngrok.exe` 並永遠固定使用 `https://你的網域`！)*

---

## 步驟二：申請 Google Cloud Calendar OAuth2 憑證（你申請這一次，所有好友都能用・約 3 分鐘，0 元）

1. 前往 [Google Cloud Console](https://console.cloud.google.com/)（用你的 Gmail 登入）。
2. 點左上角建立一個新專案（例如 `SmartWeatherCalendar`）。
3. 左側選單 → **API 和服務 → 程式庫** → 搜尋 **`Google Calendar API`** → 點進去按 **「啟用」**。
4. 左側選單 → **Google Auth Platform（或 OAuth 同意畫面）**：
   - 使用者類型選 **外部（External）**。
   - App 名稱填：`智慧生活小管家`，聯絡 Email 填你的 Gmail，一路按下一步儲存。
   - **資料存取權（Scopes）**：點新增範圍，勾選 **`.../auth/calendar.events`** 與 `userinfo.email`。
   - **目標對象（Audience / Test Users）**：先在 **測試使用者** 加入你自己的 Gmail（以及要測試的好友 Gmail，免費測試上限 **100 位**；之後切成「發布應用程式」則不需事先加名單）。
5. 左側選單 → **用戶端（Credentials / 建立憑證）→ OAuth 用戶端 ID**：
   - 應用程式類型選：**網頁應用程式（Web application）**。
   - **已授權的重新導向 URI（非常重要！）** 點「+ 新增 URI」並貼入這兩行：
     - 本機測試用：`http://127.0.0.1:8090/auth/google/callback`
     - 手機公開網址用：`https://你的ngrok固定網域/auth/google/callback`
   - 按建立後，把畫面跳出的 **用戶端編號（Client ID）** 與 **用戶端密碼（Client Secret）** 貼進本資料夾的 `.env`：
     ```text
     GOOGLE_CLIENT_ID="貼上_xxxx.apps.googleusercontent.com"
     GOOGLE_CLIENT_SECRET="貼上_GOCSPX-xxxx"
     ```

---

## 步驟三：用你的 iPhone 實際測試 3 大目標！

雙擊 `01_啟動行事曆連動測試(電腦+手機).bat`，把終端機出現的 `https://...` 網址傳到你的手機 LINE（**記得點右下角用 Safari 開啟**）：

1. **🍎 測試 Apple iPhone 內建行事曆**：
   - 直接點 **`📲 一鍵匯入至 iPhone 行事曆 (.ics)`**。
   - iPhone 會馬上跳出原生預覽清單，點右上角 **「加入全部」**，打開手機「行事曆」App 就會看到全部 5 筆測試行程（含 10 分鐘前提醒與每日重複）！
   - 想測長期自動同步，改點 **`🔄 長期自動訂閱 (webcal://)`**，之後在網頁新增或刪除行程，iPhone 行事曆就會自動跟進更新。
2. **📆 測試 Google 日曆自動授權寫入**：
   - 點 **`🔐 Google 帳號授權登入`** → 選你的 Gmail → 若出現未驗證提示點 **「進階 → 前往網站（安全檢查）」→「允許」**。
   - 自動跳回測試頁並顯示 `✅ 已授權` 後，點 **`🚀 一鍵自動寫入 Google 日曆`**，打開手機 Google 日曆 App 就會立刻看到 5 筆測試行程（如果 iPhone「設定 → 行事曆 → 帳號」已綁定該 Gmail，Apple 行事曆也會一起同步顯示！）。
3. **📝 測試寫入 iPhone 內建「備忘錄」或「提醒事項」（Apple 捷徑 30 秒設定）**：
   - 在測試網頁點 **`📋 複製 iPhone 捷徑專用網址`**（格式為 `https://你的網址/api/ios-notes.json`）。
   - 打開 iPhone 內建的 **「捷徑（Shortcuts）」App** → 點右上角 **`＋`** 新增捷徑，依序加這 3 個動作：
     1. **`取得 URL 內容`**（把剛剛複製的網址貼進去）
     2. **`從輸入取得字典值`**（鍵輸入 `plain_text`）
     3. **`製作備忘錄`**（或改選 **`加入新的提醒事項`**，內容選上一步的「字典值」）
   - 按一下 ▶ 執行！你馬上就會看到那 5 筆測試行程文字直接被建成一篇新的 **iPhone 內建「備忘錄」**！

---

## 步驟四：測完要關閉測試程式
雙擊 `02_停止測試程式.bat` 即可乾淨關閉背景伺服器與穿透通道。
