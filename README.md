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
├── hub_common.py         # 【共用】PIN fail-closed 驗證 + rate limit、紀錄 ID、錯誤訊息淨化
├── hub_config.py         # 【共用】設定預設值（保底）+ 各系統 Hub_Config 工作表覆寫
├── proj_module.py        # ⚠️ 未使用／legacy：未有註冊入任何藍圖，保留作參考，唔好依賴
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
* **🔀 跨系統入帳**：Genie `accounting` 入面屬於公司預付類別（預設 `公司預付`／`預付`／`墊支`／`company prepaid`／`prepaid`）嘅紀錄，會 cross-post 去 Ops `Purchasing`。類別清單同目標工作表可經 `Hub_Config` 調整（見下）。

### 3. 📊 Quant (`/quant/app`) — 美股、黃金與期權量化系統
對接專屬 Google Sheet（`US_Stock_Option_Tracker`，字典協議）及自動化排程 Cron API：
* **📈 市場觀察（4 次分頁）**：
  * **大市走勢**：`SPY` / `QQQ` 即時報價與 `RSI / MA20 / MA50 / MA200` 技術指標、同日單一 Bubble 卡片（自動帶入開市前與收市實質指數價格、綠/紅漲跌幅、1D 即日與 `30D波段` 預測覆盤）。
  * **金價走勢**：黃金期貨 `GC=F` 即時報價與預測覆盤紀錄。
  * **重要日曆 (`Catalyst_Calendar`)**：支援 **「🌐 Online 同步日曆」** 自動抓取觀察股財報日（Yahoo Finance）與未來 30 日 FOMC / CPI / NFP 宏觀日程，自動納入開市前預測與收市後覆盤考量。
  * **觀察股清單 (`Watchlist`)**：管理追蹤標的與即時報價刷新。
* **💰 實倉 (`Real_Trades`) & 📄 模擬倉 (`Paper_Trades`)**：
  * 支援正股（`STOCK`）與期權（`OPTION`：`CALL/PUT`、行使價、到期日）15 欄成交流水，內建 **Futu 富途** 與 **Firstrade ($0 佣)** 自動手續費計算。
* **📂 研究筆記基地（橫向膠囊合一）**：
  * **🧠 閉環規則 (`System_Rules`)**：獨立四框編輯器，隨時檢視與微調 `PRE_RULES`（開市前準則）、`POST_RULES`（收市覆盤準則）、`GLOBAL_LESSON_1D` 與 `GLOBAL_LESSON_30D`（Apply For All 全域遞歸累積鐵律，收市後自動融合新舊教訓）。
  * **📈 個股獨立觀察與研究工作區**：每隻觀察股獨立分頁膠囊，互不混雜，內含即時報價、專屬對話記憶（支援 `🔇 總結` 與清空對話）、該股專屬預測覆盤列表（推演與覆盤只經 Cron 觸發，UI 唔設手動推演按鈕）。
  * **📝 主題筆記 (`notes`)**：與 Genie / Ops 一致的分頁膠囊式主題筆記。
* **⏰ 自動化排程 API（支援 `cron-job.org`，Quant 推演／覆盤 cron-only，唔設手動按鈕）**：
  * 驗證只接受 header `X-Cron-Secret: <CRON_SECRET>`，**唔好**將 secret 放喺 URL query（會留喺 log／瀏覽紀錄）。
  * 開市前推演：`GET /quant/api/cron/pre`（逢美東週一自動加跑 30D 波段展望）
  * 收市後覆盤：`GET /quant/api/cron/post`（自動核對 1D 與到期 30D 表現，融合更新全域累積鐵律）
  * 30D 結算：`GET /quant/api/cron/settle`
  * `curl` 範例：`curl -H "X-Cron-Secret: <CRON_SECRET>" https://<your-host>/quant/api/cron/pre`
  * `cron-job.org` 設定：URL 填上面路徑，喺 Headers 加 `X-Cron-Secret`，值填 `CRON_SECRET`。
---

## ⚙️ Render 部署環境變數設定

