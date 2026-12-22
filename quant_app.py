# === START: quant_app.py (第 1 段 - 藍圖、PIN 驗證、暖焦糖金 PNG 圖示、SW 與並行讀取 10 張表儀表板) ===
import os
import time
import json
import zlib
import struct
import traceback
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from flask import Blueprint, request, jsonify, redirect, Response
from shared_core import (
    quant_gas,
    ask_ai,
    safe_json_extract,
    get_hk_date_str,
    NOTES_JS_LOGIC,
)
from quant_engine import (
    get_et_date_str, get_et_time_str, get_hkt_time_str,
    fetch_quote_and_technicals, calc_us_trade_fee,
    load_system_rules_dict, save_system_rule_item,
    sync_online_calendar_engine, run_pre_market_prediction,
    run_post_market_reflection, run_quant_cron
)

quant_bp = Blueprint("quant", __name__)

def _q_secret():
    return os.environ.get("QUANT_GAS_SECRET", "2110").strip() or "2110"

def q_gas_get(sheet_name):
    if not quant_gas.url:
        return []
    sep = "&" if "?" in quant_gas.url else "?"
    q_str = urllib.parse.urlencode({"key": _q_secret(), "sheet": sheet_name})
    url = f"{quant_gas.url}{sep}{q_str}"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        rows = data.get("rows") or []
        out = []
        for r in rows:
            if isinstance(r, dict):
                row_num = r.get("_row", "")
                r["row_id"] = f"{sheet_name}:{row_num}"
                out.append(r)
        return out
    except Exception:
        return []

def q_gas_post(payload):
    if not quant_gas.url:
        return {"status": "error", "message": "Missing QUANT_GAS_URL"}
    body = dict(payload)
    body["key"] = _q_secret()
    try:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            quant_gas.url,
            data=raw,
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"status": "error", "message": str(e)}

def _parse_quant_notes(rows):
    notes = []
    seen = {}
    for r in rows:
        nid = str(r.get("NoteID") or "").strip()
        title = str(r.get("主題名稱") or "").strip()
        pinned = str(r.get("置頂重點") or "").strip()
        gem_url = str(r.get("Gemini連結") or "").strip()
        raw_c = str(r.get("筆記內容") or "").strip()
        row_num = r.get("_row")
        if not title and not nid:
            continue
        clean_title = title or "未命名主題"
        lines = [x.strip() for x in raw_c.split("\n") if x.strip()]
        if clean_title in seen:
            ex = seen[clean_title]
            if pinned and not ex["pinned"]:
                ex["pinned"] = pinned
            if gem_url and not ex["gemini_url"]:
                ex["gemini_url"] = gem_url
            for l in lines:
                if l not in ex["lines"]:
                    ex["lines"].append(l)
            continue
        obj = {
            "row_id": f"notes:{row_num}",
            "id": f"row_{row_num}_{nid}" if nid else f"note_{row_num}",
            "title": clean_title,
            "pinned": pinned,
            "gemini_url": gem_url,
            "lines": lines
        }
        seen[clean_title] = obj
        notes.append(obj)
    return notes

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

@quant_bp.route("/api/quotes", methods=["POST"])
def quant_quotes():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    tks = [str(t).strip().upper() for t in (body.get("tickers") or []) if str(t).strip()]
    with ThreadPoolExecutor(max_workers=6) as pool:
        res_map = dict(zip(tks, pool.map(fetch_quote_and_technicals, tks)))
    return jsonify({"ok": True, "quotes": res_map})

@quant_bp.route("/api/dash", methods=["GET"])
def quant_dash():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    try:
        if not quant_gas.url:
            return jsonify({"ok": False, "error": "Missing QUANT_GAS_URL"}), 500
        target_sheets = [
            "Watchlist", "Stock_Projects", "Stock_Chats",
            "Market_Logs", "Stock_Logs", "Real_Trades",
            "Paper_Trades", "Catalyst_Calendar", "System_Rules", "notes"
        ]
        with ThreadPoolExecutor(max_workers=10) as pool:
            futures = {s: pool.submit(q_gas_get, s) for s in target_sheets}
            sheets = {s: f.result() for s, f in futures.items()}

        rules_map, _ = load_system_rules_dict(q_gas_get)

        return jsonify({
            "ok": True,
            "watchlist": sheets["Watchlist"],
            "projects": sheets["Stock_Projects"],
            "chats": sheets["Stock_Chats"],
            "market_logs": list(reversed(sheets["Market_Logs"])),
            "stock_logs": list(reversed(sheets["Stock_Logs"])),
            "real_trades": list(reversed(sheets["Real_Trades"])),
            "paper_trades": list(reversed(sheets["Paper_Trades"])),
            "catalysts": sorted(sheets["Catalyst_Calendar"], key=lambda x: str(x.get("Date") or "")),
            "system_rules": rules_map,
            "notes": _parse_quant_notes(sheets["notes"])
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "trace": traceback.format_exc()[-400:]}), 500
# === END: quant_app.py (第 1 段 - 藍圖、PIN 驗證、暖焦糖金 PNG 圖示、SW 與並行讀取 10 張表儀表板) ===



# === START: quant_engine.py (第 2A 段 - 獨立 System_Rules 讀寫與自動 Online 抓取日曆助手) ===
from shared_core import ask_ai, safe_json_extract

DEFAULT_RULES_MAP = {
    "PRE_RULES": "1. 優先檢查未來7日/30日重要日曆(財報/FOMC/CPI)，遇重大催化劑須提醒波幅放大。\n2. 嚴格遵守全域累積覆盤鐵律。\n3. 即日看盤前動能與RSI/MA20；30D波段看MA50/MA200趨勢與30日區間。",
    "POST_RULES": "1. 結合當日日曆事件判斷偏差原因。\n2. 將新發現融合進原有的全域累積鐵律中（精煉保留3-5條長期有效原則）。",
    "GLOBAL_LESSON_1D": "（尚無歷史1D累積教訓，今日為初始基準日）",
    "GLOBAL_LESSON_30D": "（尚無歷史30D累積教訓，今日為初始基準日）"
}

def load_system_rules(q_gas_get):
    rows = q_gas_get("System_Rules")
    res = dict(DEFAULT_RULES_MAP)
    for r in (rows or []):
        k = str(r.get("Rule_Key") or "").strip()
        v = str(r.get("Rule_Value") or "").strip()
        if k in res and v:
            res[k] = v
    return res

def save_system_rule(q_gas_get, q_gas_post, rule_key, rule_val):
    now_et = get_et_time_str()
    rows = q_gas_get("System_Rules")
    for r in (rows or []):
        if str(r.get("Rule_Key") or "").strip() == rule_key and r.get("_row"):
            q_gas_post({"sheet": "System_Rules", "action": "update", "row": int(r["_row"]), "data": {"Rule_Value": rule_val, "Updated_At": now_et}})
            return
    q_gas_post({"sheet": "System_Rules", "action": "append", "data": {"Rule_Key": rule_key, "Rule_Value": rule_val, "Updated_At": now_et}})

