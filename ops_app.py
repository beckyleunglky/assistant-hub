# === [OPS_APP.PY PART 1/4 START] ===
# 【功能備註】Ops 基礎設定、20秒TTL快取、OPS_GAS_URL 試算表與共用 Google Calendar 轉接引擎
import os
import re
import json
import time
import base64
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import pytz
import requests
from google import genai
from google.genai import types
from flask import Blueprint, request, jsonify, Response
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

ops_bp = Blueprint("ops_bp", __name__)

CACHE_TTL = 20.0
_CACHE_LOCK = threading.Lock()
_SHEET_CACHE = {}
_CHAT_LOG_LOCK = threading.Lock()

def invalidate_sheet_cache(sheet_name=None):
    with _CACHE_LOCK:
        if sheet_name is None:
            _SHEET_CACHE.clear()
        else:
            _SHEET_CACHE.pop(str(sheet_name).strip().lower(), None)

def safe_float(val, default=0.0):
    if val is None:
        return default
    s = re.sub(r"[^0-9.\-]", "", str(val).strip())
    if not s or s in ("-", ".", "-."):
        return default
    try:
        return float(s)
    except Exception:
        return default

def _gas_url():
    url = os.environ.get("OPS_GAS_URL", "").strip()
    if not url:
        raise RuntimeError("Missing OPS_GAS_URL")
    return url

def _gas_get(sheet_name, use_cache=True):
    key = str(sheet_name).strip().lower()
    if use_cache:
        now = time.monotonic()
        with _CACHE_LOCK:
            cached = _SHEET_CACHE.get(key)
            if cached and (now - cached[0]) < CACHE_TTL:
                return [list(r) for r in cached[1]]
    r = requests.get(_gas_url(), params={"sheet": sheet_name}, timeout=25)
    r.raise_for_status()
    d = r.json()
    if "error" in d:
        return None
    vals = d.get("values") or []
    with _CACHE_LOCK:
        _SHEET_CACHE[key] = (time.monotonic(), [list(r) for r in vals])
    return [list(r) for r in vals]

def _gas_post(payload):
    sheet_name = payload.get("sheet")
    if sheet_name:
        invalidate_sheet_cache(sheet_name)
    r = requests.post(_gas_url(), json=payload, timeout=25)
    r.raise_for_status()
    if sheet_name:
        invalidate_sheet_cache(sheet_name)
    return r.json()

class GasWorksheet:
    def __init__(self, title, rows=None):
        self.title = title
        self._rows = rows

    def get_all_values(self):
        if self._rows is not None:
            return self._rows
        vals = _gas_get(self.title)
        self._rows = vals if vals is not None else []
        return self._rows

    def append_row(self, row, value_input_option="USER_ENTERED"):
        _gas_post({"action": "append", "sheet": self.title, "rows": [row]})
        if self._rows is not None:
            self._rows.append(row)

    def update_cell(self, r_idx, c_idx, val):
        rows = self.get_all_values()
        if len(rows) >= r_idx:
            target_row = list(rows[r_idx - 1])
            while len(target_row) < c_idx:
                target_row.append("")
            target_row[c_idx - 1] = val
            _gas_post({"action": "update", "sheet": self.title, "row_index": r_idx, "row": target_row})
            rows[r_idx - 1] = target_row

    def delete_rows(self, r_idx):
        _gas_post({"action": "delete", "sheet": self.title, "row_index": r_idx})
        if self._rows is not None and len(self._rows) >= r_idx:
            self._rows.pop(r_idx - 1)

class GasSpreadsheet:
    def __init__(self):
        self._sheets = {}

    def get_or_init(self, name):
        key = name.strip().lower()
        if key not in self._sheets:
            vals = _gas_get(name)
            if vals is None:
                return None
            self._sheets[key] = GasWorksheet(name, vals)
        return self._sheets[key]

    def preload(self, names):
        missing = [n for n in names if n and n.strip().lower() not in self._sheets]
        if not missing:
            return
        with ThreadPoolExecutor(max_workers=6) as ex:
            for n, vals in ex.map(lambda x: (x, _gas_get(x)), missing):
                if vals is not None:
                    self._sheets[n.strip().lower()] = GasWorksheet(n, vals)

    def add_worksheet(self, title, rows=1000, cols=8):
        ws = GasWorksheet(title, [])
        self._sheets[title.strip().lower()] = ws
        return ws

def get_sheet():
    return GasSpreadsheet()

