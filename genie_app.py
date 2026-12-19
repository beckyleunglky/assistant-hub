# === START: genie_app.py (第 1 段 - 藍圖設定、PIN 驗證與對齊 Genie 8 張分頁完整欄位讀取) ===
import os
import re
import json
from flask import Blueprint, request, jsonify, redirect, Response
from shared_core import (
    genie_gas,
    ask_ai,
    safe_json_extract,
    get_hk_date_str,
    get_hk_time_str,
    get_hk_iso_str,
)

genie_bp = Blueprint("genie", __name__)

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

@genie_bp.route("/")
def genie_root():
    return redirect("/genie/app")

@genie_bp.route("/manifest.json")
def genie_manifest():
    manifest = {
        "name": "Genie 生活總管",
        "short_name": "Genie",
        "start_url": "/genie/app",
        "scope": "/genie/",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": "#0f172a",
        "icons": [
            {
                "src": "data:image/svg+xml,<svg xmlns='http://w3.org' viewBox='0 0 100 100'><rect width='100' height='100' rx='22' fill='%230f172a'/><text x='50' y='68' font-size='55' text-anchor='middle'>🧞</text></svg>",
                "sizes": "192x192",
                "type": "image/svg+xml"
            }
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
        "chat_logs",
        "tags"
    ]
    sheets = genie_gas.read_multi_sheets(target_sheets, use_cache=not force)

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
        portion_s = str(r.get("份量") or "")
        prot_s = str(r.get("蛋白質") or "")
        iron_s = str(r.get("鐵質") or "")
        kcal_s = str(r.get("熱量") or "")
        nutri = [x for x in [portion_s, f"蛋:{prot_s}" if prot_s else "", f"鐵:{iron_s}" if iron_s else "", kcal_s] if x]
        records.append({
            "row_id": r["row_id"],
            "category": "intake",
            "cat_label": "🍽️ 飲食",
            "date": d_str,
            "item": food_s,
            "amount": 0,
            "sub_cat": t_str,
            "note": " · ".join(nutri),
            "fields": {
                "date": d_str, "time": t_str, "item": food_s,
                "portion": portion_s, "protein": prot_s, "iron": iron_s, "kcal": kcal_s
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

    todos = []
    todo_lists = ["一般"]
    for t in reversed(_rows_to_dicts(sheets.get("to-do", []), "to-do")):
        status_raw = str(t.get("狀態(todo/done)") or "").strip().lower()
        if status_raw == "deleted":
            continue
        list_name = str(t.get("List") or "一般").strip() or "一般"
        if list_name not in todo_lists:
            todo_lists.append(list_name)
        text_val = str(t.get("事項內容") or "").strip()
        if not text_val or text_val == "__LIST__":
            continue
        todos.append({
            "row_id": t["row_id"],
            "text": text_val,
            "due": str(t.get("執行時間(YYYY-MM-DD HH:mm)") or "")[:16],
            "tag": list_name,
            "done": status_raw == "done"
        })

    proj_map = {}
    for c in _rows_to_dicts(sheets.get("chat_logs", []), "chat_logs"):
        pid = str(c.get("ProjectID") or "").strip()
        pname = str(c.get("Project名") or pid).strip()
        if pid and pid not in proj_map:
            proj_map[pid] = {
                "row_id": c["row_id"],
                "project_id": pid,
                "name": pname,
                "status": "進行中",
                "note": str(c.get("人設指令") or "")[:80]
            }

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
        "todos": todos,
        "todo_lists": todo_lists,
        "projects": list(proj_map.values()),
        "tags": tags,
        "settings": {}
    })
# === END: genie_app.py (第 1 段 - 藍圖設定、PIN 驗證與對齊 Genie 8 張分頁完整欄位讀取) ===



# === START: genie_app.py (第 2A 段 - AI 多筆拆解、批量寫入、獨立欄位編輯與刪除 API) ===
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
    if not text:
        return jsonify({"ok": False, "error": "請輸入內容"}), 400

    today = get_hk_date_str()
    now_time = get_hk_time_str()
    sys_prompt = (
        f"你是 Genie 生活資料庫解析助手。今天香港日期 {today}，時間 {now_time}。"
        "使用者可能一次輸入多項食物、多筆消費或混合紀錄，請全部拆成獨立項目，回傳 JSON：{\"items\": [...] }。"
        "5 類格式："
        "1) accounting: {\"category\":\"accounting\",\"date\":\"YYYY-MM-DD\",\"sub_cat\":\"食|行|住|Kids|通訊|醫療|購物\",\"item\":\"項目\",\"qty\":1,\"amount\":總金額,\"note\":\"付款方式\"}"
        "2) intake: {\"category\":\"intake\",\"date\":\"YYYY-MM-DD\",\"sub_cat\":\"份量\",\"item\":\"食物\",\"protein\":\"Xg\",\"iron\":\"Xmg\",\"kcal\":\"Xkcal\"}"
        "3) inventory: {\"category\":\"inventory\",\"date\":\"YYYY-MM-DD\",\"sub_cat\":\"牌子\",\"item\":\"物品\",\"qty\":數量,\"note\":\"單位\"}"
        "4) health: {\"category\":\"health\",\"date\":\"YYYY-MM-DD\",\"sub_cat\":\"Body Measurement\",\"item\":\"指標\",\"note\":\"數值連單位\"}"
        "5) skincare: {\"category\":\"skincare\",\"date\":\"YYYY-MM-DD\",\"sub_cat\":\"早|晚\",\"item\":\"產品或儀器\",\"note\":\"皮膚狀況\"}"
        "食物請合理估算蛋白質、鐵質與熱量。只輸出純 JSON。"
    )

    ai_res = ask_ai(text, system_prompt=sys_prompt, json_mode=True, prefer=prefer)
    if not ai_res.get("ok"):
        return jsonify({"ok": False, "error": ai_res.get("error", "AI 解析失敗")}), 500

    parsed = safe_json_extract(ai_res.get("text", ""))
    if not parsed:
        return jsonify({"ok": False, "error": "AI 回傳格式無法解析"}), 500

    items = parsed.get("items") if isinstance(parsed, dict) else parsed
    if not isinstance(items, list):
        items = [parsed] if isinstance(parsed, dict) else []

    return jsonify({"ok": True, "engine": ai_res.get("engine"), "items": items})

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
            res = _update_row_by_id(row_id, [
                f.get("date", ""), f.get("sub_cat", ""), f.get("item", ""),
                f.get("qty", 1), f.get("unit_price", 0), f.get("amount", 0), f.get("payment", "")
            ])
        elif sheet == "intake":
            res = _update_row_by_id(row_id, [
                f.get("date", ""), f.get("time", ""), f.get("item", ""),
                f.get("portion", ""), f.get("protein", ""), f.get("iron", ""), f.get("kcal", "")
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

    now_time = get_hk_time_str()
    grouped = {}
    for it in items:
        cat = str(it.get("category") or "accounting").strip().lower()
        date_str = str(it.get("date") or get_hk_date_str()).strip()
        item_name = str(it.get("item") or "").strip()
        if not item_name:
            continue
        sub_cat = str(it.get("sub_cat") or "").strip()
        note = str(it.get("note") or "").strip()

        if cat in ("intake", "diet"):
            prot = str(it.get("protein") or "").strip()
            iron = str(it.get("iron") or "").strip()
            kcal = str(it.get("kcal") or "").strip()
            if not kcal and it.get("amount"):
                kcal = f"{it.get('amount')}kcal"
            grouped.setdefault("intake", []).append([date_str, now_time, item_name, sub_cat or "1份", prot, iron, kcal])
        elif cat == "inventory":
            qty = it.get("qty") if it.get("qty") is not None else (it.get("amount") or 1)
            grouped.setdefault("Inventory", []).append([date_str, item_name, sub_cat, qty, note or "件", qty])
        elif cat in ("health", "medical"):
            val_str = note if note else str(it.get("amount") or "")
            grouped.setdefault("medical record", []).append([date_str, sub_cat or "Body Measurement", item_name, val_str])
        elif cat == "skincare":
            grouped.setdefault("skincare", []).append([date_str, sub_cat or "晚", item_name, "", note])
        else:
            qty = it.get("qty") or 1
            amt = it.get("amount") or 0
            unit_p = round(float(amt) / float(qty), 2) if qty and amt else amt
            grouped.setdefault("accounting", []).append([date_str, sub_cat or "食", item_name, qty, unit_p, amt, note or "八達通", 0])

    for sheet_name, rows in grouped.items():
        genie_gas.post_json({"sheet": sheet_name, "action": "append", "rows": rows})

    return jsonify({"ok": True, "saved_count": sum(len(v) for v in grouped.values())})
# === END: genie_app.py (第 2A 段 - AI 多筆拆解、批量寫入、獨立欄位編輯與刪除 API) ===



# === START: genie_app.py (第 2B 段 - Tags 增刪改、To-Do、Project 與 Chat API) ===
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
    if body.get("sub_action") == "toggle":
        new_status = "done" if body.get("done") else "todo"
        res = _update_row_by_id(body.get("row_id"), [None, None, new_status])
        return jsonify({"ok": True, "res": res})

    due_val = str(body.get("due") or get_hk_date_str()).strip()
    if len(due_val) == 10:
        due_val = f"{due_val} 09:00"
    text_val = str(body.get("text") or "").strip()
    tag_val = str(body.get("tag") or "").strip()
    created_at = get_hk_iso_str()[:16]

    row = [due_val, text_val, "todo", created_at, tag_val]
    res = genie_gas.post_json({"sheet": "to-do", "action": "append", "rows": [row]})
    return jsonify({"ok": True, "res": res})

@genie_bp.route("/api/project", methods=["POST"])
def genie_project():
    if not _check_genie_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    name = str(body.get("name") or "").strip()
    note = str(body.get("note") or "").strip()
    pid = name.lower().replace(" ", "_")[:20] or "proj"
    row = [pid, name, note, "u", f"建立新專案：{name}", get_hk_iso_str()[:16]]
    res = genie_gas.post_json({"sheet": "chat_logs", "action": "append", "rows": [row]})
    return jsonify({"ok": True, "res": res})

@genie_bp.route("/api/settings", methods=["POST"])
def genie_settings():
    if not _check_genie_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    return jsonify({"ok": True})

@genie_bp.route("/api/chat", methods=["POST"])
def genie_chat():
    if not _check_genie_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    message = str(body.get("message", "")).strip()
    prefer = str(body.get("engine", "gemini")).strip().lower()
    core_prompt = str(body.get("core_prompt", "")).strip()
    context_summary = str(body.get("context", "")).strip()

    if not message:
        return jsonify({"ok": False, "error": "請輸入對話內容"}), 400

    sys_prompt = (
        f"你是 Genie 個人生活與財務智能總管，目前香港時間：{get_hk_iso_str()}。"
        f"{core_prompt}\n"
        f"以下是使用者近期的生活資料摘要供參考：\n{context_summary}\n"
        "請用自然、精簡且貼心的繁體中文回答。"
    )

    ai_res = ask_ai(message, system_prompt=sys_prompt, json_mode=False, prefer=prefer)
    if not ai_res.get("ok"):
        return jsonify({"ok": False, "error": ai_res.get("error", "對話失敗")}), 500

    return jsonify({"ok": True, "engine": ai_res.get("engine"), "reply": ai_res.get("text")})
# === END: genie_app.py (第 2B 段 - Tags 增刪改、To-Do、Project 與 Chat API) ===



# === START: genie_app.py (第 3 段 - HTML 頭部與雙主題 CSS 樣式) ===
GENIE_HTML_HEAD = r"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>Genie 生活總管</title>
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
.bottom-nav { position: fixed; bottom: 0; left: 0; right: 0; z-index: 40; background: var(--card); border-top: 1px solid var(--border); display: grid; grid-template-columns: repeat(4, 1fr); height: 62px; }
.nav-btn { border: none; background: transparent; color: var(--muted); display: flex; flex-direction: column; align-items: center; justify-content: center; font-size: 11px; font-weight: 600; gap: 3px; cursor: pointer; }
.nav-btn span.ico { font-size: 18px; }
.nav-btn.active { color: var(--primary); }
.page { display: none; }
.page.active { display: block; }
.modal-mask { position: fixed; inset: 0; background: rgba(15,23,42,0.75); z-index: 100; display: flex; align-items: center; justify-content: center; padding: 16px; }
.modal-box { background: var(--card); border: 1px solid var(--border); border-radius: 16px; padding: 20px; width: 100%; max-width: 380px; }
.chat-box { max-height: 52vh; overflow-y: auto; display: flex; flex-direction: column; gap: 10px; margin-bottom: 10px; }
.msg { padding: 10px 12px; border-radius: 12px; font-size: 14px; line-height: 1.5; white-space: pre-wrap; max-width: 88%; }
.msg.user { align-self: flex-end; background: var(--primary); color: #fff; }
.msg.bot { align-self: flex-start; background: var(--bg); border: 1px solid var(--border); }
.muted { color: var(--muted); font-size: 12px; }
.hidden { display: none !important; }
</style>
</head>
"""
# === END: genie_app.py (第 3 段 - HTML 頭部與雙主題 CSS 樣式) ===


# === START: genie_app.py (第 4 段 - PIN 驗證彈窗、Core 設定彈窗、Tag 管理彈窗與頂部導航列) ===
GENIE_HTML_TOP = r"""<body>

<div id="pinMask" class="modal-mask">
  <div class="modal-box">
    <div style="font-size:18px;font-weight:800;margin-bottom:6px;">🧞 Genie 驗證</div>
    <div class="muted" style="margin-bottom:14px;">請輸入 Genie 專用 PIN 碼解鎖系統</div>
    <input type="password" id="pinInput" inputmode="numeric" placeholder="輸入 PIN 碼" style="margin-bottom:10px;text-align:center;font-size:18px;letter-spacing:4px;" onkeydown="if(event.key==='Enter')submitPin()">
    <button class="btn" style="width:100%;" onclick="submitPin()">解鎖進入</button>
    <div id="pinErr" class="muted" style="color:var(--danger);margin-top:8px;text-align:center;"></div>
  </div>
</div>

<div id="coreMask" class="modal-mask hidden">
  <div class="modal-box" style="max-width:460px;">
    <div style="font-size:16px;font-weight:800;margin-bottom:8px;">⚙️ Core 核心設定與工具</div>
    <div class="muted" style="margin-bottom:6px;">AI 個人化指示（System Prompt）</div>
    <textarea id="corePromptInput" placeholder="例如：請用廣東話回覆，記帳一律以港幣計算..."></textarea>
    <div class="row" style="margin-top:10px;justify-content:flex-end;">
      <button class="btn btn-sub btn-sm" onclick="toggleCore(false)">關閉</button>
      <button class="btn btn-sm" onclick="saveCoreSettings()">儲存設定</button>
    </div>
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
  <div class="brand">🧞 Genie <span class="badge" id="syncBadge">就緒</span></div>
  <div class="top-actions">
    <a href="https://google.com" target="_blank" class="icon-btn">✨ Gemini</a>
    <button class="icon-btn" onclick="toggleCore(true)">⚙️</button>
    <button class="icon-btn" onclick="toggleTheme()" id="themeBtn">🌙</button>
    <button class="icon-btn" onclick="loadDash(true)">🔄</button>
  </div>
</div>
"""
# === END: genie_app.py (第 4 段 - PIN 驗證彈窗、Core 設定彈窗、Tag 管理彈窗與頂部導航列) ===


# === START: genie_app.py (第 5 段 - Record 極簡介面與動態獨立欄位編輯刪除彈窗 HTML) ===
GENIE_HTML_RECORD = r"""<div id="editRecMask" class="modal-mask hidden">
  <div class="modal-box" style="max-width:440px;">
    <div style="font-size:16px;font-weight:800;margin-bottom:10px;" id="editModalTitle">✏️ 修改紀錄內容</div>
    <input type="hidden" id="editRowId">
    <input type="hidden" id="editCategory">
    <div id="editDynamicFields"></div>
    <div class="row" style="margin-top:12px;margin-bottom:0;justify-content:space-between;align-items:center;">
      <button class="btn btn-danger btn-sm" onclick="deleteCurrentRecord()">🗑️ 刪除</button>
      <div style="display:flex;gap:8px;">
        <button class="btn btn-sub btn-sm" onclick="closeEditModal()">取消</button>
        <button class="btn btn-sm" style="background:var(--success);" onclick="saveEditedRecord()">儲存修改</button>
      </div>
    </div>
  </div>
</div>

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
      <textarea id="smartInput" placeholder="輸入內容..."></textarea>
      <div class="row" style="margin-top:8px;">
        <button class="btn" style="flex:1;" onclick="aiParseInput()">解析預覽</button>
        <button class="btn btn-sub" onclick="clearPreviewBox()">清除</button>
      </div>
      <div id="previewBox" class="hidden" style="margin-top:12px;padding-top:12px;border-top:1px dashed var(--border);">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
          <span style="font-size:13px;font-weight:700;" id="previewTitle">📋 解析結果（共 0 項）</span>
          <span class="muted">可直接改字</span>
        </div>
        <textarea id="previewTextArea" style="min-height:115px;font-size:13px;line-height:1.55;"></textarea>
        <button class="btn" style="width:100%;margin-top:8px;background:var(--success);" onclick="confirmSaveRecord()">確認寫入 Google Sheet</button>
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
      <div id="recordList"><div class="muted">載入中...</div></div>
    </div>
  </div>
"""
# === END: genie_app.py (第 5 段 - Record 極簡介面與動態獨立欄位編輯刪除彈窗 HTML) ===



# === START: genie_app.py (第 6 段 - Chat 對話、To-Do 分頁籤、Proj 專案分頁與底部導航列 HTML) ===
GENIE_HTML_TABS = r'''  <div id="page-chat" class="page">
    <div class="card">
      <div class="card-title"><span>💬 Genie 智能管家對話</span><button class="btn btn-sub btn-sm" onclick="clearChat()">清空對話</button></div>
      <div class="chat-box" id="chatBox">
        <div class="msg bot">你好！我係 Genie，你可以問我近期開支統計、行程安排或者任何生活問題。</div>
      </div>
      <div class="row" style="margin-bottom:0;">
        <input type="text" id="chatInput" placeholder="輸入訊息..." onkeydown="if(event.key==='Enter')sendChat()">
        <button class="btn" style="width:auto;" onclick="sendChat()">發送</button>
      </div>
    </div>
  </div>

  <div id="page-todo" class="page">
    <div class="card">
      <div class="card-title">
        <span>📌 待辦分頁</span>
        <button class="btn btn-sub btn-sm" style="padding:3px 8px;font-size:11px;" onclick="createTodoList()">+ 新分頁</button>
      </div>
      <div class="pill-group" id="todoListTabs" style="margin-bottom:10px;"></div>
      <div class="row">
        <input type="text" id="todoText" placeholder="在目前分頁新增待辦..." onkeydown="if(event.key==='Enter')addTodo()">
        <input type="date" id="todoDue" style="max-width:140px;">
        <button class="btn" style="width:auto;" onclick="addTodo()">新增</button>
      </div>
      <div style="display:flex;justify-content:space-between;align-items:center;margin-top:8px;padding-top:8px;border-top:1px solid var(--border);">
        <span style="font-size:13px;font-weight:700;" id="todoCurrentTitle">全部待辦</span>
        <span class="muted" id="todoCount">0 項</span>
      </div>
      <div id="todoList" style="margin-top:6px;"><div class="muted">載入中...</div></div>
    </div>
  </div>

  <div id="page-proj" class="page">
    <div class="card">
      <div class="card-title"><span>📂 新增專案 / 目標</span></div>
      <div class="row">
        <input type="text" id="projName" placeholder="專案名稱">
        <select id="projStatus" style="max-width:130px;">
          <option value="進行中">進行中</option>
          <option value="規劃中">規劃中</option>
          <option value="已完成">已完成</option>
        </select>
      </div>
      <div class="row" style="margin-bottom:0;">
        <input type="text" id="projNote" placeholder="專案目標或備註">
        <button class="btn" style="width:auto;" onclick="addProject()">建立</button>
      </div>
    </div>
    <div class="card">
      <div class="card-title"><span>專案總覽</span><span class="muted" id="projCount">0 個</span></div>
      <div id="projList"><div class="muted">載入中...</div></div>
    </div>
  </div>
</div>

<nav class="bottom-nav">
  <button class="nav-btn active" onclick="switchTab('record', this)"><span class="ico">📝</span>Record</button>
  <button class="nav-btn" onclick="switchTab('chat', this)"><span class="ico">💬</span>Chat</button>
  <button class="nav-btn" onclick="switchTab('todo', this)"><span class="ico">📌</span>To-Do</button>
  <button class="nav-btn" onclick="switchTab('proj', this)"><span class="ico">📂</span>Proj</button>
</nav>
'''
# === END: genie_app.py (第 6 段 - Chat 對話、To-Do 分頁籤、Proj 專案分頁與底部導航列 HTML) ===



# === START: genie_app.py (第 7 段 - 前端 JS 核心狀態、PIN 驗證與分類摺疊 Tag 快捷) ===
GENIE_JS_CORE = r"""<script>
const BASE_PATH = "/genie";
let APP_PIN = localStorage.getItem("genie_pin") || "";
let DASH_DATA = { records: [], todos: [], projects: [], tags: [], settings: {} };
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

function toggleCore(show) {
  const m = document.getElementById("coreMask");
  if (!m) return;
  if (show) {
    document.getElementById("corePromptInput").value = (DASH_DATA.settings && DASH_DATA.settings.core_prompt) || "";
    m.classList.remove("hidden");
  } else {
    m.classList.add("hidden");
  }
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
    `<button type="button" class="pill" style="padding:4px 10px;" onclick="applyTagTemplate(${t._idx})">${t.name}</button>`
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
    return `<button type="button" class="pill${isAct}" style="padding:4px 12px;" onclick="toggleTagCategory('${c.replace(/'/g, "\\'")}')">${c}</button>`;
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
  listEl.innerHTML = tags.map(t => `<div class="list-item">
    <div style="flex:1;">
      <div style="font-weight:700;font-size:13px;">${t.name} <span class="badge">${t.category || "未分類"}</span></div>
      <div class="muted" style="margin-top:2px;">${t.template || ""}</div>
    </div>
    <button class="btn btn-danger btn-sm" onclick="deleteTag('${t.id}')">刪除</button>
  </div>`).join("");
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
      todos: data.todos || [],
      projects: data.projects || [],
      tags: data.tags || [],
      settings: data.settings || {}
    };
    renderTags();
    renderRecords();
    renderTodos();
    renderProjects();
    setSync("已同步");
  } catch (e) {
    setSync("離線", false);
  }
}
"""
# === END: genie_app.py (第 7 段 - 前端 JS 核心狀態、PIN 驗證與分類摺疊 Tag 快捷) ===


# === START: genie_app.py (第 8A 段 - 前端 JS 多筆純文字預覽與批量寫入) ===
GENIE_JS_RECORD = r"""
let PARSED_ITEMS = [];

function clearPreviewBox() {
  document.getElementById("smartInput").value = "";
  document.getElementById("previewBox").classList.add("hidden");
  document.getElementById("previewTextArea").value = "";
  PARSED_ITEMS = [];
}

function formatItemsToLines(items) {
  return items.map(it => {
    const c = it.category || "accounting";
    const d = it.date || new Date().toISOString().slice(0, 10);
    if (c === "intake") return `[intake] ${d} | ${it.item || ""} | ${it.sub_cat || "1份"} | 蛋:${it.protein || ""} | 鐵:${it.iron || ""} | ${it.kcal || ""}`;
    if (c === "inventory") return `[inventory] ${d} | ${it.item || ""} | ${it.sub_cat || ""} | ${it.qty || 1} | ${it.note || "件"}`;
    if (c === "health") return `[health] ${d} | ${it.item || ""} | ${it.sub_cat || "Body Measurement"} | ${it.note || ""}`;
    if (c === "skincare") return `[skincare] ${d} | ${it.item || ""} | ${it.sub_cat || "晚"} | ${it.note || ""}`;
    return `[accounting] ${d} | ${it.item || ""} | ${it.sub_cat || "食"} | ${it.amount || 0} | ${it.note || "八達通"}`;
  }).join("\n");
}

function parseLinesToItems(rawText) {
  return rawText.split("\n").map(l => l.trim()).filter(Boolean).map(line => {
    const m = line.match(/^\[([a-zA-Z]+)\]\s*([^|]+)\|(.*)$/);
    if (!m) return { category: "accounting", date: new Date().toISOString().slice(0, 10), item: line, amount: 0 };
    const cat = m[1].trim().toLowerCase();
    const date = m[2].trim();
    const p = m[3].split("|").map(x => x.trim());
    if (cat === "intake") return { category: "intake", date, item: p[0] || "", sub_cat: p[1] || "1份", protein: (p[2] || "").replace(/^蛋:/, ""), iron: (p[3] || "").replace(/^鐵:/, ""), kcal: p[4] || "" };
    if (cat === "inventory") return { category: "inventory", date, item: p[0] || "", sub_cat: p[1] || "", qty: Number(p[2] || 1), note: p[3] || "件" };
    if (cat === "health") return { category: "health", date, item: p[0] || "", sub_cat: p[1] || "Body Measurement", note: p[2] || "" };
    if (cat === "skincare") return { category: "skincare", date, item: p[0] || "", sub_cat: p[1] || "晚", note: p[2] || "" };
    return { category: "accounting", date, item: p[0] || "", sub_cat: p[1] || "食", amount: Number(p[2] || 0), note: p[3] || "八達通" };
  });
}

async function aiParseInput() {
  const text = document.getElementById("smartInput").value.trim();
  if (!text) return alert("請先輸入內容");
  setSync("解析中...");
  try {
    const res = await fetch(BASE_PATH + "/api/parse", { method: "POST", headers: apiHeaders(), body: JSON.stringify({ text }) });
    const out = await res.json();
    if (!out.ok) { setSync("解析失敗", false); return alert(out.error || "解析失敗"); }
    PARSED_ITEMS = out.items || [];
    document.getElementById("previewTitle").textContent = `📋 解析結果（共 ${PARSED_ITEMS.length} 項）`;
    document.getElementById("previewTextArea").value = formatItemsToLines(PARSED_ITEMS);
    document.getElementById("previewBox").classList.remove("hidden");
    setSync("已解析");
  } catch (e) { setSync("解析錯誤", false); }
}

async function confirmSaveRecord() {
  const items = parseLinesToItems(document.getElementById("previewTextArea").value.trim());
  if (!items.length) return alert("預覽內容不能為空");
  setSync("寫入中...");
  try {
    const res = await fetch(BASE_PATH + "/api/record", { method: "POST", headers: apiHeaders(), body: JSON.stringify({ items }) });
    const out = await res.json();
    if (!out.ok) { setSync("寫入失敗", false); return alert(out.error || "寫入失敗"); }
    clearPreviewBox();
    await loadDash(true);
  } catch (e) { setSync("連線失敗", false); }
}
"""
# === END: genie_app.py (第 8A 段 - 前端 JS 多筆純文字預覽與批量寫入) ===

# === START: genie_app.py (第 8B 段 - 前端 JS 獨立欄位編輯、刪除與近期紀錄渲染) ===
GENIE_JS_RECORD_LIST = r'''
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
  document.getElementById("editModalTitle").textContent = "修改紀錄（" + (r.cat_label || cat) + "）";
  const box = document.getElementById("editDynamicFields");

  if (cat === "accounting") {
    box.innerHTML = '<div class="row"><input type="date" id="ef_date" value="' + (f.date || "") + '"><input type="text" id="ef_sub_cat" placeholder="消費類別" value="' + (f.sub_cat || "") + '"></div><div class="row"><input type="text" id="ef_item" placeholder="項目名稱" value="' + (f.item || "") + '"></div><div class="row"><input type="number" id="ef_qty" placeholder="數量" value="' + (f.qty ?? 1) + '"><input type="number" id="ef_unit_price" placeholder="單價" value="' + (f.unit_price ?? 0) + '"><input type="number" id="ef_amount" placeholder="總金額" value="' + (f.amount ?? 0) + '"></div><div class="row"><input type="text" id="ef_payment" placeholder="付款方式" value="' + (f.payment || "") + '"></div>';
  } else if (cat === "intake") {
    box.innerHTML = '<div class="row"><input type="date" id="ef_date" value="' + (f.date || "") + '"><input type="text" id="ef_time" placeholder="時間 HH:MM" value="' + (f.time || "") + '"></div><div class="row"><input type="text" id="ef_item" placeholder="進食物" value="' + (f.item || "") + '"><input type="text" id="ef_portion" placeholder="份量" value="' + (f.portion || "") + '" style="max-width:120px;"></div><div class="row"><input type="text" id="ef_protein" placeholder="蛋白質" value="' + (f.protein || "") + '"><input type="text" id="ef_iron" placeholder="鐵質" value="' + (f.iron || "") + '"><input type="text" id="ef_kcal" placeholder="熱量" value="' + (f.kcal || "") + '"></div>';
  } else if (cat === "inventory") {
    box.innerHTML = '<div class="row"><input type="date" id="ef_date" value="' + (f.date || "") + '"><input type="text" id="ef_brand" placeholder="牌子" value="' + (f.brand || "") + '"></div><div class="row"><input type="text" id="ef_item" placeholder="項目" value="' + (f.item || "") + '"></div><div class="row"><input type="number" id="ef_qty" placeholder="出入庫數量" value="' + (f.qty ?? 0) + '"><input type="text" id="ef_unit" placeholder="單位" value="' + (f.unit || "") + '"><input type="number" id="ef_remain" placeholder="剩餘" value="' + (f.remain ?? "") + '"></div>';
  } else if (cat === "health") {
    box.innerHTML = '<div class="row"><input type="date" id="ef_date" value="' + (f.date || "") + '"><input type="text" id="ef_sub_cat" placeholder="類別" value="' + (f.sub_cat || "") + '"></div><div class="row"><input type="text" id="ef_item" placeholder="項目" value="' + (f.item || "") + '"><input type="text" id="ef_value" placeholder="數值" value="' + (f.value || "") + '"></div>';
  } else {
    box.innerHTML = '<div class="row"><input type="date" id="ef_date" value="' + (f.date || "") + '"><input type="text" id="ef_ampm" placeholder="早/晚" value="' + (f.ampm || "") + '"></div><div class="row"><input type="text" id="ef_product" placeholder="使用產品" value="' + (f.product || "") + '"><input type="text" id="ef_mode" placeholder="儀器mode" value="' + (f.mode || "") + '"></div><div class="row"><input type="text" id="ef_condition" placeholder="皮膚狀況" value="' + (f.condition || "") + '"></div>';
  }
  document.getElementById("editRecMask").classList.remove("hidden");
}

function closeEditModal() { document.getElementById("editRecMask").classList.add("hidden"); }

async function saveEditedRecord() {
  const cat = document.getElementById("editCategory").value;
  const g = id => (document.getElementById(id) ? document.getElementById(id).value.trim() : "");
  let fields = {};
  if (cat === "accounting") fields = { date: g("ef_date"), sub_cat: g("ef_sub_cat"), item: g("ef_item"), qty: Number(g("ef_qty") || 1), unit_price: Number(g("ef_unit_price") || 0), amount: Number(g("ef_amount") || 0), payment: g("ef_payment") };
  else if (cat === "intake") fields = { date: g("ef_date"), time: g("ef_time"), item: g("ef_item"), portion: g("ef_portion"), protein: g("ef_protein"), iron: g("ef_iron"), kcal: g("ef_kcal") };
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
# === END: genie_app.py (第 8B 段 - 前端 JS 獨立欄位編輯、刪除與近期紀錄渲染) ===


# === START: genie_app.py (第 9 段 - 前端 JS 對話、To-Do 分頁籤、Project 與 Core 設定儲存) ===
GENIE_JS_FEATURES = r'''
let CURRENT_TODO_LIST = "all";

function clearChat() { document.getElementById("chatBox").innerHTML = '<div class="msg bot">對話已清空，請問有咩可以幫到你？</div>'; }

async function sendChat() {
  const input = document.getElementById("chatInput");
  const msg = input.value.trim();
  if (!msg) return;
  input.value = "";
  const box = document.getElementById("chatBox");
  box.innerHTML += '<div class="msg user">' + msg + '</div>';
  box.scrollTop = box.scrollHeight;
  const summary = (DASH_DATA.records || []).slice(0, 15).map(r => r.date + ' [' + r.category + '] ' + r.item + ' $' + (r.amount || 0)).join("\n");
  try {
    const res = await fetch(BASE_PATH + "/api/chat", { method: "POST", headers: apiHeaders(), body: JSON.stringify({ message: msg, core_prompt: (DASH_DATA.settings && DASH_DATA.settings.core_prompt) || "", context: summary }) });
    const out = await res.json();
    box.innerHTML += '<div class="msg bot">' + (out.ok ? out.reply : ("錯誤：" + (out.error || "無法回覆"))) + '</div>';
    box.scrollTop = box.scrollHeight;
  } catch (e) { box.innerHTML += '<div class="msg bot">連線失敗，請稍後再試。</div>'; }
}

function selectTodoList(listName) {
  CURRENT_TODO_LIST = listName;
  renderTodos();
}

async function createTodoList() {
  const name = prompt("請輸入新 To-Do 分頁名稱（例如：Travel、工作、購物）：");
  if (!name || !name.trim()) return;
  const cleanName = name.trim();
  setSync("建立分頁...");
  await fetch(BASE_PATH + "/api/todo", { method: "POST", headers: apiHeaders(), body: JSON.stringify({ sub_action: "add", text: "__LIST__", due: "", tag: cleanName }) });
  CURRENT_TODO_LIST = cleanName;
  await loadDash(true);
}

async function addTodo() {
  const text = document.getElementById("todoText").value.trim();
  if (!text) return alert("請輸入待辦內容");
  const targetList = CURRENT_TODO_LIST === "all" ? "一般" : CURRENT_TODO_LIST;
  setSync("新增中...");
  await fetch(BASE_PATH + "/api/todo", { method: "POST", headers: apiHeaders(), body: JSON.stringify({ sub_action: "add", text, due: document.getElementById("todoDue").value, tag: targetList }) });
  document.getElementById("todoText").value = "";
  await loadDash(true);
}

async function toggleTodo(rowId, done) {
  setSync("更新中...");
  await fetch(BASE_PATH + "/api/todo", { method: "POST", headers: apiHeaders(), body: JSON.stringify({ sub_action: "toggle", row_id: rowId, done: !done }) });
  await loadDash(true);
}

function renderTodos() {
  const tabEl = document.getElementById("todoListTabs");
  const listEl = document.getElementById("todoList");
  const allTodos = DASH_DATA.todos || [];
  const lists = ["all", ...new Set(["一般", ...allTodos.map(t => t.tag || "一般")])];

  if (tabEl) {
    tabEl.innerHTML = lists.map(l => {
      const label = l === "all" ? "全部" : l;
      const act = CURRENT_TODO_LIST === l ? " active" : "";
      return '<button type="button" class="pill' + act + '" onclick="selectTodoList(\'' + l.replace(/'/g, "\\'") + '\')">' + label + '</button>';
    }).join("");
  }

  const titleEl = document.getElementById("todoCurrentTitle");
  if (titleEl) titleEl.textContent = CURRENT_TODO_LIST === "all" ? "全部待辦" : ("📌 " + CURRENT_TODO_LIST);

  const filtered = CURRENT_TODO_LIST === "all" ? allTodos : allTodos.filter(t => (t.tag || "一般") === CURRENT_TODO_LIST);
  document.getElementById("todoCount").textContent = filtered.length + " 項";
  if (!filtered.length) { listEl.innerHTML = '<div class="muted">此分頁暫無待辦事項</div>'; return; }
  listEl.innerHTML = filtered.map(t => {
    const isDone = Boolean(t.done);
    const badgeHtml = CURRENT_TODO_LIST === "all" ? '<span class="badge" style="margin-right:4px;">' + (t.tag || "一般") + '</span>' : "";
    return '<div class="list-item"><div style="flex:1;' + (isDone ? "text-decoration:line-through;opacity:0.55;" : "") + '"><div style="font-weight:600;font-size:14px;">' + badgeHtml + (t.text || "") + '</div><div class="muted">' + (t.due ? "📅 " + t.due : "") + '</div></div><button class="btn btn-sub btn-sm" onclick="toggleTodo(\'' + (t.row_id || "") + '\', ' + isDone + ')">' + (isDone ? "↩️" : "✅") + '</button></div>';
  }).join("");
}

async function addProject() {
  const name = document.getElementById("projName").value.trim();
  if (!name) return alert("請輸入專案名稱");
  setSync("建立中...");
  await fetch(BASE_PATH + "/api/project", { method: "POST", headers: apiHeaders(), body: JSON.stringify({ sub_action: "add", name, status: document.getElementById("projStatus").value, note: document.getElementById("projNote").value.trim() }) });
  document.getElementById("projName").value = "";
  document.getElementById("projNote").value = "";
  await loadDash(true);
}

function renderProjects() {
  const listEl = document.getElementById("projList");
  const projs = DASH_DATA.projects || [];
  document.getElementById("projCount").textContent = projs.length + " 個";
  if (!projs.length) { listEl.innerHTML = '<div class="muted">暫無專案</div>'; return; }
  listEl.innerHTML = projs.map(p => '<div class="list-item"><div style="flex:1;"><div style="font-weight:700;font-size:14px;"><span class="badge">' + (p.status || "進行中") + '</span> ' + (p.name || "") + '</div><div class="muted" style="margin-top:3px;">' + (p.note || "") + '</div></div></div>').join("");
}

async function saveCoreSettings() {
  const core_prompt = document.getElementById("corePromptInput").value.trim();
  setSync("儲存設定...");
  await fetch(BASE_PATH + "/api/settings", { method: "POST", headers: apiHeaders(), body: JSON.stringify({ core_prompt }) });
  toggleCore(false);
  await loadDash(true);
}
'''
# === END: genie_app.py (第 9 段 - 前端 JS 對話、To-Do 分頁籤、Project 與 Core 設定儲存) ===




# === START: genie_app.py (第 10 段 - 前端初始化與 /app 頁面組裝路由) ===
GENIE_JS_INIT = r'''
document.addEventListener("DOMContentLoaded", () => {
  initTheme();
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
        + GENIE_JS_RECORD
        + GENIE_JS_RECORD_LIST
        + GENIE_JS_FEATURES
        + GENIE_JS_INIT
    )
    return Response(full_html, mimetype="text/html")
# === END: genie_app.py (第 10 段 - 前端初始化與 /app 頁面組裝路由) ===
