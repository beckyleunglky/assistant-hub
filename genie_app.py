# === START: genie_app.py (第 1 段 - 藍圖設定、PIN 驗證與對齊 GAS_Genie 儀表板讀取) ===
import os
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
            row_obj[h.lower()] = val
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

    sheets = genie_gas.read_multi_sheets(["intake", "todo", "project", "settings"], use_cache=not force)

    raw_records = _rows_to_dicts(sheets.get("intake", []), "intake")
    records = []
    for r in reversed(raw_records):
        records.append({
            "row_id": r.get("row_id"),
            "category": r.get("category") or r.get("type") or r.get("分類") or "memo",
            "date": str(r.get("date") or r.get("日期") or "")[:10],
            "item": r.get("item") or r.get("title") or r.get("內容") or r.get("項目") or "",
            "amount": r.get("amount") or r.get("金額") or 0,
            "sub_cat": r.get("sub_cat") or r.get("tag") or r.get("子分類") or "",
            "note": r.get("note") or r.get("備註") or "",
            "star": str(r.get("star") or r.get("星標") or "").lower() in ("true", "1", "yes", "⭐")
        })

    raw_todos = _rows_to_dicts(sheets.get("todo", []), "todo")
    todos = []
    for t in reversed(raw_todos):
        todos.append({
            "row_id": t.get("row_id"),
            "text": t.get("text") or t.get("task") or t.get("item") or t.get("事項") or "",
            "due": str(t.get("due") or t.get("date") or t.get("到期日") or "")[:10],
            "tag": t.get("tag") or t.get("project") or t.get("標籤") or "",
            "done": str(t.get("done") or t.get("status") or t.get("完成") or "").lower() in ("true", "1", "done", "已完成")
        })

    raw_projs = _rows_to_dicts(sheets.get("project", []), "project")
    projects = []
    for p in reversed(raw_projs):
        projects.append({
            "row_id": p.get("row_id"),
            "name": p.get("name") or p.get("project") or p.get("title") or p.get("專案") or "",
            "status": p.get("status") or p.get("狀態") or "進行中",
            "note": p.get("note") or p.get("goal") or p.get("備註") or ""
        })

    settings = {}
    for s in _rows_to_dicts(sheets.get("settings", []), "settings"):
        k = str(s.get("key") or s.get("name") or "").strip()
        if k:
            settings[k] = s.get("value") or s.get("val") or ""

    return jsonify({
        "ok": True,
        "records": records,
        "todos": todos,
        "projects": projects,
        "settings": settings
    })
# === END: genie_app.py (第 1 段 - 藍圖設定、PIN 驗證與對齊 GAS_Genie 儀表板讀取) ===


# === START: genie_app.py (第 2 段 - 對齊 GAS_Genie 寫入與更新 API) ===
def _build_sheet_row(sheet_name, field_map):
    values = genie_gas.read_sheet(sheet_name, use_cache=True)
    if not values or not values[0]:
        return list(field_map.values())
    headers = [str(h).strip() for h in values[0]]
    row = []
    for h in headers:
        hl = h.lower()
        val = ""
        for k, v in field_map.items():
            if hl == k.lower() or h == k:
                val = v
                break
        row.append(val)
    return row

