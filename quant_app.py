# === START: quant_app.py (第 1 段 - Blueprint 初始化、GAS 金鑰驗證讀寫與 Dashboard 數據聚合 API) ===
import os
import hmac
import re
import threading
import time
import requests
from flask import Blueprint, request, jsonify, Response
from quant_engine import (
    fmt_pct_str,
    load_quant_config,
    save_quant_config_item,
    ensure_default_rules,
    save_quant_rule,
    promote_rule_to_l2,
    delete_quant_rule,
    sync_online_calendar_engine,
    run_pre_market_prediction,
    run_post_market_reflection,
    run_quant_cron,
    get_et_date_str,
)

quant_bp = Blueprint("quant_bp", __name__)

# Fail closed: no hardcoded PIN / GAS secret fallbacks. Unset env => feature disabled.
QUANT_PIN = (os.environ.get("QUANT_PIN") or os.environ.get("PIN") or "").strip()
QUANT_GAS_URL = (os.environ.get("QUANT_GAS_URL") or "").strip()
QUANT_GAS_SECRET = (os.environ.get("QUANT_GAS_SECRET") or os.environ.get("GAS_API_SECRET") or "").strip()

TICKER_RE = re.compile(r"^[A-Z0-9.\-^=]{1,15}$")
CONFIG_WHITELIST = {
    "news_lookback_hours",
    "promote_threshold",
    "news_keywords",
    "custom_prompt_note",
    "cal_sync_status",
}
_GAS_GENERIC_ERROR = "GAS 服務暫時無法使用，請稍後再試"


class QuantGasError(Exception):
    """Raised when a GAS read fails (missing config, HTTP/GAS error, bad JSON)."""


# Per-process in-memory PIN rate limiting (not shared across workers/replicas).
_PIN_MAX_FAILURES = 5
_PIN_LOCK_SECONDS = 60
_pin_failures = {}  # ip -> {"fails": int, "locked_until": float}
_pin_lock = threading.Lock()


def _client_ip(req):
    return req.remote_addr or "unknown"


def _pin_ip_locked(req):
    ip = _client_ip(req)
    now = time.time()
    with _pin_lock:
        entry = _pin_failures.get(ip)
        if not entry:
            return False
        if entry.get("locked_until", 0) > now:
            return True
        if entry.get("locked_until"):
            # Lock expired: reset the counter.
            _pin_failures.pop(ip, None)
        return False


def _record_pin_failure(ip):
    now = time.time()
    with _pin_lock:
        entry = _pin_failures.get(ip) or {"fails": 0, "locked_until": 0}
        if entry.get("locked_until") and entry["locked_until"] <= now:
            entry = {"fails": 0, "locked_until": 0}
        entry["fails"] = int(entry.get("fails") or 0) + 1
        if entry["fails"] >= _PIN_MAX_FAILURES:
            entry["locked_until"] = now + _PIN_LOCK_SECONDS
        _pin_failures[ip] = entry
        if len(_pin_failures) > 10000:
            for k in [k for k, v in _pin_failures.items()
                      if not v.get("locked_until") or v["locked_until"] <= now]:
                _pin_failures.pop(k, None)


def _clear_pin_failures(ip):
    with _pin_lock:
        _pin_failures.pop(ip, None)


def _check_quant_pin(req):
    if not QUANT_PIN:
        return False
    if _pin_ip_locked(req):
        return False
    # Header or JSON body only -- never the query string (URLs get logged).
    p = req.headers.get("X-App-Pin") or req.headers.get("X-Pin") or ""
    if not p and req.is_json:
        body = req.get_json(silent=True) or {}
        if isinstance(body, dict):
            p = str(body.get("pin") or "")
    supplied = str(p).strip()
    if supplied and hmac.compare_digest(supplied.encode("utf-8"), QUANT_PIN.encode("utf-8")):
        _clear_pin_failures(_client_ip(req))
        return True
    if supplied:
        _record_pin_failure(_client_ip(req))
    return False


def _gas_error_response(exc):
    # Log detail server-side only; QuantGasError messages are sanitized
    # (no URL / secret / upstream body) by construction below.
    print(f"[quant] GAS error: {type(exc).__name__}: {exc}", flush=True)
    return jsonify({"ok": False, "error": _GAS_GENERIC_ERROR}), 502


def q_gas_get(sheet_name):
    if not QUANT_GAS_URL or not QUANT_GAS_SECRET:
        raise QuantGasError("GAS URL/secret not configured")
    try:
        r = requests.get(
            QUANT_GAS_URL,
            params={"key": QUANT_GAS_SECRET, "sheet": sheet_name},
            timeout=15
        )
        r.raise_for_status()
        j = r.json()
    except QuantGasError:
        raise
    except Exception as e:
        # Do not include str(e): request errors may embed the URL incl. key.
        raise QuantGasError(f"GAS GET failed for sheet {sheet_name!r}: {type(e).__name__}") from e
    if not isinstance(j, dict) or j.get("status") != "success":
        raise QuantGasError(f"GAS GET returned non-success status for sheet {sheet_name!r}")
    rows = j.get("rows")
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise QuantGasError(f"GAS GET returned non-list rows for sheet {sheet_name!r}")
    return rows


def q_gas_post(payload):
    if not QUANT_GAS_URL or not QUANT_GAS_SECRET:
        return {"status": "error", "message": "GAS not configured"}
    try:
        body = dict(payload)
        body["key"] = QUANT_GAS_SECRET
        r = requests.post(QUANT_GAS_URL, json=body, timeout=20)
        r.raise_for_status()
        j = r.json()
        if not isinstance(j, dict):
            return {"status": "error", "message": "GAS request failed"}
        return j
    except Exception as e:
        print(f"[quant] GAS POST failed: {type(e).__name__}", flush=True)
        return {"status": "error", "message": "GAS request failed"}


