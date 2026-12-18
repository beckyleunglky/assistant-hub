# === [GENIE_APP.PY PART 1/5 START] ===
# 【功能備註】基礎設定、20秒TTL快取、寫入失效與 GENIE_GAS_URL 並行試算表轉接引擎
import os
import io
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

genie_bp = Blueprint("genie_bp", __name__)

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
    url = os.environ.get("GENIE_GAS_URL", "").strip()
    if not url:
        raise RuntimeError("Missing GENIE_GAS_URL")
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
        def _fetch_one(n):
            return n, _gas_get(n)
        with ThreadPoolExecutor(max_workers=6) as ex:
            for n, vals in ex.map(_fetch_one, missing):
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

def get_daily_targets(sh):
    p_tgt = safe_float(os.environ.get("TARGET_PROTEIN", 100), 100.0)
    fe_tgt = safe_float(os.environ.get("TARGET_IRON", 18), 18.0)
    w_tgt = safe_float(os.environ.get("TARGET_WATER", 2000), 2000.0)
    kcal_tgt = safe_float(os.environ.get("TARGET_KCAL", 1600), 1600.0)
    ws = get_ws_ci(sh, "targets")
    if ws:
        for r in ws.get_all_values():
            if len(r) < 2:
                continue
            k, v = str(r[0]).lower(), safe_float(r[1], 0)
            if v <= 0:
                continue
            if "protein" in k or "蛋白" in k:
                p_tgt = v
            elif "iron" in k or "鐵" in k:
                fe_tgt = v
            elif "water" in k or "水" in k:
                w_tgt = v
            elif "kcal" in k or "cal" in k or "熱量" in k or "卡" in k:
                kcal_tgt = v
    return p_tgt, fe_tgt, w_tgt, kcal_tgt
# === [GENIE_APP.PY PART 1/5 END] ===


# === [GENIE_APP.PY PART 2/5 START] ===
# 【功能備註】原版 Gemini (google-genai) + OpenRouter + Groq 三重備援呼叫與 chat_logs 歷史讀寫
def get_hk_now():
    return datetime.now(pytz.timezone("Asia/Hong_Kong"))

def check_pin(req):
    expected = os.environ.get("GENIE_PIN", "").strip()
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

    cfg_args = {"temperature": 0.3}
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

    payload = {"model": model, "messages": messages, "temperature": 0.3}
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
    ws = get_ws_ci(sh, "chat_logs")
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
            "text": str(r[2]).strip(),
            "meta": str(r[3]).strip() if len(r) > 3 else ""
        })
    return out

def append_chat_log(sh, role, text, meta=""):
    with _CHAT_LOG_LOCK:
        ws = get_ws_ci(sh, "chat_logs")
        if not ws:
            ws = sh.add_worksheet("chat_logs", cols=4)
            ws.append_row(["Timestamp", "Role", "Text", "Meta"])
        ws.append_row([get_hk_now().strftime("%Y-%m-%d %H:%M:%S"), role, str(text), str(meta)])
# === [GENIE_APP.PY PART 2/5 END] ===


# === [GENIE_APP.PY PART 3/5 START] ===
# 【功能備註】五大生活分頁結構化解析、預覽確認入表、#列號區間查詢與修改邏輯
SHEET_SCHEMAS = {
    "Expense": ["Date", "Item", "Category", "Amount", "Payment", "Note"],
    "Food": ["Date", "Meal", "Food", "Calories", "Protein", "Iron", "Water", "Note"],
    "Body": ["Date", "Weight", "BodyFat", "Muscle", "Waist", "Note"],
    "Skincare": ["Date", "TimeOfDay", "Product", "Step", "Note"],
    "Inventory": ["Timestamp", "Item", "Qty", "Unit", "Location", "Status"],
}

def _calc_today_summary(sh, today_str):
    p_tgt, fe_tgt, w_tgt, kcal_tgt = get_daily_targets(sh)
    kcal = pro = iron = water = 0.0
    ws_food = get_ws_ci(sh, "Food")
    if ws_food:
        for r in ws_food.get_all_values()[1:]:
            if len(r) >= 4 and str(r[0]).startswith(today_str):
                kcal += safe_float(r[3], 0)
                pro += safe_float(r[4], 0) if len(r) > 4 else 0
                iron += safe_float(r[5], 0) if len(r) > 5 else 0
                water += safe_float(r[6], 0) if len(r) > 6 else 0

    exp_today = 0.0
    ws_exp = get_ws_ci(sh, "Expense")
    if ws_exp:
        for r in ws_exp.get_all_values()[1:]:
            if len(r) >= 4 and str(r[0]).startswith(today_str):
                exp_today += safe_float(r[3], 0)

    return (
        f"📊 今日累計 ({today_str})\n"
        f"• 熱量：{kcal:.0f} / {kcal_tgt:.0f} kcal\n"
        f"• 蛋白：{pro:.1f} / {p_tgt:.0f} g ｜ 鐵：{iron:.1f} / {fe_tgt:.0f} mg\n"
        f"• 飲水：{water:.0f} / {w_tgt:.0f} ml ｜ 支出：HK${exp_today:.1f}"
    )

