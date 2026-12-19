# === START: ops_app.py (第 1 段 - 藍圖設定、PIN 驗證、PWA 與儀表板讀取 API) ===
import os
import json
from flask import Blueprint, request, jsonify, redirect, Response
from shared_core import (
    ops_gas,
    ask_ai,
    safe_json_extract,
    get_hk_date_str,
    get_hk_time_str,
    get_hk_iso_str,
)

ops_bp = Blueprint("ops", __name__)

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

@ops_bp.route("/")
def ops_root():
    return redirect("/ops/app")

@ops_bp.route("/manifest.json")
def ops_manifest():
    manifest = {
        "name": "Ops 公司行政秘書",
        "short_name": "Ops",
        "start_url": "/ops/app",
        "scope": "/ops/",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": "#0f766e",
        "icons": [
            {
                "src": "data:image/svg+xml,<svg xmlns='http://w3.org' viewBox='0 0 100 100'><rect width='100' height='100' rx='22' fill='%230f766e'/><text x='50' y='68' font-size='55' text-anchor='middle'>🏢</text></svg>",
                "sizes": "192x192",
                "type": "image/svg+xml"
            }
        ]
    }
    return Response(json.dumps(manifest, ensure_ascii=False), mimetype="application/manifest+json")

@ops_bp.route("/api/auth", methods=["POST"])
def ops_auth():
    if _check_ops_pin(request):
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "OPS PIN 碼錯誤"}), 401

@ops_bp.route("/api/dash", methods=["GET"])
def ops_dash():
    if not _check_ops_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    force = request.args.get("force") == "1"
    if force:
        ops_gas.clear_cache()

    res = ops_gas.call("get_dashboard", use_cache=not force)
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "讀取 Ops 試算表失敗")}), 500

    return jsonify(res)
# === END: ops_app.py (第 1 段 - 藍圖設定、PIN 驗證、PWA 與儀表板讀取 API) ===


# === START: ops_app.py (第 2 段 - Ops AI 解析、維修/採購/庫存寫入、To-Do、日程與 Tools API) ===
@ops_bp.route("/api/parse", methods=["POST"])
def ops_parse():
    if not _check_ops_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    text = str(body.get("text", "")).strip()
    prefer = str(body.get("engine", "gemini")).strip().lower()
    if not text:
        return jsonify({"ok": False, "error": "請輸入行政紀錄內容"}), 400

    today = get_hk_date_str()
    now_time = get_hk_time_str()
    sys_prompt = (
        f"你是 Ops 公司行政與物業秘書解析助手。今天香港日期是 {today}，時間 {now_time}。"
        "請分析輸入內容，判斷屬於哪一類並回傳嚴格 JSON 格式："
        '{"category":"repair|purchase|inventory|admin|calendar|todo",'
        '"date":"YYYY-MM-DD","item":"項目或事項名稱","qty":1,"amount":0,'
        '"location":"地點或部門","status":"待處理","note":"備註"}'
        "若無金額或數量則維持預設值，只輸出 JSON，不要加 Markdown 標記。"
    )

    ai_res = ask_ai(text, system_prompt=sys_prompt, json_mode=True, prefer=prefer)
    if not ai_res.get("ok"):
        return jsonify({"ok": False, "error": ai_res.get("error", "AI 解析失敗")}), 500

    parsed = safe_json_extract(ai_res.get("text", ""))
    if not parsed:
        return jsonify({"ok": False, "error": "AI 回傳格式無法解析", "raw": ai_res.get("text")}), 500

    return jsonify({"ok": True, "engine": ai_res.get("engine"), "data": parsed})

@ops_bp.route("/api/record", methods=["POST"])
def ops_record():
    if not _check_ops_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    res = ops_gas.call("add_record", body, use_cache=False)
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "寫入 Ops 紀錄失敗")}), 500
    return jsonify(res)