| 變數名稱 | 必填 | 說明 |
| :--- | :---: | :--- |
| `GENIE_GAS_URL` | ✅ | Genie 試算表對應的 Google Apps Script Web App 網址 |
| `GENIE_PIN` | ✅ | Genie 登入 PIN。**必填、fail-closed**：未設定時系統回 503 暫停開放，唔會免密碼入 |
| `OPS_GAS_URL` | ✅ | Ops 試算表對應的 Google Apps Script Web App 網址 |
| `OPS_PIN` | ✅ | Ops 登入 PIN。**必填、fail-closed**：未設定時回 503 |
| `QUANT_GAS_URL` | ✅ | Quant (`US_Stock_Option_Tracker`) 試算表對應的 GAS Web App 網址 |
| `QUANT_GAS_SECRET` | ✅ | Quant GAS API 金鑰（舊名 `GAS_API_SECRET` 亦可）。**無預設值**，必須由環境變數設定；如曾經外洩／寫入文件，請即刻喺 GAS 端 rotate 新金鑰 |
| `QUANT_PIN` | ✅ | Quant 登入 PIN。**必填、fail-closed**：未設定時回 503 |
| `CRON_SECRET` | ✅（用 Cron 時） | `cron-job.org` 呼叫 `/quant/api/cron/<mode>` 嘅驗證密鑰，只經 `X-Cron-Secret` header 傳送；未設定時 Cron endpoint fail-closed 回 503 |
| `GEMINI_API_KEY` | ✅（用 AI／Vision 時） | Google Gemini API 金鑰，Vision 單據識別只經 Gemini |
| `GROQ_API_KEY` | 可選 | Groq API 金鑰（文字 AI 第一備援引擎） |
| `OPENROUTER_API_KEY` | 可選 | OpenRouter API 金鑰（文字 AI 第二備援引擎） |
| `GEMINI_MODEL` | 可選 | 預設 `gemini-3.5-flash-lite`；舊型號會自動 remap 並喺 log 警告 |
| `GROQ_MODEL` | 可選 | 預設 `llama-3.3-70b-versatile` |
| `OPENROUTER_MODEL` | 可選 | 預設 `mistralai/mistral-5-flash`；舊型號會自動 remap 並喺 log 警告 |
| `PORT` | 可選 | 本地／平台注入嘅 port，預設 `10000` |

> ⚠️ 所有 PIN、secret、API key 只放喺 Render 環境變數，唔好寫入 code、README 或 commit 入 repo。`.env` 已被 `.gitignore` 忽略。

---

## 🛠️ Hub_Config 設定覆寫

* 預設值喺 `hub_config.py` 嘅 `DEFAULT_CONFIG`（保底），唔使改 code 都行得。
* 每個系統嘅試算表可加一張 `Hub_Config` 工作表，格式係逐行 `key | value`（value 可以係 JSON），有嘅 key 會覆寫預設值；冇呢張表、讀唔到或格式錯，一律靜靜用返預設值，唔會令系統起唔到。
* 可覆寫項目包括：`prepaid_categories`（邊啲 Genie 類別算公司預付、要 cross-post 去 Ops `Purchasing`）、`category_aliases`（類別別名對照）、`amount_categories`／`inventory_categories`、`sheets`（各系統工作表名）、`crosspost_target_sheet`（預設 `Purchasing`）、`todo_archive_after_days`（預設 30 日自動封存已完成 To-Do）。

---

## 🚀 部署步驟（Render）

1. 喺 Render 建立 Web Service，連接 repo。
2. **Build Command**: `pip install -r requirements.txt`
3. **Start Command**: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 60`
4. 喺 Environment 逐個填上面表格嘅變數，特別係三個 PIN、`QUANT_GAS_SECRET` 同 `CRON_SECRET`——未填 PIN 嘅系統會 fail-closed 回 503，呢個係預期行為，唔係壞咗。
5. Deploy 後開 `https://<your-host>/healthz` 確認三個 GAS 同 AI 都係 `true`（只顯示有冇設定，唔會顯示任何值）。
6. 喺 `cron-job.org` 建立排程：URL 分別指去 `/quant/api/cron/pre`、`/quant/api/cron/post`（需要時加 `/settle`），Headers 加 `X-Cron-Secret: <CRON_SECRET>`，按美股開市／收市時間設定。Quant 推演同覆盤只經 Cron 觸發，UI 唔設手動推演按鈕。
7. 如要調整預付類別、工作表名等，喺對應試算表加／改 `Hub_Config` 工作表即可，唔使重新部署。

---

## 📌 其他說明

* `proj_module.py` 係**未使用／legacy** 檔案：冇註冊入任何藍圖，`app.py` 亦冇 import。保留只作歷史參考，新功能唔好依賴佢；要清理可以成個檔案刪除，唔影響三個系統。
* 請求大小上限 12 MB（俾手機影單據相用）；圖片再經 `shared_core` 嘅大小／格式檢查先送去 Vision。
