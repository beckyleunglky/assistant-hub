# Genie 個人助理系統 — 應用程式規格、雲端運維與 AI 協作總綱（上篇）

## 一、AI 程式碼分段與協作紀律

1. **嚴格短分段輸出**：凡修改或輸出程式碼（含本文件），超過 40-50 行必須按功能拆分為獨立短分段（如 `PART 5A/9`、`TODO_MODULE 1/6`、`TAG_MODULE 1/4`、`PROJ_MODULE 1/5`），每段加上清晰起止標記（`# === [PART X/9] START/END ===`）與一行中文功能備註；修改任何分段必須輸出 **100% 完整獨立逐行版**供直接覆蓋，絕不省略行數。
2. **模組自足與零轉義防呆原則**：
   - 跨分段使用的標準庫（如 `timedelta`）必須在該分段頂部獨立導入，避免依賴前置分段。
   - Python 內嵌前端 `<script>` 字串一律使用 **`r"""..."""` 原生字串（Raw String）**，外部模組 JS（`TODO_JS`、`TAG_JS`、`PROJ_JS`）統一透過 `window.eval(json.dumps(...))` 安全注入，徹底杜絕反斜線或換行符被 Python 轉義而引發瀏覽器 `SyntaxError` 白畫面。
3. **全專案檔案與模組索引**：
   - **`todo_module.py`（獨立 To-Do 多清單前後端藍圖模組 `todo_bp`，共 `1/6` 至 `6/6`）**：
     - `TODO_MODULE 1/6` & `2/6`：中英文星期（`sun`/`星期日`）、`XX號`（小於今日自動順延下月）、`X月X日` 與相對日期規則解析引擎（`_rule_parse_todo`）及 ISO UTC+8 時間標準化（`_norm_todo_dt`）。
     - `TODO_MODULE 3/6`：`to-do` 5 欄 Google Sheets 讀寫（第 5 欄 `LIST`，空值自動向下相容歸入「一般」清單、支援 `__LIST__` 空清單標記）、四層智慧分組排序（當日置頂 → 無日期 → 未來日期 → 已過期 → 已完成沉底）與 AI 備援解析（`parse_todo_items`）。
     - `TODO_MODULE 4/6`：Flask 路由（`/api/todos`、`/api/todo_add`、`/api/todo_edit`、`/api/todo_toggle` 及 `/api/todo_list_manage` 清單新建／改名／刪除）。
     - `TODO_MODULE 5/6`：`TODO_JS_1` 前端多清單標籤列 UI（`gnTodoListBar`、`➕ 新清單`、`✏️` 重新命名、`🗑️` 刪除清單、未完成數量徽章與 `localStorage["butler_cur_todo_list"]` 記憶）。
     - `TODO_MODULE 6/6`：`TODO_JS_2` 四層排序保護、隱形全形空白對齊、同清單內拖曳手柄 `⠿` 上下拉推調序（`localStorage["butler_todo_order_<清單名>"]`）、載入/新增接口覆寫及合併輸出 `TODO_JS`。
   - **`tag_module.py`（獨立快捷工具與分類捷徑藍圖模組 `tag_bp`）**：
     - `TAG_MODULE 1/4`：Google Sheets `tags` 5 欄（`[TagID, Tag名稱, 預設欄位模板, 建立時間, 分類]`，向下兼容舊 4 欄預設歸類「一般」）雲端讀寫與快取失效引擎。
     - `TAG_MODULE 2/4`：Flask 路由（`/api/tags`、`/api/tag_save`、`/api/tag_delete`）。
     - `TAG_MODULE 3/4` & `4/4`：前端獨立 `TAG_JS` 引擎（雲端同步 `localStorage["butler_custom_tags"]`、統一 `🧰 Tools` 多列網格彈窗 `tagModal`、頂部即時搜尋框與分類篩選列 `全部` / `📊 Stat` / 自訂分類...、點擊捷徑自動填入內容並將光標定位於首個冒號 `：` 後方、右上角 `⚙️ 管理` 切換 `➕ 新增捷徑`／修改／刪除模式）。
   - **`proj_module.py`（獨立專案與雙層記憶藍圖模組 `proj_bp`）**：
     - `PROJ_MODULE 1/5` & `2/5`：Google Sheets `chat_logs` 6 欄（`[ProjectID, Project名, Core內容, 角色, 內容, 時間]`）雲端讀寫、多行 CORE 核心設定更新、黃色星星 `⭐` 收藏狀態持久化（`sys | star:1/0`）、Clear 僅清除未加星紀錄（`sys | cleared`）、改名及徹底刪除專案。
     - `PROJ_MODULE 3/5`：三層精簡記憶 AI 對話引擎（第一層 `🧠 Core` 核心設定 → 第二層 `⭐` 黃色星標重點筆記自動去重 → 第三層最近 8 條普通對話上下文，省 Token 兼高速回應）。
     - `PROJ_MODULE 4/5`：Flask 路由（`/api/new_proj`、`/api/proj_core`、`/api/proj_star`、`/api/proj_clear`、`/api/rename_proj`、`/api/delete_proj`）。
     - `PROJ_MODULE 5/5`：前端獨立 `PROJ_JS` 引擎（`🧠 Core` 多行核心設定彈窗、`toggleBubbleStar` 黃色星星切換與氣泡金色邊框、`clearProjectUnstarred` 保留星標與 Core 之局部清空）。


   - **`main.py` 全檔模組索引（`PART 1` 至 `PART 9` 連續無跳號）**：
     - `PART 1/9`：基礎設定、`dotenv` 載入、`GAS_WEBAPP_URL` 試算表轉接引擎（`ThreadPoolExecutor` 並行讀取 ＋ 20 秒 TTL 快取 ＋ 寫入失效）。
     - `PART 2A & 2B/9`：零硬編碼動態模型抓取 ＋ 雙引擎智慧呼叫（Gemini 12 秒超時快切單輪輪詢 ＋ Groq 免費 API `https://groq.com` 動態模型無縫接力備援）。
     - `PART 3/9`：雲端對話資料庫基礎讀寫（`chat_logs` 非同步背景線程寫入與 `build_sheets_context`；專案管理已抽離至 `proj_module.py`）。
     - `PART 4A/4B/4C/9`：Daily Analysis（`timedelta` 獨立導入、ISO UTC+8 轉換與空格/斜線日期標準化 `_norm_d_str`、體重/血紅素動態目標 `_calc_smart_targets`）、`_b64_to_part` 圖片封裝、To Txt 極速 OCR 與 Chat/Project 聯網問答（委託 `proj_module.handle_project_chat`）。
     - `PART 5A/5A1/5A2/5A4/9`（原 `5A3` 已抽離至 `todo_module.py`）：
       - `5A`：Inventory 6 欄（含牌子）分牌子結餘計算與 `[總計：XX]` 雙層統計、日期解析輔助。
       - `5A1`：五大分頁正式寫入 Google Sheets（支援補記指定日期並自動回報 `#列號`）。
       - `5A2`：零 AI 快速查詢（Body / Expense 統一 `$00.00` 兩位小數 / Skin）與近 30 日明細讀取（同步帶出真實 `#列號`，`intake` 自動剔除 Google Sheets 1899 錯誤時間戳欄位，僅傳遞標準化香港日期 `YYYY-MM-DD`）。
       - `5A4`：`#列號` 區間查詢、關鍵字搜尋（`查/找 分頁 關鍵字`，自動剝離 `類別:`/`分類:`/`付款:` 等欄位前綴、查詢前強制失效快取、標準化日期比對、最近 30 條、`$00.00` 金額與垂直對齊排版）及雙向語序修改/刪除已入表紀錄。
     - `PART 5B1/5B2/5C/5D/9`：
       - `5B1`：Record 路由分流、零 AI 快捷與白名單指定日期營養查詢攔截（`_try_direct_date_nutrition`，僅攔截純日期或含明確疑問詞之查詢，不誤攔補記餐飲）、待確認預覽修改上下文。
       - `5B2`：五大分頁結構化解析 Prompt（支援補記過去日期 `YYYY-MM-DD`、強制尊重 `[消費類別 XXX]` 指定分類、統一項目命名去多餘空格如 `巴士38`、Inventory 分離品項與牌子）。
       - `5C`：多模態解析執行（Python 正則強制鎖定 `[消費類別 XXX]` 與「不入庫」防呆）與近 30 日綜合問答（強制輸出 `1. #列號 | YYYY-MM-DD` 香港時區純日期格式、禁用時間戳與 `**` 星號）。
       - `5D`：編號預覽卡片生成（含補記日期標籤 `[MM-DD]`、牌子顯示、`$00.00` 金額格式）與漏填付款方式追問。
     - `PART 6A/6B/6C/9`：全平台自適應雙主題網頁（`Microsoft JhengHei UI` 中英統一字體、`10px` 俐落小圓角防吃字、手機 `100dvh` / `-webkit-fill-available` 貼齊、電腦滑鼠白底黑字 / 手機深色黑底白字、頂部雙列滿版標籤、內嵌無彈窗 To-Do 視圖、`projModal`、`tagModal` 與 `coreModal` 彈窗）。
     - `PART 7A/7B/7C/7D/7E/9`：前端完整 `<script>` 引擎（`7A`、`7B`、`7C`、`7E` 全部使用 `r"""` 原生字串；`7A` 氣泡輕點靜音複製 ＋ 右下角黃色星星 `☆/⭐` 收藏切換；`7B` 簡化開新專案只填名稱；`7C` 全站移除所有 `📋 Copy` 按鈕並精簡各頁底部按鈕；`7D` 以 `window.eval(json.dumps(...))` 安全注入 `TODO_JS` ＋ `TAG_JS` ＋ `PROJ_JS`；`7E` 同步傳遞 To-Do 多清單 `lists` 與 `list_name`）。
     - `PART 8A & 8B/9`：PNG 圖示生成（`/icon.png` 五角星與純白 `/blank.png`）、可 Install App 的純白 PWA Manifest、PIN 驗證、首頁與掛載 `todo_bp`、`tag_bp` 及 `proj_bp` 藍圖。
     - `PART 9/9`：對話主路由 `/api/chat` 與伺服器啟動入口。