def _update_sheet_cell_by_row_id(row_id, updates_map):
    if not row_id or ":" not in str(row_id):
        return {"ok": False, "error": "Invalid row_id"}
    sheet_name, idx_str = str(row_id).split(":", 1)
    row_index = int(idx_str)
    values = genie_gas.read_sheet(sheet_name, use_cache=False)
    if not values or len(values) < row_index:
        return {"ok": False, "error": "Row not found"}
    headers = [str(h).strip() for h in values[0]]
    current_row = list(values[row_index - 1])
    while len(current_row) < len(headers):
        current_row.append("")
    for col_i, h in enumerate(headers):
        hl = h.lower()
        for k, v in updates_map.items():
            if hl == k.lower() or h == k:
                current_row[col_i] = v
                break
    return genie_gas.post_json({
        "sheet": sheet_name,
        "action": "update",
        "row_index": row_index,
        "row": current_row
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
        f"你是 Genie 個人生活與財務解析助手。今天香港日期是 {today}，時間 {now_time}。"
        "請分析使用者輸入的句子，判斷屬於哪一類並回傳嚴格 JSON 格式："
        '{"category":"expense|income|memo|health|todo",'
        '"date":"YYYY-MM-DD","item":"項目名稱","amount":0,'
        '"sub_cat":"子分類","note":"備註","reply":"簡短確認回覆"}'
        "若無法判斷金額則 amount 為 0，只輸出 JSON，不要加任何 Markdown 標記。"
    )

    ai_res = ask_ai(text, system_prompt=sys_prompt, json_mode=True, prefer=prefer)
    if not ai_res.get("ok"):
        return jsonify({"ok": False, "error": ai_res.get("error", "AI 解析失敗")}), 500

    parsed = safe_json_extract(ai_res.get("text", ""))
    if not parsed:
        return jsonify({"ok": False, "error": "AI 回傳格式無法解析", "raw": ai_res.get("text")}), 500

    return jsonify({"ok": True, "engine": ai_res.get("engine"), "data": parsed})

@genie_bp.route("/api/record", methods=["POST"])
def genie_record():
    if not _check_genie_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    if body.get("sub_action") == "toggle_star":
        star_val = "TRUE" if body.get("star") else ""
        res = _update_sheet_cell_by_row_id(
            body.get("row_id"),
            {"star": star_val, "星標": star_val}
        )
        return jsonify({"ok": True, "res": res})

    fmap = {
        "date": body.get("date") or get_hk_date_str(),
        "日期": body.get("date") or get_hk_date_str(),
        "category": body.get("category") or "memo",
        "type": body.get("category") or "memo",
        "分類": body.get("category") or "memo",
        "item": body.get("item") or "",
        "title": body.get("item") or "",
        "項目": body.get("item") or "",
        "內容": body.get("item") or "",
        "amount": body.get("amount") or 0,
        "金額": body.get("amount") or 0,
        "sub_cat": body.get("sub_cat") or "",
        "tag": body.get("sub_cat") or "",
        "子分類": body.get("sub_cat") or "",
        "note": body.get("note") or "",
        "備註": body.get("note") or "",
        "star": "",
        "星標": ""
    }
    row = _build_sheet_row("intake", fmap)
    res = genie_gas.post_json({"sheet": "intake", "action": "append", "rows": [row]})
    return jsonify({"ok": True, "res": res})

@genie_bp.route("/api/todo", methods=["POST"])
def genie_todo():
    if not _check_genie_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    if body.get("sub_action") == "toggle":
        done_val = "TRUE" if body.get("done") else ""
        res = _update_sheet_cell_by_row_id(
            body.get("row_id"),
            {"done": done_val, "status": "已完成" if body.get("done") else "待辦", "完成": done_val}
        )
        return jsonify({"ok": True, "res": res})

    fmap = {
        "text": body.get("text") or "",
        "task": body.get("text") or "",
        "item": body.get("text") or "",
        "事項": body.get("text") or "",
        "due": body.get("due") or "",
        "date": body.get("due") or "",
        "到期日": body.get("due") or "",
        "tag": body.get("tag") or "",
        "project": body.get("tag") or "",
        "標籤": body.get("tag") or "",
        "done": "",
        "status": "待辦",
        "完成": ""
    }
    row = _build_sheet_row("todo", fmap)
    res = genie_gas.post_json({"sheet": "todo", "action": "append", "rows": [row]})
    return jsonify({"ok": True, "res": res})

@genie_bp.route("/api/project", methods=["POST"])
def genie_project():
    if not _check_genie_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    fmap = {
        "name": body.get("name") or "",
        "project": body.get("name") or "",
        "title": body.get("name") or "",
        "專案": body.get("name") or "",
        "status": body.get("status") or "進行中",
        "狀態": body.get("status") or "進行中",
        "note": body.get("note") or "",
        "goal": body.get("note") or "",
        "備註": body.get("note") or ""
    }
    row = _build_sheet_row("project", fmap)
    res = genie_gas.post_json({"sheet": "project", "action": "append", "rows": [row]})
    return jsonify({"ok": True, "res": res})

@genie_bp.route("/api/settings", methods=["POST"])
def genie_settings():
    if not _check_genie_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    core_prompt = str(body.get("core_prompt", "")).strip()
    values = genie_gas.read_sheet("settings", use_cache=False)
    for idx, row in enumerate(values[1:], start=2):
        if row and str(row[0]).strip() == "core_prompt":
            res = genie_gas.post_json({
                "sheet": "settings",
                "action": "update",
                "row_index": idx,
                "row": ["core_prompt", core_prompt]
            })
            return jsonify({"ok": True, "res": res})
    res = genie_gas.post_json({
        "sheet": "settings",
        "action": "append",
        "rows": [["core_prompt", core_prompt]]
    })
    return jsonify({"ok": True, "res": res})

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
        f"以下是使用者近期的資料摘要供參考：\n{context_summary}\n"
        "請用自然、精簡且貼心的繁體中文回答。"
    )

    ai_res = ask_ai(message, system_prompt=sys_prompt, json_mode=False, prefer=prefer)
    if not ai_res.get("ok"):
        return jsonify({"ok": False, "error": ai_res.get("error", "對話失敗")}), 500

    return jsonify({"ok": True, "engine": ai_res.get("engine"), "reply": ai_res.get("text")})
