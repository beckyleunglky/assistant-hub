# === START: quant_app.py (第 1 段 - 藍圖、PIN 驗證、暖焦糖金 PNG 圖示、SW 與兼容舊版 GAS 儀表板) ===
import os
import json
import zlib
import struct
import traceback
import urllib.request
from flask import Blueprint, request, jsonify, redirect, Response
from shared_core import (
    quant_gas,
    ask_ai,
    safe_json_extract,
    get_hk_date_str,
)
from notes_module import (
    parse_notes_sheet,
    handle_notes_action,
    NOTES_HTML_CARD,
    NOTES_JS_LOGIC,
)
from quant_engine import (
    get_et_date_str,
    get_et_time_str,
    fetch_quote_and_technicals,
    calc_us_trade_fee,
    run_pre_market_cycle,
    run_post_market_cycle,
)

quant_bp = Blueprint("quant", __name__)

def _make_quant_png_192():
    w, h = 192, 192
    bg = (15, 23, 42, 255)
    fg = (217, 119, 6, 255)
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            dist = ((x - 96) ** 2 + (y - 96) ** 2) ** 0.5
            is_ring = 42 <= dist <= 74
            raw.extend(fg if is_ring else bg)
    def chunk(tag, data):
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xffffffff)
    ihdr = struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")

def _check_quant_pin(req):
    expected_pin = os.environ.get("QUANT_PIN", "").strip()
    if not expected_pin:
        return True
    provided_pin = req.headers.get("X-App-Pin", "").strip()
    if not provided_pin and req.is_json:
        body = req.get_json(silent=True) or {}
        provided_pin = str(body.get("pin", "")).strip()
    if not provided_pin:
        provided_pin = req.args.get("pin", "").strip()
    return provided_pin == expected_pin

def _rows_to_dicts(values, sheet_name):
    if not values or not isinstance(values, list) or len(values) < 2:
        return []
    headers = [str(h).strip() for h in values[0]]
    out = []
    for idx, row in enumerate(values[1:], start=2):
        if not isinstance(row, list):
            continue
        obj = {"row_id": f"{sheet_name}:{idx}", "_row_index": idx}
        for i, h in enumerate(headers):
            obj[h] = row[i] if i < len(row) else ""
        out.append(obj)
    return out

def _fetch_legacy_quant_gas(url):
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}

@quant_bp.route("/")
def quant_root():
    return redirect("/quant/app")

@quant_bp.route("/sw.js")
def quant_sw():
    js = "self.addEventListener('install', e => self.skipWaiting()); self.addEventListener('activate', e => e.waitUntil(clients.claim())); self.addEventListener('fetch', e => {});"
    return Response(js, mimetype="application/javascript")

@quant_bp.route("/icon.png")
def quant_icon_png():
    return Response(_make_quant_png_192(), mimetype="image/png")

@quant_bp.route("/manifest.json")
def quant_manifest():
    manifest = {
        "name": "Quant",
        "short_name": "Quant",
        "start_url": "/quant/app",
        "scope": "/quant/",
        "display": "standalone",
        "background_color": "#0f172a",
        "theme_color": "#9a5b13",
        "icons": [
            {"src": "/quant/icon.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/quant/icon.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}
        ]
    }
    return Response(json.dumps(manifest, ensure_ascii=False), mimetype="application/manifest+json")

@quant_bp.route("/api/auth", methods=["POST"])
def quant_auth():
    if _check_quant_pin(request):
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "PIN 碼錯誤"}), 401

@quant_bp.route("/api/dash", methods=["GET"])
def quant_dash():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    try:
        force = request.args.get("force") == "1"
        if force:
            quant_gas.clear_cache()

        if not quant_gas.url:
            return jsonify({"ok": False, "error": "Missing QUANT_GAS_URL"}), 500

        target_sheets = [
            "Watchlist",
            "Stock_Projects",
            "Stock_Chats",
            "Market_Logs",
            "Stock_Logs",
            "Real_Trades",
            "Paper_Trades",
            "notes"
        ]
        sheets = quant_gas.read_multi_sheets(target_sheets, use_cache=not force)

        has_any = any(isinstance(v, list) and len(v) > 0 for v in sheets.values())
        if not has_any:
            legacy = _fetch_legacy_quant_gas(quant_gas.url)
            raw_sheets = legacy.get("sheets") if isinstance(legacy.get("sheets"), dict) else legacy
            if isinstance(raw_sheets, dict):
                lower_map = {str(k).lower(): v for k, v in raw_sheets.items()}
                for s_name in target_sheets:
                    val = raw_sheets.get(s_name) or lower_map.get(s_name.lower())
                    if isinstance(val, list):
                        if val and isinstance(val[0], dict):
                            sheets[s_name] = val
                        else:
                            sheets[s_name] = val

        def _norm(s_name):
            val = sheets.get(s_name, [])
            if val and isinstance(val[0], dict):
                return val
            return _rows_to_dicts(val, s_name)

        return jsonify({
            "ok": True,
            "watchlist": _norm("Watchlist"),
            "projects": _norm("Stock_Projects"),
            "chats": _norm("Stock_Chats"),
            "market_logs": list(reversed(_norm("Market_Logs"))),
            "stock_logs": list(reversed(_norm("Stock_Logs"))),
            "real_trades": list(reversed(_norm("Real_Trades"))),
            "paper_trades": list(reversed(_norm("Paper_Trades"))),
            "notes": parse_notes_sheet(sheets.get("notes", []), "notes")
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "trace": traceback.format_exc()[-400:]}), 500
# === END: quant_app.py (第 1 段 - 藍圖、PIN 驗證、暖焦糖金 PNG 圖示、SW 與兼容舊版 GAS 儀表板) ===



# === START: quant_app.py (第 2 段 - 即時報價、觀察股、個股專案工作區、實倉模擬倉交易、Notes 與 Cron API) ===
import time