def get_upcoming_catalysts(cal_rows, ticker="MACRO", days_ahead=7):
    today_dt = datetime.now(ET_TZ).date()
    end_dt = today_dt + timedelta(days=days_ahead)
    matched = []
    for r in (cal_rows or []):
        d_str = str(r.get("Date") or "")[:10]
        try:
            ev_dt = datetime.strptime(d_str, "%Y-%m-%d").date()
        except Exception:
            continue
        if not (today_dt - timedelta(days=1) <= ev_dt <= end_dt):
            continue
        tk = str(r.get("Ticker") or "MACRO").strip().upper()
        if tk in ("MACRO", ticker.upper()):
            diff_d = (ev_dt - today_dt).days
            tag = "今日" if diff_d == 0 else ("昨日" if diff_d < 0 else f"{diff_d}日後")
            matched.append(f"- [{d_str} ({tag})] {tk} {r.get('Event_Type','')}: {r.get('Title','')} ({r.get('Impact_Note','')})")
    return "\n".join(matched) if matched else "未來區間內暫無已登記重大日曆事件。"

def sync_online_catalysts(q_gas_get, q_gas_post):
    today_et = get_et_date_str()
    existing = q_gas_get("Catalyst_Calendar")
    seen = {f"{str(r.get('Date',''))[:10]}|{str(r.get('Ticker','')).upper()}|{str(r.get('Title','')).strip()}" for r in existing}
    new_events = []
    y_host = "query2.finance." + "yahoo.com"
    for w in q_gas_get("Watchlist"):
        tk = str(w.get("Ticker") or "").strip().upper()
        if not tk or tk in ("SPY", "QQQ", "GC=F"):
            continue
        try:
            url = f"https://{y_host}/v10/finance/quoteSummary/{tk}?modules=calendarEvents"
            res = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10).json()
            earn_arr = res.get("quoteSummary", {}).get("result", [{}])[0].get("calendarEvents", {}).get("earnings", {}).get("earningsDate", [])
            if earn_arr:
                fmt_d = str(earn_arr[0].get("fmt") or "")[:10]
                k = f"{fmt_d}|{tk}|財報公布 (Earnings)"
                if fmt_d >= today_et and k not in seen:
                    seen.add(k)
                    new_events.append({"Date": fmt_d, "Ticker": tk, "Event_Type": "財報", "Title": "財報公布 (Earnings)", "Impact_Note": "Yahoo Finance 自動同步"})
        except Exception:
            pass
    ai_cal = safe_json_extract(ask_ai(
        f"美東日期 {today_et}，列出未來30天美國重要宏觀經濟日程(FOMC/CPI/NFP)。輸出純JSON陣列：[{\"date\":\"YYYY-MM-DD\",\"title\":\"事件\",\"impact\":\"影響\"}]",
        system_prompt="你是美股宏觀日曆助手，只輸出確定排程的純JSON陣列。", json_mode=True
    ).get("text", ""))
    if isinstance(ai_cal, list):
        for ev in ai_cal[:8]:
            d_s, t_s = str(ev.get("date") or "")[:10], str(ev.get("title") or "").strip()
            if d_s >= today_et and t_s and f"{d_s}|MACRO|{t_s}" not in seen:
                new_events.append({"Date": d_s, "Ticker": "MACRO", "Event_Type": "宏觀", "Title": t_s, "Impact_Note": str(ev.get("impact") or "")})
    if new_events:
        q_gas_post({"sheet": "Catalyst_Calendar", "action": "append", "data": new_events})
    return {"ok": True, "added": len(new_events)}
# === END: quant_engine.py (第 2A 段 - 獨立 System_Rules 讀寫與自動 Online 抓取日曆助手) ===


# === START: quant_app.py (第 2B 段 - 觀察股、交易、Online 同步日曆、兩層 System_Rules、Notes 與 Cron API) ===
@quant_bp.route("/api/watchlist", methods=["POST"])
def quant_watchlist():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    sub = str(body.get("sub_action") or "add").strip()
    if sub == "delete":
        row_id = str(body.get("row_id") or "")
        if ":" in row_id:
            q_gas_post({"sheet": "Watchlist", "action": "delete", "row": int(row_id.split(":", 1)[1])})
        return jsonify({"ok": True})
    tk = str(body.get("ticker") or "").strip().upper()
    if not tk:
        return jsonify({"ok": False, "error": "請輸入標的代碼"}), 400
    q_gas_post({"sheet": "Watchlist", "action": "append", "data": {
        "Ticker": tk, "Asset_Type": str(body.get("asset_type") or "STOCK").upper(),
        "Added_Date": str(body.get("client_date") or get_et_date_str())
    }})
    return jsonify({"ok": True})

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
        _, idx_str = row_id.split(":", 1)
        q_gas_post({"sheet": sheet_name, "action": "delete", "row": int(idx_str)})
        return jsonify({"ok": True})

    date_s = str(body.get("date") or body.get("client_date") or get_et_date_str()).strip()
    broker = str(body.get("broker") or "Futu").strip()
    asset_type = str(body.get("asset_type") or "STOCK").strip().upper()
    ticker = str(body.get("ticker") or "").strip().upper()
    opt_type = str(body.get("option_type") or "").strip().upper()
    strike = str(body.get("strike") or "").strip()
    expiry = str(body.get("expiry") or "").strip()
    action = str(body.get("action") or "BUY").strip().upper()
    qty = float(body.get("qty") or 0)
    price = float(body.get("price") or 0)
    fee_in = body.get("fee")
    fee = float(fee_in) if fee_in not in (None, "") else calc_us_trade_fee(broker, asset_type, action, qty, price)
    mult = 100.0 if asset_type == "OPTION" else 1.0
    signed = 1.0 if action in ("SELL", "STO", "STC") else -1.0
    total_amount = round((signed * qty * price * mult) - fee, 2)
    note = str(body.get("notes") or "").strip()
    now_s = get_et_time_str()

    if not ticker or qty <= 0:
        return jsonify({"ok": False, "error": "請填寫標的代碼與數量"}), 400

    row_dict = {
        "Date": date_s, "Broker": broker, "Action": action, "Asset_Type": asset_type,
        "Ticker": ticker, "Option_Type": opt_type, "Strike": strike, "Expiry": expiry,
        "Qty": qty, "Price": price, "Fee": fee, "Total_Amount": total_amount,
        "Note": note, "Status": "OPEN", "Created_At": now_s
    }
    q_gas_post({"sheet": sheet_name, "action": "append", "data": row_dict})
    return jsonify({"ok": True})

@quant_bp.route("/api/calendar", methods=["POST"])
def quant_calendar():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    sub = str(body.get("sub_action") or "add").strip()
    if sub == "sync_online":
        return jsonify(sync_online_calendar_engine(q_gas_get, q_gas_post, trigger_label="手動點擊同步"))
    if sub == "delete":
        row_id = str(body.get("row_id") or "")
        if ":" not in row_id:
            return jsonify({"ok": False, "error": "Invalid row_id"}), 400
        _, idx_str = row_id.split(":", 1)
        q_gas_post({"sheet": "Catalyst_Calendar", "action": "delete", "row": int(idx_str)})
        return jsonify({"ok": True})

    date_s = str(body.get("date") or get_et_date_str()).strip()
    ticker = str(body.get("ticker") or "MACRO").strip().upper()
    ev_type = str(body.get("event_type") or "事件").strip()
    title = str(body.get("title") or "").strip()
    impact = str(body.get("impact_note") or "").strip()
    if not title:
        return jsonify({"ok": False, "error": "請輸入事件標題"}), 400
    q_gas_post({
        "sheet": "Catalyst_Calendar",
        "action": "append",
        "data": {"Date": date_s, "Ticker": ticker, "Event_Type": ev_type, "Title": title, "Impact_Note": impact}
    })
    return jsonify({"ok": True})

