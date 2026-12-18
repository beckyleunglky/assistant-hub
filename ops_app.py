# === [PART 1/6] START ===
# 功能：開端設定、GAS 試算表（含20秒TTL快取、寫入失效與上限30條）與共用 Google Calendar 讀寫引擎
import os, re, json, time, threading, itertools, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import pytz, requests
from google import genai
from google.genai import types
from flask import Blueprint, request, jsonify, render_template_string
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

GROQ_API_KEY = os.environ.get("GROQ_API_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
GAS_WEBAPP_URL = os.environ.get("OPS_GAS_URL")
APP_PIN = os.environ.get("OPS_PIN", "5678")

ops_bp = Blueprint("ops_bp", __name__)
WRITE_LOCK = threading.Lock()
PENDING_ACTIONS = {}
CACHE_TTL = 20.0
CACHE_LOCK = threading.Lock()
SHEET_CACHE = {}

def invalidate_sheet_cache(sheet=None):
    with CACHE_LOCK:
        if sheet is None:
            SHEET_CACHE.clear()
        else:
            SHEET_CACHE.pop(str(sheet).strip(), None)

def col(row, idx):
    return next(itertools.islice(row, idx, idx + 1), "")

def norm_date(val):
    s = str(val).strip()
    if "T" in s and s.endswith("Z"):
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00")) + timedelta(hours=8)
            return dt.strftime("%Y-%m-%d")
        except Exception:
            pass
    m = re.search(r"(\d{4})[-/\s](\d{1,2})[-/\s](\d{1,2})", s)
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else s

def norm_dt_str(val):
    s = str(val).strip()
    m_iso = re.match(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})", s)
    if m_iso:
        dt = datetime.strptime(f"{m_iso.group(1)} {m_iso.group(2)}", "%Y-%m-%d %H:%M:%S") + timedelta(hours=8)
        return dt.strftime("%Y-%m-%d %H:%M")
    m = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:\s+(\d{1,2}):(\d{1,2}))?", s)
    if m:
        hh = int(m.group(4)) if m.group(4) else 23
        mm = int(m.group(5)) if m.group(5) else 59
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d} {hh:02d}:{mm:02d}"
    return s

def parse_num(val):
    m = re.search(r"[-+]?[\d.]+", str(val))
    return float(m.group()) if m else 0.0

def fetch_sheet(name):
    key = str(name).strip()
    now = time.monotonic()
    with CACHE_LOCK:
        cached = SHEET_CACHE.get(key)
        if cached and (now - cached[0]) < CACHE_TTL:
            return name, list(cached[1])
    try:
        params = {"action": "get_cal"} if name == "Calendar" else {"sheet": name}
        r = requests.get(GAS_WEBAPP_URL, params=params, timeout=12)
        if r.status_code == 200:
            d = r.json()
            if name == "Calendar":
                rows = d.get("events", []) if isinstance(d, dict) else []
            elif isinstance(d, list):
                rows = d
            elif isinstance(d, dict):
                rows = d.get("values") or d.get("data") or []
            else:
                rows = []
            with CACHE_LOCK:
                SHEET_CACHE[key] = (time.monotonic(), list(rows))
            return name, list(rows)
    except Exception:
        pass
    return name, []

def read_all_sheets():
    sheets = ["Maintenance", "Purchasing", "Inventory", "ops_logs", "Calendar", "TO-DO"]
    with ThreadPoolExecutor(max_workers=6) as ex:
        return dict(ex.map(fetch_sheet, sheets))

def write_rows(sheet, rows):
    with WRITE_LOCK:
        try:
            if not rows: return True
            invalidate_sheet_cache(sheet)
            res = requests.post(GAS_WEBAPP_URL, json={"action": "append", "sheet": sheet, "rows": rows}, timeout=15)
            invalidate_sheet_cache(sheet)
            return res.status_code == 200
        except Exception:
            return False

def exec_cal_action(payload):
    with WRITE_LOCK:
        try:
            invalidate_sheet_cache("Calendar")
            res = requests.post(GAS_WEBAPP_URL, json=payload, timeout=15)
            invalidate_sheet_cache("Calendar")
            d = res.json() if res.status_code == 200 else {}
            if d.get("ok"): return True, ""
            return False, d.get("error") or f"HTTP {res.status_code}"
        except Exception as ex:
            return False, str(ex)

def push_ops_log(role, txt, ts_str, note="chat"):
    clean_txt = str(txt).strip()[:1500]
    invalidate_sheet_cache("ops_logs")
    threading.Thread(target=write_rows, args=("ops_logs", [[role, clean_txt, ts_str, note]]), daemon=True).start()

def get_recent_ops_chat(logs_rows):
    valid = []
    for r in reversed(logs_rows or []):
        if not isinstance(r, list) or len(r) < 2: continue
        if str(col(r, 3)).strip() == "clear": break
        role = "用戶" if str(col(r, 0)).strip() == "u" else "秘書"
        valid.append(f"{role}: {str(col(r, 1)).strip()}")
        if len(valid) >= 12: break
    return "\n".join(reversed(valid))
# === [PART 1/6] END ===










# === [PART 1B/6] START ===
# 功能：Inventory 6欄[日期,項目,位置,數量,單位,總數]最新結餘計算、入庫/出庫/更新庫存寫入與像素級對齊格式化引擎
def _disp_width(s):
    return sum(2 if ord(ch) > 127 else 1 for ch in str(s))