@ops_bp.route("/api/todo", methods=["POST"])
def ops_todo():
    if not _check_ops_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    res = ops_gas.call("todo_action", body, use_cache=False)
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "Ops To-Do 操作失敗")}), 500
    return jsonify(res)

@ops_bp.route("/api/calendar", methods=["POST"])
def ops_calendar():
    if not _check_ops_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    res = ops_gas.call("calendar_action", body, use_cache=False)
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "日程同步失敗")}), 500
    return jsonify(res)

@ops_bp.route("/api/tools", methods=["POST"])
def ops_tools():
    if not _check_ops_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    res = ops_gas.call("tools_action", body, use_cache=False)
    if not res.get("ok"):
        return jsonify({"ok": False, "error": res.get("error", "Tools 操作失敗")}), 500
    return jsonify(res)
# === END: ops_app.py (第 2 段 - Ops AI 解析、維修/採購/庫存寫入、To-Do、日程與 Tools API) ===


# === START: ops_app.py (第 3 段 - Ops 網頁前端 HTML 頭部與青綠色雙主題 CSS 樣式) ===
OPS_HTML_HEAD = r"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>Ops 公司行政秘書</title>
<link rel="manifest" href="/ops/manifest.json">
<style>
:root {
  --bg: #f0fdfa; --card: #ffffff; --text: #0f172a; --muted: #64748b;
  --border: #ccfbf1; --primary: #0f766e; --primary-soft: #ccfbf1;
  --danger: #ef4444; --success: #059669; --warn: #d97706;
}
body.dark {
  --bg: #042f2e; --card: #115e59; --text: #f0fdfa; --muted: #99f6e4;
  --border: #134e4a; --primary: #2dd4bf; --primary-soft: #134e4a;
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
body.dark .btn { color: #042f2e; }
.btn-sub { background: var(--bg); color: var(--text) !important; border: 1px solid var(--border); }
.btn-sm { padding: 6px 10px; font-size: 12px; border-radius: 8px; }
.pill-group { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 10px; }
.pill { padding: 6px 12px; border-radius: 999px; font-size: 12px; font-weight: 600; border: 1px solid var(--border); background: var(--bg); color: var(--muted); cursor: pointer; }
.pill.active { background: var(--primary); color: #fff; border-color: var(--primary); }
body.dark .pill.active { color: #042f2e; }
.list-item { padding: 10px 0; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
.list-item:last-child { border-bottom: none; padding-bottom: 0; }
.badge { display: inline-block; padding: 2px 7px; border-radius: 6px; font-size: 11px; font-weight: 600; background: var(--primary-soft); color: var(--primary); }
.bottom-nav { position: fixed; bottom: 0; left: 0; right: 0; z-index: 40; background: var(--card); border-top: 1px solid var(--border); display: grid; grid-template-columns: repeat(4, 1fr); height: 62px; }
.nav-btn { border: none; background: transparent; color: var(--muted); display: flex; flex-direction: column; align-items: center; justify-content: center; font-size: 11px; font-weight: 600; gap: 3px; cursor: pointer; }
.nav-btn span.ico { font-size: 18px; }
.nav-btn.active { color: var(--primary); }
.page { display: none; }
.page.active { display: block; }
.modal-mask { position: fixed; inset: 0; background: rgba(4,47,46,0.78); z-index: 100; display: flex; align-items: center; justify-content: center; padding: 16px; }
.modal-box { background: var(--card); border: 1px solid var(--border); border-radius: 16px; padding: 20px; width: 100%; max-width: 380px; }
.muted { color: var(--muted); font-size: 12px; }
.hidden { display: none !important; }
</style>
</head>
"""
# === END: ops_app.py (第 3 段 - Ops 網頁前端 HTML 頭部與青綠色雙主題 CSS 樣式) ===



# === START: ops_app.py (第 4 段 - Ops 獨立 PIN 驗證彈窗、Tools 搜尋工具彈窗與頂部導航列) ===
OPS_HTML_TOP = r"""<body>

<div id="pinMask" class="modal-mask">
  <div class="modal-box">
    <div style="font-size:18px;font-weight:800;margin-bottom:6px;">🏢 Ops 行政驗證</div>
    <div class="muted" style="margin-bottom:14px;">請輸入 Ops 專用 PIN 碼解鎖系統</div>
    <input type="password" id="pinInput" inputmode="numeric" placeholder="輸入 PIN 碼" style="margin-bottom:10px;text-align:center;font-size:18px;letter-spacing:4px;" onkeydown="if(event.key==='Enter')submitPin()">
    <button class="btn" style="width:100%;" onclick="submitPin()">解鎖進入</button>
    <div id="pinErr" class="muted" style="color:var(--danger);margin-top:8px;text-align:center;"></div>
  </div>
</div>

<div id="toolsMask" class="modal-mask hidden">
  <div class="modal-box" style="max-width:460px;">
    <div style="font-size:16px;font-weight:800;margin-bottom:8px;">🧰 Tools 標籤與快速搜尋</div>
    <div class="row">
      <input type="text" id="toolSearchInput" placeholder="輸入關鍵字篩選所有紀錄或待辦..." oninput="runToolSearch()">
    </div>
    <div id="toolSearchResult" style="max-height:240px;overflow-y:auto;margin-bottom:10px;">
      <div class="muted">輸入關鍵字即時搜尋...</div>
    </div>
    <div class="row" style="margin-bottom:0;justify-content:flex-end;">
      <button class="btn btn-sub btn-sm" onclick="toggleTools(false)">關閉</button>
    </div>
  </div>
</div>

<div class="topbar">
  <div class="brand">🏢 Ops <span class="badge" id="syncBadge">就緒</span></div>
  <div class="top-actions">
    <button class="icon-btn" onclick="toggleTools(true)">🧰</button>
    <button class="icon-btn" onclick="toggleTheme()" id="themeBtn">🌙</button>
    <button class="icon-btn" onclick="loadDash(true)">🔄</button>
  </div>
</div>
"""
# === END: ops_app.py (第 4 段 - Ops 獨立 PIN 驗證彈窗、Tools 搜尋工具彈窗與頂部導航列) ===

# === START: ops_app.py (第 5 段 - Ops 預設開啟 To-Do 待辦分頁與 Record 行政紀錄分頁 HTML) ===
OPS_HTML_MAIN = r"""<div class="container">
  <div id="page-todo" class="page active">
    <div class="card">
      <div class="card-title"><span>📌 新增公司行政待辦</span></div>
      <div class="row">
        <input type="text" id="todoText" placeholder="例如：聯絡冷氣師傅、訂購 A4 影印紙...">
        <input type="date" id="todoDue" style="max-width:145px;">
      </div>
      <div class="row" style="margin-bottom:0;">
        <input type="text" id="todoDept" placeholder="部門 / 負責人（選填）">
        <select id="todoPriority" style="max-width:110px;">
          <option value="一般">一般</option>
          <option value="緊急">🔴 緊急</option>
          <option value="跟進">🟡 跟進</option>
        </select>
        <button class="btn" style="width:auto;" onclick="addTodo()">新增</button>
      </div>
    </div>
    <div class="card">
      <div class="card-title"><span>行政待辦清單</span><span class="muted" id="todoCount">0 項</span></div>
      <div id="todoList"><div class="muted">載入中...</div></div>
    </div>
  </div>

  <div id="page-record" class="page">
    <div class="card">
      <div class="card-title">
        <span>✨ AI 智慧行政紀錄（維修 / 採購 / 庫存）</span>
        <select id="aiEngine" style="width:auto;padding:4px 8px;font-size:12px;">
          <option value="gemini">Gemini</option>
          <option value="groq">Groq</option>
          <option value="openrouter">OpenRouter</option>
        </select>
      </div>
      <textarea id="smartInput" placeholder="例如：3樓茶水間水龍頭漏水要維修、買咗 5 盒碳粉 $1250、倉庫剩 12 箱抹手紙..."></textarea>
      <div class="row" style="margin-top:8px;">
        <button class="btn" style="flex:1;" onclick="aiParseInput()">AI 解析預覽</button>
        <button class="btn btn-sub" onclick="document.getElementById('smartInput').value=''">清除</button>
      </div>
      <div id="previewBox" class="hidden" style="margin-top:12px;padding-top:12px;border-top:1px dashed var(--border);">
        <div class="row">
          <select id="recCat">
            <option value="repair">🔧 維修保養</option>
            <option value="purchase">🛒 採購開支</option>
            <option value="inventory">📦 庫存盤點</option>
            <option value="admin">📋 行政雜項</option>
          </select>
          <input type="date" id="recDate">
        </div>
        <div class="row">
          <input type="text" id="recItem" placeholder="項目名稱">
          <input type="number" id="recQty" placeholder="數量" style="max-width:85px;">
          <input type="number" id="recAmount" placeholder="金額" style="max-width:110px;">
        </div>
        <div class="row">
          <input type="text" id="recLoc" placeholder="地點 / 部門">
          <select id="recStatus" style="max-width:120px;">
            <option value="待處理">待處理</option>
            <option value="進行中">進行中</option>
            <option value="已完成">已完成</option>
          </select>
        </div>
        <div class="row">
          <input type="text" id="recNote" placeholder="備註說明">
        </div>
        <button class="btn" style="width:100%;background:var(--success);" onclick="confirmSaveRecord()">確認寫入 Ops Google Sheet</button>
      </div>
    </div>

    <div class="card">
      <div class="card-title"><span>📋 行政紀錄總表</span><span class="muted" id="recCount">0 筆</span></div>
      <div class="pill-group" id="recFilterGroup">
        <button class="pill active" onclick="filterRecords('all', this)">全部</button>
        <button class="pill" onclick="filterRecords('repair', this)">🔧 維修</button>
        <button class="pill" onclick="filterRecords('purchase', this)">🛒 採購</button>
        <button class="pill" onclick="filterRecords('inventory', this)">📦 庫存</button>
        <button class="pill" onclick="filterRecords('admin', this)">📋 行政</button>
      </div>
      <div id="recordList"><div class="muted">載入中...</div></div>
    </div>
  </div>
"""
# === END: ops_app.py (第 5 段 - Ops 預設開啟 To-Do 待辦分頁與 Record 行政紀錄分頁 HTML) ===


# === START: ops_app.py (第 6 段 - Ops 日程 Calendar 分頁、庫存/維修狀態總覽與底部導航列 HTML) ===
OPS_HTML_TABS = r"""  <div id="page-calendar" class="page">
    <div class="card">
      <div class="card-title"><span>📅 新增公司日程 / 巡檢排期</span></div>
      <div class="row">
        <input type="text" id="calTitle" placeholder="日程標題（如：消防年檢、供應商會議）">
        <input type="date" id="calDate" style="max-width:145px;">
      </div>
      <div class="row" style="margin-bottom:0;">
        <input type="time" id="calTime" style="max-width:120px;">
        <input type="text" id="calNote" placeholder="地點或備註（選填）">
        <button class="btn" style="width:auto;" onclick="addCalendar()">新增</button>
      </div>
    </div>
    <div class="card">
      <div class="card-title"><span>近期公司日程</span><span class="muted" id="calCount">0 項</span></div>
      <div id="calList"><div class="muted">載入中...</div></div>
    </div>
  </div>

  <div id="page-summary" class="page">
    <div class="card">
      <div class="card-title"><span>📊 維修 / 採購 / 庫存即時概覽</span></div>
      <div class="row" style="text-align:center;">
        <div style="flex:1;padding:10px;background:var(--bg);border-radius:10px;border:1px solid var(--border);">
          <div class="muted">待處理維修</div>
          <div id="statRepair" style="font-size:20px;font-weight:800;color:var(--warn);">0</div>
        </div>
        <div style="flex:1;padding:10px;background:var(--bg);border-radius:10px;border:1px solid var(--border);">
          <div class="muted">採購總額</div>
          <div id="statPurchase" style="font-size:20px;font-weight:800;color:var(--primary);">$0</div>
        </div>
        <div style="flex:1;padding:10px;background:var(--bg);border-radius:10px;border:1px solid var(--border);">
          <div class="muted">庫存項目</div>
          <div id="statInventory" style="font-size:20px;font-weight:800;color:var(--success);">0</div>
        </div>
      </div>
    </div>
    <div class="card">
      <div class="card-title"><span>🔧 待處理維修與庫存追蹤</span></div>
      <div id="summaryList"><div class="muted">載入中...</div></div>
    </div>
  </div>
</div>

<nav class="bottom-nav">
  <button class="nav-btn active" onclick="switchTab('todo', this)"><span class="ico">📌</span>To-Do</button>
  <button class="nav-btn" onclick="switchTab('record', this)"><span class="ico">📝</span>Record</button>
  <button class="nav-btn" onclick="switchTab('calendar', this)"><span class="ico">📅</span>Calendar</button>
  <button class="nav-btn" onclick="switchTab('summary', this)"><span class="ico">📊</span>Overview</button>
</nav>
"""
# === END: ops_app.py (第 6 段 - Ops 日程 Calendar 分頁、庫存/維修狀態總覽與底部導航列 HTML) ===

# === START: ops_app.py (第 7 段 - 前端 JS 核心狀態、PIN 驗證、主題切換、儀表板載入與 Tools 搜尋) ===
OPS_JS_CORE = r"""<script>
const BASE_PATH = "/ops";
let APP_PIN = localStorage.getItem("ops_pin") || "";
let DASH_DATA = { records: [], todos: [], calendar: [], tools: [] };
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
  if (btn) btn.classList.add("active");
}

function toggleTools(show) {
  const m = document.getElementById("toolsMask");
  if (!m) return;
  if (show) {
    m.classList.remove("hidden");
    document.getElementById("toolSearchInput").focus();
  } else {
    m.classList.add("hidden");
  }
}

function runToolSearch() {
  const q = document.getElementById("toolSearchInput").value.trim().toLowerCase();
  const resEl = document.getElementById("toolSearchResult");
  if (!q) {
    resEl.innerHTML = '<div class="muted">輸入關鍵字即時搜尋...</div>';
    return;
  }
  const hits = [];
  (DASH_DATA.todos || []).forEach(t => {
    const str = `${t.text || ""} ${t.dept || ""}`.toLowerCase();
    if (str.includes(q)) hits.push(`[待辦] ${t.text || ""} (${t.dept || "無部門"})`);
  });
  (DASH_DATA.records || []).forEach(r => {
    const str = `${r.item || ""} ${r.location || ""} ${r.note || ""}`.toLowerCase();
    if (str.includes(q)) hits.push(`[${r.category || "紀錄"}] ${r.item || ""} - ${r.status || ""}`);
  });
  resEl.innerHTML = hits.length
    ? hits.slice(0, 25).map(h => `<div class="list-item" style="font-size:13px;">${h}</div>`).join("")
    : '<div class="muted">找不到相符項目</div>';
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
      errEl.textContent = data.error || "OPS PIN 碼錯誤";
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
      calendar: data.calendar || [],
      tools: data.tools || []
    };
    renderTodos();
    renderRecords();
    renderCalendar();
    renderSummary();
    setSync("已同步");
  } catch (e) {
    setSync("離線", false);
  }
}
"""
# === END: ops_app.py (第 7 段 - 前端 JS 核心狀態、PIN 驗證、主題切換、儀表板載入與 Tools 搜尋) ===


# === START: ops_app.py (第 8 段 - 前端 JS 行政待辦 To-Do 與 AI 智慧行政紀錄寫入及渲染) ===
OPS_JS_FEATURES = r"""
async function addTodo() {
  const text = document.getElementById("todoText").value.trim();
  if (!text) return alert("請輸入行政待辦內容");
  setSync("新增中...");
  await fetch(BASE_PATH + "/api/todo", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({
      sub_action: "add",
      text,
      due: document.getElementById("todoDue").value,
      dept: document.getElementById("todoDept").value.trim(),
      priority: document.getElementById("todoPriority").value
    })
  });
  document.getElementById("todoText").value = "";
  document.getElementById("todoDept").value = "";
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
    listEl.innerHTML = '<div class="muted">暫無行政待辦事項</div>';
    return;
  }
  listEl.innerHTML = todos.map(t => {
    const isDone = Boolean(t.done);
    return `<div class="list-item">
      <div style="flex:1;${isDone ? "text-decoration:line-through;opacity:0.55;" : ""}">
        <div style="font-weight:600;font-size:14px;">
          <span class="badge">${t.priority || "一般"}</span> ${t.text || ""}
        </div>
        <div class="muted" style="margin-top:3px;">${t.due ? "📅 " + t.due : ""} ${t.dept ? "· 👤 " + t.dept : ""}</div>
      </div>
      <button class="btn btn-sub btn-sm" onclick="toggleTodo('${t.row_id || ""}', ${isDone})">${isDone ? "↩️" : "✅"}</button>
    </div>`;
  }).join("");
}