@quant_bp.route("/")
@quant_bp.route("/app")
def quant_home():
    return Response(render_quant_html(), mimetype="text/html")


@quant_bp.route("/api/auth", methods=["POST"])
def quant_auth():
    if _pin_ip_locked(request):
        return jsonify({"ok": False, "error": "嘗試次數過多，請稍後再試"}), 429
    if _check_quant_pin(request):
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "PIN 碼錯誤"}), 401


@quant_bp.route("/api/dash", methods=["GET"])
def quant_dash():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    try:
        cfg, _ = load_quant_config(q_gas_get)
        watch_rows = q_gas_get("Watchlist") or []
        watchlist = []
        tickers = []
        for w in watch_rows:
            tk = str(w.get("Ticker") or "").strip().upper()
            if tk and tk != "TICKER":
                tickers.append(tk)
                watchlist.append({
                    "row": w.get("_row"),
                    "ticker": tk,
                    "asset_type": str(w.get("Asset_Type") or "STOCK").strip(),
                    "added_date": str(w.get("Added_Date") or "").strip()
                })

        rules = ensure_default_rules(q_gas_get, q_gas_post, tickers)
        stk_logs = q_gas_get("Stock_Logs") or []
        mkt_logs = q_gas_get("Market_Logs") or []
        cal_rows = q_gas_get("Catalyst_Calendar") or []

        def _first(r, *keys):
            for k in keys:
                if r.get(k) not in (None, ""):
                    return r.get(k)
            return ""

        def _norm_log(r):
            dt = str(r.get("Date") or "").strip()[:10]
            tk = str(r.get("Ticker") or r.get("Category") or "").strip().upper()
            if tk == "MARKET":
                tk = "SPY"
            elif tk == "GOLD":
                tk = "GC=F"
            return {
                "row": r.get("_row"),
                "date": dt,
                "ticker": tk,
                "pre_dir": str(r.get("Pre_Pred_Dir") or ""),
                "pre_pct": fmt_pct_str(r.get("Pre_Pred_Pct")),
                "pre_analysis": str(r.get("Pre_Analysis") or ""),
                "post_pct": fmt_pct_str(r.get("Post_Actual_Pct")),
                "post_analysis": str(r.get("Post_Analysis") or ""),
                "lesson": str(r.get("Reflection_Lesson") or ""),
                "updated_at": str(r.get("Updated_At") or ""),
                "status": str(r.get("Status") or ""),
                "pred_30d_dir": str(_first(r, "Pred_30D_Dir", "Pred_30d_Dir", "Pre_30D_Dir") or ""),
                "pred_30d_pct": fmt_pct_str(_first(r, "Pred_30D_Pct", "Pred_30d_Pct", "Pre_30D_Pct")),
                "engine": str(r.get("Engine") or ""),
                "log_id": _first(r, "Log_ID", "Log_Id", "LogID"),
            }

        records = [_norm_log(r) for r in reversed(stk_logs[-80:]) if r.get("Date")]
        for r in reversed(mkt_logs[-40:]):
            if r.get("Date"):
                records.append(_norm_log(r))
        records.sort(key=lambda x: x["date"], reverse=True)

        calendar = []
        for c in cal_rows:
            dt = str(c.get("Date") or "").strip()[:10]
            title = str(c.get("Title") or "").strip()
            if dt and title and dt != "Date":
                calendar.append({
                    "date": dt,
                    "ticker": str(c.get("Ticker") or "MACRO").upper(),
                    "event_type": str(c.get("Event_Type") or "重要事件"),
                    "title": title,
                    "impact_note": str(c.get("Impact_Note") or "")
                })
        calendar.sort(key=lambda x: x["date"])

        return jsonify({
            "ok": True,
            "config": cfg,
            "rules": rules,
            "watchlist": watchlist,
            "records": records,
            "calendar": calendar
        })
    except QuantGasError as e:
        return _gas_error_response(e)
# === END: quant_app.py (第 1 段 - Blueprint 初始化、GAS 金鑰驗證讀寫與 Dashboard 數據聚合 API) ===




# === START: quant_app.py (第 2 段 - 規則 CRUD、升級、Macro設定、Watchlist增刪與推演覆盤 API) ===
@quant_bp.route("/api/rules", methods=["POST"])
def quant_rules_api():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "Invalid request"}), 400
    sub = str(body.get("sub_action") or "save").strip()
    try:
        if sub == "delete":
            return jsonify(delete_quant_rule(q_gas_get, q_gas_post, body.get("id")))
        if sub == "promote":
            return jsonify(promote_rule_to_l2(q_gas_get, q_gas_post, body.get("id")))

        layer = str(body.get("layer") or "L1").strip().upper()
        target = str(body.get("target") or "ALL").strip().upper()
        if not ((layer == "L1" and target == "ALL") or TICKER_RE.fullmatch(target)):
            return jsonify({"ok": False, "error": "股票代號格式不正確"}), 400
        raw_verify = body.get("verify_count")
        if raw_verify in (None, ""):
            verify_count = 0
        elif isinstance(raw_verify, bool):
            return jsonify({"ok": False, "error": "verify_count 格式不正確"}), 400
        else:
            try:
                verify_count = int(raw_verify)
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "verify_count 格式不正確"}), 400

        out = save_quant_rule(
            q_gas_get, q_gas_post,
            rule_id=str(body.get("id") or "").strip(),
            layer=layer,
            target=target,
            content=str(body.get("content") or "").strip(),
            verify_count=verify_count,
            status=str(body.get("status") or "active").strip()
        )
        return jsonify(out), (200 if out.get("ok") else 400)
    except QuantGasError as e:
        return _gas_error_response(e)