def handle_row_command(sh, text):
    """處理 #列號 查詢、刪除或修改指令（例：查詢 Expense 最近5筆 / 刪除 Food #12 / 修改 Expense #8 金額 120）"""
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

def parse_record_preview(text, img_bytes=None, mime_type="image/jpeg"):
    now = get_hk_now()
    today_str = now.strftime("%Y-%m-%d")
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")
    sys_inst = f"""你是 Genie 個人生活數據解析器（香港繁體中文）。目前香港日期：{today_str}，時間：{now_str}。
請分析用戶輸入（文字或收據/食物/體脂磅/護膚品/庫存照片），回傳純 JSON（不要 markdown）：
{{
  "sheet": "Expense" | "Food" | "Body" | "Skincare" | "Inventory",
  "rows": [
    ["依該分頁欄位順序填入的陣列，可一次多筆"]
  ],
  "summary": "給用戶確認的清晰預覽摘要"
}}
分頁欄位規則：
- Expense: ["Date(YYYY-MM-DD)", "Item", "Category(餐飲/交通/購物/醫療/家居/娛樂/其他)", "Amount(純數字HKD)", "Payment(八達通/信用卡/PayMe/現金/Alipay)", "Note"]
- Food: ["Date(YYYY-MM-DD)", "Meal(早餐/午餐/晚餐/下午茶/宵夜/飲品)", "Food", "Calories(數字)", "Protein(數字g)", "Iron(數字mg)", "Water(數字ml)", "Note"]
- Body: ["Date(YYYY-MM-DD)", "Weight(kg數字)", "BodyFat(%數字)", "Muscle(kg數字)", "Waist(cm數字)", "Note"]
- Skincare: ["Date(YYYY-MM-DD)", "TimeOfDay(早/晚)", "Product", "Step(潔面/爽膚/精華/面霜/防曬/面膜)", "Note"]
- Inventory: ["Timestamp({now_str})", "Item", "Qty(數字)", "Unit", "Location", "Status(充足/偏低/缺貨)"]
"""
    raw = generate_ai(text or "請解析圖片中的生活紀錄項目", sys_inst=sys_inst, img_bytes=img_bytes, mime_type=mime_type, json_mode=True)
    parsed = _parse_json_loose(raw)
    if not parsed or "sheet" not in parsed or "rows" not in parsed:
        raise ValueError("無法解析為結構化紀錄，請補充細節或改用純聊天模式")
    return parsed

def commit_records(sh, sheet_name, rows):
    ws = get_ws_ci(sh, sheet_name)
    if not ws:
        headers = SHEET_SCHEMAS.get(sheet_name, ["Col1", "Col2", "Col3", "Col4", "Col5", "Col6"])
        ws = sh.add_worksheet(sheet_name, cols=len(headers))
        ws.append_row(headers)
    for r in rows:
        ws.append_row(r)
    return len(rows)
# === [GENIE_APP.PY PART 3/5 END] ===


# === [GENIE_APP.PY PART 4/5 START] ===
# 【功能備註】Genie 完整 API 路由（Manifest/SW、Bootstrap歷史與今日統計、預覽確認入表、對話）
@genie_bp.route("/manifest.json")
def manifest():
    return jsonify({
        "name": "Genie 個人生活助理",
        "short_name": "Genie",
        "start_url": "/genie/app",
        "scope": "/genie/",
        "display": "standalone",
        "background_color": "#121212",
        "theme_color": "#D4AF37",
        "icons": [{
            "src": "data:image/svg+xml,%3Csvg xmlns='http://w3.org' viewBox='0 0 100 100'%3E%3Crect width='100' height='100' rx='22' fill='%2318181b'/%3E%3Cpath d='M50 18 L58 42 L82 50 L58 58 L50 82 L42 58 L18 50 L42 42 Z' fill='%23D4AF37'/%3E%3C/svg%3E",
            "sizes": "192x192",
            "type": "image/svg+xml"
        }]
    })

