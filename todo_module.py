# === START: todo_module.py (第 1 段 - 共用 To-Do 極速整列更新、編輯、刪除與讀取引擎) ===
from shared_core import get_hk_iso_str

def parse_todo_sheet(values, sheet_name):
    todos = []
    todo_lists = ["一般"]
    deleted_lists = set()
    if not values or len(values) < 2:
        return todos, todo_lists

    headers = [str(h).strip() for h in values[0]]
    status_col = 3
    for i, h in enumerate(headers, start=1):
        if "狀態" in h or "status" in h.lower():
            status_col = i
            break

    for idx, row in enumerate(values[1:], start=2):
        row_dict = {}
        for col_i, h in enumerate(headers):
            row_dict[h] = row[col_i] if col_i < len(row) else ""

        status_raw = str(
            row_dict.get("狀態(todo/done)")
            or row_dict.get("狀態(TODO/DONE)")
            or row_dict.get("狀態")
            or row_dict.get("status")
            or row_dict.get("done")
            or (row[2] if len(row) > 2 else "")
        ).strip().lower()

        list_name = str(
            row_dict.get("LIST")
            or row_dict.get("List")
            or row_dict.get("list")
            or row_dict.get("dept")
            or row_dict.get("部門")
            or "一般"
        ).strip() or "一般"

        text_val = str(
            row_dict.get("事項內容")
            or row_dict.get("事項")
            or row_dict.get("text")
            or row_dict.get("task")
            or row_dict.get("item")
            or (row[1] if len(row) > 1 else "")
        ).strip()

        if text_val == "__LIST__":
            if status_raw == "deleted":
                deleted_lists.add(list_name)
                if list_name in todo_lists and list_name != "一般":
                    todo_lists.remove(list_name)
            else:
                deleted_lists.discard(list_name)
                if list_name not in todo_lists:
                    todo_lists.append(list_name)
            continue

        if status_raw == "deleted" or not text_val:
            continue

        if list_name not in deleted_lists and list_name not in todo_lists:
            todo_lists.append(list_name)

        due_val = str(
            row_dict.get("執行時間(YYYY-MM-DD HH:mm)")
            or row_dict.get("執行時間(YYYY-MM-DD HH:MM)")
            or row_dict.get("到期日")
            or row_dict.get("due")
            or row_dict.get("date")
            or ""
        ).strip()

        created_val = str(
            row_dict.get("建立時間")
            or row_dict.get("建立時間]")
            or row_dict.get("created_at")
            or (row[3] if len(row) > 3 else "")
        ).strip()

        is_done = status_raw in ("done", "true", "1", "已完成")
        todos.append({
            "row_id": f"{sheet_name}:{idx}",
            "status_col": status_col,
            "text": text_val,
            "due": due_val,
            "tag": list_name,
            "created": created_val,
            "done": is_done
        })

    todos = [t for t in todos if t["tag"] not in deleted_lists]
    todos.reverse()
    return todos, todo_lists