def _pad_right(s, target_w):
    cur = _disp_width(s)
    diff = max(0, target_w - cur)
    return str(s) + ("\u3000" * (diff // 2)) + (" " * (diff % 2))

def get_inventory_state(inv_rows=None):
    if inv_rows is None:
        _, inv_rows = fetch_sheet("Inventory")
    state = {}
    for r in (inv_rows or []):
        if not isinstance(r, list) or len(r) < 2:
            continue
        d_raw, item = str(col(r, 0)).strip(), str(col(r, 1)).strip()
        if d_raw.startswith("日期") or item.startswith("項目") or not item:
            continue
        d_s = norm_date(d_raw)
        loc = str(col(r, 2)).strip()
        qty_v = parse_num(col(r, 3))
        unit = str(col(r, 4)).strip()
        tot_raw = str(col(r, 5)).strip()
        cur = state.get(item, {"date": "", "loc": "", "qty": 0.0, "unit": ""})
        if d_s:
            cur["date"] = d_s
        if loc:
            cur["loc"] = loc
        if unit:
            cur["unit"] = unit
        if tot_raw != "":
            cur["qty"] = round(parse_num(tot_raw), 2)
        else:
            cur["qty"] = round(cur["qty"] + qty_v, 2)
        state[item] = cur
    return state

def format_inventory_list(inv_rows=None):
    state = get_inventory_state(inv_rows)
    if not state:
        return "📦 目前 Inventory 尚無任何庫存紀錄。"
    rows_info = []
    for item, info in state.items():
        q_s = f"{int(info['qty'])}" if info["qty"] == int(info["qty"]) else f"{info['qty']:g}"
        qu_s = f"{q_s}{info['unit']}"
        d_disp = info["date"]
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", d_disp)
        if m:
            d_disp = f"{int(m.group(1))}年{int(m.group(2))}月{int(m.group(3))}日"
        rows_info.append((item, qu_s, info["loc"], d_disp))
    max_item_w = max(_disp_width(x[0]) for x in rows_info) + 2
    max_qu_w = max(_disp_width(x[1]) for x in rows_info)
    lines = []
    for item, qu_s, loc, d_disp in rows_info:
        col1 = _pad_right(item, max_item_w) + (" " * max(0, max_qu_w - _disp_width(qu_s))) + qu_s
        seg = [col1]
        if loc:
            seg.append(loc)
        if d_disp:
            seg.append(d_disp)
        lines.append(" | ".join(seg))
    return "\n".join(lines)

def apply_inventory_ops(inv_ops, cur_date):
    if not inv_ops:
        return True
    state = get_inventory_state()
    rows_to_write = []
    for op in inv_ops:
        item = str(op.get("item", "")).strip()
        if not item:
            continue
        mode = str(op.get("mode", "add")).strip()
        val = parse_num(op.get("qty", 0))
        unit = str(op.get("unit", "")).strip()
        loc = str(op.get("loc", "")).strip()
        prev = state.get(item, {"qty": 0.0, "unit": "", "loc": ""})
        use_unit = unit or prev["unit"]
        use_loc = loc or prev["loc"]
        if mode == "set":
            new_tot = round(val, 2)
            diff = round(new_tot - prev["qty"], 2)
        elif mode == "sub":
            diff = -abs(round(val, 2))
            new_tot = round(prev["qty"] + diff, 2)
        else:
            diff = abs(round(val, 2))
            new_tot = round(prev["qty"] + diff, 2)
        state[item] = {"qty": new_tot, "unit": use_unit, "loc": use_loc, "date": cur_date}
        diff_s = int(diff) if diff == int(diff) else diff
        tot_s = int(new_tot) if new_tot == int(new_tot) else new_tot
        rows_to_write.append([cur_date, item, use_loc, diff_s, use_unit, tot_s])
    return write_rows("Inventory", rows_to_write)
# === [PART 1B/6] END ===






# === [PART 1C/6] START ===
# 功能：OPS 試算表 #列號 區間查詢（如 Maintenance #40-#50）與已入表紀錄雙向語序精準修改/刪除引擎
OPS_ALIASES = {
    "maintenance": "Maintenance", "維修": "Maintenance",
    "purchasing": "Purchasing", "採購": "Purchasing",
    "inventory": "Inventory", "庫存": "Inventory", "存貨": "Inventory",
}

def _resolve_ops_sheet(raw_name):
    return OPS_ALIASES.get(str(raw_name or "").strip().lower(), "")

def write_rows_with_tag(sheet, rows):
    if not rows:
        return True, ""
    _, existing = fetch_sheet(sheet)
    start_r = len(existing or []) + 1
    ok = write_rows(sheet, rows)
    if not ok:
        return False, ""
    end_r = start_r + len(rows) - 1
    tag = f"{sheet} #{start_r}" if len(rows) == 1 else f"{sheet} #{start_r}-#{end_r}"
    return True, tag

def _gas_ops_row(sheet_title, payload):
    with WRITE_LOCK:
        try:
            invalidate_sheet_cache(sheet_title)
            body = {"sheet": sheet_title}
            body.update(payload)
            res = requests.post(GAS_WEBAPP_URL, json=body, timeout=15)
            invalidate_sheet_cache(sheet_title)
            d = res.json() if res.status_code == 200 else {}
            if d.get("ok"):
                return True, ""
            return False, d.get("error") or f"HTTP {res.status_code}"
        except Exception as ex:
            return False, str(ex)

def handle_ops_range_query(history, clean_txt):
    kw_rep = handle_ops_keyword_search(history, clean_txt)
    if kw_rep is not None:
        return kw_rep
    low = clean_txt.strip().lower()
    if low in ("查紀錄", "最近紀錄", "查編號"):
        out = ["📑 最近已入表紀錄（可用 `改 分頁 #列號 內容` 修改）："]
        for s_title in ("Maintenance", "Purchasing", "Inventory"):
            rows = history.get(s_title) or []
            start_i = max(2, len(rows) - 2)
            for idx in range(start_i, len(rows) + 1):
                r = rows[idx - 1]
                if isinstance(r, list) and any(str(x).strip() for x in r):
                    disp = _fmt_ops_line(s_title, idx, r, show_sheet=True)
                    out.append(disp)
        return "\n".join(out) if len(out) > 1 else "📭 目前尚無已入表紀錄。"

    m = re.match(r"^(maintenance|purchasing|inventory|維修|採購|庫存|存貨)\s*#?(\d+)(?:\s*[-~至到]\s*#?(\d+))?\s*\Z", low)
    if not m:
        return None
    s_title = _resolve_ops_sheet(m.group(1))
    r1, r2 = int(m.group(2)), int(m.group(3) or m.group(2))
    if r1 > r2:
        r1, r2 = r2, r1
    r2 = min(r2, r1 + 49)
    rows = history.get(s_title) or []
    if r1 < 1 or r1 > len(rows):
        return f"⚠️ {s_title} 目前共有 {len(rows)} 列，找不到 #{r1}。"
    end_idx = min(r2, len(rows))
    lines = [f"📑 {s_title} #{r1}" + (f"-#{end_idx}" if end_idx > r1 else "") + "："]
    for idx in range(r1, end_idx + 1):
        lines.append(_fmt_ops_line(s_title, idx, rows[idx - 1], show_sheet=False))
    return "\n".join(lines)

def handle_ops_edit_or_delete(history, clean_txt):
    txt_s = clean_txt.strip()
    m = re.match(r"^(刪|刪除|del|delete|改|修改|update)\s*(maintenance|purchasing|inventory|維修|採購|庫存|存貨)\s*#?(\d+)\s*(.*)", txt_s, flags=re.I | re.S)
    if m:
        op, raw_sh, row_s, edit_spec = m.group(1).lower(), m.group(2), m.group(3), (m.group(4) or "").strip()
    else:
        m2 = re.match(r"^(maintenance|purchasing|inventory|維修|採購|庫存|存貨)\s*#?(\d+)\s*(刪|刪除|del|delete|改|修改|update)\s*(.*)", txt_s, flags=re.I | re.S)
        if not m2:
            return None
        raw_sh, row_s, op, edit_spec = m2.group(1), m2.group(2), m2.group(3).lower(), (m2.group(4) or "").strip()

    s_title, row_idx = _resolve_ops_sheet(raw_sh), int(row_s)
    rows = history.get(s_title) or []
    if row_idx < 2 or row_idx > len(rows):
        return f"⚠️ {s_title} 第 #{row_idx} 列不存在或為標題列（有效範圍 #2–#{len(rows)}）。"
    old_row = [norm_date(col(rows[row_idx - 1], 0))] + [str(x).strip() for x in rows[row_idx - 1][1:]]

    if op in ("刪", "刪除", "del", "delete"):
        ok, err = _gas_ops_row(s_title, {"action": "delete", "row_index": row_idx})
        return f"🗑️ 已從 {s_title} 刪除 #{row_idx}（原內容：{' | '.join(old_row)}）！" if ok else f"⚠️ 刪除失敗：{err}"

    if not edit_spec:
        return f"⚠️ 請在 #{row_idx} 後面寫明要修改的內容，例如：`改 {s_title} #{row_idx} 費用 500`"

    sys_p = (
        f"你係 Google Sheets 單列精準修改器。分頁名稱：`{s_title}`，列號：`#{row_idx}`。\n"
        f"原始列資料（必須保持完全相同的欄位長度 {len(old_row)} 欄）：{json.dumps(old_row, ensure_ascii=False)}\n"
        f"用戶修改指令：{edit_spec}\n"
        "規則：只修改用戶要求更改的欄位，其餘欄位原封不動保留；若是 Purchasing 修改單價或數量，同步重算總金額；"
        '嚴格輸出純 JSON：{"new_row": ["欄1", "欄2", ...]}。'
    )
    try:
        res = call_ai(sys_p, "嚴格輸出純JSON", None, as_json=True)
        new_row = res.get("new_row")
        if not isinstance(new_row, list) or len(new_row) != len(old_row):
            return "⚠️ 解析修改欄位失敗，請寫更具體（例如「費用改為 500」或「項目改為 換燈管」）。"
        ok, err = _gas_ops_row(s_title, {"action": "update", "row_index": row_idx, "row": new_row})
        if not ok:
            return f"⚠️ 更新試算表失敗：{err}"
        return f"✅ 已更新 {s_title} #{row_idx}：\n• 原：{' | '.join(str(x) for x in old_row)}\n• 新：{' | '.join(str(x) for x in new_row)}"
    except Exception as ex:
        return f"⚠️ 修改失敗：{str(ex)}"
# === [PART 1C/6] END ===



# === [PART 1D/6] START ===
# 功能：OPS 零AI消耗關鍵字搜尋（查/找 分頁 關鍵字，最近30條）、$00.00金額格式化與全半形垂直對齊引擎
def _ops_vw(s):
    return sum(2 if ord(ch) > 127 else 1 for ch in str(s or ""))

def _ops_pad_r(s, w):
    txt = str(s or "")
    return txt + " " * max(0, w - _ops_vw(txt))

def _fmt_ops_line(s_title, idx, r, show_sheet=False):
    prefix = f"{s_title} #{idx}" if show_sheet else f"#{idx}"
    d_str = norm_date(col(r, 0))
    if s_title == "Maintenance" and len(r) >= 5:
        dept, item, loc = str(col(r, 1)).strip(), str(col(r, 2)).strip(), str(col(r, 3)).strip()
        fee_s = f"${parse_num(col(r, 4)):,.2f}"
        who = str(col(r, 5)).strip()
        parts = [prefix, d_str, dept, item] + ([loc] if loc else []) + [fee_s] + ([who] if who else [])
        return " | ".join(parts)
    if s_title == "Purchasing" and len(r) >= 6:
        dept, item = str(col(r, 1)).strip(), str(col(r, 2)).strip()
        qty_s = f"{parse_num(col(r, 3)):g}"
        up_s = f"${parse_num(col(r, 4)):,.2f}"
        tot_s = f"${parse_num(col(r, 5)):,.2f}"
        return " | ".join([prefix, d_str, dept, item, qty_s, up_s, tot_s])
    vals = [d_str] + [str(x).strip() for x in r[1:] if str(x).strip()]
    return f"{prefix} | " + " | ".join(vals)

def handle_ops_keyword_search(history, clean_txt):
    m_kw = re.match(r"^(?:查|找)\s*(?:(maintenance|purchasing|inventory|維修|採購|庫存|存貨)\s+)?(.+)", clean_txt.strip(), flags=re.I | re.S)
    if not m_kw or re.match(r"^(?:紀錄|編號)\Z", m_kw.group(2).strip()):
        return None
    s_raw = m_kw.group(1) or ""
    kw_raw = m_kw.group(2).strip()
    kws = [k.lower() for k in re.split(r"\s+", kw_raw) if k]
    target_sheets = (_resolve_ops_sheet(s_raw),) if s_raw else ("Maintenance", "Purchasing", "Inventory")
    hits = list()
    money_sum = 0.0
    for s_title in target_sheets:
        rows = history.get(s_title) or []
        for idx in range(len(rows), 1, -1):
            r = rows[idx - 1]
            if not isinstance(r, list):
                continue
            disp_r = [norm_date(col(r, 0))] + [str(x).strip() for x in r[1:]]
            row_str = " | ".join(disp_r)
            if all(k in row_str.lower() for k in kws):
                hits.append((s_title, idx, r))
                if s_title == "Maintenance" and len(r) >= 5:
                    money_sum += parse_num(col(r, 4))
                elif s_title == "Purchasing" and len(r) >= 6:
                    money_sum += parse_num(col(r, 5))
                if len(hits) >= 30:
                    break
        if len(hits) >= 30:
            break

    scope_lbl = s_raw if s_raw else "全部分頁"
    if not hits:
        return f"🔍 在「{scope_lbl}」找不到與「{kw_raw}」相關的紀錄。"

    show_sh = not bool(s_raw)
    if s_raw and _resolve_ops_sheet(s_raw) == "Purchasing":
        rows_fmt = [(f"#{idx}", norm_date(col(r, 0)), str(col(r, 1)).strip(), str(col(r, 2)).strip(), f"{parse_num(col(r, 3)):g}", f"${parse_num(col(r, 4)):,.2f}", f"${parse_num(col(r, 5)):,.2f}") for _, idx, r in hits]
        w0 = max(_ops_vw(x[0]) for x in rows_fmt)
        w2 = max(_ops_vw(x[2]) for x in rows_fmt)
        w3 = max(_ops_vw(x[3]) for x in rows_fmt)
        w4 = max(_ops_vw(x[4]) for x in rows_fmt)
        w5 = max(_ops_vw(x[5]) for x in rows_fmt)
        w6 = max(_ops_vw(x[6]) for x in rows_fmt)
        lines = [f"{_ops_pad_r(x[0], w0)} | {x[1]} | {_ops_pad_r(x[2], w2)} | {_ops_pad_r(x[3], w3)} | {x[4].rjust(w4)} | {x[5].rjust(w5)} | {x[6].rjust(w6)}" for x in rows_fmt]
    else:
        lines = [_fmt_ops_line(st, idx, r, show_sheet=show_sh) for st, idx, r in hits]

    header = f"🔍「{scope_lbl}」搜尋「{kw_raw}」最近 {len(hits)} 條紀錄"
    if not s_raw or _resolve_ops_sheet(s_raw) in ("Maintenance", "Purchasing"):
        header += f"（合計：${money_sum:,.2f}）"
    return header + "：\n" + "\n".join(lines)
# === [PART 1D/6] END ===



# === [PART 2A/6] START ===
# 功能：過去365日明細修剪、關鍵字搜尋與本月統計（千分位逗號、$00.00兩位小數與金額右對齊格式）
def get_all_history_trimmed(history, cur_date):
    try:
        cutoff = (datetime.strptime(cur_date, "%Y-%m-%d") - timedelta(days=365)).strftime("%Y-%m-%d")
    except Exception:
        cutoff = "2000-01-01"
    trimmed = {}
    for k in ["Maintenance", "Purchasing"]:
        valid = []
        for r in history.get(k, []):
            if not isinstance(r, list) or len(r) == 0: continue
            d_s = norm_date(col(r, 0))
            if re.match(r"^\d{4}-\d{2}-\d{2}$", d_s) and d_s >= cutoff:
                valid.append([d_s] + list(itertools.islice(r, 1, None)))
        trimmed[k] = list(itertools.islice(valid, 0, 300))
    return trimmed

def search_history_records(history, query_text):
    clean_q = re.sub(r"(幾時|邊日|幾號|日期|換過|維修過|買過|採購過|紀錄|記錄|的|嘅|呀|呢|[？?，,。.\s])", " ", query_text).strip().lower()
    tokens = [t for t in clean_q.split() if len(t) >= 2]
    if not tokens: return []
    matches = []
    for sheet_name in ["Maintenance", "Purchasing"]:
        for r in history.get(sheet_name, []):
            if not isinstance(r, list) or len(r) < 3: continue
            d_str = norm_date(col(r, 0))
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d_str): continue
            row_str = " | ".join(str(x).strip() for x in r).lower()
            if any(tok in row_str for tok in tokens):
                row_disp = [d_str] + list(itertools.islice(r, 1, None))
                matches.append(f"[{sheet_name}] " + " | ".join(str(x).strip() for x in row_disp))
    return list(itertools.islice(matches, 0, 30))

def fmt_money(val):
    return f"{float(val):,.2f}"

def compute_cf_stats(history, cur_date):
    cur_month = cur_date[:7]
    maint_month, maint_total, maint_by_dept = 0.0, 0.0, {}
    for r in history.get("Maintenance", []):
        if isinstance(r, list) and len(r) >= 5:
            d_str = norm_date(col(r, 0))
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d_str): continue
            dept = str(col(r, 1)).strip() or "其他"
            fee = parse_num(col(r, 4))
            maint_total += fee
            if d_str.startswith(cur_month):
                maint_month += fee
                cnt, amt = maint_by_dept.get(dept, (0, 0.0))
                maint_by_dept[dept] = (cnt + 1, amt + fee)

    purch_month, purch_total, purch_by_dept = 0.0, 0.0, {}
    for r in history.get("Purchasing", []):
        if isinstance(r, list) and len(r) >= 6:
            d_str = norm_date(col(r, 0))
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d_str): continue
            dept = str(col(r, 1)).strip() or "其他"
            amt = parse_num(col(r, 5))
            purch_total += amt
            if d_str.startswith(cur_month):
                purch_month += amt
                purch_by_dept[dept] = purch_by_dept.get(dept, 0.0) + amt

    tot_month = maint_month + purch_month
    top_strs = [fmt_money(maint_month), fmt_money(purch_month), fmt_money(tot_month)]
    w_top = max(len(s) for s in top_strs) + 1
    head_block = (
        f"維修 : \${top_strs[0].rjust(w_top)}\n"
        f"採購 : \${top_strs[1].rjust(w_top)}\n"
        f"---------------\n"
        f"合共 : \${top_strs[2].rjust(w_top)}"
    )

    if maint_by_dept:
        m_items = [(k, cnt, fmt_money(amt)) for k, (cnt, amt) in maint_by_dept.items()]
        wm_d = max(_disp_width(x[0]) for x in m_items) + 1
        wm_a = max(len(x[2]) for x in m_items) + 1
        m_lines = [f"{_pad_right(k, wm_d)}{cnt}次 共 \${s.rjust(wm_a)}" for k, cnt, s in m_items]
    else:
        m_lines = ["無紀錄"]

    if purch_by_dept:
        p_items = [(k, fmt_money(amt)) for k, amt in purch_by_dept.items()]
        wp_d = max(_disp_width(x[0]) for x in p_items) + 2
        wp_a = max(len(x[1]) for x in p_items) + 1
        p_lines = [f"{_pad_right(k, wp_d)}\${s.rjust(wp_a)}" for k, s in p_items]
    else:
        p_lines = ["無紀錄"]

    summary_txt = f"{head_block}\n\n**維修 :**\n" + "\n".join(m_lines) + "\n\n**採購 :**\n" + "\n".join(p_lines)
    return {"summary_txt": summary_txt, "maint_all_time": round(maint_total, 2), "purch_all_time": round(purch_total, 2)}