@quant_bp.route("/api/rules", methods=["POST"])
def quant_rules():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    updates = body.get("rules") if isinstance(body.get("rules"), dict) else {}
    for k, v in updates.items():
        if str(k).strip():
            save_system_rule_item(q_gas_get, q_gas_post, str(k).strip(), str(v).strip(), bump_ts=True)
    return jsonify({"ok": True})

@quant_bp.route("/api/notes", methods=["POST"])
def quant_notes():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    sub = str(body.get("sub_action") or "").strip()
    if sub == "create_topic":
        title = str(body.get("title") or "").strip()
        if not title:
            return jsonify({"ok": False, "error": "主題名稱不能為空"}), 400
        nid = f"note_{int(time.time() * 1000)}"
        q_gas_post({"sheet": "notes", "action": "append", "data": {"NoteID": nid, "主題名稱": title, "置頂重點": "", "Gemini連結": "", "筆記內容": ""}})
        return jsonify({"ok": True, "id": nid})

    row_id = str(body.get("row_id") or "")
    row_num = int(row_id.split(":", 1)[1]) if ":" in row_id else 0
    rows = q_gas_get("notes")
    cur = next((r for r in rows if int(r.get("_row") or 0) == row_num), None)
    if not cur:
        return jsonify({"ok": False, "error": "找不到該主題筆記"}), 404

    lines = [x.strip() for x in str(cur.get("筆記內容") or "").split("\n") if x.strip()]
    upd = {}
    if sub == "rename_topic":
        upd["主題名稱"] = str(body.get("title") or "").strip()
    elif sub == "save_meta":
        upd["置頂重點"] = str(body.get("pinned") or "").strip()
        upd["Gemini連結"] = str(body.get("gemini_url") or "").strip()
    elif sub == "add_line":
        dt_p = str(body.get("client_date") or get_hk_date_str()).strip()
        lines.insert(0, f"[{dt_p}] {str(body.get('text') or '').strip()}")
        upd["筆記內容"] = "\n".join(lines)
    elif sub == "edit_line":
        l_idx = int(body.get("line_index", -1))
        if 0 <= l_idx < len(lines):
            lines[l_idx] = str(body.get("new_line") or "").strip()
            upd["筆記內容"] = "\n".join(lines)
    elif sub == "delete_line":
        l_idx = int(body.get("line_index", -1))
        if 0 <= l_idx < len(lines):
            lines.pop(l_idx)
            upd["筆記內容"] = "\n".join(lines)

    q_gas_post({"sheet": "notes", "action": "update", "row": row_num, "data": upd})
    return jsonify({"ok": True})

@quant_bp.route("/api/cron", methods=["GET", "POST"])
def quant_cron():
    expected_secret = os.environ.get("CRON_SECRET", "").strip()
    provided = request.args.get("secret", "").strip() or request.headers.get("X-Cron-Secret", "").strip()
    pin_ok = bool(request.headers.get("X-App-Pin", "").strip()) and _check_quant_pin(request)
    if not pin_ok and expected_secret and provided != expected_secret:
        return jsonify({"ok": False, "error": "Invalid CRON_SECRET"}), 401
    mode = str(request.args.get("mode") or "pre").strip().lower()
    only_tk = str(request.args.get("ticker") or "").strip().upper()
    if only_tk:
        fn = run_pre_market_prediction if mode == "pre" else run_post_market_reflection
        return jsonify(fn(q_gas_get, q_gas_post, only_tk, asset_category="STOCK"))
    return jsonify(run_quant_cron(q_gas_get, q_gas_post, mode=mode))
# === END: quant_app.py (第 2B 段 - 觀察股、交易、Online 同步日曆、兩層 System_Rules、Notes 與 Cron API) ===



# === START: quant_engine.py (第 2C 段 - 收市後覆盤自動融合更新 System_Rules 全域累積鐵律引擎) ===
import re

def _is_30d_due(pre_analysis, today_et):
    m = re.search(r"\[30D→(\d{4}-\d{2}-\d{2})\]", str(pre_analysis or ""))
    if not m:
        return True
    return today_et >= m.group(1)