@quant_bp.route("/api/quotes", methods=["POST"])
def quant_quotes():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    tickers = body.get("tickers") or ["SPY", "QQQ", "GC=F"]
    results = {}
    for tk in tickers[:15]:
        t_clean = str(tk or "").strip().upper()
        if t_clean:
            results[t_clean] = fetch_quote_and_technicals(t_clean)
    return jsonify({"ok": True, "quotes": results})

@quant_bp.route("/api/watchlist", methods=["POST"])
def quant_watchlist():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    sub = str(body.get("sub_action") or "add").strip()
    if sub == "delete":
        row_id = str(body.get("row_id") or "")
        if ":" not in row_id:
            return jsonify({"ok": False, "error": "Invalid row_id"}), 400
        _, idx_str = row_id.split(":", 1)
        quant_gas.post_json({"sheet": "Watchlist", "action": "delete", "row_index": int(idx_str)})
        return jsonify({"ok": True})

    ticker = str(body.get("ticker") or "").strip().upper()
    asset_type = str(body.get("asset_type") or "STOCK").strip().upper()
    if not ticker:
        return jsonify({"ok": False, "error": "請輸入代碼"}), 400
    today_s = str(body.get("client_date") or get_et_date_str()).strip()
    quant_gas.post_json({"sheet": "Watchlist", "action": "append", "rows": [[ticker, asset_type, today_s]]})
    return jsonify({"ok": True})

@quant_bp.route("/api/project", methods=["POST"])
def quant_project():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    sub = str(body.get("sub_action") or "").strip()

    if sub == "create":
        ticker = str(body.get("ticker") or "").strip().upper()
        title = str(body.get("title") or f"{ticker} 研究專案").strip()
        persona = str(body.get("persona") or "你是嚴謹的美股與期權量化分析師，善用技術面、基本面與風險報酬比分析。").strip()
        pid = f"proj_{int(time.time() * 1000)}"
        now_s = get_et_time_str()
        quant_gas.post_json({"sheet": "Stock_Projects", "action": "append", "rows": [[pid, ticker, title, persona, now_s]]})
        return jsonify({"ok": True, "project_id": pid})

    if sub == "clear_chat":
        pid = str(body.get("project_id") or "").strip()
        chats = quant_gas.read_sheet("Stock_Chats", use_cache=False)
        del_indices = []
        for idx, row in enumerate(chats[1:], start=2):
            if row and str(row[0]).strip() == pid:
                del_indices.append(idx)
        for idx in reversed(del_indices):
            quant_gas.post_json({"sheet": "Stock_Chats", "action": "delete", "row_index": idx})
        return jsonify({"ok": True, "deleted": len(del_indices)})

    if sub == "chat":
        pid = str(body.get("project_id") or "").strip()
        ticker = str(body.get("ticker") or "").strip().upper()
        persona = str(body.get("persona") or "").strip()
        user_msg = str(body.get("message") or "").strip()
        mute_summary = bool(body.get("mute_summary"))
        if not pid or not user_msg:
            return jsonify({"ok": False, "error": "缺少專案 ID 或訊息"}), 400

        q_info = fetch_quote_and_technicals(ticker) if ticker else {}
        chats = quant_gas.read_sheet("Stock_Chats", use_cache=False)
        hist = []
        for row in chats[1:]:
            if row and str(row[0]).strip() == pid and len(row) >= 3:
                hist.append(f"{row[1]}: {row[2]}")
        hist_txt = "\n".join(hist[-12:])

        sys_p = (
            f"{persona}\n當前研究標的：{ticker}，最新報價與技術指標：{json.dumps(q_info, ensure_ascii=False)}\n"
            + ("請用極精簡的 3 點核心結論（每點一句話，總字數 150 字內）直接回答，不寫長篇背景。" if mute_summary else "請直接給出重點分析與可執行觀察點。")
        )
        full_p = (f"過往對話脈絡：\n{hist_txt}\n\n" if hist_txt else "") + f"使用者提問：{user_msg}"
        ai_res = ask_ai(full_p, system_prompt=sys_p)
        if not ai_res.get("ok"):
            return jsonify(ai_res), 500

        reply = str(ai_res.get("text") or "").strip()
        now_s = get_et_time_str()
        quant_gas.post_json({
            "sheet": "Stock_Chats",
            "action": "append",
            "rows": [
                [pid, "user", user_msg, now_s],
                [pid, "assistant", reply, now_s]
            ]
        })
        return jsonify({"ok": True, "reply": reply})

    return jsonify({"ok": False, "error": "未知專案操作"}), 400

@quant_bp.route("/api/trade", methods=["POST"])
def quant_trade():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    sub = str(body.get("sub_action") or "add").strip()
    sheet_name = "Paper_Trades" if body.get("account") == "paper" else "Real_Trades"

    if sub == "delete":
        row_id = str(body.get("row_id") or "")
        if ":" not in row_id:
            return jsonify({"ok": False, "error": "Invalid row_id"}), 400
        s_name, idx_str = row_id.split(":", 1)
        quant_gas.post_json({"sheet": s_name, "action": "delete", "row_index": int(idx_str)})
        return jsonify({"ok": True})

    date_s = str(body.get("date") or body.get("client_date") or get_et_date_str()).strip()
    broker = str(body.get("broker") or "Futu").strip()
    asset_type = str(body.get("asset_type") or "STOCK").strip().upper()
    ticker = str(body.get("ticker") or "").strip().upper()
    opt_detail = str(body.get("option_detail") or "").strip()
    action = str(body.get("action") or "BUY").strip().upper()
    qty = float(body.get("qty") or 0)
    price = float(body.get("price") or 0)
    fee_in = body.get("fee")
    fee = float(fee_in) if fee_in not in (None, "") else calc_us_trade_fee(broker, asset_type, action, qty, price)
    mult = 100.0 if asset_type == "OPTION" else 1.0
    signed = 1.0 if action in ("SELL", "STO", "STC") else -1.0
    net_amount = round((signed * qty * price * mult) - fee, 2)
    notes = str(body.get("notes") or "").strip()

    if not ticker or qty <= 0:
        return jsonify({"ok": False, "error": "請填寫標的代碼與數量"}), 400

    row = [date_s, broker, asset_type, ticker, opt_detail, action, qty, price, fee, net_amount, notes]
    if sub == "edit":
        row_id = str(body.get("row_id") or "")
        s_name, idx_str = row_id.split(":", 1)
        quant_gas.post_json({"sheet": s_name, "action": "update", "row_index": int(idx_str), "row": row})
        return jsonify({"ok": True})

    quant_gas.post_json({"sheet": sheet_name, "action": "append", "rows": [row]})
    return jsonify({"ok": True})