async function aiParseInput() {
  const text = document.getElementById("smartInput").value.trim();
  const engine = document.getElementById("aiEngine").value;
  if (!text) return alert("請先輸入行政紀錄內容");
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
    document.getElementById("recCat").value = d.category || "repair";
    document.getElementById("recDate").value = d.date || new Date().toISOString().slice(0, 10);
    document.getElementById("recItem").value = d.item || text;
    document.getElementById("recQty").value = d.qty || 1;
    document.getElementById("recAmount").value = d.amount || 0;
    document.getElementById("recLoc").value = d.location || "";
    document.getElementById("recStatus").value = d.status || "待處理";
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
    qty: Number(document.getElementById("recQty").value || 1),
    amount: Number(document.getElementById("recAmount").value || 0),
    location: document.getElementById("recLoc").value.trim(),
    status: document.getElementById("recStatus").value,
    note: document.getElementById("recNote").value.trim()
  };
  if (!payload.item) return alert("請填寫項目名稱");
  setSync("寫入中...");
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
}

function filterRecords(type, btn) {
  CURRENT_FILTER = type;
  document.querySelectorAll("#recFilterGroup .pill").forEach(p => p.classList.remove("active"));
  if (btn) btn.classList.add("active");
  renderRecords();
}

function renderRecords() {
  const listEl = document.getElementById("recordList");
  const all = DASH_DATA.records || [];
  const filtered = all.filter(r => CURRENT_FILTER === "all" || r.category === CURRENT_FILTER);
  document.getElementById("recCount").textContent = filtered.length + " 筆";
  if (!filtered.length) {
    listEl.innerHTML = '<div class="muted">暫無符合條件的行政紀錄</div>';
    return;
  }
  listEl.innerHTML = filtered.slice(0, 40).map(r => {
    const amt = Number(r.amount || 0);
    const amtText = amt ? "$" + amt.toLocaleString() : "";
    return `<div class="list-item">
      <div style="flex:1;">
        <div style="font-weight:700;font-size:14px;">
          <span class="badge">${r.category || "admin"}</span> ${r.item || ""} <span class="muted">(${r.status || "待處理"})</span>
        </div>
        <div class="muted" style="margin-top:3px;">${r.date || ""} · 數量:${r.qty || 1} ${r.location ? "· 📍" + r.location : ""} ${r.note ? "· " + r.note : ""}</div>
      </div>
      <div style="font-weight:700;font-size:14px;">${amtText}</div>
    </div>`;
  }).join("");
}
"""
# === END: ops_app.py (第 8 段 - 前端 JS 行政待辦 To-Do 與 AI 智慧行政紀錄寫入及渲染) ===


# === START: ops_app.py (第 9 段 - 日程 Calendar、維修採購庫存總覽、前端初始化與 /app 路由組裝) ===
OPS_JS_INIT = r"""
async function addCalendar() {
  const title = document.getElementById("calTitle").value.trim();
  if (!title) return alert("請輸入日程標題");
  setSync("新增日程...");
  await fetch(BASE_PATH + "/api/calendar", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({
      sub_action: "add",
      title,
      date: document.getElementById("calDate").value,
      time: document.getElementById("calTime").value,
      note: document.getElementById("calNote").value.trim()
    })
  });
  document.getElementById("calTitle").value = "";
  document.getElementById("calNote").value = "";
  await loadDash(true);
}

