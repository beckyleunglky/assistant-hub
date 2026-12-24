# === START: quant_app.py (第 1 段 - Blueprint 初始化、GAS 連線與 Dashboard 數據聚合 API) ===
import os
import json
import requests
from flask import Blueprint, request, jsonify, Response
from quant_engine import (
    fmt_pct_str,
    load_quant_config,
    save_quant_config_item,
    load_quant_rules,
    save_quant_rule,
    promote_rule_to_l2,
    delete_quant_rule,
    sync_online_calendar_engine,
    run_pre_market_prediction,
    run_post_market_reflection,
    run_quant_cron,
    fetch_quote_and_technicals,
    calc_us_trade_fee,
    get_hkt_time_str,
)

quant_bp = Blueprint("quant_bp", __name__)

QUANT_PIN = os.environ.get("QUANT_PIN", os.environ.get("PIN", "2336")).strip()
QUANT_GAS_URL = os.environ.get("QUANT_GAS_URL", "").strip()

def _check_quant_pin(req):
    if not QUANT_PIN:
        return True
    p = req.headers.get("X-App-Pin") or req.headers.get("X-Pin") or req.args.get("pin") or ""
    if not p and req.is_json:
        body = req.get_json(silent=True) or {}
        p = str(body.get("pin") or "")
    return str(p).strip() == QUANT_PIN

def q_gas_get(sheet_name):
    if not QUANT_GAS_URL:
        return []
    try:
        r = requests.get(f"{QUANT_GAS_URL}?sheet={sheet_name}", timeout=15)
        j = r.json()
        if isinstance(j, list):
            return j
        if isinstance(j, dict):
            return j.get("data") or j.get("rows") or []
    except Exception:
        pass
    return []

def q_gas_post(payload):
    if not QUANT_GAS_URL:
        return {"status": "error", "message": "Missing QUANT_GAS_URL"}
    try:
        r = requests.post(QUANT_GAS_URL, json=payload, timeout=20)
        return r.json()
    except Exception as e:
        return {"status": "error", "message": str(e)}

@quant_bp.route("/")
@quant_bp.route("/app")
def quant_home():
    return Response(render_quant_html(), mimetype="text/html")

@quant_bp.route("/api/auth", methods=["POST"])
def quant_auth():
    if _check_quant_pin(request):
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "PIN 碼錯誤"}), 401

@quant_bp.route("/api/dash", methods=["GET"])
def quant_dash():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    cfg, _ = load_quant_config(q_gas_get)
    rules = load_quant_rules(q_gas_get)
    mkt_logs = q_gas_get("Market_Logs") or []
    stk_logs = q_gas_get("Stock_Logs") or []
    cal_rows = q_gas_get("Catalyst_Calendar") or []
    watch_rows = q_gas_get("Watchlist") or []

    def _norm_log(r, is_mkt=True):
        return {
            "row": r.get("_row"),
            "date": str(r.get("Date") or "")[:10],
            "target": str(r.get("Category") if is_mkt else r.get("Ticker") or "").upper(),
            "pre_dir": str(r.get("Pre_Pred_Dir") or ""),
            "pre_pct": fmt_pct_str(r.get("Pre_Pred_Pct")),
            "pre_analysis": str(r.get("Pre_Analysis") or ""),
            "post_pct": fmt_pct_str(r.get("Post_Actual_Pct")),
            "post_analysis": str(r.get("Post_Analysis") or ""),
            "lesson": str(r.get("Reflection_Lesson") or ""),
            "updated_at": str(r.get("Updated_At") or ""),
            "status": str(r.get("Status") or "")
        }

    market_records = [_norm_log(r, True) for r in reversed(mkt_logs[-40:]) if r.get("Date")]
    stock_records = [_norm_log(r, False) for r in reversed(stk_logs[-40:]) if r.get("Date")]

    watchlist = []
    for w in watch_rows:
        tk = str(w.get("Ticker") or "").strip().upper()
        if tk:
            watchlist.append({
                "row": w.get("_row"),
                "ticker": tk,
                "name": str(w.get("Name") or tk),
                "asset_type": str(w.get("Asset_Type") or "STOCK").upper(),
                "note": str(w.get("Note") or "")
            })

    calendar = []
    for c in cal_rows:
        if c.get("Date") and c.get("Title"):
            calendar.append({
                "date": str(c.get("Date"))[:10],
                "ticker": str(c.get("Ticker") or "MACRO").upper(),
                "event_type": str(c.get("Event_Type") or "重要事件"),
                "title": str(c.get("Title") or ""),
                "impact_note": str(c.get("Impact_Note") or "")
            })
    calendar.sort(key=lambda x: x["date"])

    return jsonify({
        "ok": True,
        "config": cfg,
        "rules": rules,
        "market_records": market_records,
        "stock_records": stock_records,
        "watchlist": watchlist,
        "calendar": calendar
    })
# === END: quant_app.py (第 1 段 - Blueprint 初始化、GAS 連線與 Dashboard 數據聚合 API) ===