def get_ws_ci(sh, name):
    return sh.get_or_init(name)
# === [OPS_APP.PY PART 1/4 END] ===


# === [OPS_APP.PY PART 2/4 START] ===
# 【功能備註】Ops PIN 驗證、AI 備援引擎、Maintenance/Purchasing/Inventory 像素對齊與共用日曆讀寫
def get_hk_now():
    return datetime.now(pytz.timezone("Asia/Hong_Kong"))

def check_pin(req):
    expected = os.environ.get("OPS_PIN", "").strip()
    if not expected:
        return True
    pin = req.headers.get("X-Pin") or req.args.get("pin") or ""
    if not pin and req.is_json:
        pin = (req.get_json(silent=True) or {}).get("pin", "")
    return str(pin).strip() == expected

def _parse_json_loose(text):
    if not text:
        return None
    s = str(text).strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.IGNORECASE | re.MULTILINE).strip()
    try:
        return json.loads(s)
    except Exception:
        m = re.search(r"\{[\s\S]*\}", s)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    return None

def _call_gemini_text(prompt, sys_inst="", img_bytes=None, mime_type="image/jpeg", json_mode=False):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Missing GEMINI_API_KEY")
    client = genai.Client(api_key=api_key)
    preferred = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
    candidates = [preferred, "gemini-2.5-flash", "gemini-2.0-flash"]
    seen = []
    for m in candidates:
        if m and m not in seen:
            seen.append(m)

    contents = []
    if img_bytes:
        contents.append(types.Part.from_bytes(data=img_bytes, mime_type=mime_type))
    contents.append(prompt)

    cfg_args = {"temperature": 0.25}
    if sys_inst:
        cfg_args["system_instruction"] = sys_inst
    if json_mode:
        cfg_args["response_mime_type"] = "application/json"

    last_err = None
    for model_name in seen:
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=types.GenerateContentConfig(**cfg_args)
            )
            if resp and resp.text:
                return resp.text.strip()
        except Exception as e:
            last_err = e
    raise RuntimeError(f"Gemini failed: {last_err}")

def _call_openai_compat(url, api_key, model, prompt, sys_inst="", img_bytes=None, mime_type="image/jpeg", json_mode=False):
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    messages = []
    if sys_inst:
        messages.append({"role": "system", "content": sys_inst})
    if img_bytes:
        b64 = base64.b64encode(img_bytes).decode("utf-8")
        messages.append({
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64}"}}
            ]
        })
    else:
        messages.append({"role": "user", "content": prompt})

    payload = {"model": model, "messages": messages, "temperature": 0.25}
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    r = requests.post(url, headers=headers, json=payload, timeout=22)
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"].strip()

def generate_ai(prompt, sys_inst="", img_bytes=None, mime_type="image/jpeg", json_mode=False):
    errs = []
    if os.environ.get("GEMINI_API_KEY", "").strip():
        try:
            return _call_gemini_text(prompt, sys_inst, img_bytes, mime_type, json_mode)
        except Exception as e:
            errs.append(f"Gemini:{e}")

    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    if groq_key:
        try:
            g_model = "meta-llama/llama-4-scout-17b-16e-instruct" if img_bytes else "llama-3.3-70b-versatile"
            return _call_openai_compat("https://groq.com", groq_key, g_model, prompt, sys_inst, img_bytes, mime_type, json_mode)
        except Exception as e:
            errs.append(f"Groq:{e}")

    or_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if or_key:
        try:
            return _call_openai_compat("https://openrouter.ai", or_key, "google/gemini-2.0-flash-001", prompt, sys_inst, img_bytes, mime_type, json_mode)
        except Exception as e:
            errs.append(f"OpenRouter:{e}")

    raise RuntimeError("All AI providers failed: " + " | ".join(errs))

def load_chat_history(sh, limit=40):
    ws = get_ws_ci(sh, "ops_logs")
    if not ws:
        return []
    rows = ws.get_all_values()
    if len(rows) <= 1:
        return []
    out = []
    for r in rows[1:][-limit:]:
        if len(r) < 3:
            continue
        out.append({
            "ts": str(r[0]).strip(),
            "role": str(r[1]).strip(),
            "text": str(r[2]).strip()
        })
    return out

def append_chat_log(sh, role, text):
    with _CHAT_LOG_LOCK:
        ws = get_ws_ci(sh, "ops_logs")
        if not ws:
            ws = sh.add_worksheet("ops_logs", cols=3)
            ws.append_row(["Timestamp", "Role", "Text"])
        ws.append_row([get_hk_now().strftime("%Y-%m-%d %H:%M:%S"), role, str(text)])

