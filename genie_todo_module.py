# === [TODO_MODULE 1/4] START ===
# 功能：To-Do 待辦事項模組 - 系統依賴、背景自動建表與完整後端 API 路由
import os
import threading
from flask import request, jsonify

def init_todo_module(app, check_pin_func, call_gas_func):
    GAS_WEBAPP_URL = os.environ.get("GENIE_GAS_URL", "").strip()

    def ensure_todo_sheet():
        try:
            call_gas_func({"action": "init_todo_sheet"}, method="POST")
        except Exception as e:
            print("Todo sheet init error:", e)

    threading.Thread(target=ensure_todo_sheet, daemon=True).start()

    @app.route("/api/todo/list", methods=["POST"])
    def todo_list():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        res = call_gas_func({"action": "get_todo_list", "sheet_name": data.get("sheet_name", "ToDo")}, method="GET")
        return jsonify(res)

    @app.route("/api/todo/add", methods=["POST"])
    def todo_add():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        res = call_gas_func({
            "action": "add_todo",
            "sheet_name": data.get("sheet_name", "ToDo"),
            "task": data.get("task", ""),
            "due_date": data.get("due_date", ""),
            "priority": data.get("priority", "中"),
            "remark": data.get("remark", "")
        }, method="POST")
        return jsonify(res)

    @app.route("/api/todo/toggle", methods=["POST"])
    def todo_toggle():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        res = call_gas_func({
            "action": "toggle_todo",
            "sheet_name": data.get("sheet_name", "ToDo"),
            "row": data.get("row"),
            "done": data.get("done", True)
        }, method="POST")
        return jsonify(res)

    @app.route("/api/todo/update", methods=["POST"])
    def todo_update():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        res = call_gas_func({
            "action": "update_todo",
            "sheet_name": data.get("sheet_name", "ToDo"),
            "row": data.get("row"),
            "task": data.get("task", ""),
            "due_date": data.get("due_date", ""),
            "priority": data.get("priority", "中"),
            "remark": data.get("remark", "")
        }, method="POST")
        return jsonify(res)

    @app.route("/api/todo/delete", methods=["POST"])
    def todo_delete():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        res = call_gas_func({"action": "delete_todo", "sheet_name": data.get("sheet_name", "ToDo"), "row": data.get("row")}, method="POST")
        return jsonify(res)

    @app.route("/api/todo/sheets", methods=["POST"])
    def todo_sheets():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        return jsonify(call_gas_func({"action": "get_todo_sheets"}, method="GET"))

    @app.route("/api/todo/create_sheet", methods=["POST"])
    def todo_create_sheet():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        return jsonify(call_gas_func({"action": "create_todo_sheet", "title": data.get("title", "")}, method="POST"))

    @app.route("/api/todo/rename_sheet", methods=["POST"])
    def todo_rename_sheet():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        return jsonify(call_gas_func({"action": "rename_todo_sheet", "old_title": data.get("old_title", ""), "new_title": data.get("new_title", "")}, method="POST"))

    @app.route("/api/todo/delete_sheet", methods=["POST"])
    def todo_delete_sheet():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        return jsonify(call_gas_func({"action": "delete_todo_sheet", "title": data.get("title", "")}, method="POST"))
# === [TODO_MODULE 1/4] END ===