## 二、AI 模型與多模態效能紀律

1. **禁用舊版 SDK 與寫死型號**：嚴禁使用 `google-generativeai` 或寫死具體模型版本；統一使用新版 `from google import genai` 與 `types.Part.from_bytes()` 封裝圖片，即時透過 `client.models.list()` 動態過濾 `preview`/`exp`/`image`/`tts`/`audio`/`live` 等模型，優先選用最新穩定版 Flash-Lite / Flash。
2. **12 秒超時快切 ＋ Groq 無縫接力**：Gemini 設定 `http_options={"timeout": 12000}`（12 秒超時）且僅做單輪最多 2 個模型輪詢，避免浪費每日免費 RPD 配額；遇 `429`、`503` 或 `504` 時立即無感切換至 Groq 免費 API（端點 `"https://" + "https://groq.com"`，動態抓取 `70b`/`8b` 文字模型或 `scout`/`vision` 視覺模型）。

---

# Genie 個人助理系統 — 功能規則、UI 視覺規範與部署（下篇）

## 三、四大功能模組與 Google Sheets 數據分流規則（Asia/Hong_Kong）

1. **📝 Record 模式（每次進入預設停留在 Record 頁）**：
   - **補記過去日期**：輸入寫明日期（如 `12月4日 冒險樂園 $20 現金`、`12月14日 午餐 雞翼撈出前一丁, 沙律`）自動換算 `YYYY-MM-DD`，預覽卡片顯示 `[12-04]` 標籤，正式入表寫入該指定日期；無提日期預設今日。
   - **餐飲進食 vs 買食材區分**：出街食飯／即時飲品消費同時寫入 `intake` 與 `accounting`；純買食材／超市貨品（或帶 `[accounting]`）只進 `accounting`；純進食無提價錢只進 `intake`。`accounting` 漏填 `payment` 自動追問付款方式（八達通/Red/TB/Earn more/現金）。
   - **強制指定分類、動態分類與 `$00.00` 金額規範**：凡輸入包含 `[消費類別 XXX]`、`[類別 XXX]`、`[分類 XXX]` 或 `消費類別：XXX`（例如 `[消費類別 CF]`），系統與 AI 均強制 100% 原樣鎖定該指定分類，嚴禁覆蓋為食/衣/住/行；未指定分類時自動歸類並支援自由擴展新分類（如美容、日用品、寵物、禮物等）；項目名稱（`item`）自動去除多餘空格統一格式（如 `巴士38`）；全站所有消費金額統一採用 `$00.00` 兩位小數格式。
   - **編號預覽與已入表紀錄操作（零 AI 消耗）**：
     - 預覽每項帶 `1. 2. 3.` 編號，支援 `改 2 單價 53.1`、`改 1 分類 CF`、`改 1 日期 12月4日`、`刪 1`。
     - 正式入表自動回報 `#列號`；調閱 `intake #100-#110` 或 `查紀錄`；關鍵字搜尋最近 30 條 `查 accounting CF`、`查 accounting 類別:CF`、`找 accounting 巴士`、`查 急凍藍莓`（自動剝離欄位前綴、查詢前自動清除快取、將空格/斜線/ISO 日期統一轉為香港時區 `YYYY-MM-DD` 並按欄位寬度垂直對齊）；雙向語序修改/刪除已入表（支援 `改 accounting #78 $38.5` 或 `accounting #78 改 $38.5`）。
   - **統一香港時區 `1. #列號 | YYYY-MM-DD` 純日期輸出規範**：所有分頁的近 30 日自然語言查詢（如「最近10筆飲食紀錄」）均統一以 `Asia/Hong_Kong`（UTC+8）轉換日期，讀取 `intake` 時自動略過 Google Sheets 易產生時差誤差的時間欄位，回答時一律以 `1. #143 | 2026-12-14 | ...` 格式開頭，僅顯示 `YYYY-MM-DD` 純日期，不顯示時分秒時間戳。
   - **統一 `🧰 Tools` 快捷工具與分類捷徑工作台（整合零 AI 統計 ＋ 雲端自訂捷徑，獨立模組 `tag_module.py`）**：
     - 底部工具列精簡為 3 粒大掣：`🧰 Tools` ｜ `✅ OK` ｜ `🗑️ Del`（已移除多餘 `Copy` 掣）。
     - 點按 `🧰 Tools` 打開多列網格彈窗（`tagModal`），頂部附設**即時搜尋框**與**動態分類篩選列**（`全部`、`📊 Stat`、以及自訂分類如 `交通` / `飲食` / `護膚`）：
       - **`📊 Stat` 五大零 AI 統計**：`🥗 Diet`（今日營養進度與動態目標缺口）、`🩺 Body`（最新身體/驗血指標）、`💸 Expense`（當月動態分類與付款方式加總）、`✨ Skin`（近 7 日護膚＋最後 2 次膚況）、`📦 Stock`（分牌子列出餘數，多牌子品項自動加總顯示 `[總計：XX]`）。
       - **雲端自訂分類捷徑**：對應 Google Sheets `tags` 分頁（5 欄：`[TagID, Tag名稱, 預設欄位模板, 建立時間, 分類]`），點按任何捷徑自動關閉視窗、填入捷徑內容並將光標定位於首個冒號 `：` 後方；點按右上角 `⚙️ 管理` 切換管理模式，提供 `➕ 新增捷徑`、`✏️` 修改與 `🗑️` 刪除（三步簡潔提示：`1/3 捷徑名稱`、`2/3 捷徑分類`、`3/3 捷徑內容`）。
   - **零 AI 白名單指定日期營養統計**：僅當輸入為純日期（如 `12月9日`）或明確包含疑問/統計詞（如 `12月9日的蛋白質`、`尋日食咗咩`）時，於路由頂層直接攔截並由 Python 逐列精準加總，對照 `_calc_smart_targets()` 動態目標（`已攝取 / 應該攝取量`，顯示尚差或 `✅ 已達標`）；其餘帶食物名稱之補記句子自然放行入表。
   - **出入庫與牌子/單位**：`Inventory` 6 欄 `[日期, 項目, 牌子, 出入庫數量, 單位, 剩餘]`，僅明確提「入庫/出庫」才觸發，按 `(項目, 牌子)` 獨立累計結餘，支援包裝乘法換算（`30粒x10` → `+300粒`）並沿用歷史單位。對話僅存 `localStorage["butler_record_recent"]`。

