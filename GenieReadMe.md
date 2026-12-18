# === [README 1/3] START ===
# Genie 個人生活總管與 AI 智慧助理系統

Genie 是一款專為個人生活與工作管理打造的全端 AI 智慧助理（香港繁體中文介面），採用 **Flask + Google Sheets + Gemini (`google-genai`) + Groq 備援** 雙模型無縫容錯架構，支援手機 PWA（iOS Safari / Android Chrome WebAPK 獨立安裝）與電腦雙主題自適應排版。

---

## 一、 核心架構與技術規範

1. **AI 雙引擎容錯機制**：
   - **主模型**：使用最新官方 `google-genai` SDK，啟動時動態探索可用 Gemini 模型清單，並設定 **12 秒嚴格超時保護**。
   - **自動降級備援**：若遇超時、配額上限（429）或服務異常，自動無縫切換至 **Groq (`llama-3.3-70b-versatile`)**，確保對話與記帳解析永不中斷。
   - **時區標準**：全系統時間統一鎖定 `Asia/Hong_Kong`（HKT），日期格式標準化為 `YYYY-MM-DD`。
2. **安全防護與獨立存取**：
   - 所有 `/api/*` 介面均受 `APP_PIN` 密碼保護（支援網址參數 `?pin=...` 與瀏覽器 `localStorage` 自動記憶）。
   - 支援手機 PWA 獨立安裝（內建 `/sw.js` Service Worker、`192x192` 與 `512x512` 雙尺寸 `any` / `maskable` 琥珀金星芒 PNG 圖示及 `apple-touch-icon.png`）。
3. **零 AI 極速指令與快取優化**：
   - 常用查詢（`diet` / `進度分析`、`body` / `查體脂`、`expense` / `查消費`、`skin` / `查護膚`、`存貨` / `inventory`、指定日期營養查詢、列號查詢/修改/刪除）**完全不消耗 AI 額度**，直接從 Google Sheets 記憶體快取即時運算回傳。

---

## 二、 檔案結構與模組分工

| 檔案名稱 | 模組分段 | 核心職責說明 |
| :--- | :--- | :--- |
| **`main.py`** | `PART 1/9` – `PART 9/9` | Flask 主程式、雙模型 API 引擎、Google Sheets 快取、Record 記帳/飲食/醫療/護膚/庫存解析、主畫面 UI 與 PWA 路由 |
| **`proj_module.py`** | `PROJ_MODULE 1/5` – `5/5` | 獨立專案工作區 (`📂 Proj`)、三層記憶（Core 長期背景 + 黃色星標重點 + 最近對話）、專屬 Gemini 連結直達與 `chat_logs` 持久化 |
| **`todo_module.py`** | `TODO_MODULE 1/6` – `6/6` | 待辦事項 (`📌 To-Do`) 分頁標籤、拖曳排序 (`⋮⋮`)、完成狀態切換與對話式新增/查詢/刪除指令 |
| **`tag_module.py`** | `TAG_MODULE 1/4` – `4/4` | Record 模式 `🧰 Tools` 動態快捷標籤抽屜與雲端自訂標籤管理 |
| **`requirements.txt`** | 單檔 | Python 套件相依清單（`flask`、`gspread`、`google-auth`、`google-genai`、`groq`、`pytz`、`Pillow` 等） |
# === [README 1/3] END ===

# === [README 2/3] START ===
## 三、 介面佈局與四大模式說明

### 1. 頂部固定導航列（4 鍵精簡設計）
畫面頂部固定顯示 4 個主模式分頁鍵，第二排專案膠囊列平時自動隱藏以保持版面清爽：
- **`📝 Record`（日常紀錄與查詢）**：
  - 支援文字與單據/食物照片多模態辨識，自動拆解並歸類至 Google Sheets 五大分頁：**`intake`（飲食營養）**、**`accounting`（記帳收支，統一 `$00.00` 格式）**、**`medical record`（體重/體脂/健康指標）**、**`skincare`（護膚紀錄）**、**`Inventory`（6 欄分牌子庫存進出）**。
  - **雙層預覽確認機制**：AI 解析後先顯示編號預覽草稿，支援直接回覆修改（如「改 2 單價 53.1」、「刪 1」、「八達通」），確認回覆 **`ok` / `確認`** 才寫入雲端；回覆 **`取消`** 則放棄草稿。
  - **存貨餘數查詢（`📦 Stock` / `存貨`）**：依品項與牌子雙層統計最新結餘，**自動隱藏所有結餘 `<= 0` 的牌子；若某品項下所有牌子結餘均為 `0`，整個品項標題與細項皆自動隱藏不顯示**。
  - **動態 `🧰 Tools` 抽屜**：一鍵觸發 `📊 進度分析`、`⚖️ Body`、`💰 Expense`、`🧴 Skin`、`📦 Stock` 及自訂快捷標籤。
- **`💬 Chat`（一般智慧對話）**：
  - 結合個人五大分頁即時數據摘要與聯網搜尋（觸發關鍵字自動啟用 Google Search），支援日常問答、翻譯、寫作與生活規劃。
