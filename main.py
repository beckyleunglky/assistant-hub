# === [PART 1/9] START ===
# 【功能備註】基礎設定、20秒TTL快取、寫入失效與 GAS_WEBAPP_URL 並行試算表轉接引擎
import os
import re
import json
import time
import base64
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import pytz
import requests
from google import genai
from google.genai import types
from flask import Flask, request, jsonify
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

app = Flask(__name__)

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
    url = os.environ.get("GAS_WEBAPP_URL", "").strip()
    if not url:
        raise RuntimeError("Missing GAS_WEBAPP_URL")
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
            k, v = str(r).lower(), safe_float(r, 0)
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
# === [PART 1/9] END ===






# === [PART 2A/9] START ===
# 【功能備註】實時查詢可用模型清單（A段：動態過濾image/preview/exp生圖及實驗模型、優先正式版Flash對話模型）
_CACHED_MODELS = []

def _get_client():
    k = os.environ.get("_".join(["GEMINI", "API", "KEY"]), "").strip()
    if not k:
        raise RuntimeError("Missing API Key")
    return genai.Client(api_key=k, http_options={"timeout": 20000})

def get_model_candidates():
    global _CACHED_MODELS
    if _CACHED_MODELS:
        return _CACHED_MODELS
    client = _get_client()
    lite_flash, std_flash, backup = [], [], []
    bad_kw = ("embedding", "imagen", "image", "veo", "tts", "audio", "live", "customtools", "robotics", "computer", "thinking", "deep-research", "preview", "exp", "lite-001")
    for m in client.models.list():
        actions = getattr(m, "supported_actions", None) or []
        if "generateContent" not in actions:
            continue
        name = (getattr(m, "name", "") or "").replace("models/", "")
        low = name.lower()
        if "gemini" not in low or any(x in low for x in bad_kw):
            continue
        if "flash-lite" in low:
            lite_flash.append(name)
        elif "flash" in low:
            std_flash.append(name)
        else:
            backup.append(name)
    lite_flash.sort(reverse=True)
    std_flash.sort(reverse=True)
    backup.sort(reverse=True)
    _CACHED_MODELS = (lite_flash + std_flash + backup)[:4]
    return _CACHED_MODELS
# === [PART 2A/9] END ===







# === [PART 2B/9] START ===
# 【功能備註】智慧模型呼叫引擎（B段：Gemini省額度單輪呼叫 ＋ Groq免費API動態模型無縫接力備援）
def _call_groq_fallback(parts, json_mode=False):
    g_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not g_key:
        return None
    base_url = "https://" + "https://groq.com"
    headers = {"Authorization": f"Bearer {g_key}", "Content-Type": "application/json"}
    text_chunks, img_b64_list = [], []
    for p in parts:
        if isinstance(p, str):
            text_chunks.append(p)
        elif hasattr(p, "inline_data") and getattr(p.inline_data, "data", None):
            img_b64_list.append(base64.b64encode(p.inline_data.data).decode("ascii"))
    prompt_txt = "\n".join(text_chunks).strip()
    if not prompt_txt:
        return None

    cands = []
    try:
        mr = requests.get(f"{base_url}/models", headers=headers, timeout=8)
        if mr.status_code == 200:
            ids = [m.get("id", "") for m in (mr.json().get("data") or []) if m.get("id")]
            if img_b64_list:
                cands = [x for x in ids if any(k in x.lower() for k in ("vision", "scout", "maverick")) and "guard" not in x.lower()]
            else:
                cands = [x for x in ids if not any(k in x.lower() for k in ("whisper", "tts", "guard", "prompt-guard", "orpheus", "compound"))]
                cands.sort(key=lambda x: (0 if "70b" in x.lower() else (1 if "8b" in x.lower() else 2), x))
    except Exception:
        pass
    if not cands:
        cands = ["meta-llama/llama-4-scout-17b-16e-instruct"] if img_b64_list else ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]

    if img_b64_list:
        content_arr = [{"type": "text", "text": prompt_txt}]
        for b64_s in img_b64_list[:3]:
            content_arr.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_s}"}})
        msgs = [{"role": "user", "content": content_arr}]
    else:
        msgs = [{"role": "user", "content": prompt_txt}]

    for m_id in cands[:3]:
        try:
            body = {"model": m_id, "messages": msgs, "temperature": 0.2}
            if json_mode:
                body["response_format"] = {"type": "json_object"}
            res = requests.post(f"{base_url}/chat/completions", headers=headers, json=body, timeout=25)
            if res.status_code == 200:
                ans = (res.json().get("choices") or [{}])[0].get("message", {}).get("content", "").strip()
                if ans:
                    return ans
        except Exception:
            continue
    return None

def call_gemini_smart(parts, use_search=False, json_mode=False):
    client = _get_client()
    last_err = None
    for m_name in get_model_candidates():
        try:
            kw = {}
            if json_mode:
                kw["response_mime_type"] = "application/json"
            if use_search and not json_mode:
                kw["tools"] = [{"_".join(["google", "search"]): {}}]
            cfg = types.GenerateContentConfig(**kw) if kw else None
            resp = client.models.generate_content(model=m_name, contents=parts, config=cfg)
            if resp and resp.text:
                return resp.text
        except Exception as e:
            last_err = e
            err_s = str(e)
            if use_search and not json_mode and "503" not in err_s and "429" not in err_s:
                try:
                    resp2 = client.models.generate_content(model=m_name, contents=parts)
                    if resp2 and resp2.text:
                        return resp2.text
                except Exception as e2:
                    last_err = e2
            continue

    groq_ans = _call_groq_fallback(parts, json_mode=json_mode)
    if groq_ans:
        return groq_ans
    raise RuntimeError(f"呼叫失敗：{last_err}")
# === [PART 2B/9] END ===








# === [PART 3/9] START ===
# 【功能備註】雲端專案與對話資料庫（安全欄位取值、不靜默吞錯、Record與OCR過渡模式均不寫入chat_logs）
def col_val(row, idx):
    return str(row[idx]).strip() if len(row) > idx else ""

def get_chat_ws(sh):
    ws = get_ws_ci(sh, "chat_logs")
    if not ws:
        ws = sh.add_worksheet(title="chat_logs", rows=2000, cols=6)
        ws.append_row(["ProjectID", "Project名", "人設指令", "角色", "內容", "時間"], value_input_option="USER_ENTERED")
    return ws

def _write_chat_turn_sync(pid, pname, persona, role, text, ts_str):
    with _CHAT_LOG_LOCK:
        sh = get_sheet()
        ws = get_chat_ws(sh)
        ws.append_row([pid, pname, persona, role, text, ts_str], value_input_option="USER_ENTERED")

def save_chat_turn(pid, pname, persona, role, text, ts_str):
    if not pid or pid in ("record", "ocr") or pname == "Image to Txt":
        return True
    invalidate_sheet_cache("chat_logs")
    threading.Thread(
        target=_write_chat_turn_sync,
        args=(pid, pname, persona, role, text, ts_str),
        daemon=True,
    ).start()
    return True

def load_cloud_projects(sh=None):
    projs = {
        "record": {"id": "record", "name": "📝 Record", "mode": "record", "persona": "", "msgs": []},
        "advisor": {"id": "advisor", "name": "💬 Consultant", "mode": "consultant", "persona": "", "msgs": []},
        "ocr": {"id": "ocr", "name": "🖼️ Image to Txt", "mode": "ocr", "persona": "", "msgs": []}
    }
    sh = sh or get_sheet()
    ws = get_chat_ws(sh)
    rows = ws.get_all_values()
    for r in rows[1:]:
        pid = col_val(r, 0)
        pname = col_val(r, 1) or pid
        persona = col_val(r, 2)
        role = col_val(r, 3)
        msg_txt = col_val(r, 4)
        if not pid or pid in ("record", "ocr") or pname == "Image to Txt":
            continue
        if pid not in projs:
            projs[pid] = {"id": pid, "name": pname, "mode": "consultant", "persona": persona, "msgs": []}
        else:
            if pname and pid != "advisor":
                projs[pid]["name"] = pname
            if persona:
                projs[pid]["persona"] = persona
        if msg_txt and msg_txt not in ("created", "已建立專案") and role in ("u", "b"):
            projs[pid]["msgs"].append({"role": role, "text": msg_txt})
    for pid in projs:
        projs[pid]["msgs"] = projs[pid]["msgs"][-30:]
    return projs

def rename_cloud_project(pid, new_name):
    if not pid or not new_name or pid in ("record", "advisor", "ocr"):
        return
    sh = get_sheet()
    ws = get_chat_ws(sh)
    rows = ws.get_all_values()
    for idx, r in enumerate(rows[1:], start=2):
        if col_val(r, 0) == pid:
            ws.update_cell(idx, 2, new_name)

def delete_cloud_project(pid):
    if not pid or pid in ("record", "advisor", "ocr"):
        return
    sh = get_sheet()
    ws = get_chat_ws(sh)
    rows = ws.get_all_values()
    to_del = [idx for idx, r in enumerate(rows[1:], start=2) if col_val(r, 0) == pid]
    for idx in reversed(to_del):
        ws.delete_rows(idx)

def build_sheets_context(sh):
    sh.preload(["intake", "accounting"])
    lines = []
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong"))
    today_str = hk_now.strftime("%Y-%m-%d")
    month_str = hk_now.strftime("%Y-%m")
    ws_in = get_ws_ci(sh, "intake")
    if ws_in:
        today_items = [f"{col_val(r, 2)}({col_val(r, 6)}kcal)" for r in ws_in.get_all_values()[1:] if today_str in col_val(r, 0)]
        if today_items:
            lines.append("今日飲食：" + "、".join(today_items))
    ws_ac = get_ws_ci(sh, "accounting")
    if ws_ac:
        m_total = sum(safe_float(col_val(r, 3)) for r in ws_ac.get_all_values()[1:] if month_str in col_val(r, 0))
        lines.append(f"本月累計消費：${m_total:g}")
    return "\n".join(lines)
# === [PART 3/9] END ===





# === [PART 4A/9] START ===
# 【功能備註】Daily Analysis 日期UTC+8標準化與體重/驗血動態目標計算
from datetime import timedelta

def _norm_d_str(val):
    s = str(val).strip()
    m_iso = re.match(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})", s)
    if m_iso:
        dt = datetime.strptime(f"{m_iso.group(1)} {m_iso.group(2)}", "%Y-%m-%d %H:%M:%S") + timedelta(hours=8)
        return dt.strftime("%Y-%m-%d")
    m1 = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m1:
        return f"{m1.group(1)}-{int(m1.group(2)):02d}-{int(m1.group(3)):02d}"
    return s

def _calc_smart_targets(sh):
    t_p, t_fe, t_w, t_kcal = get_daily_targets(sh)
    ws_med = get_ws_ci(sh, "medical record")
    if not ws_med:
        return t_p, t_fe, t_w, t_kcal
    weight, low_hb = None, False
    for r in reversed(ws_med.get_all_values()[1:]):
        if len(r) < 4:
            continue
        item_low = col_val(r, 2).lower()
        val_num = safe_float(col_val(r, 3))
        if weight is None and item_low in ("體重", "weight", "體重(kg)", "body weight") and 30.0 <= val_num <= 250.0:
            weight = val_num
        if any(k in item_low for k in ("haemoglobin", "hemoglobin", "血紅素", "血色素", "hb")) and 0 < val_num < 11.7:
            low_hb = True
    if weight:
        t_p, t_kcal = round(weight * 1.6, 1), round(weight * 28.0, 0)
    if low_hb:
        t_fe = 20.0
    return t_p, t_fe, t_w, t_kcal
# === [PART 4A/9] END ===






# === [PART 4B/9] START ===
# 【功能備註】今日四行攝取進度統計與新版SDK圖片Part封裝器
def _b64_to_part(img_b64):
    raw_b64 = img_b64.split(",", 1)[1] if "," in img_b64 else img_b64
    return types.Part.from_bytes(data=base64.b64decode(raw_b64), mime_type="image/jpeg")