@quant_bp.route("/api/config", methods=["POST"])
def quant_config_api():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "Invalid request"}), 400
    items = body.get("items")
    if not isinstance(items, dict):
        return jsonify({"ok": False, "error": "items 格式不正確"}), 400
    if any(k not in CONFIG_WHITELIST for k in items):
        return jsonify({"ok": False, "error": "不支援的設定項目"}), 400
    try:
        for k, v in items.items():
            save_quant_config_item(q_gas_get, q_gas_post, k, v)
    except QuantGasError as e:
        return _gas_error_response(e)
    return jsonify({"ok": True})


@quant_bp.route("/api/watchlist", methods=["POST"])
def quant_watchlist_api():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "Invalid request"}), 400
    sub = str(body.get("sub_action") or "add").strip()
    try:
        if sub == "delete":
            raw_row = body.get("row")
            if isinstance(raw_row, bool):
                return jsonify({"ok": False, "error": "row 格式不正確"}), 400
            try:
                row_idx = int(raw_row or 0)
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "row 格式不正確"}), 400
            if row_idx >= 2:
                out = q_gas_post({"sheet": "Watchlist", "action": "delete", "row": row_idx})
                if isinstance(out, dict) and out.get("status") == "error":
                    return _gas_error_response(QuantGasError("GAS POST delete Watchlist failed"))
            return jsonify({"ok": True})

        tk = str(body.get("ticker") or "").strip().upper()
        if not tk:
            return jsonify({"ok": False, "error": "請輸入股票代號"}), 400
        if not TICKER_RE.fullmatch(tk):
            return jsonify({"ok": False, "error": "股票代號格式不正確"}), 400
        atype = str(body.get("asset_type") or ("index" if tk in ("SPY", "QQQ") else ("Gold" if tk == "GC=F" else "STOCK"))).strip()
        out = q_gas_post({
            "sheet": "Watchlist",
            "action": "append",
            "data": {
                "Ticker": tk,
                "Asset_Type": atype,
                "Added_Date": get_et_date_str()
            }
        })
        if isinstance(out, dict) and out.get("status") == "error":
            return _gas_error_response(QuantGasError("GAS POST append Watchlist failed"))
        ensure_default_rules(q_gas_get, q_gas_post, [tk])
        return jsonify({"ok": True})
    except QuantGasError as e:
        return _gas_error_response(e)


@quant_bp.route("/api/run", methods=["POST"])
def quant_run_api():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "Invalid request"}), 400
    action = str(body.get("action") or "pre").strip()
    ticker = str(body.get("ticker") or "SPY").strip().upper()
    cat = str(body.get("category") or "STOCK").strip().upper()
    if not TICKER_RE.fullmatch(ticker):
        return jsonify({"ok": False, "error": "股票代號格式不正確"}), 400
    try:
        if action == "sync_cal":
            return jsonify(sync_online_calendar_engine(q_gas_get, q_gas_post, trigger_label="手動同步"))
        if action == "post":
            return jsonify(run_post_market_reflection(q_gas_get, q_gas_post, ticker, asset_category=cat))
        return jsonify(run_pre_market_prediction(q_gas_get, q_gas_post, ticker, asset_category=cat))
    except QuantGasError as e:
        return _gas_error_response(e)


@quant_bp.route("/api/cron/<mode>", methods=["GET", "POST"])
def quant_cron_api(mode):
    # Secret only from CRON_SECRET env (no PIN fallback); fail closed if unset.
    # Header only (X-Cron-Secret, legacy X-Cron-Key) -- never ?key= query.
    secret = (os.environ.get("CRON_SECRET") or "").strip()
    if not secret:
        return jsonify({"ok": False, "error": "Cron not configured"}), 503
    req_key = request.headers.get("X-Cron-Secret") or request.headers.get("X-Cron-Key") or ""
    if not hmac.compare_digest(str(req_key).strip().encode("utf-8"), secret.encode("utf-8")):
        return jsonify({"ok": False, "error": "Forbidden"}), 403
    try:
        return jsonify(run_quant_cron(q_gas_get, q_gas_post, mode="post" if mode == "post" else "pre"))
    except QuantGasError as e:
        return _gas_error_response(e)
# === END: quant_app.py (第 2 段 - 規則 CRUD、升級、Macro設定、Watchlist增刪與推演覆盤 API) ===

# === START: quant_app.py (第 3 段 - 淺色 / 深色雙色主題高對比 CSS 樣式) ===
QUANT_CSS = r'''
:root {
  --bg: #f1f5f9;
  --card: #ffffff;
  --border: #cbd5e1;
  --text: #0f172a;
  --muted: #64748b;
  --primary: #2563eb;
  --primary-soft: rgba(37,99,235,0.10);
  --up: #059669;
  --up-soft: rgba(5,150,105,0.12);
  --down: #dc2626;
  --down-soft: rgba(220,38,38,0.12);
  --gold: #d97706;
  --gold-soft: rgba(217,119,6,0.14);
}
body.dark {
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
body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); padding-bottom: 76px; transition: background 0.2s, color 0.2s; }
.topbar { position: sticky; top: 0; z-index: 50; background: var(--card); border-bottom: 1px solid var(--border); padding: 10px 14px; display: flex; justify-content: space-between; align-items: center; }
.container { max-width: 680px; margin: 0 auto; padding: 12px; }
.card { background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 12px; margin-bottom: 12px; }
.card-hd { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px; }
.title { font-weight: 800; font-size: 15px; }
.muted { color: var(--muted); font-size: 12px; }
.row { display: flex; gap: 6px; margin-bottom: 8px; }
input, select, textarea { width: 100%; background: var(--bg); color: var(--text); border: 1px solid var(--border); border-radius: 9px; padding: 8px 10px; font-size: 13px; font-family: inherit; }
textarea { resize: vertical; }
.btn { background: var(--primary); color: #fff; border: none; border-radius: 9px; padding: 8px 12px; font-size: 13px; font-weight: 700; cursor: pointer; }
.btn-sub { background: rgba(148,163,184,0.16); color: var(--text); }
.btn-gold { background: var(--gold); color: #fff; }
.btn-danger { background: var(--down-soft); color: var(--down); }
.btn-sm { padding: 4px 9px; font-size: 11.5px; }
.pill-bar { display: flex; gap: 6px; overflow-x: auto; padding-bottom: 4px; margin-bottom: 10px; }
.pill { background: var(--card); color: var(--muted); border: 1px solid var(--border); border-radius: 999px; padding: 6px 13px; font-size: 12.5px; font-weight: 700; white-space: nowrap; cursor: pointer; }
.pill.active { background: var(--primary); color: #fff; border-color: var(--primary); }
.seg-bar { display: flex; background: var(--bg); border: 1px solid var(--border); border-radius: 10px; padding: 3px; margin-bottom: 10px; }
.seg-btn { flex: 1; background: none; border: none; color: var(--muted); padding: 7px; font-size: 13px; font-weight: 800; border-radius: 8px; cursor: pointer; }
.seg-btn.active { background: var(--card); color: var(--primary); box-shadow: 0 1px 3px rgba(0,0,0,0.12); }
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
.modal-mask { position: fixed; inset: 0; z-index: 100; background: rgba(0,0,0,0.65); display: flex; align-items: center; justify-content: center; padding: 14px; }
.modal-box { background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 14px; width: 100%; max-width: 420px; }
'''
# === END: quant_app.py (第 3 段 - 淺色 / 深色雙色主題高對比 CSS 樣式) ===