def run_post_market_cycle(q_gas_get, q_gas_post):
    today_et = get_et_date_str()
    now_et = get_et_time_str()
    mkt_logs = q_gas_get("Market_Logs")
    stk_logs = q_gas_get("Stock_Logs")
    cal_rows = q_gas_get("Catalyst_Calendar")
    rules_map = load_system_rules(q_gas_get)
    post_rules = rules_map["POST_RULES"]
    cur_lesson_1d = rules_map["GLOBAL_LESSON_1D"]
    cur_lesson_30d = rules_map["GLOBAL_LESSON_30D"]
    updated_mkt, updated_stk = 0, 0
    changed_1d, changed_30d = False, False

    for r in mkt_logs:
        if str(r.get("Status") or "").strip().upper() not in ("PENDING", "PRE_DONE"):
            continue
        ana = str(r.get("Pre_Analysis") or "")
        is_30d = "[30D" in ana
        if is_30d and not _is_30d_due(ana, today_et):
            continue
        row_num = int(r.get("_row") or 0)
        if not row_num:
            continue

        cat = str(r.get("Category") or "").upper()
        if "GOLD" in cat:
            g_q = fetch_quote_and_technicals("GC=F")
            g_s = "+" if float(g_q.get("change_pct") or 0) >= 0 else ""
            actual_str = f"GC=F ${g_q.get('price','-')} ({g_s}{g_q.get('change_pct',0)}%)"
        else:
            s_q = fetch_quote_and_technicals("SPY")
            q_q = fetch_quote_and_technicals("QQQ")
            s_s = "+" if float(s_q.get("change_pct") or 0) >= 0 else ""
            q_s = "+" if float(q_q.get("change_pct") or 0) >= 0 else ""
            actual_str = f"SPY ${s_q.get('price','-')} ({s_s}{s_q.get('change_pct',0)}%) · QQQ ${q_q.get('price','-')} ({q_s}{q_q.get('change_pct',0)}%)"

        base_lesson = cur_lesson_30d if is_30d else cur_lesson_1d
        cal_ctx = get_upcoming_catalysts(cal_rows, "MACRO", 1)
        ref_p = safe_json_extract(ask_ai(
            f"類別：{cat}（{'30D波段' if is_30d else '1D即日'}）\n【覆盤準則】\n{post_rules}\n"
            f"【目前全域累積鐵律（Apply For All）】\n{base_lesson}\n【當日/昨日重要日曆】\n{cal_ctx}\n"
            f"開市前預測：{r.get('Pre_Pred_Dir','')} ({r.get('Pre_Pred_Pct','')})｜推演：{ana}\n實際表現：{actual_str}\n"
            "輸出純JSON：{\"post_analysis\":\"一句話點評實際走勢與日曆影響\",\"cumulative_lesson\":\"融合原有鐵律與今日新發現的最新全域累積鐵律(精煉3-5條，180字內)\"}",
            system_prompt="你是量化覆盤教練，負責維護全市場通用的遞歸累積鐵律，只輸出純JSON。", json_mode=True
        ).get("text", "")) or {}

        new_lesson = str(ref_p.get("cumulative_lesson") or base_lesson).strip()
        if is_30d:
            cur_lesson_30d = new_lesson
            changed_30d = True
        else:
            cur_lesson_1d = new_lesson
            changed_1d = True

        q_gas_post({"sheet": "Market_Logs", "action": "update", "row": row_num,
                    "data": {"Post_Actual_Pct": actual_str, "Post_Analysis": ref_p.get("post_analysis", "已完成收市核對"),
                             "Reflection_Lesson": new_lesson, "Updated_At": now_et, "Status": "COMPLETED"}})
        updated_mkt += 1

    for r in stk_logs:
        if str(r.get("Status") or "").strip().upper() not in ("PENDING", "PRE_DONE"):
            continue
        ana = str(r.get("Pre_Analysis") or "")
        is_30d = "[30D" in ana
        if is_30d and not _is_30d_due(ana, today_et):
            continue
        row_num = int(r.get("_row") or 0)
        tk = str(r.get("Ticker") or "").strip().upper()
        if not row_num or not tk:
            continue
        q_d = fetch_quote_and_technicals(tk)
        if not q_d.get("ok"):
            continue

        sign = "+" if float(q_d.get("change_pct") or 0) >= 0 else ""
        actual_str = f"${q_d.get('price','-')} ({sign}{q_d.get('change_pct',0)}%)"
        base_lesson = cur_lesson_30d if is_30d else cur_lesson_1d
        cal_ctx = get_upcoming_catalysts(cal_rows, tk, 1)
        ref_p = safe_json_extract(ask_ai(
            f"標的：{tk}（{'30D波段' if is_30d else '1D即日'}）\n【覆盤準則】\n{post_rules}\n"
            f"【目前全域累積鐵律（Apply For All）】\n{base_lesson}\n【當日/昨日重要日曆】\n{cal_ctx}\n"
            f"開市前預測：{r.get('Pre_Pred_Dir','')} ({r.get('Pre_Pred_Pct','')})｜推演：{ana}\n實際表現：{actual_str}\n"
            "輸出純JSON：{\"post_analysis\":\"一句話點評收市表現\",\"cumulative_lesson\":\"融合原有鐵律與今日新發現的最新全域累積鐵律(精煉3-5條，180字內)\"}",
            system_prompt="你是量化覆盤教練，負責維護全市場通用的遞歸累積鐵律，只輸出純JSON。", json_mode=True
        ).get("text", "")) or {}

        new_lesson = str(ref_p.get("cumulative_lesson") or base_lesson).strip()
        if is_30d:
            cur_lesson_30d = new_lesson
            changed_30d = True
        else:
            cur_lesson_1d = new_lesson
            changed_1d = True

        q_gas_post({"sheet": "Stock_Logs", "action": "update", "row": row_num,
                    "data": {"Post_Actual_Pct": actual_str, "Post_Analysis": ref_p.get("post_analysis", "已完成收市核對"),
                             "Reflection_Lesson": new_lesson, "Updated_At": now_et, "Status": "COMPLETED"}})
        updated_stk += 1

    if changed_1d:
        save_system_rule(q_gas_get, q_gas_post, "GLOBAL_LESSON_1D", cur_lesson_1d)
    if changed_30d:
        save_system_rule(q_gas_get, q_gas_post, "GLOBAL_LESSON_30D", cur_lesson_30d)

    return {"ok": True, "updated_market": updated_mkt, "updated_stocks": updated_stk}
# === END: quant_engine.py (第 2C 段 - 收市後覆盤自動融合更新 System_Rules 全域累積鐵律引擎) ===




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