def format_inventory_report(sh):
    ws = get_ws_ci(sh, "Inventory")
    if not ws:
        return "📭 找不到 Inventory 分頁"
    rows = ws.get_all_values()
    if len(rows) <= 1:
        return "📭 Inventory 目前沒有庫存紀錄"
    latest = {}
    for r in rows[1:]:
        if len(r) < 3:
            continue
        item = str(r[1]).strip()
        qty = safe_float(r[2], 0)
        unit = str(r[3]).strip() if len(r) > 3 else ""
        loc = str(r[4]).strip() if len(r) > 4 else ""
        status = str(r[5]).strip() if len(r) > 5 else ""
        if item:
            latest[item] = (qty, unit, loc, status)
    lines = ["📦 公司庫存盤點總覽："]
    for k, (q, u, l, st) in latest.items():
        q_str = f"{q:g}{u}"
        lines.append(f"• {k:<14} | {q_str:<8} | {l:<8} | {st}")
    return "\n".join(lines)

def get_upcoming_calendar_summary(days=7):
    try:
        r = requests.get(_gas_url(), params={"action": "get_cal", "days": days}, timeout=20)
        if r.status_code != 200:
            return "📅 無法讀取近期日曆"
        d = r.json()
        events = d.get("events") or []
        if not events:
            return f"📅 未來 {days} 日暫無公司排程"
        lines = [f"📅 未來 {days} 日公司排程（共 {len(events)} 項）："]
        for ev in events[:12]:
            st = str(ev.get("start", ""))[:16].replace("T", " ")
            title = str(ev.get("title", "未命名行程"))
            lines.append(f"• {st}｜{title}")
        return "\n".join(lines)
    except Exception as e:
        return f"📅 日曆連線異常：{e}"
# === [OPS_APP.PY PART 2/4 END] ===



# === [OPS_APP.PY PART 3A/4 START] ===
# 【功能備註】#列號查詢/修改/刪除指令處理與 AI 結構化/共用日曆解析
OPS_SCHEMAS = {
    "Maintenance": ["Date", "Location", "Issue", "Vendor", "Cost", "Status", "Note"],
    "Purchasing": ["Date", "Item", "Qty", "UnitPrice", "Total", "Supplier", "Status"],
    "Inventory": ["Timestamp", "Item", "Qty", "Unit", "Location", "Status"],
}

def handle_ops_row_command(sh, text):
    m_del = re.match(r"^(?:刪除|del|delete)\s+([A-Za-z_]+)\s*#?(\d+)$", text.strip(), re.I)
    if m_del:
        sheet_name, r_idx = m_del.group(1), int(m_del.group(2))
        ws = get_ws_ci(sh, sheet_name)
        if not ws:
            return f"❌ 找不到分頁 {sheet_name}"
        rows = ws.get_all_values()
        if r_idx < 2 or r_idx > len(rows):
            return f"❌ 列號 #{r_idx} 超出範圍（目前共 {len(rows)} 列）"
        deleted = rows[r_idx - 1]
        ws.delete_rows(r_idx)
        return f"🗑️ 已刪除 {sheet_name} #{r_idx}：{deleted}"

    m_upd = re.match(r"^(?:修改|edit|update)\s+([A-Za-z_]+)\s*#?(\d+)\s+第?(\d+)欄\s*(.+)$", text.strip(), re.I)
    if m_upd:
        sheet_name, r_idx, c_idx, new_val = m_upd.group(1), int(m_upd.group(2)), int(m_upd.group(3)), m_upd.group(4).strip()
        ws = get_ws_ci(sh, sheet_name)
        if not ws:
            return f"❌ 找不到分頁 {sheet_name}"
        ws.update_cell(r_idx, c_idx, new_val)
        return f"✏️ 已更新 {sheet_name} #{r_idx} 第{c_idx}欄 為：{new_val}"

    m_q = re.match(r"^(?:查詢|查|list|show)\s+([A-Za-z_]+)(?:\s+(\d+))?$", text.strip(), re.I)
    if m_q:
        sheet_name = m_q.group(1)
        limit = int(m_q.group(2) or 10)
        ws = get_ws_ci(sh, sheet_name)
        if not ws:
            return f"❌ 找不到分頁 {sheet_name}"
        rows = ws.get_all_values()
        if len(rows) <= 1:
            return f"📭 {sheet_name} 目前沒有紀錄"
        start_idx = max(2, len(rows) - limit + 1)
        lines = [f"📋 {sheet_name} 最近紀錄（共 {len(rows)-1} 筆）："]
        for idx in range(start_idx, len(rows) + 1):
            lines.append(f"#{idx} | " + " | ".join(str(x) for x in rows[idx - 1]))
        return "\n".join(lines)

    return None