# === START: quant_app.py (第 4 段 - 主 HTML 骨架：富途風格自選股雙子頁、Macro 獨立頁與重要日曆) ===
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

<!-- 規則新增/編輯彈窗 -->
<div id="ruleEditMask" class="modal-mask hidden">
  <div class="modal-box">
    <div class="card-hd">
      <span class="title" id="ruleModalTitle">✏️ 編輯規則</span>
      <button class="btn btn-sub btn-sm" onclick="closeRuleModal()">✕</button>
    </div>
    <input type="hidden" id="editRuleId">
    <input type="hidden" id="editRuleVerify" value="0">
    <div class="row">
      <select id="editRuleLayer" onchange="onRuleLayerChange()">
        <option value="L1">第一層：Macro 開市前必須分析條件 (ALL)</option>
        <option value="L2">第二層：自選股專屬規則 (L2)</option>
        <option value="L3">第三層：收市覆盤累積規律 (L3 待驗證)</option>
      </select>
    </div>
    <div class="row" id="editRuleTargetRow">
      <input type="text" id="editRuleTarget" placeholder="股票代號（如 SPY / GC=F / NVDA）">
    </div>
    <div class="row">
      <textarea id="editRuleContent" rows="4" placeholder="輸入具體分析條件或交易規律..."></textarea>
    </div>
    <div class="row" style="justify-content:flex-end;margin-bottom:0;">
      <button class="btn btn-sub" onclick="closeRuleModal()">取消</button>
      <button class="btn" onclick="saveRuleModal()">💾 儲存</button>
    </div>
  </div>
</div>

<!-- 自選股管理彈窗 -->
<div id="watchMask" class="modal-mask hidden">
  <div class="modal-box">
    <div class="card-hd">
      <span class="title">⭐ 管理自選股清單</span>
      <button class="btn btn-sub btn-sm" onclick="toggleWatchModal(false)">✕</button>
    </div>
    <div class="row">
      <input type="text" id="newWatchTicker" placeholder="輸入股票代號（如 TSLA / QQQ）">
      <select id="newWatchType" style="max-width:110px;">
        <option value="STOCK">STOCK</option>
        <option value="index">index</option>
        <option value="Gold">Gold</option>
      </select>
      <button class="btn btn-sm" style="white-space:nowrap;" onclick="addWatchlist()">+ 加入</button>
    </div>
    <div id="watchManageList" style="max-height:240px;overflow-y:auto;"></div>
  </div>
</div>

<div class="topbar">
  <div style="display:flex;align-items:center;gap:8px;">
    <span style="font-weight:800;font-size:16px;">📈 Quant</span>
    <span class="badge" id="syncBadge">就緒</span>
  </div>
  <div style="display:flex;gap:6px;">
    <button class="btn btn-sub btn-sm" id="themeBtn" onclick="toggleTheme()">🌙</button>
    <button class="btn btn-sub btn-sm" onclick="loadDash()">🔄 同步</button>
  </div>
</div>

