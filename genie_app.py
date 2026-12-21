# === START: genie_app.py (第 1A 段 - 藍圖設定、PIN 驗證與引入庫存模組) ===
import os
import re
import json
import zlib
import struct
from flask import Blueprint, request, jsonify, redirect, Response
from shared_core import (
    genie_gas,
    safe_json_extract,
    get_hk_date_str,
    get_hk_time_str,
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
from inventory_module import (
    get_latest_inventory_summary,
    build_inventory_prompt_block,
    calc_next_inventory_rows,
    INVENTORY_JS_HELPER,
)

genie_bp = Blueprint("genie", __name__)

def _make_star_png_192():
    w, h = 192, 192
    bg = (15, 23, 42, 255)
    fg = (251, 191, 36, 255)
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        dy = abs(y - 96) / 72.0
        for x in range(w):
            dx = abs(x - 96) / 72.0
            is_star = (dx ** 0.55 + dy ** 0.55) <= 1.0 if (dx <= 1.0 and dy <= 1.0) else False
            raw.extend(fg if is_star else bg)
    def chunk(tag, data):
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xffffffff)
    ihdr = struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")

def _check_genie_pin(req):
    expected_pin = os.environ.get("GENIE_PIN", "").strip()
    if not expected_pin:
        return True
    provided_pin = req.headers.get("X-App-Pin", "").strip()
    if not provided_pin and req.is_json:
        body = req.get_json(silent=True) or {}
        provided_pin = str(body.get("pin", "")).strip()
    if not provided_pin:
        provided_pin = req.args.get("pin", "").strip()
    return provided_pin == expected_pin

def _clean_time_str(val):
    s = str(val or "").strip()
    m_utc = re.search(r"T(\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?Z$", s)
    if m_utc:
        hh = (int(m_utc.group(1)) + 8) % 24
        mm = int(m_utc.group(2))
        return f"{hh:02d}:{mm:02d}"
    m = re.search(r"T(\d{2}:\d{2})", s)
    if m:
        return m.group(1)
    m2 = re.search(r"(\d{1,2}:\d{2})", s)
    if m2:
        return m2.group(1).zfill(5)
    return ""

def _rows_to_dicts(values, sheet_name):
    if not values or len(values) < 2:
        return []
    headers = [str(h).strip() for h in values[0]]
    items = []
    for idx, row in enumerate(values[1:], start=2):
        row_obj = {"row_id": f"{sheet_name}:{idx}", "_row_index": idx, "_sheet": sheet_name}
        for col_i, h in enumerate(headers):
            val = row[col_i] if col_i < len(row) else ""
            row_obj[h] = val
        items.append(row_obj)
    return items