# === END: genie_app.py (第 2 段 - 對齊 GAS_Genie 寫入與更新 API) ===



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

# === START: genie_app.py (第 4 段 - PIN 驗證彈窗、Core 設定彈窗與頂部導航列) ===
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
# === END: genie_app.py (第 4 段 - PIN 驗證彈窗、Core 設定彈窗與頂部導航列) ===


# === START: genie_app.py (第 5 段 - Record 記帳與近期紀錄分頁 HTML) ===
GENIE_HTML_RECORD = r"""<div class="container">
  <div id="page-record" class="page active">
    <div class="card">
      <div class="card-title">
        <span>✨ AI 智慧一句記帳 / 備忘</span>
        <select id="aiEngine" style="width:auto;padding:4px 8px;font-size:12px;">
          <option value="gemini">Gemini</option>
          <option value="groq">Groq</option>
          <option value="openrouter">OpenRouter</option>
        </select>
      </div>
      <textarea id="smartInput" placeholder="例如：今日午餐食拉麵 $98、聽日記得交電費、體重 65.2kg..."></textarea>
      <div class="row" style="margin-top:8px;">
        <button class="btn" style="flex:1;" onclick="aiParseInput()">AI 解析預覽</button>
        <button class="btn btn-sub" onclick="document.getElementById('smartInput').value=''">清除</button>
      </div>
      <div id="previewBox" class="hidden" style="margin-top:12px;padding-top:12px;border-top:1px dashed var(--border);">
        <div class="row">
          <select id="recCat">
            <option value="expense">💸 支出</option>
            <option value="income">💰 收入</option>
            <option value="memo">🗒️ 記事</option>
            <option value="health">❤️ 健康</option>
            <option value="todo">📌 待辦</option>
          </select>
          <input type="date" id="recDate">
        </div>
        <div class="row">
          <input type="text" id="recItem" placeholder="項目名稱">
          <input type="number" id="recAmount" placeholder="金額" style="max-width:120px;">
        </div>
        <div class="row">
          <input type="text" id="recSub" placeholder="子分類（如：餐飲、交通）">
          <input type="text" id="recNote" placeholder="備註">
        </div>
        <button class="btn" style="width:100%;background:var(--success);" onclick="confirmSaveRecord()">確認寫入 Google Sheet</button>
      </div>
    </div>

    <div class="card">
      <div class="card-title"><span>📋 近期紀錄</span><span class="muted" id="recCount">0 筆</span></div>
      <div class="pill-group" id="recFilterGroup">
        <button class="pill active" onclick="filterRecords('all', this)">全部</button>
        <button class="pill" onclick="filterRecords('expense', this)">支出</button>
        <button class="pill" onclick="filterRecords('income', this)">收入</button>
        <button class="pill" onclick="filterRecords('memo', this)">記事</button>
        <button class="pill" onclick="filterRecords('health', this)">健康</button>
        <button class="pill" onclick="filterRecords('star', this)">⭐ 星標</button>
      </div>
      <div id="recordList"><div class="muted">載入中...</div></div>
    </div>
  </div>
"""
# === END: genie_app.py (第 5 段 - Record 記帳與近期紀錄分頁 HTML) ===