<div class="container">
  <!-- 主分頁 1：自選股（每隻股票內設 2 頁：相關規則 + 推演覆盤） -->
  <div id="page-watch" class="page active">
    <div style="display:flex;align-items:center;gap:6px;margin-bottom:8px;">
      <div class="pill-bar" id="watchTickerBar" style="flex:1;margin-bottom:0;"></div>
      <button class="btn btn-sub btn-sm" style="white-space:nowrap;" onclick="toggleWatchModal(true)">+ 自選股</button>
    </div>

    <!-- 當前股票頂部操作列 -->
    <div class="card" style="padding:10px 12px;">
      <div class="card-hd" style="margin-bottom:8px;">
        <div>
          <span class="title" id="activeTickerHeader">SPY</span>
          <span class="badge" id="activeTickerType" style="margin-left:4px;">index</span>
        </div>
        <span class="muted" id="activeTickerAdded"></span>
      </div>
      <div class="row" style="margin-bottom:0;">
        <button class="btn" style="flex:1;" onclick="triggerRun('pre')">🌅 開市前推演</button>
        <button class="btn btn-sub" style="flex:1;" onclick="triggerRun('post')">🌃 收市覆盤 (8H新聞)</button>
      </div>
    </div>

    <!-- 每個股票的 2 個子分頁切換 -->
    <div class="seg-bar">
      <button class="seg-btn active" id="subBtnRules" onclick="selectStockSubPage('rules')">📜 相關規則 (L2 / L3)</button>
      <button class="seg-btn" id="subBtnLogs" onclick="selectStockSubPage('logs')">📈 開市推演與收市覆盤</button>
    </div>

    <!-- 子分頁 1：該股票的第二層 + 第三層規則 -->
    <div id="stockSubRules">
      <div class="card" style="border-left:4px solid var(--primary);">
        <div class="card-hd">
          <div>
            <span class="badge">第二層 L2</span>
            <span class="title" style="margin-left:4px;" id="l2CardTitle">SPY 專屬規則</span>
          </div>
          <button class="btn btn-sm" onclick="openRuleModal(null, 'L2', ACTIVE_TICKER)">+ 新增規則</button>
        </div>
        <div id="stockL2List"></div>
      </div>

      <div class="card" style="border-left:4px solid var(--up);">
        <div class="card-hd">
          <div>
            <span class="badge badge-up">第三層 L3</span>
            <span class="title" style="margin-left:4px;">開市 VS 收市累積規律</span>
          </div>
          <button class="btn btn-sub btn-sm" onclick="openRuleModal(null, 'L3', ACTIVE_TICKER)">+ 手動加入</button>
        </div>
        <div class="muted" style="margin-bottom:8px;">收市覆盤自動提煉並累計驗證次數；達標後按「⬆️ 升級至 L2」納入上方正式規則。</div>
        <div id="stockL3List"></div>
      </div>
    </div>

    <!-- 子分頁 2：該股票的開市前推演 + 收市覆盤（可選 即日 / 30D） -->
    <div id="stockSubLogs" class="hidden">
      <div class="card">
        <div class="card-hd">
          <div class="pill-bar" style="margin-bottom:0;">
            <button class="pill active" id="horizon1dBtn" onclick="selectHorizon('1D')">⚡ 即日 (1D)</button>
            <button class="pill" id="horizon30dBtn" onclick="selectHorizon('30D')">📆 30D 趨勢</button>
          </div>
          <span class="muted" id="stockLogCount">0 筆</span>
        </div>
        <div id="stockLogsContainer"><div class="muted">載入中...</div></div>
      </div>
    </div>
  </div>

  <!-- 主分頁 2：Macro（第一層全域規則：開市前推演必備分析條件） -->
  <div id="page-macro" class="page">
    <div class="card" style="border-left:4px solid var(--gold);">
      <div class="card-hd">
        <div>
          <span class="badge badge-gold">第一層 L1 · Applied for All</span>
          <div class="title" style="margin-top:4px;">🌐 Macro 開市前推演必須分析條件</div>
        </div>
        <button class="btn btn-gold btn-sm" onclick="openRuleModal(null, 'L1', 'ALL')">+ 新增條件</button>
      </div>
      <div class="muted" style="margin-bottom:10px;">自選清單上所有股票在執行開市前推演時，均會強制先執行以下條件（可直接點擊修改）：</div>
      <div id="macroL1List"></div>
    </div>

    <div class="card">
      <div class="card-hd">
        <span class="title">⚙️ 覆盤與新聞抓取參數</span>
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
          <div class="muted" style="margin-bottom:3px;">環球財經新聞搜尋關鍵字</div>
          <input type="text" id="cfgNewsKeywords">
        </div>
      </div>
      <div class="row">
        <div style="width:100%;">
          <div class="muted" style="margin-bottom:3px;">額外全域分析提示</div>
          <textarea id="cfgCustomNote" rows="2"></textarea>
        </div>
      </div>
      <button class="btn" style="width:100%;" onclick="saveQuantConfig()">💾 儲存 Macro 參數</button>
    </div>
  </div>

  <!-- 主分頁 3：重要日曆（未來 30 日繁體中文宏觀 + 自選股財報） -->
  <div id="page-cal" class="page">
    <div class="card">
      <div class="card-hd">
        <div>
          <div class="title">📅 未來 30 日重要日曆（繁體中文）</div>
          <div class="muted" id="calSyncLabel">Macro 1.2 與各股 2.2 日曆資料來源</div>
        </div>
        <button class="btn btn-sm" onclick="triggerRun('sync_cal')">🔄 同步日曆</button>
      </div>
      <div id="calendarContainer"><div class="muted">載入中...</div></div>
    </div>
  </div>
</div>

<nav class="nav-bar">
  <button class="nav-btn active" id="nav-watch" onclick="switchTab('watch')"><span>⭐</span>自選</button>
  <button class="nav-btn" id="nav-macro" onclick="switchTab('macro')"><span>🌐</span>Macro</button>
  <button class="nav-btn" id="nav-cal" onclick="switchTab('cal')"><span>📅</span>重要日曆</button>
</nav>
'''
# === END: quant_app.py (第 4 段 - 主 HTML 骨架：富途風格自選股雙子頁、Macro 獨立頁與重要日曆) ===




# === START: quant_app.py (第 5 段 - 前端 JS 核心狀態、自選股切換與三段式統一氣泡卡片渲染) ===
QUANT_JS_PART1 = r'''<script>
const BASE_PATH = "/quant";
let APP_PIN = localStorage.getItem("quant_pin") || "";
let DASH_DATA = { config: {}, rules: [], watchlist: [], records: [], calendar: [] };
let ACTIVE_TICKER = localStorage.getItem("quant_active_ticker") || "";
let STOCK_SUB_PAGE = localStorage.getItem("quant_stock_sub") || "rules";
let ACTIVE_HORIZON = "1D";

function apiHeaders() {
  return { "Content-Type": "application/json", "X-App-Pin": APP_PIN };
}

function setSync(txt, ok = true) {
  const el = document.getElementById("syncBadge");
  if (!el) return;
  el.textContent = txt;
  el.style.color = ok ? "var(--up)" : "var(--down)";
}

function toggleTheme() {
  const isDark = document.body.classList.toggle("dark");
  localStorage.setItem("quant_theme", isDark ? "dark" : "light");
  const btn = document.getElementById("themeBtn");
  if (btn) btn.textContent = isDark ? "☀️" : "🌙";
}