def _build_genie_records(sheets):
    records = []

    for r in reversed(_rows_to_dicts(sheets.get("accounting", []), "accounting")):
        if not r.get("項目") and not r.get("日期"):
            continue
        d_str = str(r.get("日期") or "")[:10]
        cat_s = str(r.get("消費類別") or "")
        item_s = str(r.get("項目") or "")
        qty_s = r.get("數量") if r.get("數量") != "" else 1
        unit_p = r.get("單價") if r.get("單價") != "" else 0
        tot_a = r.get("總金額") if r.get("總金額") != "" else unit_p
        pay_s = str(r.get("付款方式") or "")
        records.append({
            "row_id": r["row_id"],
            "category": "accounting",
            "cat_label": "💰 記帳",
            "date": d_str,
            "item": item_s,
            "amount": tot_a,
            "sub_cat": cat_s,
            "note": f"數量:{qty_s}" + (f" · {pay_s}" if pay_s else ""),
            "fields": {
                "date": d_str, "sub_cat": cat_s, "item": item_s,
                "qty": qty_s, "unit_price": unit_p, "amount": tot_a, "payment": pay_s
            }
        })

    for r in reversed(_rows_to_dicts(sheets.get("intake", []), "intake")):
        if not r.get("進食物"):
            continue
        d_str = str(r.get("日期") or "")[:10]
        t_str = _clean_time_str(r.get("時間"))
        food_s = str(r.get("進食物") or "")
        qty_s = str(r.get("份量") or "").strip()
        unit_s = str(r.get("單位") or "").strip()
        portion_disp = f"{qty_s}{unit_s}".strip()
        records.append({
            "row_id": r["row_id"],
            "category": "intake",
            "cat_label": "🍽️ 飲食",
            "date": d_str,
            "item": food_s,
            "amount": 0,
            "sub_cat": t_str,
            "note": portion_disp,
            "fields": {
                "date": d_str, "time": t_str, "item": food_s,
                "qty": qty_s, "unit": unit_s
            }
        })

    for r in reversed(_rows_to_dicts(sheets.get("Inventory", []), "Inventory")):
        if not r.get("項目"):
            continue
        d_str = str(r.get("日期") or "")[:10]
        item_s = str(r.get("項目") or "")
        brand_s = str(r.get("牌子") or "")
        delta_s = r.get("出入庫數量") if r.get("出入庫數量") != "" else 0
        unit_s = str(r.get("單位") or "")
        rem_s = r.get("剩餘") if r.get("剩餘") != "" else ""
        records.append({
            "row_id": r["row_id"],
            "category": "inventory",
            "cat_label": "📦 庫存",
            "date": d_str,
            "item": item_s,
            "amount": 0,
            "sub_cat": brand_s or "庫存",
            "note": f"{delta_s}{unit_s}" + (f" (剩:{rem_s}{unit_s})" if rem_s != "" else ""),
            "fields": {
                "date": d_str, "item": item_s, "brand": brand_s,
                "qty": delta_s, "unit": unit_s, "remain": rem_s
            }
        })

    for r in reversed(_rows_to_dicts(sheets.get("medical record", []), "medical record")):
        if not r.get("項目"):
            continue
        d_str = str(r.get("日期") or "")[:10]
        cat_s = str(r.get("類別") or "")
        item_s = str(r.get("項目") or "")
        val_s = str(r.get("數值") or "")
        records.append({
            "row_id": r["row_id"],
            "category": "health",
            "cat_label": "❤️ 健康",
            "date": d_str,
            "item": f"{item_s}: {val_s}",
            "amount": 0,
            "sub_cat": cat_s,
            "note": "",
            "fields": {"date": d_str, "sub_cat": cat_s, "item": item_s, "value": val_s}
        })

    for r in reversed(_rows_to_dicts(sheets.get("skincare", []), "skincare")):
        if not r.get("使用產品") and not r.get("使用儀器mode"):
            continue
        d_str = str(r.get("日期") or "")[:10]
        ampm_s = str(r.get("早/晚") or "")
        prod_s = str(r.get("使用產品") or "")
        mode_s = str(r.get("使用儀器mode") or "")
        cond_s = str(r.get("皮膚狀況") or "")
        records.append({
            "row_id": r["row_id"],
            "category": "skincare",
            "cat_label": "✨ 護膚",
            "date": d_str,
            "item": prod_s or mode_s,
            "amount": 0,
            "sub_cat": ampm_s,
            "note": cond_s,
            "fields": {"date": d_str, "ampm": ampm_s, "product": prod_s, "mode": mode_s, "condition": cond_s}
        })

    records.sort(key=lambda x: x.get("date") or "", reverse=True)
    return records
# === END: genie_app.py (第 1A 段 - 藍圖設定、PIN 驗證與引入庫存模組) ===



# === START: genie_app.py (第 1B 段 - SW、PNG 圖示、純粹 Genie Manifest 與 /api/dash 路由) ===
@genie_bp.route("/")
def genie_root():
    return redirect("/genie/app")

@genie_bp.route("/sw.js")
def genie_sw():
    js = "self.addEventListener('install', e => self.skipWaiting()); self.addEventListener('activate', e => e.waitUntil(clients.claim())); self.addEventListener('fetch', e => {});"
    return Response(js, mimetype="application/javascript")

@genie_bp.route("/icon.png")
def genie_icon_png():
    return Response(_make_star_png_192(), mimetype="image/png")

@genie_bp.route("/manifest.json")
def genie_manifest():
    manifest = {
        "name": "Genie",
        "short_name": "Genie",
        "start_url": "/genie/app",
        "scope": "/genie/",
        "display": "standalone",
        "background_color": "#0f172a",
        "theme_color": "#0f172a",
        "icons": [
            {"src": "/genie/icon.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/genie/icon.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}
        ]
    }
    return Response(json.dumps(manifest, ensure_ascii=False), mimetype="application/manifest+json")

@genie_bp.route("/api/auth", methods=["POST"])
def genie_auth():
    if _check_genie_pin(request):
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "PIN 碼錯誤"}), 401

@genie_bp.route("/api/dash", methods=["GET"])
def genie_dash():
    if not _check_genie_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    force = request.args.get("force") == "1"
    if force:
        genie_gas.clear_cache()

    if not genie_gas.url:
        return jsonify({"ok": False, "error": "Missing GENIE_GAS_URL"}), 500

    target_sheets = [
        "accounting",
        "intake",
        "Inventory",
        "medical record",
        "skincare",
        "to-do",
        "notes",
        "tags"
    ]
    sheets = genie_gas.read_multi_sheets(target_sheets, use_cache=not force)

    records = _build_genie_records(sheets)
    inv_summary = get_latest_inventory_summary(sheets.get("Inventory", []), sub_col_name="牌子")
    todos, todo_lists = parse_todo_sheet(sheets.get("to-do", []), "to-do")
    notes = parse_notes_sheet(sheets.get("notes", []), "notes")

    tags = []
    for tg in _rows_to_dicts(sheets.get("tags", []), "tags"):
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
        "tags": tags
    })
# === END: genie_app.py (第 1B 段 - SW、PNG 圖示、純粹 Genie Manifest 與 /api/dash 路由) ===



