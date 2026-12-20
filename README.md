# ✨ Genie & 🏢 Ops 雙系統智能生活與行政總管 (Assistant Hub)

將個人生活資料庫（**Genie**）與商業行政總管（**Ops**）整合於單一 Flask 服務中，採用高度模組化設計，共用核心引擎與 UI 元件，同時維持兩邊資料庫（Google Sheets / Google Calendar）與 PIN 驗證 100% 獨立隔離。支援手機 PWA 原生桌面安裝（Android / iOS）與全系統自動跟隨裝置所在時區。

---

## 📂 專案檔案結構

```text
assistant_hub/
├── app.py                # Flask 總入口，掛載 /genie 與 /ops 雙藍圖及健康檢查
├── shared_core.py        # 共用雙 GAS 試算表快取引擎 + 多模型 AI 自動備援中心 (Gemini / Groq / OpenRouter)
├── record_module.py      # 【共用】智慧一句輸入（自動分流寫入 vs 查詢過往數據）、小標題修改彈窗、數量單價總金額互算
├── inventory_module.py   # 【共用】庫存結餘自動加減計算、最新現有存貨總結（查詢優先精準報數）與前端庫存總覽小卡
├── todo_module.py        # 【共用】分頁式 To-Do 待辦模組（樂觀更新秒回、單格極速寫入、分頁籤切換、編輯與刪除）
├── notes_module.py       # 【共用】摺疊式主題筆記本 + 置頂核心備忘 + 專屬 Gemini 對話連結一鍵跳轉
├── cal_module.py         # 【共用】Google Calendar 日程模組（手機自適應月曆網格 / 週視圖切換、全天事件、新增與刪除）
├── genie_app.py          # ✨ Genie 個人生活總管 (/genie/app) — 深藍金色星星主題
├── ops_app.py            # 🏢 Ops 商業行政總管 (/ops/app) — 翡翠綠主題
├── requirements.txt      # Python 依賴套件 (Flask, Gunicorn, Requests 等)
└── README.md             # 專案說明文件
```

---

## 🌟 核心架構與今日重點升級

* **🌍 全系統自動跟隨裝置所在時區**：To-Do、日曆（Calendar）、飲食記錄與 AI 查詢自動偵測手機或電腦瀏覽器當地時區（`Intl.DateTimeFormat`），出外旅遊切換時區無需手動調整設定。
* **📦 獨立共用庫存結餘引擎 (`inventory_module.py`)**：
  * **寫入自動加減**：新增入庫或領用消耗時，自動抓取該物品（Genie 按 `項目 + 牌子`；Ops 按 `項目 + 位置`）最新結餘並加減寫入最後一欄。
  * **查詢精準報數**：提問庫存數量時自動彙整「最新現有庫存結餘總表」，直接回覆每樣物品最新剩餘總數，不重複列出歷史流水帳。
  * **介面總覽小卡**：在 Record 頁面點選 `📦 庫存` 篩選標籤時，頂部自動展開現有庫存總覽小卡。
* **⚡ 極速操作與並行載入**：
  * To-Do 採用前端樂觀更新（Optimistic UI）搭配後端單格更新（`update_cell`），勾選、新增、編輯（內容 / 時間 / 跨分頁搬移）與刪除均為即時反應。
  * Ops 儀表板採用 `ThreadPoolExecutor` 雙執行緒並行讀取試算表與 Google 日曆，同步速度翻倍。
* **📱 原生 PWA 桌面安裝支援**：內建 `/sw.js` Service Worker 與純 Python 動態生成 192x192 PNG 圖示（`/icon.png`），可於 Android Chrome 與 iOS Safari 安裝為全螢幕獨立 App。

---

## 📱 雙系統功能總覽

### 1. ✨ Genie 個人生活總管 (`/genie/app`)
* **📝 Record（記帳與生活資料庫）**：連接 `accounting`（記帳，支援數量/單價/總金額雙向互算）、`intake`（飲食 5 欄：日期/時間/進食物/份量/單位）、`Inventory`（庫存自動結餘）、`medical record`（健康）、`skincare`（護膚）、`tags`。
* **📌 To-Do（分頁待辦）**：連接 `to-do` 分頁，支援頂部分頁籤、`+ 新分頁`、✏️ 編輯修改與 ✅ 勾選沉底。
* **📂 Notes（摺疊式主題筆記）**：連接 `notes` 分頁（5 欄：`NoteID` | `主題名稱` | `置頂重點` | `Gemini連結` | `筆記內容`），支援預設收合、置頂重點編輯與跳轉專屬 Gemini 對話。

### 2. 🏢 Ops 商業行政總管 (`/ops/app`)
* **📌 To-Do（預設開啟分頁）**：連接 Ops 試算表 `to-do` 分頁（相容 `LIST` / `List` 欄位），與 Genie 共用同一套分頁待辦與編輯體驗。
* **📝 Record（維修、採購與庫存）**：連接 `Maintenance`（維修）、`Purchasing`（採購，支援數量/單價/總金額雙向計算）、`Inventory`（庫存自動結餘）、`Tags`。
* **📅 Cal（Google Calendar 日程）**：直接讀寫專屬 Google 日曆（`Ops`），支援手機自適應 **「月曆網格 / 週視圖」** 切換、全天事件與時段活動新增/刪除。

---

## ⚙️ Render 部署環境變數設定

| 變數名稱 | 說明 |
| :--- | :--- |
| `GENIE_GAS_URL` | Genie 試算表對應的 Google Apps Script Web App 網址 |
| `GENIE_PIN` | Genie 系統登入 PIN 碼（留空則免密碼） |
| `OPS_GAS_URL` | Ops 試算表對應的 Google Apps Script Web App 網址 |
| `OPS_PIN` | Ops 系統登入 PIN 碼（留空則免密碼） |
| `GEMINI_API_KEY` | Google Gemini API 金鑰（主力解析引擎） |
| `GROQ_API_KEY` | Groq API 金鑰（第一備援引擎，可選） |
| `OPENROUTER_API_KEY` | OpenRouter API 金鑰（第二備援引擎，可選） |

* **Build Command**: `pip install -r requirements.txt`
* **Start Command**: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 60`