def parse_ops_preview(text, img_bytes=None, mime_type="image/jpeg"):
    now = get_hk_now()
    today_str = now.strftime("%Y-%m-%d")
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")
    sys_inst = f"""你是 Ops 公司行政數據解析器（香港繁體中文）。目前香港日期：{today_str}，時間：{now_str}。
請分析用戶輸入（文字或報價單/發票/維修現場/庫存照片），回傳純 JSON（不要 markdown）：
{{
  "type": "sheet" | "calendar",
  "sheet": "Maintenance" | "Purchasing" | "Inventory",
  "rows": [["依該分頁欄位順序填入的陣列"]],
  "cal": {{"title": "行程標題", "start": "YYYY-MM-DDTHH:MM:00", "end": "YYYY-MM-DDTHH:MM:00", "desc": "備註"}},
  "summary": "給用戶確認的清晰預覽摘要"
}}
規則：
- Maintenance: ["Date(YYYY-MM-DD)", "Location", "Issue", "Vendor", "Cost(純數字HKD)", "Status(待處理/跟進中/已完成)", "Note"]
- Purchasing: ["Date(YYYY-MM-DD)", "Item", "Qty(數字)", "UnitPrice(數字)", "Total(數字)", "Supplier", "Status(已訂購/已到貨/待報價)"]
- Inventory: ["Timestamp({now_str})", "Item", "Qty(數字)", "Unit", "Location", "Status(充足/偏低/缺貨)"]
- 若涉及師傅上門、定期保養、會議或公司排程，設 type="calendar" 並填寫 cal 物件（預設時長 1 小時）。
"""
    raw = generate_ai(text or "請解析圖片中的單據或維修項目", sys_inst=sys_inst, img_bytes=img_bytes, mime_type=mime_type, json_mode=True)
    parsed = _parse_json_loose(raw)
    if not parsed or ("rows" not in parsed and "cal" not in parsed):
        raise ValueError("無法解析為結構化行政紀錄，請補充細節或改用行政諮詢模式")
    return parsed
# === [OPS_APP.PY PART 3A/4 END] ===


# === [OPS_APP.PY PART 3B/4 START] ===
# 【功能備註】Ops PWA、驗證、Bootstrap 歷史與日曆載入、以及預覽確認寫入 API
@ops_bp.route("/manifest.json")
def manifest():
    return jsonify({
        "name": "Ops 公司行政助手",
        "short_name": "Ops",
        "start_url": "/ops/app",
        "scope": "/ops/",
        "display": "standalone",
        "background_color": "#141210",
        "theme_color": "#D97706",
        "icons": [{
            "src": "data:image/svg+xml,%3Csvg xmlns='http://w3.org' viewBox='0 0 100 100'%3E%3Crect width='100' height='100' rx='22' fill='%231c1917'/%3E%3Crect x='22' y='24' width='56' height='14' rx='4' fill='%23D97706'/%3E%3Crect x='22' y='43' width='56' height='14' rx='4' fill='%23F59E0B'/%3E%3Crect x='22' y='62' width='56' height='14' rx='4' fill='%23B45309'/%3E%3C/svg%3E",
            "sizes": "192x192",
            "type": "image/svg+xml"
        }]
    })

@ops_bp.route("/sw.js")
def sw():
    js = "self.addEventListener('install',e=>self.skipWaiting());self.addEventListener('activate',e=>e.waitUntil(clients.claim()));self.addEventListener('fetch',e=>e.respondWith(fetch(e.request).catch(()=>caches.match(e.request))));"
    return Response(js, mimetype="application/javascript")

@ops_bp.route("/app")
def app_page():
    return Response(HTML_TEMPLATE, mimetype="text/html")

@ops_bp.route("/api/verify", methods=["POST"])
def api_verify():
    if not check_pin(request):
        return jsonify({"ok": False, "error": "Ops PIN 碼錯誤"}), 401
    return jsonify({"ok": True})