# === START: genie_app.py (第 2A 段 - 接上雙向金額計算、單據圖片識別與庫存最新結餘查詢引擎) ===
def _update_row_by_id(row_id, new_cells):
    if not row_id or ":" not in str(row_id):
        return {"ok": False, "error": "Invalid row_id"}
    sheet_name, idx_str = str(row_id).split(":", 1)
    row_index = int(idx_str)
    values = genie_gas.read_sheet(sheet_name, use_cache=False)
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
    return genie_gas.post_json({
        "sheet": sheet_name,
        "action": "update",
        "row_index": row_index,
        "row": cur
    })

@genie_bp.route("/api/parse", methods=["POST"])
def genie_parse():
    if not _check_genie_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    text = str(body.get("text", "")).strip()
    prefer = str(body.get("engine", "gemini")).strip().lower()
    if not text and not body.get("image_b64"):
        return jsonify({"ok": False, "error": "請輸入內容、問題或上傳圖片"}), 400

    schema_hint = (
        "5 類新增紀錄格式：\n"
        "1) accounting（記帳，支援數量/單價/總金額任填兩項）：{\"category\":\"accounting\",\"date\":\"YYYY-MM-DD\",\"sub_cat\":\"食|行|住|Kids|通訊|醫療|購物\",\"item\":\"項目\",\"qty\":1,\"unit_price\":0,\"amount\":0,\"note\":\"付款方式\"}\n"
        "2) intake（飲食，無需營養值）：{\"category\":\"intake\",\"date\":\"YYYY-MM-DD\",\"item\":\"食物\",\"qty\":份量數字,\"unit\":\"單位(如g/份/碗)\"}\n"
        "3) inventory（庫存，入庫正數、消耗負數）：{\"category\":\"inventory\",\"date\":\"YYYY-MM-DD\",\"sub_cat\":\"牌子\",\"item\":\"物品\",\"qty\":數量,\"note\":\"單位\"}\n"
        "4) health（健康）：{\"category\":\"health\",\"date\":\"YYYY-MM-DD\",\"sub_cat\":\"Body Measurement\",\"item\":\"指標\",\"note\":\"數值連單位\"}\n"
        "5) skincare（護膚）：{\"category\":\"skincare\",\"date\":\"YYYY-MM-DD\",\"sub_cat\":\"早|晚\",\"item\":\"產品或儀器\",\"note\":\"皮膚狀況\"}"
    )

    sheets = genie_gas.read_multi_sheets(
        ["accounting", "intake", "Inventory", "medical record", "skincare"],
        use_cache=False
    )
    records = _build_genie_records(sheets)
    inv_block = build_inventory_prompt_block(sheets.get("Inventory", []), sub_col_name="牌子")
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

@genie_bp.route("/api/record", methods=["POST"])
def genie_record():
    if not _check_genie_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    sub = body.get("sub_action")

    if sub == "delete_record":
        row_id = str(body.get("row_id") or "")
        if ":" not in row_id:
            return jsonify({"ok": False, "error": "Invalid row_id"}), 400
        sheet, idx_str = row_id.split(":", 1)
        res = genie_gas.post_json({"sheet": sheet, "action": "delete", "row_index": int(idx_str)})
        return jsonify({"ok": True, "res": res})

    if sub == "edit_record":
        row_id = str(body.get("row_id") or "")
        sheet = row_id.split(":", 1)[0] if ":" in row_id else ""
        f = body.get("fields") or {}
        if sheet == "accounting":
            q_v, u_v, a_v = calc_qty_unit_total(f.get("qty", 1), f.get("unit_price", 0), f.get("amount", 0))
            res = _update_row_by_id(row_id, [
                f.get("date", ""), f.get("sub_cat", ""), f.get("item", ""),
                q_v, u_v, a_v, f.get("payment", "")
            ])
        elif sheet == "intake":
            res = _update_row_by_id(row_id, [
                f.get("date", ""), f.get("time", ""), f.get("item", ""),
                f.get("qty", 1), f.get("unit", "份")
            ])
        elif sheet == "Inventory":
            res = _update_row_by_id(row_id, [
                f.get("date", ""), f.get("item", ""), f.get("brand", ""),
                f.get("qty", 0), f.get("unit", ""), f.get("remain", "")
            ])
        elif sheet == "medical record":
            res = _update_row_by_id(row_id, [
                f.get("date", ""), f.get("sub_cat", ""), f.get("item", ""), f.get("value", "")
            ])
        elif sheet == "skincare":
            res = _update_row_by_id(row_id, [
                f.get("date", ""), f.get("ampm", ""), f.get("product", ""),
                f.get("mode", ""), f.get("condition", "")
            ])
        else:
            return jsonify({"ok": False, "error": "未知工作表"}), 400
        return jsonify({"ok": True, "res": res})

    items = body.get("items")
    if not isinstance(items, list) or not items:
        items = [body]

    default_date = str(body.get("client_date") or get_hk_date_str()).strip()
    now_time = str(body.get("client_time") or get_hk_time_str()).strip()
    grouped = {}
    pending_inv = []

    for it in items:
        cat = str(it.get("category") or "accounting").strip().lower()
        date_str = str(it.get("date") or default_date).strip()
        item_name = str(it.get("item") or "").strip()
        if not item_name:
            continue
        sub_cat = str(it.get("sub_cat") or "").strip()
        note = str(it.get("note") or "").strip()

        if cat in ("intake", "diet"):
            qty_val = it.get("qty") if it.get("qty") not in (None, "") else 1
            unit_val = str(it.get("unit") or note or "份").strip()
            grouped.setdefault("intake", []).append([date_str, now_time, item_name, qty_val, unit_val])
        elif cat == "inventory":
            qty = it.get("qty") if it.get("qty") is not None else (it.get("amount") or 1)
            pending_inv.append({"date": date_str, "item": item_name, "sub": sub_cat, "delta": qty, "unit": note or "件"})
        elif cat in ("health", "medical"):
            val_str = note if note else str(it.get("amount") or "")
            grouped.setdefault("medical record", []).append([date_str, sub_cat or "Body Measurement", item_name, val_str])
        elif cat == "skincare":
            grouped.setdefault("skincare", []).append([date_str, sub_cat or "晚", item_name, "", note])
        else:
            q_v, u_v, a_v = calc_qty_unit_total(it.get("qty", 1), it.get("unit_price", 0), it.get("amount", 0))
            grouped.setdefault("accounting", []).append([date_str, sub_cat or "食", item_name, q_v, u_v, a_v, note or "八達通", 0])

    if pending_inv:
        existing_inv = genie_gas.read_sheet("Inventory", use_cache=False)
        grouped["Inventory"] = calc_next_inventory_rows(existing_inv, pending_inv, sub_col_name="牌子")

    for sheet_name, rows in grouped.items():
        genie_gas.post_json({"sheet": sheet_name, "action": "append", "rows": rows})

    return jsonify({"ok": True, "saved_count": sum(len(v) for v in grouped.values())})