@quant_bp.route("/api/notes", methods=["POST"])
def quant_notes():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    out = handle_notes_action(quant_gas, "notes", request.get_json(silent=True) or {})
    return jsonify(out), (200 if out.get("ok") else 400)

@quant_bp.route("/api/cron", methods=["GET", "POST"])
def quant_cron():
    expected_secret = os.environ.get("CRON_SECRET", "").strip()
    provided = request.args.get("secret", "").strip() or request.headers.get("X-Cron-Secret", "").strip()
    if expected_secret and provided != expected_secret:
        return jsonify({"ok": False, "error": "Invalid CRON_SECRET"}), 401
    mode = str(request.args.get("mode") or "pre").strip().lower()
    if mode == "post":
        return jsonify(run_post_market_cycle(quant_gas))
    return jsonify(run_pre_market_cycle(quant_gas))
# === END: quant_app.py (第 2 段 - 即時報價、觀察股、個股專案工作區、實倉模擬倉交易、Notes 與 Cron API) ===


# === START: quant_app.py (第 3 段 - HTML 頭部、暖焦糖棕 × 深午夜藍黑雙主題 CSS) ===
QUANT_HTML_HEAD = r'''<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>Quant</title>
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,<svg xmlns='http://w3.org' viewBox='0 0 100 100'><rect width='100' height='100' rx='22' fill='%230f172a'/><circle cx='50' cy='50' r='28' fill='none' stroke='%23d97706' stroke-width='12'/></svg>">
<link rel="manifest" href="/quant/manifest.json">
<style>
:root {
  --bg: #fdfbf7; --card: #ffffff; --text: #1c1917; --muted: #78716c;
  --border: #e7e5e4; --primary: #9a5b13; --primary-soft: #fef3c7;
  --danger: #dc2626; --success: #059669;
}
body.dark {
  --bg: #0f172a; --card: #1e293b; --text: #f8fafc; --muted: #94a3b8;
  --border: #334155; --primary: #d97706; --primary-soft: #451a03;
}
* { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); padding-bottom: 76px; }
.topbar { position: sticky; top: 0; z-index: 30; background: var(--card); border-bottom: 1px solid var(--border); padding: 10px 14px; display: flex; align-items: center; justify-content: space-between; }
.brand { font-weight: 800; font-size: 17px; display: flex; align-items: center; gap: 6px; }
.top-actions { display: flex; align-items: center; gap: 8px; }
.icon-btn { background: var(--bg); border: 1px solid var(--border); color: var(--text); border-radius: 10px; padding: 6px 10px; font-size: 13px; cursor: pointer; text-decoration: none; }
.container { max-width: 720px; margin: 0 auto; padding: 12px; }
.card { background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 14px; margin-bottom: 12px; }
.card-title { font-size: 14px; font-weight: 700; margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; }
.row { display: flex; gap: 8px; margin-bottom: 8px; }
input, select, textarea { width: 100%; padding: 10px 12px; border-radius: 10px; border: 1px solid var(--border); background: var(--bg); color: var(--text); font-size: 14px; font-family: inherit; }
textarea { resize: vertical; min-height: 76px; }
.btn { border: none; border-radius: 10px; padding: 10px 14px; font-size: 14px; font-weight: 600; cursor: pointer; background: var(--primary); color: #fff; display: inline-flex; align-items: center; justify-content: center; gap: 6px; }
.btn-sub { background: var(--bg); color: var(--text); border: 1px solid var(--border); }
.btn-danger { background: var(--danger); color: #fff; }
.btn-sm { padding: 6px 10px; font-size: 12px; border-radius: 8px; }
.pill-group { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 10px; }
.pill { padding: 6px 12px; border-radius: 999px; font-size: 12px; font-weight: 600; border: 1px solid var(--border); background: var(--bg); color: var(--muted); cursor: pointer; }
.pill.active { background: var(--primary); color: #fff; border-color: var(--primary); }
.list-item { padding: 10px 0; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
.list-item:last-child { border-bottom: none; padding-bottom: 0; }
.badge { display: inline-block; padding: 2px 7px; border-radius: 6px; font-size: 11px; font-weight: 600; background: var(--primary-soft); color: var(--primary); }
.bottom-nav { position: fixed; bottom: 0; left: 0; right: 0; z-index: 40; background: var(--card); border-top: 1px solid var(--border); display: grid; grid-template-columns: repeat(4, 1fr); height: 62px; }
.nav-btn { border: none; background: transparent; color: var(--muted); display: flex; flex-direction: column; align-items: center; justify-content: center; font-size: 11px; font-weight: 600; gap: 3px; cursor: pointer; }
.nav-btn span.ico { font-size: 18px; }
.nav-btn.active { color: var(--primary); }
.page { display: none; }
.page.active { display: block; }
.modal-mask { position: fixed; inset: 0; background: rgba(15,23,42,0.75); z-index: 100; display: flex; align-items: center; justify-content: center; padding: 16px; }
.modal-box { background: var(--card); border: 1px solid var(--border); border-radius: 16px; padding: 20px; width: 100%; max-width: 420px; }
.muted { color: var(--muted); font-size: 12px; }
.hidden { display: none !important; }
.up { color: #10b981; font-weight: 700; }
.down { color: #ef4444; font-weight: 700; }
</style>
</head>
'''
# === END: quant_app.py (第 3 段 - HTML 頭部、暖焦糖棕 × 深午夜藍黑雙主題 CSS) ===


