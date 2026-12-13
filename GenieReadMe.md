Genie 個人助理系統 — 應用程式規格、雲端運維與 AI 協作總綱（上篇）


一、AI 程式碼分段與協作紀律

1. 嚴格短分段輸出：凡修改或輸出程式碼（含本文件），超過 40-50 行必須按功能拆分為獨立短分段（如 PART 5A/9、TODO_MODULE 1/5、TAG_MODULE 1/4、PROJ_MODULE 1/5），每段加上清晰起止標記（# === [PART X/9] START/END ===）與一行中文功能備註；修改任何分段必須輸出 100% 完整獨立逐行版供直接覆蓋，絕不省略行數。
2. 模組自足原則：跨分段使用的標準庫（如 timedelta）必須在該分段頂部獨立導入，避免依賴前置分段。
3. 全專案檔案與模組索引：
	• todo_module.py（獨立 To-Do 前後端藍圖模組 todo_bp）：
		• TODO_MODULE 1/5 & 2/5：中英文星期（sun/星期日）、XX號（小於今日自動順延下月）、X月X日 與相對日期規則解析引擎（_rule_parse_todo）及 ISO UTC+8 時間標準化（_norm_todo_dt）。
		• TODO_MODULE 3/5：to-do 4 欄 Google Sheets 讀寫、四層智慧分組排序（當日置頂 → 無日期 → 未來日期 → 已過期 → 已完成沉底）與 AI 備援解析（parse_todo_items）。
		• TODO_MODULE 4/5：Flask 路由（/api/todos、/api/todo_add、/api/todo_edit、/api/todo_toggle）。
		• TODO_MODULE 5/5：前端獨立 TODO_JS 引擎（頂部標題顯示星期 📌 To-Do YYYY-MM-DD 星期幾、無日期項目使用隱形全形空白前綴與有日期項目垂直對齊、四層排序保護、拖曳手柄 ⠿ 上下拉推調序 localStorage["butler_todo_order"]）。
	• tag_module.py（獨立快捷工具與分類捷徑藍圖模組 tag_bp）：
		• TAG_MODULE 1/4：Google Sheets tags 5 欄（[TagID, Tag名稱, 預設欄位模板, 建立時間, 分類]，向下兼容舊 4 欄預設歸類「一般」）雲端讀寫與快取失效引擎。
		• TAG_MODULE 2/4：Flask 路由（/api/tags、/api/tag_save、/api/tag_delete）。
		• TAG_MODULE 3/4 & 4/4：前端獨立 TAG_JS 引擎（雲端同步 localStorage["butler_custom_tags"]、統一 🧰 Tools 多列網格彈窗 tagModal、頂部即時搜尋框與分類篩選列 全部 / 📊 Stat / 自訂分類...、點擊捷徑自動填入內容並將光標定位於首個冒號 ： 後方、右上角 ⚙️ 管理 切換 ➕ 新增捷徑／修改／刪除模式）。
	• proj_module.py（獨立專案與雙層記憶藍圖模組 proj_bp）：
		• PROJ_MODULE 1/5 & 2/5：Google Sheets chat_logs 6 欄（[ProjectID, Project名, Core內容, 角色, 內容, 時間]）雲端讀寫、多行 CORE 核心設定更新、黃色星星 ⭐ 收藏狀態持久化（sys | star:1/0）、Clear 僅清除未加星紀錄（sys | cleared）、改名及徹底刪除專案。
		• PROJ_MODULE 3/5：三層精簡記憶 AI 對話引擎（第一層 🧠 Core 核心設定 → 第二層 ⭐ 黃色星標重點筆記自動去重 → 第三層最近 8 條普通對話上下文，省 Token 兼高速回應）。
		• PROJ_MODULE 4/5：Flask 路由（/api/new_proj、/api/proj_core、/api/proj_star、/api/proj_clear、/api/rename_proj、/api/delete_proj）。
		• PROJ_MODULE 5/5：前端獨立 PROJ_JS 引擎（🧠 Core 多行核心設定彈窗、toggleBubbleStar 黃色星星切換與氣泡金色邊框、clearProjectUnstarred 保留星標與 Core 之局部清空）。
	• main.py 全檔模組索引（PART 1 至 PART 9 連續無跳號）：
		• PART 1/9：基礎設定、dotenv 載入、GAS_WEBAPP_URL 試算表轉接引擎（ThreadPoolExecutor 並行讀取 ＋ 20 秒 TTL 快取 ＋ 寫入失效）。
		• PART 2A & 2B/9：零硬編碼動態模型抓取 ＋ 雙引擎智慧呼叫（Gemini 12 秒超時快切單輪輪詢 ＋ Groq 免費 API https://api.groq.com/openai/v1 動態模型無縫接力備援）。
		• PART 3/9：雲端對話資料庫基礎讀寫（chat_logs 非同步背景線程寫入與 build_sheets_context；專案管理已抽離至 proj_module.py）。
		• PART 4A/4B/4C/9：Daily Analysis（timedelta 獨立導入、ISO UTC+8 轉換、體重/血紅素動態目標 _calc_smart_targets）、_b64_to_part 圖片封裝、To Txt 極速 OCR 與 Chat/Project 聯網問答（委託 proj_module.handle_project_chat）。
		• PART 5A/5A1/5A2/5A4/9（原 5A3 已抽離至 todo_module.py）：
			• 5A：Inventory 6 欄（含牌子）分牌子結餘計算與 [總計：XX] 雙層統計、日期解析輔助。
			• 5A1：五大分頁正式寫入 Google Sheets（支援補記指定日期並自動回報 #列號）。
			• 5A2：零 AI 快速查詢（Body / Expense 統一 $00.00 兩位小數 / Skin）與近 30 日明細讀取。
			• 5A4：#列號 區間查詢、關鍵字搜尋（查/找 分頁 關鍵字，最近 30 條、$00.00 金額與垂直對齊排版）及雙向語序修改/刪除已入表紀錄。
		• PART 5B1/5B2/5C/5D/9：
			• 5B1：Record 路由分流、零 AI 快捷與指定日期營養查詢攔截（_try_direct_date_nutrition）、待確認預覽修改上下文。
			• 5B2：五大分頁結構化解析 Prompt（支援補記過去日期 YYYY-MM-DD、動態擴展消費分類、統一項目命名去多餘空格如 巴士38、Inventory 分離品項與牌子）。
			• 5C：多模態解析執行與近 30 日綜合問答（禁用 ** 星號）。
			• 5D：編號預覽卡片生成（含補記日期標籤 [MM-DD]、牌子顯示、$00.00 金額格式）與漏填付款方式追問。
		• PART 6A/6B/6C/9：全平台自適應雙主題網頁（Microsoft JhengHei UI 中英統一字體、10px 俐落小圓角防吃字、手機 100dvh / -webkit-fill-available 貼齊、電腦滑鼠白底黑字 / 手機深色黑底白字、頂部雙列滿版標籤、內嵌無彈窗 To-Do 視圖、projModal、tagModal 與 coreModal 彈窗）。
		• PART 7A/7B/7C/7D/7E/9：前端完整 <script> 引擎（7A 氣泡輕點靜音複製 ＋ 右下角黃色星星 ☆/⭐ 收藏切換；7B 簡化開新專案只填名稱；7C 全站移除所有 📋 Copy 按鈕並精簡各頁底部按鈕；7D
1. 禁用舊版 SDK 與寫死型號：嚴禁使用 google-generativeai 或寫死具體模型版本；統一使用新版 from google import genai 與 types.Part.from_bytes() 封裝圖片，即時透過 client.models.list() 動態過濾 preview/exp/image/tts/audio/live 等模型，優先選用最新穩定版 Flash-Lite / Flash。
2. 12 秒超時快切 ＋ Groq 無縫接力