# === START: genie_app.py (第 6 段 - Chat 對話、To-Do 待辦、Proj 專案分頁與底部導航列 HTML) ===
GENIE_HTML_TABS = r"""  <div id="page-chat" class="page">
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
      <div class="card-title"><span>📌 新增待辦事項</span></div>
      <div class="row">
        <input type="text" id="todoText" placeholder="待辦內容...">
        <input type="date" id="todoDue" style="max-width:145px;">
      </div>
      <div class="row" style="margin-bottom:0;">
        <input type="text" id="todoTag" placeholder="標籤（選填）">
        <button class="btn" style="width:auto;" onclick="addTodo()">新增</button>
      </div>
    </div>
    <div class="card">
      <div class="card-title"><span>待辦清單</span><span class="muted" id="todoCount">0 項</span></div>
      <div id="todoList"><div class="muted">載入中...</div></div>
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
"""
# === END: genie_app.py (第 6 段 - Chat 對話、To-Do 待辦、Proj 專案分頁與底部導航列 HTML) ===



# === START: genie_app.py (第 7 段 - 前端 JS 核心狀態、PIN 驗證、主題切換與儀表板載入) ===
GENIE_JS_CORE = r"""<script>
const BASE_PATH = "/genie";
let APP_PIN = localStorage.getItem("genie_pin") || "";
let DASH_DATA = { records: [], todos: [], projects: [], settings: {} };
let CURRENT_FILTER = "all";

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
      settings: data.settings || {}
    };
    renderRecords();
    renderTodos();
    renderProjects();
    setSync("已同步");
  } catch (e) {
    setSync("離線", false);
  }
}
"""
# === END: genie_app.py (第 7 段 - 前端 JS 核心狀態、PIN 驗證、主題切換與儀表板載入) ===