# === END: genie_app.py (第 2A 段 - 接上雙向金額計算、單據圖片識別與庫存最新結餘查詢引擎) ===





# === START: genie_app.py (第 2B 段 - Tags 增刪改、To-Do 與 Notes 共用呼叫 API) ===
@genie_bp.route("/api/tags", methods=["POST"])
def genie_tags():
    if not _check_genie_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    sub = str(body.get("sub_action") or "add").strip()
    values = genie_gas.read_sheet("tags", use_cache=False)

    if sub == "delete":
        tag_id = str(body.get("id") or "").strip()
        for idx, row in enumerate(values[1:], start=2):
            if row and str(row[0]).strip() == tag_id:
                res = genie_gas.post_json({"sheet": "tags", "action": "delete", "row_index": idx})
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
                res = genie_gas.post_json({
                    "sheet": "tags",
                    "action": "update",
                    "row_index": idx,
                    "row": [tag_id, name, template, created, category]
                })
                return jsonify({"ok": True, "res": res})
        return jsonify({"ok": False, "error": "Tag not found"}), 404

    import time
    new_id = f"tag_{int(time.time() * 1000)}"
    row = [new_id, name, template, get_hk_iso_str()[:16], category]
    res = genie_gas.post_json({"sheet": "tags", "action": "append", "rows": [row]})
    return jsonify({"ok": True, "res": res})

@genie_bp.route("/api/todo", methods=["POST"])
def genie_todo():
    if not _check_genie_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    out = handle_todo_action(genie_gas, "to-do", body)
    if not out.get("ok"):
        return jsonify(out), 400
    return jsonify(out)

@genie_bp.route("/api/notes", methods=["POST"])
def genie_notes():
    if not _check_genie_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    out = handle_notes_action(genie_gas, "notes", body)
    if not out.get("ok"):
        return jsonify(out), 400
    return jsonify(out)
# === END: genie_app.py (第 2B 段 - Tags 增刪改、To-Do 與 Notes 共用呼叫 API) ===


