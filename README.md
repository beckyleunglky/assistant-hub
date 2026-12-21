# ✨ Genie & 🏢 Ops 雙系統智能生活與行政總管 (Assistant Hub)

將個人生活資料庫（**Genie**）與商業行政總管（**Ops**）整合於單一 Flask 服務中，採用高度模組化設計，共用核心引擎與 UI 元件（亦為即將加入的第 3 個投資量化系統預留完整共用底座），同時維持各系統資料庫（Google Sheets / Google Calendar）與 PIN 驗證 100% 獨立隔離。支援手機 PWA 原生桌面安裝（Android / iOS）與全系統自動跟隨裝置所在時區。

---

## 📂 專案檔案結構

```text
assistant_hub/
├── app.py                # Flask 總入口，掛載 /genie 與 /ops 雙藍圖及健康檢查
├── shared_core.py        # 共用雙 GAS 試算表快取引擎 + 多模型 AI 自動備援中心 (支援圖片 Vision 識別)
├── record_module.py      # 【共用】智慧一句寫入、📷 單據拍照/圖片識別、無捲軸自動撐高預覽、無前綴精準查詢、小標題修改彈窗
├── inventory_module.py   # 【共用】庫存結餘自動加減計算、最新現有存貨總結（查詢優先精準報數）與前端庫存總覽小卡
├── todo_module.py        # 【共用】分頁式 To-Do 待辦模組（樂觀更新秒回、單格極速寫入、分頁籤切換、編輯與刪除）
├── notes_module.py       # 【共用】頂部分頁膠囊式主題筆記（主題改名、置頂重點獨立複製/儲存、單條筆記複製/編輯/刪除、AI 結構化全部複製）
├── cal_module.py         # 【共用】Google Calendar 日程模組（手機自適應月曆網格 / 週視圖切換、全天事件、新增與刪除）
├── genie_app.py          # ✨ Genie (/genie/app) — 深藍金色星星主題
├── ops_app.py            # 🏢 Ops (/ops/app) — 翡翠綠主題
├── requirements.txt      # Python 依賴套件 (Flask, Gunicorn, Requests 等)
└── README.md             # 專案說明文件
```

---

## 🌟 核心架構與功能亮點

* **📷 單據拍照與圖片識別 (`shared_core.py` + `record_module.py`)**：
  * Record 頁面內建「📷 單據」按鈕，支援手機直接拍照或相簿選圖，前端自動壓縮後送交 Gemini Vision 辨識日期、商戶、商品明細、數量與金額並拆解預覽。
  * 查詢結果與解析預覽框支援**無捲軸自動按內容撐高**，直接輸出重點答案（無多餘開場前綴）。
* **📂 分頁膠囊式主題筆記 (`notes_module.py`)**：
  * 採用頂部橫向膠囊分頁切換主題（與 To-Do 一致），支援**主題改名**、**置頂重點獨立複製與自動撐高編輯**、**專屬 Gemini 對話連結一鍵跳轉**。
  * 條列筆記採用**日期與內容左右分欄拍齊**，每條支援獨立複製、修改與刪除；右上角提供 **「📋 複製全部 (AI)」** 一鍵整理為 AI 可讀結構化格式。
* **📦 獨立共用庫存結餘引擎 (`inventory_module.py`)**：
  * 寫入入庫或消耗時自動抓取付費/物品最新結餘加減寫入最後一欄；提問庫存數量時直接回覆最新剩餘總數；點選 `📦 庫存` 標籤自動展開現有庫存總覽小卡。
* **🌍 全系統自動跟隨裝置所在時區 & ⚡ 極速樂觀更新**：
  * To-Do、日曆（Calendar）、飲食記錄與 AI 查詢自動偵測手機或電腦當地時區（`Intl.DateTimeFormat`）。
  * To-Do 採用前端樂觀更新搭配後端單格寫入（`update_cell`），勾選、新增、編輯（內容 / 時間 / 跨分頁搬移）與刪除均為即時反應。
* **📱 原生 PWA 獨立 App 安裝**：內建 `/sw.js` Service Worker 與純 Python 動態生成 192x192 PNG 圖示（`/icon.png`），桌面顯示純粹名稱 **Genie** 與 **Ops**。

---

## 📱 雙系統分頁總覽

### 1. ✨ Genie (`/genie/app`)
* **📝 Record**：`accounting`（記帳，支援數量/單價/總金額雙向互算）、`intake`（飲食）、`Inventory`（庫存自動結餘）、`medical record`（健康）、`skincare`（護膚）、`tags`、📷 單據識別。
* **📌 To-Do**：`to-do` 分頁待辦（分頁籤、`+ 新分頁`、✏️ 編輯修改、✅ 勾選沉底）。
* **📂 Notes**：`notes` 分頁主題筆記（5 欄：`NoteID` | `主題名稱` | `置頂重點` | `Gemini連結` | `筆記內容`）。

### 2. 🏢 Ops (`/ops/app`)
* **📌 To-Do（預設開啟）**：`to-do` 分頁待辦（相容 `LIST` / `List` 欄位）。
* **📝 Record**：`Maintenance`（維修）、`Purchasing`（採購，支援數量/單價/總金額雙向計算）、`Inventory`（庫存自動結餘）、`Tags`、📷 單據識別。
* **📅 Cal**：讀寫專屬 Google 日曆（`Ops`），支援手機自適應 **「月曆網格 / 週視圖」** 切換、全天事件與時段活動新增/刪除。
* **📂 Notes**：`notes` 分頁主題筆記（5 欄：`NoteID` | `主題名稱` | `置頂重點` | `Gemini連結` | `筆記內容`）。

---

## ⚙️ Render 部署環境變數設定

| 變數名稱 | 說明 |
| :--- | :--- |
| `GENIE_GAS_URL` | Genie 試算表對應的 Google Apps Script Web App 網址 |
| `GENIE_PIN` | Genie 系統登入 PIN 碼（留空則免密碼） |
| `OPS_GAS_URL` | Ops 試算表對應的 Google Apps Script Web App 網址 |
| `OPS_PIN` | Ops 系統登入 PIN 碼（留空則免密碼） |
| `GEMINI_API_KEY` | Google Gemini API 金鑰（主力解析與單據 Vision 識別引擎） |
| `GROQ_API_KEY` | Groq API 金鑰（第一備援引擎，可選） |
| `OPENROUTER_API_KEY` | OpenRouter API 金鑰（第二備援引擎，可選） |

* **Build Command**: `pip install -r requirements.txt`
* **Start Command**: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 60`
