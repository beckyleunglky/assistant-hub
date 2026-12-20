# === START: todo_module.py (第 1 段 - 共用 To-Do 後端讀取、分頁建立、新增與狀態切換引擎) ===
from shared_core import get_hk_date_str, get_hk_iso_str

def parse_todo_sheet(values, sheet_name):
    todos = []
    todo_lists = ["一般"]
    deleted_lists = set()
    if not values or len(values) < 2:
        return todos, todo_lists

    headers = [str(h).strip() for h in values[0]]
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
        ).strip()[:16]

        is_done = status_raw in ("done", "true", "1", "已完成")
        todos.append({
            "row_id": f"{sheet_name}:{idx}",
            "text": text_val,
            "due": due_val,
            "tag": list_name,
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
        values = gas_client.read_sheet(sheet_name, use_cache=False)
        if not values or len(values) < row_index:
            return {"ok": False, "error": f"找不到第 {row_index} 列"}

        headers = [str(h).strip() for h in values[0]]
        cur = [str(c) if c is not None else "" for c in values[row_index - 1]]
        while len(cur) < max(len(headers), 3):
            cur.append("")

        done_flag = bool(body.get("done"))
        new_status = "done" if done_flag else "todo"
        updated_col = False
        for col_i, h in enumerate(headers):
            hl = h.lower()
            if "狀態" in h or "status" in hl:
                cur[col_i] = new_status
                updated_col = True
            elif hl == "done" or h == "完成":
                cur[col_i] = "TRUE" if done_flag else ""
                updated_col = True

        if not updated_col:
            cur[2] = new_status

        res = gas_client.post_json({
            "sheet": sheet_name,
            "action": "update",
            "row_index": row_index,
            "row": cur
        })
        if isinstance(res, dict) and res.get("ok") is False:
            return {"ok": False, "error": res.get("error", "GAS 更新失敗")}
        return {"ok": True, "res": res}

    due_val = str(body.get("due") or get_hk_date_str()).strip()
    if len(due_val) == 10:
        due_val = f"{due_val} 09:00"
    text_val = str(body.get("text") or "").strip()
    tag_val = str(body.get("tag") or "一般").strip() or "一般"
    created_at = get_hk_iso_str()[:16]

    values = gas_client.read_sheet(default_sheet, use_cache=True)
    if values and values[0]:
        headers = [str(h).strip() for h in values[0]]
        row = []
        for h in headers:
            hl = h.lower()
            if "執行時間" in h or hl in ("due", "date") or h == "到期日":
                row.append(due_val if text_val != "__LIST__" else "")
            elif "事項" in h or hl in ("text", "task", "item"):
                row.append(text_val)
            elif "狀態" in h or "status" in hl:
                row.append("todo")
            elif "建立時間" in h or hl in ("created_at", "created"):
                row.append(created_at)
            elif h in ("LIST", "List", "部門", "負責人") or hl in ("list", "dept", "owner"):
                row.append(tag_val)
            elif hl == "done" or h == "完成":
                row.append("")
            else:
                row.append("")
    else:
        row = [due_val if text_val != "__LIST__" else "", text_val, "todo", created_at, tag_val]

    res = gas_client.post_json({
        "sheet": default_sheet,
        "action": "append",
        "rows": [row]
    })
    return {"ok": True, "res": res}
# === END: todo_module.py (第 1 段 - 共用 To-Do 後端讀取、分頁建立、新增與狀態切換引擎) ===


# === START: todo_module.py (第 2 段 - 共用 To-Do 前端 HTML 卡片與 JS 渲染邏輯) ===
TODO_HTML_CARD = r'''<div class="card">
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

TODO_JS_LOGIC = r'''
let CURRENT_TODO_LIST = "一般";

function selectTodoList(listName) {
  CURRENT_TODO_LIST = listName;
  renderTodos();
}

async function createTodoList() {
  const name = prompt("請輸入新 To-Do 分頁名稱（例如：Travel、工作、採購）：");
  if (!name || !name.trim()) return;
  const cleanName = name.trim();
  setSync("建立分頁...");
  await fetch(BASE_PATH + "/api/todo", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "add", text: "__LIST__", due: "", tag: cleanName })
  });
  CURRENT_TODO_LIST = cleanName;
  await loadDash(true);
}

async function addTodo() {
  const text = document.getElementById("todoText").value.trim();
  if (!text) return alert("請輸入待辦內容");
  const targetList = CURRENT_TODO_LIST || "一般";
  setSync("新增中...");
  await fetch(BASE_PATH + "/api/todo", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "add", text, due: document.getElementById("todoDue").value, tag: targetList })
  });
  document.getElementById("todoText").value = "";
  await loadDash(true);
}

async function toggleTodo(rowId, done) {
  setSync("更新中...");
  try {
    const res = await fetch(BASE_PATH + "/api/todo", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ sub_action: "toggle", row_id: rowId, done: !done })
    });
    const out = await res.json();
    if (!out.ok) {
      setSync("更新失敗", false);
      return alert("勾選失敗：" + (out.error || "未知錯誤"));
    }
    await loadDash(true);
  } catch (e) {
    setSync("連線失敗", false);
    alert("連線失敗，請重試");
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
    return '<div class="list-item"><div style="flex:1;' + (isDone ? "text-decoration:line-through;opacity:0.55;" : "") + '"><div style="font-weight:600;font-size:14px;">' + (t.text || "") + '</div><div class="muted">' + (t.due ? "📅 " + t.due : "") + '</div></div><button class="btn btn-sub btn-sm" onclick="toggleTodo(\'' + (t.row_id || "") + '\', ' + isDone + ')">' + (isDone ? "↩️" : "✅") + '</button></div>';
  }).join("");
}
'''
# === END: todo_module.py (第 2 段 - 共用 To-Do 前端 HTML 卡片與 JS 渲染邏輯) ===