# === START: quant_app.py (第 4 段 - 頂部列、PIN 驗證、市場觀察/實倉/模擬倉/Notes 4 分頁 HTML) ===
QUANT_HTML_BODY = r'''<body>

<div id="pinMask" class="modal-mask">
  <div class="modal-box">
    <div style="font-size:18px;font-weight:800;margin-bottom:6px;">📊 Quant 驗證</div>
    <div class="muted" style="margin-bottom:14px;">請輸入 Quant 專用 PIN 碼解鎖系統</div>
    <input type="password" id="pinInput" inputmode="numeric" placeholder="輸入 PIN 碼" style="margin-bottom:10px;text-align:center;font-size:18px;letter-spacing:4px;" onkeydown="if(event.key==='Enter')submitPin()">
    <button class="btn" style="width:100%;" onclick="submitPin()">解鎖進入</button>
    <div id="pinErr" class="muted" style="color:var(--danger);margin-top:8px;text-align:center;"></div>
  </div>
</div>

<div class="topbar">
  <div class="brand">📊 Quant <span class="badge" id="syncBadge">就緒</span></div>
  <div class="top-actions">
    <button class="icon-btn" onclick="toggleTheme()" id="themeBtn">🌙</button>
    <button class="icon-btn" onclick="loadDash(true)">🔄</button>
  </div>
</div>

<div class="container">
  <!-- 分頁 1：市場觀察（含 大市走勢 | 金價走勢 | 個股觀察） -->
  <div id="page-market" class="page active">
    <div class="pill-group" id="mktSubTabs">
      <button type="button" class="pill active" onclick="switchMktSub('index', this)">大市走勢</button>
      <button type="button" class="pill" onclick="switchMktSub('gold', this)">金價走勢</button>
      <button type="button" class="pill" onclick="switchMktSub('stock', this)">個股觀察</button>
    </div>

    <!-- 次分頁 A：大市走勢 -->
    <div id="sub-index">
      <div class="card">
        <div class="card-title"><span>🇺🇸 美股大市即時報價 (SPY / QQQ)</span><button class="btn btn-sub btn-sm" onclick="refreshMarketQuotes(['SPY','QQQ'])">刷新報價</button></div>
        <div id="indexQuoteBox"><div class="muted">點擊「刷新報價」取得即時數據與 RSI/MA</div></div>
      </div>
      <div class="card">
        <div class="card-title"><span>🔮 大市預測與收市覆盤紀錄</span><span class="muted" id="mktLogCount">0 筆</span></div>
        <div id="marketLogList"><div class="muted">載入中...</div></div>
      </div>
    </div>

    <!-- 次分頁 B：金價走勢 -->
    <div id="sub-gold" class="hidden">
      <div class="card">
        <div class="card-title"><span>🥇 黃金期貨即時走勢 (GC=F)</span><button class="btn btn-sub btn-sm" onclick="refreshMarketQuotes(['GC=F'])">刷新報價</button></div>
        <div id="goldQuoteBox"><div class="muted">點擊「刷新報價」取得即時數據與 RSI/MA</div></div>
      </div>
      <div class="card">
        <div class="card-title"><span>🔮 黃金預測與收市覆盤紀錄</span></div>
        <div id="goldLogList"><div class="muted">載入中...</div></div>
      </div>
    </div>

    <!-- 次分頁 C：個股觀察 + 個股專案工作區 -->
    <div id="sub-stock" class="hidden">
      <div class="card">
        <div class="card-title"><span>🔭 觀察股清單 (Watchlist)</span><button class="btn btn-sub btn-sm" onclick="refreshWatchlistQuotes()">刷新全部報價</button></div>
        <div class="row">
          <input type="text" id="newWatchTicker" placeholder="輸入美股代碼（如：NVDA、TSLA）" onkeydown="if(event.key==='Enter')addWatchTicker()">
          <button class="btn" style="width:auto;white-space:nowrap;" onclick="addWatchTicker()">加入</button>
        </div>
        <div id="watchlistBox"><div class="muted">載入中...</div></div>
      </div>

      <div class="card">
        <div class="card-title">
          <span>🔬 個股研究工作區</span>
          <button class="btn btn-sub btn-sm" style="padding:3px 8px;font-size:11px;" onclick="createStockProject()">+ 新專案</button>
        </div>
        <div class="pill-group" id="projTabs"></div>
        <div id="projWorkspace"><div class="muted">選擇或建立個股研究專案</div></div>
      </div>

      <div class="card">
        <div class="card-title"><span>📋 個股開市預測與覆盤紀錄</span></div>
        <div id="stockLogList"><div class="muted">載入中...</div></div>
      </div>
    </div>
  </div>

  <!-- 分頁 2：實倉 -->
  <div id="page-real" class="page">
    <div id="realTradeFormWrap"></div>
    <div class="card">
      <div class="card-title"><span>💰 實倉成交流水 (Real_Trades)</span><span class="muted" id="realCount">0 筆</span></div>
      <div id="realTradeList"><div class="muted">載入中...</div></div>
    </div>
  </div>

  <!-- 分頁 3：模擬倉 -->
  <div id="page-paper" class="page">
    <div id="paperTradeFormWrap"></div>
    <div class="card">
      <div class="card-title"><span>📄 模擬倉成交流水 (Paper_Trades)</span><span class="muted" id="paperCount">0 筆</span></div>
      <div id="paperTradeList"><div class="muted">載入中...</div></div>
    </div>
  </div>

  <!-- 分頁 4：Notes -->
  <div id="page-notes" class="page">
''' + NOTES_HTML_CARD + r'''
  </div>
</div>

<nav class="bottom-nav">
  <button class="nav-btn active" onclick="switchTab('market', this)"><span class="ico">📈</span>市場觀察</button>
  <button class="nav-btn" onclick="switchTab('real', this)"><span class="ico">💰</span>實倉</button>
  <button class="nav-btn" onclick="switchTab('paper', this)"><span class="ico">📄</span>模擬倉</button>
  <button class="nav-btn" onclick="switchTab('notes', this)"><span class="ico">📂</span>Notes</button>
</nav>
'''
# === END: quant_app.py (第 4 段 - 頂部列、PIN 驗證、市場觀察/實倉/模擬倉/Notes 4 分頁 HTML) ===