2. **📌 To-Do 多清單（Multi-List）隨手時間軸（獨立模組 `todo_module.py`，對應 Google Sheets `to-do` 5 欄）**：
   - **5 欄結構與向下相容**：`[執行時間(YYYY-MM-DD HH:MM), 事項內容, 狀態(todo/done), 建立時間, LIST]`；舊資料 E 欄（`LIST`）空白者自動歸入預設清單 **`一般`**（不可刪除），新建空清單自動寫入 `__LIST__` 系統標記持久化。
   - **多清單標籤列操作**：標題自動顯示 `📌 To-Do YYYY-MM-DD 星期幾`；下方橫向標籤列（`gnTodoListBar`）顯示所有清單與待辦計數，支援 **`➕ 新清單`**、**`✏️` 重新命名**（批次搬移該清單項目）及 **`🗑️` 刪除清單**（二次確認後軟刪除）。
   - **智能日期與星期解析**：Python 規則引擎優先識別中英文星期（`sun`/`星期日`）、`XX號`（小於今日自動順延至下個月）、`X月X日`、`YYYY-MM-DD` 及相對日期（`今日`/`聽日`/`後日`），自動標準化顯示為 `XX號 星期幾 事項`，複雜語句由 AI 備援換算。
   - **四層智慧排序與獨立拖曳調序**：各清單獨立執行 **當日置頂（暖焦糖高亮）→ 無日期居中（以隱形全形空白前綴對齊有日期項目之標題起點）→ 未來日期（按日期先後順序）→ 已過期（排無日期及未來日期之後）→ 已完成（`done`）沉底** 排列；每條左側拖曳手柄 `⠿` 支援同清單內手動上下調位（`localStorage["butler_todo_order_<清單名>"]` 記憶）；右側 `✏️` 修改，Tick/Untick 透過 `append` 永久保存；上限 60 條。