# === [PART 2A/6] END ===





# === [PART 2B/6] START ===
# 功能：未來7日共用Google Calendar日程格式化引擎
def format_upcoming_cal(events, cur_date):
    hk_tz = pytz.timezone("Asia/Hong_Kong")
    base_dt = datetime.strptime(cur_date, "%Y-%m-%d")
    end_dt = base_dt + timedelta(days=7)
    grouped = {}
    for ev in (events or []):
        try:
            st = datetime.fromisoformat(ev.get("start", "").replace("Z", "+00:00")).astimezone(hk_tz)
            d_key = st.strftime("%Y-%m-%d")
            if cur_date <= d_key < end_dt.strftime("%Y-%m-%d"):
                title = ev.get("title", "").strip()
                if not ev.get("all_day"):
                    t_str = st.strftime("%H:%M")
                    title = f"{title.split(':', 1)[0]}: {t_str} {title.split(':', 1)[1].strip()}" if ":" in title else f"{t_str} {title}"
                grouped.setdefault(d_key, []).append(title)
        except Exception:
            continue
    if not grouped: return "📅 未來 7 日暫無已安排日程。"
    out = []
    for d_key in sorted(grouped.keys()):
        dt_obj = datetime.strptime(d_key, "%Y-%m-%d")
        header = f"{dt_obj.day} {dt_obj.strftime('%b (%a)')}"
        out.append(header + "\n" + "\n".join(grouped[d_key]))
    return "\n\n".join(out)