# === START: genie_app.py (第 3 段 - HTML 頭部、金色星星 Favicon 與純粹 Genie 標題) ===
GENIE_HTML_HEAD = r'''<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>Genie</title>
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,<svg xmlns='http://w3.org' viewBox='0 0 100 100'><rect width='100' height='100' rx='22' fill='%230f172a'/><path d='M50 14 C52 38 62 48 86 50 C62 52 52 62 50 86 C48 62 38 52 14 50 C38 48 48 38 50 14 Z' fill='%23fbbf24'/><circle cx='74' cy='26' r='4' fill='%23fef08a'/></svg>">
<link rel="manifest" href="/genie/manifest.json">
<style>
:root {
  --bg: #f8fafc; --card: #ffffff; --text: #0f172a; --muted: #64748b;
  --border: #e2e8f0; --primary: #2563eb; --primary-soft: #eff6ff;
  --danger: #ef4444; --success: #10b981;
}
body.dark {
  --bg: #0b1120; --card: #1e293b; --text: #f1f5f9; --muted: #94a3b8;
  --border: #334155; --primary: #3b82f6; --primary-soft: #172554;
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
.bottom-nav { position: fixed; bottom: 0; left: 0; right: 0; z-index: 40; background: var(--card); border-top: 1px solid var(--border); display: grid; grid-template-columns: repeat(3, 1fr); height: 62px; }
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
# === END: genie_app.py (第 3 段 - HTML 頭部、金色星星 Favicon 與純粹 Genie 標題) ===



# === START: genie_app.py (第 4 段 - PIN 驗證彈窗、Tag 管理彈窗與金色星星頂部導航列) ===
GENIE_HTML_TOP = r'''<body>

<div id="pinMask" class="modal-mask">
  <div class="modal-box">
    <div style="font-size:18px;font-weight:800;margin-bottom:6px;">✨ Genie 驗證</div>
    <div class="muted" style="margin-bottom:14px;">請輸入 Genie 專用 PIN 碼解鎖系統</div>
    <input type="password" id="pinInput" inputmode="numeric" placeholder="輸入 PIN 碼" style="margin-bottom:10px;text-align:center;font-size:18px;letter-spacing:4px;" onkeydown="if(event.key==='Enter')submitPin()">
    <button class="btn" style="width:100%;" onclick="submitPin()">解鎖進入</button>
    <div id="pinErr" class="muted" style="color:var(--danger);margin-top:8px;text-align:center;"></div>
  </div>
</div>

<div id="tagMask" class="modal-mask hidden">
  <div class="modal-box" style="max-width:460px;">
    <div style="font-size:16px;font-weight:800;margin-bottom:8px;">🏷️ 常用字眼 Tag 管理</div>
    <div class="row">
      <input type="text" id="newTagName" placeholder="按鈕名稱（如：早餐）">
      <input type="text" id="newTagCat" placeholder="分類（如：食 / 行）" style="max-width:135px;">
    </div>
    <div class="row">
      <input type="text" id="newTagTpl" placeholder="填入模板（如：早餐 乳酪：g ）">
      <button class="btn btn-sm" style="width:auto;" onclick="addNewTag()">新增</button>
    </div>
    <div id="tagManageList" style="max-height:220px;overflow-y:auto;margin-top:8px;border-top:1px solid var(--border);padding-top:6px;"></div>
    <div class="row" style="margin-top:10px;margin-bottom:0;justify-content:flex-end;">
      <button class="btn btn-sub btn-sm" onclick="toggleTagModal(false)">關閉</button>
    </div>
  </div>
</div>

<div class="topbar">
  <div class="brand">✨ Genie <span class="badge" id="syncBadge">就緒</span></div>
  <div class="top-actions">
    <button class="icon-btn" onclick="toggleTheme()" id="themeBtn">🌙</button>
    <button class="icon-btn" onclick="loadDash(true)">🔄</button>
  </div>
</div>
'''
# === END: genie_app.py (第 4 段 - PIN 驗證彈窗、Tag 管理彈窗與金色星星頂部導航列) ===




# === START: genie_app.py (第 5 段 - Record 介面純圖示 📷 拍照 + 🖼️ 選圖與無捲軸預覽框 HTML) ===
GENIE_HTML_RECORD = EDIT_MODAL_HTML + r'''
<div class="container">
  <div id="page-record" class="page active">
    <div class="card">
      <div id="tagBarWrap" style="margin-bottom:8px;">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px;">
          <span class="muted">🏷️ 常用字眼</span>
          <button class="btn btn-sub btn-sm" style="padding:3px 8px;font-size:11px;" onclick="toggleTagModal(true)">+ 管理 Tag</button>
        </div>
        <div class="pill-group" id="tagCatList" style="margin-bottom:6px;"></div>
        <div class="pill-group hidden" id="tagChipList" style="margin-bottom:4px;padding:8px;background:var(--bg);border-radius:10px;border:1px dashed var(--border);"></div>
      </div>
      <textarea id="smartInput" placeholder="輸入紀錄或提問過往數據..."></textarea>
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
      <div class="card-title"><span>📋 近期紀錄</span><span class="muted" id="recCount">0 筆</span></div>
      <div class="pill-group" id="recFilterGroup">
        <button class="pill active" onclick="filterRecords('all', this)">全部</button>
        <button class="pill" onclick="filterRecords('accounting', this)">💰 記帳</button>
        <button class="pill" onclick="filterRecords('intake', this)">🍽️ 飲食</button>
        <button class="pill" onclick="filterRecords('inventory', this)">📦 庫存</button>
        <button class="pill" onclick="filterRecords('health', this)">❤️ 健康</button>
        <button class="pill" onclick="filterRecords('skincare', this)">✨ 護膚</button>
      </div>
      <div id="invSummaryBox" class="hidden"></div>
      <div id="recordList"><div class="muted">載入中...</div></div>
    </div>
  </div>