@genie_bp.route("/sw.js")
def sw():
    js = "self.addEventListener('install',e=>self.skipWaiting());self.addEventListener('activate',e=>e.waitUntil(clients.claim()));self.addEventListener('fetch',e=>e.respondWith(fetch(e.request).catch(()=>caches.match(e.request))));"
    return Response(js, mimetype="application/javascript")

@genie_bp.route("/app")
def app_page():
    return Response(HTML_TEMPLATE, mimetype="text/html")

@genie_bp.route("/api/verify", methods=["POST"])
def api_verify():
    if not check_pin(request):
        return jsonify({"ok": False, "error": "PIN 碼錯誤"}), 401
    return jsonify({"ok": True})

@genie_bp.route("/api/bootstrap", methods=["GET"])
def api_bootstrap():
    if not check_pin(request):
        return jsonify({"ok": False, "error": "未授權"}), 401
    try:
        sh = get_sheet()
        sh.preload(["chat_logs", "Food", "Expense", "targets"])
        today_str = get_hk_now().strftime("%Y-%m-%d")
        summary = _calc_today_summary(sh, today_str)
        history = load_chat_history(sh, limit=40)
        return jsonify({
            "ok": True,
            "summary": summary,
            "history": history
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@genie_bp.route("/api/commit", methods=["POST"])
def api_commit():
    if not check_pin(request):
        return jsonify({"ok": False, "error": "未授權"}), 401
    data = request.get_json(silent=True) or {}
    sheet_name = data.get("sheet", "")
    rows = data.get("rows", [])
    if not sheet_name or not rows:
        return jsonify({"ok": False, "error": "缺少寫入資料"}), 400
    try:
        sh = get_sheet()
        cnt = commit_records(sh, sheet_name, rows)
        today_str = get_hk_now().strftime("%Y-%m-%d")
        summary = _calc_today_summary(sh, today_str)
        msg = f"✅ 已成功寫入 {sheet_name}（共 {cnt} 筆）！\n\n{summary}"
        append_chat_log(sh, "assistant", msg)
        return jsonify({"ok": True, "reply": msg, "summary": summary})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@genie_bp.route("/api/chat", methods=["POST"])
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
        user_display = text if text else "[傳送圖片]"
        append_chat_log(sh, "user", user_display)

        # 1. 優先檢查 #列號 查詢/修改/刪除指令
        if text and not img_bytes:
            row_res = handle_row_command(sh, text)
            if row_res is not None:
                append_chat_log(sh, "assistant", row_res)
                return jsonify({"ok": True, "reply": row_res})

            if text in ("今日統計", "統計", "summary"):
                today_str = get_hk_now().strftime("%Y-%m-%d")
                rep = _calc_today_summary(sh, today_str)
                append_chat_log(sh, "assistant", rep)
                return jsonify({"ok": True, "reply": rep, "summary": rep})

        # 2. 純聊天問答模式
        if mode == "chat":
            now_str = get_hk_now().strftime("%Y-%m-%d %H:%M:%S")
            sys_inst = f"你是 Genie，貼心高效的香港個人生活助理（繁體中文回覆）。目前香港時間：{now_str}。"
            reply = generate_ai(text or "請分析這張圖片", sys_inst=sys_inst, img_bytes=img_bytes, mime_type=mime_type)
            append_chat_log(sh, "assistant", reply)
            return jsonify({"ok": True, "reply": reply})

        # 3. 紀錄解析模式（支援預覽確認 或 直接入表）
        parsed = parse_record_preview(text, img_bytes=img_bytes, mime_type=mime_type)
        if auto_save:
            cnt = commit_records(sh, parsed["sheet"], parsed["rows"])
            today_str = get_hk_now().strftime("%Y-%m-%d")
            summary = _calc_today_summary(sh, today_str)
            rep = f"✅ 已直接寫入 {parsed['sheet']}（{cnt} 筆）：\n{parsed['summary']}\n\n{summary}"
            append_chat_log(sh, "assistant", rep)
            return jsonify({"ok": True, "reply": rep, "summary": summary})

        preview_text = f"🔍 預覽解析（目標分頁：{parsed['sheet']}）：\n{parsed['summary']}"
        append_chat_log(sh, "assistant", preview_text)
        return jsonify({
            "ok": True,
            "reply": preview_text,
            "preview": {
                "sheet": parsed["sheet"],
                "rows": parsed["rows"],
                "summary": parsed["summary"]
            }
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
# === [GENIE_APP.PY PART 4/5 END] ===


# === [GENIE_APP.PY PART 5A/5 START] ===
HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-HK">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<meta name="theme-color" content="#D4AF37">
<title>Genie 個人生活助理</title>
<link rel="manifest" href="/genie/manifest.json">
<style>
  :root {
    --bg: #121212; --card: #1c1c1f; --border: #2e2e34;
    --gold: #D4AF37; --gold-dim: rgba(212, 175, 55, 0.16);
    --text: #f4f4f5; --muted: #a1a1aa;
  }
  * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, sans-serif; background: var(--bg); color: var(--text); display: flex; flex-direction: column; height: 100dvh; }
  header { padding: 12px 14px; background: var(--card); border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .brand { font-weight: 700; font-size: 16px; color: var(--gold); letter-spacing: 0.5px; white-space: nowrap; }
  .tabs { display: flex; gap: 5px; overflow-x: auto; }
  .tab-btn { background: transparent; border: 1px solid var(--border); color: var(--muted); padding: 5px 10px; border-radius: 16px; font-size: 12px; cursor: pointer; white-space: nowrap; }
  .tab-btn.active { background: var(--gold-dim); border-color: var(--gold); color: var(--gold); font-weight: 600; }
  .summary-bar { background: #18181b; border-bottom: 1px solid var(--border); padding: 8px 14px; font-size: 12px; color: var(--gold); white-space: pre-line; line-height: 1.4; }
  main { flex: 1; overflow-y: auto; padding: 12px; display: flex; flex-direction: column; gap: 10px; }
  .panel { display: none; flex-direction: column; gap: 10px; height: 100%; }
  .panel.active { display: flex; }
  .msg { max-width: 86%; padding: 10px 13px; border-radius: 14px; font-size: 14px; line-height: 1.5; white-space: pre-wrap; word-break: break-word; }
  .msg.user { align-self: flex-end; background: var(--gold); color: #121212; font-weight: 500; }
  .msg.bot { align-self: flex-start; background: var(--card); border: 1px solid var(--border); }
  .preview-actions { display: flex; gap: 8px; margin-top: 8px; }
  .tag-bar { display: flex; flex-wrap: wrap; gap: 6px; }
  .tag-chip { background: var(--card); border: 1px solid var(--border); color: var(--text); padding: 5px 10px; border-radius: 14px; font-size: 12px; cursor: pointer; }
  footer { padding: 10px 12px; background: var(--card); border-top: 1px solid var(--border); display: flex; flex-direction: column; gap: 8px; }
  .mode-row, .input-row { display: flex; gap: 8px; align-items: center; }
  .mode-pill { font-size: 12px; padding: 4px 10px; border-radius: 12px; border: 1px solid var(--border); color: var(--muted); background: transparent; cursor: pointer; }
  .mode-pill.active { border-color: var(--gold); color: var(--gold); background: var(--gold-dim); }
  input[type="text"], input[type="password"] { flex: 1; background: #121212; border: 1px solid var(--border); color: var(--text); padding: 10px 12px; border-radius: 12px; font-size: 15px; outline: none; }
  input[type="text"]:focus { border-color: var(--gold); }
  .btn-gold { background: var(--gold); color: #121212; border: none; padding: 9px 14px; border-radius: 12px; font-weight: 700; font-size: 13px; cursor: pointer; }
  .btn-icon { background: #252529; color: var(--text); border: 1px solid var(--border); padding: 9px 11px; border-radius: 12px; cursor: pointer; font-size: 14px; }
  #pinOverlay { position: fixed; inset: 0; background: var(--bg); z-index: 99; display: flex; flex-direction: column; justify-content: center; align-items: center; padding: 24px; gap: 14px; }
</style>
</head>
<body>
<div id="pinOverlay">
  <div style="font-size:22px;font-weight:700;color:var(--gold);">✦ Genie 個人生活助理</div>
  <div style="font-size:13px;color:var(--muted);">請輸入 Genie 專屬 PIN 碼解鎖</div>
  <input type="password" id="pinInput" placeholder="輸入 PIN 碼" style="max-width:240px;text-align:center;">
  <button class="btn-gold" onclick="verifyPin()" style="width:240px;">解鎖進入</button>
  <div id="pinErr" style="color:#f87171;font-size:13px;"></div>
</div>
<header>
  <div class="brand">✦ GENIE</div>
  <div class="tabs">
    <button class="tab-btn active" onclick="switchTab('main', this)">對話</button>
    <button class="tab-btn" onclick="switchTab('proj', this)">📂 Proj</button>
    <button class="tab-btn" onclick="switchTab('todo', this)">To-Do</button>
    <button class="tab-btn" onclick="switchTab('tools', this)">Tools</button>
  </div>
</header>
<div id="summaryBar" class="summary-bar">載入今日統計中...</div>
<main>
  <div id="panel-main" class="panel active">
    <div id="quickTags" class="tag-bar"></div>
    <div id="chatBox" style="display:flex;flex-direction:column;gap:10px;padding-bottom:12px;"></div>
  </div>
  <div id="panel-proj" class="panel"></div>
  <div id="panel-todo" class="panel"></div>
  <div id="panel-tools" class="panel"></div>
</main>
<footer id="mainFooter">
  <div class="mode-row">
    <button class="mode-pill active" id="modeRecord" onclick="setMode('record')">📝 紀錄(預覽確認)</button>
    <button class="mode-pill" id="modeAuto" onclick="setMode('auto')">⚡ 紀錄(直接入表)</button>
    <button class="mode-pill" id="modeChat" onclick="setMode('chat')">💬 純聊天</button>
    <span id="imgBadge" style="font-size:12px;color:var(--gold);display:none;">📎 已選圖</span>
  </div>
  <div class="input-row">
    <input type="file" id="imgInput" accept="image/*" style="display:none;" onchange="onPickImg()">
    <button class="btn-icon" onclick="document.getElementById('imgInput').click()">📷</button>
    <input type="text" id="msgInput" placeholder="輸入紀錄、#列號查詢 或 問題..." onkeydown="if(event.key==='Enter')sendMsg()">
    <button class="btn-gold" onclick="sendMsg()">傳送</button>
  </div>
</footer>
"""
# === [GENIE_APP.PY PART 5A/5 END] ===

# === [GENIE_APP.PY PART 5B/5 START] ===
HTML_TEMPLATE += """
<script>
let PIN = localStorage.getItem('genie_pin') || new URLSearchParams(location.search).get('pin') || '';
let MODE = 'record';

if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/genie/sw.js').catch(()=>{});
}

async function verifyPin(auto=false) {
  const val = auto ? PIN : document.getElementById('pinInput').value.trim();
  if (!val) return;
  const r = await fetch('/genie/api/verify', {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-Pin': val},
    body: JSON.stringify({pin: val})
  });
  if (r.ok) {
    PIN = val;
    localStorage.setItem('genie_pin', PIN);
    document.getElementById('pinOverlay').style.display = 'none';
    loadBootstrap();
    mountSubModule('proj', '/genie/proj/ui');
    mountSubModule('todo', '/genie/todo/ui');
    mountSubModule('tools', '/genie/tag/ui');
  } else if (!auto) {
    document.getElementById('pinErr').textContent = 'PIN 碼錯誤，請重試';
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
    okBtn.className = 'btn-gold';
    okBtn.textContent = '✅ 確認寫入 ' + previewObj.sheet;
    okBtn.onclick = async () => {
      okBtn.disabled = true;
      okBtn.textContent = '寫入中...';
      const r = await fetch('/genie/api/commit', {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-Pin': PIN},
        body: JSON.stringify(previewObj)
      });
      const d = await r.json();
      if (d.ok) {
        act.remove();
        appendMsg(d.reply, 'bot');
        if (d.summary) document.getElementById('summaryBar').textContent = d.summary;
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
  const r = await fetch('/genie/api/bootstrap', {headers: {'X-Pin': PIN}});
  const d = await r.json();
  if (d.ok) {
    if (d.summary) document.getElementById('summaryBar').textContent = d.summary;
    const box = document.getElementById('chatBox');
    box.innerHTML = '';
    if (d.history && d.history.length > 0) {
      d.history.forEach(h => {
        appendMsg(h.text, h.role === 'user' ? 'user' : 'bot');
      });
    } else {
      appendMsg('你好！支援文字或拍照自動解析：記帳、飲食營養、體脂、護膚、庫存，或輸入「查詢 Food 5」查看紀錄。', 'bot');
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
    const r = await fetch('/genie/api/chat', {
      method: 'POST',
      headers: {'X-Pin': PIN},
      body: fd
    });
    const d = await r.json();
    loading.remove();
    if (d.ok) {
      appendMsg(d.reply, 'bot', d.preview || null);
      if (d.summary) document.getElementById('summaryBar').textContent = d.summary;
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
# === [GENIE_APP.PY PART 5B/5 END] ===