# === [PART 2B/6] END ===






# === [PART 3/5] START ===
# 功能：零硬編碼動態模型抓取（過濾 preview/exp）與 Groq + google-genai 雙引擎呼叫
import base64

def get_live_groq_models(g_host, headers, need_vision):
    try:
        m_url = urllib.parse.urlunparse(("https", g_host, "/openai/v1/models", "", "", ""))
        mr = requests.get(m_url, headers=headers, timeout=10)
        if mr.status_code == 200:
            ids = [x.get("id", "") for x in mr.json().get("data", []) if x.get("id")]
            bad = ("whisper", "guard", "tts", "embed", "rerank", "orpheus", "preview", "exp")
            chat_ids = [m for m in ids if not any(b in m.lower() for b in bad)]
            if need_vision:
                vis = [m for m in chat_ids if any(k in m.lower() for k in ("vision", "scout", "maverick", "llava"))]
                return list(dict.fromkeys(vis + chat_ids))
            top = [m for m in chat_ids if any(k in m.lower() for k in ("70b", "llama-4", "qwen", "gpt-oss"))]
            return list(dict.fromkeys(top + chat_ids))
    except Exception:
        pass
    return []

def get_live_gemini_models(client):
    try:
        res = []
        for m in client.models.list():
            name = (m.name or "").replace("models/", "")
            low = name.lower()
            if "flash" in low and not any(b in low for b in ("preview", "exp", "image", "tts", "audio", "lite-001")):
                res.append(name)
        lite = [x for x in res if "lite" in x.lower()]
        std = [x for x in res if "lite" not in x.lower()]
        return list(dict.fromkeys(reversed(lite) + reversed(std)))
    except Exception:
        return []

def call_ai(prompt_text, sys_prompt, img_b64_list=None, as_json=True):
    errs = []
    if GROQ_API_KEY:
        g_host = "".join(["api", ".groq", ".com"])
        groq_url = urllib.parse.urlunparse(("https", g_host, "/openai/v1/chat/completions", "", "", ""))
        headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
        content = [{"type": "text", "text": prompt_text}]
        for item in (img_b64_list or []):
            content.append({"type": "image_url", "image_url": {"url": f"data:{item.get('mime','image/jpeg')};base64,{item.get('data','')}"}})
        for m_id in itertools.islice(get_live_groq_models(g_host, headers, bool(img_b64_list)), 0, 3):
            try:
                payload = {"model": m_id, "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": content if img_b64_list else prompt_text}], "temperature": 0.1}
                if as_json: payload["response_format"] = {"type": "json_object"}
                r = requests.post(groq_url, headers=headers, json=payload, timeout=20)
                if r.status_code == 200:
                    raw = r.json().get("choices", [{}])[0].get("message", {}).get("content", "")
                    if not as_json: return raw.strip()
                    s, e = raw.find("{"), raw.rfind("}")
                    if s != -1 and e > s: return json.loads(raw[s:e+1])
                else: errs.append(f"Groq({m_id}):{r.status_code}")
            except Exception as ex: errs.append(f"Groq:{str(ex)}")

    if GEMINI_API_KEY:
        client = genai.Client(api_key=GEMINI_API_KEY)
        parts = [prompt_text]
        for item in (img_b64_list or []):
            parts.append(types.Part.from_bytes(data=base64.b64decode(item.get("data", "")), mime_type=item.get("mime", "image/jpeg")))
        for m_id in itertools.islice(get_live_gemini_models(client), 0, 3):
            try:
                cfg = types.GenerateContentConfig(system_instruction=sys_prompt, temperature=0.1, response_mime_type="application/json" if as_json else "text/plain")
                resp = client.models.generate_content(model=m_id, contents=parts, config=cfg)
                txt = (resp.text or "").strip()
                if not as_json: return txt
                s, e = txt.find("{"), txt.rfind("}")
                if s != -1 and e > s: return json.loads(txt[s:e+1])
            except Exception as ex: errs.append(f"Gemini({m_id}):{str(ex)}")

    raise Exception("AI 服務繁忙 (" + ", ".join(errs) + ")")
# === [PART 3/5] END ===




