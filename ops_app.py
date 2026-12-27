# === START: ops_app.py (第 1A 段 - 藍圖設定、PIN 驗證與引入四大共用模組) ===
import json
import zlib
import struct
from concurrent.futures import ThreadPoolExecutor
from flask import Blueprint, request, jsonify, redirect, Response
from shared_core import ops_gas
from todo_module import (
    parse_todo_sheet,
    handle_todo_action,
    TODO_HTML_CARD,
    TODO_JS_LOGIC,
)
from record_module import (
    smart_parse_or_query,
    build_records_context,
    EDIT_MODAL_HTML,
    RECORD_JS_COMMON,
)
from cal_module import (
    fetch_cal_events_result,
    handle_cal_action,
    CAL_HTML_CARD,
    CAL_JS_LOGIC,
)
from inventory_module import (
    get_latest_inventory_summary,
    build_inventory_prompt_block,
    INVENTORY_JS_HELPER,
)
from hub_common import ESCAPE_JS
from records_common import (
    OPS_SPECS,
    backfill_record_ids,
    build_records,
    handle_record_action,
    make_system_config,
    require_pin,
    validate_parse_body,
)

from tag_module import (
    parse_tags_sheet,
    handle_tag_action,
    TAG_MODAL_HTML,
    TAG_JS_LOGIC,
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

# Separate PIN, GAS client and sheets from Genie; shared record logic
# lives in records_common.
_ops_cfg = make_system_config(
    "ops", ops_gas, OPS_SPECS, "OPS_PIN", inventory_sub_col="位置(選填)")
_pin_guard = _ops_cfg["pin_guard"]


def _build_ops_records(sheets):
    return build_records(sheets, _ops_cfg)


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
    err_resp = require_pin(_pin_guard)
    if err_resp:
        return err_resp
    return jsonify({"ok": True})

@ops_bp.route("/api/dash", methods=["GET"])
def ops_dash():
    err_resp = require_pin(_pin_guard)
    if err_resp:
        return err_resp
    try:
        force = request.args.get("force") == "1"
        if force:
            ops_gas.clear_cache()
        if not ops_gas.url:
            return jsonify({"ok": False, "error": "資料服務未設定"}), 500
        target_sheets = ["Maintenance", "Purchasing", "Inventory", "to-do", "Tags"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_sheets = pool.submit(ops_gas.read_multi_sheets, target_sheets, not force)
            f_events = pool.submit(fetch_cal_events_result, ops_gas, 30, not force)
            sheets = f_sheets.result()
            cal_result = f_events.result()
            events = cal_result.get("events", []) if isinstance(cal_result, dict) else []
            events_error = None if (isinstance(cal_result, dict) and cal_result.get("ok")) else "日曆讀取失敗"
        backfill_record_ids(sheets, _ops_cfg)
        todos, todo_lists = parse_todo_sheet(sheets.get("to-do", []), "to-do")
        return jsonify({
            "ok": True,
            "records": _build_ops_records(sheets),
            "inventory_summary": get_latest_inventory_summary(
                sheets.get("Inventory", []), sub_col_name="位置(選填)"),
            "todos": todos,
            "todo_lists": todo_lists,
            "events": events,
            "events_error": events_error,
            "tags": parse_tags_sheet(sheets.get("Tags", [])),
        })
    except Exception:
        # Generic message only — never leak exception text or tracebacks.
        return jsonify({"ok": False, "error": "讀取失敗，請稍後再試"}), 500
# === END: ops_app.py (第 1B 段 - SW、綠色 PNG 圖示、純粹 Ops Manifest 與 /api/dash 並行讀取路由) ===



# === START: ops_app.py (第 2 段 - 解析查詢與紀錄增刪改，邏輯在 records_common) ===
@ops_bp.route("/api/parse", methods=["POST"])
def ops_parse():
    err_resp = require_pin(_pin_guard)
    if err_resp:
        return err_resp
    body = request.get_json(silent=True)
    err, status = validate_parse_body(body)
    if err:
        return jsonify(err), status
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
    try:
        sheets = ops_gas.read_multi_sheets(
            ["Maintenance", "Purchasing", "Inventory"], use_cache=False)
        records = _build_ops_records(sheets)
        inv_block = build_inventory_prompt_block(
            sheets.get("Inventory", []), sub_col_name="位置(選填)")
        rec_summary = build_records_context(records, query_text=text, limit=100)
        out = smart_parse_or_query(
            text, schema_hint, (inv_block + "\n\n" + rec_summary).strip(),
            prefer=prefer,
            client_date=str(body.get("client_date") or ""),
            client_time=str(body.get("client_time") or ""),
            client_tz=str(body.get("client_tz") or ""),
            image_b64=str(body.get("image_b64") or ""),
            image_mime=str(body.get("image_mime") or "image/jpeg"))
    except Exception:
        return jsonify({"ok": False, "error": "處理失敗，請稍後再試"}), 500
    if not out.get("ok"):
        return jsonify({"ok": False, "error": "處理失敗，請稍後再試"}), 500
    return jsonify(out)


@ops_bp.route("/api/record", methods=["POST"])
def ops_record():
    err_resp = require_pin(_pin_guard)
    if err_resp:
        return err_resp
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "輸入格式不正確"}), 400
    out, status = handle_record_action(_ops_cfg, body)
    return jsonify(out), status


