# === [GENIE_APP.PY PART 1/4 開始：基礎設定、PIN 驗證與 PWA 路由] ===
import os
import json
import re
from datetime import datetime, timezone, timedelta
from flask import Blueprint, request, jsonify, Response
from core_db import gas_call
from core_ai import call_ai
from shared_todo import get_todos, add_todo, update_todo_status
from shared_tag import get_tags, save_tag, delete_tag

genie_bp = Blueprint("genie", __name__)
HKT = timezone(timedelta(hours=8))

def _now_str():
    return datetime.now(HKT).strftime("%Y-%m-%d %H:%M:%S")

def _today_str():
    return datetime.now(HKT).strftime("%Y-%m-%d")

def _check_pin(req):
    expected = os.environ.get("GENIE_PIN", "").strip()
    if not expected:
        return True
    pin = req.headers.get("X-Pin") or req.args.get("pin") or ""
    if not pin and req.is_json:
        pin = (req.get_json(silent=True) or {}).get("pin", "")
    return str(pin).strip() == expected

@genie_bp.route("/manifest.json")
def manifest():
    data = {
        "name": "Genie 個人生活助理",
        "short_name": "Genie",
        "start_url": "/genie/app",
        "scope": "/genie/",
        "display": "standalone",
        "background_color": "#121212",
        "theme_color": "#D4AF37",
        "icons": [
            {
                "src": "data:image/svg+xml,%3Csvg xmlns='http://w3.org' viewBox='0 0 100 100'%3E%3Crect width='100' height='100' rx='22' fill='%2318181b'/%3E%3Cpath d='M50 18 L58 42 L82 50 L58 58 L50 82 L42 58 L18 50 L42 42 Z' fill='%23D4AF37'/%3E%3C/svg%3E",
                "sizes": "192x192",
                "type": "image/svg+xml"
            }
        ]
    }
    return jsonify(data)

@genie_bp.route("/sw.js")
def sw():
    js = "self.addEventListener('install',e=>self.skipWaiting());self.addEventListener('activate',e=>e.waitUntil(clients.claim()));self.addEventListener('fetch',e=>e.respondWith(fetch(e.request).catch(()=>caches.match(e.request))));"
    return Response(js, mimetype="application/javascript")

@genie_bp.route("/app")
def app_page():
    return Response(HTML_TEMPLATE, mimetype="text/html")

@genie_bp.route("/api/verify", methods=["POST"])
def api_verify():
    if not _check_pin(request):
        return jsonify({"ok": False, "error": "PIN 碼錯誤"}), 401
    return jsonify({"ok": True})
# === [GENIE_APP.PY PART 1/4 結束：基礎設定、PIN 驗證與 PWA 路由] ===

# === [GENIE_APP.PY PART 2/4 開始：Bootstrap、To-Do 與 Tools 標籤 API] ===
@genie_bp.route("/api/bootstrap", methods=["GET"])
def api_bootstrap():
    if not _check_pin(request):
        return jsonify({"ok": False, "error": "未授權"}), 401
    try:
        todos = get_todos("GENIE")
        tags = get_tags("GENIE")
        return jsonify({"ok": True, "todos": todos, "tags": tags})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@genie_bp.route("/api/todo", methods=["POST"])
def api_todo():
    if not _check_pin(request):
        return jsonify({"ok": False, "error": "未授權"}), 401
    data = request.get_json(silent=True) or {}
    op = data.get("op", "")
    try:
        if op == "add":
            add_todo("GENIE", data.get("task", ""), data.get("list_name", "General"), data.get("note", ""))
        elif op == "status":
            update_todo_status("GENIE", data.get("task", ""), data.get("status", "DONE"), data.get("list_name", "General"), data.get("note", ""))
        return jsonify({"ok": True, "todos": get_todos("GENIE")})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@genie_bp.route("/api/tag", methods=["POST"])
def api_tag():
    if not _check_pin(request):
        return jsonify({"ok": False, "error": "未授權"}), 401
    data = request.get_json(silent=True) or {}
    op = data.get("op", "")
    try:
        if op == "save":
            save_tag("GENIE", data.get("label", ""), data.get("command", ""), data.get("category", "General"))
        elif op == "delete":
            delete_tag("GENIE", data.get("label", ""))
        return jsonify({"ok": True, "tags": get_tags("GENIE")})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
# === [GENIE_APP.PY PART 2/4 結束：Bootstrap、To-Do 與 Tools 標籤 API] ===