'''
# === END: genie_app.py (第 5 段 - Record 介面純圖示 📷 拍照 + 🖼️ 選圖與無捲軸預覽框 HTML) ===




# === START: genie_app.py (第 6 段 - 共用 To-Do 與 Notes 分頁及底部 3 分頁導航列 HTML) ===
GENIE_HTML_TABS = r'''  <div id="page-todo" class="page">
''' + TODO_HTML_CARD + r'''
  </div>

  <div id="page-notes" class="page">
''' + NOTES_HTML_CARD + r'''
  </div>
</div>

<nav class="bottom-nav">
  <button class="nav-btn active" onclick="switchTab('record', this)"><span class="ico">📝</span>Record</button>
  <button class="nav-btn" onclick="switchTab('todo', this)"><span class="ico">📌</span>To-Do</button>
  <button class="nav-btn" onclick="switchTab('notes', this)"><span class="ico">📂</span>Notes</button>
</nav>
'''
# === END: genie_app.py (第 6 段 - 共用 To-Do 與 Notes 分頁及底部 3 分頁導航列 HTML) ===


# === START: genie_app.py (第 7 段 - 前端 JS 核心狀態、PIN 驗證、Tag 快捷與儀表板載入) ===
GENIE_JS_CORE = r'''<script>
const BASE_PATH = "/genie";
let APP_PIN = localStorage.getItem("genie_pin") || "";
let DASH_DATA = { records: [], inventory_summary: [], todos: [], todo_lists: [], notes: [], tags: [] };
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
  localStorage.setItem("genie_theme", isDark ? "dark" : "light");
  document.getElementById("themeBtn").textContent = isDark ? "☀️" : "🌙";
}

function initTheme() {
  if (localStorage.getItem("genie_theme") === "dark") {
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
    renderTagManageList();
    m.classList.remove("hidden");
  } else {
    m.classList.add("hidden");
  }
}

function toggleTagCategory(cat) {
  const chipEl = document.getElementById("tagChipList");
  if (!chipEl) return;
  if (ACTIVE_TAG_CAT === cat) {
    ACTIVE_TAG_CAT = "";
    chipEl.classList.add("hidden");
    renderTags();
    return;
  }
  ACTIVE_TAG_CAT = cat;
  renderTags();
  const tags = DASH_DATA.tags || [];
  const matched = tags.map((t, i) => ({ ...t, _idx: i }))
    .filter(t => (t.category || "未分類") === cat);
  chipEl.innerHTML = matched.map(t =>
    '<button type="button" class="pill" style="padding:4px 10px;" onclick="applyTagTemplate(' + t._idx + ')">' + t.name + '</button>'
  ).join("");
  chipEl.classList.remove("hidden");
}

function applyTagTemplate(idx) {
  const tg = (DASH_DATA.tags || [])[idx];
  if (!tg) return;
  const box = document.getElementById("smartInput");
  const tpl = tg.template || tg.name || "";
  const cur = box.value;
  const prefix = cur && !cur.endsWith("\n") ? cur + "\n" : cur;
  box.value = prefix + tpl;
  box.focus();
  const c1 = tpl.indexOf("：");
  const c2 = tpl.indexOf(":");
  let pos = -1;
  if (c1 !== -1 && c2 !== -1) pos = Math.min(c1, c2);
  else if (c1 !== -1) pos = c1;
  else if (c2 !== -1) pos = c2;
  if (pos !== -1) {
    const targetPos = prefix.length + pos + 1;
    box.setSelectionRange(targetPos, targetPos);
  }
  ACTIVE_TAG_CAT = "";
  const chipEl = document.getElementById("tagChipList");
  if (chipEl) chipEl.classList.add("hidden");
  renderTags();
}