# === [PART 4A/6] START ===
# 功能：CF_PROMPT 結構化指令（雙表6欄 + Inventory 6欄 + 日曆 + 編號預覽與#列號區間修改）
CF_PROMPT = """你係專業公司行政秘書（管理 CF record 資料庫、Inventory 庫存與共用 Google Calendar）。嚴格輸出純 JSON（不加任何多餘解釋文字）：
{"intent": "record 或 query", "missing": ["漏填必填欄名"], "writes": [{"sheet": "Maintenance 或 Purchasing", "rows": [["欄1", "欄2"]]}], "inv_ops": [{"mode": "add 或 sub 或 set", "item": "項目名稱", "qty": 數量純數字, "unit": "單位如條/盒/支/包/個", "loc": "位置(無填則留空字串)"}], "cal_ops": [{"action": "cal_add 或 cal_update", "id": "舊活動id(僅update填)", "delete": false, "title": "標題", "all_day": true, "start": "ISO時間如2026-12-01T15:00:00+08:00", "end": "ISO時間", "location": ""}], "reply": ""}
規則：
1. Maintenance 維修表（嚴格 6 欄）：日期(YYYY-MM-DD) | 維修部門 | 項目 | 位置 | 費用(純數字如 450 或 0) | 維修人（必填：維修部門、項目、費用、維修人；位置選填填 ""；免費填 0；日期預設今日）。
2. Purchasing 採購表（嚴格 6 欄）：日期(YYYY-MM-DD) | 部門 | 項目 | 數量(純數字) | 單價(純數字) | 總金額(純數字)（必填：部門、項目、數量，以及「單價」或「總金額」其中一項即可，絕不將單價或總金額單獨漏填列入 missing！若漏空單價，以 總金額÷數量 自動計出單價；若漏空總金額，以 數量×單價 自動計出總金額）。
   - 採購聯動入庫規則（極重要）：若採購輸入中有寫「入庫：入」（或明確說明要入庫），除寫入 Purchasing 外，必須同時在 inv_ops 加入一筆 {"mode": "add", "item": 項目, "qty": 數量, "unit": 單位(若有), "loc": 位置(若有)}；若「入庫：」留空、寫「否」或無提及入庫，inv_ops 必須為 []！
3. Inventory 庫存直接指令（inv_ops）：
   - 「入庫」（如「發熱線入庫 2條 13號」）：mode 填 "add"，qty 為正數 2，unit 填 "條"，loc 填 "13號"。
   - 「出庫」（如「發熱線出庫 1條」）：mode 填 "sub"，qty 為正數 1，unit 填 "條"，loc 填 ""。
   - 「更新庫存」（如「更新庫存 發熱線 5條 13號」）：mode 填 "set"，qty 為最新總數 5，unit 填 "條"，loc 填 "13號"。
4. 日程管理（cal_ops）：
   - 僅當用戶明確要求 mark 日曆、請假、預約師傅或更改/取消現有日曆活動時輸出 cal_add 或 cal_update。
5. 若 intent 為 query，核對歷史紀錄、現有庫存與未來日程，用專業簡潔廣東話回答（不要使用 ** 星號）。"""
# === [PART 4A/6] END ===



# === [PART 4B1/6] START ===
# 功能：OPS 採購自動補算單價/總金額、預覽格式化與確認/直出統計查詢攔截引擎
def _auto_calc_purchasing(writes):
    for w in writes:
        if w.get("sheet") != "Purchasing":
            continue
        for r in w.get("rows", []):
            if not isinstance(r, list) or len(r) < 6:
                continue
            q = parse_num(r[3])
            up_s, tot_s = str(r[4]).strip(), str(r[5]).strip()
            if q > 0 and up_s == "" and tot_s != "":
                val = round(parse_num(tot_s) / q, 2)
                r[4] = str(int(val) if val == int(val) else val)
            elif q > 0 and tot_s == "" and up_s != "":
                val = round(parse_num(up_s) * q, 2)
                r[5] = str(int(val) if val == int(val) else val)

def _fmt_ops_preview_row(sheet_name, r):
    vals = [str(x).strip() for x in r]
    if sheet_name == "Maintenance" and len(vals) >= 5:
        vals[4] = f"${parse_num(vals[4]):,.2f}"
    elif sheet_name == "Purchasing" and len(vals) >= 6:
        vals[3] = f"{parse_num(vals[3]):g}"
        vals[4] = f"${parse_num(vals[4]):,.2f}" if vals[4] != "" else ""
        vals[5] = f"${parse_num(vals[5]):,.2f}" if vals[5] != "" else ""
    return " | ".join(x for x in vals if x)

def process_message(user_id, text, img_b64_list=None, mode="chat"):
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong"))
    cur_date, cur_time = hk_now.strftime("%Y-%m-%d"), hk_now.strftime("%H:%M")
    ts_full = f"{cur_date} {cur_time}"
    clean_cmd = text.strip().lower()

    if clean_cmd in ["ok", "confirm", "確認", "好", "入表", "yes"]:
        pending = PENDING_ACTIONS.pop(user_id, None)
        if not pending: return "目前沒有待確認的公司紀錄、庫存或日程。"
        done_parts, ok_w = [], True
        for w in pending.get("writes", []):
            sh_n = w.get("sheet", "")
            if sh_n and w.get("rows"):
                ok_one, tag_one = write_rows_with_tag(sh_n, w.get("rows", []))
                if not ok_one: ok_w = False
                else: done_parts.append(f"寫入 {sh_n}（{tag_one}）" if tag_one else f"寫入 {sh_n}")
        inv_list = pending.get("inv_ops", [])
        ok_i = apply_inventory_ops(inv_list, cur_date)
        if ok_i and inv_list: done_parts.append("更新 Inventory 庫存")
        cal_list = pending.get("cal_ops", [])
        cal_res = [exec_cal_action(c) for c in cal_list]
        ok_c = all(x[0] for x in cal_res)
        err_c = "; ".join(x[1] for x in cal_res if not x[0])
        if ok_c and cal_list: done_parts.append("同步 Calendar 日曆")
        rep = f"✅ 已正式{' / '.join(done_parts) or '完成操作'}！" if (ok_w and ok_i and ok_c) else f"⚠️ 寫入失敗：{err_c or '試算表連線異常'}"
        push_ops_log("u", text, ts_full); push_ops_log("b", rep, ts_full)
        return rep

    if clean_cmd in ["取消", "cancel", "唔要", "放棄"]:
        PENDING_ACTIONS.pop(user_id, None)
        rep = "🗑️ 已取消該筆待確認操作。"
        push_ops_log("u", text, ts_full); push_ops_log("b", rep, ts_full)
        return rep

    history = read_all_sheets()
    range_rep = handle_ops_range_query(history, text)
    if range_rep is not None:
        push_ops_log("u", text, ts_full); push_ops_log("b", range_rep, ts_full)
        return range_rep

    edit_row_rep = handle_ops_edit_or_delete(history, text)
    if edit_row_rep is not None:
        push_ops_log("u", text, ts_full); push_ops_log("b", edit_row_rep, ts_full)
        return edit_row_rep

    stats = compute_cf_stats(history, cur_date)
    if clean_cmd in ["本月統計", "統計", "本月開支"]:
        rep = stats["summary_txt"]
        push_ops_log("u", text, ts_full); push_ops_log("b", rep, ts_full)
        return rep
    if clean_cmd in ["日程", "未來日程", "未來7日日程"]:
        rep = format_upcoming_cal(history.get("Calendar", []), cur_date)
        push_ops_log("u", text, ts_full); push_ops_log("b", rep, ts_full)
        return rep
    if clean_cmd in ["庫存", "inventory", "存貨"]:
        rep = format_inventory_list(history.get("Inventory"))
        push_ops_log("u", text, ts_full); push_ops_log("b", rep, ts_full)
        return rep
# === [PART 4B1/6] END ===