def handle_daily_analysis(sh):
    sh.preload(["intake", "targets", "medical record"])
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong"))
    today_str = hk_now.strftime("%Y-%m-%d")
    ws = get_ws_ci(sh, "intake")
    p_tot = fe_tot = w_tot = kcal_tot = 0.0
    if ws:
        for r in ws.get_all_values()[1:]:
            if not r or _norm_d_str(col_val(r, 0)) != today_str:
                continue
            p_tot += safe_float(col_val(r, 4))
            fe_tot += safe_float(col_val(r, 5))
            kcal_tot += safe_float(col_val(r, 6))
            portion_str = col_val(r, 3).lower()
            if "ml" in portion_str or "水" in col_val(r, 2):
                w_tot += safe_float(portion_str)

    t_p, t_fe, t_w, t_kcal = _calc_smart_targets(sh)
    def fmt_line(name, cur, tgt, unit):
        diff = round(tgt - cur, 1)
        diff_s = f"{diff:g}{unit}" if diff > 0 else f"0{unit}（已達標 ✅）"
        return f"{name}: {cur:g}/{tgt:g}{unit}, 欠{diff_s}"

    return (
        f"📊 今日攝取進度（{today_str}）：\n"
        + fmt_line("蛋白質", round(p_tot, 1), t_p, "g") + "\n"
        + fmt_line("鐵質", round(fe_tot, 1), t_fe, "mg") + "\n"
        + fmt_line("水量", round(w_tot, 0), t_w, "ml") + "\n"
        + fmt_line("熱量", round(kcal_tot, 0), t_kcal, "kcal")
    )
# === [PART 4B/9] END ===



# === [PART 4C/9] START ===
# 【功能備註】To Txt 極速OCR與 Chat/Project 聯網問答（去八股開場白、禁用###與***繁雜符號）
def handle_ocr_mode(text, imgs, ts_str):
    if not imgs:
        return "請先拍攝或選擇包含文字的圖片，我會立即為你準確提取文字。"

    prompt = (
        "你是一個高精度 OCR 文字提取引擎。請極速、100% 準確地提取圖片中的所有文字（保留原本的繁體中文/英文/數字、換行與段落結構）。"
        "絕對不要加任何開場白、解釋、總結或 Markdown 框線，直接輸出純文字結果即可。"
    )
    if text and text.strip() and text.strip() != "提取文字":
        prompt += f"\n補充要求：{text.strip()}"

    parts = [prompt] + [_b64_to_part(img_b64) for img_b64 in imgs]
    return call_gemini_smart(parts, use_search=False, json_mode=False).strip()

def handle_consultant_mode(sh, text, imgs, proj, ts_str):
    pid = proj.get("id", "advisor")
    pname = proj.get("name", "💬 Chat")
    persona = proj.get("persona", "")
    sh.preload(["chat_logs", "intake", "accounting"] if pid == "advisor" else ["chat_logs"])
    all_projs = load_cloud_projects(sh)
    hist = all_projs.get(pid, {}).get("msgs", [])[-12:]
    hist_txt = "\n".join([f"{'User' if m['role']=='u' else 'Assistant'}: {m['text']}" for m in hist])
    save_chat_turn(pid, pname, persona, "u", text or "📷 [圖片]", ts_str)

    ctx = build_sheets_context(sh) if pid == "advisor" else ""
    role_desc = f"角色設定：{persona}。" if persona else "精通香港本地生活、營養飲食、個人理財與各類消費分析。"
    sys_msg = (
        f"專案：{pname}。{role_desc}"
        "請用自然、精準、簡潔的繁體中文直接回答問題。"
        "【排版與語氣嚴格要求】：\n"
        "1. 嚴禁使用「作為你的專屬 AI 顧問」、「你好！很高興為你解答」等客套開場白，開門見山直接答重點。\n"
        "2. 嚴禁使用 ### 標題符號或大量 *** 星號框線，版面保持乾淨清爽（可用簡潔數字編號或 • 分點）。\n"
        "3. 遇到產品型號、規格、最新資訊或專業知識時，善用 Google 搜尋核實真確資料。"
    )
    if ctx:
        sys_msg += f"\n\n【用戶最新 Google Sheets 數據（僅供唯讀參考）】\n{ctx}"
    if hist_txt:
        sys_msg += f"\n\n【近期對話紀錄】\n{hist_txt}"

    parts = [f"{sys_msg}\n\n用戶最新訊息：{text}"] + [_b64_to_part(img_b64) for img_b64 in imgs]
    rep = call_gemini_smart(parts, use_search=True, json_mode=False).strip()
    rep = re.sub(r"^#{1,6}\s*", "", rep, flags=re.M).replace("***", "")
    save_chat_turn(pid, pname, persona, "b", rep, ts_str)
    return rep
# === [PART 4C/9] END ===






# === [PART 5A/9] START ===
# 【功能備註】Record 庫存6欄（含牌子）分牌子餘數計算、雙層統計與日期解析輔助（A段）
PENDING_RECORDS = {}

def get_inventory_info(sh):
    ws = get_ws_ci(sh, "Inventory")
    if not ws:
        return {}, {}, {}
    rows = ws.get_all_values()
    balances, units, item_units = {}, {}, {}
    for r in rows[1:]:
        if len(r) < 4:
            continue
        item = col_val(r, 1)
        if not item:
            continue
        brand = col_val(r, 2)
        qty = safe_float(col_val(r, 3))
        u = col_val(r, 4)
        key = (item, brand)
        if u:
            units[key] = u
            item_units[item] = u
        balances[key] = round(balances.get(key, 0.0) + qty, 2)
    return balances, units, item_units

def get_inventory_balances(sh):
    balances, _, _ = get_inventory_info(sh)
    return balances

def handle_inventory_query(sh):
    balances, units, item_units = get_inventory_info(sh)
    if not balances:
        return "📦 目前 Inventory 尚無任何出入庫紀錄。"
    grouped = {}
    for (item, brand), rem in balances.items():
        u = units.get((item, brand)) or item_units.get(item, "")
        grouped.setdefault(item, []).append((brand, rem, u))
    lines = ["📦 目前最新存貨餘數："]
    for item, entries in grouped.items():
        if len(entries) == 1 and not entries[0][0]:
            _, rem, u = entries[0]
            lines.append(f"• {item}：{rem:g}{u}")
        else:
            tot = round(sum(x[1] for x in entries), 2)
            u_main = entries[0][2] or item_units.get(item, "")
            lines.append(f"• {item} [總計：{tot:g}{u_main}]：")
            for brand, rem, u in entries:
                b_label = brand if brand else "無指定牌子"
                lines.append(f"   - {b_label}：{rem:g}{u}")
    return "\n".join(lines)

def _fmt_row_tag(sheet_name, start_r, count):
    if count <= 0:
        return ""
    end_r = start_r + count - 1
    return f"{sheet_name} #{start_r}" if count == 1 else f"{sheet_name} #{start_r}-#{end_r}"

def _resolve_rec_date(item_dict, fallback_ymd):
    raw = str((item_dict or {}).get("date", "")).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
        return raw
    m = re.match(r"^(\d{1,2})[-/](\d{1,2})$", raw)
    if m:
        return f"{fallback_ymd[:4]}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    return fallback_ymd
# === [PART 5A/9] END ===






# === [PART 5A1/9] START ===
# 【功能備註】五大分頁正式寫入Google Sheets引擎（支援補記指定日期與Inventory 6欄含牌子寫入）
def commit_pending_to_sheets(sh, data, hk_now):
    preload_map = [
        ("intake", "intake"), ("accounting", "accounting"),
        ("medical", "medical record"), ("skincare", "skin care"), ("inventory", "Inventory")
    ]
    sh.preload([sname for key, sname in preload_map if data.get(key)])
    date_str = hk_now.strftime("%Y-%m-%d")
    time_str = hk_now.strftime("%H:%M")
    default_period = "晚" if hk_now.hour >= 17 else "早"
    saved_notes = []

    intakes = data.get("intake") or []
    if intakes:
        ws = get_ws_ci(sh, "intake") or sh.add_worksheet(title="intake", rows=1000, cols=7)
        start_r = len(ws.get_all_values()) + 1
        for it in intakes:
            d_use = _resolve_rec_date(it, date_str)
            p_val = safe_float(it.get("protein", 0))
            fe_val = safe_float(it.get("iron", 0))
            kcal_val = safe_float(it.get("kcal", 0))
            portion = str(it.get("portion", "")).strip()
            if not portion and safe_float(it.get("water", 0)) > 0:
                portion = f"{safe_float(it.get('water', 0)):g}ml"
            ws.append_row([
                d_use, time_str, it.get("item", ""), portion,
                f"{p_val:g}g", f"{fe_val:g}mg", f"{kcal_val:g}kcal"
            ], value_input_option="USER_ENTERED")
        saved_notes.append(_fmt_row_tag("intake", start_r, len(intakes)))

    expenses = data.get("accounting") or []
    if expenses:
        ws = get_ws_ci(sh, "accounting") or sh.add_worksheet(title="accounting", rows=1000, cols=7)
        start_r = len(ws.get_all_values()) + 1
        for ex in expenses:
            d_use = _resolve_rec_date(ex, date_str)
            qty = safe_float(ex.get("qty", 1), 1.0)
            if qty <= 0:
                qty = 1.0
            unit_p = safe_float(ex.get("unit_price", 0))
            tot_p = safe_float(ex.get("total", 0))
            if tot_p <= 0 and unit_p > 0:
                tot_p = round(qty * unit_p, 2)
            elif unit_p <= 0 and tot_p > 0:
                unit_p = round(tot_p / qty, 2)
            ws.append_row([
                d_use, ex.get("category", "其他"), ex.get("item", ""),
                qty, unit_p, tot_p, ex.get("payment", "")
            ], value_input_option="USER_ENTERED")
        saved_notes.append(_fmt_row_tag("accounting", start_r, len(expenses)))

    meds = data.get("medical") or []
    if meds:
        ws = get_ws_ci(sh, "medical record") or sh.add_worksheet(title="medical record", rows=1000, cols=4)
        start_r = len(ws.get_all_values()) + 1
        for m in meds:
            d_use = _resolve_rec_date(m, date_str)
            ws.append_row([
                d_use, m.get("category", "Body Measurement"),
                m.get("item", ""), str(m.get("value", "")).strip()
            ], value_input_option="USER_ENTERED")
        saved_notes.append(_fmt_row_tag("medical record", start_r, len(meds)))

    skincares = data.get("skincare") or []
    if skincares:
        ws = get_ws_ci(sh, "skin care") or sh.add_worksheet(title="skin care", rows=1000, cols=5)
        start_r = len(ws.get_all_values()) + 1
        for sc in skincares:
            d_use = _resolve_rec_date(sc, date_str)
            period = str(sc.get("period", "")).strip() or default_period
            ws.append_row([
                d_use, period, str(sc.get("products", "")).strip(),
                str(sc.get("device_mode", "")).strip(), str(sc.get("condition", "")).strip()
            ], value_input_option="USER_ENTERED")
        saved_notes.append(_fmt_row_tag("skin care", start_r, len(skincares)))

    inv_moves = data.get("inventory") or []
    if inv_moves:
        ws = get_ws_ci(sh, "Inventory")
        if not ws:
            ws = sh.add_worksheet(title="Inventory", rows=1000, cols=6)
            ws.append_row(["日期", "項目", "牌子", "出入庫數量", "單位", "剩餘"], value_input_option="USER_ENTERED")
        elif not ws.get_all_values():
            ws.append_row(["日期", "項目", "牌子", "出入庫數量", "單位", "剩餘"], value_input_option="USER_ENTERED")

        start_r = len(ws.get_all_values()) + 1
        cur_bal, cur_units, item_units = get_inventory_info(sh)
        added_cnt = 0
        for mv in inv_moves:
            d_use = _resolve_rec_date(mv, date_str)
            item_name = str(mv.get("item", "")).strip()
            brand_name = str(mv.get("brand", "")).strip()
            delta = safe_float(mv.get("delta", 0))
            if not item_name or delta == 0:
                continue
            key = (item_name, brand_name)
            u = str(mv.get("unit", "")).strip() or cur_units.get(key) or item_units.get(item_name, "")
            if u:
                cur_units[key] = u
                item_units[item_name] = u
            new_rem = round(cur_bal.get(key, 0.0) + delta, 2)
            cur_bal[key] = new_rem
            ws.append_row([d_use, item_name, brand_name, delta, u, new_rem], value_input_option="USER_ENTERED")
            added_cnt += 1
        if added_cnt > 0:
            saved_notes.append(_fmt_row_tag("Inventory", start_r, added_cnt))

    return "、".join(saved_notes) if saved_notes else "0 筆有效資料"
# === [PART 5A1/9] END ===







# === [PART 5A2/9] START ===
# 【功能備註】Record 零AI消耗三大快速查詢（Body/Expense $00.00格式/Skin）與近30日五大分頁明細讀取器
from datetime import timedelta

def handle_body_query(sh):
    ws = get_ws_ci(sh, "medical record")
    if not ws:
        return "🩺 目前 medical record 尚無紀錄。"
    valid = []
    for r in ws.get_all_values()[1:]:
        if len(r) < 4:
            continue
        d_s = _norm_d_str(col_val(r, 0))
        if d_s:
            valid.append((d_s, col_val(r, 1), col_val(r, 2), col_val(r, 3)))
    if not valid:
        return "🩺 目前 medical record 尚無有效紀錄。"
    latest_d = max(x[0] for x in valid)
    lines = [f"🩺 最新身體紀錄（{latest_d}）："]
    for d_s, cat, item, val in valid:
        if d_s == latest_d:
            lines.append(f"• [{cat}] {item}：{val}")
    return "\n".join(lines)

