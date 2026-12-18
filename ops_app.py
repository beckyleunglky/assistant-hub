# === [OPS_APP.PY PART 1/4 開始：基礎設定、PIN 驗證與 PWA 路由] ===
import os
import json
import re
from datetime import datetime, timezone, timedelta
from flask import Blueprint, request, jsonify, Response
from core_db import gas_call
from core_ai import call_ai
from shared_todo import get_todos, add_todo, update_todo_status
from shared_tag import get_tags, save_tag, delete_tag

ops_bp = Blueprint("ops", __name__)
HKT = timezone(timedelta(hours=8))

def _now_str():
    return datetime.now(HKT).strftime("%Y-%m-%d %H:%M:%S")

def _today_str():
    return datetime.now(HKT).strftime("%Y-%m-%d")

def _check_pin(req):
    expected = os.environ.get("OPS_PIN", "").strip()
    if not expected:
        return True
    pin = req.headers.get("X-Pin") or req.args.get("pin") or ""
    if not pin and req.is_json:
        pin = (req.get_json(silent=True) or {}).get("pin", "")
    return str(pin).strip() == expected

@ops_bp.route("/manifest.json")
def manifest():
    data = {
        "name": "Ops 公司行政助手",
        "short_name": "Ops",
        "start_url": "/ops/app",
        "scope": "/ops/",
        "display": "standalone",
        "background_color": "#141210",
        "theme_color": "#D97706",
        "icons": [
            {
                "src": "data:image/svg+xml,%3Csvg xmlns='http://w3.org' viewBox='0 0 100 100'%3E%3Crect width='100' height='100' rx='22' fill='%231c1917'/%3E%3Crect x='22' y='24' width='56' height='14' rx='4' fill='%23D97706'/%3E%3Crect x='22' y='43' width='56' height='14' rx='4' fill='%23F59E0B'/%3E%3Crect x='22' y='62' width='56' height='14' rx='4' fill='%23B45309'/%3E%3C/svg%3E",
                "sizes": "192x192",
                "type": "image/svg+xml"
            }
        ]
    }
    return jsonify(data)

@ops_bp.route("/sw.js")
def sw():
    js = "self.addEventListener('install',e=>self.skipWaiting());self.addEventListener('activate',e=>e.waitUntil(clients.claim()));self.addEventListener('fetch',e=>e.respondWith(fetch(e.request).catch(()=>caches.match(e.request))));"
    return Response(js, mimetype="application/javascript")

@ops_bp.route("/app")
def app_page():
    return Response(HTML_TEMPLATE, mimetype="text/html")

@ops_bp.route("/api/verify", methods=["POST"])
def api_verify():
    if not _check_pin(request):
        return jsonify({"ok": False, "error": "Ops PIN 碼錯誤"}), 401
    return jsonify({"ok": True})
# === [OPS_APP.PY PART 1/4 結束：基礎設定、PIN 驗證與 PWA 路由] ===


# === [OPS_APP.PY PART 2/4 開始：Bootstrap、To-Do 與 Tools 標籤 API] ===
@ops_bp.route("/api/bootstrap", methods=["GET"])
def api_bootstrap():
    if not _check_pin(request):
        return jsonify({"ok": False, "error": "未授權"}), 401
    try:
        todos = get_todos("OPS")
        tags = get_tags("OPS")
        return jsonify({"ok": True, "todos": todos, "tags": tags})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@ops_bp.route("/api/todo", methods=["POST"])
def api_todo():
    if not _check_pin(request):
        return jsonify({"ok": False, "error": "未授權"}), 401
    data = request.get_json(silent=True) or {}
    op = data.get("op", "")
    try:
        if op == "add":
            add_todo("OPS", data.get("task", ""), data.get("list_name", "General"), data.get("note", ""))
        elif op == "status":
            update_todo_status("OPS", data.get("task", ""), data.get("status", "DONE"), data.get("list_name", "General"), data.get("note", ""))
        return jsonify({"ok": True, "todos": get_todos("OPS")})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@ops_bp.route("/api/tag", methods=["POST"])
