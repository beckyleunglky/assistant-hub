# Assistant Hub 全面改善 — 變更說明（2026-12-26）

成包覆蓋 upload 就得，唔使逐個 file 拼。Genie / Ops / Quant 三條 link、三個 Google Sheet、各自 PIN 全部保留分開。

## 改咗乜

### Quant（定時化）
- 手動掣全部拎走：開市前推演、收市覆盤、同步日曆掣同 `/api/run` API 已刪除，只靠排程 cron（`X-Cron-Secret` header，唔好放 URL query）。
- 覆盤重跑安全：已 `POST_DONE` 嘅紀錄再跑會 skip，唔會重複加 L3 verify_count／重複新增規則。
- 交易日保護：週末唔出預測；覆盤要求報價日期係今日（美東），假期舊價唔會寫入實際數據。平日假期開市前同正常開市前一樣見前收，無法分辨，嗰日預測可能照出，但覆盤會 skip，唔會污染統計。
- 覆盤 AI 引擎寫入新尾欄 `Engine_Post`，唔再覆寫 A 版 `Engine`。
- Config 儲存失敗回 502 並列明邊個 key 失敗；Watchlist 去重＋格式驗證；規則／config 數值範圍驗證。
- Watchlist 新行尾欄 `Watch_ID`；Stock_Logs `Log_ID` 確保必有。

### Genie / Ops（抽共用，介面不變）
- 重複嘅 record 邏輯抽去新檔 `records_common.py`，兩邊各自傳設定；改一處兩邊生效，資料唔撈埋。
- PIN fail-closed：`GENIE_PIN` / `OPS_PIN` 未設定回 503 唔開放；唔再接受 `?pin=`；試錯 5 次鎖 IP 60 秒；PIN 改存 sessionStorage。
- XSS：所有 Sheet／AI 內容入 `innerHTML` 前 escape；連結只容許 https。
- 刪除保護：只可刪自己系統嘅表、唔可刪標題行、行號要喺範圍內。
- 假成功修正：寫入失敗回 502／207 並列明邊張表失敗；前端失敗會出聲、保留輸入、重新載入對齊。
- 金額：實際總額係 source of truth，唔再俾數量×單價覆寫（折扣／運費保留）；NaN/Infinity 拒絕。
- 庫存：結餘按日期＋行序重播全歷史計算，補登舊日期唔再亂；改／刪庫存後自動重算剩餘。

### Genie 近期紀錄（按日 bubble）
- 記帳／飲食／護膚分頁：同一日紀錄放一個 bubble，日期標題＋筆數，只顯示最近 7 日（純顯示，唔刪資料）；無日期紀錄放「未標日期」bubble 最後。全部／庫存維持原來列表。
- 健康分頁已拎走，「全部」亦唔再顯示健康紀錄；Sheet 健康資料同後端解析保留，唔刪唔遷移。

### 公司預付跨邊入帳
- Genie 記帳類別係「CF」（打 CF 開頭即係呢個類別；舊名公司預付／預付／墊支亦認到並統一計做 CF，config 可改）時，自動喺 Ops `Purchasing` 開連結紀錄，同一 Record ID，去重唔會重複。
- 改核心資料（日期／項目／數量／單價／總金額）兩邊同步；改走預付類別或刪紀錄，Ops 連結紀錄一齊刪。
- 射唔成功：Genie 紀錄標「未同步到 Ops」＋重試掣，唔會唔見。
- Claim 唔經 app，月底照舊 check Google Sheet。

### Record ID
- 新紀錄尾欄自動加唯一 ID；舊紀錄第一次載入自動補（每次上限 50 筆，失敗唔阻載入）。
- Edit／delete 用 ID 搵行，唔再靠行數；行數只做後備。

### Notes 已移除
- Genie／Ops Notes 分頁、UI、JS 同 `/api/notes` API 已完全拎走；dash 唔再讀 notes 表。
- Google Sheet 入面 notes 資料保留原封不動，程式唔會刪／遷移。
- `notes_module.py` 保留喺 package 但無註冊、無 import，屬未用檔案。
- 拎走 Notes 後底部 nav（Record／To-Do）改返平均分佈。