def handle_expense_query(sh, hk_now):
    ws = get_ws_ci(sh, "accounting")
    ym = hk_now.strftime("%Y-%m")
    if not ws:
        return f"💸 目前 accounting 尚無 {ym} 的消費紀錄。"
    cat_sum, pay_sum, total_all = {}, {}, 0.0
    for r in ws.get_all_values()[1:]:
        if len(r) < 6:
            continue
        d_s = _norm_d_str(col_val(r, 0))
        if not d_s.startswith(ym):
            continue
        cat = col_val(r, 1) or "其他"
        amt = safe_float(col_val(r, 5))
        pay = col_val(r, 6) or "未填寫"
        total_all = round(total_all + amt, 2)
        cat_sum[cat] = round(cat_sum.get(cat, 0.0) + amt, 2)
        pay_sum[pay] = round(pay_sum.get(pay, 0.0) + amt, 2)
    if total_all == 0 and not cat_sum:
        return f"💸 本月（{ym}）暫無消費紀錄。"
    lines = [f"💸 本月開支總結（{ym}｜合共 \${total_all:,.2f}）：", "【按分類】"]
    for k, v in sorted(cat_sum.items(), key=lambda x: -x[1]):
        lines.append(f"• {k}：\${v:,.2f}")
    lines.append("【按付款方式】")
    for k, v in sorted(pay_sum.items(), key=lambda x: -x[1]):
        lines.append(f"• {k}：\${v:,.2f}")
    return "\n".join(lines)

def handle_skin_query(sh, hk_now):
    ws = get_ws_ci(sh, "skin care")
    if not ws:
        return "✨ 目前 skin care 尚無紀錄。"
    cutoff = (hk_now - timedelta(days=6)).strftime("%Y-%m-%d")
    recent_use, cond_list = [], []
    for r in ws.get_all_values()[1:]:
        if len(r) < 2:
            continue
        d_s = _norm_d_str(col_val(r, 0))
        per = col_val(r, 1)
        prod = col_val(r, 2)
        dev = col_val(r, 3)
        cond = col_val(r, 4)
        if d_s >= cutoff and (prod or dev):
            parts = [x for x in (prod, f"儀器:{dev}" if dev else "") if x]
            recent_use.append(f"• {d_s}（{per}）：{' | '.join(parts)}")
        if cond:
            cond_list.append(f"• {d_s}（{per}）：{cond}")
    lines = ["✨ 最近 7 日護膚使用紀錄："]
    lines.extend(recent_use if recent_use else ["• （近 7 日暫無產品或美容儀紀錄）"])
    lines.append("\n🔍 最後 2 次膚況紀錄：")
    lines.extend(cond_list[-2:] if cond_list else ["• （暫無膚況摘要紀錄）"])
    return "\n".join(lines)

def get_recent_30d_records(sh, hk_now):
    cutoff = (hk_now - timedelta(days=30)).strftime("%Y-%m-%d")
    out = []
    sheets_cfg = [
        ("intake", "飲食攝取(日期|時間|項目|份量|蛋白|鐵|熱量)"),
        ("accounting", "消費帳目(日期|類別|項目|數量|單價|總計|付款)"),
        ("medical record", "身體醫療(日期|類別|指標|數值)"),
        ("skin care", "護膚紀錄(日期|時段|產品|儀器|膚況)"),
        ("Inventory", "存貨異動(日期|項目|數量|剩餘)")
    ]
    sh.preload([s[0] for s in sheets_cfg])
    for sname, label in sheets_cfg:
        ws = get_ws_ci(sh, sname)
        if not ws:
            continue
        rows = []
        for r in ws.get_all_values()[1:]:
            if not r:
                continue
            d_s = _norm_d_str(col_val(r, 0))
            if d_s >= cutoff:
                vals = [d_s] + [col_val(r, i) for i in range(1, len(r))]
                rows.append(" | ".join(vals))
        if rows:
            out.append(f"【{label}】\n" + "\n".join(rows[-60:]))
    return "\n\n".join(out) if out else "（最近 30 日暫無紀錄）"
# === [PART 5A2/9] END ===







# === [PART 5A4/9] START ===
# 【功能備註】五大分頁 #列號 區間查詢、關鍵字搜尋（整齊對齊與\$00.00金額格式）與已入表紀錄精準修改/刪除引擎
SHEET_ALIASES = {
    "intake": "intake", "飲食": "intake",
    "accounting": "accounting", "記帳": "accounting", "開支": "accounting",
    "medical": "medical record", "medical record": "medical record", "身體": "medical record",
    "skin": "skin care", "skin care": "skin care", "護膚": "skin care",
    "inventory": "Inventory", "庫存": "Inventory", "存貨": "Inventory",
}

def _resolve_sheet_name(raw_name):
    return SHEET_ALIASES.get(str(raw_name or "").strip().lower(), "")

def _vw(s):
    return sum(2 if ord(ch) > 127 else 1 for ch in str(s or ""))

def _pad_r(s, w):
    txt = str(s or "")
    return txt + " " * max(0, w - _vw(txt))

def _fmt_search_row(s_title, idx, r, show_sheet=False):
    prefix = f"{s_title} #{idx}" if show_sheet else f"#{idx}"
    d_str = _norm_d_str(col_val(r, 0))
    if s_title == "accounting" and len(r) >= 6:
        cat = col_val(r, 1)
        item = col_val(r, 2)
        qty_s = f"{safe_float(col_val(r, 3), 1.0):g}"
        up_s = f"\${safe_float(col_val(r, 4)):,.2f}"
        tot_s = f"\${safe_float(col_val(r, 5)):,.2f}"
        pay = col_val(r, 6)
        return (prefix, d_str, cat, item, qty_s, up_s, tot_s, pay)
    vals = [d_str] + [str(x).strip() for x in r[1:] if str(x).strip()]
    return (prefix, " | ".join(vals))

def _gas_post_row(sheet_title, payload):
    url = os.environ.get("GAS_WEBAPP_URL", "").strip()
    if not url:
        return False, "未設定 GAS_WEBAPP_URL"
    try:
        invalidate_sheet_cache(sheet_title)
        body = {"sheet": sheet_title}
        body.update(payload)
        r = requests.post(url, json=body, timeout=15)
        invalidate_sheet_cache(sheet_title)
        d = r.json() if r.status_code == 200 else {}
        if d.get("ok"):
            return True, ""
        return False, d.get("error") or f"HTTP {r.status_code}"
    except Exception as ex:
        return False, str(ex)

def handle_row_range_query(sh, clean_txt):
    low = clean_txt.strip().lower()
    if low in ("查紀錄", "最近紀錄", "查編號"):
        out = ["📑 最近已入表紀錄（可用 `改 分頁 #列號 內容` 修改）："]
        target_sheets = ("intake", "accounting", "medical record", "skin care", "Inventory")
        sh.preload(target_sheets)
        for s_title in target_sheets:
            ws = get_ws_ci(sh, s_title)
            if not ws:
                continue
            rows = ws.get_all_values()
            start_i = max(2, len(rows) - 2)
            for idx in range(start_i, len(rows) + 1):
                r = rows[idx - 1]
                if any(str(x).strip() for x in r):
                    d_clean = _norm_d_str(col_val(r, 0))
                    rest = [str(x).strip() for x in r[1:7] if str(x).strip()]
                    out.append(f"[{s_title} #{idx}] {d_clean} | " + " | ".join(rest))
        return "\n".join(out) if len(out) > 1 else "📭 目前尚無已入表紀錄。"

    m_kw = re.match(r"^(?:查|找)\s*(?:(intake|accounting|medical\s*record|medical|skin\s*care|skin|inventory|飲食|記帳|開支|身體|護膚|庫存|存貨)\s+)?(.+)", clean_txt.strip(), flags=re.I | re.S)
    if m_kw and not re.match(r"^(?:體脂|體重|身體|消費|護膚)\(\Z\)", m_kw.group(2).strip()):
        s_raw = m_kw.group(1) or ""
        kw_raw = m_kw.group(2).strip()
        kws = [k.lower() for k in re.split(r"\s+", kw_raw) if k]
        target_sheets = (_resolve_sheet_name(s_raw),) if s_raw else ("intake", "accounting", "medical record", "skin care", "Inventory")
        sh.preload(target_sheets)
        raw_hits = list()
        acc_sum = 0.0
        for s_title in target_sheets:
            ws = get_ws_ci(sh, s_title)
            if not ws:
                continue
            rows = ws.get_all_values()
            for idx in range(len(rows), 1, -1):
                r = rows[idx - 1]
                row_str = " | ".join(str(x).strip() for x in r)
                if all(k in row_str.lower() for k in kws):
                    raw_hits.append(_fmt_search_row(s_title, idx, r, show_sheet=not bool(s_raw)))
                    if s_title == "accounting" and len(r) >= 6:
                        acc_sum += safe_float(r[5])
                    if len(raw_hits) >= 30:
                        break
            if len(raw_hits) >= 30:
                break
        scope_lbl = s_raw if s_raw else "全部分頁"
        if not raw_hits:
            return f"🔍 在「{scope_lbl}」找不到與「{kw_raw}」相關的紀錄。"

        acc_rows = [h for h in raw_hits if len(h) == 8]
        if len(acc_rows) == len(raw_hits):
            w_p = max(_vw(h[0]) for h in acc_rows)
            w_i = max(_vw(h[3]) for h in acc_rows)
            w_q = max(_vw(h[4]) for h in acc_rows)
            w_u = max(_vw(h[5]) for h in acc_rows)
            w_t = max(_vw(h[6]) for h in acc_rows)
            lines = [
                f"{_pad_r(h[0], w_p)} | {h[1]} | {h[2]} | {_pad_r(h[3], w_i)} | {h[4].rjust(w_q)} | {h[5].rjust(w_u)} | {h[6].rjust(w_t)} | {h[7]}"
                for h in acc_rows
            ]
        else:
            lines = [f"{h[0]} | {h[1]}" if len(h) == 2 else " | ".join(h) for h in raw_hits]

        header = f"🔍「{scope_lbl}」搜尋「{kw_raw}」最近 {len(raw_hits)} 條紀錄"
        if s_raw and _resolve_sheet_name(s_raw) == "accounting":
            header += f"（合計：\${acc_sum:,.2f}）"
        return header + "：\n" + "\n".join(lines)

    m = re.match(r"^(intake|accounting|medical\s*record|medical|skin\s*care|skin|inventory|飲食|記帳|開支|身體|護膚|庫存|存貨)\s*#?(\d+)(?:\s*[-~至到]\s*#?(\d+))?\s*\(\Z\)", low)
    if not m:
        return None
    s_title = _resolve_sheet_name(m.group(1))
    r1 = int(m.group(2))
    r2 = int(m.group(3)) if m.group(3) else r1
    if r1 > r2:
        r1, r2 = r2, r1
    r2 = min(r2, r1 + 49)
    ws = get_ws_ci(sh, s_title)
    if not ws:
        return f"⚠️ 找不到分頁 `{s_title}`。"
    rows = ws.get_all_values()
    if r1 < 1 or r1 > len(rows):
        return f"⚠️ `{s_title}` 目前共有 {len(rows)} 列，找不到 `#{r1}`。"
    end_idx = min(r2, len(rows))
    lines = [f"📑 {s_title} #{r1}" + (f"-#{end_idx}" if end_idx > r1 else "") + "："]
    for idx in range(r1, end_idx + 1):
        row_vals = [str(x).strip() for x in rows[idx - 1]]
        if idx > 1 and row_vals:
            row_vals[0] = _norm_d_str(row_vals[0])
        lines.append(f"#{idx} | " + " | ".join(row_vals))
    return "\n".join(lines)