@ops_bp.route("/api/bootstrap", methods=["GET"])
def api_bootstrap():
    if not check_pin(request):
        return jsonify({"ok": False, "error": "未授權"}), 401
    try:
        sh = get_sheet()
        sh.preload(["ops_logs", "Inventory"])
        history = load_chat_history(sh, limit=40)
        cal_summary = get_upcoming_calendar_summary(days=7)
        return jsonify({"ok": True, "history": history, "cal_summary": cal_summary})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@ops_bp.route("/api/commit", methods=["POST"])
def api_commit():
    if not check_pin(request):
        return jsonify({"ok": False, "error": "未授權"}), 401
    data = request.get_json(silent=True) or {}
    rec_type = data.get("type", "sheet")
    try:
        sh = get_sheet()
        if rec_type == "calendar" and data.get("cal"):
            cal = data["cal"]
            _gas_post({
                "action": "cal_add",
                "title": cal.get("title", "公司排程"),
                "start": cal.get("start"),
                "end": cal.get("end"),
                "description": cal.get("desc", "")
            })
            cal_summary = get_upcoming_calendar_summary(days=7)
            msg = f"✅ 已成功寫入共用 Google Calendar：{cal.get('title')}"
            append_chat_log(sh, "assistant", msg)
            return jsonify({"ok": True, "reply": msg, "cal_summary": cal_summary})

        sheet_name = data.get("sheet", "")
        rows = data.get("rows", [])
        ws = get_ws_ci(sh, sheet_name)
        if not ws:
            headers = OPS_SCHEMAS.get(sheet_name, ["Col1", "Col2", "Col3", "Col4", "Col5", "Col6", "Col7"])
            ws = sh.add_worksheet(sheet_name, cols=len(headers))
            ws.append_row(headers)
        for r in rows:
            ws.append_row(r)
        msg = f"✅ 已成功寫入 {sheet_name}（共 {len(rows)} 筆）！"
        append_chat_log(sh, "assistant", msg)
        return jsonify({"ok": True, "reply": msg})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
# === [OPS_APP.PY PART 3B/4 END] ===