# === START: quant_app.py (第 5 段 - 前端核心 JS：PIN 驗證、自動雙主題、報價渲染、Watchlist 與個股工作區) ===
QUANT_JS_CORE = r'''<script>
const BASE_PATH = "/quant";
let APP_PIN = localStorage.getItem("quant_pin") || "";
let DASH_DATA = { watchlist: [], projects: [], chats: [], market_logs: [], stock_logs: [], real_trades: [], paper_trades: [], notes: [] };
let QUOTE_CACHE = {};
let ACTIVE_PROJ_ID = "";

function apiHeaders() {
  return { "Content-Type": "application/json", "X-App-Pin": APP_PIN };
}

function setSync(text, ok = true) {
  const el = document.getElementById("syncBadge");
  if (!el) return;
  el.textContent = text;
  el.style.color = ok ? "var(--primary)" : "var(--danger)";
}

function toggleTheme() {
  const isDark = document.body.classList.toggle("dark");
  localStorage.setItem("quant_theme", isDark ? "dark" : "light");
  document.getElementById("themeBtn").textContent = isDark ? "☀️" : "🌙";
}

function initTheme() {
  const saved = localStorage.getItem("quant_theme");
  const isMobile = window.innerWidth <= 768;
  const shouldDark = saved ? (saved === "dark") : isMobile;
  if (shouldDark) {
    document.body.classList.add("dark");
    document.getElementById("themeBtn").textContent = "☀️";
  }
}

function switchTab(tab, btn) {
  document.querySelectorAll(".page").forEach(p => p.classList.remove("active"));
  document.querySelectorAll(".nav-btn").forEach(b => b.classList.remove("active"));
  const target = document.getElementById("page-" + tab);
  if (target) target.classList.add("active");
  if (btn) btn.classList.add("active");
}

function switchMktSub(sub, btn) {
  document.querySelectorAll("#mktSubTabs .pill").forEach(p => p.classList.remove("active"));
  if (btn) btn.classList.add("active");
  ["index", "gold", "stock"].forEach(k => {
    const el = document.getElementById("sub-" + k);
    if (el) el.classList.toggle("hidden", k !== sub);
  });
}

async function submitPin() {
  const input = document.getElementById("pinInput").value.trim();
  const errEl = document.getElementById("pinErr");
  errEl.textContent = "";
  try {
    const res = await fetch(BASE_PATH + "/api/auth", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin: input })
    });
    const data = await res.json();
    if (data.ok) {
      APP_PIN = input;
      localStorage.setItem("quant_pin", APP_PIN);
      document.getElementById("pinMask").classList.add("hidden");
      loadDash(false);
    } else {
      errEl.textContent = data.error || "PIN 碼錯誤";
    }
  } catch (e) {
    errEl.textContent = "連線失敗，請重試";
  }
}

async function loadDash(force = false) {
  setSync("同步中...");
  try {
    const res = await fetch(BASE_PATH + "/api/dash" + (force ? "?force=1" : ""), {
      headers: { "X-App-Pin": APP_PIN }
    });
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
    DASH_DATA = {
      watchlist: data.watchlist || [],
      projects: data.projects || [],
      chats: data.chats || [],
      market_logs: data.market_logs || [],
      stock_logs: data.stock_logs || [],
      real_trades: data.real_trades || [],
      paper_trades: data.paper_trades || [],
      notes: data.notes || []
    };
    renderMarketLogs();
    renderWatchlist();
    renderProjects();
    renderTrades("real");
    renderTrades("paper");
    renderNotes();
    setSync("已同步");
  } catch (e) {
    setSync("離線", false);
  }
}

function _quoteCardHtml(q) {
  if (!q || !q.ok) return '<div class="list-item"><span>' + (q ? q.ticker : "") + '</span><span class="muted">暫無報價</span></div>';
  const chg = Number(q.change_pct || 0);
  const cls = chg >= 0 ? "up" : "down";
  const sign = chg >= 0 ? "+" : "";
  return '<div class="list-item"><div style="flex:1;"><div style="font-weight:800;font-size:15px;">' + q.ticker + ' <span style="font-size:16px;">$' + q.price + '</span> <span class="' + cls + '">(' + sign + chg + '%)</span></div>'
    + '<div class="muted" style="margin-top:3px;">RSI(14): ' + (q.rsi14 ?? "-") + ' · MA20: $' + (q.ma20 ?? "-") + ' · MA50: $' + (q.ma50 ?? "-") + '</div></div></div>';
}

async function refreshMarketQuotes(tickers) {
  setSync("抓取報價...");
  try {
    const res = await fetch(BASE_PATH + "/api/quotes", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ tickers })
    });
    const out = await res.json();
    if (out.ok && out.quotes) {
      Object.assign(QUOTE_CACHE, out.quotes);
      const idxEl = document.getElementById("indexQuoteBox");
      if (idxEl && (QUOTE_CACHE["SPY"] || QUOTE_CACHE["QQQ"])) {
        idxEl.innerHTML = ["SPY", "QQQ"].filter(t => QUOTE_CACHE[t]).map(t => _quoteCardHtml(QUOTE_CACHE[t])).join("");
      }
      const gEl = document.getElementById("goldQuoteBox");
      if (gEl && QUOTE_CACHE["GC=F"]) {
        gEl.innerHTML = _quoteCardHtml(QUOTE_CACHE["GC=F"]);
      }
      renderWatchlist();
      setSync("報價已更新");
    }
  } catch (e) {
    setSync("報價失敗", false);
  }
}

async function refreshWatchlistQuotes() {
  const tks = (DASH_DATA.watchlist || []).map(w => w.Ticker).filter(Boolean);
  if (!tks.length) return alert("觀察股清單為空");
  await refreshMarketQuotes(tks);
}
'''
# === END: quant_app.py (第 5 段 - 前端核心 JS：PIN 驗證、自動雙主題、報價渲染、Watchlist 與個股工作區) ===