# === [TODO_MODULE 2/4] START ===
# 功能：To-Do 待辦事項前端樣式 (TODO_CSS) 與彈窗結構 (TODO_HTML)
TODO_CSS = """
.todo-modal-card { width: 95%; max-width: 650px; height: 84vh; max-height: 780px; display: flex; flex-direction: column; overflow: hidden; padding: 0 !important; background: #FFFDF9; border: 1px solid #FDE68A; }
.todo-header { padding: 14px 18px 10px 18px; background: #FFF8E7; border-bottom: 1px solid #FDE68A; display: flex; justify-content: space-between; align-items: center; }
.todo-title { font-size: 16px; font-weight: 800; color: #78350F; display: flex; align-items: center; gap: 6px; }
.todo-tabs-bar { display: flex; align-items: center; gap: 6px; padding: 8px 16px; background: #FEF3C7; border-bottom: 1px solid #FDE68A; overflow-x: auto; white-space: nowrap; }
.todo-tabs-bar::-webkit-scrollbar { height: 3px; }
.todo-tab-btn { padding: 5px 12px; border-radius: 16px; border: 1px solid #FCD34D; background: #FFFFFF; color: #92400E; font-size: 12px; font-weight: 700; cursor: pointer; display: inline-flex; align-items: center; gap: 4px; transition: all 0.15s; }
.todo-tab-btn.active { background: #F59E0B; color: #FFFFFF; border-color: #D97706; box-shadow: 0 2px 6px rgba(245, 158, 11, 0.25); }
.todo-tab-add { padding: 5px 10px; border-radius: 16px; border: 1px dashed #D97706; background: rgba(255,255,255,0.6); color: #B45309; font-size: 12px; font-weight: 700; cursor: pointer; }
.todo-add-bar { padding: 10px 16px; background: #FFFFFF; border-bottom: 1px solid #F3F4F6; display: flex; flex-direction: column; gap: 6px; }
.todo-input-row { display: flex; gap: 6px; }
.todo-input { flex: 1; padding: 8px 10px; border-radius: 8px; border: 1px solid #FCD34D; font-size: 13px; background: #FFFDF7; font-family: inherit; }
.todo-body { flex: 1; overflow-y: auto; padding: 12px 16px; display: flex; flex-direction: column; gap: 8px; }
.todo-item { background: #FFFFFF; border: 1px solid #FDE68A; border-radius: 10px; padding: 10px 12px; display: flex; align-items: flex-start; gap: 10px; box-shadow: 0 1px 4px rgba(120, 53, 15, 0.04); }
.todo-item.done { opacity: 0.65; background: #F9FAFB; border-color: #E5E7EB; }
.todo-item.done .todo-task-text { text-decoration: line-through; color: #9CA3AF; }
.todo-checkbox { width: 18px; height: 18px; margin-top: 2px; accent-color: #F59E0B; cursor: pointer; }
.todo-content { flex: 1; min-width: 0; }
.todo-task-text { font-size: 14px; font-weight: 700; color: #1F2937; word-break: break-word; }
.todo-meta { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 4px; font-size: 11.5px; color: #6B7280; align-items: center; }
.todo-prio-high { background: #FEE2E2; color: #B91C1C; padding: 1px 6px; border-radius: 6px; font-weight: 700; }
.todo-prio-med { background: #FEF3C7; color: #B45309; padding: 1px 6px; border-radius: 6px; font-weight: 700; }
.todo-prio-low { background: #E0F2FE; color: #0369A1; padding: 1px 6px; border-radius: 6px; font-weight: 700; }
"""