def handle_row_edit_or_delete(sh, clean_txt):
    txt_s = clean_txt.strip()
    m = re.match(r"^(刪|刪除|del|delete|改|修改|update)\s*(intake|accounting|medical\s*record|medical|skin\s*care|skin|inventory|飲食|記帳|開支|身體|護膚|庫存|存貨)\s*#?(\d+)\s*(.*)", txt_s, flags=re.I | re.S)
    if m:
        op, raw_sh, row_s, edit_spec = m.group(1).lower(), m.group(2), m.group(3), (m.group(4) or "").strip()
    else:
        m2 = re.match(r"^(intake|accounting|medical\s*record|medical|skin\s*care|skin|inventory|飲食|記帳|開支|身體|護膚|庫存|存貨)\s*#?(\d+)\s*(刪|刪除|del|delete|改|修改|update)\s*(.*)", txt_s, flags=re.I | re.S)
        if not m2:
            return None
        raw_sh, row_s, op, edit_spec = m2.group(1), m2.group(2), m2.group(3).lower(), (m2.group(4) or "").strip()

    s_title = _resolve_sheet_name(raw_sh)
    row_idx = int(row_s)
    ws = get_ws_ci(sh, s_title)
    if not ws:
        return f"⚠️ 找不到分頁 `{s_title}`。"
    rows = ws.get_all_values()
    if row_idx < 2 or row_idx > len(rows):
        return f"⚠️ `{s_title}` 第 `#{row_idx}` 列不存在或為標題列（有效範圍 `#2`–`#{len(rows)}`）。"
    old_row = [str(x) for x in rows[row_idx - 1]]

    if op in ("刪", "刪除", "del", "delete"):
        ok, err = _gas_post_row(s_title, {"action": "delete", "row_index": row_idx})
        if not ok:
            return f"⚠️ 刪除失敗：{err}"
        return f"🗑️ 已從 {s_title} 刪除 #{row_idx}（原內容：{' | '.join(old_row)}）！"

    if not edit_spec:
        return f"⚠️ 請在 #{row_idx} 後面寫明要修改的內容，例如：`改 {s_title} #{row_idx} 總計 110`"

    sys_p = (
        f"你係 Google Sheets 單列精準修改器。分頁名稱：`{s_title}`，列號：`#{row_idx}`。\n"
        f"原始列資料（JSON 陣列，必須保持完全相同的欄位長度 {len(old_row)} 欄）：{json.dumps(old_row, ensure_ascii=False)}\n"
        f"用戶修改指令：{edit_spec}\n"
        "規則：只修改用戶要求更改的欄位，其餘欄位原封不動保留；若是 accounting 修改單價或數量，同步重算總計；"
        '嚴格輸出純 JSON：{"new_row": ["欄1", "欄2", ...]}。'
    )
    try:
        raw_j = call_gemini_smart([sys_p], use_search=False, json_mode=True).strip()
        if raw_j.startswith("```"):
            raw_j = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_j, flags=re.S).strip()
        new_row = json.loads(raw_j).get("new_row")
        if not isinstance(new_row, list) or len(new_row) != len(old_row):
            return "⚠️ 解析修改欄位失敗，請寫更具體（例如「總計改為 110」或「項目改為 拿鐵」）。"
        ok, err = _gas_post_row(s_title, {"action": "update", "row_index": row_idx, "row": new_row})
        if not ok:
            return f"⚠️ 更新試算表失敗：{err}"
        return f"✅ 已更新 {s_title} #{row_idx}：\n• 原：{' | '.join(old_row)}\n• 新：{' | '.join(str(x) for x in new_row)}"
    except Exception as ex:
        return f"⚠️ 修改失敗：{str(ex)}"
# === [PART 5A4/9] END ===







# === [PART 5B1/9] START ===
# 【功能備註】Record 路由分流、零AI快捷與指定日期營養查詢攔截、待確認預覽修改上下文（B1段）
def _try_direct_date_nutrition(sh, clean_txt, hk_now):
    low = clean_txt.lower()
    if any(k in low for k in ("$", "元", "蚊", "八達通", "red", "tb", "earn", "現金", "入庫", "出庫", "體重", "體脂", "心率", "血壓", "護膚", "面膜", "開支", "消費", "使咗", "買", "expense", "body", "skin", "存貨", "庫存")):
        return None
    has_food_kw = any(k in low for k in ("蛋白", "鐵", "水", "卡路里", "kcal", "熱量", "飲食", "進食", "攝取", "食", "吃", "飲", "餐", "營養", "intake"))
    m_iso = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", clean_txt)
    m_md = re.search(r"(\d{1,2})\s*(?:月|[-/])\s*(\d{1,2})\s*日?", clean_txt)
    target_ymd = ""
    if m_iso:
        target_ymd = f"{int(m_iso.group(1)):04d}-{int(m_iso.group(2)):02d}-{int(m_iso.group(3)):02d}"
    elif m_md:
        target_ymd = f"{hk_now.year:04d}-{int(m_md.group(1)):02d}-{int(m_md.group(2)):02d}"
    elif any(w in clean_txt for w in ("昨日", "尋日", "琴日")):
        target_ymd = (hk_now - timedelta(days=1)).strftime("%Y-%m-%d")
    elif "前日" in clean_txt:
        target_ymd = (hk_now - timedelta(days=2)).strftime("%Y-%m-%d")
    elif any(w in clean_txt for w in ("今日", "今天")) and has_food_kw:
        target_ymd = hk_now.strftime("%Y-%m-%d")
    if not target_ymd:
        return None
    if not has_food_kw and len(clean_txt) > 14:
        return None

    sh.preload(("intake", "medical record", "targets"))
    ws = get_ws_ci(sh, "intake")
    rows = ws.get_all_values() if ws else list()
    tot_p = tot_fe = tot_w = tot_k = 0.0
    items_out = list()
    for r in rows[1:]:
        if _norm_d_str(col_val(r, 0)) != target_ymd:
            continue
        item_n = col_val(r, 2)
        portion = col_val(r, 3)
        p_v = safe_float(col_val(r, 4))
        fe_v = safe_float(col_val(r, 5))
        k_v = safe_float(col_val(r, 6))
        w_v = safe_float(portion) if "ml" in portion.lower() else 0.0
        tot_p += p_v
        tot_fe += fe_v
        tot_w += w_v
        tot_k += k_v
        p_tag = f" ({portion})" if portion else ""
        items_out.append(f"• {item_n}{p_tag}：蛋白 {p_v:g}g / 鐵 {fe_v:g}mg / {k_v:g}kcal")
    if not items_out:
        return f"📭 {target_ymd} 尚無任何 intake 飲食紀錄。"
    t_p, t_fe, t_w, t_kcal = _calc_smart_targets(sh)
    def _gap(cur, tgt, unit):
        diff = round(tgt - cur, 1)
        return f"{cur:g}{unit} / {tgt:g}{unit}（✅ 已達標）" if diff <= 0 else f"{cur:g}{unit} / {tgt:g}{unit}（尚差 {diff:g}{unit}）"
    return (
        f"🥗 {target_ymd} 營養攝取進度與目標：\n"
        f"• 蛋白質：{_gap(round(tot_p, 1), t_p, 'g')}\n"
        f"• 鐵質：{_gap(round(tot_fe, 1), t_fe, 'mg')}\n"
        f"• 水分：{_gap(round(tot_w, 0), t_w, 'ml')}\n"
        f"• 熱量：{_gap(round(tot_k, 0), t_kcal, 'kcal')}\n\n"
        f"明細如下：\n" + "\n".join(items_out)
    )

def process_message(user_id, text, imgs, proj):
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong"))
    ts_str = hk_now.strftime("%Y-%m-%d %H:%M")
    today_ymd = hk_now.strftime("%Y-%m-%d")
    clean_txt = (text or "").strip()
    proj = proj or {"id": "record", "name": "📝 Record", "mode": "record", "persona": ""}
    mode = proj.get("mode", "record")
    pid = proj.get("id", "record")

    if pid == "ocr" or mode == "ocr":
        return handle_ocr_mode(clean_txt, imgs or [], ts_str)

    sh = get_sheet()

    if mode != "record":
        return handle_consultant_mode(sh, clean_txt, imgs or [], proj, ts_str)

    low_cmd = clean_txt.lower()
    if low_cmd in ("ok", "confirm", "確認", "好", "係", "入表"):
        pending = PENDING_RECORDS.pop(user_id, None)
        if not pending:
            return "⚠️ 目前沒有待確認的預覽紀錄。"
        summary = commit_pending_to_sheets(sh, pending, hk_now)
        return f"✅ 已成功寫入 Google Sheets（{summary}）！"

    if clean_txt in ("取消", "cancel", "Cancel", "唔要", "算"):
        PENDING_RECORDS.pop(user_id, None)
        return "🗑️ 已取消剛才的預覽紀錄。"

    range_rep = handle_row_range_query(sh, clean_txt)
    if range_rep is not None:
        return range_rep

    edit_row_rep = handle_row_edit_or_delete(sh, clean_txt)
    if edit_row_rep is not None:
        return edit_row_rep

    if low_cmd in ("diet", "進度分析") or ("蛋白質" in clean_txt and ("缺口" in clean_txt or "進度" in clean_txt or "analysis" in low_cmd)):
        return handle_daily_analysis(sh)
    if low_cmd in ("body", "查體脂", "查體重", "查身體"):
        return handle_body_query(sh)
    if low_cmd in ("expense", "查消費", "本月開支"):
        return handle_expense_query(sh, hk_now)
    if low_cmd in ("skin", "查護膚"):
        return handle_skin_query(sh, hk_now)
    if "存貨" in clean_txt or "inventory" in low_cmd:
        return handle_inventory_query(sh)

    if not imgs and not PENDING_RECORDS.get(user_id):
        direct_nutri = _try_direct_date_nutrition(sh, clean_txt, hk_now)
        if direct_nutri is not None:
            return direct_nutri

    prev_pending = PENDING_RECORDS.get(user_id)
    is_edit_pending = bool(prev_pending) and (
        any(k in low_cmd for k in ("不", "唔", "no", "改", "刪", "除", "走"))
        or bool(re.match(r"^[1-9]\d*\s*", clean_txt))
        or any(ex.get("payment", "") == "" for ex in (prev_pending.get("accounting") or []))
    )
    prev_ctx = (
        f"\n【上一筆待確認預覽（按順序對應編號 1, 2, 3...）】:\n"
        f"{json.dumps(prev_pending, ensure_ascii=False)}\n"
    ) if prev_pending else ""
    if is_edit_pending:
        prev_ctx += (
            "【強制修改/補全指令】：用戶正在修改上述待確認預覽，或補充漏填的付款方式（payment）：\n"
            "1. 預覽編號順序為：先依序排列 intake 項目，接著排列 accounting 項目，再依序 medical、skincare、inventory。\n"
            "2. 若用戶指定編號（如「改 2 單價 53.1」或「改 1 日期 12月4日」或「刪 1」），精準修改或刪除該編號對應項目，完整保留其餘項目。\n"
            "3. 若用戶補充付款方式（如「八達通」、「Red」、「Earn more」、「現金」），填入 accounting 空白的 payment 欄位。\n"
            "4. 若修改 accounting 的「單價（unit_price）」或「數量（qty）」，自動重算 total = qty * unit_price；若改 total 則重算 unit_price = total / qty。\n"
        )
# === [PART 5B1/9] END ===