### To-Do
- 修 bug：只改目標格唔覆寫成行、同步中項目鎖住唔俾撳、失敗還原、刪分頁事項搬去「一般」唔會唔見。
- 新增：優先級（高／一般／低）、逾期標示、拖拉排序（桌面 HTML5 drag，手機 touch 未做）、重複事項（每日／每週／每月，完成自動出下一次）、完成超過 30 日自動封存（可切換睇返）。

### Config（少用 code 指定嘢）
- 新檔 `hub_config.py` 放預設值保底：預付類別名、類別別名、sheet 名、封存日數等。
- 想自己改：喺該系統 Google Sheet 加一張 `Hub_Config` 表，兩欄 `key | value`（value 可寫 JSON，例如 `prepaid_categories | ["CF","墊支"]`），有設定就覆蓋預設，讀唔到就用預設，唔會冧。

### shared_core（只做 additive／安全改動，逐項列明）
- Cache TTL 改 monotonic clock、上限 200 條自動淘汰、deepcopy 移出 lock。
- 新增 `read_multi_sheets_result()`（逐表回 ok/error，workers 上限 6）；舊 `read_multi_sheets` 行為不變。
- 錯誤訊息去敏：唔再回傳例外原文／URL／key，只回通用訊息；寫入回應非 JSON 時回 `outcome_unknown` 防盲目重試重複寫入。
- Model 被 remap 時 log warning；Gemini URL model segment 做 quote。
- Vision 圖片大小上限＋格式 allowlist；`safe_json_extract` 輸入長度上限。
- 無改：預設 temperature、provider 次序、fallback 政策、現有 function 預設參數。

### 其他
- `app.py`：上載上限 12MB、安全 headers、JSON 錯誤回應。
- `requirements.txt` 鎖兼容版本，刪走未用依賴（google-genai／gspread／python-dotenv，全 repo 確認無 import）。
- README 刪走 secret 預設值、cron 改 header 範例、env 表更新。**舊 README 入面出現過嘅 Quant GAS secret 請當已洩露，rotate 咗佢。**
- `proj_module.py` 無接駁，保留檔案但唔註冊，屬 legacy。
- Calendar 全天事件時區修正（`cal_module.py`）：GAS 帶時區時間先換算香港日期，唔再推前一日。

- 庫存總覽按分類一行一行顯示，唔同牌子數量合併（單位唔同就分單位小計），0 數量唔顯示；㩒分類行先展開牌子明細（Genie／Ops 共用 `inventory_module.py`）。

- Genie 近期紀錄日期修正（`genie_app.py`）：預設日期改用本地日期（唔再用 UTC `toISOString`，朝早入帳唔會變昨日）；分組用紀錄儲存日期，帶時區時間換算香港日期。Bubble 標題拎走「今日／昨日」，淨日期＋星期。記帳／飲食維持 7 日 bubble；護膚改 14 日 calendar（7×2，空格睇 treatment 間距，㩒日睇明細＋編輯）。

- Ops 近期行政紀錄加每日 bubble（`ops_app.py`）：全部／維修／採購／庫存同一日一個 bubble，標題日期＋星期＋筆數（無今日／昨日），只顯示最近 7 日（純顯示），無日期放「未標日期」最後；分組用儲存本地日期、帶時區換算香港日期，預設日期改本地（唔再 UTC 推前一日）。Genie「全部」分頁同步加 7 日 bubble（`genie_app.py`，護膚 14 日 calendar、庫存不變）。

## 部署步驟
1. Render env 確認齊：`GENIE_PIN`、`OPS_PIN`、`QUANT_PIN`（必填，未設該系統回 503）、`GENIE_GAS_URL`、`OPS_GAS_URL`、`QUANT_GAS_URL`、`QUANT_GAS_SECRET`、`CRON_SECRET`、AI keys（`GEMINI_API_KEY` 等）。
2. 成包覆蓋 upload，重新部署。
3. Cron 排程確認用 header：`X-Cron-Secret: <CRON_SECRET>` 打 `/quant/api/cron/pre`、`/post`、`/settle`。
4. Smoke test：三條 link 開到、用 PIN 入到；Genie 打 `CF testing $100 payme`，確認類別出 CF、Ops Purchasing 有同一 ID 連結紀錄，改金額／刪紀錄兩邊同步；Calendar 全天事件日期啱（例如玲姐 26 日放假唔好變 25 日）；底部 nav spacing 平均；To-Do 新增／勾選／拖拉；Quant 介面無手動推演掣。