TODO_HTML = """
<div id="todoModal" class="modal-overlay" onclick="if(event.target===this) closeModal('todoModal')">
    <div class="modal-card todo-modal-card">
        <div class="todo-header">
            <div class="todo-title">✅ To-Do 待辦事項清單</div>
            <div style="display:flex; gap:6px; align-items:center;">
                <button class="proj-mini-btn" id="todoRenameSheetBtn" onclick="renameCurrentTodoSheet()" style="display:none;" title="重新命名清單">✏️ 改名</button>
                <button class="proj-mini-btn" id="todoDelSheetBtn" onclick="deleteCurrentTodoSheet()" style="display:none; color:#DC2626;" title="刪除此清單">🗑️ 刪表</button>
                <button class="proj-mini-btn" onclick="loadTodoList()" title="重新整理">🔄</button>
                <button class="proj-mini-btn" onclick="closeModal('todoModal')" style="background:#FEE2E2; color:#991B1B; border:none;">✕</button>
            </div>
        </div>

        <div class="todo-tabs-bar" id="todoTabsBar">
            <button class="todo-tab-btn active" onclick="switchTodoSheet('ToDo')">📝 ToDo</button>
            <button class="todo-tab-add" onclick="createNewTodoSheet()">+ 新建清單</button>
        </div>

        <div class="todo-add-bar">
            <input type="hidden" id="todoEditRow" value="">
            <div class="todo-input-row">
                <input type="text" id="todoTaskInput" class="todo-input" placeholder="輸入待辦事項內容..." onkeydown="if(event.key==='Enter') saveTodoItem()">
                <button id="todoSaveBtn" onclick="saveTodoItem()" style="padding:8px 14px; border-radius:8px; border:none; background:#F59E0B; color:white; font-weight:700; cursor:pointer; white-space:nowrap;">+ 新增</button>
                <button id="todoCancelEditBtn" onclick="cancelEditTodo()" style="display:none; padding:8px 10px; border-radius:8px; border:1px solid #D1D5DB; background:#F9FAFB; font-size:12px; cursor:pointer;">取消</button>
            </div>
            <div class="todo-input-row" style="flex-wrap:wrap;">
                <input type="date" id="todoDueInput" class="todo-input" style="max-width:140px; font-size:12px; padding:5px 8px;">
                <select id="todoPrioInput" class="todo-input" style="max-width:100px; font-size:12px; padding:5px 8px;">
                    <option value="高">🔴 高優先</option>
                    <option value="中" selected>🟡 中優先</option>
                    <option value="低">🔵 低優先</option>
                </select>
                <input type="text" id="todoRemarkInput" class="todo-input" placeholder="備註 (選填)" style="font-size:12px; padding:5px 8px;">
            </div>
        </div>

        <div id="todoBody" class="todo-body">
            <div style="text-align:center; color:#9CA3AF; padding:30px;">載入待辦事項中...</div>
        </div>
    </div>
</div>
"""
# === [TODO_MODULE 2/4] END ===