# === START: quant_app.py (第 4 段 - 市場觀察置頂實戰鐵律看板、4 次分頁與日曆同步狀態列 HTML) ===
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
  <div id="page-market" class="page active">
    <div id="liveRulesBanner" class="card" style="border-left:4px solid var(--primary);margin-bottom:10px;">
      <div style="display:flex;justify-content:space-between;align-items:center;cursor:pointer;" onclick="toggleBannerBody()">
        <strong style="font-size:13.5px;">📜 AI 最新實戰鐵律（兩層累積）</strong>
        <span id="rulesLastUpdatedBadge" class="muted" style="color:var(--primary);font-weight:700;">🕒 Last Updated: 載入中...</span>
      </div>
      <div id="liveRulesBody" style="margin-top:8px;font-size:12px;line-height:1.55;">
        <div style="margin-bottom:6px;">
          <span class="badge">第一層：全域 Apply For All</span>
          <div id="bannerL1Text" style="margin-top:3px;white-space:pre-line;">載入中...</div>
        </div>
        <div>
          <span class="badge" style="background:rgba(16,185,129,0.15);color:var(--success);">第二層：分類專屬（大市 / 黃金 / 個股）</span>
          <div id="bannerL2Text" style="margin-top:3px;white-space:pre-line;">載入中...</div>
        </div>
      </div>
    </div>

    <div class="pill-group" id="mktSubTabs">
      <button type="button" class="pill active" onclick="switchMktSub('index', this)">大市走勢</button>
      <button type="button" class="pill" onclick="switchMktSub('gold', this)">金價走勢</button>
      <button type="button" class="pill" onclick="switchMktSub('cal', this)">重要日曆</button>
      <button type="button" class="pill" onclick="switchMktSub('stock', this)">觀察股清單</button>
    </div>

    <div id="sub-index">
      <div class="card">
        <div class="card-title"><span>🇺🇸 美股大市即時報價 (SPY / QQQ)</span><button class="btn btn-sub btn-sm" onclick="refreshMarketQuotes(['SPY','QQQ'])">刷新報價</button></div>
        <div id="indexQuoteBox"><div class="muted">點擊「刷新報價」取得即時數據與 RSI/MA</div></div>
      </div>
      <div class="card">
        <div class="card-title">
          <span>🔮 大市預測與收市覆盤紀錄</span>
          <div style="display:flex;gap:6px;">
            <button class="btn btn-sub btn-sm" onclick="triggerManualPred('', true)">+ 30D展望</button>
            <span class="muted" id="mktLogCount" style="align-self:center;">0 筆</span>
          </div>
        </div>
        <div id="marketLogList"><div class="muted">載入中...</div></div>
      </div>
    </div>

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

    <div id="sub-cal" class="hidden">
      <div class="card">
        <div class="card-title">
          <span>📅 重要日曆（財報 / 議息 / CPI）</span>
          <button class="btn btn-sm" onclick="syncOnlineCalendar()">🌐 Online 同步日曆</button>
        </div>
        <div id="calSyncStatusBar" class="muted" style="padding:7px 10px;border-radius:8px;background:var(--bg);border:1px solid var(--border);margin-bottom:10px;">
          🕒 同步狀態：讀取中...
        </div>
        <div class="row">
          <input type="date" id="calDateInput" style="max-width:155px;">
          <input type="text" id="calTickerInput" placeholder="標的 (MACRO 或 NVDA)" style="max-width:155px;">
          <input type="text" id="calTypeInput" placeholder="類型 (如 財報 / FOMC)">
        </div>
        <div class="row">
          <input type="text" id="calTitleInput" placeholder="事件標題（如：Q4 業績公布 / 聯儲局議息）">
          <input type="text" id="calImpactInput" placeholder="影響備註（選填）">
          <button class="btn" style="width:auto;white-space:nowrap;" onclick="addCatalystEvent()">加入</button>
        </div>
        <div id="catalystList" style="margin-top:8px;"><div class="muted">載入中...</div></div>
      </div>
    </div>

    <div id="sub-stock" class="hidden">
      <div class="card">
        <div class="card-title"><span>🔭 觀察股清單 (Watchlist)</span><button class="btn btn-sub btn-sm" onclick="refreshWatchlistQuotes()">刷新全部報價</button></div>
        <div class="row">
          <input type="text" id="newWatchTicker" placeholder="輸入美股代碼（如：NVDA、TSLA）" onkeydown="if(event.key==='Enter')addWatchTicker()">
          <button class="btn" style="width:auto;white-space:nowrap;" onclick="addWatchTicker()">加入</button>
        </div>
        <div id="watchlistBox"><div class="muted">載入中...</div></div>
      </div>
    </div>
  </div>

  <div id="page-real" class="page">
    <div id="realTradeFormWrap"></div>
    <div class="card">
      <div class="card-title"><span>💰 實倉成交流水 (Real_Trades)</span><span class="muted" id="realCount">0 筆</span></div>
      <div id="realTradeList"><div class="muted">載入中...</div></div>
    </div>
  </div>

  <div id="page-paper" class="page">
    <div id="paperTradeFormWrap"></div>
    <div class="card">
      <div class="card-title"><span>📄 模擬倉成交流水 (Paper_Trades)</span><span class="muted" id="paperCount">0 筆</span></div>
      <div id="paperTradeList"><div class="muted">載入中...</div></div>
    </div>
  </div>

  <div id="page-notes" class="page">
    <div id="editNoteLineMask" class="modal-mask hidden">
      <div class="modal-box" style="max-width:440px;">
        <div style="font-size:16px;font-weight:800;margin-bottom:10px;">✏️ 修改筆記紀錄</div>
        <input type="hidden" id="editNoteLineIdx">
        <div style="margin-bottom:8px;">
          <textarea id="editNoteLineInput" oninput="autoGrowNoteBox(this)" style="min-height:80px;overflow-y:hidden;line-height:1.55;"></textarea>
        </div>
        <div class="row" style="margin-top:12px;margin-bottom:0;justify-content:flex-end;gap:8px;">
          <button class="btn btn-sub btn-sm" onclick="closeEditNoteLineModal()">取消</button>
          <button class="btn btn-sm" style="background:var(--success);" onclick="saveEditedNoteLine()">儲存修改</button>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>📂 研究與筆記基地</span>
        <button class="btn btn-sub btn-sm" style="padding:3px 8px;font-size:11px;" onclick="createNoteTopic()">+ 新主題</button>
      </div>
      <div class="pill-group" id="unifiedHubTabs" style="margin-bottom:10px;"></div>
      <div id="unifiedHubBody"><div class="muted">載入中...</div></div>
    </div>
  </div>
</div>

<nav class="bottom-nav">
  <button class="nav-btn active" onclick="switchTab('market', this)"><span class="ico">📈</span>市場觀察</button>
  <button class="nav-btn" onclick="switchTab('real', this)"><span class="ico">💰</span>實倉</button>
  <button class="nav-btn" onclick="switchTab('paper', this)"><span class="ico">📄</span>模擬倉</button>
  <button class="nav-btn" onclick="switchTab('notes', this)"><span class="ico">📂</span>研究筆記</button>