# === START: quant_app.py (第 2 段 - 規則 CRUD、升級、設定儲存、觀察股與推演覆盤 API) ===
@quant_bp.route("/api/rules", methods=["POST"])
def quant_rules_api():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    sub = str(body.get("sub_action") or "save").strip()

    if sub == "delete":
        return jsonify(delete_quant_rule(q_gas_get, q_gas_post, body.get("id")))
    if sub == "promote":
        return jsonify(promote_rule_to_l2(q_gas_get, q_gas_post, body.get("id")))

    out = save_quant_rule(
        q_gas_get, q_gas_post,
        rule_id=str(body.get("id") or "").strip(),
        layer=str(body.get("layer") or "L1").strip(),
        target=str(body.get("target") or "ALL").strip(),
        content=str(body.get("content") or "").strip(),
        verify_count=int(body.get("verify_count") or 1),
        status=str(body.get("status") or "active").strip()
    )
    return jsonify(out), (200 if out.get("ok") else 400)

@quant_bp.route("/api/config", methods=["POST"])
def quant_config_api():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    items = body.get("items") or {}
    for k, v in items.items():
        save_quant_config_item(q_gas_get, q_gas_post, k, v)
    return jsonify({"ok": True})

@quant_bp.route("/api/watchlist", methods=["POST"])
def quant_watchlist_api():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    sub = str(body.get("sub_action") or "add").strip()
    if sub == "delete":
        row_idx = int(body.get("row") or 0)
        if row_idx >= 2:
            q_gas_post({"sheet": "Watchlist", "action": "delete", "row": row_idx})
        return jsonify({"ok": True})

    tk = str(body.get("ticker") or "").strip().upper()
    if not tk:
        return jsonify({"ok": False, "error": "請輸入股票代號"}), 400
    q_gas_post({
        "sheet": "Watchlist",
        "action": "append",
        "data": {
            "Ticker": tk,
            "Name": str(body.get("name") or tk).strip(),
            "Asset_Type": str(body.get("asset_type") or "STOCK").upper(),
            "Note": str(body.get("note") or "").strip()
        }
    })
    return jsonify({"ok": True})

@quant_bp.route("/api/run", methods=["POST"])
def quant_run_api():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    action = str(body.get("action") or "pre").strip()
    ticker = str(body.get("ticker") or "SPY").strip().upper()
    cat = str(body.get("category") or "INDEX").strip().upper()

    if action == "sync_cal":
        return jsonify(sync_online_calendar_engine(q_gas_get, q_gas_post, trigger_label="手動同步"))
    if action == "post":
        return jsonify(run_post_market_reflection(q_gas_get, q_gas_post, ticker, asset_category=cat))
    return jsonify(run_pre_market_prediction(q_gas_get, q_gas_post, ticker, asset_category=cat))

@quant_bp.route("/api/cron/<mode>", methods=["GET", "POST"])
def quant_cron_api(mode):
    secret = os.environ.get("CRON_SECRET", QUANT_PIN)
    req_key = request.args.get("key") or request.headers.get("X-Cron-Key") or ""
    if secret and req_key != secret:
        return jsonify({"ok": False, "error": "Forbidden"}), 403
    return jsonify(run_quant_cron(q_gas_get, q_gas_post, mode="post" if mode == "post" else "pre"))
# === END: quant_app.py (第 2 段 - 規則 CRUD、升級、設定儲存、觀察股與推演覆盤 API) ===

# === START: quant_app.py (第 3 段 - 深色高對比量化介面 CSS 樣式) ===
QUANT_CSS = r'''
:root {
  --bg: #0b1120;
  --card: #131c31;
  --border: #24324d;
  --text: #f1f5f9;
  --muted: #94a3b8;
  --primary: #3b82f6;
  --primary-soft: rgba(59,130,246,0.16);
  --up: #10b981;
  --up-soft: rgba(16,185,129,0.15);
  --down: #ef4444;
  --down-soft: rgba(239,68,68,0.15);
  --gold: #f59e0b;
  --gold-soft: rgba(245,158,11,0.16);
}
* { box-sizing: border-box; }
body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); padding-bottom: 74px; }
.topbar { position: sticky; top: 0; z-index: 50; background: rgba(11,17,32,0.92); backdrop-filter: blur(8px); border-bottom: 1px solid var(--border); padding: 10px 14px; display: flex; justify-content: space-between; align-items: center; }
.container { max-width: 680px; margin: 0 auto; padding: 12px; }
.card { background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 12px; margin-bottom: 12px; }
.card-hd { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px; }
.title { font-weight: 800; font-size: 15px; }
.muted { color: var(--muted); font-size: 12px; }
.row { display: flex; gap: 6px; margin-bottom: 8px; }
input, select, textarea { width: 100%; background: var(--bg); color: var(--text); border: 1px solid var(--border); border-radius: 9px; padding: 8px 10px; font-size: 13px; font-family: inherit; }
textarea { resize: vertical; }
.btn { background: var(--primary); color: #fff; border: none; border-radius: 9px; padding: 8px 12px; font-size: 13px; font-weight: 700; cursor: pointer; }
.btn-sub { background: rgba(148,163,184,0.14); color: var(--text); }
.btn-gold { background: var(--gold); color: #0b1120; }
.btn-danger { background: var(--down-soft); color: var(--down); }
.btn-sm { padding: 4px 9px; font-size: 11.5px; }
.pill-bar { display: flex; gap: 6px; overflow-x: auto; padding-bottom: 4px; margin-bottom: 8px; }
.pill { background: var(--bg); color: var(--muted); border: 1px solid var(--border); border-radius: 999px; padding: 5px 12px; font-size: 12px; font-weight: 700; white-space: nowrap; cursor: pointer; }
.pill.active { background: var(--primary); color: #fff; border-color: var(--primary); }
.badge { display: inline-block; padding: 2px 7px; border-radius: 6px; font-size: 11px; font-weight: 700; background: var(--primary-soft); color: var(--primary); }
.badge-up { background: var(--up-soft); color: var(--up); }
.badge-down { background: var(--down-soft); color: var(--down); }
.badge-gold { background: var(--gold-soft); color: var(--gold); }
.log-item { border-top: 1px solid var(--border); padding: 10px 0; }
.log-item:first-child { border-top: none; padding-top: 2px; }
.rule-box { background: var(--bg); border: 1px solid var(--border); border-radius: 10px; padding: 9px 10px; margin-bottom: 8px; }
.page { display: none; }
.page.active { display: block; }
.hidden { display: none !important; }
.nav-bar { position: fixed; bottom: 0; left: 0; right: 0; z-index: 60; background: var(--card); border-top: 1px solid var(--border); display: flex; }
.nav-btn { flex: 1; background: none; border: none; color: var(--muted); padding: 8px 4px; font-size: 11px; font-weight: 700; display: flex; flex-direction: column; align-items: center; gap: 2px; cursor: pointer; }
.nav-btn.active { color: var(--primary); }
.modal-mask { position: fixed; inset: 0; z-index: 100; background: rgba(0,0,0,0.72); display: flex; align-items: center; justify-content: center; padding: 14px; }
.modal-box { background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 14px; width: 100%; max-width: 420px; }
'''
# === END: quant_app.py (第 3 段 - 深色高對比量化介面 CSS 樣式) ===