function initTheme() {
  const saved = localStorage.getItem("quant_theme") || "dark";
  const isDark = saved === "dark";
  document.body.classList.toggle("dark", isDark);
  const btn = document.getElementById("themeBtn");
  if (btn) btn.textContent = isDark ? "☀️" : "🌙";
}

function escHtml(v) {
  return String(v === null || v === undefined ? "" : v)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function escJs(v) {
  // Escape for a single-quoted JS string inside a double-quoted HTML attribute.
  return String(v === null || v === undefined ? "" : v)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/\\/g, "\\\\").replace(/'/g, "\\'")
    .replace(/\r/g, "\\r").replace(/\n/g, "\\n");
}

function fmtPct(val) {
  if (val === null || val === undefined || String(val).trim() === "") return "";
  const s = String(val).trim();
  // Strict: value is already a percent; no multiply-by-100 guessing.
  if (!/^[+-]?(\d+(\.\d*)?|\.\d+)%?$/.test(s)) return "";
  const num = parseFloat(s.replace("%", ""));
  if (isNaN(num)) return "";
  return (num > 0 ? "+" : "") + num.toFixed(2) + "%";
}

function pctBadgeHtml(label, pctStr) {
  const clean = fmtPct(pctStr);
  if (!clean) return "";
  const isDown = clean.startsWith("-");
  return '<span class="badge ' + (isDown ? 'badge-down' : 'badge-up') + '">' + escHtml(label) + ' ' + escHtml(clean) + '</span>';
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

function selectStockSubPage(sub) {
  STOCK_SUB_PAGE = sub;
  localStorage.setItem("quant_stock_sub", sub);
  document.getElementById("subBtnRules").classList.toggle("active", sub === "rules");
  document.getElementById("subBtnLogs").classList.toggle("active", sub === "logs");
  document.getElementById("stockSubRules").classList.toggle("hidden", sub !== "rules");
  document.getElementById("stockSubLogs").classList.toggle("hidden", sub !== "logs");
}

function selectHorizon(h) {
  ACTIVE_HORIZON = h;
  document.getElementById("horizon1dBtn").classList.toggle("active", h === "1D");
  document.getElementById("horizon30dBtn").classList.toggle("active", h === "30D");
  renderStockLogs();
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

function selectWatchTicker(tk) {
  ACTIVE_TICKER = tk;
  localStorage.setItem("quant_active_ticker", tk);
  renderWatchSection();
}

function renderWatchSection() {
  const watch = DASH_DATA.watchlist || [];
  const bar = document.getElementById("watchTickerBar");
  if (!watch.length) {
    bar.innerHTML = '<span class="muted">尚無自選股，請按右側「+ 自選股」</span>';
    return;
  }
  if (!watch.some(w => w.ticker === ACTIVE_TICKER)) {
    ACTIVE_TICKER = watch[0].ticker;
  }

  bar.innerHTML = watch.map(w => {
    const act = w.ticker === ACTIVE_TICKER ? " active" : "";
    return '<button class="pill' + act + '" onclick="selectWatchTicker(\'' + escJs(w.ticker) + '\')">' + escHtml(w.ticker) + '</button>';
  }).join("");

  const curObj = watch.find(w => w.ticker === ACTIVE_TICKER) || watch[0];
  document.getElementById("activeTickerHeader").textContent = curObj.ticker;
  document.getElementById("activeTickerType").textContent = curObj.asset_type || "STOCK";
  document.getElementById("activeTickerAdded").textContent = curObj.added_date ? ("加入日期：" + curObj.added_date) : "";
  document.getElementById("l2CardTitle").textContent = curObj.ticker + " 專屬規則";

  renderStockRules(curObj.ticker);
  renderStockLogs();
}

function renderStockRules(tk) {
  const rules = DASH_DATA.rules || [];
  const cfg = DASH_DATA.config || {};
  const threshold = parseInt(cfg.promote_threshold || "3", 10) || 3;

  const l2 = rules.filter(r => r.layer === "L2" && r.target === tk);
  document.getElementById("stockL2List").innerHTML = l2.length
    ? l2.map((r, idx) => _ruleBoxHtml(r, "2." + (idx + 1), false, threshold)).join("")
    : '<div class="muted">暫無專屬規則</div>';

  const l3 = rules.filter(r => r.layer === "L3" && r.target === tk);
  document.getElementById("stockL3List").innerHTML = l3.length
    ? l3.map((r, idx) => _ruleBoxHtml(r, "3." + (idx + 1), true, threshold)).join("")
    : '<div class="muted">暫無待驗證規律（收市覆盤後若有新發現會自動累積於此）</div>';
}

function renderStockLogs() {
  const all = DASH_DATA.records || [];
  const list = all.filter(r => r.ticker === ACTIVE_TICKER);
  document.getElementById("stockLogCount").textContent = list.length + " 筆";
  const el = document.getElementById("stockLogsContainer");
  if (!list.length) {
    el.innerHTML = '<div class="muted">尚無 ' + escHtml(ACTIVE_TICKER) + ' 的推演紀錄，點擊上方「🌅 開市前推演」即可開始</div>';
    return;
  }

  el.innerHTML = list.map(r => {
    const rawPre = r.pre_analysis || "";
    const refMatch = rawPre.match(/^\[基準[^\]]+\]/);
    const refBadge = refMatch ? '<span class="badge badge-gold">' + escHtml(refMatch[0].replace(/[\[\]]/g, "")) + '</span> ' : '';
    const parts = rawPre.replace(/^\[基準[^\]]+\]\s*/, "").split("||");
    const part1d = (parts[0] || "").trim();
    const part30d = (parts[1] || "").trim();

    if (ACTIVE_HORIZON === "30D") {
      return '<div class="rule-box" style="margin-bottom:10px;">'
        + '<div style="display:flex;align-items:center;gap:6px;margin-bottom:6px;">'
        + '<span style="font-weight:800;font-size:13.5px;">📅 ' + escHtml(r.date) + '</span>' + refBadge + '</div>'
        + '<div style="font-size:13px;line-height:1.55;">' + escHtml(part30d || part1d || "當日未記錄 30D 展望") + '</div>'
        + '</div>';
    }

    const isNewsDriver = (r.post_analysis || "").includes("[新聞催化]");
    const isTechDriver = (r.post_analysis || "").includes("[技術面]");
    const driverBadge = isNewsDriver
      ? '<span class="badge badge-gold">📰 新聞催化</span>'
      : (isTechDriver ? '<span class="badge">📐 技術面</span>' : '');
    const cleanPost = (r.post_analysis || "").replace(/\[(新聞催化|技術面)\]\s*/g, "");

    // 三段式統一 Bubble：1. 開市前推演 -> 2. 收市覆盤 -> 3. 覆盤結果（同步進入第三層統計）
    return '<div class="rule-box" style="margin-bottom:12px;padding:11px 12px;">'
      + '<div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-bottom:8px;padding-bottom:6px;border-bottom:1px solid var(--border);">'
      + '<span style="font-weight:800;font-size:14px;">📅 ' + escHtml(r.date) + '</span>'
      + refBadge
      + pctBadgeHtml("預測 " + (r.pre_dir || ""), r.pre_pct)
      + (r.post_pct ? pctBadgeHtml("實際", r.post_pct) : '<span class="muted">待收市覆盤</span>')
      + driverBadge
      + '</div>'
      // Part 1: 開市前推演
      + '<div style="margin-bottom:8px;">'
      + '<div style="font-size:11.5px;font-weight:800;color:var(--primary);margin-bottom:2px;">1️⃣ 開市前推演</div>'
      + '<div style="font-size:13px;line-height:1.55;">' + escHtml(part1d || "無開市前推演紀錄") + '</div>'
      + '</div>'
      // Part 2: 收市覆盤
      + '<div style="margin-bottom:8px;padding-top:6px;border-top:1px dashed var(--border);">'
      + '<div style="font-size:11.5px;font-weight:800;color:var(--muted);margin-bottom:2px;">2️⃣ 收市覆盤（過去8H新聞比對）</div>'
      + '<div style="font-size:13px;line-height:1.55;">' + (cleanPost ? escHtml(cleanPost) : '<span class="muted">尚未執行收市覆盤</span>') + '</div>'
      + '</div>'
      // Part 3: 覆盤後的結果（同步於第三層統計）
      + '<div style="padding-top:6px;border-top:1px dashed var(--border);">'
      + '<div style="font-size:11.5px;font-weight:800;color:var(--up);margin-bottom:2px;">3️⃣ 覆盤結果（已納入第三層規律統計）</div>'
      + '<div style="font-size:13px;font-weight:600;line-height:1.5;color:var(--gold);">' + (r.lesson ? escHtml(r.lesson) : '<span class="muted">待收市後提煉結論</span>') + '</div>'
      + '</div>'
      + '</div>';
  }).join("");
}
'''
# === END: quant_app.py (第 5 段 - 前端 JS 核心狀態、自選股切換與三段式統一氣泡卡片渲染) ===


# === START: quant_app.py (第 6 段 - Macro頁、日曆渲染、規則編輯與 L3 推上L2/Drop 雙按鈕 JS) ===
QUANT_JS_PART2 = r'''
function _ruleBoxHtml(r, numPrefix, isL3, threshold) {
  const vCount = parseInt(r.verify_count, 10) || 0;
  const ready = isL3 && vCount >= threshold;
  const vTag = isL3
    ? ' <span class="badge ' + (ready ? 'badge-gold' : 'badge-up') + '">(' + vCount + '次)</span>'
    : '';
  const actionBtns = isL3
    ? '<button class="btn ' + (ready ? 'btn-gold' : 'btn-sub') + ' btn-sm" onclick="promoteRule(\'' + escJs(r.id) + '\')">⬆️ 推上 L2</button>'
      + '<button class="btn btn-sub btn-sm" onclick="openRuleModal(\'' + escJs(r.id) + '\')">✏️</button>'
      + '<button class="btn btn-danger btn-sm" onclick="deleteRule(\'' + escJs(r.id) + '\', true)">🗑️ Drop</button>'
    : '<button class="btn btn-sub btn-sm" onclick="openRuleModal(\'' + escJs(r.id) + '\')">✏️</button>'
      + '<button class="btn btn-danger btn-sm" onclick="deleteRule(\'' + escJs(r.id) + '\', false)">🗑️</button>';

  return '<div class="rule-box">'
    + '<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:6px;">'
    + '<div style="font-size:13.5px;line-height:1.5;flex:1;"><b>' + escHtml(numPrefix) + '</b> ' + escHtml(r.content) + vTag + '</div>'
    + '<div style="display:flex;gap:4px;flex-shrink:0;">' + actionBtns + '</div>'
    + '</div></div>';
}

function renderMacroPage() {
  const rules = DASH_DATA.rules || [];
  const cfg = DASH_DATA.config || {};
  const l1 = rules.filter(r => r.layer === "L1");
  document.getElementById("macroL1List").innerHTML = l1.length
    ? l1.map((r, idx) => _ruleBoxHtml(r, "1." + (idx + 1), false, 3)).join("")
    : '<div class="muted">尚未設定 Macro 分析條件</div>';

  document.getElementById("cfgNewsHours").value = cfg.news_lookback_hours || "8";
  document.getElementById("cfgPromoteThreshold").value = cfg.promote_threshold || "3";
  document.getElementById("cfgNewsKeywords").value = cfg.news_keywords || "";
  document.getElementById("cfgCustomNote").value = cfg.custom_prompt_note || "";
}

function renderCalendarSection() {
  const cfg = DASH_DATA.config || {};
  document.getElementById("calSyncLabel").textContent = cfg.cal_sync_status || "Macro 1.2 與各股 2.2 日曆資料來源";
  const list = DASH_DATA.calendar || [];
  const el = document.getElementById("calendarContainer");
  if (!list.length) {
    el.innerHTML = '<div class="muted">暫無日曆資料，請按右上「🔄 同步日曆」</div>';
    return;
  }
  el.innerHTML = list.map(c => {
    const isStock = c.ticker && c.ticker !== "MACRO";
    return '<div class="log-item">'
      + '<div style="display:flex;align-items:center;gap:6px;margin-bottom:3px;">'
      + '<span style="font-weight:800;font-size:13px;">' + escHtml(c.date) + '</span>'
      + '<span class="badge ' + (isStock ? 'badge-gold' : '') + '">' + escHtml(isStock ? c.ticker + ' 財報' : c.event_type) + '</span>'
      + '</div>'
      + '<div style="font-weight:700;font-size:13.5px;">' + escHtml(c.title) + '</div>'
      + '<div class="muted" style="margin-top:2px;">' + escHtml(c.impact_note) + '</div>'
      + '</div>';
  }).join("");
}

function onRuleLayerChange() {
  const layer = document.getElementById("editRuleLayer").value;
  document.getElementById("editRuleTargetRow").classList.toggle("hidden", layer === "L1");
}

function openRuleModal(ruleId, defLayer = "L1", defTarget = "ALL") {
  const existing = ruleId ? (DASH_DATA.rules || []).find(x => x.id === ruleId) : null;
  document.getElementById("ruleModalTitle").textContent = existing ? "✏️ 編輯規則" : "➕ 新增規則";
  document.getElementById("editRuleId").value = existing ? existing.id : "";
  document.getElementById("editRuleVerify").value = existing ? (parseInt(existing.verify_count, 10) || 0) : 0;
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
  const target = layer === "L1" ? "ALL" : (document.getElementById("editRuleTarget").value.trim().toUpperCase() || ACTIVE_TICKER);
  const content = document.getElementById("editRuleContent").value.trim();
  const verify_count = parseInt(document.getElementById("editRuleVerify").value || "0", 10) || 0;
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
  if (!confirm("確定將此規律推上「第二層 (L2) 專屬規則」？")) return;
  setSync("推上第二層 L2...");
  const res = await fetch(BASE_PATH + "/api/rules", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "promote", id: ruleId })
  });
  const out = await res.json();
  if (!out.ok) return alert(out.error || "升級失敗");
  await loadDash();
}