3. **🖼️ To Txt（ocr）模式**：純過渡極速辨識通道（底部僅保留 `🧹 清空`，輕點氣泡直接靜音複製），不寫入 `chat_logs`，隱藏專案列。
4. **💬 Chat 與自訂 Project（獨立模組 `proj_module.py`）**：
   - **全站移除 `📋 Copy` 掣**：所有氣泡均支援輕點靜音複製（時間戳短暫顯示 `✅ 已複製`）。
   - **黃色星星 `⭐` 收藏重點**：`Chat` 與自訂 `Project` 每個氣泡右下角均附設星標按鈕（未星 `☆` → 點按亮起黃色實心 `⭐` 並為氣泡加上黃色邊框 `#eab308`），即時同步雲端。
   - **自訂 Project 雙層 CORE 記憶與四掣佈局**：
     - 底部 4 粒按鈕：**`🧠 Core`**（開啟多行核心設定視窗，儲存專案背景、規則與長期事實）、**`🧹 Clear`**（僅清空未加星的普通對話，所有黃色星星 `⭐` 訊息與 `🧠 Core` 100% 保留）、**`📁 Close`**（暫時隱藏頂部標籤，保留雲端資料）、**`🗑️ Delete`**（二次確認後徹底刪除成個 Project 及所有雲端紀錄）。
     - AI 每次回答依序載入 **第一層 `🧠 Core` → 第二層 `⭐` 星標筆記（去重）→ 第三層最近 8 條普通對話**，兼顧深度記憶與極低 Token 消耗。