# === [GENIE_APP.PY PART 3/4 開始：AI 解析與主對話 /api/chat 路由] ===
@genie_bp.route("/api/chat", methods=["POST"])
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
            sys_prompt = f"你是 Genie，貼心高效的香港個人生活助理（繁體中文回覆）。目前香港時間：{_now_str()}。"
            reply = call_ai(text or "請分析這張圖片", system_instruction=sys_prompt, image_bytes=img_bytes, mime_type=mime_type)
            gas_call("GENIE", {"action": "append", "sheet": "genie_logs", "row": [_now_str(), "CHAT", text, reply[:500]]})
            return jsonify({"ok": True, "reply": reply})

        sys_prompt = f"""你是 Genie 個人生活數據解析器。目前香港日期：{_today_str()}，時間：{_now_str()}。
請分析用戶輸入（文字或收據/食物/體脂磅/產品照片），回傳純 JSON（不要 markdown 標記）：
{{
  "category": "Expense" | "Food" | "Body" | "Skincare" | "Inventory" | "Todo",
  "sheet": "對應分頁名稱 (Expense / Food / Body / Skincare / Inventory / TO-DO)",
  "row": ["依分類填入對應欄位陣列"],
  "reply": "簡短親切的繁體中文確認回覆，列出已記錄的關鍵數據"
}}
欄位規則：
- Expense: [Date, Item, Category, Amount_HKD, Payment, Note]
- Food: [Date, MealType, FoodItem, Calories_kcal, Protein_g, Note]
- Body: [Date, Weight_kg, BodyFat_pct, Muscle_kg, Note]
- Skincare: [Date, Product, Step, Frequency, Note]
- Inventory: [Timestamp, Item, Qty, Unit, Location, Status]
- Todo: [Timestamp, Task, "OPEN", "General", Note]
"""
        raw = call_ai(text or "請解析圖片中的生活紀錄數據", system_instruction=sys_prompt, image_bytes=img_bytes, mime_type=mime_type, json_mode=True)
        clean_json = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
        parsed = json.loads(clean_json)

        target_sheet = parsed.get("sheet", "Expense")
        row_data = parsed.get("row", [])
        reply_msg = parsed.get("reply", "已成功記錄！")

        if row_data:
            gas_call("GENIE", {"action": "append", "sheet": target_sheet, "row": row_data})

        return jsonify({
            "ok": True,
            "reply": reply_msg,
            "category": parsed.get("category"),
            "todos": get_todos("GENIE") if target_sheet == "TO-DO" else None
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
# === [GENIE_APP.PY PART 3/4 結束：AI 解析與主對話 /api/chat 路由] ===

# === [GENIE_APP.PY PART 4A/4 開始：琥珀金 PWA 前端 HTML 與 CSS] ===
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
  header { padding: 14px 16px; background: var(--card); border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; }
  .brand { font-weight: 700; font-size: 17px; color: var(--gold); letter-spacing: 0.5px; }
  .tabs { display: flex; gap: 6px; }
  .tab-btn { background: transparent; border: 1px solid var(--border); color: var(--muted); padding: 6px 12px; border-radius: 18px; font-size: 13px; cursor: pointer; }
  .tab-btn.active { background: var(--gold-dim); border-color: var(--gold); color: var(--gold); font-weight: 600; }
  main { flex: 1; overflow-y: auto; padding: 14px; display: flex; flex-direction: column; gap: 12px; }
  .panel { display: none; flex-direction: column; gap: 12px; }
  .panel.active { display: flex; }
  .msg { max-width: 85%; padding: 10px 14px; border-radius: 14px; font-size: 14px; line-height: 1.5; white-space: pre-wrap; word-break: break-word; }
  .msg.user { align-self: flex-end; background: var(--gold); color: #121212; font-weight: 500; }
  .msg.bot { align-self: flex-start; background: var(--card); border: 1px solid var(--border); }
  .tag-bar { display: flex; flex-wrap: wrap; gap: 6px; }
  .tag-chip { background: var(--card); border: 1px solid var(--border); color: var(--text); padding: 6px 11px; border-radius: 16px; font-size: 12px; cursor: pointer; }
  .todo-item { display: flex; align-items: center; justify-content: space-between; gap: 10px; background: var(--card); border: 1px solid var(--border); padding: 10px 12px; border-radius: 12px; }
  .todo-item.done { opacity: 0.5; text-decoration: line-through; }
  .todo-badge { font-size: 11px; color: var(--gold); background: var(--gold-dim); padding: 2px 7px; border-radius: 8px; }
  footer { padding: 10px 12px; background: var(--card); border-top: 1px solid var(--border); display: flex; flex-direction: column; gap: 8px; }
  .mode-row, .input-row { display: flex; gap: 8px; align-items: center; }
  .mode-pill { font-size: 12px; padding: 4px 10px; border-radius: 12px; border: 1px solid var(--border); color: var(--muted); background: transparent; cursor: pointer; }
  .mode-pill.active { border-color: var(--gold); color: var(--gold); background: var(--gold-dim); }
  input[type="text"], input[type="password"] { flex: 1; background: #121212; border: 1px solid var(--border); color: var(--text); padding: 10px 12px; border-radius: 12px; font-size: 15px; outline: none; }
  input[type="text"]:focus { border-color: var(--gold); }
  .btn-gold { background: var(--gold); color: #121212; border: none; padding: 10px 16px; border-radius: 12px; font-weight: 700; font-size: 14px; cursor: pointer; }
  .btn-icon { background: #252529; color: var(--text); border: 1px solid var(--border); padding: 10px 12px; border-radius: 12px; cursor: pointer; font-size: 15px; }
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
    <button class="tab-btn active" onclick="switchTab('main', this)">對話紀錄</button>
    <button class="tab-btn" onclick="switchTab('todo', this)">To-Do</button>
    <button class="tab-btn" onclick="switchTab('tools', this)">Tools</button>
  </div>
</header>
<main>
  <div id="panel-main" class="panel active">
    <div id="quickTags" class="tag-bar"></div>
    <div id="chatBox" style="display:flex;flex-direction:column;gap:10px;">
      <div class="msg bot">你好！傳送文字或收據/食物照片，我會自動幫你分類記帳、飲食、體脂、護膚或庫存。</div>
    </div>
  </div>
  <div id="panel-todo" class="panel">
    <div style="display:flex;gap:8px;">
      <input type="text" id="newTodoTask" placeholder="新增待辦事項...">
      <input type="text" id="newTodoList" placeholder="分類" value="General" style="max-width:95px;">
      <button class="btn-gold" onclick="createTodo()">新增</button>
    </div>
    <div id="todoList" style="display:flex;flex-direction:column;gap:8px;"></div>
  </div>
  <div id="panel-tools" class="panel">
    <div style="font-size:13px;color:var(--muted);">新增常用快捷指令標籤（點擊一鍵送出）：</div>
    <div style="display:flex;flex-direction:column;gap:8px;background:var(--card);padding:12px;border-radius:12px;border:1px solid var(--border);">
      <input type="text" id="tagLabel" placeholder="標籤名稱（例：早餐咖啡）">
      <input type="text" id="tagCmd" placeholder="指令內容（例：飲食 早餐 美式咖啡 15kcal）">
      <button class="btn-gold" onclick="createTag()">儲存快捷標籤</button>
    </div>
    <div id="manageTags" style="display:flex;flex-direction:column;gap:8px;"></div>
  </div>
</main>
<footer>
  <div class="mode-row">
    <button class="mode-pill active" id="modeRecord" onclick="setMode('record')">📝 自動記帳/紀錄</button>
    <button class="mode-pill" id="modeChat" onclick="setMode('chat')">💬 純聊天問答</button>
    <span id="imgBadge" style="font-size:12px;color:var(--gold);display:none;">📎 已選圖片</span>
  </div>
  <div class="input-row">
    <input type="file" id="imgInput" accept="image/*" style="display:none;" onchange="onPickImg()">
    <button class="btn-icon" onclick="document.getElementById('imgInput').click()">📷</button>
    <input type="text" id="msgInput" placeholder="輸入紀錄或問題..." onkeydown="if(event.key==='Enter')sendMsg()">
    <button class="btn-gold" onclick="sendMsg()">傳送</button>
  </div>
</footer>

# === [GENIE_APP.PY PART 4A/4 結束：琥珀金 PWA 前端 HTML 與 CSS] ===



# === [GENIE_APP.PY PART 4B/4 Start：JavaScript 互動邏輯與檔案] ===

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
  } else if (!auto) {
    document.getElementById('pinErr').textContent = 'PIN 碼錯誤，請重試';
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
  const r = await fetch('/genie/api/bootstrap', {headers: {'X-Pin': PIN}});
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
  const r = await fetch('/genie/api/todo', {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Pin': PIN},
    body: JSON.stringify({op: 'add', task, list_name})
  });
  const d = await r.json();
  if (d.ok) renderTodos(d.todos);
}

async function toggleTodo(task, curStatus, list_name) {
  const nextStatus = curStatus === 'DONE' ? 'OPEN' : 'DONE';
  const r = await fetch('/genie/api/todo', {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Pin': PIN},
    body: JSON.stringify({op: 'status', task, status: nextStatus, list_name})
  });
  const d = await r.json();
  if (d.ok) renderTodos(d.todos);
}

async function delTodo(task, list_name) {
  const r = await fetch('/genie/api/todo', {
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
  const r = await fetch('/genie/api/tag', {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Pin': PIN},
    body: JSON.stringify({op: 'save', label, command})
  });
  const d = await r.json();
  if (d.ok) renderTags(d.tags);
}

async function removeTag(label) {
  const r = await fetch('/genie/api/tag', {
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
    const r = await fetch('/genie/api/chat', {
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
# === [GENIE_APP.PY PART 4B/4 結束：JavaScript 互動邏輯與檔案結尾] ===