async function deleteRule(ruleId, isDrop = false) {
  const msg = isDrop ? "確定 Drop（淘汰並移除）此條待驗證規律？" : "確定刪除此規則？";
  if (!confirm(msg)) return;
  setSync(isDrop ? "Drop 規律..." : "刪除規則...");
  await fetch(BASE_PATH + "/api/rules", {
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

function toggleWatchModal(show) {
  const m = document.getElementById("watchMask");
  if (!m) return;
  if (show) {
    renderWatchManageList();
    m.classList.remove("hidden");
  } else {
    m.classList.add("hidden");
  }
}

function renderWatchManageList() {
  const watch = DASH_DATA.watchlist || [];
  document.getElementById("watchManageList").innerHTML = watch.map(w =>
    '<div class="rule-box" style="display:flex;justify-content:space-between;align-items:center;">'
    + '<div><b>' + escHtml(w.ticker) + '</b> <span class="badge">' + escHtml(w.asset_type) + '</span> <span class="muted">' + escHtml(w.added_date) + '</span></div>'
    + '<button class="btn btn-danger btn-sm" onclick="deleteWatchlist(' + (parseInt(w.row, 10) || 0) + ')">移除</button></div>'
  ).join("");
}

async function addWatchlist() {
  const ticker = document.getElementById("newWatchTicker").value.trim().toUpperCase();
  const asset_type = document.getElementById("newWatchType").value;
  if (!ticker) return alert("請輸入代號");
  document.getElementById("newWatchTicker").value = "";
  setSync("新增自選股...");
  await fetch(BASE_PATH + "/api/watchlist", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "add", ticker, asset_type })
  });
  ACTIVE_TICKER = ticker;
  await loadDash();
  renderWatchManageList();
}

