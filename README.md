# ✨ Genie · 🏢 Ops · 📊 Quant 三系統智能生活、行政與量化總管 (Assistant Hub)

將個人生活資料庫（**Genie**）、商業行政總管（**Ops**）與美股／黃金／期權量化追蹤系統（**Quant**）整合於單一 Flask 服務中，共用核心 AI 與介面模組，同時維持各系統的 Google Sheets / Google Calendar 資料庫與 PIN 驗證 100% 獨立隔離。支援手機 PWA 原生桌面安裝（Android / iOS）與自動時區適應。

---

## 📂 專案檔案結構

```text
assistant_hub/
├── app.py                # Flask 三系統總入口，掛載 /genie、/ops 與 /quant 藍圖及健康檢查
├── shared_core.py        # 共用試算表快取引擎 + 多模型 AI 自動備援中心 (Gemini 3.5 Flash Lite / Groq / OpenRouter + Vision 圖片識別)
├── record_module.py      # 【共用】智慧一句寫入、📷 即影拍照 / 🖼️ 選圖單據識別、無捲軸自動撐高預覽、無前綴精準查詢、小標題修改彈窗
├── inventory_module.py   # 【共用】庫存結餘自動加減計算、最新現有存貨總結（查詢優先精準報數）與前端庫存總覽小卡
├── todo_module.py        # 【共用】分頁式 To-Do 待辦模組（樂觀更新秒回、單格極速寫入、分頁籤切換、編輯與刪除）
├── notes_module.py       # 【共用】頂部分頁膠囊式主題筆記（同名去重、主題改名、置頂重點獨立複製/儲存、單條複製/編輯/刪除、AI 結構化複製）
├── cal_module.py         # 【共用】Google Calendar 日程模組（手機自適應月曆網格 / 週視圖切換、全天事件、新增與刪除）
├── quant_engine.py       # 【Quant】雙源報價 (Yahoo/Finnhub)、RSI/MA20/MA50/MA200 指標、雙券商手續費、Online 同步日曆、1D/30D 雙軌預測與遞歸累積覆盤閉環
├── genie_app.py          # ✨ Genie (/genie/app) — 深藍金色星星主題
├── ops_app.py            # 🏢 Ops (/ops/app) — 翡翠綠主題
├── quant_app.py          # 📊 Quant (/quant/app) — 電腦端暖焦糖棕 (#9a5b13) × 手機端深午夜藍黑 (#0f172a) 雙主題
├── requirements.txt      # Python 依賴套件 (Flask, Gunicorn, Requests 等)
└── README.md             # 專案說明文件
```

---

## 📱 三大系統功能總覽

### 1. ✨ Genie (`/genie/app`) — 個人生活資料庫
* **📝 Record**：`accounting`（記帳，支援數量/單價/總金額雙向互算）、`intake`（飲食）、`Inventory`（庫存自動結餘）、`medical record`（健康）、`skincare`（護膚）、`tags`、📷 即影拍照 & 🖼️ 選圖單據識別。
* **📌 To-Do**：`to-do` 分頁待辦（樂觀更新、分頁籤、`+ 新分頁`、✏️ 編輯修改、✅ 勾選沉底）。
* **📂 Notes**：`notes` 分頁膠囊式主題筆記。

### 2. 🏢 Ops (`/ops/app`) — 商業行政總管
* **📌 To-Do（預設開啟）**：`to-do` 分頁待辦（相容 `LIST` / `List` 欄位）。
* **📝 Record**：`Maintenance`（維修）、`Purchasing`（採購，支援數量/單價/總金額雙向計算）、`Inventory`（庫存自動結餘）、`Tags`、📷 即影拍照 & 🖼️ 選圖單據識別。
* **📅 Cal**：讀寫專屬 Google 日曆（`Ops`），支援手機自適應 **「月曆網格 / 週視圖」** 切換、全天事件與時段活動新增/刪除。
* **📂 Notes**：`notes` 分頁膠囊式主題筆記。