def handle_todo_action(gas_client, default_sheet, body):
    sub = str(body.get("sub_action") or "add").strip()

    if sub == "toggle":
        row_id = str(body.get("row_id") or "")
        if ":" not in row_id:
            return {"ok": False, "error": "Invalid row_id"}
        sheet_name, idx_str = row_id.split(":", 1)
        row_index = int(idx_str)
        done_flag = bool(body.get("done"))
        new_status = "done" if done_flag else "todo"

        due_val = str(body.get("due") or "").strip()
        text_val = str(body.get("text") or "").strip()
        tag_val = str(body.get("tag") or "一般").strip() or "一般"
        created_val = str(body.get("created") or get_hk_iso_str()[:16]).strip()

        row = [due_val, text_val, new_status, created_val, tag_val]
        res = gas_client.post_json({
            "sheet": sheet_name,
            "action": "update",
            "row_index": row_index,
            "row": row
        })
        if isinstance(res, dict) and res.get("ok") is False:
            return {"ok": False, "error": res.get("error", "GAS 更新失敗")}
        return {"ok": True, "res": res}

    if sub == "edit":
        row_id = str(body.get("row_id") or "")
        if ":" not in row_id:
            return {"ok": False, "error": "Invalid row_id"}
        sheet_name, idx_str = row_id.split(":", 1)
        row_index = int(idx_str)
        due_val = str(body.get("due") or "").strip()
        text_val = str(body.get("text") or "").strip()
        tag_val = str(body.get("tag") or "一般").strip() or "一般"
        done_flag = bool(body.get("done"))
        created_val = str(body.get("created") or get_hk_iso_str()[:16]).strip()

        row = [due_val, text_val, "done" if done_flag else "todo", created_val, tag_val]
        res = gas_client.post_json({
            "sheet": sheet_name,
            "action": "update",
            "row_index": row_index,
            "row": row
        })
        return {"ok": True, "res": res}

    if sub == "delete":
        row_id = str(body.get("row_id") or "")
        if ":" not in row_id:
            return {"ok": False, "error": "Invalid row_id"}
        sheet_name, idx_str = row_id.split(":", 1)
        res = gas_client.post_json({
            "sheet": sheet_name,
            "action": "delete",
            "row_index": int(idx_str)
        })
        return {"ok": True, "res": res}

    due_val = str(body.get("due") or "").strip()
    text_val = str(body.get("text") or "").strip()
    tag_val = str(body.get("tag") or "一般").strip() or "一般"
    created_at = str(body.get("client_time") or get_hk_iso_str()[:16]).strip()

    row = [due_val if text_val != "__LIST__" else "", text_val, "todo", created_at, tag_val]
    res = gas_client.post_json({
        "sheet": default_sheet,
        "action": "append",
        "rows": [row]
    })
    return {"ok": True, "res": res}
# === END: todo_module.py (第 1 段 - 共用 To-Do 極速整列更新、編輯、刪除與讀取引擎) ===



# === START: todo_module.py (第 2 段 - 共用 To-Do 編輯彈窗與卡片 HTML) ===
TODO_HTML_CARD = r'''<div id="editTodoMask" class="modal-mask hidden">
  <div class="modal-box" style="max-width:420px;">
    <div style="font-size:16px;font-weight:800;margin-bottom:10px;">✏️ 修改待辦事項</div>
    <input type="hidden" id="editTodoRowId">
    <div style="margin-bottom:8px;">
      <div class="muted" style="font-size:11px;margin-bottom:3px;font-weight:600;">事項內容</div>
      <input type="text" id="editTodoText" placeholder="待辦內容">
    </div>
    <div class="row">
      <div style="flex:1;min-width:0;">
        <div class="muted" style="font-size:11px;margin-bottom:3px;font-weight:600;">執行日期時間</div>
        <input type="text" id="editTodoDue" placeholder="YYYY-MM-DD HH:MM">
      </div>
      <div style="flex:1;min-width:0;">
        <div class="muted" style="font-size:11px;margin-bottom:3px;font-weight:600;">所屬分頁</div>
        <select id="editTodoTag"></select>
      </div>
    </div>
    <div class="row" style="margin-top:12px;margin-bottom:0;justify-content:space-between;align-items:center;">
      <button class="btn btn-danger btn-sm" onclick="deleteTodoItem()">🗑️ 刪除</button>
      <div style="display:flex;gap:8px;">
        <button class="btn btn-sub btn-sm" onclick="closeEditTodoModal()">取消</button>
        <button class="btn btn-sm" style="background:var(--success);" onclick="saveEditedTodo()">儲存修改</button>
      </div>
    </div>
  </div>
</div>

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
    <span style="font-size:13px;font-weight:700;" id="todoCurrentTitle">📌 一般</span>
    <span class="muted" id="todoCount">0 項</span>
  </div>
  <div id="todoList" style="margin-top:6px;"><div class="muted">載入中...</div></div>
</div>'''
# === END: todo_module.py (第 2 段 - 共用 To-Do 編輯彈窗與卡片 HTML) ===