# === START: genie_app.py (第 8 段 - 前端 JS 記帳解析寫入、近期紀錄渲染與星標篩選) ===
GENIE_JS_RECORD = r"""
async function aiParseInput() {
  const text = document.getElementById("smartInput").value.trim();
  const engine = document.getElementById("aiEngine").value;
  if (!text) return alert("請先輸入內容");
  setSync("AI 解析中...");
  try {
    const res = await fetch(BASE_PATH + "/api/parse", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ text, engine })
    });
    const out = await res.json();
    if (!out.ok) {
      setSync("解析失敗", false);
      return alert(out.error || "AI 解析失敗");
    }
    const d = out.data || {};
    document.getElementById("recCat").value = d.category || "expense";
    document.getElementById("recDate").value = d.date || new Date().toISOString().slice(0, 10);
    document.getElementById("recItem").value = d.item || text;
    document.getElementById("recAmount").value = d.amount || 0;
    document.getElementById("recSub").value = d.sub_cat || "";
    document.getElementById("recNote").value = d.note || "";
    document.getElementById("previewBox").classList.remove("hidden");
    setSync("已解析 (" + (out.engine || engine) + ")");
  } catch (e) {
    setSync("解析錯誤", false);
  }
}

async function confirmSaveRecord() {
  const payload = {
    category: document.getElementById("recCat").value,
    date: document.getElementById("recDate").value,
    item: document.getElementById("recItem").value.trim(),
    amount: Number(document.getElementById("recAmount").value || 0),
    sub_cat: document.getElementById("recSub").value.trim(),
    note: document.getElementById("recNote").value.trim()
  };
  if (!payload.item) return alert("請填寫項目名稱");
  setSync("寫入中...");
  try {
    const res = await fetch(BASE_PATH + "/api/record", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify(payload)
    });
    const out = await res.json();
    if (!out.ok) {
      setSync("寫入失敗", false);
      return alert(out.error || "寫入失敗");
    }
    document.getElementById("smartInput").value = "";
    document.getElementById("previewBox").classList.add("hidden");
    await loadDash(true);
  } catch (e) {
    setSync("連線失敗", false);
  }
}

function filterRecords(type, btn) {
  CURRENT_FILTER = type;
  document.querySelectorAll("#recFilterGroup .pill").forEach(p => p.classList.remove("active"));
  if (btn) btn.classList.add("active");
  renderRecords();
}

async function toggleStar(rowId, currentStar) {
  setSync("更新星標...");
  await fetch(BASE_PATH + "/api/record", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "toggle_star", row_id: rowId, star: !currentStar })
  });
  await loadDash(true);
}

function renderRecords() {
  const listEl = document.getElementById("recordList");
  const all = DASH_DATA.records || [];
  const filtered = all.filter(r => {
    if (CURRENT_FILTER === "all") return true;
    if (CURRENT_FILTER === "star") return Boolean(r.star);
    return r.category === CURRENT_FILTER;
  });
  document.getElementById("recCount").textContent = filtered.length + " 筆";
  if (!filtered.length) {
    listEl.innerHTML = '<div class="muted">暫無符合條件的紀錄</div>';
    return;
  }
  listEl.innerHTML = filtered.slice(0, 40).map(r => {
    const amt = Number(r.amount || 0);
    const amtText = amt ? "$" + amt.toLocaleString() : "";
    const starIcon = r.star ? "⭐" : "☆";
    return `<div class="list-item">
      <div style="flex:1;">
        <div style="font-weight:700;font-size:14px;">
          <span class="badge">${r.category || "memo"}</span> ${r.item || ""}
        </div>
        <div class="muted" style="margin-top:3px;">${r.date || ""} ${r.sub_cat ? "· " + r.sub_cat : ""} ${r.note ? "· " + r.note : ""}</div>
      </div>
      <div style="display:flex;align-items:center;gap:8px;">
        <span style="font-weight:700;font-size:14px;">${amtText}</span>
        <button class="icon-btn" style="padding:3px 7px;" onclick="toggleStar('${r.row_id || ""}', ${Boolean(r.star)})">${starIcon}</button>
      </div>
    </div>`;
  }).join("");
}
"""
# === END: genie_app.py (第 8 段 - 前端 JS 記帳解析寫入、近期紀錄渲染與星標篩選) ===