# === [PART 5B2/9] START ===
# 【功能備註】五大分頁結構化解析Prompt（支援補記日期、動態擴展消費分類、統一項目命名與Inventory分離牌子）（B2段）
    prompt = (
        f"目前香港今日日期：{today_ymd}（{hk_now.strftime('%A')}）。\n"
        "你是專屬個人生活與財務記帳解析引擎。請從用戶的文字或收據/食物/體脂磅/護膚/皮膚特寫圖片中提取結構化紀錄，並嚴格輸出純 JSON（不要任何 markdown 標記或解釋）：\n"
        "{\n"
        '  "intake": [{"date": "YYYY-MM-DD(無提及日期則留空字串)", "item": "食物/飲品/補充品名", "portion": "份量如200g/2粒/500ml/1份", "protein": 蛋白質克數數字, "iron": 鐵質毫克數字, "water": 水量毫升數字, "kcal": 卡路里數字}],\n'
        '  "accounting": [{"date": "YYYY-MM-DD(無提及日期則留空字串)", "category": "消費分類(可自由擴展，如食/衣/住/行/娛樂/醫療/美容/日用品/禮物等1-3字分類)", "item": "消費項目", "qty": 數量數字(預設1), "unit_price": 單價數字, "total": 總金額數字, "payment": "付款方式如八達通/Red/TB/Earn more/現金(無提及則留空字串)"}],\n'
        '  "medical": [{"date": "YYYY-MM-DD(無提及日期則留空字串)", "category": "Body Measurement/Vital Signs/Lab Result", "item": "指標名稱如體重/心率/BMI/血壓/體脂率", "value": "帶單位數值如56.3kg或90次/分或22.6"}],\n'
        '  "skincare": [{"date": "YYYY-MM-DD(無提及日期則留空字串)", "period": "早或晚(無提及則留空字串)", "products": "使用的護膚品/面膜名稱(無則留空字串)", "device_mode": "使用的美容儀及模式(無則留空字串)", "condition": "皮膚狀況重點摘要(例如雙頰微紅、T字位略油、毛孔粗大、乾燥脫皮、暗粒等；無則留空字串)"}],\n'
        '  "inventory": [{"date": "YYYY-MM-DD(無提及日期則留空字串)", "item": "物品通用名稱(如面膜/護髮素/維他命C)", "brand": "牌子名稱(如肌研/Torriden/Joseristine，無提及則留空字串)", "delta": 變動總數量數字, "unit": "最小使用單位如粒/片/塊/支/包/罐/個(無提及則留空字串)"}]\n'
        "}\n"
        "【嚴格規則】\n"
        "0. 日期解析規則（極重要！）：若用戶有寫明過去或指定日期（如「12月4日」、「12/04」、「尋日」、「昨日」、「前日」），請對照今日日期（" + today_ymd + "）換算並填入 \"date\": \"YYYY-MM-DD\"（例如 12月4日 填 \"2026-12-04\"）；若無提及任何日期，\"date\" 必須留空字串 \"\"。\n"
        "1. 餐飲進食 vs 買食材超市購物區分規則（極重要！）：\n"
        "   - 情況 A（出街食飯／即時飲食消費，如「午餐拉麵 $88」、「晚餐譚仔 $55 八達通」、「飲咖啡 $38」）：代表既食咗又使咗錢，必須**同時放入 intake（估算營養）及 accounting（記帳）**！\n"
        "   - 情況 B（純買食材／超市貨品／未食用的食品採購，如「買乳酪 2盒 $171」、「超市買牛奶/生果/急凍藍莓」或帶 [accounting] 標記）：**只記在 accounting，intake 必須為 []**！\n"
        "   - 情況 C（純進食無提價錢，如「食咗2隻蛋」、「飲水 500ml」）：只記在 intake，accounting 為 []。\n"
        "2. intake 營養估算規則：凡有進食食物或飲品，必須根據香港常見餐飲份量主動合理估算 protein（克）、iron（毫克）、water（毫升，湯水/飲品估算水量，固體食物填0）與 kcal（卡路里），不可全填 0；純維他命補充品無熱量則可填 0。\n"
        "3. accounting 規則：分類（category）不限於固定選項，若用戶指定新分類（如「美容」、「日用品」、「寵物」、「進修」）必須直接採用；未指定時優先歸入簡潔 1-3 字分類（如食、衣、住、行、娛樂、醫療、美容、日用品），避免通通塞入「其他」；項目名稱（item）統一格式，中文與路線編號/英文之間不留多餘空格（例如「巴士 38」統一輸出為「巴士38」）；若無提及付款方式，payment 必須留空字串 \"\"。\n"
        "4. medical 規則：體重、心率、BMI、體脂率、血壓等身體數據全部放入 medical，體重 category 填 Body Measurement，value 保留單位（如 56.3kg）。\n"
        "5. skincare 規則：塗抹護膚品、敷面膜、使用美容儀，或上傳皮膚/面部特寫相片時，必須填入 skincare。\n"
        "6. inventory 規則：只有當用戶明確提及「入庫」時才填入正數 delta；明確提及「出庫」時才填入負數 delta；務必將「item（品項）」與「brand（牌子）」分開填寫（如「面膜 肌研 入庫 30塊」→ item=\"面膜\", brand=\"肌研\"）；支援包裝乘法（如「30粒x10」→ 300 粒）。\n"
        "7. 若無該類別紀錄，回傳空陣列 []。"
        f"{prev_ctx}"
    )
# === [PART 5B2/9] END ===





# === [PART 5C/9] START ===
# 【功能備註】Record 多模態解析執行（C段：指定日期Python零誤差營養精準計算＋動態應該攝取量目標）
    parts = [f"{prompt}\n\n用戶輸入：{clean_txt}"] + [_b64_to_part(img_b64) for img_b64 in (imgs or [])]

    raw_json = call_gemini_smart(parts, use_search=False, json_mode=True).strip()
    if raw_json.startswith("```"):
        raw_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_json, flags=re.S).strip()

    try:
        parsed = json.loads(raw_json)
    except Exception:
        return "⚠️ 無法解析紀錄內容，請嘗試用更簡潔的文字再輸入一次。"

    has_any = any(parsed.get(k) for k in ("intake", "accounting", "medical", "skincare", "inventory"))
    if not has_any:
        if not clean_txt:
            return "🤔 未偵測到可入表的紀錄項目，請補充文字說明。"

        is_other_cat = any(k in clean_txt.lower() for k in ("開支", "消費", "使咗", "買", "錢", "expense", "body", "體重", "體脂", "skin", "護膚", "存貨", "庫存"))
        has_food_kw = any(k in clean_txt.lower() for k in ("蛋白", "鐵", "水", "卡路里", "kcal", "熱量", "飲食", "進食", "攝取", "食", "吃", "飲", "餐", "營養", "intake"))
        if has_food_kw or not is_other_cat:
            target_ymd = ""
            m_iso = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", clean_txt)
            m_md = re.search(r"(\d{1,2})\s*(?:月|[-/])\s*(\d{1,2})\s*日?", clean_txt)
            if m_iso:
                target_ymd = f"{int(m_iso.group(1)):04d}-{int(m_iso.group(2)):02d}-{int(m_iso.group(3)):02d}"
            elif m_md:
                target_ymd = f"{hk_now.year:04d}-{int(m_md.group(1)):02d}-{int(m_md.group(2)):02d}"
            elif any(w in clean_txt for w in ("昨日", "尋日", "琴日")):
                target_ymd = (hk_now - timedelta(days=1)).strftime("%Y-%m-%d")
            elif "前日" in clean_txt:
                target_ymd = (hk_now - timedelta(days=2)).strftime("%Y-%m-%d")
            elif any(w in clean_txt for w in ("今日", "今天")):
                target_ymd = hk_now.strftime("%Y-%m-%d")

            if target_ymd:
                sh.preload(("intake", "medical record", "targets"))
                ws = get_ws_ci(sh, "intake")
                rows = ws.get_all_values() if ws else list()
                tot_p = tot_fe = tot_w = tot_k = 0.0
                items_out = list()
                for r in rows[1:]:
                    if _norm_d_str(col_val(r, 0)) != target_ymd:
                        continue
                    item_n = col_val(r, 2)
                    portion = col_val(r, 3)
                    p_v = safe_float(col_val(r, 4))
                    fe_v = safe_float(col_val(r, 5))
                    k_v = safe_float(col_val(r, 6))
                    w_v = safe_float(portion) if "ml" in portion.lower() else 0.0
                    tot_p += p_v
                    tot_fe += fe_v
                    tot_w += w_v
                    tot_k += k_v
                    p_tag = f" ({portion})" if portion else ""
                    items_out.append(f"• {item_n}{p_tag}：蛋白 {p_v:g}g / 鐵 {fe_v:g}mg / {k_v:g}kcal")
                if not items_out:
                    return f"📭 {target_ymd} 尚無任何 intake 飲食紀錄。"
                t_p, t_fe, t_w, t_kcal = _calc_smart_targets(sh)
                def _gap(cur, tgt, unit):
                    diff = round(tgt - cur, 1)
                    return f"{cur:g}{unit} / {tgt:g}{unit}（✅ 已達標）" if diff <= 0 else f"{cur:g}{unit} / {tgt:g}{unit}（尚差 {diff:g}{unit}）"
                return (
                    f"🥗 {target_ymd} 營養攝取進度與目標：\n"
                    f"• 蛋白質：{_gap(round(tot_p, 1), t_p, 'g')}\n"
                    f"• 鐵質：{_gap(round(tot_fe, 1), t_fe, 'mg')}\n"
                    f"• 水分：{_gap(round(tot_w, 0), t_w, 'ml')}\n"
                    f"• 熱量：{_gap(round(tot_k, 0), t_kcal, 'kcal')}\n\n"
                    f"明細如下：\n" + "\n".join(items_out)
                )

        rec_30d = get_recent_30d_records(sh, hk_now)
        q_prompt = (
            f"你是專屬個人數據查詢助手。今日香港時間：{ts_str}。\n"
            "請根據以下用戶最近 30 日的 Google Sheets 真實紀錄，用簡潔準確的繁體中文直接回答用戶問題（若需要加總或比較請逐項精準計算核對，不要使用 ** 星號，無相關紀錄請如實說明）：\n\n"
            f"{rec_30d}\n\n用戶問題：{clean_txt}"
        )
        return call_gemini_smart([q_prompt], use_search=False, json_mode=False).strip()
# === [PART 5C/9] END ===



    


# === [PART 5D/9] START ===
# 【功能備註】五大分頁編號預覽卡片生成（含補記日期、Inventory牌子與$00.00金額格式）與漏填付款方式追問
    PENDING_RECORDS[user_id] = parsed
    today_ymd = hk_now.strftime("%Y-%m-%d")
    def _d_tag(obj):
        d = _resolve_rec_date(obj, today_ymd)
        return f" [{d[5:]}]" if d != today_ymd else ""

    item_lines = []
    idx = 1
    for it in parsed.get("intake") or []:
        p_txt = f" ({it.get('portion')})" if it.get("portion") else ""
        item_lines.append(f"{idx}. 🍽️ [intake]{_d_tag(it)} {it.get('item')}{p_txt}（蛋白 {safe_float(it.get('protein')):g}g / 鐵 {safe_float(it.get('iron')):g}mg / 水 {safe_float(it.get('water')):g}ml / {safe_float(it.get('kcal')):g}kcal）")
        idx += 1
    for ex in parsed.get("accounting") or []:
        qty = safe_float(ex.get("qty", 1), 1.0)
        up = safe_float(ex.get("unit_price", 0))
        tot = safe_float(ex.get("total", 0)) or round(qty * up, 2)
        pay_val = str(ex.get("payment", "")).strip()
        pay = f" [{pay_val}]" if pay_val else " [⚠️未填付款方式]"
        item_lines.append(f"{idx}. 💸 [accounting]{_d_tag(ex)} [{ex.get('category')}] {ex.get('item')} ×{qty:g}（單價 ${up:,.2f} / 總計 ${tot:,.2f}）{pay}")
        idx += 1
    for m in parsed.get("medical") or []:
        item_lines.append(f"{idx}. 🩺 [medical record]{_d_tag(m)} [{m.get('category')}] {m.get('item')} — {m.get('value')}")
        idx += 1
    for sc in parsed.get("skincare") or []:
        per = sc.get("period") or ("晚" if hk_now.hour >= 17 else "早")
        prod = sc.get("products") or "（純膚況紀錄）"
        dev = f" | 儀器：{sc.get('device_mode')}" if sc.get("device_mode") else ""
        cond = f" | 膚況：{sc.get('condition')}" if sc.get("condition") else ""
        item_lines.append(f"{idx}. ✨ [skin care]{_d_tag(sc)}（{per}）{prod}{dev}{cond}")
        idx += 1
    if parsed.get("inventory"):
        cur_bal, cur_units, item_units = get_inventory_info(sh)
        for mv in parsed.get("inventory"):
            iname = str(mv.get("item", "")).strip()
            bname = str(mv.get("brand", "")).strip()
            d = safe_float(mv.get("delta", 0))
            if iname and d != 0:
                key = (iname, bname)
                u = str(mv.get("unit", "")).strip() or cur_units.get(key) or item_units.get(iname, "")
                after = round(cur_bal.get(key, 0.0) + d, 2)
                sign = "+" if d > 0 else ""
                b_txt = f"（{bname}）" if bname else ""
                item_lines.append(f"{idx}. 📦 [Inventory]{_d_tag(mv)} {iname}{b_txt}（{sign}{d:g}{u} → 預計剩餘 {after:g}{u}）")
                idx += 1

    missing_pay = any(not str(ex.get("payment", "")).strip() for ex in (parsed.get("accounting") or []))
    if missing_pay:
        return "⚠️ 請補充 **付款方式（payment method）**（如八達通 / Red / TB / Earn more / 現金）：\n" + "\n".join(item_lines)
    return "📋 預覽確認（按「✅ OK」入表，或輸入編號修改如 `改 1 單價 50`）：\n" + "\n".join(item_lines)
# === [PART 5D/9] END ===