- **`📌 To-Do`（待辦清單工作台）**：
  - 支援自訂分頁標籤、卡片上下拖曳排序、一鍵勾選完成/編輯/刪除，亦可直接透過對話指令管理待辦事項。
- **`📂 Proj`（獨立專案工作區）**：
  - **按需展開膠囊列**：點擊頂部 `📂 Proj` 後，下方才展開 `➕ Project` 與各個自訂專案膠囊標籤（如 Diet、Skin 等）。
  - **專案五聯工具列**：支援 **`✨ Gemini`**（自動複製 Core 與星標重點並跳轉專屬綁定網址）、**`🧠 Core`**（設定專案長期規則與專屬 Gemini 連結）、**`🧹 Clear`**（一鍵清除非星標對話，保留 Core 與 ⭐ 重點）、**`📁 Close`**（隱藏分頁）與 **`🗑️ Delete`**（徹底刪除專案）。
# === [README 2/3] END ===

# === [README 3/3] START ===
## 四、 Google Sheets 分頁欄位規格

系統自動讀取並寫入同一個 Google Spreadsheet 內的以下工作表（大小寫不敏感）：

| 工作表名稱 | 欄位結構（由左至右） | 用途說明 |
| :--- | :--- | :--- |
| **`intake`** | `日期` \| `時間` \| `食物/飲品` \| `份量` \| `蛋白質(g)` \| `鐵質(mg)` \| `卡路里(kcal)` | 每日飲食與飲水攝取紀錄 |
| **`accounting`** | `日期` \| `類別` \| `項目` \| `數量` \| `單價` \| `總額` \| `付款方式` \| `備註` | 日常消費與收支記帳（`$00.00`） |
| **`medical record`** | `日期` \| `體重(kg)` \| `體脂(%)` \| `骨骼肌` \| `備註` | 身體數據與醫療健康紀錄 |
| **`skincare`** | `日期` \| `時段` \| `產品/步驟` \| `膚況備註` | 早晚護膚流程與皮膚狀態 |
| **`Inventory`** | `日期` \| `品項` \| `牌子` \| `變動數量` \| `單位` \| `備註` | 6 欄分牌子庫存進出（入庫為正數、消耗為負數） |
| **`targets`** | `蛋白質目標` \| `鐵質目標` \| `水分目標` \| `熱量目標` | 每日營養攝取個人目標基準 |
| **`chat_logs`** | `ProjectID` \| `Project名` \| `Core與URL` \| `角色` \| `訊息內容` \| `時間` | 儲存專案清單、Core 記憶 (`||URL||`)、星標狀態與對話紀錄 |
| **`todos`** | `ID` \| `分頁` \| `內容` \| `狀態` \| `排序` \| `更新時間` | 儲存 To-Do 分頁與待辦事項順序 |

---

## 五、 環境變數與 Render 部署設定

在 Render（或本機 `.env`）設定以下環境變數即可啟動：

- `APP_PIN`：登入驗證 PIN 密碼
- `GOOGLE_SHEET_ID`：Google Sheets 試算表 ID
- `GOOGLE_CREDENTIALS_JSON`：Google Service Account 金鑰 JSON 完整字串（需將該 Service Account 電郵加入試算表「編輯者」）
- `GEMINI_API_KEY`：Google AI Studio Gemini API 金鑰
- `GROQ_API_KEY`：Groq API 金鑰（作為 Gemini 超時/限流備援）

### 啟動指令（Render Start Command）
```bash
gunicorn main:app --bind 0.0.0.0:\$PORT --workers 1 --threads 8 --timeout 120
```

---

## 六、 手機桌面 App（PWA）安裝步驟

1. **Android（Chrome 瀏覽器）**：
   - 使用原生 **Chrome** 打開 `https://你的網域/app?pin=你的密碼`。
   - 等待頁面載入完成（`/sw.js` 自動註冊），點擊右上角 **`⋮`** -> **`加到主畫面`** -> 選擇 **`安裝`**，即可安裝帶有琥珀金星芒圖示的獨立 Android WebAPK。
2. **iOS（Safari 瀏覽器）**：
   - 使用 **Safari** 打開 `https://你的網域/app?pin=你的密碼`。
   - 點擊底部 **`分享`** 圖示 -> **`加入主畫面`**，即會套用 `180x180` 高清 `apple-touch-icon` 圖示。
# === [README 3/3] END ===


# === [README 4/4] START ===
## 七、 AI 協作開發規範（修改程式碼必守鐵律）

1. **嚴格分段輸出原則**：
   - 任何程式碼修改或生成若超過 40–50 行，必須按模組切分為完整獨立的區塊（例如 `PART X/9`、`PROJ_MODULE X/5`、`TODO_MODULE X/6`、`TAG_MODULE X/4`）。
   - 每個區塊必須包含明確的 `# === [模組名 X/Y] START ===` 與 `# === [模組名 X/Y] END ===` 標記，以及第一行單句中文功能備註，**嚴禁使用「...省略...」或只輸出局部 diff**，確保可直接整段覆蓋。