# === START: todo_module.py (第 3 段 - 共用 To-Do 樂觀更新、編輯與刪除前端 JS 邏輯) ===
TODO_JS_LOGIC = r'''
let CURRENT_TODO_LIST = "一般";

function formatLocalDue(raw) {
  if (!raw) return "";
  const s = String(raw).trim();
  if (s.includes("T") && (s.endsWith("Z") || /[+-]\d{2}:?\d{2}$/.test(s))) {
    const d = new Date(s);
    if (!isNaN(d.getTime())) {
      const y = d.getFullYear();
      const m = String(d.getMonth() + 1).padStart(2, "0");
      const day = String(d.getDate()).padStart(2, "0");
      const hh = String(d.getHours()).padStart(2, "0");
      const mm = String(d.getMinutes()).padStart(2, "0");
      return y + "-" + m + "-" + day + " " + hh + ":" + mm;
    }
  }
  return s.replace("T", " ").slice(0, 16);
}

function nowLocalStr() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  return y + "-" + m + "-" + day + " " + hh + ":" + mm;
}

function selectTodoList(listName) {
  CURRENT_TODO_LIST = listName;
  renderTodos();
}

async function createTodoList() {
  const name = prompt("請輸入新 To-Do 分頁名稱（例如：Travel、工作、採購）：");
  if (!name || !name.trim()) return;
  const cleanName = name.trim();
  DASH_DATA.todo_lists = [...new Set([...(DASH_DATA.todo_lists || []), cleanName])];
  CURRENT_TODO_LIST = cleanName;
  renderTodos();
  setSync("同步分頁...");
  fetch(BASE_PATH + "/api/todo", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "add", text: "__LIST__", due: "", tag: cleanName, client_time: nowLocalStr() })
  }).then(() => setSync("已同步")).catch(() => setSync("同步失敗", false));
}

async function addTodo() {
  const inputEl = document.getElementById("todoText");
  const text = inputEl.value.trim();
  if (!text) return alert("請輸入待辦內容");
  const targetList = CURRENT_TODO_LIST || "一般";
  const rawDate = document.getElementById("todoDue").value;
  const dueVal = rawDate ? (rawDate + " 09:00") : "";

  inputEl.value = "";
  const tempId = "temp:" + Date.now();
  DASH_DATA.todos = [{ row_id: tempId, status_col: 3, text, due: dueVal, tag: targetList, created: nowLocalStr(), done: false }, ...(DASH_DATA.todos || [])];
  renderTodos();
  setSync("同步中...");

  try {
    const res = await fetch(BASE_PATH + "/api/todo", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ sub_action: "add", text, due: dueVal, tag: targetList, client_time: nowLocalStr() })
    });
    const out = await res.json();
    if (!out.ok) {
      setSync("新增失敗", false);
      alert("新增失敗：" + (out.error || "未知錯誤"));
    }
    await loadDash(true);
  } catch (e) {
    setSync("連線失敗", false);
  }
}

async function toggleTodo(rowId, done, statusCol) {
  const target = (DASH_DATA.todos || []).find(x => x.row_id === rowId);
  if (target) {
    target.done = !done;
    renderTodos();
  }
  setSync("同步中...");
  try {
    const res = await fetch(BASE_PATH + "/api/todo", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({
        sub_action: "toggle",
        row_id: rowId,
        done: !done,
        status_col: statusCol || 3,
        text: target ? (target.text || "") : "",
        due: target ? formatLocalDue(target.due) : "",
        tag: target ? (target.tag || "一般") : "一般",
        created: target ? (target.created || nowLocalStr()) : nowLocalStr()
      })
    });
    const out = await res.json();
    if (!out.ok) {
      if (target) { target.done = done; renderTodos(); }
      setSync("更新失敗", false);
      return alert("勾選失敗：" + (out.error || "未知錯誤"));
    }
    setSync("已同步");
  } catch (e) {
    if (target) { target.done = done; renderTodos(); }
    setSync("連線失敗", false);
    alert("連線失敗，請重試");
  }
}


function openEditTodoModal(rowId) {
  const t = (DASH_DATA.todos || []).find(x => x.row_id === rowId);
  if (!t) return;
  document.getElementById("editTodoRowId").value = t.row_id;
  document.getElementById("editTodoText").value = t.text || "";
  document.getElementById("editTodoDue").value = formatLocalDue(t.due);

  const allTodos = DASH_DATA.todos || [];
  const serverLists = DASH_DATA.todo_lists || [];
  const lists = [...new Set(["一般", ...serverLists, ...allTodos.map(x => x.tag || "一般")])];
  const sel = document.getElementById("editTodoTag");
  sel.innerHTML = lists.map(l => '<option value="' + l.replace(/"/g, "&quot;") + '">' + l + '</option>').join("");
  sel.value = t.tag || "一般";

  document.getElementById("editTodoMask").classList.remove("hidden");
}

function closeEditTodoModal() {
  const m = document.getElementById("editTodoMask");
  if (m) m.classList.add("hidden");
}

async function saveEditedTodo() {
  const rowId = document.getElementById("editTodoRowId").value;
  const text = document.getElementById("editTodoText").value.trim();
  if (!text) return alert("待辦內容不能為空");
  const due = document.getElementById("editTodoDue").value.trim();
  const tag = document.getElementById("editTodoTag").value || "一般";

  const target = (DASH_DATA.todos || []).find(x => x.row_id === rowId);
  const isDone = target ? Boolean(target.done) : false;
  const created = target ? (target.created || nowLocalStr()) : nowLocalStr();
  if (target) {
    target.text = text;
    target.due = due;
    target.tag = tag;
  }
  closeEditTodoModal();
  renderTodos();
  setSync("更新中...");

  try {
    const res = await fetch(BASE_PATH + "/api/todo", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ sub_action: "edit", row_id: rowId, text, due, tag, done: isDone, created })
    });
    const out = await res.json();
    if (!out.ok) {
      setSync("更新失敗", false);
      alert("更新失敗：" + (out.error || "未知錯誤"));
    }
    setSync("已同步");
  } catch (e) {
    setSync("連線失敗", false);
  }
}

async function deleteTodoItem() {
  if (!confirm("確定要永久刪除這項待辦？")) return;
  const rowId = document.getElementById("editTodoRowId").value;
  DASH_DATA.todos = (DASH_DATA.todos || []).filter(x => x.row_id !== rowId);
  closeEditTodoModal();
  renderTodos();
  setSync("刪除中...");

  try {
    await fetch(BASE_PATH + "/api/todo", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ sub_action: "delete", row_id: rowId })
    });
    await loadDash(true);
  } catch (e) {
    setSync("連線失敗", false);
  }
}

function renderTodos() {
  const tabEl = document.getElementById("todoListTabs");
  const listEl = document.getElementById("todoList");
  if (!tabEl || !listEl) return;

  const allTodos = DASH_DATA.todos || [];
  const serverLists = DASH_DATA.todo_lists || [];
  const lists = [...new Set(["一般", ...serverLists, ...allTodos.map(t => t.tag || "一般")])];
  if (!lists.includes(CURRENT_TODO_LIST)) CURRENT_TODO_LIST = lists[0] || "一般";

  tabEl.innerHTML = lists.map(l => {
    const act = CURRENT_TODO_LIST === l ? " active" : "";
    return '<button type="button" class="pill' + act + '" onclick="selectTodoList(\'' + l.replace(/'/g, "\\'") + '\')">' + l + '</button>';
  }).join("");

  const titleEl = document.getElementById("todoCurrentTitle");
  if (titleEl) titleEl.textContent = "📌 " + CURRENT_TODO_LIST;

  const filtered = allTodos
    .filter(t => (t.tag || "一般") === CURRENT_TODO_LIST)
    .sort((a, b) => Number(Boolean(a.done)) - Number(Boolean(b.done)));

  document.getElementById("todoCount").textContent = filtered.length + " 項";
  if (!filtered.length) {
    listEl.innerHTML = '<div class="muted">此分頁暫無待辦事項</div>';
    return;
  }
  listEl.innerHTML = filtered.map(t => {
    const isDone = Boolean(t.done);
    const sCol = t.status_col || 3;
    const dueDisp = formatLocalDue(t.due);
    const safeId = (t.row_id || "").replace(/'/g, "\\'");
    return '<div class="list-item">'
      + '<div style="flex:1;' + (isDone ? "text-decoration:line-through;opacity:0.55;" : "") + '">'
      + '<div style="font-weight:600;font-size:14px;">' + (t.text || "") + '</div>'
      + '<div class="muted">' + (dueDisp ? "📅 " + dueDisp : "") + '</div>'
      + '</div>'
      + '<div style="display:flex;gap:5px;align-items:center;">'
      + '<button class="icon-btn" style="padding:4px 7px;" onclick="openEditTodoModal(\'' + safeId + '\')">✏️</button>'
      + '<button class="btn btn-sub btn-sm" onclick="toggleTodo(\'' + safeId + '\', ' + isDone + ', ' + sCol + ')">' + (isDone ? "↩️" : "✅") + '</button>'
      + '</div></div>';
  }).join("");
}
'''
# === END: todo_module.py (第 3 段 - 共用 To-Do 樂觀更新、編輯與刪除前端 JS 邏輯) ===