# === START: genie_app.py (第 9 段 - 前端 JS 對話、To-Do、Project 與 Core 設定儲存) ===
GENIE_JS_FEATURES = r"""
function clearChat() {
  document.getElementById("chatBox").innerHTML = '<div class="msg bot">對話已清空，請問有咩可以幫到你？</div>';
}

async function sendChat() {
  const input = document.getElementById("chatInput");
  const msg = input.value.trim();
  if (!msg) return;
  input.value = "";
  const box = document.getElementById("chatBox");
  box.innerHTML += `<div class="msg user">${msg}</div>`;
  box.scrollTop = box.scrollHeight;

  const summary = (DASH_DATA.records || []).slice(0, 15)
    .map(r => `${r.date} [${r.category}] ${r.item} $${r.amount || 0}`).join("\n");

  try {
    const res = await fetch(BASE_PATH + "/api/chat", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({
        message: msg,
        engine: document.getElementById("aiEngine").value,
        core_prompt: (DASH_DATA.settings && DASH_DATA.settings.core_prompt) || "",
        context: summary
      })
    });
    const out = await res.json();
    const reply = out.ok ? out.reply : ("錯誤：" + (out.error || "無法回覆"));
    box.innerHTML += `<div class="msg bot">${reply}</div>`;
    box.scrollTop = box.scrollHeight;
  } catch (e) {
    box.innerHTML += '<div class="msg bot">連線失敗，請稍後再試。</div>';
  }
}

async function addTodo() {
  const text = document.getElementById("todoText").value.trim();
  if (!text) return alert("請輸入待辦內容");
  setSync("新增中...");
  await fetch(BASE_PATH + "/api/todo", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({
      sub_action: "add",
      text,
      due: document.getElementById("todoDue").value,
      tag: document.getElementById("todoTag").value.trim()
    })
  });
  document.getElementById("todoText").value = "";
  document.getElementById("todoTag").value = "";
  await loadDash(true);
}

async function toggleTodo(rowId, done) {
  setSync("更新中...");
  await fetch(BASE_PATH + "/api/todo", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "toggle", row_id: rowId, done: !done })
  });
  await loadDash(true);
}

function renderTodos() {
  const listEl = document.getElementById("todoList");
  const todos = DASH_DATA.todos || [];
  document.getElementById("todoCount").textContent = todos.length + " 項";
  if (!todos.length) {
    listEl.innerHTML = '<div class="muted">暫無待辦事項</div>';
    return;
  }
  listEl.innerHTML = todos.map(t => {
    const isDone = Boolean(t.done);
    return `<div class="list-item">
      <div style="flex:1;${isDone ? "text-decoration:line-through;opacity:0.55;" : ""}">
        <div style="font-weight:600;font-size:14px;">${t.text || ""}</div>
        <div class="muted">${t.due ? "📅 " + t.due : ""} ${t.tag ? "#" + t.tag : ""}</div>
      </div>
      <button class="btn btn-sub btn-sm" onclick="toggleTodo('${t.row_id || ""}', ${isDone})">${isDone ? "↩️" : "✅"}</button>
    </div>`;
  }).join("");
}

async function addProject() {
  const name = document.getElementById("projName").value.trim();
  if (!name) return alert("請輸入專案名稱");
  setSync("建立中...");
  await fetch(BASE_PATH + "/api/project", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({
      sub_action: "add",
      name,
      status: document.getElementById("projStatus").value,
      note: document.getElementById("projNote").value.trim()
    })
  });
  document.getElementById("projName").value = "";
  document.getElementById("projNote").value = "";
  await loadDash(true);
}

function renderProjects() {
  const listEl = document.getElementById("projList");
  const projs = DASH_DATA.projects || [];
  document.getElementById("projCount").textContent = projs.length + " 個";
  if (!projs.length) {
    listEl.innerHTML = '<div class="muted">暫無專案</div>';
    return;
  }
  listEl.innerHTML = projs.map(p => `<div class="list-item">
    <div style="flex:1;">
      <div style="font-weight:700;font-size:14px;"><span class="badge">${p.status || "進行中"}</span> ${p.name || ""}</div>
      <div class="muted" style="margin-top:3px;">${p.note || ""}</div>
    </div>
  </div>`).join("");
}

async function saveCoreSettings() {
  const core_prompt = document.getElementById("corePromptInput").value.trim();
  setSync("儲存設定...");
  await fetch(BASE_PATH + "/api/settings", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ core_prompt })
  });
  toggleCore(false);
  await loadDash(true);
}
"""
# === END: genie_app.py (第 9 段 - 前端 JS 對話、To-Do、Project 與 Core 設定儲存) ===

# === START: genie_app.py (第 10 段 - 前端初始化與 /app 頁面組裝路由) ===
GENIE_JS_INIT = r"""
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
"""

@genie_bp.route("/app")
def genie_app_page():
    full_html = (
        GENIE_HTML_HEAD
        + GENIE_HTML_TOP
        + GENIE_HTML_RECORD
        + GENIE_HTML_TABS
        + GENIE_JS_CORE
        + GENIE_JS_RECORD
        + GENIE_JS_FEATURES
        + GENIE_JS_INIT
    )
    return Response(full_html, mimetype="text/html")
# === END: genie_app.py (第 10 段 - 前端初始化與 /app 頁面組裝路由) ===