# === START: quant_app.py (第 4 段 - 主 HTML 骨架：市場觀察、中文日曆與三層規則引擎分頁) ===
QUANT_HTML_BODY = r'''<body>
<div id="pinMask" class="modal-mask">
  <div class="modal-box" style="text-align:center;">
    <div style="font-size:26px;margin-bottom:6px;">📈</div>
    <div style="font-weight:800;font-size:17px;margin-bottom:4px;">Quant 量化推演中控</div>
    <div class="muted" style="margin-bottom:12px;">請輸入 PIN 碼解鎖</div>
    <input type="password" id="pinInput" inputmode="numeric" placeholder="PIN" style="text-align:center;font-size:18px;letter-spacing:4px;margin-bottom:10px;" onkeydown="if(event.key==='Enter')submitPin()">
    <button class="btn" style="width:100%;" onclick="submitPin()">解鎖進入</button>
    <div id="pinErr" class="muted" style="color:var(--down);margin-top:8px;"></div>
  </div>
</div>

<div id="ruleEditMask" class="modal-mask hidden">
  <div class="modal-box">
    <div class="card-hd">
      <span class="title" id="ruleModalTitle">✏️ 編輯規則</span>
      <button class="btn btn-sub btn-sm" onclick="closeRuleModal()">✕</button>
    </div>
    <input type="hidden" id="editRuleId">
    <input type="hidden" id="editRuleVerify" value="1">
    <div class="row">
      <select id="editRuleLayer" onchange="onRuleLayerChange()">
        <option value="L1">第一層：Macro 全域鐵律 (ALL)</option>
        <option value="L2">第二層：主體專屬規則 (Tailor-made)</option>
        <option value="L3">第三層：每日覆盤實驗室 (待驗證)</option>
      </select>
    </div>
    <div class="row" id="editRuleTargetRow">
      <input type="text" id="editRuleTarget" placeholder="適用主體（輸入 US / GOLD / 或個股如 NVDA）">
    </div>
    <div class="row">
      <textarea id="editRuleContent" rows="4" placeholder="輸入具體交易或推演規則內容..."></textarea>
    </div>
    <div class="row" style="justify-content:flex-end;margin-bottom:0;">
      <button class="btn btn-sub" onclick="closeRuleModal()">取消</button>
      <button class="btn" onclick="saveRuleModal()">💾 儲存規則</button>
    </div>
  </div>
</div>

<div class="topbar">
  <div style="display:flex;align-items:center;gap:8px;">
    <span style="font-weight:800;font-size:16px;">📈 Quant 量化系統</span>
    <span class="badge" id="syncBadge">就緒</span>
  </div>
  <button class="btn btn-sub btn-sm" onclick="loadDash()">🔄 同步</button>
</div>

<div class="container">
  <!-- 分頁 1：市場觀察 -->
  <div id="page-market" class="page active">
    <div class="card" style="padding:9px 12px;display:flex;justify-content:space-between;align-items:center;gap:8px;cursor:pointer;" onclick="switchTab('rules')">
      <div style="min-width:0;">
        <span class="badge badge-gold">🧠 規則依據</span>
        <span id="activeRuleSummary" style="font-size:12.5px;font-weight:700;margin-left:4px;">載入中...</span>
      </div>
      <span class="btn btn-sub btn-sm" style="white-space:nowrap;">編輯規則 ›</span>
    </div>

    <div class="pill-bar">
      <button class="pill active" id="subTabUS" onclick="selectMarketSub('US')">🇺🇸 美股大市 (SPY)</button>
      <button class="pill" id="subTabGOLD" onclick="selectMarketSub('GOLD')">🥇 金價走勢 (GC=F)</button>
      <button class="pill" id="subTabSTOCK" onclick="selectMarketSub('STOCK')">📌 觀察股 (<span id="watchCountBadge">0</span>)</button>
    </div>

    <!-- 觀察股管理與單股觸發區 -->
    <div id="watchlistPanel" class="card hidden">
      <div class="card-hd">
        <span class="title">📌 觀察股清單（自動納入大市與日曆考量）</span>
      </div>
      <div class="row">
        <input type="text" id="newWatchTicker" placeholder="代號（如 NVDA）" style="max-width:115px;">
        <input type="text" id="newWatchNote" placeholder="觀察重點 / 催化劑備註">
        <button class="btn btn-sm" style="white-space:nowrap;" onclick="addWatchlist()">+ 加入</button>
      </div>
      <div id="watchlistItems"></div>
    </div>

    <!-- 立即執行推演 / 收市覆盤按鈕列 -->
    <div class="card" id="manualActionCard">
      <div class="card-hd" style="margin-bottom:6px;">
        <span class="title" id="currentTargetTitle">🇺🇸 美股大市 (SPY) 推演控制</span>
      </div>
      <div class="row" style="margin-bottom:0;">
        <button class="btn" style="flex:1;" onclick="triggerRun('pre')">🌅 開市前推演 (記錄基準價)</button>
        <button class="btn btn-sub" style="flex:1;" onclick="triggerRun('post')">🌃 收市覆盤 (抓8H新聞)</button>
      </div>
    </div>

    <!-- 預測與覆盤紀錄時間軸 -->
    <div class="card">
      <div class="card-hd">
        <span class="title">📊 預測與覆盤紀錄（0.00% ＋ 基準指數）</span>
        <span class="muted" id="recCountLabel">0 筆</span>
      </div>
      <div id="recordsContainer"><div class="muted">載入中...</div></div>
    </div>
  </div>

  <!-- 分頁 2：中文重要日曆 -->
  <div id="page-cal" class="page">
    <div class="card">
      <div class="card-hd">
        <div>
          <div class="title">📅 重要財經與觀察股日曆（繁體中文）</div>
          <div class="muted" id="calSyncLabel">包含宏觀數據與觀察股財報日</div>
        </div>
        <button class="btn btn-sm" onclick="triggerRun('sync_cal')">🔄 同步中文日曆</button>
      </div>
      <div id="calendarContainer"><div class="muted">載入中...</div></div>
    </div>
  </div>

  <!-- 分頁 3：三層規則引擎（完全可編輯） -->
  <div id="page-rules" class="page">
    <!-- 第一層 L1 -->
    <div class="card" style="border-color:rgba(245,158,11,0.45);">
      <div class="card-hd">
        <div>
          <span class="badge badge-gold">第一層 L1</span>
          <span class="title" style="margin-left:4px;">🌐 Macro 全域鐵律 (Applied for All)</span>
        </div>
        <button class="btn btn-gold btn-sm" onclick="openRuleModal(null, 'L1', 'ALL')">+ 新增 Macro</button>
      </div>
      <div class="muted" style="margin-bottom:8px;">所有美股大市、黃金及觀察股推演均會強制遵守以下全域原則。</div>
      <div id="l1RulesList"></div>
    </div>

    <!-- 第二層 L2 -->
    <div class="card">
      <div class="card-hd">
        <div>
          <span class="badge">第二層 L2</span>
          <span class="title" style="margin-left:4px;">🎯 主體專屬規則 (Tailor-Made)</span>
        </div>
        <button class="btn btn-sm" onclick="openRuleModal(null, 'L2', ACTIVE_L2_FILTER === 'ALL' ? 'US' : ACTIVE_L2_FILTER)">+ 新增專屬規則</button>
      </div>
      <div class="pill-bar" id="l2FilterBar"></div>
      <div id="l2RulesList"></div>
    </div>

    <!-- 第三層 L3 -->
    <div class="card">
      <div class="card-hd">
        <div>
          <span class="badge badge-up">第三層 L3</span>
          <span class="title" style="margin-left:4px;">🧪 每日覆盤實驗室 (待驗證孵化池)</span>
        </div>
        <button class="btn btn-sub btn-sm" onclick="openRuleModal(null, 'L3', 'US')">+ 手動加入</button>
      </div>
      <div class="muted" style="margin-bottom:8px;">每日收市抓過去 8 小時新聞覆盤後自動提煉；驗證達標後可一鍵「⬆️ 升級至第二層」。</div>
      <div id="l3RulesList"></div>
    </div>

    <!-- 分析參數設定 -->
    <div class="card">
      <div class="card-hd">
        <span class="title">⚙️ 分析條件與資料源參數（即時寫入 Google Sheet）</span>
      </div>
      <div class="row">
        <div style="flex:1;">
          <div class="muted" style="margin-bottom:3px;">盤中突發新聞抓取時數</div>
          <input type="number" id="cfgNewsHours" value="8">
        </div>
        <div style="flex:1;">
          <div class="muted" style="margin-bottom:3px;">L3 建議升級驗證次數門檻</div>
          <input type="number" id="cfgPromoteThreshold" value="3">
        </div>
      </div>
      <div class="row">
        <div style="width:100%;">
          <div class="muted" style="margin-bottom:3px;">環球新聞搜尋關鍵字</div>
          <input type="text" id="cfgNewsKeywords">
        </div>
      </div>
      <div class="row">
        <div style="width:100%;">
          <div class="muted" style="margin-bottom:3px;">給 AI 的額外核心分析指令</div>
          <textarea id="cfgCustomNote" rows="2"></textarea>
        </div>
      </div>
      <button class="btn" style="width:100%;" onclick="saveQuantConfig()">💾 儲存分析條件設定</button>
    </div>
  </div>
</div>

<nav class="nav-bar">
  <button class="nav-btn active" id="nav-market" onclick="switchTab('market')"><span>📊</span>市場觀察</button>
  <button class="nav-btn" id="nav-cal" onclick="switchTab('cal')"><span>📅</span>重要日曆</button>
  <button class="nav-btn" id="nav-rules" onclick="switchTab('rules')"><span>🧠</span>規則引擎</button>
</nav>
'''
# === END: quant_app.py (第 4 段 - 主 HTML 骨架：市場觀察、中文日曆與三層規則引擎分頁) ===