function renderTags() {
  const catEl = document.getElementById("tagCatList");
  if (!catEl) return;
  const tags = DASH_DATA.tags || [];
  if (!tags.length) {
    catEl.innerHTML = '<span class="muted">暫無常用字眼，按右上「+ 管理 Tag」新增</span>';
    return;
  }
  const cats = [...new Set(tags.map(t => t.category || "未分類"))];
  catEl.innerHTML = cats.map(c => {
    const isAct = ACTIVE_TAG_CAT === c ? " active" : "";
    return '<button type="button" class="pill' + isAct + '" style="padding:4px 12px;" onclick="toggleTagCategory(\'' + c.replace(/'/g, "\\'") + '\')">' + c + '</button>';
  }).join("");
}

function renderTagManageList() {
  const listEl = document.getElementById("tagManageList");
  if (!listEl) return;
  const tags = DASH_DATA.tags || [];
  if (!tags.length) {
    listEl.innerHTML = '<div class="muted">暫無 Tag 模板</div>';
    return;
  }
  listEl.innerHTML = tags.map(t => '<div class="list-item"><div style="flex:1;"><div style="font-weight:700;font-size:13px;">' + t.name + ' <span class="badge">' + (t.category || "未分類") + '</span></div><div class="muted" style="margin-top:2px;">' + (t.template || "") + '</div></div><button class="btn btn-danger btn-sm" onclick="deleteTag(\'' + t.id + '\')">刪除</button></div>').join("");
}

async function addNewTag() {
  const name = document.getElementById("newTagName").value.trim();
  const template = document.getElementById("newTagTpl").value.trim();
  const category = document.getElementById("newTagCat").value.trim();
  if (!name) return alert("請輸入按鈕名稱");
  setSync("新增 Tag...");
  await fetch(BASE_PATH + "/api/tags", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "add", name, template: template || name, category })
  });
  document.getElementById("newTagName").value = "";
  document.getElementById("newTagTpl").value = "";
  document.getElementById("newTagCat").value = "";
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
      localStorage.setItem("genie_pin", APP_PIN);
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
      tags: data.tags || []
    };
    renderTags();
    renderRecords();
    renderTodos();
    renderNotes();
    setSync("已同步");
  } catch (e) {
    setSync("離線", false);
  }
}
'''
# === END: genie_app.py (第 7 段 - 前端 JS 核心狀態、PIN 驗證、Tag 快捷與儀表板載入) ===



# === START: genie_app.py (第 8A 段 - 前端 JS 多筆純文字預覽格式與解析 支援數量單價總金額) ===
GENIE_JS_RECORD = r'''
function formatItemsToLines(items) {
  return items.map(it => {
    const c = it.category || "accounting";
    const d = it.date || new Date().toISOString().slice(0, 10);
    if (c === "intake") {
      return "[intake] " + d + " | " + (it.item || "") + " | " + (it.qty ?? 1) + " | " + (it.unit || "份");
    }
    if (c === "inventory") {
      return "[inventory] " + d + " | " + (it.item || "") + " | " + (it.sub_cat || "") + " | " + (it.qty || 1) + " | " + (it.note || "件");
    }
    if (c === "health") {
      return "[health] " + d + " | " + (it.item || "") + " | " + (it.sub_cat || "Body Measurement") + " | " + (it.note || "");
    }
    if (c === "skincare") {
      return "[skincare] " + d + " | " + (it.item || "") + " | " + (it.sub_cat || "晚") + " | " + (it.note || "");
    }
    const q = Number(it.qty || 1) || 1;
    let u = Number(it.unit_price || 0) || 0;
    let a = Number(it.amount || 0) || 0;
    if (u > 0 && a <= 0) a = Number((q * u).toFixed(2));
    else if (a > 0 && u <= 0) u = Number((a / q).toFixed(2));
    return "[accounting] " + d + " | " + (it.item || "") + " | " + (it.sub_cat || "食") + " | 數量:" + q + " | 單價:" + u + " | 總金額:" + a + " | " + (it.note || "八達通");
  }).join("\n");
}