# === [PART 4B2/6] START ===
# 功能：AI 結構化解析、自動補算單價/總金額與編號預覽卡片生成
    inv_state = get_inventory_state(history.get("Inventory"))
    prev_pending = PENDING_ACTIONS.get(user_id)
    is_edit_pending = bool(prev_pending) and (
        any(k in clean_cmd for k in ("不", "唔", "no", "改", "刪", "除", "走"))
        or bool(re.match(r"^[1-9]\d*\s*", text.strip()))
    )
    edit_hint = (
        "【強制指令】：用戶正在修改「待確認上文」中的預覽（包含不/唔/no/改/刪或指定編號 1, 2...），"
        "請將 intent 設為 record，直接基於待確認上文刪改對應編號項目並完整保留其餘項目後輸出純 JSON。\n"
    ) if is_edit_pending else ""

    prompt = f"香港時間：{ts_full} ({hk_now.strftime('%A')})\n現有庫存狀態：{json.dumps(inv_state, ensure_ascii=False)}\n全表背景統計：{json.dumps(stats, ensure_ascii=False)}\n未來30日現有日程：{json.dumps(history.get('Calendar', []), ensure_ascii=False)}\n關鍵字搜尋命中紀錄：{json.dumps(search_history_records(history, text), ensure_ascii=False)}\n過去365日完整明細：{json.dumps(get_all_history_trimmed(history, cur_date), ensure_ascii=False)}\n最近對話上下文：\n{get_recent_ops_chat(history.get('ops_logs', []))}\n待確認上文：{json.dumps(prev_pending, ensure_ascii=False)}\n{edit_hint}用戶輸入：{text}"
    res = call_ai(prompt, CF_PROMPT, img_b64_list, as_json=True)
    writes, inv_ops, cal_ops = res.get("writes") or [], res.get("inv_ops") or [], res.get("cal_ops") or []
    _auto_calc_purchasing(writes)
    missing_list = [m for m in (res.get("missing") or []) if str(m).strip() not in ("單價", "總金額")]

    if res.get("intent") == "query" and not is_edit_pending:
        rep = res.get("reply") or "收到。"
    elif missing_list:
        PENDING_ACTIONS[user_id] = {"writes": writes, "inv_ops": inv_ops, "cal_ops": cal_ops}
        rep = f"⚠️ 請先補充以下資料再執行：{'、'.join(missing_list)}"
    elif writes or inv_ops or cal_ops:
        PENDING_ACTIONS[user_id] = {"writes": writes, "inv_ops": inv_ops, "cal_ops": cal_ops}
        pretty, idx = [], 1
        for w in writes:
            sh_n = w.get("sheet", "")
            for r in w.get("rows", []):
                pretty.append(f"{idx}. [{sh_n}] {_fmt_ops_preview_row(sh_n, r)}")
                idx += 1
        for iv in inv_ops:
            m_tag = {"add": "入庫", "sub": "出庫", "set": "更新庫存"}.get(iv.get("mode", "add"), "庫存")
            q_v = parse_num(iv.get("qty", 0))
            q_s = int(q_v) if q_v == int(q_v) else q_v
            u_s = str(iv.get("unit", "")).strip()
            l_s = f" | 位置:{iv.get('loc')}" if iv.get("loc") else ""
            pretty.append(f"{idx}. [Inventory-{m_tag}] {iv.get('item','')} | {q_s}{u_s}{l_s}")
            idx += 1
        for c in cal_ops:
            tag = "🗑️ 刪除日程" if c.get("delete") else ("🔄 更改日程" if c.get("action") == "cal_update" else "📅 新增日程")
            t_disp = c.get("start", "")[:10] if c.get("all_day") else c.get("start", "")[:16].replace("T", " ")
            pretty.append(f"{idx}. [{tag}] {t_disp} | {c.get('title','')}")
            idx += 1
        rep = "📋 預覽確認（按「✅ OK」執行，或輸入編號修改如 `改 1 費用 500`）：\n" + "\n".join(pretty)
    else:
        rep = res.get("reply") or "⚠️ 無法識別內容，請補充細節。"

    push_ops_log("u", text or "[相片]", ts_full); push_ops_log("b", rep, ts_full)
    return rep
# === [PART 4B2/6] END ===