# === [PART 6A/9] START ===
# 【功能備註】前端網頁基礎頭與手機深色主題CSS（A段：全白啟動、手機100%高度貼齊、10px小圓角與Microsoft JhengHei UI字體）
HTML_CSS_BASE = """<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<meta name="theme-color" content="#ffffff">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<meta name="apple-mobile-web-app-title" content="Genie">
<link rel="icon" type="image/png" href="/icon.png">
<link rel="manifest" href="/manifest.json">
<script>if(window.matchMedia("(hover: hover) and (pointer: fine)").matches || navigator.maxTouchPoints===0){document.documentElement.classList.add("is-pc");}</script>
<title>Genie</title><style>
*{box-sizing:border-box;font-family:"Microsoft JhengHei UI","Microsoft JhengHei","PingFang HK",sans-serif}
html{margin:0;padding:0;width:100%;height:100%;height:-webkit-fill-available;overflow:hidden;background:#ffffff}
body{margin:0;padding:0;width:100%;height:100dvh;height:100%;min-height:-webkit-fill-available;overflow:hidden;font-family:"Microsoft JhengHei UI","Microsoft JhengHei","PingFang HK",sans-serif;background:#ffffff;color:#f8fafc;display:flex;justify-content:center}
.app-shell{width:100%;max-width:960px;height:100%;max-height:100dvh;background:#0f172a;display:flex;flex-direction:column;border-left:1px solid #1e293b;border-right:1px solid #1e293b;overflow:hidden}
.tabs-wrap{flex-shrink:0;width:100%;background:#1e293b;border-bottom:1px solid #334155;padding:7px 8px;display:flex;flex-direction:column;gap:6px;z-index:10}
.tabs-row{display:flex;gap:5px;align-items:center;width:100%}
#fixedTabs .tab,#projTabs .tab{flex:1;min-width:0;padding:0 4px;overflow:hidden;text-overflow:ellipsis}
#projTabs{overflow-x:auto;flex-wrap:nowrap;-webkit-overflow-scrolling:touch;scrollbar-width:none}
#projTabs::-webkit-scrollbar{display:none}
.tab,.chip{height:34px;display:inline-flex;align-items:center;justify-content:center;padding:0 8px;border-radius:10px;font-size:12.5px;line-height:1;white-space:nowrap;cursor:pointer;transition:filter .15s}
.tab:hover,.chip:hover,.ico-btn:hover{filter:brightness(1.08)}
.tab{background:#0f172a;color:#cbd5e1;border:1px solid #334155}
.tab.active{background:#9a5b13 !important;color:#fef3c7 !important;border:1px solid #d97706 !important;font-weight:600}
.tab.add{background:#334155;color:#f8fafc;border:1px solid #475569;font-weight:600}
#chat{flex:1;min-height:0;width:100%;overflow-y:auto;overflow-x:hidden;-webkit-overflow-scrolling:touch;padding:12px;display:flex;flex-direction:column;gap:10px;background:#0f172a}
.msg{max-width:86%;padding:10px 14px;border-radius:12px;white-space:pre-wrap;line-height:1.5;font-size:15px;word-break:break-word;overflow-wrap:anywhere}
.u{align-self:flex-end;background:#78350f;color:#fef3c7;border:1px solid #b45309}.b{align-self:flex-start;background:#1e293b;color:#f8fafc;border:1px solid #334155}
.sum-drawer{flex-shrink:0;width:100%;display:none;flex-wrap:nowrap;gap:4px;padding:6px 8px 2px;background:#1e293b;border-top:1px solid #334155}
.act-bar{flex-shrink:0;width:100%;display:flex;flex-wrap:nowrap;gap:4px;padding:6px 8px 4px;background:#1e293b;align-items:center}
.act-bar.top-bd{border-top:1px solid #334155}
.act-btns{flex:1;min-width:0;display:flex;gap:4px}
.chip{flex:1;min-width:0;padding:0 3px;background:#334155;color:#fff;border:none;overflow:hidden;text-overflow:ellipsis;font-size:12px;font-weight:600}
.chip.danger{background:#991b1b;color:#fff}.chip.ok{background:#9a5b13;color:#fef3c7;border:1px solid #d97706}
.inp{flex-shrink:0;width:100%;display:flex;gap:6px;padding:4px 8px calc(10px + env(safe-area-inset-bottom));background:#1e293b;align-items:center}
.ico-btn{height:34px;padding:0 9px;font-size:16px;cursor:pointer;flex-shrink:0;position:relative;display:inline-flex;align-items:center;justify-content:center;background:#0f172a;border:1px solid #334155;border-radius:10px;color:#f8fafc}
.badge{position:absolute;top:-5px;right:-4px;background:#ef4444;color:#fff;font-size:10px;font-weight:700;padding:1px 5px;border-radius:8px;display:none}
input[type=text]{flex:1;min-width:0;height:40px;padding:0 12px;border-radius:10px;border:1px solid #334155;background:#0f172a;color:#fff;font-size:15px}
button.send{flex-shrink:0;height:40px;background:#9a5b13;color:#fef3c7;border:1px solid #d97706;padding:0 14px;border-radius:10px;font-size:14.5px;font-weight:600;cursor:pointer}
"""
# === [PART 6A/9] END ===







# === [PART 6B/9] START ===
# 【功能備註】彈窗樣式（+Project全屏Fit-to-Screen、To-Do卡片）與電腦白底黑字雙主題CSS（B段）
HTML_CSS_MODAL_PC = """
.modal-bg{position:fixed;inset:0;background:rgba(2,6,23,.75);z-index:50;display:none;align-items:center;justify-content:center;padding:12px}
#projModal{padding:0}
.modal{width:94vw;max-width:560px;max-height:86dvh;background:#1e293b;color:#f8fafc;border:1px solid #334155;border-radius:18px;display:flex;flex-direction:column;overflow:hidden}
#projModal .modal{width:100vw;max-width:960px;height:100dvh;max-height:100dvh;border-radius:0;border:none;border-left:1px solid #334155;border-right:1px solid #334155}
.modal-hd{padding:14px 16px;border-bottom:1px solid #334155;display:flex;justify-content:space-between;align-items:center;font-weight:700;font-size:16px;flex-shrink:0}
.td-add-box{padding:10px 14px;border-bottom:1px solid #334155;display:flex;gap:8px;background:#0f172a;flex-shrink:0}
.modal-bd{flex:1;padding:14px 16px calc(16px + env(safe-area-inset-bottom));overflow-y:auto;display:flex;flex-direction:column;gap:10px}
.p-item{background:#0f172a;border:1px solid #334155;border-radius:12px;padding:13px 15px;display:flex;align-items:center;justify-content:space-between;gap:10px}
.p-info{flex:1;min-width:0;cursor:pointer}
.p-title{font-weight:600;font-size:15.5px;color:#f8fafc;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.p-sub{font-size:13px;color:#94a3b8;margin-top:3px}
.p-acts{display:flex;gap:8px;flex-shrink:0}
.p-btn{background:#334155;color:#fff;border:none;border-radius:8px;padding:7px 11px;font-size:13px;cursor:pointer}
.p-btn.del{background:#991b1b}
.new-btn{background:#9a5b13;color:#fef3c7;border:1px solid #d97706;border-radius:12px;padding:14px;font-weight:700;font-size:15.5px;cursor:pointer;text-align:center;flex-shrink:0}
.td-item{background:#0f172a;border:1px solid #334155;border-radius:12px;padding:11px 12px;display:flex;align-items:center;gap:10px;cursor:pointer;font-variant-numeric:tabular-nums}
.td-item.today{background:#2a1808;border-color:#d97706}
.td-chk{font-size:19px;line-height:1;flex-shrink:0}
.td-prefix{width:96px;flex-shrink:0;font-size:15px;font-weight:600;color:#fbbf24;white-space:nowrap}
.td-item.today .td-prefix{color:#fde68a}
.td-title{flex:1;min-width:0;font-size:15px;font-weight:600;color:#f8fafc;word-break:break-word}
.td-edit{background:transparent;border:1px solid #475569;color:#cbd5e1;border-radius:8px;padding:4px 8px;font-size:13px;cursor:pointer;flex-shrink:0}
.td-item.done{opacity:.45;text-decoration:line-through}
html.is-pc,html.is-pc body{background:#f1f5f9 !important;color:#0f172a !important}
html.is-pc .app-shell{background:#ffffff !important;border-left:1px solid #e2e8f0;border-right:1px solid #e2e8f0}
html.is-pc .tabs-wrap,html.is-pc .bar,html.is-pc .act-bar,html.is-pc .inp{background:#f8fafc !important;border-color:#e2e8f0 !important}
html.is-pc #chat{background:#ffffff !important}
html.is-pc .tab,html.is-pc .ico-btn,html.is-pc input[type=text]{background:#ffffff !important;color:#0f172a !important;border-color:#cbd5e1 !important}
html.is-pc .tab.active{background:#9a5b13 !important;color:#fef3c7 !important;border-color:#d97706 !important}
html.is-pc .tab.add,html.is-pc .chip{background:#e2e8f0 !important;color:#0f172a !important}
html.is-pc .chip.ok{background:#9a5b13 !important;color:#fef3c7 !important}
html.is-pc .chip.danger{background:#dc2626 !important;color:#ffffff !important}
html.is-pc .u{background:#fef3c7 !important;color:#78350f !important;border-color:#f59e0b !important}
html.is-pc .b{background:#f1f5f9 !important;color:#0f172a !important;border-color:#e2e8f0 !important}
html.is-pc .modal{background:#ffffff !important;color:#0f172a !important;border-color:#cbd5e1 !important}
html.is-pc .modal-hd,html.is-pc .td-add-box{background:#f8fafc !important;border-color:#e2e8f0 !important}
html.is-pc .p-item,html.is-pc .td-item{background:#f8fafc !important;border-color:#cbd5e1 !important}
html.is-pc .p-title,html.is-pc .td-title{color:#0f172a !important}
html.is-pc .td-item.today{background:#fffbeb !important;border-color:#d97706 !important}
html.is-pc .td-prefix{color:#b45309 !important}
html.is-pc .td-item.today .td-prefix{color:#9a5b13 !important}
html.is-pc .td-edit{border-color:#cbd5e1 !important;color:#334155 !important}
</style></head>
"""
# === [PART 6B/9] END ===


# === [PART 6C/9] START ===
# 【功能備註】網頁主體HTML結構（頂部導航、聊天區、內嵌To-Do、可折疊Stat與自訂Tag抽屜及底部操作列）及HTML_HEAD拼合（C段）
HTML_BODY = """<body><div class="app-shell">
<div class="tabs-wrap">
  <div class="tabs-row" id="fixedTabs"></div>
  <div class="tabs-row" id="projTabs"></div>
</div>
<div id="chat"></div>
<div id="todoView" style="display:none;flex:1;min-height:0;flex-direction:column;overflow:hidden">
  <div class="modal-hd"><span id="todoHdTitle">📌 To-Do</span></div>
  <div class="td-add-box">
    <input type="text" id="tdInp" placeholder="To do..." onkeydown="if(event.key==='Enter')addTodoInModal()">
    <button class="send" id="tdAddBtn" onclick="addTodoInModal()">➕ 新增</button>
  </div>
  <div class="modal-bd" id="todoList">⏳ 載入中...</div>
</div>
<div class="sum-drawer" id="chips"></div>
<div class="sum-drawer" id="tagDrawer" style="overflow-x:auto;-webkit-overflow-scrolling:touch"></div>
<div class="act-bar top-bd" id="actBar">
  <label class="ico-btn" title="直接影相">📸<input type="file" id="cam" accept="image/*" capture="environment" hidden onchange="handleCam(this)"></label>
  <label class="ico-btn" title="從相冊選擇">🖼️<span class="badge" id="imgBadge">0</span><input type="file" id="imgs" accept="image/*" multiple hidden onchange="updateImgBadge()"></label>
  <div class="act-btns" id="actBtns"></div>
</div>
<div class="inp" id="inpBar">
  <input type="text" id="txt" placeholder="輸入訊息或紀錄..." onkeydown="if(event.key==='Enter')sendMsg()">
  <button class="send" id="sendBtn" onclick="sendMsg()">發送</button>
</div>
</div>
<div class="modal-bg" id="projModal" onclick="if(event.target===this)closeModal()">
  <div class="modal">
    <div class="modal-hd"><span>📂 所有專案管理</span><button class="p-btn" onclick="closeModal()">✕</button></div>
    <div class="modal-bd" id="projList"></div>
  </div>
</div>
<div class="modal-bg" id="tagModal" onclick="if(event.target===this)closeTagModal()">
  <div class="modal">
    <div class="modal-hd"><span>🏷️ 自訂快捷 Tag 管理</span><button class="p-btn" onclick="closeTagModal()">✕</button></div>
    <div class="modal-bd" id="tagList"></div>
  </div>
</div>
"""

HTML_HEAD = HTML_CSS_BASE + HTML_CSS_MODAL_PC + HTML_BODY
# === [PART 6C/9] END ===