# === START: quant_app.py (第 5 段 - 前端 JS 核心狀態、市場觀察 0.00%+基準價與中文日曆渲染) ===
QUANT_JS_PART1 = r'''<script>
const BASE_PATH = "/quant";
let APP_PIN = localStorage.getItem("quant_pin") || "";
let DASH_DATA = { config: {}, rules: [], market_records: [], stock_records: [], watchlist: [], calendar: [] };
let ACTIVE_SUB = "US";
let ACTIVE_STOCK_TK = "";
let ACTIVE_L2_FILTER = "ALL";

function apiHeaders() {
  return { "Content-Type": "application/json", "X-App-Pin": APP_PIN };
}

function setSync(txt, ok = true) {
  const el = document.getElementById("syncBadge");
  if (!el) return;
  el.textContent = txt;
  el.style.color = ok ? "#10b981" : "#ef4444";
}

function fmtPct(val) {
  if (val === null || val === undefined || String(val).trim() === "") return "";
  let s = String(val).trim();
  let num = parseFloat(s.replace("%", "").replace("+", ""));
  if (isNaN(num)) return s;
  if (!s.includes("%") && Math.abs(num) < 0.5 && num !== 0) num = num * 100;
  return (num > 0 ? "+" : "") + num.toFixed(2) + "%";
}

function pctBadgeHtml(label, pctStr) {
  const clean = fmtPct(pctStr);
  if (!clean) return "";
  const isDown = clean.startsWith("-");
  const cls = isDown ? "badge badge-down" : "badge badge-up";
  return '<span class="' + cls + '">' + label + ' ' + clean + '</span>';
}

function switchTab(tab) {
  document.querySelectorAll(".page").forEach(p => p.classList.remove("active"));
  document.querySelectorAll(".nav-btn").forEach(b => b.classList.remove("active"));
  const p = document.getElementById("page-" + tab);
  const b = document.getElementById("nav-" + tab);
  if (p) p.classList.add("active");
  if (b) b.classList.add("active");
  localStorage.setItem("quant_last_tab", tab);
}

async function submitPin() {
  const val = document.getElementById("pinInput").value.trim();
  document.getElementById("pinErr").textContent = "";
  try {
    const res = await fetch(BASE_PATH + "/api/auth", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin: val })
    });
    const out = await res.json();
    if (out.ok) {
      APP_PIN = val;
      localStorage.setItem("quant_pin", val);
      document.getElementById("pinMask").classList.add("hidden");
      loadDash();
    } else {
      document.getElementById("pinErr").textContent = out.error || "PIN 錯誤";
    }
  } catch (e) {
    document.getElementById("pinErr").textContent = "連線失敗";
  }
}

async function loadDash() {
  setSync("同步中...");
  try {
    const res = await fetch(BASE_PATH + "/api/dash", { headers: apiHeaders() });
    if (res.status === 401) {
      document.getElementById("pinMask").classList.remove("hidden");
      setSync("未解鎖", false);
      return;
    }
    const data = await res.json();
    if (!data.ok) {
      setSync("讀取失敗", false);
      return;
    }
    DASH_DATA = data;
    renderAll();
    setSync("已同步");
  } catch (e) {
    setSync("離線", false);
  }
}

function selectMarketSub(sub, stockTk = "") {
  ACTIVE_SUB = sub;
  if (stockTk) ACTIVE_STOCK_TK = stockTk;
  document.getElementById("subTabUS").classList.toggle("active", sub === "US");
  document.getElementById("subTabGOLD").classList.toggle("active", sub === "GOLD");
  document.getElementById("subTabSTOCK").classList.toggle("active", sub === "STOCK");
  document.getElementById("watchlistPanel").classList.toggle("hidden", sub !== "STOCK");
  renderMarketSection();
  renderRuleSummaryBar();
}

function renderRuleSummaryBar() {
  const rules = DASH_DATA.rules || [];
  const l1Cnt = rules.filter(r => r.layer === "L1").length;
  const targetKey = ACTIVE_SUB === "STOCK" ? (ACTIVE_STOCK_TK || "STOCK") : ACTIVE_SUB;
  const l2Cnt = rules.filter(r => r.layer === "L2" && r.target === targetKey).length;
  const l3Cnt = rules.filter(r => r.layer === "L3").length;
  const el = document.getElementById("activeRuleSummary");
  if (el) {
    el.textContent = "Macro " + l1Cnt + " 條 ｜ " + targetKey + " 專屬 " + l2Cnt + " 條 ｜ 實驗室 " + l3Cnt + " 條";
  }
}

function renderMarketSection() {
  const watch = DASH_DATA.watchlist || [];
  document.getElementById("watchCountBadge").textContent = watch.length;
  if (!ACTIVE_STOCK_TK && watch.length) ACTIVE_STOCK_TK = watch[0].ticker;

  const wBox = document.getElementById("watchlistItems");
  if (wBox) {
    wBox.innerHTML = watch.length ? watch.map(w => {
      const act = (ACTIVE_SUB === "STOCK" && ACTIVE_STOCK_TK === w.ticker) ? "border-color:var(--primary);" : "";
      return '<div class="rule-box" style="display:flex;justify-content:space-between;align-items:center;gap:8px;' + act + '">'
        + '<div style="flex:1;cursor:pointer;" onclick="selectMarketSub(\'STOCK\', \'' + w.ticker + '\')">'
        + '<span class="badge">' + w.ticker + '</span> <span style="font-size:13px;font-weight:700;">' + (w.note || "觀察中") + '</span></div>'
        + '<button class="btn btn-danger btn-sm" onclick="deleteWatchlist(' + w.row + ')">移除</button></div>';
    }).join("") : '<div class="muted">暫無觀察股，新增後會自動納入開市前推演與財報日曆</div>';
  }

  const titleEl = document.getElementById("currentTargetTitle");
  let records = [];
  if (ACTIVE_SUB === "US") {
    titleEl.textContent = "🇺🇸 美股大市 (SPY) 推演控制";
    records = (DASH_DATA.market_records || []).filter(r => r.target === "MARKET");
  } else if (ACTIVE_SUB === "GOLD") {
    titleEl.textContent = "🥇 金價走勢 (GC=F) 推演控制";
    records = (DASH_DATA.market_records || []).filter(r => r.target === "GOLD");
  } else {
    const tk = ACTIVE_STOCK_TK || "尚未選擇";
    titleEl.textContent = "📌 觀察股 (" + tk + ") 推演控制";
    records = (DASH_DATA.stock_records || []).filter(r => !ACTIVE_STOCK_TK || r.target === ACTIVE_STOCK_TK);
  }

  document.getElementById("recCountLabel").textContent = records.length + " 筆";
  const recEl = document.getElementById("recordsContainer");
  if (!records.length) {
    recEl.innerHTML = '<div class="muted">暫無紀錄，點擊上方「開市前推演」即可生成並記錄基準指數</div>';
    return;
  }

  recEl.innerHTML = records.map(r => {
    const refMatch = (r.pre_analysis || "").match(/^\[基準[^\]]+\]/);
    const refBadge = refMatch ? '<span class="badge badge-gold">' + refMatch[0].replace(/[\[\]]/g, "") + '</span> ' : '';
    const cleanPre = (r.pre_analysis || "").replace(/^\[基準[^\]]+\]\s*/, "");
    return '<div class="log-item">'
      + '<div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-bottom:5px;">'
      + '<span style="font-weight:800;font-size:13.5px;">' + r.date + '</span>'
      + '<span class="badge">' + r.target + '</span>'
      + refBadge
      + pctBadgeHtml("預測 " + r.pre_dir, r.pre_pct)
      + (r.post_pct ? pctBadgeHtml("實際", r.post_pct) : '<span class="muted">待收市覆盤</span>')
      + '</div>'
      + '<div style="font-size:13px;line-height:1.5;margin-bottom:4px;">' + cleanPre + '</div>'
      + (r.post_analysis ? '<div style="font-size:12.5px;color:#cbd5e1;background:var(--bg);padding:7px 9px;border-radius:8px;margin-top:4px;"><b>🌃 收市覆盤：</b>' + r.post_analysis + '</div>' : '')
      + (r.lesson ? '<div style="font-size:12px;color:var(--gold);margin-top:4px;">💡 結論：' + r.lesson + '</div>' : '')
      + '</div>';
  }).join("");
}

function renderCalendarSection() {
  const cfg = DASH_DATA.config || {};
  document.getElementById("calSyncLabel").textContent = cfg.cal_sync_status || "包含宏觀數據與觀察股財報日";
  const list = DASH_DATA.calendar || [];
  const el = document.getElementById("calendarContainer");
  if (!list.length) {
    el.innerHTML = '<div class="muted">暫無日曆資料，請按右上「🔄 同步中文日曆」</div>';
    return;
  }
  el.innerHTML = list.map(c => {
    const isStock = c.ticker && c.ticker !== "MACRO";
    return '<div class="log-item">'
      + '<div style="display:flex;align-items:center;gap:6px;margin-bottom:3px;">'
      + '<span style="font-weight:800;font-size:13px;">' + c.date + '</span>'
      + '<span class="badge ' + (isStock ? 'badge-gold' : '') + '">' + (isStock ? '觀察股 ' + c.ticker : c.event_type) + '</span>'
      + '</div>'
      + '<div style="font-weight:700;font-size:13.5px;">' + c.title + '</div>'
      + '<div class="muted" style="margin-top:2px;">' + c.impact_note + '</div>'
      + '</div>';
  }).join("");
}
'''
# === END: quant_app.py (第 5 段 - 前端 JS 核心狀態、市場觀察 0.00%+基準價與中文日曆渲染) ===