def api_tag():
    if not _check_pin(request):
        return jsonify({"ok": False, "error": "未授權"}), 401
    data = request.get_json(silent=True) or {}
    op = data.get("op", "")
    try:
        if op == "save":
            save_tag("OPS", data.get("label", ""), data.get("command", ""), data.get("category", "General"))
        elif op == "delete":
            delete_tag("OPS", data.get("label", ""))
        return jsonify({"ok": True, "tags": get_tags("OPS")})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
# === [OPS_APP.PY PART 2/4 結束：Bootstrap、To-Do 與 Tools 標籤 API] ===

# === [OPS_APP.PY PART 3/4 開始：公司行政解析與共用日曆 /api/chat 路由] ===
@ops_bp.route("/api/chat", methods=["POST"])
def api_chat():
    if not _check_pin(request):
        return jsonify({"ok": False, "error": "未授權"}), 401

    mode = request.form.get("mode", "record")
    text = (request.form.get("text") or "").strip()
    img_file = request.files.get("image")
    img_bytes = img_file.read() if img_file else None
    mime_type = img_file.mimetype if img_file else "image/jpeg"

    if not text and not img_bytes:
        return jsonify({"ok": False, "error": "請輸入內容或上傳圖片"}), 400

    try:
        if mode == "chat":
            sys_prompt = f"你是 Ops，專業精準的香港公司行政與物業營運助手（繁體中文回覆）。目前香港時間：{_now_str()}。"
            reply = call_ai(text or "請分析這張現場/單據圖片", system_instruction=sys_prompt, image_bytes=img_bytes, mime_type=mime_type)
            gas_call("OPS", {"action": "append", "sheet": "ops_logs", "row": [_now_str(), "CHAT", text, reply[:500]]})
            return jsonify({"ok": True, "reply": reply})

        sys_prompt = f"""你是 Ops 公司行政數據解析器。目前香港日期：{_today_str()}，時間：{_now_str()}。
請分析用戶輸入（文字或報價單/發票/現場維修照片），回傳純 JSON（不要 markdown 標記）：
{{
  "type": "sheet" | "calendar",
  "category": "Maintenance" | "Purchasing" | "Inventory" | "Todo" | "Calendar",
  "sheet": "Maintenance / Purchasing / Inventory / TO-DO",
  "row": ["依分類填入對應欄位陣列"],
  "cal": {{"title": "行程標題", "start": "YYYY-MM-DDTHH:MM:00", "end": "YYYY-MM-DDTHH:MM:00", "desc": "備註"}},
  "reply": "簡短專業的繁體中文確認回覆，列出關鍵明細"
}}
規則：
- Maintenance: [Date, Location, Issue, Vendor, Cost_HKD, Status, Note]
- Purchasing: [Date, Item, Qty, UnitPrice_HKD, Total_HKD, Supplier, Status]
- Inventory: [Timestamp, Item, Qty, Unit, Location, Status]
- Todo: [Timestamp, Task, "OPEN", "General", Note]
- 若涉及預約師傅、保養排程、會議行程，設 type="calendar" 並填寫 cal 物件（預設時長 1 小時）。
"""
        raw = call_ai(text or "請解析圖片中的單據或維修項目", system_instruction=sys_prompt, image_bytes=img_bytes, mime_type=mime_type, json_mode=True)
        clean_json = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
        parsed = json.loads(clean_json)

        rec_type = parsed.get("type", "sheet")
        reply_msg = parsed.get("reply", "已成功登記！")

        if rec_type == "calendar" and parsed.get("cal"):
            cal = parsed["cal"]
            gas_call("OPS", {
                "action": "cal_add",
                "title": cal.get("title", text[:40]),
                "start": cal.get("start"),
                "end": cal.get("end"),
                "description": cal.get("desc", "")
            })
            return jsonify({"ok": True, "reply": reply_msg, "category": "Calendar"})

        target_sheet = parsed.get("sheet", "Maintenance")
        row_data = parsed.get("row", [])
        if row_data:
            gas_call("OPS", {"action": "append", "sheet": target_sheet, "row": row_data})

        return jsonify({
            "ok": True,
            "reply": reply_msg,
            "category": parsed.get("category"),
            "todos": get_todos("OPS") if target_sheet == "TO-DO" else None
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
# === [OPS_APP.PY PART 3/4 結束：公司行政解析與共用日曆 /api/chat 路由] ===



# === [OPS_APP.PY PART 4A/4 開始：暖焦糖 PWA 前端 HTML 與 CSS] ===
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
  * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, sans-serif; background: var(--bg); color: var(--text); display: flex; flex-direction: column; height: 100dvh; }
  header { padding: 14px 16px; background: var(--card); border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; }
  .brand { font-weight: 700; font-size: 17px; color: var(--amber); letter-spacing: 0.5px; }
  .tabs { display: flex; gap: 6px; }
  .tab-btn { background: transparent; border: 1px solid var(--border); color: var(--muted); padding: 6px 12px; border-radius: 18px; font-size: 13px; cursor: pointer; }
  .tab-btn.active { background: var(--amber-dim); border-color: var(--amber); color: var(--amber); font-weight: 600; }
  main { flex: 1; overflow-y: auto; padding: 14px; display: flex; flex-direction: column; gap: 12px; }
  .panel { display: none; flex-direction: column; gap: 12px; }
  .panel.active { display: flex; }
  .msg { max-width: 85%; padding: 10px 14px; border-radius: 14px; font-size: 14px; line-height: 1.5; white-space: pre-wrap; word-break: break-word; }
  .msg.user { align-self: flex-end; background: var(--amber); color: #141210; font-weight: 600; }
  .msg.bot { align-self: flex-start; background: var(--card); border: 1px solid var(--border); }
  .tag-bar { display: flex; flex-wrap: wrap; gap: 6px; }
  .tag-chip { background: var(--card); border: 1px solid var(--border); color: var(--text); padding: 6px 11px; border-radius: 16px; font-size: 12px; cursor: pointer; }
  .todo-item { display: flex; align-items: center; justify-content: space-between; gap: 10px; background: var(--card); border: 1px solid var(--border); padding: 10px 12px; border-radius: 12px; }
  .todo-item.done { opacity: 0.5; text-decoration: line-through; }
  .todo-badge { font-size: 11px; color: var(--amber); background: var(--amber-dim); padding: 2px 7px; border-radius: 8px; }
  footer { padding: 10px 12px; background: var(--card); border-top: 1px solid var(--border); display: flex; flex-direction: column; gap: 8px; }
  .mode-row, .input-row { display: flex; gap: 8px; align-items: center; }
  .mode-pill { font-size: 12px; padding: 4px 10px; border-radius: 12px; border: 1px solid var(--border); color: var(--muted); background: transparent; cursor: pointer; }
  .mode-pill.active { border-color: var(--amber); color: var(--amber); background: var(--amber-dim); }
  input[type="text"], input[type="password"] { flex: 1; background: #141210; border: 1px solid var(--border); color: var(--text); padding: 10px 12px; border-radius: 12px; font-size: 15px; outline: none; }
  input[type="text"]:focus { border-color: var(--amber); }
  .btn-amber { background: var(--amber); color: #141210; border: none; padding: 10px 16px; border-radius: 12px; font-weight: 700; font-size: 14px; cursor: pointer; }
  .btn-icon { background: #292524; color: var(--text); border: 1px solid var(--border); padding: 10px 12px; border-radius: 12px; cursor: pointer; font-size: 15px; }
  #pinOverlay { position: fixed; inset: 0; background: var(--bg); z-index: 99; display: flex; flex-direction: column; justify-content: center; align-items: center; padding: 24px; gap: 14px; }
</style>
</head>
<body>
<div id="pinOverlay">
  <div style="font-size:22px;font-weight:700;color:var(--amber);">🗂️ Ops 公司行政助手</div>
  <div style="font-size:13px;color:var(--muted);">請輸入 Ops 專屬 PIN 碼解鎖</div>
  <input type="password" id="pinInput" placeholder="輸入 PIN 碼" style="max-width:240px;text-align:center;">
  <button class="btn-amber" onclick="verifyPin()" style="width:240px;">解鎖進入</button>
  <div id="pinErr" style="color:#f87171;font-size:13px;"></div>
</div>
<header>
  <div class="brand">🗂️ OPS HUB</div>
  <div class="tabs">
    <button class="tab-btn active" onclick="switchTab('main', this)">行政登記</button>
    <button class="tab-btn" onclick="switchTab('todo', this)">To-Do</button>
    <button class="tab-btn" onclick="switchTab('tools', this)">Tools</button>
  </div>
</header>
<main>
  <div id="panel-main" class="panel active">
    <div id="quickTags" class="tag-bar"></div>
    <div id="chatBox" style="display:flex;flex-direction:column;gap:10px;">
      <div class="msg bot">你好！傳送維修通報、採購報價單、庫存盤點或師傅預約排程，系統將自動寫入公司試算表或共用日曆。</div>
    </div>
  </div>
  <div id="panel-todo" class="panel">
    <div style="display:flex;gap:8px;">
      <input type="text" id="newTodoTask" placeholder="新增公司待辦事項...">
      <input type="text" id="newTodoList" placeholder="部門/分類" value="General" style="max-width:95px;">
      <button class="btn-amber" onclick="createTodo()">新增</button>
    </div>
    <div id="todoList" style="display:flex;flex-direction:column;gap:8px;"></div>
  </div>
  <div id="panel-tools" class="panel">
    <div style="font-size:13px;color:var(--muted);">新增常用行政快捷指令（點擊一鍵送出）：</div>
    <div style="display:flex;flex-direction:column;gap:8px;background:var(--card);padding:12px;border-radius:12px;border:1px solid var(--border);">
      <input type="text" id="tagLabel" placeholder="標籤名稱（例：冷氣保養）">
      <input type="text" id="tagCmd" placeholder="指令內容（例：維修 辦公室冷氣滴水 聯絡承辦商）">
      <button class="btn-amber" onclick="createTag()">儲存快捷標籤</button>
    </div>
    <div id="manageTags" style="display:flex;flex-direction:column;gap:8px;"></div>
  </div>
</main>
<footer>
  <div class="mode-row">
    <button class="mode-pill active" id="modeRecord" onclick="setMode('record')">📋 行政/日曆登記</button>
    <button class="mode-pill" id="modeChat" onclick="setMode('chat')">💬 行政諮詢</button>
    <span id="imgBadge" style="font-size:12px;color:var(--amber);display:none;">📎 已選圖片</span>
  </div>
  <div class="input-row">
    <input type="file" id="imgInput" accept="image/*" style="display:none;" onchange="onPickImg()">
    <button class="btn-icon" onclick="document.getElementById('imgInput').click()">📷</button>
    <input type="text" id="msgInput" placeholder="輸入維修、採購或排程..." onkeydown="if(event.key==='Enter')sendMsg()">
    <button class="btn-amber" onclick="sendMsg()">傳送</button>
  </div>
</footer>
# === [OPS_APP.PY PART 4A/4 END：暖焦糖 PWA 前端 HTML 與 CSS] ===



# === [OPS_APP.PY PART 4B/4 START：JavaScript 互動邏輯與檔案結尾] ===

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
  } else if (!auto) {
    document.getElementById('pinErr').textContent = 'Ops PIN 碼錯誤，請重試';
  }
}

if (PIN) verifyPin(true);

function switchTab(name, btn) {
  document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  document.getElementById('panel-' + name).classList.add('active');
  btn.classList.add('active');
}

function setMode(m) {
  MODE = m;
  document.getElementById('modeRecord').classList.toggle('active', m === 'record');
  document.getElementById('modeChat').classList.toggle('active', m === 'chat');
}

function onPickImg() {
  const f = document.getElementById('imgInput').files[0];
  document.getElementById('imgBadge').style.display = f ? 'inline' : 'none';
}

function appendMsg(text, who) {
  const box = document.getElementById('chatBox');
  const div = document.createElement('div');
  div.className = 'msg ' + who;
  div.textContent = text;
  box.appendChild(div);
  box.parentElement.scrollTop = box.parentElement.scrollHeight;
  return div;
}

async function loadBootstrap() {
  const r = await fetch('/ops/api/bootstrap', {headers: {'X-Pin': PIN}});
  const d = await r.json();
  if (d.ok) {
    renderTodos(d.todos || []);
    renderTags(d.tags || []);
  }
}

function renderTodos(list) {
  const el = document.getElementById('todoList');
  el.innerHTML = '';
  list.forEach(item => {
    const row = document.createElement('div');
    row.className = 'todo-item' + (item.status === 'DONE' ? ' done' : '');
    row.innerHTML = `
      <div style="flex:1;cursor:pointer;" onclick="toggleTodo('${item.task.replace(/'/g,"\\'")}', '${item.status}', '${item.list_name.replace(/'/g,"\\'")}')">
        <span class="todo-badge">${item.list_name}</span> ${item.task}
      </div>
      <button class="btn-icon" style="padding:4px 8px;font-size:12px;" onclick="delTodo('${item.task.replace(/'/g,"\\'")}', '${item.list_name.replace(/'/g,"\\'")}')">✕</button>
    `;
    el.appendChild(row);
  });
}

async function createTodo() {
  const task = document.getElementById('newTodoTask').value.trim();
  const list_name = document.getElementById('newTodoList').value.trim() || 'General';
  if (!task) return;
  document.getElementById('newTodoTask').value = '';
  const r = await fetch('/ops/api/todo', {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Pin': PIN},
    body: JSON.stringify({op: 'add', task, list_name})
  });
  const d = await r.json();
  if (d.ok) renderTodos(d.todos);
}

async function toggleTodo(task, curStatus, list_name) {
  const nextStatus = curStatus === 'DONE' ? 'OPEN' : 'DONE';
  const r = await fetch('/ops/api/todo', {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Pin': PIN},
    body: JSON.stringify({op: 'status', task, status: nextStatus, list_name})
  });
  const d = await r.json();
  if (d.ok) renderTodos(d.todos);
}

async function delTodo(task, list_name) {
  const r = await fetch('/ops/api/todo', {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Pin': PIN},
    body: JSON.stringify({op: 'status', task, status: 'DELETED', list_name})
  });
  const d = await r.json();
  if (d.ok) renderTodos(d.todos);
}

function renderTags(tags) {
  const quick = document.getElementById('quickTags');
  const manage = document.getElementById('manageTags');
  quick.innerHTML = '';
  manage.innerHTML = '';
  tags.forEach(t => {
    const chip = document.createElement('button');
    chip.className = 'tag-chip';
    chip.textContent = t.label;
    chip.onclick = () => {
      document.getElementById('msgInput').value = t.command;
      sendMsg();
    };
    quick.appendChild(chip);

    const row = document.createElement('div');
    row.className = 'todo-item';
    row.innerHTML = `
      <div><b>${t.label}</b><div style="font-size:12px;color:var(--muted);">${t.command}</div></div>
      <button class="btn-icon" style="padding:4px 8px;font-size:12px;" onclick="removeTag('${t.label.replace(/'/g,"\\'")}')">刪除</button>
    `;
    manage.appendChild(row);
  });
}

async function createTag() {
  const label = document.getElementById('tagLabel').value.trim();
  const command = document.getElementById('tagCmd').value.trim();
  if (!label || !command) return;
  document.getElementById('tagLabel').value = '';
  document.getElementById('tagCmd').value = '';
  const r = await fetch('/ops/api/tag', {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Pin': PIN},
    body: JSON.stringify({op: 'save', label, command})
  });
  const d = await r.json();
  if (d.ok) renderTags(d.tags);
}

async function removeTag(label) {
  const r = await fetch('/ops/api/tag', {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Pin': PIN},
    body: JSON.stringify({op: 'delete', label})
  });
  const d = await r.json();
  if (d.ok) renderTags(d.tags);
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
  fd.append('mode', MODE);
  fd.append('text', text);
  if (file) fd.append('image', file);

  try {
    const r = await fetch('/ops/api/chat', {
      method: 'POST',
      headers: {'X-Pin': PIN},
      body: fd
    });
    const d = await r.json();
    loading.textContent = d.ok ? d.reply : ('錯誤：' + (d.error || '未知錯誤'));
    if (d.todos) renderTodos(d.todos);
  } catch (e) {
    loading.textContent = '連線失敗：' + e.message;
  }
}
</script>
</body>
</html>
"""
# === [OPS_APP.PY PART 4B/4 結束：JavaScript 互動邏輯與檔案結尾] ===
