# === START: ops_app.py (第 1A 段 - 藍圖設定、PIN 驗證與引入四大共用模組) ===
import os
import json
import zlib
import struct
import traceback
from concurrent.futures import ThreadPoolExecutor
from flask import Blueprint, request, jsonify, redirect, Response
from shared_core import (
    ops_gas,
    get_hk_date_str,
    get_hk_iso_str,
)
from todo_module import (
    parse_todo_sheet,
    handle_todo_action,
    TODO_HTML_CARD,
    TODO_JS_LOGIC,
)
from notes_module import (
    parse_notes_sheet,
    handle_notes_action,
    NOTES_HTML_CARD,
    NOTES_JS_LOGIC,
)
from record_module import (
    calc_qty_unit_total,
    smart_parse_or_query,
    build_records_context,
    EDIT_MODAL_HTML,
    RECORD_JS_COMMON,
)
from cal_module import (
    fetch_cal_events,
    handle_cal_action,
    CAL_HTML_CARD,
    CAL_JS_LOGIC,
)
from inventory_module import (
    get_latest_inventory_summary,
    build_inventory_prompt_block,
    calc_next_inventory_rows,
    INVENTORY_JS_HELPER,
)

ops_bp = Blueprint("ops", __name__)

def _make_ops_png_192():
    w, h = 192, 192
    bg = (6, 78, 59, 255)
    fg = (16, 185, 129, 255)
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        in_y = 44 <= y <= 148
        for x in range(w):
            in_x = 44 <= x <= 148
            raw.extend(fg if (in_x and in_y) else bg)
    def chunk(tag, data):
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xffffffff)
    ihdr = struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")

def _check_ops_pin(req):
    expected_pin = os.environ.get("OPS_PIN", "").strip()
    if not expected_pin:
        return True
    provided_pin = req.headers.get("X-App-Pin", "").strip()
    if not provided_pin and req.is_json:
        body = req.get_json(silent=True) or {}
        provided_pin = str(body.get("pin", "")).strip()
    if not provided_pin:
        provided_pin = req.args.get("pin", "").strip()
    return provided_pin == expected_pin

def _safe_num(val, default=0):
    if val in (None, ""):
        return default
    try:
        s = str(val).replace("$", "").replace(",", "").strip()
        f = float(s)
        return int(f) if f.is_integer() else round(f, 2)
    except Exception:
        return default

def _rows_to_dicts(values, sheet_name):
    if not values or not isinstance(values, list) or len(values) < 2:
        return []
    headers = [str(h).strip() for h in values[0]]
    items = []
    for idx, row in enumerate(values[1:], start=2):
        if not isinstance(row, list):
            continue
        row_obj = {"row_id": f"{sheet_name}:{idx}", "_row_index": idx, "_sheet": sheet_name}
        for col_i, h in enumerate(headers):
            val = row[col_i] if col_i < len(row) else ""
            row_obj[h] = val
        items.append(row_obj)
    return items

def _build_ops_records(sheets):
    records = []

    for r in reversed(_rows_to_dicts(sheets.get("Maintenance", []), "Maintenance")):
        if not r.get("項目") and not r.get("日期"):
            continue
        d_str = str(r.get("日期") or "")[:10]
        dept_s = str(r.get("維修部門") or "")
        item_s = str(r.get("項目") or "")
        loc_s = str(r.get("位置") or "")
        fee_s = _safe_num(r.get("費用"), 0)
        person_s = str(r.get("維修人") or "")
        note_parts = [p for p in [loc_s, f"師傅:{person_s}" if person_s else ""] if p]
        records.append({
            "row_id": r["row_id"],
            "category": "maintenance",
            "cat_label": "🔧 維修",
            "date": d_str,
            "item": item_s,
            "amount": fee_s,
            "sub_cat": dept_s,
            "note": " · ".join(note_parts),
            "fields": {
                "date": d_str, "dept": dept_s, "item": item_s,
                "location": loc_s, "amount": fee_s, "person": person_s
            }
        })

    for r in reversed(_rows_to_dicts(sheets.get("Purchasing", []), "Purchasing")):
        if not r.get("項目") and not r.get("日期"):
            continue
        d_str = str(r.get("日期") or "")[:10]
        dept_s = str(r.get("部門") or "")
        item_s = str(r.get("項目") or "")
        qty_s = _safe_num(r.get("數量"), 1)
        unit_p = _safe_num(r.get("單價"), 0)
        tot_a = _safe_num(r.get("總金額"), unit_p)
        records.append({
            "row_id": r["row_id"],
            "category": "purchasing",
            "cat_label": "🛒 採購",
            "date": d_str,
            "item": item_s,
            "amount": tot_a,
            "sub_cat": dept_s,
            "note": f"數量:{qty_s} · 單價:${unit_p}",
            "fields": {
                "date": d_str, "dept": dept_s, "item": item_s,
                "qty": qty_s, "unit_price": unit_p, "amount": tot_a
            }
        })

    for r in reversed(_rows_to_dicts(sheets.get("Inventory", []), "Inventory")):
        if not r.get("項目"):
            continue
        d_str = str(r.get("日期") or "")[:10]
        item_s = str(r.get("項目") or "")
        loc_s = str(r.get("位置(選填)") or r.get("位置") or "")
        qty_s = _safe_num(r.get("數量"), 0)
        unit_s = str(r.get("單位") or "")
        tot_s = r.get("總數") if r.get("總數") != "" else ""
        note_txt = f"{qty_s}{unit_s}" + (f" (總數:{tot_s}{unit_s})" if tot_s != "" else "")
        records.append({
            "row_id": r["row_id"],
            "category": "inventory",
            "cat_label": "📦 庫存",
            "date": d_str,
            "item": item_s,
            "amount": 0,
            "sub_cat": loc_s or "庫存",
            "note": note_txt,
            "fields": {
                "date": d_str, "item": item_s, "location": loc_s,
                "qty": qty_s, "unit": unit_s, "total": tot_s
            }
        })

    records.sort(key=lambda x: str(x.get("date") or ""), reverse=True)
    return records
