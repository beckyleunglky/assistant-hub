# ✨ Genie & 🏢 Ops 雙系統智能生活與行政總管 (Assistant Hub)

將個人生活資料庫（**Genie**）與商業行政總管（**Ops**）整合於單一 Flask 服務中，採用高度模組化設計，共用核心引擎與 UI 元件，同時維持兩邊資料庫（Google Sheets / Google Calendar）與 PIN 驗證 100% 獨立隔離。支援手機 PWA 桌面安裝（Android / iOS）與電腦瀏覽器使用。

---

## 📂 專案檔案結構

```text
assistant_hub/
├── app.py              # Flask 總入口，掛載 /genie 與 /ops 雙藍圖及健康檢查
├── shared_core.py      # 共用雙 GAS 試算表快取引擎 + 多模型 AI 自動備援中心 (Gemini / Groq / OpenRouter)
├── record_module.py    # 【共用】智慧一句輸入（自動分流寫入 vs 查詢過往數據）、小標題修改彈窗、數量單價總金額互算
├── todo_module.py      # 【共用】分頁式 To-Do 待辦模組（分頁籤切換、+ 新分頁、未完成置頂、已完成沉底）
├── notes_module.py     # 【共用】摺疊式主題筆記本 + 置頂核心備忘 + 專屬 Gemini 對話連結一鍵跳轉
├── cal_module.py       # 【共用】Google Calendar 日程模組（支援「月曆網格 / 週視圖」切換、全天事件、新增與刪除）
├── genie_app.py        # ✨ Genie 個人生活總管 (/genie/app) — 深藍金色星星主題
├── ops_app.py          # 🏢 Ops 商業行政總管 (/ops/app) — 翡翠綠主題
├── requirements.txt    # Python 依賴套件 (Flask, Gunicorn, Requests 等)
└── README.md           # 專案說明文件
```

---

## 🌟 雙系統功能總覽

### 1. ✨ Genie 個人生活總管 (`/genie/app`)
* **📝 Record（記帳與生活資料庫）**
  * **同框雙模式**：輸入事件自動拆解多筆紀錄（支援純文字修改後批量寫入）；輸入問句（如「呢個月食咗幾多錢？」、「最近 5 次維他命 B」）自動翻查試算表並直接回覆。
  * **常用字眼 Tag**：按分類摺疊展開，點擊自動填入模板並定位光標至冒號後方，支援介面內新增與刪除 Tag。
  * **獨立欄位編輯與刪除**：點擊任何舊紀錄旁的「編輯」，彈窗自動按類別顯示對應小標題欄位，支援「數量 × 單價 ＝ 總金額」雙向即時互算與一鍵刪除。
  * **連接分頁**：`accounting`（記帳）、`intake`（飲食 5 欄：日期/時間/進食物/份量/單位）、`Inventory`（庫存）、`medical record`（健康）、`skincare`（護膚）、`tags`。
* **📌 To-Do（分頁待辦）**
  * 連接 `to-do` 分頁，支援頂部分頁籤切換與 `+ 新分頁`，未完成事項排上方，已勾選完成自動沉底。
* **📂 Notes（摺疊式主題筆記）**
  * 連接 `notes` 分頁（5 欄：`NoteID` | `主題名稱` | `置頂重點` | `Gemini連結` | `筆記內容`）。
  * 預設全部收合，點擊展開單一主題，可隨時編輯「置頂重點」與貼上「專屬 Gemini 對話網址」，一按即複製筆記或跳轉原生 Gemini App。

### 2. 🏢 Ops 商業行政總管 (`/ops/app`)
* **📌 To-Do（預設開啟分頁）**
  * 連接 Ops 試算表 `to-do` 分頁（相容 `LIST` / `List` 欄位），與 Genie 共用同一套分頁待辦體驗。
* **📝 Record（維修、採購與庫存）**
  * **同框雙模式**：支援一句話拆解寫入多筆維修、採購或庫存變動，或直接提問過往紀錄。
  * **連接分頁**：`Maintenance`（維修）、`Purchasing`（採購，支援數量/單價/總金額雙向計算）、`Inventory`（庫存）、`Tags`。
* **📅 Cal（Google Calendar 日程）**
  * 直接讀寫專屬 Google 日曆（`Ops`），支援 **「月曆網格 / 本週視圖」** 一鍵切換、全天事件（如休假安排）與時段活動新增/刪除。

---

## ⚙️ Render 部署環境變數設定

在 Render Web Service 的 **Environment** 中設定以下變數：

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

---

## 📱 手機安裝為獨立 App (PWA)

1. 使用手機瀏覽器（Android Chrome 或 iOS Safari）分別開啟 `/genie/app` 與 `/ops/app`。
2. 點選瀏覽器選單中的 **「加到主畫面」** 或 **「安裝應用程式」**。
3. 桌面將分別建立 **✨ Genie**（深藍金星圖示）與 **🏢 Ops**（翡翠綠圖示）兩個全螢幕獨立 App。