# === START: quant_app.py (第 6 段 - 三層規則引擎編輯、L3 一鍵升級與參數設定 JS) ===
QUANT_JS_PART2 = r'''
function renderRulesEngine() {
  const rules = DASH_DATA.rules || [];
  const cfg = DASH_DATA.config || {};
  const threshold = parseInt(cfg.promote_threshold || "3", 10) || 3;

  // L1 Macro
  const l1 = rules.filter(r => r.layer === "L1");
  document.getElementById("l1RulesList").innerHTML = l1.length
    ? l1.map(r => _ruleCardHtml(r, false, threshold)).join("")
    : '<div class="muted">尚未設定 Macro 全域鐵律，按右上「+ 新增 Macro」建立</div>';

  // L2 Filter Bar + List
  const l2All = rules.filter(r => r.layer === "L2");
  const targets = ["ALL", "US", "GOLD", ...new Set(l2All.map(r => r.target).filter(t => !["ALL", "US", "GOLD"].includes(t)))];
  if (!targets.includes(ACTIVE_L2_FILTER)) ACTIVE_L2_FILTER = "ALL";
  document.getElementById("l2FilterBar").innerHTML = targets.map(t => {
    const label = t === "ALL" ? "全部主體" : (t === "US" ? "🇺🇸 美股 (US)" : (t === "GOLD" ? "🥇 黃金 (GOLD)" : "📌 " + t));
    return '<button class="pill ' + (ACTIVE_L2_FILTER === t ? 'active' : '') + '" onclick="ACTIVE_L2_FILTER=\'' + t + '\';renderRulesEngine()">' + label + '</button>';
  }).join("");
  const l2Filtered = ACTIVE_L2_FILTER === "ALL" ? l2All : l2All.filter(r => r.target === ACTIVE_L2_FILTER);
  document.getElementById("l2RulesList").innerHTML = l2Filtered.length
    ? l2Filtered.map(r => _ruleCardHtml(r, false, threshold)).join("")
    : '<div class="muted">此分類暫無專屬規則</div>';

  // L3 Experimental Lab
  const l3 = rules.filter(r => r.layer === "L3");
  document.getElementById("l3RulesList").innerHTML = l3.length
    ? l3.map(r => _ruleCardHtml(r, true, threshold)).join("")
    : '<div class="muted">暫無待驗證規則（每日收市覆盤後若發現新規律會自動進入此處）</div>';

  // Config Inputs
  document.getElementById("cfgNewsHours").value = cfg.news_lookback_hours || "8";
  document.getElementById("cfgPromoteThreshold").value = cfg.promote_threshold || "3";
  document.getElementById("cfgNewsKeywords").value = cfg.news_keywords || "";
  document.getElementById("cfgCustomNote").value = cfg.custom_prompt_note || "";
}

function _ruleCardHtml(r, isL3, threshold) {
  const ready = isL3 && r.verify_count >= threshold;
  const vBadge = isL3
    ? '<span class="badge ' + (ready ? 'badge-gold' : 'badge-up') + '">驗證 ' + r.verify_count + '/' + threshold + ' 次</span>'
    : '';
  const promoteBtn = isL3
    ? '<button class="btn ' + (ready ? 'btn-gold' : 'btn-sub') + ' btn-sm" onclick="promoteRule(\'' + r.id + '\')">⬆️ 升級至 L2</button>'
    : '';
  return '<div class="rule-box">'
    + '<div style="display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:5px;">'
    + '<div style="display:flex;align-items:center;gap:5px;"><span class="badge">' + r.target + '</span>' + vBadge + '<span class="muted" style="font-size:11px;">' + (r.updated_at || "") + '</span></div>'
    + '<div style="display:flex;gap:4px;">' + promoteBtn
    + '<button class="btn btn-sub btn-sm" onclick="openRuleModal(\'' + r.id + '\')">✏️ 編輯</button>'
    + '<button class="btn btn-danger btn-sm" onclick="deleteRule(\'' + r.id + '\')">🗑️</button>'
    + '</div></div>'
    + '<div style="font-size:13px;line-height:1.5;">' + r.content + '</div>'
    + '</div>';
}

function onRuleLayerChange() {
  const layer = document.getElementById("editRuleLayer").value;
  document.getElementById("editRuleTargetRow").classList.toggle("hidden", layer === "L1");
}

function openRuleModal(ruleId, defLayer = "L1", defTarget = "ALL") {
  const existing = ruleId ? (DASH_DATA.rules || []).find(x => x.id === ruleId) : null;
  document.getElementById("ruleModalTitle").textContent = existing ? "✏️ 編輯規則 (" + existing.id + ")" : "➕ 新增規則";
  document.getElementById("editRuleId").value = existing ? existing.id : "";
  document.getElementById("editRuleVerify").value = existing ? existing.verify_count : 1;
  document.getElementById("editRuleLayer").value = existing ? existing.layer : defLayer;
  document.getElementById("editRuleTarget").value = existing ? existing.target : defTarget;
  document.getElementById("editRuleContent").value = existing ? existing.content : "";
  onRuleLayerChange();
  document.getElementById("ruleEditMask").classList.remove("hidden");
}

function closeRuleModal() {
  document.getElementById("ruleEditMask").classList.add("hidden");
}

async function saveRuleModal() {
  const id = document.getElementById("editRuleId").value.trim();
  const layer = document.getElementById("editRuleLayer").value;
  const target = layer === "L1" ? "ALL" : (document.getElementById("editRuleTarget").value.trim().toUpperCase() || "US");
  const content = document.getElementById("editRuleContent").value.trim();
  const verify_count = parseInt(document.getElementById("editRuleVerify").value || "1", 10);
  if (!content) return alert("請輸入規則內容");
  closeRuleModal();
  setSync("儲存規則...");
  const res = await fetch(BASE_PATH + "/api/rules", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "save", id, layer, target, content, verify_count })
  });
  const out = await res.json();
  if (!out.ok) return alert(out.error || "儲存失敗");
  await loadDash();
}

async function promoteRule(ruleId) {
  if (!confirm("確定將此規則升級推進「第二層 (L2) 主體專屬規則」？")) return;
  setSync("升級規則至 L2...");
  const res = await fetch(BASE_PATH + "/api/rules", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "promote", id: ruleId })
  });
  const out = await res.json();
  if (!out.ok) return alert(out.error || "升級失敗");
  await loadDash();
}

async function deleteRule(ruleId) {
  if (!confirm("確定刪除此規則？")) return;
  setSync("刪除規則...");
  const res = await fetch(BASE_PATH + "/api/rules", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "delete", id: ruleId })
  });
  await loadDash();
}

async function saveQuantConfig() {
  setSync("儲存設定...");
  const items = {
    news_lookback_hours: document.getElementById("cfgNewsHours").value.trim() || "8",
    promote_threshold: document.getElementById("cfgPromoteThreshold").value.trim() || "3",
    news_keywords: document.getElementById("cfgNewsKeywords").value.trim(),
    custom_prompt_note: document.getElementById("cfgCustomNote").value.trim()
  };
  await fetch(BASE_PATH + "/api/config", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ items })
  });
  await loadDash();
}

async function addWatchlist() {
  const ticker = document.getElementById("newWatchTicker").value.trim().toUpperCase();
  const note = document.getElementById("newWatchNote").value.trim();
  if (!ticker) return alert("請輸入股票代號");
  document.getElementById("newWatchTicker").value = "";
  document.getElementById("newWatchNote").value = "";
  setSync("加入觀察股...");
  await fetch(BASE_PATH + "/api/watchlist", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "add", ticker, note })
  });
  await loadDash();
}

async function deleteWatchlist(rowIdx) {
  if (!confirm("確定移除此觀察股？")) return;
  setSync("移除觀察股...");
  await fetch(BASE_PATH + "/api/watchlist", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "delete", row: rowIdx })
  });
  await loadDash();
}

async function triggerRun(action) {
  let ticker = "SPY", category = "INDEX";
  if (ACTIVE_SUB === "GOLD") { ticker = "GC=F"; category = "GOLD"; }
  else if (ACTIVE_SUB === "STOCK") {
    if (!ACTIVE_STOCK_TK) return alert("請先新增或點選一隻觀察股");
    ticker = ACTIVE_STOCK_TK;
    category = "STOCK";
  }
  setSync(action === "sync_cal" ? "同步中文日曆..." : (action === "pre" ? "開市前推演中..." : "收市覆盤中..."));
  const res = await fetch(BASE_PATH + "/api/run", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ action, ticker, category })
  });
  const out = await res.json();
  if (!out.ok) {
    setSync("執行失敗", false);
    return alert(out.error || "執行失敗");
  }
  await loadDash();
}

function renderAll() {
  renderRuleSummaryBar();
  renderMarketSection();
  renderCalendarSection();
  renderRulesEngine();
}

window.addEventListener("DOMContentLoaded", () => {
  const lastTab = localStorage.getItem("quant_last_tab") || "market";
  switchTab(lastTab);
  if (APP_PIN) {
    document.getElementById("pinMask").classList.add("hidden");
    loadDash();
  }
});
</script>
</body>
</html>'''

def render_quant_html():
    return f"""<!DOCTYPE html><html lang="zh-HK"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no"><title>Quant 量化系統</title><style>{QUANT_CSS}</style></head>{QUANT_HTML_BODY}{QUANT_JS_PART1}{QUANT_JS_PART2}"""
# === END: quant_app.py (第 6 段 - 三層規則引擎編輯、L3 一鍵升級與參數設定 JS) ===