## 四、前端 UI/UX 視覺規範

1. **字體與圓角**：全站統一 `"Microsoft JhengHei UI", "Microsoft JhengHei", "PingFang HK", sans-serif`；按鈕、Tag 與輸入框統一 `border-radius: 10px` 防吃字；氣泡 `12px`；輕點氣泡無彈窗靜音複製。
2. **雙平台雙主題色號**：
   - **手機／觸控深色模式**：主底 `#0f172a`、欄底/AI氣泡 `#1e293b`、邊框 `#334155`、文字 `#f8fafc`；Active Tag 與確認/發送掣 `#9a5b13`（字 `#fef3c7`、框 `#d97706`）；用戶氣泡 `#78350f`；功能 Tag `#334155`；危險掣 `#991b1b`；星標邊框 `#eab308`。
   - **電腦滑鼠淺色模式（`html.is-pc`）**：主底 `#ffffff`、欄底/AI氣泡 `#f8fafc`、邊框 `#cbd5e1`、文字 `#0f172a`；功能 Tag `#e2e8f0`；用戶氣泡 `#fef3c7`；Active Tag 維持 `#9a5b13`。
3. **PWA 設定**：`manifest.json` 指向純白 `/blank.png`（`#ffffff`），支持 Install App 且啟動全白無置中 Logo。

## 五、Render 部署與環境變數

- **啟動指令**：`python main.py`（監聽 `PORT` 預設 `10000`）；依賴：`flask, google-genai, requests, pytz, python-dotenv`。
- **環境變數**：`GEMINI_API_KEY`、`GROQ_API_KEY`、`GAS_WEBAPP_URL`、`APP_PIN`（預設 `1110`）、`TARGET_PROTEIN / IRON / WATER / KCAL`。
- **Google Sheets 9 個標準分頁**：`intake`、`accounting`、`medical record`、`skin care`、`Inventory`、`to-do`（5 欄含 `LIST`）、`tags`、`chat_logs`、`targets`。