def _dict_body_or_400():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return None, (jsonify({"ok": False, "error": "輸入格式不正確"}), 400)
    return body, None


@ops_bp.route("/api/tags", methods=["POST"])
def ops_tags():
    err_resp = require_pin(_pin_guard)
    if err_resp:
        return err_resp
    body, err_resp = _dict_body_or_400()
    if err_resp:
        return err_resp
    out = handle_tag_action(ops_gas, "Tags", body)
    return jsonify(out), (200 if out.get("ok") else 400)


@ops_bp.route("/api/todo", methods=["POST"])
def ops_todo():
    err_resp = require_pin(_pin_guard)
    if err_resp:
        return err_resp
    body, err_resp = _dict_body_or_400()
    if err_resp:
        return err_resp
    out = handle_todo_action(ops_gas, "to-do", body)
    return jsonify(out), (200 if out.get("ok") else 400)




@ops_bp.route("/api/cal", methods=["POST"])
def ops_cal():
    err_resp = require_pin(_pin_guard)
    if err_resp:
        return err_resp
    body, err_resp = _dict_body_or_400()
    if err_resp:
        return err_resp
    out = handle_cal_action(ops_gas, body)
    return jsonify(out), (200 if out.get("ok") else 400)


# === START: ops_app.py (第 3 段 - HTML 頭部、綠色 Favicon 與雙主題 CSS 3 分頁版) ===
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
.day-bubble { background: var(--bg); border: 1px solid var(--border); border-radius: 14px; padding: 10px 12px 4px; margin-bottom: 10px; }
.day-bubble-head { display: flex; justify-content: space-between; align-items: center; font-weight: 800; font-size: 13px; padding-bottom: 6px; border-bottom: 1px solid var(--border); }
.day-bubble .list-item:last-child { border-bottom: none; }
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
# === END: ops_app.py (第 3 段 - HTML 頭部、綠色 Favicon 與雙主題 CSS 3 分頁版) ===



# === START: ops_app.py (第 4 段 - 綠色頂部列、純圖示 📷 拍照 + 🖼️ 選圖與 3 分頁 HTML) ===
OPS_HTML_BODY = EDIT_MODAL_HTML + TAG_MODAL_HTML + r'''<body>

<div id="pinMask" class="modal-mask">
  <div class="modal-box">
    <div style="font-size:18px;font-weight:800;margin-bottom:6px;">🏢 Ops 驗證</div>
    <div class="muted" style="margin-bottom:14px;">請輸入 Ops 專用 PIN 碼解鎖系統</div>
    <input type="password" id="pinInput" inputmode="numeric" placeholder="輸入 PIN 碼" style="margin-bottom:10px;text-align:center;font-size:18px;letter-spacing:4px;" onkeydown="if(event.key==='Enter')submitPin()">
    <button class="btn" style="width:100%;" onclick="submitPin()">解鎖進入</button>
    <div id="pinErr" class="muted" style="color:var(--danger);margin-top:8px;text-align:center;"></div>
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

</div>

<nav class="bottom-nav">
  <button class="nav-btn active" onclick="switchTab('todo', this)"><span class="ico">📌</span>To-Do</button>
  <button class="nav-btn" onclick="switchTab('record', this)"><span class="ico">📝</span>Record</button>
  <button class="nav-btn" onclick="switchTab('cal', this)"><span class="ico">📅</span>Cal</button>
</nav>
'''
# === END: ops_app.py (第 4 段 - 綠色頂部列、純圖示 📷 拍照 + 🖼️ 選圖與 3 分頁 HTML) ===