2. **零轉義安全規範（Zero-Escape Safety）**：
   - `main.py` 內嵌的所有前端 JavaScript 必須使用 Python Raw String（`r"""..."""`），防止反斜線或正規表達式遭二次轉義。
   - 外部模組的前端 JS（`PROJ_JS`、`TODO_JS`、`TAG_JS`）必須透過 `window.eval(json.dumps(...))` 安全注入。
3. **跨模組相依與變數命名鐵律**：
   - `main.py` 的 `HTML_HEAD` 由 `HTML_CSS_BASE + HTML_CSS_MODAL_PC + HTML_BODY` 拼裝而成；`HTML_JS_1` 由 `HTML_JS_1A + HTML_JS_1B + HTML_JS_1C + HTML_JS_1D1 + HTML_JS_1E` 拼裝而成，修改時不可遺漏任何子變數。
   - 後端 `main.py` 的 `/app` 路由與三大 Blueprint（`todo_bp`、`tag_bp`、`proj_bp`）統一註冊於 `PART 8B/9`。

---

## 八、 全專案模組索引速查表

### 1. 主程式 `main.py`（共 9 大模組）

| 模組標記 | 核心職責與包含函式 |
| :--- | :--- |
| **`PART 1/9`** | 套件匯入、環境變數載入、PIN 驗證 (`check_pin`)、時間與格式輔助 |
| **`PART 2/9`** | Google Sheets 連線、記憶體快取 (`preload` / `invalidate_sheet_cache`)、大小寫不敏感工作表取得 (`get_ws_ci`) |
| **`PART 3/9`** | Gemini (`google-genai`) 動態模型探索與 12 秒超時控制、Groq (`llama-3.3-70b-versatile`) 自動降級備援 (`call_gemini_smart`) |
| **`PART 4A/9` – `4C/9`** | 多模態圖片封裝 (`_b64_to_part`)、五大分頁個人數據摘要 (`build_sheets_context`)、Chat/Project 路由轉發 (`handle_consultant_mode`) |
| **`PART 5A/9` – `5A4/9`** | 零 AI 查詢引擎：`Inventory` 6 欄分牌子結餘（自動隱藏 `<= 0` 與全零品項）、營養缺口進度 (`handle_daily_analysis`)、體脂/開支/護膚/列號範圍查詢與修改刪除 |
| **`PART 5B1/9` – `5B2/9`** | Record 模式主入口 (`process_message`)、指定日期營養查詢攔截、雙層預覽草稿修改與寫入 (`commit_pending_to_sheets`) |
| **`PART 6A/9` – `6C/9`** | `HTML_CSS_BASE`（含 `apple-touch-icon` 與 `manifest.json` 連結）、`HTML_CSS_MODAL_PC`（彈窗與手機白底/電腦深色雙主題）、`HTML_BODY`（頂部 4 鍵與彈窗骨架） |
| **`PART 7A/9` – `7E/9`** | 前端 JS 核心：`1A`（狀態與工具）、`1B`（訊息氣泡與圖片上傳）、`1C`（頂部 4 鍵與按需展開 `📂 Proj` 膠囊）、`1D1`（送出訊息與專案管理）、`1E`（To-Do 載入與 `/sw.js` 註冊） |
| **`PART 8A/9` – `8B/9`** | `build_genie_png()` 琥珀金星芒圖示生成器、`/app` 主頁、`/sw.js`、`/manifest.json`、`/icon-192.png`、`/icon-512.png` 與三大 Blueprint 註冊 |
| **`PART 9/9`** | Flask 應用啟動入口 (`if __name__ == "__main__":`) |

### 2. 獨立功能模組

| 檔案與分段 | 核心職責與對應 API |
| :--- | :--- |
| **`proj_module.py`** (`1/5` – `5/5`) | `chat_logs` 讀寫 (`load_cloud_projects`)、三層記憶聯網問答 (`handle_project_chat`)、專案建改刪與 Core/星標/清除 API (`/api/new_proj`、`/api/rename_proj`、`/api/delete_proj`、`/api/proj_core`、`/api/proj_star`、`/api/proj_clear`) 及前端 `PROJ_JS` |
| **`todo_module.py`** (`1/6` – `6/6`) | `todos` 分頁讀寫、對話式新增/查詢/刪除 (`handle_todo_chat`)、To-Do 清單排序與狀態切換 API (`/api/todos`、`/api/todo_add`、`/api/todo_toggle`、`/api/todo_edit`、`/api/todo_del`、`/api/todo_reorder`) 及前端 `TODO_JS` |
| **`tag_module.py`** (`1/4` – `4/4`) | Record 動態工具箱標籤讀寫 API (`/api/tags`、`/api/tag_add`、`/api/tag_del`) 及前端 `TAG_JS` |
# === [README 4/4] END ===