## GAS 假設（未提供 GAS code，要留意）
- 新欄位全部加喺行尾（Record ID、`Engine_Post`、`Watch_ID`、To-Do 優先級／排序／重複等 tail token），假設 GAS append/update 容忍尾欄多出嘅 cell，同之前 `Pred_B_*`／`Base_Price` 一致。如 GAS 有欄數檢查，呢啲尾欄寫唔入，其餘功能不受影響，請回報再調整。
- `Hub_Config` 表唔存在時自動用預設，唔使預先建立。
- 跨邊入帳只掂 Ops `Purchasing` 入面 ID 相符嘅行。

## 已知取捨
- To-Do 拖拉排序桌面為主，手機 touch drag 未做。
- 平日假期 Quant 開市前預測限制見上。
- Config 多項儲存唔係 transaction，中途失敗會列明已存邊啲。

- 重複紀錄防護（2026-12-27，BX09／keeta 各出現兩次）：成因係「確認寫入」掣無鎖、寫入慢時撳多下／逾時重試會成批 append 多次，server 亦無 idempotency，每次都派新 record_id，所以係 Sheet 真係多咗行，唔係顯示重複（dash 每張 sheet 只讀一次；CF cross-post 寫去 Ops，唔會回寫 Genie；ID backfill 係原地 update，唔 append）。修正：`record_module.py` 寫入期間鎖掣＋每個預覽一個穩定 `client_request_id`（重試重用、改字先換新）；`records_common.py` 同一 request_id 10 分鐘內重複提交回傳第一次結果唔再 append，舊版前端無 request_id 時，20 秒內完全相同 payload 亦當同一次提交；全部失敗（無儲存）唔會被記住，可即刻重試。顯示層 `build_records` 按 record_id 去重（同一 ID 兩行只顯示一次；唔同 ID 嘅相同購買唔會合併）。已入 Sheet 嘅重複行要人手刪一筆。
- To-Do 手機版修正正式併入（`todo_module.py`，原 proactivity 版）：手機新增欄分兩行（標題＋新增／日期·優先級·重複），已完成預設收起、剔「已完成」先睇。zip 已包呢版，成包上傳安全，唔會冚走。

## Genie barcode 入庫 + Quant AI 估值（2026-12-30）
- Genie 庫存分頁加「掃 barcode 入庫／出庫」掣（介面其他不變，Ops 無呢個掣）：用瀏覽器內置 BarcodeDetector（Chrome Android，EAN-13 等產品條碼），唔支援／無鏡頭權限就手動輸入號碼。唔接產品資料庫：第一次掃自己入名稱／分類／牌子／單位，系統喺該行尾欄記低 `BC:<號碼>|<分類>` token；之後再掃自動認到並顯示現有庫存，揀入庫／出庫同數量，確認先寫入。寫入經原有 `/api/record` 路徑，連掣鎖同 `client_request_id` 防重複；資料照入 Genie Google Sheet。
- Quant 加 AI 估值（排程自動，唔加手動掣）：開市前 cron 之後，每星期更新到期估值，每次最多 2 隻（最舊優先），避免 cron 太長。先凍結估值結論（合理價 low/base/high、安全邊際、買入區 = 合理價打安全邊際折扣、方法、論據），再由紅隊 AI 專搵反證（裁決：企得住／有保留／唔企得住），紅隊唔改凍結數字；紅隊失敗會照存估值並標明未完成。結果存 `Stock_Logs` 尾欄 `Val_*`，唔使人手改 Sheet。自選一覽每隻現價旁顯示距買入區 %（入區變金色標籤）；個股詳情加估值卡（合理價、安全邊際、買入區、論據、紅隊反證）。
- SPY 用指數估值區間（盈利收益率／forward PE），唔當單一公司 DCF；GC=F 黃金無現金流，估值標 N/A，唔作假數。AI 估值有 sanity 檢查（low≤base≤high、base 唔可偏離現價太遠、安全邊際 0–50%），唔合格唔寫入。
- `shared_core.py` 無改動。
- 部署後 smoke test：Genie 入庫存分頁掃一件貨（第一次入資料、第二次掃認到、數量啱、重複撳確認只入一次）；Quant 等下一次開市前 cron 後，自選一覽出距買入區、詳情估值卡有紅隊裁決（5 隻分批，頭兩次 cron 先齊；GC=F 顯示 N/A）。