# === START: ops_app.py (第 5 段 - 前端 JS 核心狀態、PIN 驗證、Tag 快捷與儀表板載入) ===
OPS_JS_CORE = "<script>\n" + ESCAPE_JS + r'''
const BASE_PATH = "/ops";
// PIN lives in sessionStorage only; drop any localStorage copy from
// older versions.
localStorage.removeItem("ops_pin");
let APP_PIN = sessionStorage.getItem("ops_pin") || "";
let DASH_DATA = { records: [], inventory_summary: [], todos: [], todo_lists: [], events: [], tags: [] };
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
  if (btn) {
    btn.classList.add("active");
  } else {
    const autoBtn = document.querySelector('.nav-btn[onclick*="\'' + tab + '\'"]');
    if (autoBtn) autoBtn.classList.add("active");
  }
  localStorage.setItem("ops_last_tab", tab);
}

''' + TAG_JS_LOGIC + r'''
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
    const data = await res.json().catch(() => ({}));
    if (res.ok && data.ok) {
      APP_PIN = input;
      sessionStorage.setItem("ops_pin", APP_PIN);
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
    if (res.status === 401 || res.status === 429 || res.status === 503) {
      document.getElementById("pinMask").classList.remove("hidden");
      setSync("未解鎖", false);
      return;
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      setSync("讀取失敗", false);
      return;
    }
    DASH_DATA = {
      records: data.records || [],
      inventory_summary: data.inventory_summary || [],
      todos: data.todos || [],
      todo_lists: data.todo_lists || [],
      events: data.events || [],
      tags: data.tags || []
    };
    renderTags();
    renderRecords();
    renderTodos();
    renderEvents();
    setSync("已同步");
  } catch (e) {
    setSync("離線", false);
  }
}
'''
# === END: ops_app.py (第 5 段 - 前端 JS 核心狀態、PIN 驗證、Tag 快捷與儀表板載入) ===




# === START: ops_app.py (第 6 段 - 前端 JS 維修採購庫存預覽、小標題編輯、庫存總覽小卡與路由組裝) ===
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
    const d = it.date || _localToday();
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
      return { category: "maintenance", date: _localToday(), item: line, dept: "公司", amount: 0 };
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
  document.getElementById("editRecordId").value = r.record_id || "";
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
  try {
    const res = await fetch(BASE_PATH + "/api/record", { method: "POST", headers: apiHeaders(), body: JSON.stringify({ sub_action: "edit_record", row_id: document.getElementById("editRowId").value, record_id: document.getElementById("editRecordId").value, fields }) });
    const out = await res.json().catch(() => ({}));
    if (!res.ok || !out.ok) { alert(out.error || "更新失敗"); await loadDash(true); return; }
  } catch (e) { alert("連線失敗，未儲存"); return; }
  closeEditModal();
  await loadDash(true);
}

async function deleteCurrentRecord() {
  if (!confirm("確定要永久刪除這筆紀錄？")) return;
  setSync("刪除中...");
  try {
    const res = await fetch(BASE_PATH + "/api/record", { method: "POST", headers: apiHeaders(), body: JSON.stringify({ sub_action: "delete_record", row_id: document.getElementById("editRowId").value, record_id: document.getElementById("editRecordId").value }) });
    const out = await res.json().catch(() => ({}));
    if (!res.ok || !out.ok) { alert(out.error || "刪除失敗"); await loadDash(true); return; }
  } catch (e) { alert("連線失敗，未刪除"); return; }
  closeEditModal();
  await loadDash(true);
}