### 3. 📊 Quant (`/quant/app`) — 美股、黃金與期權量化系統
對接專屬 Google Sheet（`US_Stock_Option_Tracker`，`key=2110` 字典協議）及自動化排程 Cron API：
* **📈 市場觀察（4 次分頁）**：
  * **大市走勢**：`SPY` / `QQQ` 即時報價與 `RSI / MA20 / MA50 / MA200` 技術指標、同日單一 Bubble 卡片（自動帶入開市前與收市實質指數價格、綠/紅漲跌幅、1D 即日與 `30D波段` 預測覆盤）。
  * **金價走勢**：黃金期貨 `GC=F` 即時報價與預測覆盤紀錄。
  * **重要日曆 (`Catalyst_Calendar`)**：支援 **「🌐 Online 同步日曆」** 一鍵自動抓取觀察股財報日（Yahoo Finance）與未來 30 日 FOMC / CPI / NFP 宏觀日程，自動納入開市前預測與收市後覆盤考量。
  * **觀察股清單 (`Watchlist`)**：管理追蹤標的與即時報價刷新。
* **💰 實倉 (`Real_Trades`) & 📄 模擬倉 (`Paper_Trades`)**：
  * 支援正股（`STOCK`）與期權（`OPTION`：`CALL/PUT`、行使價、到期日）15 欄成交流水，內建 **Futu 富途** 與 **Firstrade ($0 佣)** 自動手續費計算。
* **📂 研究筆記基地（橫向膠囊合一）**：
  * **🧠 閉環規則 (`System_Rules`)**：獨立四框編輯器，隨時檢視與微調 `PRE_RULES`（開市前準則）、`POST_RULES`（收市覆盤準則）、`GLOBAL_LESSON_1D` 與 `GLOBAL_LESSON_30D`（Apply For All 全域遞歸累積鐵律，收市後自動融合新舊教訓）。
  * **📈 個股獨立觀察與研究工作區**：每隻觀察股獨立分頁膠囊，互不混雜，內含即時報價、專屬對話記憶（支援 `🔇 總結` 與清空對話）、手動一鍵推演（`+ 推演` / `+ 30D展望`）與該股專屬預測覆盤列表。
  * **📝 主題筆記 (`notes`)**：與 Genie / Ops 一致的分頁膠囊式主題筆記。
* **⏰ 自動化排程 API（支援 `cron-job.org`）**：
  * 開市前推演：`GET /quant/api/cron?secret=<CRON_SECRET>&mode=pre`（逢美東週一自動加跑 30D 波段展望）
  * 收市後覆盤：`GET /quant/api/cron?secret=<CRON_SECRET>&mode=post`（自動核對 1D 與到期 30D 表現，融合更新全域累積鐵律）

---

## ⚙️ Render 部署環境變數設定

| 變數名稱 | 說明 |
| :--- | :--- |
| `GENIE_GAS_URL` | Genie 試算表對應的 Google Apps Script Web App 網址 |
| `GENIE_PIN` | Genie 系統登入 PIN 碼（留空則免密碼） |
| `OPS_GAS_URL` | Ops 試算表對應的 Google Apps Script Web App 網址 |
| `OPS_PIN` | Ops 系統登入 PIN 碼（留空則免密碼） |
| `QUANT_GAS_URL` | Quant (`US_Stock_Option_Tracker`) 試算表對應的 GAS Web App 網址 |
| `QUANT_GAS_SECRET` | Quant GAS API 金鑰（預設 `2110`） |
| `QUANT_PIN` | Quant 系統登入 PIN 碼（留空則免密碼） |
| `CRON_SECRET` | `cron-job.org` 呼叫 `/quant/api/cron` 的驗證密鑰 |
| `GEMINI_API_KEY` | Google Gemini API 金鑰（預設使用 `gemini-3.5-flash-lite`） |
| `GROQ_API_KEY` | Groq API 金鑰（第一備援引擎，可選） |
| `OPENROUTER_API_KEY` | OpenRouter API 金鑰（第二備援引擎，可選） |

* **Build Command**: `pip install -r requirements.txt`
* **Start Command**: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 60`