# === [PART 7A/9] START ===
# 【功能備註】前端核心引擎（A段：獨立完整閉合script、點擊氣泡靜音複製、Record本地最後10條對話記憶、即時跳秒計時）
HTML_JS_1A = """<script>
let pin = localStorage.getItem("butler_pin") || "";
let projects = {}, curId = "record", isSending = false;
let closedTabs = JSON.parse(localStorage.getItem("butler_closed_tabs") || "[]");

function getProj(id){ return Object.prototype.hasOwnProperty.call(projects, id) ? Reflect.get(projects, id) : null; }

function saveRecordLocal(msgs){
  try {
    localStorage.setItem("butler_record_recent", JSON.stringify((msgs || []).slice(-10)));
  } catch(e) {}
}

function copyTextSilent(txt, onDone){
  if(!txt) return;
  if(navigator.clipboard && navigator.clipboard.writeText){
    navigator.clipboard.writeText(txt).then(() => { if(onDone) onDone(); }).catch(() => {
      let ta = document.createElement("textarea");
      ta.value = txt; document.body.appendChild(ta); ta.select();
      document.execCommand("copy"); document.body.removeChild(ta);
      if(onDone) onDone();
    });
  } else {
    let ta = document.createElement("textarea");
    ta.value = txt; document.body.appendChild(ta); ta.select();
    document.execCommand("copy"); document.body.removeChild(ta);
    if(onDone) onDone();
  }
}

function startTicker(el, prefix){
  let sec = 0;
  el.innerText = prefix + " (0s)";
  let iv = setInterval(() => {
    sec += 1;
    el.innerText = prefix + " (" + sec + "s)";
  }, 1000);
  return () => clearInterval(iv);
}

function addMsg(t, cls){
  let c = document.getElementById("chat"), d = document.createElement("div");
  d.className = "msg " + cls;
  d.style.cursor = "pointer";
  d.title = "輕點複製內容";
  let body = document.createElement("div");
  body.innerText = t;
  let tm = document.createElement("div");
  tm.style.cssText = "font-size:10.5px;opacity:0.65;text-align:right;margin-top:4px";
  let origTime = new Date().toTimeString().slice(0, 5);
  tm.innerText = origTime;
  d.onclick = () => {
    let sel = window.getSelection ? window.getSelection().toString() : "";
    if(sel) return;
    copyTextSilent(body.innerText, () => {
      tm.innerText = "✅ 已複製";
      tm.style.opacity = "1";
      setTimeout(() => { tm.innerText = origTime; tm.style.opacity = "0.65"; }, 1200);
    });
  };
  d.appendChild(body); d.appendChild(tm);
  c.appendChild(d); c.scrollTop = c.scrollHeight;
  return body;
}

function updateImgBadge(){
  let n = document.getElementById("imgs").files.length;
  let b = document.getElementById("imgBadge");
  b.innerText = n;
  b.style.display = n > 0 ? "inline-block" : "none";
}

function compressImage(file, maxDim = 1280, quality = 0.82){
  return new Promise((resolve) => {
    let reader = new FileReader();
    reader.onload = (e) => {
      let img = new Image();
      img.onload = () => {
        let w = img.width, h = img.height;
        if(w > maxDim || h > maxDim){
          if(w > h){ h = Math.round(h * maxDim / w); w = maxDim; }
          else { w = Math.round(w * maxDim / h); h = maxDim; }
        }
        let canvas = document.createElement("canvas");
        canvas.width = w; canvas.height = h;
        let ctx = canvas.getContext("2d");
        ctx.drawImage(img, 0, 0, w, h);
        resolve(canvas.toDataURL("image/jpeg", quality));
      };
      img.onerror = () => resolve(e.target.result);
      img.src = e.target.result;
    };
    reader.readAsDataURL(file);
  });
}

async function handleCam(inp){
  if(!inp.files || !inp.files.length) return;
  let b64 = await compressImage(inp.files[0]);
  inp.value = "";
  await sendPayload(document.getElementById("txt").value.trim(), [b64]);
}

async function quick(cmd){ await sendPayload(cmd, []); }

async function sendMsg(){
  let inp = document.getElementById("txt"), fileInp = document.getElementById("imgs");
  let t = inp.value.trim(), files = Array.from(fileInp.files || []);
  if(!t && !files.length) return;
  let b64s = [];
  for(let f of files) b64s.push(await compressImage(f));
  fileInp.value = ""; updateImgBadge();
  await sendPayload(t, b64s);
}

async function sendPayload(t, b64s){
  if(isSending) return;
  let p = getProj(curId);
  if(!p) return;
  if(!t && !b64s.length) return;
  isSending = true;
  document.getElementById("sendBtn").disabled = true;
  document.getElementById("txt").value = "";
  let uShow = t || ("📷 [已傳送 " + b64s.length + " 張圖片]");
  addMsg(uShow, "u");
  p.msgs = p.msgs || [];
  p.msgs.push({role: "u", text: uShow});
  if(p.id === "record") saveRecordLocal(p.msgs);
  let waitBubble = addMsg("⏳ 處理中...", "b");
  let stopTick = startTicker(waitBubble, "⏳ 處理中...");
  let ctrl = new AbortController();
  let timer = setTimeout(() => ctrl.abort(), 55000);
  try {
    let r = await fetch("/api/chat", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      signal: ctrl.signal,
      body: JSON.stringify({pin: pin, text: t, imgs: b64s, proj: {id: p.id, name: p.name, mode: p.mode, persona: p.persona}})
    });
    let d = await r.json();
    stopTick();
    let rep = d.reply || "⚠️ 無回應";
    waitBubble.innerText = rep;
    p.msgs.push({role: "b", text: rep});
    if(p.id === "record") saveRecordLocal(p.msgs);
  } catch(e) {
    stopTick();
    waitBubble.innerText = e.name === "AbortError" ? "⚠️ 回應超過 55 秒，請再試一次。" : ("⚠️ 網絡錯誤：" + e.message);
  } finally {
    clearTimeout(timer);
    isSending = false;
    document.getElementById("sendBtn").disabled = false;
    let c = document.getElementById("chat");
    c.scrollTop = c.scrollHeight;
  }
}
"""
# === [PART 7A/9] END ===








# === [PART 7B/9] START ===
# 【功能備註】前端核心引擎（B段：雲端數據同步、分頁渲染、內建專案管理彈窗與建立/改名/刪除邏輯）
HTML_JS_1B = """
function closeModal(){
  let m = document.getElementById("projModal");
  if(m) m.style.display = "none";
}

async function createNewProject(){
  let name = prompt("請輸入新專案名稱：");
  if(!name || !name.trim()) return;
  let persona = prompt("請輸入專屬角色設定或指令（可留空）：") || "";
  let newProj = {id: "proj_" + Date.now(), name: name.trim(), mode: "custom", persona: persona.trim(), msgs: []};
  try {
    let r = await fetch("/api/new_proj", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: pin, proj: newProj})
    });
    let d = await r.json();
    if(!r.ok || !d.ok) throw new Error(d.error || "建立失敗");
    projects[newProj.id] = newProj;
    closedTabs = closedTabs.filter(x => x !== newProj.id);
    localStorage.setItem("butler_closed_tabs", JSON.stringify(closedTabs));
    curId = newProj.id;
    closeModal(); renderTabs(); renderChat();
  } catch(e) {
    alert("❌ 建立失敗：" + e.message);
  }
}

async function renameProject(pid, oldName){
  let newName = prompt("請輸入新的專案名稱：", oldName);
  if(!newName || !newName.trim() || newName.trim() === oldName) return;
  try {
    let r = await fetch("/api/rename_proj", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: pin, id: pid, name: newName.trim()})
    });
    let d = await r.json();
    if(!r.ok || !d.ok) throw new Error(d.error || "改名失敗");
    if(projects[pid]) projects[pid].name = newName.trim();
    renderTabs();
    if(curId === pid) renderChat();
    openProjectManager();
  } catch(e) {
    alert("❌ 改名失敗：" + e.message);
  }
}

function openProjectManager(){
  let m = document.getElementById("projModal");
  let list = document.getElementById("projList");
  if(!m || !list){ createNewProject(); return; }
  list.innerHTML = "";

  let newBtn = document.createElement("button");
  newBtn.className = "new-btn";
  newBtn.innerText = "➕ 建立新專案 (New Project)";
  newBtn.onclick = createNewProject;
  list.appendChild(newBtn);

  let customs = Object.values(projects).filter(p => !["record", "advisor", "ocr"].includes(p.id));
  if(!customs.length){
    let empty = document.createElement("div");
    empty.style.cssText = "text-align:center;color:#94a3b8;font-size:13px;padding:12px 0";
    empty.innerText = "目前尚未建立自訂專案";
    list.appendChild(empty);
  } else {
    customs.forEach(p => {
      let item = document.createElement("div");
      item.className = "p-item";
      let info = document.createElement("div");
      info.className = "p-info";
      info.onclick = () => {
        closedTabs = closedTabs.filter(x => x !== p.id);
        localStorage.setItem("butler_closed_tabs", JSON.stringify(closedTabs));
        curId = p.id; closeModal(); renderTabs(); renderChat();
      };
      let title = document.createElement("div");
      title.className = "p-title";
      title.innerText = p.name + (closedTabs.includes(p.id) ? "（已收起）" : "");
      let sub = document.createElement("div");
      sub.className = "p-sub";
      sub.innerText = p.persona || "一般自訂對話專案";
      info.appendChild(title); info.appendChild(sub);

      let acts = document.createElement("div");
      acts.className = "p-acts";
      let renBtn = document.createElement("button");
      renBtn.className = "p-btn";
      renBtn.innerText = "改名";
      renBtn.onclick = () => renameProject(p.id, p.name);
      let delBtn = document.createElement("button");
      delBtn.className = "p-btn del";
      delBtn.innerText = "刪除";
      delBtn.onclick = async () => { curId = p.id; await clearCurrentProject(); openProjectManager(); };
      acts.appendChild(renBtn); acts.appendChild(delBtn);
      item.appendChild(info); item.appendChild(acts);
      list.appendChild(item);
    });
  }
  m.style.display = "flex";
}
"""
# === [PART 7B/9] END ===