# === START: quant_app.py (第 6 段 - 大市/黃金/個股預測覆盤渲染、觀察股增刪與個股專案工作區 JS) ===
QUANT_JS_MARKET = r'''
function renderMarketLogs() {
  const mList = DASH_DATA.market_logs || [];
  const gBox = document.getElementById("goldLogList");
  const mBox = document.getElementById("marketLogList");
  const sBox = document.getElementById("stockLogList");
  const cntEl = document.getElementById("mktLogCount");
  if (cntEl) cntEl.textContent = mList.length + " 筆";

  if (mBox) {
    mBox.innerHTML = mList.length ? mList.slice(0, 20).map(r => {
      const st = String(r.Status || "PENDING").toUpperCase();
      return '<div class="list-item"><div style="flex:1;">'
        + '<div style="font-weight:700;font-size:13.5px;"><span class="badge">' + (r.Date || "") + '</span> SPY: ' + (r.SPY_Pred_Dir || "-") + ' (' + (r.SPY_Pred_Pct || "") + ') · QQQ: ' + (r.QQQ_Pred_Dir || "-") + ' (' + (r.QQQ_Pred_Pct || "") + ')</div>'
        + (r.SPY_Actual || r.QQQ_Actual ? '<div class="muted" style="margin-top:3px;">實際：SPY ' + (r.SPY_Actual || "-") + ' · QQQ ' + (r.QQQ_Actual || "-") + '</div>' : '')
        + (r.Pre_Market_Logic ? '<div class="muted" style="margin-top:3px;">邏輯：' + r.Pre_Market_Logic + '</div>' : '')
        + (r.Reflection_Lesson ? '<div style="font-size:12px;color:var(--primary);margin-top:3px;">💡 覆盤：' + r.Reflection_Lesson + '</div>' : '')
        + '</div><span class="badge">' + st + '</span></div>';
    }).join("") : '<div class="muted">暫無大市預測紀錄</div>';
  }

  if (gBox) {
    gBox.innerHTML = mList.length ? mList.slice(0, 20).map(r => {
      return '<div class="list-item"><div style="flex:1;">'
        + '<div style="font-weight:700;font-size:13.5px;"><span class="badge">' + (r.Date || "") + '</span> 黃金 (GC=F)：' + (r.Gold_Pred_Dir || "-") + ' (' + (r.Gold_Pred_Pct || "") + ')</div>'
        + (r.Gold_Actual ? '<div class="muted" style="margin-top:3px;">實際收市：' + r.Gold_Actual + '</div>' : '')
        + (r.Reflection_Lesson ? '<div style="font-size:12px;color:var(--primary);margin-top:3px;">💡 覆盤：' + r.Reflection_Lesson + '</div>' : '')
        + '</div></div>';
    }).join("") : '<div class="muted">暫無黃金預測紀錄</div>';
  }

  const sList = DASH_DATA.stock_logs || [];
  if (sBox) {
    sBox.innerHTML = sList.length ? sList.slice(0, 25).map(r => {
      return '<div class="list-item"><div style="flex:1;">'
        + '<div style="font-weight:700;font-size:13.5px;"><span class="badge">' + (r.Date || "") + '</span> ' + (r.Ticker || "") + ' · 預測 ' + (r.Pred_Dir || "-") + ' (' + (r.Pred_Pct || "") + ')</div>'
        + (r.Actual_Close ? '<div class="muted" style="margin-top:3px;">收市：$' + r.Actual_Close + ' (' + (r.Actual_Pct || "") + ')</div>' : '')
        + (r.Pre_Logic ? '<div class="muted" style="margin-top:3px;">邏輯：' + r.Pre_Logic + '</div>' : '')
        + (r.Reflection_Lesson ? '<div style="font-size:12px;color:var(--primary);margin-top:3px;">💡 覆盤：' + r.Reflection_Lesson + '</div>' : '')
        + '</div><span class="badge">' + (r.Status || "PENDING") + '</span></div>';
    }).join("") : '<div class="muted">暫無個股預測紀錄</div>';
  }
}

async function addWatchTicker() {
  const inp = document.getElementById("newWatchTicker");
  const tk = inp.value.trim().toUpperCase();
  if (!tk) return alert("請輸入美股代碼");
  inp.value = "";
  setSync("新增觀察股...");
  const d = new Date();
  const cDate = d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  await fetch(BASE_PATH + "/api/watchlist", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "add", ticker: tk, asset_type: "STOCK", client_date: cDate })
  });
  await loadDash(true);
}

async function deleteWatchTicker(rowId) {
  if (!confirm("確定從觀察清單移除？")) return;
  setSync("移除中...");
  await fetch(BASE_PATH + "/api/watchlist", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "delete", row_id: rowId })
  });
  await loadDash(true);
}

function renderWatchlist() {
  const box = document.getElementById("watchlistBox");
  if (!box) return;
  const list = DASH_DATA.watchlist || [];
  if (!list.length) {
    box.innerHTML = '<div class="muted">觀察清單為空，請在上方輸入代碼加入</div>';
    return;
  }
  box.innerHTML = list.map(w => {
    const tk = String(w.Ticker || "").toUpperCase();
    const q = QUOTE_CACHE[tk];
    const qText = (q && q.ok) ? ('$' + q.price + ' (' + (q.change_pct >= 0 ? "+" : "") + q.change_pct + '%) · RSI:' + (q.rsi14 ?? "-")) : ('加入日期：' + (w.Added_Date || ""));
    return '<div class="list-item"><div style="flex:1;"><div style="font-weight:800;font-size:14px;">' + tk + ' <span class="badge">' + (w.Asset_Type || "STOCK") + '</span></div>'
      + '<div class="muted" style="margin-top:2px;">' + qText + '</div></div>'
      + '<div style="display:flex;gap:6px;">'
      + '<button class="btn btn-sub btn-sm" onclick="refreshMarketQuotes([\'' + tk + '\'])">報價</button>'
      + '<button class="icon-btn" style="padding:3px 7px;font-size:11px;color:var(--danger);" onclick="deleteWatchTicker(\'' + (w.row_id || "") + '\')">移除</button>'
      + '</div></div>';
  }).join("");
}

function selectStockProject(pid) {
  ACTIVE_PROJ_ID = pid;
  renderProjects();
}

async function createStockProject() {
  const tk = prompt("請輸入研究標的代碼（例如：NVDA）：");
  if (!tk || !tk.trim()) return;
  const title = prompt("專案標題（選填）：", tk.trim().toUpperCase() + " 深度研究");
  setSync("建立專案...");
  const res = await fetch(BASE_PATH + "/api/project", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "create", ticker: tk.trim().toUpperCase(), title: (title || "").trim() })
  });
  const out = await res.json();
  if (out.project_id) ACTIVE_PROJ_ID = out.project_id;
  await loadDash(true);
}

async function sendProjectChat(muteSummary = false) {
  const proj = (DASH_DATA.projects || []).find(p => p.Project_ID === ACTIVE_PROJ_ID);
  if (!proj) return;
  const inp = document.getElementById("projChatInput");
  const msg = muteSummary ? "請總結目前對 " + proj.Ticker + " 的 3 個最核心結論" : (inp ? inp.value.trim() : "");
  if (!msg) return alert("請輸入問題");
  if (inp && !muteSummary) inp.value = "";
  setSync("AI 分析中...");
  const res = await fetch(BASE_PATH + "/api/project", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({
      sub_action: "chat",
      project_id: proj.Project_ID,
      ticker: proj.Ticker,
      persona: proj.Persona || "",
      message: msg,
      mute_summary: muteSummary
    })
  });
  const out = await res.json();
  if (!out.ok) {
    setSync("分析失敗", false);
    return alert(out.error || "分析失敗");
  }
  await loadDash(true);
}

async function clearProjectChat() {
  const proj = (DASH_DATA.projects || []).find(p => p.Project_ID === ACTIVE_PROJ_ID);
  if (!proj || !confirm("確定清空此專案的所有對話紀錄？")) return;
  setSync("清空中...");
  await fetch(BASE_PATH + "/api/project", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "clear_chat", project_id: proj.Project_ID })
  });
  await loadDash(true);
}

function renderProjects() {
  const tabEl = document.getElementById("projTabs");
  const wsEl = document.getElementById("projWorkspace");
  if (!tabEl || !wsEl) return;
  const list = DASH_DATA.projects || [];
  if (!list.length) {
    tabEl.innerHTML = "";
    wsEl.innerHTML = '<div class="muted">尚無個股研究專案，按右上「+ 新專案」建立</div>';
    return;
  }
  if (!list.some(p => p.Project_ID === ACTIVE_PROJ_ID)) ACTIVE_PROJ_ID = list[0].Project_ID;

  tabEl.innerHTML = list.map(p => {
    const act = p.Project_ID === ACTIVE_PROJ_ID ? " active" : "";
    return '<button type="button" class="pill' + act + '" onclick="selectStockProject(\'' + p.Project_ID + '\')">' + p.Ticker + ' · ' + (p.Title || "") + '</button>';
  }).join("");

  const cur = list.find(p => p.Project_ID === ACTIVE_PROJ_ID) || list[0];
  const msgs = (DASH_DATA.chats || []).filter(c => c.Project_ID === cur.Project_ID);
  const chatHtml = msgs.length ? msgs.slice(-20).map(m => {
    const isUser = String(m.Role || "").toLowerCase() === "user";
    return '<div style="margin-bottom:8px;padding:8px 10px;border-radius:10px;background:' + (isUser ? "var(--primary-soft)" : "var(--bg)") + ';border:1px solid var(--border);">'
      + '<div class="muted" style="font-size:10px;margin-bottom:2px;">' + (isUser ? "👤 你" : "🤖 量化分析") + ' · ' + (m.Created_At || "") + '</div>'
      + '<div style="font-size:13px;line-height:1.5;white-space:pre-wrap;">' + (m.Content || "") + '</div></div>';
  }).join("") : '<div class="muted" style="padding:6px 0;">尚無對話紀錄，可直接輸入問題開始分析 ' + cur.Ticker + '</div>';

  wsEl.innerHTML =
    '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">'
    + '<span style="font-weight:800;font-size:14px;">' + cur.Ticker + ' — ' + (cur.Title || "") + '</span>'
    + '<div style="display:flex;gap:6px;">'
    + '<button class="btn btn-sub btn-sm" onclick="sendProjectChat(true)">🔇 一鍵總結</button>'
    + '<button class="btn btn-sub btn-sm" style="color:var(--danger);" onclick="clearProjectChat()">清空對話</button>'
    + '</div></div>'
    + '<div style="margin-bottom:8px;">' + chatHtml + '</div>'
    + '<div class="row" style="margin-bottom:0;">'
    + '<input type="text" id="projChatInput" placeholder="問關於 ' + cur.Ticker + ' 的走勢、財報或期權策略..." onkeydown="if(event.key===\'Enter\')sendProjectChat(false)">'
    + '<button class="btn" style="width:auto;white-space:nowrap;" onclick="sendProjectChat(false)">發送</button>'
    + '</div>';
}
'''
# === END: quant_app.py (第 6 段 - 大市/黃金/個股預測覆盤渲染、觀察股增刪與個股專案工作區 JS) ===