# === END: ops_app.py (第 1A 段 - 藍圖設定、PIN 驗證與引入庫存模組) ===



# === START: ops_app.py (第 1B 段 - SW、綠色 PNG 圖示、純粹 Ops Manifest 與 /api/dash 並行讀取路由) ===
@ops_bp.route("/")
def ops_root():
    return redirect("/ops/app")

@ops_bp.route("/sw.js")
def ops_sw():
    js = "self.addEventListener('install', e => self.skipWaiting()); self.addEventListener('activate', e => e.waitUntil(clients.claim())); self.addEventListener('fetch', e => {});"
    return Response(js, mimetype="application/javascript")

@ops_bp.route("/icon.png")
def ops_icon_png():
    return Response(_make_ops_png_192(), mimetype="image/png")

@ops_bp.route("/manifest.json")
def ops_manifest():
    manifest = {
        "name": "Ops",
        "short_name": "Ops",
        "start_url": "/ops/app",
        "scope": "/ops/",
        "display": "standalone",
        "background_color": "#064e3b",
        "theme_color": "#059669",
        "icons": [
            {"src": "/ops/icon.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/ops/icon.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}
        ]
    }
    return Response(json.dumps(manifest, ensure_ascii=False), mimetype="application/manifest+json")

@ops_bp.route("/api/auth", methods=["POST"])
def ops_auth():
    if _check_ops_pin(request):
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "PIN 碼錯誤"}), 401