// 近期行政紀錄：全部/維修/採購/庫存同一日一個 bubble（最近 7 日，純顯示）
const RECENT_DAY_LIMIT = 7;
function _localToday() {
  const n = new Date();
  return n.getFullYear() + "-" + String(n.getMonth()+1).padStart(2,"0") + "-" + String(n.getDate()).padStart(2,"0");
}
function _recordDayKey(r) {
  const raw = String((r && r.date) || "").trim();
  if (/[T ]\d{2}:\d{2}/.test(raw) && /(Z|[+-]\d{2}:?\d{2})$/i.test(raw)) {
    const dt = new Date(raw);
    if (!isNaN(dt.getTime())) {
      const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Hong_Kong", year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(dt);
      const g = t => (parts.find(x => x.type === t) || {}).value || "";
      if (g("year")) return g("year") + "-" + g("month") + "-" + g("day");
    }
  }
  const m = raw.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!m) return "";
  const y = Number(m[1]), mo = Number(m[2]), d = Number(m[3]);
  const dt = new Date(y, mo - 1, d);
  if (dt.getFullYear() !== y || dt.getMonth() !== mo - 1 || dt.getDate() !== d) return "";
  return m[1] + "-" + m[2] + "-" + m[3];
}
function _recordDayLabel(key) {
  if (!key) return "未標日期";
  const p = key.split("-").map(Number);
  const dt = new Date(p[0], p[1] - 1, p[2]);
  return key + "（星期" + "日一二三四五六"[dt.getDay()] + "）";
}
function groupRecentDays(records) {
  const byDay = new Map(); const undated = [];
  (records || []).forEach(r => {
    const k = _recordDayKey(r);
    if (!k) { undated.push(r); return; }
    if (!byDay.has(k)) byDay.set(k, []);
    byDay.get(k).push(r);
  });
  const keys = Array.from(byDay.keys()).sort().reverse();
  const days = keys.slice(0, RECENT_DAY_LIMIT).map(k => ({ key: k, items: byDay.get(k) }));
  if (undated.length) days.push({ key: "", items: undated });
  return { days, totalDays: keys.length };
}

function _renderRecordItem(r) {
    const amt = Number(r.amount || 0);
    const amtText = amt ? "$" + amt.toLocaleString() : "";
    const meta = [];
    if (r.date && !_recordDayKey(r)) meta.push(r.date);
    if (r.sub_cat) meta.push(r.sub_cat);
    if (r.note) meta.push(r.note);
    return '<div class="list-item"><div style="flex:1;"><div style="font-weight:700;font-size:14px;"><span class="badge">' + escapeHtml(r.cat_label || r.category) + '</span> ' + escapeHtml(r.item || "") + '</div>'
      + (meta.length ? '<div class="muted" style="margin-top:3px;">' + escapeHtml(meta.join(" · ")) + '</div>' : "")
      + '</div><div style="display:flex;align-items:center;gap:6px;"><span style="font-weight:700;font-size:14px;">' + escapeHtml(amtText) + '</span><button class="icon-btn" style="padding:3px 7px;" data-edit-idx="' + r._origIdx + '" onclick="openEditModal(Number(this.dataset.editIdx))">編輯</button></div></div>';
}

function renderRecords() {
  renderInventorySummaryCard("invSummaryBox");
  const listEl = document.getElementById("recordList");
  const all = (DASH_DATA.records || []).map((r, i) => ({ ...r, _origIdx: i }));
  const filtered = all.filter(r => CURRENT_FILTER === "all" || r.category === CURRENT_FILTER);
  if (!filtered.length) { document.getElementById("recCount").textContent = "0 筆"; listEl.innerHTML = '<div class="muted">暫無符合條件的紀錄</div>'; return; }
  const grouped = groupRecentDays(filtered);
  document.getElementById("recCount").textContent = filtered.length + " 筆" + (grouped.totalDays > RECENT_DAY_LIMIT ? " · 最近" + RECENT_DAY_LIMIT + "日" : "");
  listEl.innerHTML = grouped.days.map(day =>
    '<div class="day-bubble"><div class="day-bubble-head"><span>🗓️ ' + escapeHtml(_recordDayLabel(day.key)) + '</span><span class="muted">' + day.items.length + ' 筆</span></div>'
    + day.items.map(_renderRecordItem).join("")
    + '</div>'
  ).join("");
}

document.addEventListener("DOMContentLoaded", () => {
  initTheme();
const savedOpsTab = localStorage.getItem("ops_last_tab");
if (savedOpsTab && document.getElementById("page-" + savedOpsTab)) {
  switchTab(savedOpsTab);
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
        + OPS_JS_RECORD
    )
    return Response(full_html, mimetype="text/html")
# === END: ops_app.py (第 6 段 - 前端 JS 維修採購庫存預覽、小標題編輯、庫存總覽小卡與路由組裝) ===