async function deleteWatchlist(rowIdx) {
  if (!confirm("確定移除此自選股？")) return;
  setSync("移除自選股...");
  await fetch(BASE_PATH + "/api/watchlist", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "delete", row: rowIdx })
  });
  await loadDash();
  renderWatchManageList();
}

async function triggerRun(action) {
  const watch = DASH_DATA.watchlist || [];
  const curObj = watch.find(w => w.ticker === ACTIVE_TICKER) || { ticker: ACTIVE_TICKER || "SPY", asset_type: "STOCK" };
  setSync(action === "sync_cal" ? "同步日曆中..." : (action === "pre" ? "開市前推演中..." : "收市覆盤中..."));
  const res = await fetch(BASE_PATH + "/api/run", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ action, ticker: curObj.ticker, category: curObj.asset_type })
  });
  const out = await res.json();
  if (!out.ok) {
    setSync("執行失敗", false);
    return alert(out.error || "執行失敗");
  }
  if (action !== "sync_cal") selectStockSubPage("logs");
  await loadDash();
}

function renderAll() {
  renderWatchSection();
  renderMacroPage();
  renderCalendarSection();
}

window.addEventListener("DOMContentLoaded", () => {
  initTheme();
  selectStockSubPage(STOCK_SUB_PAGE);
  const lastTab = localStorage.getItem("quant_last_tab") || "watch";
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
# === END: quant_app.py (第 6 段 - Macro頁、日曆渲染、規則編號編輯與 L3 推上L2/Drop 雙按鈕 JS) ===