function renderCalendar() {
  const listEl = document.getElementById("calList");
  const cals = DASH_DATA.calendar || [];
  document.getElementById("calCount").textContent = cals.length + " 項";
  if (!cals.length) {
    listEl.innerHTML = '<div class="muted">暫無公司日程</div>';
    return;
  }
  listEl.innerHTML = cals.map(c => `<div class="list-item">
    <div style="flex:1;">
      <div style="font-weight:700;font-size:14px;">📅 ${c.title || ""}</div>
      <div class="muted" style="margin-top:3px;">${c.date || ""} ${c.time || ""} ${c.note ? "· " + c.note : ""}</div>
    </div>
  </div>`).join("");
}

function renderSummary() {
  const all = DASH_DATA.records || [];
  const repairs = all.filter(r => r.category === "repair" && r.status !== "已完成");
  const purchases = all.filter(r => r.category === "purchase");
  const inventories = all.filter(r => r.category === "inventory");

  const totalPurchase = purchases.reduce((sum, r) => sum + Number(r.amount || 0), 0);
  document.getElementById("statRepair").textContent = repairs.length;
  document.getElementById("statPurchase").textContent = "$" + totalPurchase.toLocaleString();
  document.getElementById("statInventory").textContent = inventories.length;

  const listEl = document.getElementById("summaryList");
  const focusItems = [...repairs, ...inventories];
  if (!focusItems.length) {
    listEl.innerHTML = '<div class="muted">目前無待處理維修或庫存紀錄</div>';
    return;
  }
  listEl.innerHTML = focusItems.slice(0, 30).map(r => `<div class="list-item">
    <div style="flex:1;">
      <div style="font-weight:700;font-size:14px;">
        <span class="badge">${r.category}</span> ${r.item || ""}
      </div>
      <div class="muted" style="margin-top:3px;">狀態：${r.status || "待處理"} · 數量：${r.qty || 1} ${r.location ? "· 📍" + r.location : ""}</div>
    </div>
  </div>`).join("");
}

document.addEventListener("DOMContentLoaded", () => {
  initTheme();
  const todayStr = new Date().toISOString().slice(0, 10);
  const recDate = document.getElementById("recDate");
  const calDate = document.getElementById("calDate");
  if (recDate) recDate.value = todayStr;
  if (calDate) calDate.value = todayStr;
  if (APP_PIN) {
    document.getElementById("pinMask").classList.add("hidden");
    loadDash(false);
  }
});
</script>
</body>
</html>
"""

@ops_bp.route("/app")
def ops_app_page():
    full_html = (
        OPS_HTML_HEAD
        + OPS_HTML_TOP
        + OPS_HTML_MAIN
        + OPS_HTML_TABS
        + OPS_JS_CORE
        + OPS_JS_FEATURES
        + OPS_JS_INIT
    )
    return Response(full_html, mimetype="text/html")
# === END: ops_app.py (第 9 段 - 日程 Calendar、維修採購庫存總覽、前端初始化與 /app 路由組裝) ===