# === START: quant_app.py (第 7 段 - 實倉與模擬倉交易表單、流水渲染、初始化與路由組裝) ===
QUANT_JS_TRADES = r'''
function _buildTradeFormHtml(acct) {
  const p = acct === "paper" ? "p_" : "r_";
  const label = acct === "paper" ? "📄 新增模擬倉交易" : "💰 新增實倉交易";
  return '<div class="card">'
    + '<div class="card-title"><span>' + label + '</span><span class="muted">自動計算雙券商手續費</span></div>'
    + '<div class="row">'
    + '<select id="' + p + 'broker"><option value="Futu">Futu 富途</option><option value="Firstrade">Firstrade ($0 佣)</option></select>'
    + '<select id="' + p + 'asset_type"><option value="STOCK">STOCK 正股</option><option value="OPTION">OPTION 期權</option></select>'
    + '<select id="' + p + 'action"><option value="BUY">BUY 買入</option><option value="SELL">SELL 賣出</option><option value="BTO">BTO 買開</option><option value="STC">STC 賣平</option><option value="STO">STO 賣開</option><option value="BTC">BTC 買平</option></select>'
    + '</div>'
    + '<div class="row">'
    + '<input type="text" id="' + p + 'ticker" placeholder="代碼 (如 NVDA)">'
    + '<input type="text" id="' + p + 'opt" placeholder="期權合約 (選填)">'
    + '</div>'
    + '<div class="row">'
    + '<input type="number" id="' + p + 'qty" placeholder="數量" step="any">'
    + '<input type="number" id="' + p + 'price" placeholder="成交價" step="any">'
    + '<input type="number" id="' + p + 'fee" placeholder="手續費(留空自動算)" step="any">'
    + '</div>'
    + '<div class="row">'
    + '<input type="date" id="' + p + 'date" style="max-width:150px;">'
    + '<input type="text" id="' + p + 'notes" placeholder="交易邏輯 / 備註">'
    + '<button class="btn" style="width:auto;white-space:nowrap;" onclick="addQuantTrade(\'' + acct + '\')">寫入</button>'
    + '</div></div>';
}

async function addQuantTrade(acct) {
  const p = acct === "paper" ? "p_" : "r_";
  const ticker = document.getElementById(p + "ticker").value.trim().toUpperCase();
  const qty = document.getElementById(p + "qty").value;
  const price = document.getElementById(p + "price").value;
  if (!ticker || !qty) return alert("請填寫標的代碼與數量");

  const d = new Date();
  const cDate = d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  const dateVal = document.getElementById(p + "date").value || cDate;

  setSync("寫入交易...");
  const res = await fetch(BASE_PATH + "/api/trade", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({
      sub_action: "add",
      account: acct,
      date: dateVal,
      client_date: cDate,
      broker: document.getElementById(p + "broker").value,
      asset_type: document.getElementById(p + "asset_type").value,
      ticker,
      option_detail: document.getElementById(p + "opt").value.trim(),
      action: document.getElementById(p + "action").value,
      qty: Number(qty),
      price: Number(price || 0),
      fee: document.getElementById(p + "fee").value,
      notes: document.getElementById(p + "notes").value.trim()
    })
  });
  const out = await res.json();
  if (!out.ok) {
    setSync("寫入失敗", false);
    return alert(out.error || "寫入失敗");
  }
  ["ticker", "opt", "qty", "price", "fee", "notes"].forEach(k => {
    const el = document.getElementById(p + k);
    if (el) el.value = "";
  });
  await loadDash(true);
}

async function deleteQuantTrade(rowId) {
  if (!confirm("確定刪除此筆成交紀錄？")) return;
  setSync("刪除中...");
  await fetch(BASE_PATH + "/api/trade", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "delete", row_id: rowId })
  });
  await loadDash(true);
}

function renderTrades(acct) {
  const list = acct === "paper" ? (DASH_DATA.paper_trades || []) : (DASH_DATA.real_trades || []);
  const box = document.getElementById(acct === "paper" ? "paperTradeList" : "realTradeList");
  const cnt = document.getElementById(acct === "paper" ? "paperCount" : "realCount");
  if (cnt) cnt.textContent = list.length + " 筆";
  if (!box) return;
  if (!list.length) {
    box.innerHTML = '<div class="muted">暫無成交流水紀錄</div>';
    return;
  }
  box.innerHTML = list.slice(0, 50).map(t => {
    const act = String(t.Action || "").toUpperCase();
    const cls = (act === "SELL" || act === "STO" || act === "STC") ? "up" : "down";
    const optTxt = t.Option_Detail ? (" · " + t.Option_Detail) : "";
    return '<div class="list-item"><div style="flex:1;">'
      + '<div style="font-weight:800;font-size:14px;"><span class="badge">' + (t.Broker || "") + '</span> <span class="' + cls + '">' + act + '</span> ' + (t.Ticker || "") + optTxt + '</div>'
      + '<div class="muted" style="margin-top:3px;">' + (t.Date || "") + ' · 數量:' + (t.Qty || 0) + ' @ $' + (t.Price || 0) + ' · 手續費:$' + (t.Fee || 0) + ' · 淨額:$' + (t.Net_Amount || 0) + '</div>'
      + (t.Notes ? '<div class="muted" style="margin-top:2px;">備註：' + t.Notes + '</div>' : '')
      + '</div><button class="icon-btn" style="padding:3px 7px;font-size:11px;color:var(--danger);" onclick="deleteQuantTrade(\'' + (t.row_id || "") + '\')">刪除</button></div>';
  }).join("");
}

document.addEventListener("DOMContentLoaded", () => {
  initTheme();
  const rf = document.getElementById("realTradeFormWrap");
  if (rf) rf.innerHTML = _buildTradeFormHtml("real");
  const pf = document.getElementById("paperTradeFormWrap");
  if (pf) pf.innerHTML = _buildTradeFormHtml("paper");
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/quant/sw.js").catch(() => {});
  }
  if (APP_PIN) {
    document.getElementById("pinMask").classList.add("hidden");
    loadDash(false);
  }
});
</script>
</body>
</html>
'''

@quant_bp.route("/app")
def quant_app_page():
    full_html = (
        QUANT_HTML_HEAD
        + QUANT_HTML_BODY
        + QUANT_JS_CORE
        + QUANT_JS_MARKET
        + NOTES_JS_LOGIC
        + QUANT_JS_TRADES
    )
    return Response(full_html, mimetype="text/html")
# === END: quant_app.py (第 7 段 - 實倉與模擬倉交易表單、流水渲染、初始化與路由組裝) ===