# === [PART 5A/6] START ===
# 功能：前端 HTML 與 CSS（暖焦糖深色手機介面、PC淺色模式、動態雙行頂部工具列及Apple Touch Icon）
HTML_PART_A = """<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<meta name="theme-color" content="#ffffff">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<meta name="apple-mobile-web-app-title" content="Ops">
<link rel="apple-touch-icon" sizes="180x180" href="/ops/apple-touch-icon.png?v=4">
<link rel="icon" type="image/png" href="/ops/icon.png?v=4">
<link rel="manifest" href="/ops/manifest.json?v=4">
<script>if(window.matchMedia("(hover: hover) and (pointer: fine)").matches || navigator.maxTouchPoints===0){document.documentElement.classList.add("is-pc");}</script>
<title>Ops</title><style>
*{box-sizing:border-box;font-family:"Microsoft JhengHei UI","Microsoft JhengHei","PingFang HK",sans-serif}
html{margin:0;padding:0;width:100%;height:100%;height:-webkit-fill-available;overflow:hidden;background:#ffffff}
body{margin:0;padding:0;width:100%;height:100dvh;height:100%;min-height:-webkit-fill-available;overflow:hidden;font-family:"Microsoft JhengHei UI","Microsoft JhengHei","PingFang HK",sans-serif;background:#ffffff;color:#fafaf9;display:flex;justify-content:center}
.app-shell{width:100%;max-width:960px;height:100%;max-height:100dvh;background:#1c1917;display:flex;flex-direction:column;border-left:1px solid #44403c;border-right:1px solid #44403c;overflow:hidden}
.tabs-wrap{flex-shrink:0;width:100%;background:#292524;border-bottom:1px solid #44403c;padding:7px 8px;display:flex;flex-direction:column;gap:6px;z-index:10}
.tabs-row{display:flex;gap:5px;align-items:center;width:100%}
#fixedTabs .tab{flex:1;min-width:0;padding:0 4px;overflow:hidden;text-overflow:ellipsis}
.tab,.chip{height:34px;display:inline-flex;align-items:center;justify-content:center;padding:0 8px;border-radius:10px;font-size:12.5px;line-height:1;white-space:nowrap;cursor:pointer;transition:filter .15s}
.tab:hover,.chip:hover,.ico-btn:hover{filter:brightness(1.08)}
.tab{background:#1c1917;color:#d6d3d1;border:1px solid #44403c}
.tab.active{background:#c2410c !important;color:#ffedd5 !important;border:1px solid #ea580c !important;font-weight:600}
#chat{flex:1;min-height:0;width:100%;overflow-y:auto;overflow-x:hidden;-webkit-overflow-scrolling:touch;padding:12px;display:flex;flex-direction:column;gap:10px;background:#1c1917}
.msg{max-width:86%;padding:10px 14px;border-radius:12px;white-space:pre-wrap;line-height:1.5;font-size:15px;word-break:break-word;overflow-wrap:anywhere}
.u{align-self:flex-end;background:#9a3412;color:#ffedd5;border:1px solid #c2410c}.b{align-self:flex-start;background:#292524;color:#fafaf9;border:1px solid #44403c}
.sum-drawer{flex-shrink:0;width:100%;display:none;flex-wrap:nowrap;gap:4px;padding:6px 8px 2px;background:#292524;border-top:1px solid #44403c}
.act-bar{flex-shrink:0;width:100%;display:flex;flex-wrap:nowrap;gap:4px;padding:6px 8px 4px;background:#292524;align-items:center}
.act-bar.top-bd{border-top:1px solid #44403c}
.act-btns{flex:1;min-width:0;display:flex;gap:4px}
.chip{flex:1;min-width:0;padding:0 3px;background:#44403c;color:#fff;border:none;overflow:hidden;text-overflow:ellipsis;font-size:12px;font-weight:600}
.chip.danger{background:#991b1b;color:#fff}.chip.ok{background:#c2410c;color:#ffedd5;border:1px solid #ea580c}
.inp{flex-shrink:0;width:100%;display:flex;gap:6px;padding:4px 8px calc(10px + env(safe-area-inset-bottom));background:#292524;align-items:center}
.ico-btn{height:34px;padding:0 9px;font-size:16px;cursor:pointer;flex-shrink:0;position:relative;display:inline-flex;align-items:center;justify-content:center;background:#1c1917;border:1px solid #44403c;border-radius:10px;color:#fafaf9}
.badge{position:absolute;top:-5px;right:-4px;background:#ef4444;color:#fff;font-size:10px;font-weight:700;padding:1px 5px;border-radius:8px;display:none}
input[type=text]{flex:1;min-width:0;height:40px;padding:0 12px;border-radius:10px;border:1px solid #44403c;background:#1c1917;color:#fff;font-size:15px}
button.send{flex-shrink:0;height:40px;background:#c2410c;color:#ffedd5;border:1px solid #ea580c;padding:0 14px;border-radius:10px;font-size:14.5px;font-weight:600;cursor:pointer}
html.is-pc body{background:#f5f5f4;color:#1c1917}
html.is-pc .app-shell{background:#ffffff;border-left:1px solid #e7e5e4;border-right:1px solid #e7e5e4}
html.is-pc .tabs-wrap{background:#fafaf9;border-bottom:1px solid #e7e5e4}
html.is-pc .tab{background:#ffffff;color:#57534e;border:1px solid #d6d3d1}
html.is-pc .tab.active{background:#c2410c !important;color:#ffffff !important;border:1px solid #c2410c !important}
html.is-pc #chat{background:#ffffff}
html.is-pc .u{background:#ffedd5;color:#7c2d12;border:1px solid #fdba74}
html.is-pc .b{background:#fafaf9;color:#1c1917;border:1px solid #e7e5e4}
html.is-pc .sum-drawer,html.is-pc .act-bar,html.is-pc .inp{background:#fafaf9}
html.is-pc .sum-drawer,html.is-pc .act-bar.top-bd{border-top:1px solid #e7e5e4}
html.is-pc .chip{background:#e7e5e4;color:#292524}
html.is-pc .chip.danger{background:#dc2626;color:#ffffff}
html.is-pc .chip.ok{background:#c2410c;color:#ffffff;border:1px solid #c2410c}
html.is-pc .ico-btn{background:#ffffff;border:1px solid #d6d3d1;color:#292524}
html.is-pc input[type=text]{background:#ffffff;border:1px solid #d6d3d1;color:#1c1917}
html.is-pc button.send{background:#c2410c;color:#ffffff;border:1px solid #c2410c}
</style></head><body><div class="app-shell">
<div class="tabs-wrap">
  <div class="tabs-row" id="fixedTabs">
    <div class="tab active" id="tab_record" onclick="switchTab('record')">📝 Record</div>
    <div class="tab" id="tab_chat" onclick="switchTab('chat')">💬 Chat</div>
    <div class="tab" id="tab_todo" onclick="switchTab('todo')">✅ To-Do</div>
    <div class="tab" id="tab_tools" onclick="switchTab('tools')">🏷️ Tools</div>
  </div>
  <div class="tabs-row" id="subTabs" style="display:none;overflow-x:auto"></div>
</div>
<div id="chat"></div>
<div id="todoView" style="display:none;flex:1;min-height:0;overflow-y:auto;padding:12px"></div>
<div id="tagView" style="display:none;flex:1;min-height:0;overflow-y:auto;padding:12px"></div>
"""
# === [PART 5A/6] END ===



# === [PART 5B/6] START ===
# 功能：前端 JavaScript 核心邏輯（暖焦糖主題對話、圖片壓縮、分頁切換與預覽確認入表）
HTML_PART_B = """
<div class="sum-drawer" id="sumDrawer">
  <button class="chip ok" onclick="sendCmd('本月統計')">📊 本月統計</button>
  <button class="chip" onclick="sendCmd('日程')">📅 近期日程</button>
  <button class="chip" onclick="sendCmd('庫存總覽')">📦 庫存總覽</button>
</div>
<div class="act-bar top-bd" id="actBar">
  <button class="ico-btn" id="sumToggleBtn" onclick="toggleSumDrawer()" title="統計抽屜">▼</button>
  <div class="act-btns">
    <button class="chip ok" onclick="confirmPreview()">✅ 確認入庫</button>
    <button class="chip danger" onclick="cancelPreview()">✕ 取消</button>
    <button class="chip" onclick="sendCmd('查詢 Maintenance 5')">🔧 維修</button>
    <button class="chip" onclick="sendCmd('查詢 Purchasing 5')">🛒 採購</button>
  </div>
</div>
<div class="inp" id="inpBar">
  <input type="file" id="imgInput" accept="image/*" multiple style="display:none" onchange="handleImgs(this.files)">
  <button class="ico-btn" onclick="document.getElementById('imgInput').click()">📷<span class="badge" id="imgBadge"></span></button>
  <input type="text" id="t" placeholder="輸入維修、採購、庫存、排程或 #列號查詢..." onkeydown="if(event.key==='Enter')send()">
  <button class="send" onclick="send()">傳送</button>
</div>
</div>
<script>
const $=id=>document.getElementById(id);
let PIN=new URLSearchParams(location.search).get("pin")||localStorage.getItem("ops_pin")||"";
let curTab="record";
let msgs={record:[],chat:[]};
let todos=[];
let tags=[];
let pendingImgs=[];
let sumOpen=false;

function esc(s){return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");}
function saveState(){
  localStorage.setItem("ops_pin",PIN);
  try{localStorage.setItem("ops_msgs",JSON.stringify(msgs));}catch(e){}
}
try{const saved=JSON.parse(localStorage.getItem("ops_msgs")||"{}");if(saved.record)msgs=saved;}catch(e){}

function toggleSumDrawer(){
  sumOpen=!sumOpen;
  const drw=$("sumDrawer"), btn=$("sumToggleBtn");
  if(drw) drw.style.display=sumOpen?"flex":"none";
  if(btn) btn.textContent=sumOpen?"▲":"▼";
}

function switchTab(t){
  curTab=t;
  ["record","chat","todo","tools"].forEach(k=>{
    const el=$("tab_"+k);
    if(el) el.classList.toggle("active",k===t);
  });
  const isRec=(t==="record"), isChat=(t==="chat"), isTodo=(t==="todo"), isTools=(t==="tools");
  $("chat").style.display=(isRec||isChat)?"flex":"none";
  $("actBar").style.display=isRec?"flex":"none";
  $("sumDrawer").style.display=(isRec&&sumOpen)?"flex":"none";
  $("inpBar").style.display=(isRec||isChat)?"flex":"none";
  $("todoView").style.display=isTodo?"flex":"none";
  $("tagView").style.display=isTools?"flex":"none";
  if(isRec||isChat) renderMsgs();
  if(isTodo && typeof renderTodos==="function") renderTodos();
  if(isTools && typeof renderTags==="function") renderTags();
}

function renderMsgs(){
  const box=$("chat"); if(!box) return;
  box.innerHTML="";
  const list=msgs[curTab]||[];
  if(list.length===0){
    const d=document.createElement("div");
    d.className="msg b";
    d.textContent=(curTab==="record")
      ?"👋 歡迎使用 Ops 公司行政助手！可輸入維修通報、採購報價、庫存盤點、日曆排程或拍照單據。"
      :"💬 行政諮詢模式（不寫入試算表）。有任何營運、報價或合約問題歡迎發問。";
    box.appendChild(d);
    return;
  }
  list.forEach(m=>{
    const d=document.createElement("div");
    d.className="msg "+(m.r==="u"?"u":"b");
    d.textContent=m.t;
    box.appendChild(d);
  });
  box.scrollTop=box.scrollHeight;
}

function handleImgs(files){
  if(!files||!files.length) return;
  Array.from(files).forEach(f=>{
    const r=new FileReader();
    r.onload=e=>{
      const img=new Image();
      img.onload=()=>{
        const c=document.createElement("canvas");
        let w=img.width, h=img.height, max=1200;
        if(w>max||h>max){if(w>h){h=Math.round(h*max/w);w=max;}else{w=Math.round(w*max/h);h=max;}}
        c.width=w; c.height=h;
        c.getContext("2d").drawImage(img,0,0,w,h);
        pendingImgs.push(c.toDataURL("image/jpeg",0.82));
        updateImgBadge();
      };
      img.src=e.target.result;
    };
    r.readAsDataURL(f);
  });
  $("imgInput").value="";
}
function updateImgBadge(){
  const b=$("imgBadge");
  if(pendingImgs.length>0){b.style.display="inline-block";b.textContent=pendingImgs.length;}
  else{b.style.display="none";}
}

function sendCmd(c){ if(c) send(c); }
function confirmPreview(){ send("確認"); }
function cancelPreview(){ send("取消"); }

async function send(overrideText){
  const inp=$("t");
  const txt=(overrideText!==undefined?overrideText:inp.value).trim();
  const imgs=[...pendingImgs];
  if(!txt && imgs.length===0) return;
  if(!PIN){PIN=prompt("請輸入 Ops PIN 碼：")||"";if(!PIN)return;saveState();}
  if(overrideText===undefined) inp.value="";
  pendingImgs=[]; updateImgBadge();
  const target=curTab;
  if(!msgs[target]) msgs[target]=[];
  let disp=txt||(imgs.length>1?`[傳送 ${imgs.length} 張圖片]`:"[傳送圖片]");
  if(txt && imgs.length>0) disp+=` (+${imgs.length}圖)`;
  msgs[target].push({r:"u",t:disp});
  msgs[target].push({r:"b",t:"⏳ 處理中...",tmp:true});
  renderMsgs();
  try{
    const res=await fetch("/ops/api/chat",{
      method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({pin:PIN,text:txt,imgs:imgs,mode:target})
    });
    const d=await res.json();
    msgs[target]=msgs[target].filter(m=>!m.tmp);
    if(res.status===401){
      PIN="";saveState();
      msgs[target].push({r:"b",t:"❌ Ops PIN 碼錯誤，請重新發送並輸入正確 PIN。"});
    }else{
      msgs[target].push({r:"b",t:d.reply||"⚠️ 無回應"});
    }
    saveState(); renderMsgs();
  }catch(e){
    msgs[target]=msgs[target].filter(m=>!m.tmp);
    msgs[target].push({r:"b",t:"⚠️ 連線失敗："+e.message});
    renderMsgs();
  }
}
"""
# === [PART 5B/6] END ===