# === [OPS_APP.PY PART 3C/4 START] ===
# 【功能備註】Ops 主對話 /api/chat 路由（指令查詢、庫存盤點、日曆查詢、行政諮詢與結構化紀錄預覽）
@ops_bp.route("/api/chat", methods=["POST"])
def api_chat():
    if not check_pin(request):
        return jsonify({"ok": False, "error": "未授權"}), 401

    mode = request.form.get("mode", "record")
    text = (request.form.get("text") or "").strip()
    auto_save = request.form.get("auto_save", "0") == "1"
    img_file = request.files.get("image")
    img_bytes = img_file.read() if img_file else None
    mime_type = img_file.mimetype if img_file else "image/jpeg"

    if not text and not img_bytes:
        return jsonify({"ok": False, "error": "請輸入內容或上傳圖片"}), 400

    try:
        sh = get_sheet()
        append_chat_log(sh, "user", text if text else "[傳送圖片]")

        if text and not img_bytes:
            row_res = handle_ops_row_command(sh, text)
            if row_res is not None:
                append_chat_log(sh, "assistant", row_res)
                return jsonify({"ok": True, "reply": row_res})

            if text in ("庫存總覽", "庫存", "inventory"):
                rep = format_inventory_report(sh)
                append_chat_log(sh, "assistant", rep)
                return jsonify({"ok": True, "reply": rep})

            if text in ("日曆", "行程", "calendar"):
                rep = get_upcoming_calendar_summary(days=14)
                append_chat_log(sh, "assistant", rep)
                return jsonify({"ok": True, "reply": rep, "cal_summary": rep})

        if mode == "chat":
            now_str = get_hk_now().strftime("%Y-%m-%d %H:%M:%S")
            sys_inst = f"你是 Ops，專業精準的香港公司行政與物業營運助手（繁體中文回覆）。目前香港時間：{now_str}。"
            reply = generate_ai(text or "請分析這張現場/單據圖片", sys_inst=sys_inst, img_bytes=img_bytes, mime_type=mime_type)
            append_chat_log(sh, "assistant", reply)
            return jsonify({"ok": True, "reply": reply})

        parsed = parse_ops_preview(text, img_bytes=img_bytes, mime_type=mime_type)
        if auto_save:
            if parsed.get("type") == "calendar" and parsed.get("cal"):
                cal = parsed["cal"]
                _gas_post({"action": "cal_add", "title": cal.get("title", text[:40]), "start": cal.get("start"), "end": cal.get("end"), "description": cal.get("desc", "")})
                cal_summary = get_upcoming_calendar_summary(days=7)
                rep = f"✅ 已直接寫入共用日曆：\n{parsed['summary']}"
                append_chat_log(sh, "assistant", rep)
                return jsonify({"ok": True, "reply": rep, "cal_summary": cal_summary})
            sheet_name = parsed.get("sheet", "Maintenance")
            rows = parsed.get("rows", [])
            ws = get_ws_ci(sh, sheet_name)
            if not ws:
                ws = sh.add_worksheet(sheet_name, cols=7)
                ws.append_row(OPS_SCHEMAS.get(sheet_name, []))
            for r in rows:
                ws.append_row(r)
            rep = f"✅ 已直接寫入 {sheet_name}（{len(rows)} 筆）：\n{parsed['summary']}"
            append_chat_log(sh, "assistant", rep)
            return jsonify({"ok": True, "reply": rep})

        target_label = "共用 Google Calendar" if parsed.get("type") == "calendar" else parsed.get("sheet", "Maintenance")
        preview_text = f"🔍 預覽解析（目標：{target_label}）：\n{parsed['summary']}"
        append_chat_log(sh, "assistant", preview_text)
        return jsonify({
            "ok": True,
            "reply": preview_text,
            "preview": parsed
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
# === [OPS_APP.PY PART 3C/4 END] ===

# === [OPS_APP.PY PART 4A/4 START] ===
HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-HK">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<meta name="theme-color" content="#D97706">
<title>Ops 公司行政助手</title>
<link rel="manifest" href="/ops/manifest.json">
<style>
  :root {
    --bg: #141210; --card: #1f1b18; --border: #362f2a;
    --amber: #D97706; --amber-dim: rgba(217, 119, 6, 0.18);
    --text: #fafaf9; --muted: #a8a29e;
  }
  @media (min-width: 768px) {
    :root {
      --bg: #f5f3ef; --card: #ffffff; --border: #e2dcd5;
      --amber: #b45309; --amber-dim: rgba(180, 83, 9, 0.10);
      --text: #1c1917; --muted: #78716c;
    }
  }
  * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, sans-serif; background: var(--bg); color: var(--text); display: flex; flex-direction: column; height: 100dvh; }
  header { padding: 12px 14px; background: var(--card); border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .brand { font-weight: 700; font-size: 16px; color: var(--amber); letter-spacing: 0.5px; white-space: nowrap; }
  .tabs { display: flex; gap: 5px; overflow-x: auto; }
  .tab-btn { background: transparent; border: 1px solid var(--border); color: var(--muted); padding: 5px 10px; border-radius: 16px; font-size: 12px; cursor: pointer; white-space: nowrap; }
  .tab-btn.active { background: var(--amber-dim); border-color: var(--amber); color: var(--amber); font-weight: 600; }
  .cal-bar { background: var(--amber-dim); border-bottom: 1px solid var(--border); padding: 8px 14px; font-size: 12px; color: var(--amber); white-space: pre-line; line-height: 1.4; }
  main { flex: 1; overflow-y: auto; padding: 12px; display: flex; flex-direction: column; gap: 10px; }
  .panel { display: none; flex-direction: column; gap: 10px; height: 100%; }
  .panel.active { display: flex; }
  .msg { max-width: 86%; padding: 10px 13px; border-radius: 14px; font-size: 14px; line-height: 1.5; white-space: pre-wrap; word-break: break-word; font-family: ui-monospace, SFMono-Regular, Menlo, sans-serif; }
  .msg.user { align-self: flex-end; background: var(--amber); color: #ffffff; font-weight: 500; }
  .msg.bot { align-self: flex-start; background: var(--card); border: 1px solid var(--border); }
  .preview-actions { display: flex; gap: 8px; margin-top: 8px; }
  footer { padding: 10px 12px; background: var(--card); border-top: 1px solid var(--border); display: flex; flex-direction: column; gap: 8px; }
  .mode-row, .input-row { display: flex; gap: 8px; align-items: center; }
  .mode-pill { font-size: 12px; padding: 4px 10px; border-radius: 12px; border: 1px solid var(--border); color: var(--muted); background: transparent; cursor: pointer; }
  .mode-pill.active { border-color: var(--amber); color: var(--amber); background: var(--amber-dim); }
  input[type="text"], input[type="password"] { flex: 1; background: var(--bg); border: 1px solid var(--border); color: var(--text); padding: 10px 12px; border-radius: 12px; font-size: 15px; outline: none; }
  input[type="text"]:focus { border-color: var(--amber); }
  .btn-amber { background: var(--amber); color: #ffffff; border: none; padding: 9px 14px; border-radius: 12px; font-weight: 700; font-size: 13px; cursor: pointer; }
  .btn-icon { background: var(--bg); color: var(--text); border: 1px solid var(--border); padding: 9px 11px; border-radius: 12px; cursor: pointer; font-size: 14px; }
  #pinOverlay { position: fixed; inset: 0; background: var(--bg); z-index: 99; display: flex; flex-direction: column; justify-content: center; align-items: center; padding: 24px; gap: 14px; }
</style>
</head>
<body>
<div id="pinOverlay">
  <div style="font-size:22px;font-weight:700;color:var(--amber);">🗂️ Ops 公司行政助手</div>
  <div style="font-size:13px;color:var(--muted);">請輸入 Ops 專屬 PIN 碼解鎖</div>
  <input type="password" id="pinInput" placeholder="輸入 PIN 碼" style="max-width:240px;text-align:center;">
  <button class="btn-amber" onclick="verifyPin()" style="width:240px;">解鎖進入</button>
  <div id="pinErr" style="color:#ef4444;font-size:13px;"></div>
</div>
<header>
  <div class="brand">🗂️ OPS HUB</div>
  <div class="tabs">
    <button class="tab-btn active" onclick="switchTab('main', this)">行政登記</button>
    <button class="tab-btn" onclick="switchTab('todo', this)">To-Do</button>
    <button class="tab-btn" onclick="switchTab('tools', this)">Tools</button>
  </div>
</header>
<div id="calBar" class="cal-bar">載入近期公司日曆中...</div>
<main>
  <div id="panel-main" class="panel active">
    <div id="chatBox" style="display:flex;flex-direction:column;gap:10px;padding-bottom:12px;"></div>
  </div>
  <div id="panel-todo" class="panel"></div>
  <div id="panel-tools" class="panel"></div>
</main>
<footer id="mainFooter">
  <div class="mode-row">
    <button class="mode-pill active" id="modeRecord" onclick="setMode('record')">📋 行政/日曆(預覽確認)</button>
    <button class="mode-pill" id="modeAuto" onclick="setMode('auto')">⚡ 行政/日曆(直接入表)</button>
    <button class="mode-pill" id="modeChat" onclick="setMode('chat')">💬 行政諮詢</button>
    <span id="imgBadge" style="font-size:12px;color:var(--amber);display:none;">📎 已選圖</span>
  </div>
  <div class="input-row">
    <input type="file" id="imgInput" accept="image/*" style="display:none;" onchange="onPickImg()">
    <button class="btn-icon" onclick="document.getElementById('imgInput').click()">📷</button>
    <input type="text" id="msgInput" placeholder="輸入維修、採購、排程、庫存總覽 或 #列號查詢..." onkeydown="if(event.key==='Enter')sendMsg()">
    <button class="btn-amber" onclick="sendMsg()">傳送</button>
  </div>
</footer>
"""
# === [OPS_APP.PY PART 4A/4 END] ===


# === [OPS_APP.PY PART 4B/4 START] ===
HTML_TEMPLATE += """
<script>
let PIN = localStorage.getItem('ops_pin') || new URLSearchParams(location.search).get('pin') || '';
let MODE = 'record';

if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/ops/sw.js').catch(()=>{});
}

async function verifyPin(auto=false) {
  const val = auto ? PIN : document.getElementById('pinInput').value.trim();
  if (!val) return;
  const r = await fetch('/ops/api/verify', {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-Pin': val},
    body: JSON.stringify({pin: val})
  });
  if (r.ok) {
    PIN = val;
    localStorage.setItem('ops_pin', PIN);
    document.getElementById('pinOverlay').style.display = 'none';
    loadBootstrap();
    mountSubModule('todo', '/ops/todo/ui');
    mountSubModule('tools', '/ops/tag/ui');
  } else if (!auto) {
    document.getElementById('pinErr').textContent = 'Ops PIN 碼錯誤，請重試';
  }
}

if (PIN) verifyPin(true);

async function mountSubModule(panelId, url) {
  try {
    const r = await fetch(url, {headers: {'X-Pin': PIN}});
    if (!r.ok) return;
    const html = await r.text();
    const box = document.getElementById('panel-' + panelId);
    box.innerHTML = html;
    box.querySelectorAll('script').forEach(oldScript => {
      const s = document.createElement('script');
      s.textContent = oldScript.textContent;
      document.body.appendChild(s);
    });
  } catch (e) {}
}

function switchTab(name, btn) {
  document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  document.getElementById('panel-' + name).classList.add('active');
  btn.classList.add('active');
  document.getElementById('mainFooter').style.display = (name === 'main') ? 'flex' : 'none';
}

function setMode(m) {
  MODE = m;
  document.getElementById('modeRecord').classList.toggle('active', m === 'record');
  document.getElementById('modeAuto').classList.toggle('active', m === 'auto');
  document.getElementById('modeChat').classList.toggle('active', m === 'chat');
}

function onPickImg() {
  const f = document.getElementById('imgInput').files[0];
  document.getElementById('imgBadge').style.display = f ? 'inline' : 'none';
}

function appendMsg(text, who, previewObj=null) {
  const box = document.getElementById('chatBox');
  const div = document.createElement('div');
  div.className = 'msg ' + who;
  div.textContent = text;
  if (previewObj) {
    const act = document.createElement('div');
    act.className = 'preview-actions';
    const okBtn = document.createElement('button');
    okBtn.className = 'btn-amber';
    const targetName = previewObj.type === 'calendar' ? '共用日曆' : previewObj.sheet;
    okBtn.textContent = '✅ 確認寫入 ' + targetName;
    okBtn.onclick = async () => {
      okBtn.disabled = true;
      okBtn.textContent = '寫入中...';
      const r = await fetch('/ops/api/commit', {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-Pin': PIN},
        body: JSON.stringify(previewObj)
      });
      const d = await r.json();
      if (d.ok) {
        act.remove();
        appendMsg(d.reply, 'bot');
        if (d.cal_summary) document.getElementById('calBar').textContent = d.cal_summary;
      } else {
        okBtn.disabled = false;
        okBtn.textContent = '❌ 失敗，重試';
      }
    };
    const cancelBtn = document.createElement('button');
    cancelBtn.className = 'btn-icon';
    cancelBtn.textContent = '取消';
    cancelBtn.onclick = () => act.remove();
    act.appendChild(okBtn);
    act.appendChild(cancelBtn);
    div.appendChild(act);
  }
  box.appendChild(div);
  box.parentElement.scrollTop = box.parentElement.scrollHeight;
  return div;
}

async function loadBootstrap() {
  const r = await fetch('/ops/api/bootstrap', {headers: {'X-Pin': PIN}});
  const d = await r.json();
  if (d.ok) {
    if (d.cal_summary) document.getElementById('calBar').textContent = d.cal_summary;
    const box = document.getElementById('chatBox');
    box.innerHTML = '';
    if (d.history && d.history.length > 0) {
      d.history.forEach(h => {
        appendMsg(h.text, h.role === 'user' ? 'user' : 'bot');
      });
    } else {
      appendMsg('你好！支援文字或拍照自動解析：維修通報、採購報價、公司庫存盤點、共用日曆排程，或輸入「庫存總覽」、「日曆」、「查詢 Maintenance 5」。', 'bot');
    }
  }
}

async function sendMsg() {
  const inp = document.getElementById('msgInput');
  const fileInp = document.getElementById('imgInput');
  const text = inp.value.trim();
  const file = fileInp.files[0];
  if (!text && !file) return;

  appendMsg(text || '[傳送圖片]', 'user');
  inp.value = '';
  fileInp.value = '';
  document.getElementById('imgBadge').style.display = 'none';

  const loading = appendMsg('處理中...', 'bot');
  const fd = new FormData();
  fd.append('mode', MODE === 'chat' ? 'chat' : 'record');
  fd.append('auto_save', MODE === 'auto' ? '1' : '0');
  fd.append('text', text);
  if (file) fd.append('image', file);

  try {
    const r = await fetch('/ops/api/chat', {
      method: 'POST',
      headers: {'X-Pin': PIN},
      body: fd
    });
    const d = await r.json();
    loading.remove();
    if (d.ok) {
      appendMsg(d.reply, 'bot', d.preview || null);
      if (d.cal_summary) document.getElementById('calBar').textContent = d.cal_summary;
    } else {
      appendMsg('錯誤：' + (d.error || '未知錯誤'), 'bot');
    }
  } catch (e) {
    loading.textContent = '連線失敗：' + e.message;
  }
}
</script>
</body>
</html>
"""
# === [OPS_APP.PY PART 4B/4 END] ===