@ops_bp.route("/api/dash", methods=["GET"])
def ops_dash():
    if not _check_ops_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    try:
        force = request.args.get("force") == "1"
        if force:
            ops_gas.clear_cache()

        if not ops_gas.url:
            return jsonify({"ok": False, "error": "Missing OPS_GAS_URL"}), 500

        target_sheets = ["Maintenance", "Purchasing", "Inventory", "to-do", "Tags", "notes"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_sheets = pool.submit(ops_gas.read_multi_sheets, target_sheets, not force)
            f_events = pool.submit(fetch_cal_events, ops_gas, 30, not force)
            sheets = f_sheets.result()
            events = f_events.result()

        records = _build_ops_records(sheets)
        inv_summary = get_latest_inventory_summary(sheets.get("Inventory", []), sub_col_name="位置(選填)")
        todos, todo_lists = parse_todo_sheet(sheets.get("to-do", []), "to-do")
        notes = parse_notes_sheet(sheets.get("notes", []), "notes")

        tags = []
        for tg in _rows_to_dicts(sheets.get("Tags", []), "Tags"):
            if tg.get("Tag名稱"):
                tags.append({
                    "id": tg.get("TagID") or "",
                    "name": tg.get("Tag名稱") or "",
                    "template": tg.get("預設欄位模板") or "",
                    "category": tg.get("分類") or ""
                })

        return jsonify({
            "ok": True,
            "records": records,
            "inventory_summary": inv_summary,
            "todos": todos,
            "todo_lists": todo_lists,
            "notes": notes,
            "events": events,
            "tags": tags
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "trace": traceback.format_exc()[-400:]}), 500
# === END: ops_app.py (第 1B 段 - SW、綠色 PNG 圖示、純粹 Ops Manifest 與 /api/dash 並行讀取路由) ===



# === START: ops_app.py (第 2 段 - Ops 維修採購庫存解析寫入查詢、編輯刪除、Tags、To-Do、Notes 與 Calendar API) ===
def _update_ops_row_by_id(row_id, new_cells):
    if not row_id or ":" not in str(row_id):
        return {"ok": False, "error": "Invalid row_id"}
    sheet_name, idx_str = str(row_id).split(":", 1)
    row_index = int(idx_str)
    values = ops_gas.read_sheet(sheet_name, use_cache=False)
    if not values or len(values) < row_index:
        return {"ok": False, "error": "Row not found"}
    cur = list(values[row_index - 1])
    for i, val in enumerate(new_cells):
        if val is None:
            continue
        if i < len(cur):
            cur[i] = val
        else:
            cur.append(val)
    return ops_gas.post_json({
        "sheet": sheet_name,
        "action": "update",
        "row_index": row_index,
        "row": cur
    })

@ops_bp.route("/api/parse", methods=["POST"])
def ops_parse():
    if not _check_ops_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    text = str(body.get("text", "")).strip()
    prefer = str(body.get("engine", "gemini")).strip().lower()
    if not text and not body.get("image_b64"):
        return jsonify({"ok": False, "error": "請輸入內容、問題或上傳圖片"}), 400

    schema_hint = (
        "3 類 Ops 新增紀錄格式：\n"
        "1) maintenance（維修紀錄）：{\"category\":\"maintenance\",\"date\":\"YYYY-MM-DD\",\"dept\":\"水吧|廚房|樓面|廳面|公司\",\"item\":\"維修項目\",\"location\":\"位置\",\"amount\":費用數字,\"person\":\"維修人\"}\n"
        "2) purchasing（採購紀錄，支援數量/單價/總金額任填兩項）：{\"category\":\"purchasing\",\"date\":\"YYYY-MM-DD\",\"dept\":\"水吧|廚房|樓面|公司\",\"item\":\"採購項目\",\"qty\":1,\"unit_price\":0,\"amount\":0}\n"
        "3) inventory（庫存紀錄，入庫正數、消耗負數）：{\"category\":\"inventory\",\"date\":\"YYYY-MM-DD\",\"item\":\"物品名稱\",\"location\":\"位置(選填)\",\"qty\":數量,\"unit\":\"單位(如條/個/盞/盒)\"}"
    )

    sheets = ops_gas.read_multi_sheets(["Maintenance", "Purchasing", "Inventory"], use_cache=False)
    records = _build_ops_records(sheets)
    inv_block = build_inventory_prompt_block(sheets.get("Inventory", []), sub_col_name="位置(選填)")
    rec_summary = build_records_context(records, query_text=text, limit=100)
    full_summary = (inv_block + "\n\n" + rec_summary).strip()

    out = smart_parse_or_query(
        text,
        schema_hint,
        full_summary,
        prefer=prefer,
        client_date=str(body.get("client_date") or ""),
        client_time=str(body.get("client_time") or ""),
        client_tz=str(body.get("client_tz") or ""),
        image_b64=str(body.get("image_b64") or ""),
        image_mime=str(body.get("image_mime") or "image/jpeg")
    )
    if not out.get("ok"):
        return jsonify(out), 500
    return jsonify(out)

@ops_bp.route("/api/record", methods=["POST"])
def ops_record():
    if not _check_ops_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    sub = body.get("sub_action")

    if sub == "delete_record":
        row_id = str(body.get("row_id") or "")
        if ":" not in row_id:
            return jsonify({"ok": False, "error": "Invalid row_id"}), 400
        sheet, idx_str = row_id.split(":", 1)
        res = ops_gas.post_json({"sheet": sheet, "action": "delete", "row_index": int(idx_str)})
        return jsonify({"ok": True, "res": res})

    if sub == "edit_record":
        row_id = str(body.get("row_id") or "")
        sheet = row_id.split(":", 1)[0] if ":" in row_id else ""
        f = body.get("fields") or {}
        if sheet == "Maintenance":
            res = _update_ops_row_by_id(row_id, [
                f.get("date", ""), f.get("dept", ""), f.get("item", ""),
                f.get("location", ""), f.get("amount", 0), f.get("person", "")
            ])
        elif sheet == "Purchasing":
            q_v, u_v, a_v = calc_qty_unit_total(f.get("qty", 1), f.get("unit_price", 0), f.get("amount", 0))
            res = _update_ops_row_by_id(row_id, [
                f.get("date", ""), f.get("dept", ""), f.get("item", ""), q_v, u_v, a_v
            ])
        elif sheet == "Inventory":
            res = _update_ops_row_by_id(row_id, [
                f.get("date", ""), f.get("item", ""), f.get("location", ""),
                f.get("qty", 0), f.get("unit", ""), f.get("total", "")
            ])
        else:
            return jsonify({"ok": False, "error": "未知工作表"}), 400
        return jsonify({"ok": True, "res": res})

    items = body.get("items")
    if not isinstance(items, list) or not items:
        items = [body]

    default_date = str(body.get("client_date") or get_hk_date_str()).strip()
    grouped = {}
    pending_inv = []

    for it in items:
        cat = str(it.get("category") or "maintenance").strip().lower()
        date_str = str(it.get("date") or default_date).strip()
        item_name = str(it.get("item") or "").strip()
        if not item_name:
            continue

        if cat == "purchasing":
            dept = str(it.get("dept") or "公司").strip()
            q_v, u_v, a_v = calc_qty_unit_total(it.get("qty", 1), it.get("unit_price", 0), it.get("amount", 0))
            grouped.setdefault("Purchasing", []).append([date_str, dept, item_name, q_v, u_v, a_v])
        elif cat == "inventory":
            loc = str(it.get("location") or "").strip()
            qty = it.get("qty") if it.get("qty") not in (None, "") else 1
            unit = str(it.get("unit") or "個").strip()
            pending_inv.append({"date": date_str, "item": item_name, "sub": loc, "delta": qty, "unit": unit})
        else:
            dept = str(it.get("dept") or "公司").strip()
            loc = str(it.get("location") or "").strip()
            amt = it.get("amount") or 0
            person = str(it.get("person") or "").strip()
            grouped.setdefault("Maintenance", []).append([date_str, dept, item_name, loc, amt, person])

    if pending_inv:
        existing_inv = ops_gas.read_sheet("Inventory", use_cache=False)
        grouped["Inventory"] = calc_next_inventory_rows(existing_inv, pending_inv, sub_col_name="位置(選填)")

    for sheet_name, rows in grouped.items():
        ops_gas.post_json({"sheet": sheet_name, "action": "append", "rows": rows})

    return jsonify({"ok": True, "saved_count": sum(len(v) for v in grouped.values())})

@ops_bp.route("/api/tags", methods=["POST"])
def ops_tags():
    if not _check_ops_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    sub = str(body.get("sub_action") or "add").strip()
    values = ops_gas.read_sheet("Tags", use_cache=False)

    if sub == "delete":
        tag_id = str(body.get("id") or "").strip()
        for idx, row in enumerate(values[1:], start=2):
            if row and str(row[0]).strip() == tag_id:
                res = ops_gas.post_json({"sheet": "Tags", "action": "delete", "row_index": idx})
                return jsonify({"ok": True, "res": res})
        return jsonify({"ok": False, "error": "Tag not found"}), 404

    name = str(body.get("name") or "").strip()
    template = str(body.get("template") or "").strip()
    category = str(body.get("category") or "").strip()

    if sub == "update":
        tag_id = str(body.get("id") or "").strip()
        for idx, row in enumerate(values[1:], start=2):
            if row and str(row[0]).strip() == tag_id:
                created = row[3] if len(row) > 3 else get_hk_iso_str()[:16]
                res = ops_gas.post_json({
                    "sheet": "Tags",
                    "action": "update",
                    "row_index": idx,
                    "row": [tag_id, name, template, created, category]
                })
                return jsonify({"ok": True, "res": res})
        return jsonify({"ok": False, "error": "Tag not found"}), 404

    import time
    new_id = f"tag_{int(time.time() * 1000)}"
    created_at = str(body.get("client_time") or get_hk_iso_str()[:16]).strip()
    row = [new_id, name, template, created_at, category]
    res = ops_gas.post_json({"sheet": "Tags", "action": "append", "rows": [row]})
    return jsonify({"ok": True, "res": res})


@ops_bp.route("/api/todo", methods=["POST"])
def ops_todo():
    if not _check_ops_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    out = handle_todo_action(ops_gas, "to-do", request.get_json(silent=True) or {})
    return jsonify(out), (200 if out.get("ok") else 400)

@ops_bp.route("/api/notes", methods=["POST"])
def ops_notes():
    if not _check_ops_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    out = handle_notes_action(ops_gas, "notes", request.get_json(silent=True) or {})
    return jsonify(out), (200 if out.get("ok") else 400)

@ops_bp.route("/api/cal", methods=["POST"])
def ops_cal():
    if not _check_ops_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    out = handle_cal_action(ops_gas, request.get_json(silent=True) or {})
    return jsonify(out), (200 if out.get("ok") else 400)
# === END: ops_app.py (第 2 段 - Ops 維修採購庫存解析寫入查詢、編輯刪除、Tags、To-Do、Notes 與 Calendar API) ===


# === START: ops_app.py (第 3 段 - HTML 頭部、綠色 Favicon 與雙主題 CSS 4 分頁版) ===
OPS_HTML_HEAD = r'''<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>Ops</title>
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,<svg xmlns='http://w3.org' viewBox='0 0 100 100'><rect width='100' height='100' rx='22' fill='%23064e3b'/><text x='50' y='68' font-size='54' text-anchor='middle'>🏢</text></svg>">
<link rel="manifest" href="/ops/manifest.json">
<style>
:root {
  --bg: #f8fafc; --card: #ffffff; --text: #0f172a; --muted: #64748b;
  --border: #e2e8f0; --primary: #059669; --primary-soft: #ecfdf5;
  --danger: #ef4444; --success: #10b981;
}
body.dark {
  --bg: #0b1120; --card: #1e293b; --text: #f1f5f9; --muted: #94a3b8;
  --border: #334155; --primary: #10b981; --primary-soft: #064e3b;
}
* { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); padding-bottom: 76px; }
.topbar { position: sticky; top: 0; z-index: 30; background: var(--card); border-bottom: 1px solid var(--border); padding: 10px 14px; display: flex; align-items: center; justify-content: space-between; }
.brand { font-weight: 800; font-size: 17px; display: flex; align-items: center; gap: 6px; }
.top-actions { display: flex; align-items: center; gap: 8px; }
.icon-btn { background: var(--bg); border: 1px solid var(--border); color: var(--text); border-radius: 10px; padding: 6px 10px; font-size: 13px; cursor: pointer; text-decoration: none; }
.container { max-width: 680px; margin: 0 auto; padding: 12px; }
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
.modal-box { background: var(--card); border: 1px solid var(--border); border-radius: 16px; padding: 20px; width: 100%; max-width: 380px; }
.muted { color: var(--muted); font-size: 12px; }
.hidden { display: none !important; }
</style>
</head>
'''
# === END: ops_app.py (第 3 段 - HTML 頭部、綠色 Favicon 與雙主題 CSS 4 分頁版) ===


# === START: ops_app.py (第 4 段 - 綠色頂部列、純圖示 📷 拍照 + 🖼️ 選圖與 4 分頁 HTML) ===
OPS_HTML_BODY = EDIT_MODAL_HTML + r'''<body>

<div id="pinMask" class="modal-mask">
  <div class="modal-box">
    <div style="font-size:18px;font-weight:800;margin-bottom:6px;">🏢 Ops 驗證</div>
    <div class="muted" style="margin-bottom:14px;">請輸入 Ops 專用 PIN 碼解鎖系統</div>
    <input type="password" id="pinInput" inputmode="numeric" placeholder="輸入 PIN 碼" style="margin-bottom:10px;text-align:center;font-size:18px;letter-spacing:4px;" onkeydown="if(event.key==='Enter')submitPin()">
    <button class="btn" style="width:100%;" onclick="submitPin()">解鎖進入</button>
    <div id="pinErr" class="muted" style="color:var(--danger);margin-top:8px;text-align:center;"></div>
  </div>
</div>

<div id="tagMask" class="modal-mask hidden">
  <div class="modal-box" style="max-width:460px;">
    <div style="font-size:16px;font-weight:800;margin-bottom:8px;">🏷️ 常用字眼 Tag 管理</div>
    <input type="hidden" id="editTagId" value="">
    <div class="row">
      <input type="text" id="newTagName" placeholder="按鈕名稱（如：水吧發熱線）">
      <input type="text" id="newTagCat" placeholder="分類（如：維修 / 日程）" style="max-width:140px;">
    </div>
    <div class="row">
      <input type="text" id="newTagTpl" placeholder="填入模板（如：水吧 發熱線 師傅：）">
      <button type="button" id="tagSubmitBtn" class="btn btn-sm" style="width:auto;white-space:nowrap;" onclick="addNewTag()">新增</button>
      <button type="button" id="tagCancelEditBtn" class="btn btn-sub btn-sm hidden" style="width:auto;white-space:nowrap;" onclick="cancelEditTag()">取消</button>
    </div>
    <div id="tagManageList" style="max-height:220px;overflow-y:auto;margin-top:8px;border-top:1px solid var(--border);padding-top:6px;"></div>
    <div class="row" style="margin-top:10px;margin-bottom:0;justify-content:flex-end;">
      <button class="btn btn-sub btn-sm" onclick="toggleTagModal(false)">關閉</button>
    </div>
  </div>
</div>


<div class="topbar">
  <div class="brand">🏢 Ops <span class="badge" id="syncBadge">就緒</span></div>
  <div class="top-actions">
    <button class="icon-btn" onclick="toggleTheme()" id="themeBtn">🌙</button>
    <button class="icon-btn" onclick="loadDash(true)">🔄</button>
  </div>
</div>

<div class="container">
  <div id="page-todo" class="page active">
''' + TODO_HTML_CARD + r'''
  </div>

  <div id="page-record" class="page">
    <div class="card">
      <div id="tagBarWrap" style="margin-bottom:8px;">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px;">
          <span class="muted">🏷️ 常用字眼</span>
          <button class="btn btn-sub btn-sm" style="padding:3px 8px;font-size:11px;" onclick="toggleTagModal(true)">+ 管理 Tag</button>
        </div>
        <div class="pill-group" id="tagCatList" style="margin-bottom:6px;"></div>
        <div class="pill-group hidden" id="tagChipList" style="margin-bottom:4px;padding:8px;background:var(--bg);border-radius:10px;border:1px dashed var(--border);"></div>
      </div>
      <textarea id="smartInput" placeholder="輸入維修、採購、庫存紀錄或提問過往數據..."></textarea>
      <div id="photoPreviewWrap" class="hidden" style="margin-top:8px;padding:8px;background:var(--bg);border-radius:10px;border:1px dashed var(--border);display:flex;align-items:center;justify-content:space-between;gap:8px;">
        <div style="display:flex;align-items:center;gap:8px;">
          <img id="photoThumb" src="" style="width:44px;height:44px;object-fit:cover;border-radius:6px;">
          <span class="muted" id="photoNameLabel">已選取單據圖片</span>
        </div>
        <button type="button" class="btn btn-sub btn-sm" onclick="clearSelectedPhoto()">移除圖片</button>
      </div>
      <input type="file" id="cameraFileInput" accept="image/*" capture="environment" class="hidden" onchange="handlePhotoSelected(this)">
      <input type="file" id="galleryFileInput" accept="image/*" class="hidden" onchange="handlePhotoSelected(this)">
      <div class="row" style="margin-top:8px;">
        <button type="button" class="btn btn-sub" style="width:auto;padding:10px 12px;font-size:16px;" title="即影拍照" onclick="document.getElementById('cameraFileInput').click()">📷</button>
        <button type="button" class="btn btn-sub" style="width:auto;padding:10px 12px;font-size:16px;" title="選取相片" onclick="document.getElementById('galleryFileInput').click()">🖼️</button>
        <button class="btn" style="flex:1;" onclick="aiParseInput()">解析 / 查詢</button>
        <button class="btn btn-sub" onclick="clearPreviewBox()">清除</button>
      </div>
      <div id="previewBox" class="hidden" style="margin-top:12px;padding-top:12px;border-top:1px dashed var(--border);">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
          <span style="font-size:13px;font-weight:700;" id="previewTitle">📋 解析結果</span>
          <span class="muted" id="previewHint">可直接改字</span>
        </div>
        <textarea id="previewTextArea" oninput="autoResizeBox(this)" style="min-height:90px;overflow-y:hidden;font-size:13px;line-height:1.6;"></textarea>
        <button id="confirmSaveBtn" class="btn" style="width:100%;margin-top:8px;background:var(--success);" onclick="confirmSaveRecord()">確認寫入 Google Sheet</button>
      </div>
    </div>

    <div class="card">
      <div class="card-title"><span>📋 近期行政紀錄</span><span class="muted" id="recCount">0 筆</span></div>
      <div class="pill-group" id="recFilterGroup">
        <button class="pill active" onclick="filterRecords('all', this)">全部</button>
        <button class="pill" onclick="filterRecords('maintenance', this)">🔧 維修</button>
        <button class="pill" onclick="filterRecords('purchasing', this)">🛒 採購</button>
        <button class="pill" onclick="filterRecords('inventory', this)">📦 庫存</button>
      </div>
      <div id="invSummaryBox" class="hidden"></div>
      <div id="recordList"><div class="muted">載入中...</div></div>
    </div>
  </div>

  <div id="page-cal" class="page">
''' + CAL_HTML_CARD + r'''
  </div>

  <div id="page-notes" class="page">
''' + NOTES_HTML_CARD + r'''
  </div>
</div>

<nav class="bottom-nav">
  <button class="nav-btn active" onclick="switchTab('todo', this)"><span class="ico">📌</span>To-Do</button>
  <button class="nav-btn" onclick="switchTab('record', this)"><span class="ico">📝</span>Record</button>
  <button class="nav-btn" onclick="switchTab('cal', this)"><span class="ico">📅</span>Cal</button>
  <button class="nav-btn" onclick="switchTab('notes', this)"><span class="ico">📂</span>Notes</button>
</nav>
'''
# === END: ops_app.py (第 4 段 - 綠色頂部列、純圖示 📷 拍照 + 🖼️ 選圖與 4 分頁 HTML) ===



# === START: ops_app.py (第 5 段 - 前端 JS 核心狀態、PIN 驗證、Tag 快捷與儀表板載入含 Notes) ===
OPS_JS_CORE = r'''<script>
const BASE_PATH = "/ops";
let APP_PIN = localStorage.getItem("ops_pin") || "";
let DASH_DATA = { records: [], inventory_summary: [], todos: [], todo_lists: [], notes: [], events: [], tags: [] };
let CURRENT_FILTER = "all";
let ACTIVE_TAG_CAT = "";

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
  localStorage.setItem("ops_theme", isDark ? "dark" : "light");
  document.getElementById("themeBtn").textContent = isDark ? "☀️" : "🌙";
}

function initTheme() {
  if (localStorage.getItem("ops_theme") === "dark") {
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

function toggleTagModal(show) {
  const m = document.getElementById("tagMask");
  if (!m) return;
  if (show) {
    cancelEditTag();
    renderTagManageList();
    m.classList.remove("hidden");
  } else {
    m.classList.add("hidden");
  }
}

function startEditTag(tagId) {
  const tg = (DASH_DATA.tags || []).find(x => x.id === tagId);
  if (!tg) return;
  document.getElementById("editTagId").value = tg.id || "";
  document.getElementById("newTagName").value = tg.name || "";
  document.getElementById("newTagCat").value = tg.category || "";
  document.getElementById("newTagTpl").value = tg.template || "";
  const btn = document.getElementById("tagSubmitBtn");
  if (btn) btn.textContent = "儲存";
  const cBtn = document.getElementById("tagCancelEditBtn");
  if (cBtn) cBtn.classList.remove("hidden");
  document.getElementById("newTagName").focus();
}

function cancelEditTag() {
  const idEl = document.getElementById("editTagId");
  if (idEl) idEl.value = "";
  const nEl = document.getElementById("newTagName");
  if (nEl) nEl.value = "";
  const cEl = document.getElementById("newTagCat");
  if (cEl) cEl.value = "";
  const tEl = document.getElementById("newTagTpl");
  if (tEl) tEl.value = "";
  const btn = document.getElementById("tagSubmitBtn");
  if (btn) btn.textContent = "新增";
  const cBtn = document.getElementById("tagCancelEditBtn");
  if (cBtn) cBtn.classList.add("hidden");
}

function renderTagManageList() {
  const listEl = document.getElementById("tagManageList");
  if (!listEl) return;
  const tags = DASH_DATA.tags || [];
  if (!tags.length) {
    listEl.innerHTML = '<div class="muted">暫無 Tag 模板</div>';
    return;
  }
  listEl.innerHTML = tags.map(t => {
    const safeId = (t.id || "").replace(/'/g, "\\'");
    return '<div class="list-item"><div style="flex:1;min-width:0;"><div style="font-weight:700;font-size:13px;">' + t.name + ' <span class="badge">' + (t.category || "未分類") + '</span></div><div class="muted" style="margin-top:2px;word-break:break-all;">' + (t.template || "") + '</div></div><div style="display:flex;gap:4px;flex-shrink:0;"><button type="button" class="btn btn-sub btn-sm" onclick="startEditTag(\'' + safeId + '\')">編輯</button><button type="button" class="btn btn-danger btn-sm" onclick="deleteTag(\'' + safeId + '\')">刪除</button></div></div>';
  }).join("");
}

async function addNewTag() {
  const editId = document.getElementById("editTagId").value.trim();
  const name = document.getElementById("newTagName").value.trim();
  const template = document.getElementById("newTagTpl").value.trim();
  const category = document.getElementById("newTagCat").value.trim();
  if (!name) return alert("請輸入按鈕名稱");
  setSync(editId ? "更新 Tag..." : "新增 Tag...");
  const payload = editId
    ? { sub_action: "update", id: editId, name, template: template || name, category }
    : { sub_action: "add", name, template: template || name, category };
  const res = await fetch(BASE_PATH + "/api/tags", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify(payload)
  });
  const out = await res.json();
  if (!out.ok) {
    setSync("操作失敗", false);
    return alert(out.error || "儲存失敗");
  }
  cancelEditTag();
  await loadDash(true);
  renderTagManageList();
}


async function deleteTag(tagId) {
  setSync("刪除 Tag...");
  await fetch(BASE_PATH + "/api/tags", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "delete", id: tagId })
  });
  await loadDash(true);
  renderTagManageList();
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
      localStorage.setItem("ops_pin", APP_PIN);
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
      records: data.records || [],
      inventory_summary: data.inventory_summary || [],
      todos: data.todos || [],
      todo_lists: data.todo_lists || [],
      notes: data.notes || [],
      events: data.events || [],
      tags: data.tags || []
    };
    renderTags();
    renderRecords();
    renderTodos();
    renderEvents();
    renderNotes();
    setSync("已同步");
  } catch (e) {
    setSync("離線", false);
  }
}
'''
# === END: ops_app.py (第 5 段 - 前端 JS 核心狀態、PIN 驗證、Tag 快捷與儀表板載入含 Notes) ===





# === START: ops_app.py (第 6 段 - 前端 JS 維修採購庫存預覽、小標題編輯、庫存總覽小卡與路由組裝含 Notes) ===
OPS_JS_RECORD = r'''
const OPS_EDIT_SCHEMAS = {
  maintenance: [
    [["date", "日期", "date"], ["dept", "維修部門", "text"]],
    [["item", "維修項目", "text"]],
    [["location", "位置", "text"], ["person", "維修人", "text"]],
    [["amount", "費用", "number"]]
  ],
  purchasing: [
    [["date", "日期", "date"], ["dept", "部門", "text"]],
    [["item", "採購項目", "text"]],
    [["qty", "數量", "number"], ["unit_price", "單價", "number"], ["amount", "總金額", "number"]]
  ],
  inventory: [
    [["date", "日期", "date"], ["location", "位置(選填)", "text"]],
    [["item", "物品名稱", "text"]],
    [["qty", "數量", "number"], ["unit", "單位", "text"], ["total", "總數", "number"]]
  ]
};

function formatItemsToLines(items) {
  return items.map(it => {
    const c = it.category || "maintenance";
    const d = it.date || new Date().toISOString().slice(0, 10);
    if (c === "purchasing") {
      const q = Number(it.qty || 1) || 1;
      let u = Number(it.unit_price || 0) || 0;
      let a = Number(it.amount || 0) || 0;
      if (u > 0 && a <= 0) a = Number((q * u).toFixed(2));
      else if (a > 0 && u <= 0) u = Number((a / q).toFixed(2));
      return "[purchasing] " + d + " | " + (it.item || "") + " | " + (it.dept || "公司") + " | 數量:" + q + " | 單價:" + u + " | 總金額:" + a;
    }
    if (c === "inventory") {
      return "[inventory] " + d + " | " + (it.item || "") + " | " + (it.location || "") + " | " + (it.qty ?? 1) + " | " + (it.unit || "個");
    }
    return "[maintenance] " + d + " | " + (it.item || "") + " | " + (it.dept || "公司") + " | " + (it.location || "") + " | " + (it.amount || 0) + " | " + (it.person || "");
  }).join("\n");
}

function parseLinesToItems(rawText) {
  return rawText.split("\n").map(l => l.trim()).filter(Boolean).map(line => {
    const m = line.match(/^\[([a-zA-Z]+)\]\s*([^|]+)\|(.*)$/);
    if (!m) {
      return { category: "maintenance", date: new Date().toISOString().slice(0, 10), item: line, dept: "公司", amount: 0 };
    }
    const cat = m[1].trim().toLowerCase();
    const date = m[2].trim();
    const p = m[3].split("|").map(x => x.trim());
    if (cat === "purchasing") {
      const q = Number((p[2] || "1").replace(/^數量:/, "")) || 1;
      const u = Number((p[3] || "0").replace(/^單價:/, "")) || 0;
      const a = Number((p[4] || "0").replace(/^總金額:/, "")) || 0;
      return { category: "purchasing", date, item: p[0] || "", dept: p[1] || "公司", qty: q, unit_price: u, amount: a };
    }
    if (cat === "inventory") {
      return { category: "inventory", date, item: p[0] || "", location: p[1] || "", qty: Number(p[2] ?? 1), unit: p[3] || "個" };
    }
    return { category: "maintenance", date, item: p[0] || "", dept: p[1] || "公司", location: p[2] || "", amount: Number(p[3] || 0), person: p[4] || "" };
  });
}

function filterRecords(type, btn) {
  CURRENT_FILTER = type;
  document.querySelectorAll("#recFilterGroup .pill").forEach(p => p.classList.remove("active"));
  if (btn) btn.classList.add("active");
  renderRecords();
}

function openEditModal(idx) {
  const r = (DASH_DATA.records || [])[idx];
  if (!r) return;
  const f = r.fields || {};
  const cat = r.category || "maintenance";
  document.getElementById("editRowId").value = r.row_id || "";
  document.getElementById("editCategory").value = cat;
  document.getElementById("editModalTitle").textContent = "✏️ 修改紀錄（" + (r.cat_label || cat) + "）";
  const schema = OPS_EDIT_SCHEMAS[cat] || OPS_EDIT_SCHEMAS.maintenance;
  document.getElementById("editDynamicFields").innerHTML = renderLabeledSchema(schema, f);
  document.getElementById("editRecMask").classList.remove("hidden");
}

async function saveEditedRecord() {
  const cat = document.getElementById("editCategory").value;
  const g = id => (document.getElementById(id) ? document.getElementById(id).value.trim() : "");
  let fields = {};
  if (cat === "purchasing") fields = { date: g("ef_date"), dept: g("ef_dept"), item: g("ef_item"), qty: Number(g("ef_qty") || 1), unit_price: Number(g("ef_unit_price") || 0), amount: Number(g("ef_amount") || 0) };
  else if (cat === "inventory") fields = { date: g("ef_date"), item: g("ef_item"), location: g("ef_location"), qty: Number(g("ef_qty") || 0), unit: g("ef_unit"), total: g("ef_total") };
  else fields = { date: g("ef_date"), dept: g("ef_dept"), item: g("ef_item"), location: g("ef_location"), amount: Number(g("ef_amount") || 0), person: g("ef_person") };

  setSync("更新中...");
  const res = await fetch(BASE_PATH + "/api/record", { method: "POST", headers: apiHeaders(), body: JSON.stringify({ sub_action: "edit_record", row_id: document.getElementById("editRowId").value, fields }) });
  const out = await res.json();
  if (!out.ok) return alert(out.error || "更新失敗");
  closeEditModal();
  await loadDash(true);
}

async function deleteCurrentRecord() {
  if (!confirm("確定要永久刪除這筆紀錄？")) return;
  setSync("刪除中...");
  const res = await fetch(BASE_PATH + "/api/record", { method: "POST", headers: apiHeaders(), body: JSON.stringify({ sub_action: "delete_record", row_id: document.getElementById("editRowId").value }) });
  const out = await res.json();
  if (!out.ok) return alert(out.error || "刪除失敗");
  closeEditModal();
  await loadDash(true);
}

function renderRecords() {
  renderInventorySummaryCard("invSummaryBox");
  const listEl = document.getElementById("recordList");
  const all = (DASH_DATA.records || []).map((r, i) => ({ ...r, _origIdx: i }));
  const filtered = all.filter(r => CURRENT_FILTER === "all" || r.category === CURRENT_FILTER);
  document.getElementById("recCount").textContent = filtered.length + " 筆";
  if (!filtered.length) { listEl.innerHTML = '<div class="muted">暫無符合條件的紀錄</div>'; return; }
  listEl.innerHTML = filtered.slice(0, 45).map(r => {
    const amt = Number(r.amount || 0);
    const amtText = amt ? "$" + amt.toLocaleString() : "";
    return '<div class="list-item"><div style="flex:1;"><div style="font-weight:700;font-size:14px;"><span class="badge">' + (r.cat_label || r.category) + '</span> ' + (r.item || "") + '</div><div class="muted" style="margin-top:3px;">' + (r.date || "") + (r.sub_cat ? " · " + r.sub_cat : "") + (r.note ? " · " + r.note : "") + '</div></div><div style="display:flex;align-items:center;gap:6px;"><span style="font-weight:700;font-size:14px;">' + amtText + '</span><button class="icon-btn" style="padding:3px 7px;" onclick="openEditModal(' + r._origIdx + ')">編輯</button></div></div>';
  }).join("");
}

document.addEventListener("DOMContentLoaded", () => {
  initTheme();
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/ops/sw.js").catch(() => {});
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

@ops_bp.route("/app")
def ops_app_page():
    full_html = (
        OPS_HTML_HEAD
        + OPS_HTML_BODY
        + OPS_JS_CORE
        + RECORD_JS_COMMON
        + INVENTORY_JS_HELPER
        + TODO_JS_LOGIC
        + CAL_JS_LOGIC
        + NOTES_JS_LOGIC
        + OPS_JS_RECORD
    )
    return Response(full_html, mimetype="text/html")
# === END: ops_app.py (第 6 段 - 前端 JS 維修採購庫存預覽、小標題編輯、庫存總覽小卡與路由組裝含 Notes) ===