function parseLinesToItems(rawText) {
  return rawText.split("\n").map(l => l.trim()).filter(Boolean).map(line => {
    const m = line.match(/^\[([a-zA-Z]+)\]\s*([^|]+)\|(.*)$/);
    if (!m) {
      return { category: "accounting", date: new Date().toISOString().slice(0, 10), item: line, qty: 1, unit_price: 0, amount: 0 };
    }
    const cat = m[1].trim().toLowerCase();
    const date = m[2].trim();
    const p = m[3].split("|").map(x => x.trim());
    if (cat === "intake") {
      return {
        category: "intake",
        date,
        item: p[0] || "",
        qty: p[1] !== undefined && p[1] !== "" ? Number(p[1]) : 1,
        unit: p[2] || "份"
      };
    }
    if (cat === "inventory") {
      return { category: "inventory", date, item: p[0] || "", sub_cat: p[1] || "", qty: Number(p[2] || 1), note: p[3] || "件" };
    }
    if (cat === "health") {
      return { category: "health", date, item: p[0] || "", sub_cat: p[1] || "Body Measurement", note: p[2] || "" };
    }
    if (cat === "skincare") {
      return { category: "skincare", date, item: p[0] || "", sub_cat: p[1] || "晚", note: p[2] || "" };
    }
    if (p.length >= 6) {
      const q = Number((p[2] || "1").replace(/^數量:/, "")) || 1;
      const u = Number((p[3] || "0").replace(/^單價:/, "")) || 0;
      const a = Number((p[4] || "0").replace(/^總金額:/, "")) || 0;
      return { category: "accounting", date, item: p[0] || "", sub_cat: p[1] || "食", qty: q, unit_price: u, amount: a, note: p[5] || "八達通" };
    }
    return { category: "accounting", date, item: p[0] || "", sub_cat: p[1] || "食", qty: 1, unit_price: 0, amount: Number(p[2] || 0), note: p[3] || "八達通" };
  });
}
'''
# === END: genie_app.py (第 8A 段 - 前端 JS 多筆純文字預覽格式與解析 支援數量單價總金額) ===



# === START: genie_app.py (第 8B 段 - 前端 JS 呼叫共用小標題表單渲染、庫存總覽小卡與近期紀錄列表) ===
GENIE_JS_RECORD_LIST = r'''
const GENIE_EDIT_SCHEMAS = {
  accounting: [
    [["date", "日期", "date"], ["sub_cat", "消費類別", "text"]],
    [["item", "項目名稱", "text"]],
    [["qty", "數量", "number"], ["unit_price", "單價", "number"], ["amount", "總金額", "number"]],
    [["payment", "付款方式", "text"]]
  ],
  intake: [
    [["date", "日期", "date"], ["time", "時間 (HH:MM)", "text"]],
    [["item", "進食物", "text"]],
    [["qty", "份量", "text"], ["unit", "單位", "text"]]
  ],
  inventory: [
    [["date", "日期", "date"], ["brand", "牌子", "text"]],
    [["item", "項目名稱", "text"]],
    [["qty", "出入庫數量", "number"], ["unit", "單位", "text"], ["remain", "剩餘數量", "number"]]
  ],
  health: [
    [["date", "日期", "date"], ["sub_cat", "測量類別", "text"]],
    [["item", "測量項目", "text"], ["value", "數值", "text"]]
  ],
  skincare: [
    [["date", "日期", "date"], ["ampm", "早/晚", "text"]],
    [["product", "使用產品", "text"], ["mode", "儀器模式", "text"]],
    [["condition", "皮膚狀況", "text"]]
  ]
};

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
  const cat = r.category || "accounting";
  document.getElementById("editRowId").value = r.row_id || "";
  document.getElementById("editCategory").value = cat;
  document.getElementById("editModalTitle").textContent = "✏️ 修改紀錄（" + (r.cat_label || cat) + "）";
  const schema = GENIE_EDIT_SCHEMAS[cat] || GENIE_EDIT_SCHEMAS.accounting;
  document.getElementById("editDynamicFields").innerHTML = renderLabeledSchema(schema, f);
  document.getElementById("editRecMask").classList.remove("hidden");
}

async function saveEditedRecord() {
  const cat = document.getElementById("editCategory").value;
  const g = id => (document.getElementById(id) ? document.getElementById(id).value.trim() : "");
  let fields = {};
  if (cat === "accounting") fields = { date: g("ef_date"), sub_cat: g("ef_sub_cat"), item: g("ef_item"), qty: Number(g("ef_qty") || 1), unit_price: Number(g("ef_unit_price") || 0), amount: Number(g("ef_amount") || 0), payment: g("ef_payment") };
  else if (cat === "intake") fields = { date: g("ef_date"), time: g("ef_time"), item: g("ef_item"), qty: g("ef_qty") || "1", unit: g("ef_unit") || "份" };
  else if (cat === "inventory") fields = { date: g("ef_date"), item: g("ef_item"), brand: g("ef_brand"), qty: Number(g("ef_qty") || 0), unit: g("ef_unit"), remain: g("ef_remain") };
  else if (cat === "health") fields = { date: g("ef_date"), sub_cat: g("ef_sub_cat"), item: g("ef_item"), value: g("ef_value") };
  else fields = { date: g("ef_date"), ampm: g("ef_ampm"), product: g("ef_product"), mode: g("ef_mode"), condition: g("ef_condition") };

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
'''
# === END: genie_app.py (第 8B 段 - 前端 JS 呼叫共用小標題表單渲染、庫存總覽小卡與近期紀錄列表) ===



# === START: genie_app.py (第 9 段 - 前端初始化、SW 註冊與 /app 頁面組裝路由) ===
GENIE_JS_INIT = r'''
document.addEventListener("DOMContentLoaded", () => {
  initTheme();
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/genie/sw.js").catch(() => {});
  }
  const todayInput = document.getElementById("recDate");
  if (todayInput) todayInput.value = new Date().toISOString().slice(0, 10);
  if (APP_PIN) {
    document.getElementById("pinMask").classList.add("hidden");
    loadDash(false);
  }
});
</script>
</body>
</html>
'''

@genie_bp.route("/app")
def genie_app_page():
    full_html = (
        GENIE_HTML_HEAD
        + GENIE_HTML_TOP
        + GENIE_HTML_RECORD
        + GENIE_HTML_TABS
        + GENIE_JS_CORE
        + RECORD_JS_COMMON
        + INVENTORY_JS_HELPER
        + GENIE_JS_RECORD
        + GENIE_JS_RECORD_LIST
        + TODO_JS_LOGIC
        + NOTES_JS_LOGIC
        + GENIE_JS_INIT
    )
    return Response(full_html, mimetype="text/html")
# === END: genie_app.py (第 9 段 - 前端初始化、SW 註冊與 /app 頁面組裝路由) ===