# === [PART 7C/9] START ===
# 【功能備註】前端核心引擎（C段：專案關閉/刪除、雲端同步載入、頂列四掣切換與合併Tools工作台入口）
HTML_JS_1C = """
async function closeCurrentProject(){
  let p = getProj(curId);
  if(!p || ["record", "advisor", "ocr", "todo"].includes(p.id)) return;
  if(!closedTabs.includes(p.id)){
    closedTabs.push(p.id);
    localStorage.setItem("butler_closed_tabs", JSON.stringify(closedTabs));
  }
  curId = "record";
  renderTabs(); renderChat();
}

async function clearCurrentProject(){
  let p = getProj(curId);
  if(!p || ["record", "advisor", "ocr", "todo"].includes(p.id)) return;
  let ok = true;
  try { ok = confirm("⚠️ 確定要徹底刪除專案「" + p.name + "」及其所有雲端對話紀錄嗎？此操作無法還原！"); } catch(e) { ok = true; }
  if(!ok) return;
  try {
    let r = await fetch("/api/delete_proj", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: pin, id: p.id})
    });
    let d = await r.json();
    if(!r.ok || !d.ok) throw new Error(d.error || "刪除失敗");
    closedTabs = closedTabs.filter(x => x !== p.id);
    localStorage.setItem("butler_closed_tabs", JSON.stringify(closedTabs));
    delete projects[p.id];
    curId = "record";
    renderTabs(); renderChat();
  } catch(e) {
    alert("❌ 刪除失敗：" + e.message);
  }
}

async function loadAll(keepCur = false){
  let chatBox = document.getElementById("chat");
  if(chatBox) chatBox.innerHTML = "";
  let loadBubble = addMsg("⏳ 正在連線並同步雲端數據...", "b");
  let stopLoadTick = startTicker(loadBubble, "⏳ 正在連線並同步雲端數據...");
  let ctrl = new AbortController();
  let timer = setTimeout(() => ctrl.abort(), 25000);
  try {
    let r = await fetch("/api/dash?pin=" + encodeURIComponent(pin), {signal: ctrl.signal, cache: "no-store"});
    clearTimeout(timer);
    stopLoadTick();
    if(r.status === 401){
      localStorage.removeItem("butler_pin");
      let inputPin = prompt("請輸入專屬 PIN 密碼：");
      if(inputPin){ pin = inputPin.trim(); localStorage.setItem("butler_pin", pin); return loadAll(keepCur); }
      loadBubble.innerText = "🔒 需要輸入正確 PIN 密碼才能存取，請重新整理頁面。";
      return;
    }
    let d = await r.json();
    if(!r.ok) throw new Error(d.error || ("HTTP " + r.status));
    projects = d.projects || {};
    if(projects.record){
      try {
        let savedRec = JSON.parse(localStorage.getItem("butler_record_recent") || "[]");
        if(Array.isArray(savedRec) && savedRec.length) projects.record.msgs = savedRec.slice(-10);
      } catch(e) {}
    }
    if(!keepCur || (curId !== "todo" && !getProj(curId))) curId = "record";
    renderTabs(); renderChat(); loadCloudTags();
  } catch(e) {
    clearTimeout(timer);
    stopLoadTick();
    let reason = e.name === "AbortError" ? "連線超過 25 秒（後端或 Google Sheets 喚醒中）" : e.message;
    loadBubble.innerText = "⚠️ 載入失敗：" + reason;
    let bar = document.getElementById("chips"), actBar = document.getElementById("actBar");
    if(bar){ bar.style.display = "flex"; bar.innerHTML = ""; bar.appendChild(makeChip("🔄 重連", () => loadAll(false), "ok")); }
    if(actBar) actBar.classList.remove("top-bd");
  }
}

function renderTabs(){
  let fixedBox = document.getElementById("fixedTabs");
  let projBox = document.getElementById("projTabs");
  fixedBox.innerHTML = "";
  projBox.innerHTML = "";
  const shortLabels = {record: "📝 Record", advisor: "💬 Chat", ocr: "🖼️ To Txt"};
  ["record", "advisor", "ocr"].forEach(fid => {
    let fp = getProj(fid);
    if(fp){
      let b = document.createElement("button");
      b.className = "tab" + (fp.id === curId ? " active" : "");
      b.innerText = shortLabels[fp.id] || fp.name;
      b.onclick = () => { curId = fp.id; renderTabs(); renderChat(); };
      fixedBox.appendChild(b);
    }
  });
  let tdTab = document.createElement("button");
  tdTab.className = "tab" + (curId === "todo" ? " active" : "");
  tdTab.innerText = "📌 To-Do";
  tdTab.onclick = () => { curId = "todo"; renderTabs(); renderChat(); };
  fixedBox.appendChild(tdTab);

  let add = document.createElement("button");
  add.className = "tab add";
  add.innerText = "➕ Project";
  add.onclick = openProjectManager;
  projBox.appendChild(add);
  let customProjs = Object.values(projects).filter(p => !["record", "advisor", "ocr"].includes(p.id) && !closedTabs.includes(p.id));
  customProjs.forEach(p => {
    let b = document.createElement("button");
    b.className = "tab" + (p.id === curId ? " active" : "");
    b.innerText = p.name;
    b.onclick = () => { curId = p.id; renderTabs(); renderChat(); };
    projBox.appendChild(b);
  });
}

function makeChip(label, onclickFn, extraClass){
  let btn = document.createElement("button");
  btn.className = "chip" + (extraClass ? " " + extraClass : "");
  btn.innerText = label;
  btn.onclick = (e) => onclickFn(e.currentTarget);
  return btn;
}

function toggleSummaryDrawer(){
  let bar = document.getElementById("chips"), actBar = document.getElementById("actBar");
  let isOpen = bar.style.display === "flex";
  bar.style.display = isOpen ? "none" : "flex";
  if(actBar) actBar.classList.toggle("top-bd", isOpen);
}

function runSummary(cmd){
  let bar = document.getElementById("chips"), actBar = document.getElementById("actBar");
  bar.style.display = "none";
  if(actBar) actBar.classList.add("top-bd");
  quick(cmd);
}

function renderChat(){
  let c = document.getElementById("chat"), tdView = document.getElementById("todoView");
  let bar = document.getElementById("chips"), td = document.getElementById("tagDrawer"), actBar = document.getElementById("actBar"), actBtns = document.getElementById("actBtns"), inpBar = document.getElementById("inpBar");
  bar.style.display = "none";
  if(td) td.style.display = "none";
  if(curId === "todo"){
    c.style.display = "none";
    actBar.style.display = "none";
    if(inpBar) inpBar.style.display = "none";
    tdView.style.display = "flex";
    openTodoModal();
    return;
  }
  tdView.style.display = "none";
  c.style.display = "flex";
  actBar.style.display = "flex";
  actBar.classList.add("top-bd");
  if(inpBar) inpBar.style.display = "flex";

  let p = getProj(curId) || getProj("record");
  if(!p) return;
  c.innerHTML = ""; bar.innerHTML = ""; actBtns.innerHTML = "";
  let welcome = "";
  if(p.id === "record") welcome = "👋 Record 模式";
  else if(p.id === "ocr") welcome = "🖼️ To Txt 極速模式";
  else if(p.id === "advisor") welcome = "💬 請講！";
  else welcome = "💬 專案「" + p.name + "」" + (p.persona ? "（" + p.persona + "）" : "") + " 有咩幫到你";

  addMsg(welcome, "b");
  (p.msgs || []).forEach(m => addMsg(m.text, m.role));

  if(p.id === "record"){
    renderTagDrawer();
    actBtns.appendChild(makeChip("🧰 Tools", toggleTagDrawer, ""));
    actBtns.appendChild(makeChip("📋 Copy", copyLastBotMsg, ""));
    actBtns.appendChild(makeChip("✅ OK", () => quick("ok"), "ok"));
    actBtns.appendChild(makeChip("🗑️ Del", () => quick("取消"), ""));
  } else if(p.id === "ocr"){
    actBtns.appendChild(makeChip("📋 Copy", copyLastBotMsg, "ok"));
    actBtns.appendChild(makeChip("🧹 清空", () => { p.msgs = []; renderChat(); }, ""));
  } else if(p.id === "advisor"){
    actBtns.appendChild(makeChip("📋 Copy", copyLastBotMsg, ""));
  } else {
    actBtns.appendChild(makeChip("📋 Copy", copyLastBotMsg, ""));
    actBtns.appendChild(makeChip("📁 Close", closeCurrentProject, ""));
    actBtns.appendChild(makeChip("🗑️ Clear", clearCurrentProject, "danger"));
    actBtns.appendChild(makeChip("📝 總結", () => quick("總結我哋剛才傾嘅重點"), ""));
  }
}

function copyLastBotMsg(btn){
  let p = getProj(curId);
  if(!p || !p.msgs) return;
  let bots = p.msgs.filter(m => m.role === "b");
  if(!bots.length) return;
  let lastTxt = bots[bots.length - 1].text;
  let origLabel = btn ? btn.innerText : "";
  copyTextSilent(lastTxt, () => {
    if(btn){ btn.innerText = "✅ 已複製！"; setTimeout(() => { btn.innerText = origLabel; }, 1500); }
  });
}
"""
# === [PART 7C/9] END ===





# === [PART 7D/9] START ===
# 【功能備註】前端核心引擎（D1段：由獨立模組 todo_module 與 tag_module 注入前端引擎）
from todo_module import TODO_JS
from tag_module import TAG_JS
HTML_JS_1D1 = TODO_JS + "\n" + TAG_JS
# === [PART 7D/9] END ===





# === [PART 7E/9] START ===
# 【功能備註】前端核心引擎（E段：To-Do雲端載入與新增、啟動loadAll及Script閉合拼裝）
HTML_JS_1E = """
async function openTodoModal(){
  let box = document.getElementById("todoList"), hd = document.getElementById("todoHdTitle");
  let now = new Date();
  if(hd) hd.innerText = "📌 To-Do " + now.getFullYear() + "-" + (now.getMonth() + 1) + "-" + now.getDate();
  box.innerHTML = "⏳ 載入中...";
  try {
    let r = await fetch("/api/todos?pin=" + encodeURIComponent(pin || ""));
    let d = await r.json();
    renderTodoItems(d.todos || []);
  } catch(e) { box.innerHTML = "⚠️ 載入失敗：" + e.message; }
}
async function addTodoInModal(){
  let inp = document.getElementById("tdInp"), btn = document.getElementById("tdAddBtn"), val = inp.value.trim();
  if(!val || btn.disabled) return;
  btn.disabled = true; let sec = 0; btn.innerText = "⏳ 0s";
  let iv = setInterval(() => { sec++; btn.innerText = "⏳ " + sec + "s"; }, 1000);
  try {
    let r = await fetch("/api/todo_add", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: pin, text: val})
    });
    let d = await r.json();
    clearInterval(iv); btn.disabled = false; btn.innerText = "➕ 新增";
    if(!r.ok || d.error) throw new Error(d.error || "新增失敗");
    inp.value = "";
    renderTodoItems(d.todos || []);
  } catch(e) { clearInterval(iv); btn.disabled = false; btn.innerText = "➕ 新增"; alert("⚠️ " + e.message); }
}

loadAll(false);
</script>
</body>
</html>
"""

HTML_JS_1 = HTML_JS_1A + HTML_JS_1B + HTML_JS_1C + HTML_JS_1D1 + HTML_JS_1E
HTML_APP = HTML_HEAD + HTML_JS_1
# === [PART 7E/9] END ===




# === [PART 8A/9] START ===
# 【功能備註】PNG圖示生成（五角星與純白啟動底圖）與PIN驗證（A段）
def build_blank_png():
    import zlib, struct
    w, h = 192, 192
    raw = bytearray()
    for _ in range(h):
        raw.append(0)
        raw.extend(b"\xff\xff\xff\xff" * w)
    def chunk(tag, data):
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xffffffff)
    ihdr = struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b"")

def build_genie_png():
    import zlib, struct, math
    w, h, cx, cy = 192, 192, 96.0, 96.0
    pts = [(cx + (54.0 if i % 2 == 0 else 25.0) * math.cos(math.radians(-90 + i * 36)), cy + (54.0 if i % 2 == 0 else 25.0) * math.sin(math.radians(-90 + i * 36))) for i in range(10)]
    segs = [(pts[i][0], pts[i][1], pts[(i + 1) % 10][0], pts[(i + 1) % 10][1]) for i in range(10)]
    rays = [(cx + 46.0 * math.cos(math.radians(-54 + k * 72)), cy + 46.0 * math.sin(math.radians(-54 + k * 72)), cx + 72.0 * math.cos(math.radians(-54 + k * 72)), cy + 72.0 * math.sin(math.radians(-54 + k * 72))) for k in range(5)]

    def seg_dist(px, py, x1, y1, x2, y2):
        dx, dy = x2 - x1, y2 - y1
        l2 = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2)) if l2 > 0 else 0.0
        return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))

    raw = bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            r_acc, g_acc, b_acc = 0, 0, 0
            for sy in (0.25, 0.75):
                for sx in (0.25, 0.75):
                    px, py = x + sx, y + sy
                    if min(seg_dist(px, py, *s) for s in segs) <= 5.2 or min(seg_dist(px, py, *ry) for ry in rays) <= 4.6:
                        r_acc += 217; g_acc += 119; b_acc += 6
                    else:
                        r_acc += 255; g_acc += 251; b_acc += 235
            raw.extend((r_acc // 4, g_acc // 4, b_acc // 4, 255))

    def chunk(tag, data):
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xffffffff)
    ihdr = struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b"")

def check_pin(req_pin):
    expected = os.environ.get("APP_PIN", "").strip()
    return (not expected) or (str(req_pin or "").strip() == expected)
# === [PART 8A/9] END ===





# === [PART 8B/9] START ===
# 【功能備註】PWA純白啟動Manifest、首頁與掛載獨立To-Do及Tag模組藍圖（B段）
from todo_module import todo_bp
from tag_module import tag_bp
app.register_blueprint(todo_bp)
app.register_blueprint(tag_bp)

@app.route("/icon.png")
def genie_icon():
    from flask import Response
    return Response(build_genie_png(), mimetype="image/png")

@app.route("/blank.png")
def genie_blank():
    from flask import Response
    return Response(build_blank_png(), mimetype="image/png")

@app.route("/manifest.json")
def genie_manifest():
    return jsonify({
        "name": "Genie",
        "short_name": "Genie",
        "start_url": "/app",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": "#ffffff",
        "icons": [
            {"src": "/blank.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/blank.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}
        ]
    })

@app.route("/")
@app.route("/app")
def index():
    return HTML_APP

@app.route("/api/dash")
def api_dash():
    if not check_pin(request.args.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        return jsonify({"projects": load_cloud_projects()})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
# === [PART 8B/9] END ===






# === [PART 9/9] START ===
# 【功能備註】雲端專案管理路由（新建/改名/刪除）、對話主路由與伺服器啟動入口
@app.route("/api/new_proj", methods=["POST"])
def api_new_proj():
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    proj = data.get("proj") or {}
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong"))
    ts_str = hk_now.strftime("%Y-%m-%d %H:%M")
    try:
        save_chat_turn(proj.get("id", ""), proj.get("name", ""), proj.get("persona", ""), "sys", "created", ts_str)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/rename_proj", methods=["POST"])
def api_rename_proj():
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        rename_cloud_project(data.get("id", ""), data.get("name", ""))
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/delete_proj", methods=["POST"])
def api_delete_proj():
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        delete_cloud_project(data.get("id", ""))
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/chat", methods=["POST"])
def api_chat():
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        rep = process_message("default_user", data.get("text", ""), data.get("imgs", []), data.get("proj"))
        return jsonify({"reply": rep})
    except Exception as e:
        return jsonify({"reply": f"⚠️ 系統錯誤：{str(e)}"})

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
# === [PART 9/9] END ===