# === [PART 5C/6] START ===
# 功能：匯入共用 todo_module 與 tag_module 並啟動 Ops 前端
from todo_module import TODO_JS
from tag_module import OPS_TAG_JS

HTML_PART_C = TODO_JS + "\n" + OPS_TAG_JS + """
async function syncOpsTodos(){
  if(!PIN) return;
  try{
    const r=await fetch("/ops/api/cf_todos?pin="+encodeURIComponent(PIN));
    if(r.ok){const d=await r.json();if(Array.isArray(d.todos)){todos=d.todos;if(curTab==="todo"&&typeof renderTodos==="function")renderTodos();}}
  }catch(e){}
}
async function syncOpsTags(){
  if(!PIN) return;
  try{
    const r=await fetch("/ops/api/cf_tags?pin="+encodeURIComponent(PIN));
    if(r.ok){const d=await r.json();if(Array.isArray(d.tags)){tags=d.tags;if(curTab==="tools"&&typeof renderTags==="function")renderTags();}}
  }catch(e){}
}
function bootOps(){
  if(!PIN){PIN=prompt("請輸入 Ops PIN 碼：")||"";if(PIN)saveState();}
  renderMsgs();
  syncOpsTodos();
  syncOpsTags();
  if("serviceWorker" in navigator){navigator.serviceWorker.register("/ops/sw.js").catch(()=>{});}
}
bootOps();
</script></body></html>
"""

HTML_TEMPLATE = HTML_PART_A + HTML_PART_B + HTML_PART_C
# === [PART 5C/6] END ===





# === [PART 6/6] START ===
# 功能：Ops 暖焦糖 PNG 圖示生成、Android WebAPK Manifest、Service Worker 與對話主路由
import io
from flask import Response

def check_pin(req_pin):
    expected = str(APP_PIN or "").strip()
    return (not expected) or (str(req_pin or "").strip() == expected)

def build_ops_png():
    import zlib, struct
    w, h = 192, 192
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            # 暖焦糖底色 #fffbeb 與三層資料夾橫條 #d97706 / #f59e0b / #b45309
            if 42 <= x <= 150 and 46 <= y <= 72:
                raw.extend((217, 119, 6, 255))
            elif 42 <= x <= 150 and 83 <= y <= 109:
                raw.extend((245, 158, 11, 255))
            elif 42 <= x <= 150 and 120 <= y <= 146:
                raw.extend((180, 83, 9, 255))
            else:
                raw.extend((255, 251, 235, 255))
    def chunk(tag, data):
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xffffffff)
    ihdr = struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b"")

def _get_sized_ops_png(target_size):
    raw_png = build_ops_png()
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw_png)).convert("RGBA")
        if im.size != (target_size, target_size):
            im = im.resize((target_size, target_size), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return raw_png

@ops_bp.route("/")
@ops_bp.route("/app")
def ops_index_app():
    return Response(HTML_TEMPLATE, mimetype="text/html")

@ops_bp.route("/sw.js")
def ops_sw_js():
    sw_code = (
        "self.addEventListener('install', e => self.skipWaiting());\n"
        "self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));\n"
        "self.addEventListener('fetch', e => {});\n"
    )
    return Response(sw_code, mimetype="application/javascript", headers={"Cache-Control": "no-cache"})

@ops_bp.route("/manifest.json")
def ops_manifest_json():
    return jsonify({
        "id": "/ops/app",
        "name": "Ops 公司行政助手",
        "short_name": "Ops",
        "description": "Ops 公司維修、採購、庫存與日曆行政總管",
        "start_url": "/ops/app",
        "scope": "/ops/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#ffffff",
        "theme_color": "#c2410c",
        "icons": [
            {"src": "/ops/icon-192.png?v=6", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/ops/icon-192.png?v=6", "sizes": "192x192", "type": "image/png", "purpose": "maskable"},
            {"src": "/ops/icon-512.png?v=6", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/ops/icon-512.png?v=6", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}
        ]
    })

@ops_bp.route("/icon.png")
@ops_bp.route("/icon-192.png")
@ops_bp.route("/apple-touch-icon.png")
@ops_bp.route("/apple-touch-icon-precomposed.png")
@ops_bp.route("/favicon.ico")
def ops_icon_192():
    return Response(_get_sized_ops_png(192), mimetype="image/png", headers={"Cache-Control": "public, max-age=86400"})

@ops_bp.route("/icon-512.png")
def ops_icon_512():
    return Response(_get_sized_ops_png(512), mimetype="image/png", headers={"Cache-Control": "public, max-age=86400"})

@ops_bp.route("/api/chat", methods=["POST"])
def ops_api_chat():
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        rep = process_ops_message(data.get("text", ""), data.get("imgs", []), data.get("mode", "record"))
        return jsonify({"reply": rep})
    except Exception as e:
        return jsonify({"reply": f"⚠️ 系統錯誤：{str(e)}"})
# === [PART 6/6] END ===