</nav>
'''
# === END: quant_app.py (第 4 段 - 市場觀察置頂實戰鐵律看板、4 次分頁與日曆同步狀態列 HTML) ===


# === START: quant_app.py (第 5 段 - 前端核心 JS：PIN 驗證、自動雙主題與 10 張表儀表板載入) ===
QUANT_JS_CORE = r'''<script>
const BASE_PATH = "/quant";
let APP_PIN = localStorage.getItem("quant_pin") || "";
let DASH_DATA = {
  watchlist: [], projects: [], chats: [], market_logs: [], stock_logs: [],
  real_trades: [], paper_trades: [], catalysts: [], system_rules: {}, notes: []
};
let QUOTE_CACHE = {};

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
  ["index", "gold", "cal", "stock"].forEach(k => {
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
      catalysts: data.catalysts || [],
      system_rules: data.system_rules || {},
      notes: data.notes || []
    };
    renderTwoLayerBanner();
    renderMarketLogs();
    renderCatalysts();
    renderWatchlist();
    renderTrades("real");
    renderTrades("paper");
    renderUnifiedHub();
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
    + '<div class="muted" style="margin-top:3px;">RSI:' + (q.rsi14 ?? "-") + ' · MA20:$' + (q.ma20 ?? "-") + ' · MA50:$' + (q.ma50 ?? "-") + ' · MA200:$' + (q.ma200 ?? "-") + '</div></div></div>';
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
      renderUnifiedHub();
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
# === END: quant_app.py (第 5 段 - 前端核心 JS：PIN 驗證、自動雙主題與 10 張表儀表板載入) ===


# === START: quant_app.py (第 6A 段 - 極簡綠紅幅度同字級標題、Online 同步重要日曆與觀察股清單 JS) ===
QUANT_JS_MARKET = r'''
function _cleanDateStr(val) {
  const s = String(val || "").trim();
  if (!s) return "";
  if (s.includes("T")) {
    const d = new Date(s);
    if (!isNaN(d.getTime())) {
      return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
    }
    return s.slice(0, 10);
  }
  return s.slice(0, 10);
}

function _fmtPctVal(val) {
  if (val === null || val === undefined || val === "") return "";
  const s = String(val).trim();
  if (s.includes("%") || s.includes("$")) return s;
  const n = Number(s);
  if (!isNaN(n)) {
    const pct = Math.abs(n) < 1 ? (n * 100) : n;
    const clean = Number(pct.toFixed(2));
    return (clean > 0 ? "+" : "") + clean + "%";
  }
  return s;
}

function _renderLogBubble(r) {
  const dt = _cleanDateStr(r.Date);
  const st = String(r.Status || "PENDING").toUpperCase();
  const dir = String(r.Pre_Pred_Dir || "").trim();
  const pct = _fmtPctVal(r.Pre_Pred_Pct);
  const actual = _fmtPctVal(r.Post_Actual_Pct);
  const anaRaw = String(r.Pre_Analysis || "");
  const is30d = anaRaw.includes("[30D");
  const isUp = dir.includes("升") || dir.toUpperCase().includes("UP") || pct.startsWith("+");
  const isDown = dir.includes("跌") || dir.toUpperCase().includes("DOWN") || pct.startsWith("-");
  const pctColor = isUp ? "var(--success)" : (isDown ? "var(--danger)" : "var(--text)");
  const pctDisplay = pct || dir || "-";
  const horizonTag = is30d ? '<span class="badge" style="background:#7c3aed;color:#fff;margin-right:6px;">30D波段</span>' : '';

  return '<div style="padding:12px;margin-bottom:10px;border-radius:12px;background:var(--bg);border:1px solid var(--border);">'
    + '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">'
    + '<div style="display:flex;align-items:center;font-size:11.5px;font-weight:700;"><span class="badge" style="margin-right:6px;">' + dt + '</span>' + horizonTag
    + '<span style="color:' + pctColor + ';font-weight:800;font-size:11.5px;">' + pctDisplay + '</span></div>'
    + '<span class="badge">' + st + '</span>'
    + '</div>'
    + (anaRaw ? '<div style="font-size:13px;line-height:1.55;margin-bottom:6px;"><b>📈 市前推演：</b>' + anaRaw + '</div>' : '')
    + ((actual || r.Post_Analysis) ? '<div style="font-size:13px;line-height:1.55;padding-top:6px;border-top:1px dashed var(--border);margin-bottom:6px;"><b>🔔 收市回顧：</b>' + (actual ? '<span style="font-weight:700;">' + actual + '</span> ' : '') + (r.Post_Analysis || '') + '</div>' : '')
    + (r.Reflection_Lesson ? '<div style="font-size:12.5px;line-height:1.5;color:var(--primary);padding-top:6px;border-top:1px dashed var(--border);"><b>💡 覆盤教訓：</b>' + r.Reflection_Lesson + '</div>' : '')
    + '</div>';
}

function renderMarketLogs() {
  const mList = DASH_DATA.market_logs || [];
  const gBox = document.getElementById("goldLogList");
  const mBox = document.getElementById("marketLogList");
  const cntEl = document.getElementById("mktLogCount");
  const idxLogs = mList.filter(r => !String(r.Category || "").toUpperCase().includes("GOLD"));
  const goldLogs = mList.filter(r => String(r.Category || "").toUpperCase().includes("GOLD"));
  if (cntEl) cntEl.textContent = idxLogs.length + " 筆";
  if (mBox) mBox.innerHTML = idxLogs.length ? idxLogs.slice(0, 20).map(_renderLogBubble).join("") : '<div class="muted">暫無大市預測紀錄</div>';
  if (gBox) gBox.innerHTML = goldLogs.length ? goldLogs.slice(0, 20).map(_renderLogBubble).join("") : '<div class="muted">暫無黃金預測紀錄</div>';
}

async function triggerManualPred(ticker = "", force30d = false) {
  setSync("AI 推演中...");
  const qs = "?mode=pre" + (force30d ? "&force_30d=1" : "") + (ticker ? "&ticker=" + encodeURIComponent(ticker) : "");
  const res = await fetch(BASE_PATH + "/api/cron" + qs, { headers: apiHeaders() });
  const out = await res.json();
  if (!out.ok) {
    setSync("推演失敗", false);
    return alert(out.error || "推演失敗");
  }
  await loadDash(true);
}

async function syncOnlineCalendar() {
  setSync("同步日曆中...");
  const res = await fetch(BASE_PATH + "/api/calendar", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "sync_online" })
  });
  const out = await res.json();
  if (!out.ok) {
    setSync("同步失敗", false);
    return alert(out.error || "同步失敗");
  }
  await loadDash(true);
  alert("已從 Online 同步新增 " + (out.added || 0) + " 項重要日曆事件！");
}

async function addCatalystEvent() {
  const dt = document.getElementById("calDateInput").value;
  const tk = document.getElementById("calTickerInput").value.trim().toUpperCase() || "MACRO";
  const tp = document.getElementById("calTypeInput").value.trim() || "事件";
  const title = document.getElementById("calTitleInput").value.trim();
  const imp = document.getElementById("calImpactInput").value.trim();
  if (!dt || !title) return alert("請填寫日期與事件標題");
  setSync("新增日曆...");
  await fetch(BASE_PATH + "/api/calendar", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "add", date: dt, ticker: tk, event_type: tp, title, impact_note: imp })
  });
  ["calTitleInput", "calImpactInput"].forEach(id => { const el = document.getElementById(id); if (el) el.value = ""; });
  await loadDash(true);
}

async function deleteCatalystEvent(rowId) {
  if (!confirm("確定刪除此重要日曆事件？")) return;
  setSync("刪除中...");
  await fetch(BASE_PATH + "/api/calendar", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "delete", row_id: rowId })
  });
  await loadDash(true);
}

function renderCatalysts() {
  const box = document.getElementById("catalystList");
  const list = DASH_DATA.catalysts || [];
  if (!box) return;
  if (!list.length) {
    box.innerHTML = '<div class="muted">暫無已登記重要事件（可按右上「🌐 Online 同步日曆」或手動新增）</div>';
    return;
  }
  box.innerHTML = list.map(c => '<div class="list-item"><div style="flex:1;">'
    + '<div style="font-weight:800;font-size:13.5px;"><span class="badge">' + _cleanDateStr(c.Date) + '</span> <span class="badge">' + (c.Ticker || "MACRO") + '</span> ' + (c.Event_Type || "") + ' · ' + (c.Title || "") + '</div>'
    + (c.Impact_Note ? '<div class="muted" style="margin-top:3px;">影響：' + c.Impact_Note + '</div>' : '')
    + '</div><button class="icon-btn" style="padding:3px 7px;font-size:11px;color:var(--danger);" onclick="deleteCatalystEvent(\'' + (c.row_id || "") + '\')">刪除</button></div>').join("");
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
  const list = (DASH_DATA.watchlist || []).filter(w => {
    const tk = String(w.Ticker || "").toUpperCase();
    return tk && tk !== "SPY" && tk !== "QQQ" && tk !== "GC=F";
  });
  if (!list.length) {
    box.innerHTML = '<div class="muted">觀察股清單為空，請在上方輸入代碼加入</div>';
    return;
  }
  box.innerHTML = list.map(w => {
    const tk = String(w.Ticker || "").toUpperCase();
    const q = QUOTE_CACHE[tk];
    const qText = (q && q.ok) ? ('$' + q.price + ' (' + (q.change_pct >= 0 ? "+" : "") + q.change_pct + '%) · RSI:' + (q.rsi14 ?? "-")) : ('加入日期：' + _cleanDateStr(w.Added_Date));
    return '<div class="list-item"><div style="flex:1;"><div style="font-weight:800;font-size:14px;">' + tk + '</div>'
      + '<div class="muted" style="margin-top:2px;">' + qText + '</div></div>'
      + '<div style="display:flex;gap:6px;">'
      + '<button class="btn btn-sub btn-sm" onclick="refreshMarketQuotes([\'' + tk + '\'])">報價</button>'
      + '<button class="icon-btn" style="padding:3px 7px;font-size:11px;color:var(--danger);" onclick="deleteWatchTicker(\'' + (w.row_id || "") + '\')">移除</button>'
      + '</div></div>';
  }).join("");
}
'''
# === END: quant_app.py (第 6A 段 - 極簡綠紅幅度同字級標題、Online 同步重要日曆與觀察股清單 JS) ===


# === START: quant_app.py (第 6B 段 - 獨立 System_Rules 四框編輯器與個股研究工作區 JS) ===
QUANT_JS_MARKET += r'''
let ACTIVE_HUB_KEY = "BRAIN";

function selectHubTab(key) {
  ACTIVE_HUB_KEY = key;
  renderUnifiedHub();
}

function toggleBannerBody() {
  const el = document.getElementById("liveRulesBody");
  if (el) el.style.display = (el.style.display === "none") ? "block" : "none";
}

function renderTwoLayerBanner() {
  const sr = DASH_DATA.system_rules || {};
  const ts = sr.RULES_LAST_UPDATED || "尚未更新";
  const b1 = document.getElementById("rulesLastUpdatedBadge");
  if (b1) b1.textContent = "🕒 Last Updated: " + ts;
  const l1 = document.getElementById("bannerL1Text");
  const l2 = document.getElementById("bannerL2Text");
  if (l1) l1.textContent = sr.L1_GLOBAL_1D || "暫無第一層全域鐵律（請於研究筆記➔閉環規則設定）";
  if (l2) {
    l2.textContent =
      "• [大市] " + (sr.L2_INDEX_1D || "暫無") + "\n" +
      "• [黃金] " + (sr.L2_GOLD_1D || "暫無") + "\n" +
      "• [個股] " + (sr.L2_STOCK_1D || "暫無");
  }
  const calBar = document.getElementById("calSyncStatusBar");
  if (calBar) calBar.textContent = "🕒 同步狀態：" + (sr.CAL_SYNC_STATUS || "等待開市前自動同步");
}

function onSelectRuleKey() {
  const sel = document.getElementById("ruleKeySelector");
  const ta = document.getElementById("ruleValueTextarea");
  if (sel && ta) ta.value = (DASH_DATA.system_rules || {})[sel.value] || "";
}

async function saveQuantRules() {
  const sel = document.getElementById("ruleKeySelector");
  const ta = document.getElementById("ruleValueTextarea");
  if (!sel || !ta) return;
  setSync("儲存系統規則...");
  await fetch(BASE_PATH + "/api/rules", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ rules: { [sel.value]: ta.value } })
  });
  await loadDash(true);
}

function _renderBrainView() {
  const sr = DASH_DATA.system_rules || {};
  const curKey = (document.getElementById("ruleKeySelector") || {}).value || "L1_GLOBAL_1D";
  const opts = [
    ["L1_GLOBAL_1D", "第一層：全域鐵律 - 1D 即日 (Apply For All)"],
    ["L1_GLOBAL_30D", "第一層：全域鐵律 - 30D 波段 (Apply For All)"],
    ["L2_INDEX_1D", "第二層：美股大市專屬 - 1D (SPY/QQQ)"],
    ["L2_INDEX_30D", "第二層：美股大市專屬 - 30D (SPY/QQQ)"],
    ["L2_GOLD_1D", "第二層：黃金專屬 - 1D (GC=F)"],
    ["L2_GOLD_30D", "第二層：黃金專屬 - 30D (GC=F)"],
    ["L2_STOCK_1D", "第二層：個股專屬 - 1D (Watchlist)"],
    ["L2_STOCK_30D", "第二層：個股專屬 - 30D (Watchlist)"],
    ["NEWS_KEYWORDS", "參數：每日環球新聞抓取關鍵字 (逗號分隔)"],
    ["UPDATE_THRESHOLD", "參數：收市覆盤修改鐵律誤差門檻 (%)"],
    ["MAX_RULES_PER_LAYER", "參數：每層累積鐵律最大保留條數"],
    ["PRE_RULES", "指令：開市前推演執行指示 (PRE_RULES)"],
    ["POST_RULES", "指令：收市三維覆盤執行指示 (POST_RULES)"]
  ].map(([k, label]) => '<option value="' + k + '"' + (k === curKey ? ' selected' : '') + '>' + label + '</option>').join("");

  return '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">'
    + '<span style="font-weight:800;font-size:13.5px;">🧠 兩層動態規則庫（App 隨時改）</span>'
    + '<span class="muted">🕒 ' + (sr.RULES_LAST_UPDATED || "尚未更新") + '</span></div>'
    + '<select id="ruleKeySelector" onchange="onSelectRuleKey()" style="margin-bottom:8px;">' + opts + '</select>'
    + '<textarea id="ruleValueTextarea" style="min-height:110px;font-size:12.5px;line-height:1.55;margin-bottom:8px;">' + (sr[curKey] || "") + '</textarea>'
    + '<button class="btn" style="width:100%;background:var(--success);" onclick="saveQuantRules()">💾 儲存此項規則至 Google Sheet</button>';
}



async function clearStockProjectChat(ticker) {
  const proj = (DASH_DATA.projects || []).find(p => String(p.Ticker || "").toUpperCase() === ticker);
  if (!proj || !confirm("確定清空 " + ticker + " 的對話紀錄？")) return;
  setSync("清空中...");
  await fetch(BASE_PATH + "/api/project", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "clear_chat", project_id: proj.Project_ID })
  });
  await loadDash(true);
}
'''
# === END: quant_app.py (第 6B 段 - 獨立 System_Rules 四框編輯器與個股研究工作區 JS) ===



# === START: quant_app.py (第 6C 段 - 個股獨立觀察視圖與研究筆記基地橫向膠囊渲染 JS) ===
QUANT_JS_MARKET += r'''
function _renderStockHubView(ticker) {
  const q = QUOTE_CACHE[ticker];
  const qHtml = (q && q.ok)
    ? _quoteCardHtml(q)
    : '<div class="muted" style="margin-bottom:8px;">點擊右上「刷新報價」取得 ' + ticker + ' 即時技術指標</div>';

  const stkLogs = (DASH_DATA.stock_logs || []).filter(r => String(r.Ticker || "").toUpperCase() === ticker);
  const logsHtml = stkLogs.length
    ? stkLogs.slice(0, 15).map(_renderLogBubble).join("")
    : '<div class="muted">尚無 ' + ticker + ' 的預測覆盤紀錄，可按上方按鈕立即推演</div>';

  const proj = (DASH_DATA.projects || []).find(p => String(p.Ticker || "").toUpperCase() === ticker);
  const msgs = proj ? (DASH_DATA.chats || []).filter(c => c.Project_ID === proj.Project_ID) : [];
  const chatHtml = msgs.length
    ? msgs.slice(-15).map(m => {
        const isU = String(m.Role || "").toLowerCase() === "user";
        return '<div style="margin-bottom:6px;padding:8px;border-radius:10px;background:' + (isU ? "var(--primary-soft)" : "var(--bg)") + ';border:1px solid var(--border);">'
          + '<div class="muted" style="font-size:10px;margin-bottom:2px;">' + (isU ? "👤 你" : "🤖 研究分析") + ' · ' + (m.Created_At || "") + '</div>'
          + '<div style="font-size:13px;line-height:1.5;white-space:pre-wrap;">' + (m.Content || "") + '</div></div>';
      }).join("")
    : '<div class="muted" style="padding:4px 0;">尚無研究對話紀錄</div>';

  return '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;flex-wrap:wrap;gap:6px;">'
    + '<span style="font-size:16px;font-weight:800;">🔭 ' + ticker + ' 獨立觀察與研究</span>'
    + '<div style="display:flex;gap:6px;">'
    + '<button class="btn btn-sub btn-sm" onclick="refreshMarketQuotes([\'' + ticker + '\'])">刷新報價</button>'
    + '<button class="btn btn-sub btn-sm" onclick="triggerManualPred(\'' + ticker + '\', false)">+ 推演</button>'
    + '<button class="btn btn-sm" onclick="triggerManualPred(\'' + ticker + '\', true)">+ 30D展望</button>'
    + '</div></div>'
    + qHtml
    + '<div style="font-weight:700;font-size:13px;margin:10px 0 6px;">💬 專屬研究工作區</div>'
    + '<div style="margin-bottom:8px;">' + chatHtml + '</div>'
    + '<div class="row" style="margin-bottom:12px;">'
    + '<input type="text" id="stkChatInput" placeholder="問關於 ' + ticker + ' 的財報、支撐阻力或期權策略..." onkeydown="if(event.key===\'Enter\')ensureAndChatStock(\'' + ticker + '\', false)">'
    + '<button class="btn" style="width:auto;white-space:nowrap;" onclick="ensureAndChatStock(\'' + ticker + '\', false)">發送</button>'
    + '<button class="btn btn-sub btn-sm" onclick="ensureAndChatStock(\'' + ticker + '\', true)">🔇 總結</button>'
    + '<button class="btn btn-sub btn-sm" style="color:var(--danger);" onclick="clearStockProjectChat(\'' + ticker + '\')">清空</button>'
    + '</div>'
    + '<div style="font-weight:700;font-size:13px;margin:10px 0 6px;padding-top:8px;border-top:1px dashed var(--border);">🔮 ' + ticker + ' 專屬預測與收市覆盤（' + stkLogs.length + ' 筆）</div>'
    + logsHtml;
}

function renderUnifiedHub() {
  const tabEl = document.getElementById("unifiedHubTabs");
  const bodyEl = document.getElementById("unifiedHubBody");
  if (!tabEl || !bodyEl) return;

  const stocks = (DASH_DATA.watchlist || [])
    .map(w => String(w.Ticker || "").trim().toUpperCase())
    .filter(tk => tk && tk !== "SPY" && tk !== "QQQ" && tk !== "GC=F");
  const uniqueStocks = [...new Set(stocks)];
  const notes = (DASH_DATA.notes || []).filter(n => n.title !== "🧠 閉環規則");

  const tabs = [{ key: "BRAIN", label: "🧠 閉環規則" }];
  uniqueStocks.forEach(tk => tabs.push({ key: "STK:" + tk, label: "📈 " + tk }));
  notes.forEach(n => tabs.push({ key: "NOTE:" + n.id, label: "📝 " + (n.title || "未命名") }));

  if (!tabs.some(t => t.key === ACTIVE_HUB_KEY)) {
    ACTIVE_HUB_KEY = "BRAIN";
  }

  tabEl.innerHTML = tabs.map(t => {
    const act = t.key === ACTIVE_HUB_KEY ? " active" : "";
    return '<button type="button" class="pill' + act + '" onclick="selectHubTab(\'' + t.key.replace(/'/g, "\\'") + '\')">' + t.label + '</button>';
  }).join("");

  if (ACTIVE_HUB_KEY === "BRAIN") {
    bodyEl.innerHTML = _renderBrainView();
    return;
  }
  if (ACTIVE_HUB_KEY.startsWith("STK:")) {
    bodyEl.innerHTML = _renderStockHubView(ACTIVE_HUB_KEY.slice(4));
    return;
  }
  if (ACTIVE_HUB_KEY.startsWith("NOTE:")) {
    ACTIVE_NOTE_ID = ACTIVE_HUB_KEY.slice(5);
    renderNotes();
  }
}
'''
# === END: quant_app.py (第 6C 段 - 個股獨立觀察視圖與研究筆記基地橫向膠囊渲染 JS) ===



# === START: quant_app.py (第 7 段 - 模擬倉 📄 圖示、交易渲染與研究筆記基地容器對接) ===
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
    + '<select id="' + p + 'opt_type" style="max-width:110px;"><option value="">非期權</option><option value="CALL">CALL</option><option value="PUT">PUT</option></select>'
    + '<input type="text" id="' + p + 'strike" placeholder="行使價 (選填)">'
    + '<input type="text" id="' + p + 'expiry" placeholder="到期日 YYYY-MM-DD">'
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
      option_type: document.getElementById(p + "opt_type").value,
      strike: document.getElementById(p + "strike").value.trim(),
      expiry: document.getElementById(p + "expiry").value.trim(),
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
  ["ticker", "strike", "expiry", "qty", "price", "fee", "notes"].forEach(k => {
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
  box.innerHTML = list.slice(0, 60).map(t => {
    const act = String(t.Action || "").toUpperCase();
    const cls = (act === "SELL" || act === "STO" || act === "STC") ? "up" : "down";
    const optParts = [t.Option_Type, t.Strike ? ("$" + t.Strike) : "", _cleanDateStr(t.Expiry)].filter(Boolean);
    const optTxt = optParts.length ? (" · " + optParts.join(" ")) : "";
    const totVal = t.Total_Amount !== undefined ? t.Total_Amount : (t.Net_Amount || 0);
    const noteVal = t.Note || t.Notes || "";
    return '<div class="list-item"><div style="flex:1;">'
      + '<div style="font-weight:800;font-size:14px;"><span class="badge">' + (t.Broker || "") + '</span> <span class="' + cls + '">' + act + '</span> ' + (t.Ticker || "") + optTxt + '</div>'
      + '<div class="muted" style="margin-top:3px;">' + _cleanDateStr(t.Date) + ' · 數量:' + (t.Qty || 0) + ' @ $' + (t.Price || 0) + ' · 手續費:$' + (t.Fee || 0) + ' · 淨額:$' + totVal + '</div>'
      + (noteVal ? '<div class="muted" style="margin-top:2px;">備註：' + noteVal + '</div>' : '')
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

_QUANT_NOTES_JS = NOTES_JS_LOGIC.replace('document.getElementById("noteActiveBody")', 'document.getElementById("unifiedHubBody")')

@quant_bp.route("/app")
def quant_app_page():
    full_html = (
        QUANT_HTML_HEAD
        + QUANT_HTML_BODY
        + QUANT_JS_CORE
        + QUANT_JS_MARKET
        + _QUANT_NOTES_JS
        + QUANT_JS_TRADES
    )
    return Response(full_html, mimetype="text/html")
# === END: quant_app.py (第 7 段 - 模擬倉 📄 圖示、交易渲染與研究筆記基地容器對接) ===