# === [TODO_MODULE 3/4] START ===
# 功能：To-Do 待辦事項前端 JS (前半：清單分頁切換、建表、改名、刪表與讀取)
TODO_JS = """
let currentTodoSheet = 'ToDo';
let todoSheetsList = ['ToDo'];
let todoItemsCache = [];

function openTodoModal() {
    document.getElementById('todoModal').style.display = 'flex';
    cancelEditTodo();
    loadTodoSheets().then(() => loadTodoList());
}

async function loadTodoSheets() {
    try {
        const res = await fetch('/genie/api/todo/sheets', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin })
        });
        const data = await res.json();
        if (data.status === 'success' && Array.isArray(data.sheets) && data.sheets.length > 0) {
            todoSheetsList = data.sheets;
            if (!todoSheetsList.includes(currentTodoSheet)) {
                currentTodoSheet = todoSheetsList[0];
            }
        }
    } catch (e) { console.error('Load todo sheets error:', e); }
    renderTodoTabs();
}

function renderTodoTabs() {
    const bar = document.getElementById('todoTabsBar');
    let html = '';
    todoSheetsList.forEach(name => {
        const activeClass = (name === currentTodoSheet) ? 'active' : '';
        const safeName = name.replace(/'/g, "\\\\'");
        html += `<button class="todo-tab-btn ${activeClass}" onclick="switchTodoSheet('${safeName}')">📝 ${escapeHtml(name)}</button>`;
    });
    html += `<button class="todo-tab-add" onclick="createNewTodoSheet()">+ 新建清單</button>`;
    bar.innerHTML = html;

    const isDefault = (currentTodoSheet === 'ToDo');
    document.getElementById('todoRenameSheetBtn').style.display = isDefault ? 'none' : 'inline-block';
    document.getElementById('todoDelSheetBtn').style.display = isDefault ? 'none' : 'inline-block';
}

function switchTodoSheet(sheetName) {
    currentTodoSheet = sheetName;
    cancelEditTodo();
    renderTodoTabs();
    loadTodoList();
}

async function createNewTodoSheet() {
    const title = prompt('請輸入新待辦清單名稱（例如：購物清單、旅行準備）：');
    if (!title || !title.trim()) return;
    try {
        const res = await fetch('/genie/api/todo/create_sheet', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin, title: title.trim() })
        });
        const data = await res.json();
        if (data.status === 'success') {
            currentTodoSheet = data.title || title.trim();
            await loadTodoSheets();
            await loadTodoList();
        } else {
            alert('建立失敗：' + (data.message || '未知錯誤'));
        }
    } catch (e) { alert('連線錯誤'); }
}

async function renameCurrentTodoSheet() {
    if (currentTodoSheet === 'ToDo') return;
    const newTitle = prompt('請輸入新的清單名稱：', currentTodoSheet);
    if (!newTitle || !newTitle.trim() || newTitle.trim() === currentTodoSheet) return;
    try {
        const res = await fetch('/genie/api/todo/rename_sheet', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin, old_title: currentTodoSheet, new_title: newTitle.trim() })
        });
        const data = await res.json();
        if (data.status === 'success') {
            currentTodoSheet = newTitle.trim();
            await loadTodoSheets();
            await loadTodoList();
        } else {
            alert('改名失敗：' + (data.message || '未知錯誤'));
        }
    } catch (e) { alert('連線錯誤'); }
}

async function deleteCurrentTodoSheet() {
    if (currentTodoSheet === 'ToDo') return;
    if (!confirm(`確定要刪除整份清單「${currentTodoSheet}」嗎？`)) return;
    try {
        const res = await fetch('/genie/api/todo/delete_sheet', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin, title: currentTodoSheet })
        });
        const data = await res.json();
        if (data.status === 'success') {
            currentTodoSheet = 'ToDo';
            await loadTodoSheets();
            await loadTodoList();
        } else {
            alert('刪除失敗：' + (data.message || '未知錯誤'));
        }
    } catch (e) { alert('連線錯誤'); }
}
# === [TODO_MODULE 3/4] END ===


# === [TODO_MODULE 4/4] START ===
# 功能：To-Do 待辦事項前端 JS (後半：讀取渲染、新增、勾選、編輯與刪除)
async function loadTodoList() {
    const body = document.getElementById('todoBody');
    body.innerHTML = '<div style="text-align:center; color:#9CA3AF; padding:30px;">⏳ 讀取清單中...</div>';
    try {
        const res = await fetch('/genie/api/todo/list', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin, sheet_name: currentTodoSheet })
        });
        const data = await res.json();
        if (data.status === 'success') {
            todoItemsCache = data.items || [];
            renderTodoItems();
        } else {
            body.innerHTML = `<div style="text-align:center; color:#EF4444; padding:20px;">讀取失敗：${escapeHtml(data.message || '')}</div>`;
        }
    } catch (e) {
        body.innerHTML = '<div style="text-align:center; color:#EF4444; padding:20px;">網路連線異常</div>';
    }
}

function renderTodoItems() {
    const body = document.getElementById('todoBody');
    if (!todoItemsCache || todoItemsCache.length === 0) {
        body.innerHTML = `<div style="text-align:center; color:#9CA3AF; padding:36px;">✨ 此清單目前沒有待辦事項</div>`;
        return;
    }
    const sorted = [...todoItemsCache].sort((a, b) => (a.done === b.done) ? 0 : (a.done ? 1 : -1));
    let html = '';
    sorted.forEach(item => {
        const prioClass = item.priority === '高' ? 'todo-prio-high' : (item.priority === '低' ? 'todo-prio-low' : 'todo-prio-med');
        html += `<div class="todo-item ${item.done ? 'done' : ''}">
            <input type="checkbox" class="todo-checkbox" ${item.done ? 'checked' : ''} onchange="toggleTodoItem(${item.row}, this.checked)">
            <div class="todo-content">
                <div class="todo-task-text">${escapeHtml(item.task)}</div>
                <div class="todo-meta">
                    <span class="${prioClass}">${escapeHtml(item.priority || '中')}</span>
                    ${item.due_date ? `<span>📅 ${escapeHtml(item.due_date)}</span>` : ''}
                    ${item.remark ? `<span>📝 ${escapeHtml(item.remark)}</span>` : ''}
                </div>
            </div>
            <div style="display:flex; gap:4px;">
                <button class="proj-mini-btn" onclick="editTodoItem(${item.row})" title="編輯">✏️</button>
                <button class="proj-mini-btn" onclick="deleteTodoItem(${item.row})" style="color:#DC2626;" title="刪除">🗑️</button>
            </div>
        </div>`;
    });
    body.innerHTML = html;
}

async function saveTodoItem() {
    const task = document.getElementById('todoTaskInput').value.trim();
    if (!task) { alert('請輸入待辦事項內容'); return; }
    const row = document.getElementById('todoEditRow').value;
    const payload = {
        pin: currentPin,
        sheet_name: currentTodoSheet,
        task: task,
        due_date: document.getElementById('todoDueInput').value,
        priority: document.getElementById('todoPrioInput').value,
        remark: document.getElementById('todoRemarkInput').value.trim()
    };
    const btn = document.getElementById('todoSaveBtn');
    btn.disabled = true;
    try {
        let url = '/genie/api/todo/add';
        if (row) {
            url = '/genie/api/todo/update';
            payload.row = parseInt(row, 10);
        }
        const res = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (data.status === 'success') {
            cancelEditTodo();
            await loadTodoList();
        } else {
            alert('操作失敗：' + (data.message || '未知錯誤'));
        }
    } catch (e) { alert('連線錯誤'); }
    finally { btn.disabled = false; }
}

function editTodoItem(row) {
    const item = todoItemsCache.find(x => x.row === row);
    if (!item) return;
    document.getElementById('todoEditRow').value = item.row;
    document.getElementById('todoTaskInput').value = item.task || '';
    document.getElementById('todoDueInput').value = item.due_date || '';
    document.getElementById('todoPrioInput').value = item.priority || '中';
    document.getElementById('todoRemarkInput').value = item.remark || '';
    document.getElementById('todoSaveBtn').innerText = '💾 更新';
    document.getElementById('todoCancelEditBtn').style.display = 'inline-block';
    document.getElementById('todoTaskInput').focus();
}

function cancelEditTodo() {
    document.getElementById('todoEditRow').value = '';
    document.getElementById('todoTaskInput').value = '';
    document.getElementById('todoDueInput').value = '';
    document.getElementById('todoPrioInput').value = '中';
    document.getElementById('todoRemarkInput').value = '';
    document.getElementById('todoSaveBtn').innerText = '+ 新增';
    document.getElementById('todoCancelEditBtn').style.display = 'none';
}

async function toggleTodoItem(row, done) {
    try {
        const res = await fetch('/genie/api/todo/toggle', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin, sheet_name: currentTodoSheet, row: row, done: done })
        });
        const data = await res.json();
        if (data.status === 'success') {
            const target = todoItemsCache.find(x => x.row === row);
            if (target) target.done = done;
            renderTodoItems();
        }
    } catch (e) { console.error(e); }
}

async function deleteTodoItem(row) {
    if (!confirm('確定要刪除此待辦事項嗎？')) return;
    try {
        const res = await fetch('/genie/api/todo/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin, sheet_name: currentTodoSheet, row: row })
        });
        const data = await res.json();
        if (data.status === 'success') {
            await loadTodoList();
        }
    } catch (e) { alert('連線錯誤'); }
}
"""
# === [TODO_MODULE 4/4] END ===

