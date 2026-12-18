# === [TODO_MODULE PART 1/3 START] ===
# 【功能備註】共用 To-Do 模組（第1段：中英文星期/日期解析、時間標準化與 Genie/Ops 雙系統自動讀寫分流）
import re
import json
import calendar
from datetime import datetime, timedelta
import pytz
from flask import Blueprint, request, jsonify

todo_bp = Blueprint("todo_bp", __name__)

_WK_ZH = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
_WK_MAP = {
    "一": 0, "mon": 0, "monday": 0,
    "二": 1, "tue": 1, "tues": 1, "tuesday": 1,
    "三": 2, "wed": 2, "wednesday": 2,
    "四": 3, "thu": 3, "thur": 3, "thurs": 3, "thursday": 3,
    "五": 4, "fri": 4, "friday": 4,
    "六": 5, "sat": 5, "saturday": 5,
    "日": 6, "天": 6, "sun": 6, "sunday": 6,
}

def _is_ops():
    return request.path.startswith("/ops")

def _verify_req_pin(pin_val):
    if _is_ops():
        from ops_app import check_pin
        return check_pin(pin_val)
    from genie_app import check_pin
    return check_pin(pin_val)

def _next_month_day(hk_now, day_num):
    y, m = hk_now.year, hk_now.month
    if day_num < hk_now.day:
        m += 1
        if m > 12:
            m, y = 1, y + 1
    max_d = calendar.monthrange(y, m)[1]
    return datetime(y, m, min(day_num, max_d), tzinfo=hk_now.tzinfo)

def _rule_parse_todo(raw_txt, hk_now):
    s = str(raw_txt or "").strip()
    target_dt, body = None, s

    m_ymd = re.match(r"^(?:(\d{4})[-/])?(\d{1,2})[-/](\d{1,2})\s*(?:(?:星期|週|周)[一二三四五六日天]|mon|tue|wed|thu|fri|sat|sun)?\s*(.*)$", s, re.I)
    m_md = re.match(r"^(\d{1,2})月(\d{1,2})[日號]?\s*(?:(?:星期|週|周)[一二三四五六日天]|mon|tue|wed|thu|fri|sat|sun)?\s*(.*)$", s, re.I)
    m_day = re.match(r"^(\d{1,2})[日號]\s*(?:(?:星期|週|周)[一二三四五六日天]|mon|tue|wed|thu|fri|sat|sun)?\s*(.*)$", s, re.I)
    m_wk = re.match(r"^(下)?(?:星期|週|周)([一二三四五六日天])\s*(.*)$", s)
    m_ewk = re.match(r"^(next\s+)?(mon|monday|tue|tues|tuesday|wed|wednesday|thu|thur|thurs|thursday|fri|friday|sat|saturday|sun|sunday)\b\s*(.*)$", s, re.I)
    m_rel = re.match(r"^(今日|今天|今晚|聽日|明日|聽晚|後日|大後日)\s*(.*)$", s)

    if m_ymd:
        y = int(m_ymd.group(1)) if m_ymd.group(1) else hk_now.year
        mo, dy, body = int(m_ymd.group(2)), int(m_ymd.group(3)), m_ymd.group(4).strip()
        target_dt = datetime(y, mo, min(dy, calendar.monthrange(y, mo)[1]), tzinfo=hk_now.tzinfo)
    elif m_md:
        mo, dy, body = int(m_md.group(1)), int(m_md.group(2)), m_md.group(3).strip()
        y = hk_now.year + (1 if (mo, dy) < (hk_now.month, hk_now.day) else 0)
        target_dt = datetime(y, mo, min(dy, calendar.monthrange(y, mo)[1]), tzinfo=hk_now.tzinfo)
    elif m_day:
        dy, body = int(m_day.group(1)), m_day.group(2).strip()
        target_dt = _next_month_day(hk_now, dy)
    elif m_wk:
        is_next, w_idx, body = bool(m_wk.group(1)), _WK_MAP[m_wk.group(2)], m_wk.group(3).strip()
        diff = (w_idx - hk_now.weekday()) % 7 + (7 if is_next else 0)
        target_dt = hk_now + timedelta(days=diff)
    elif m_ewk:
        is_next, w_idx, body = bool(m_ewk.group(1)), _WK_MAP[m_ewk.group(2).lower()], m_ewk.group(3).strip()
        diff = (w_idx - hk_now.weekday()) % 7 + (7 if is_next else 0)
        target_dt = hk_now + timedelta(days=diff)
    elif m_rel:
        kw, body = m_rel.group(1), m_rel.group(2).strip()
        add_d = 1 if kw in ("聽日", "明日", "聽晚") else (2 if kw == "後日" else (3 if kw == "大後日" else 0))
        target_dt = hk_now + timedelta(days=add_d)

    if target_dt:
        due_str = target_dt.strftime("%Y-%m-%d 23:59")
        prefix = f"{target_dt.day:02d}號 {_WK_ZH[target_dt.weekday()]}"
        task_str = f"{prefix} {body}".strip() if body else prefix
        return [{"due": due_str, "task": task_str}]
    return None

def _norm_todo_dt(val):
    s = str(val or "").strip()
    if not s:
        return ""
    m_iso = re.match(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})", s)
    if m_iso:
        dt = datetime.strptime(f"{m_iso.group(1)} {m_iso.group(2)}", "%Y-%m-%d %H:%M:%S") + timedelta(hours=8)
        return dt.strftime("%Y-%m-%d %H:%M")
    m = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:\s+(\d{1,2}):(\d{1,2}))?", s)
    if m:
        hh = int(m.group(4)) if m.group(4) else 23
        mm = int(m.group(5)) if m.group(5) else 59
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d} {hh:02d}:{mm:02d}"
    return s

def _read_raw_todo_rows(is_ops):
    if is_ops:
        from ops_app import fetch_sheet
        _, rows = fetch_sheet("TO-DO")
        return rows or []
    from genie_app import get_sheet, get_ws_ci
    ws = get_ws_ci(get_sheet(), "to-do")
    return ws.get_all_values() if ws else []

def _write_todo_rows(is_ops, rows):
    if is_ops:
        from ops_app import write_rows
        if not write_rows("TO-DO", rows):
            raise RuntimeError("寫入 TO-DO 分頁失敗，請確認試算表已有 TO-DO 分頁")
        return
    from genie_app import get_sheet, get_ws_ci, invalidate_sheet_cache
    sh = get_sheet()
    ws = get_ws_ci(sh, "to-do")
    if not ws:
        ws = sh.add_worksheet(title="to-do", rows=1000, cols=5)
        ws.append_row(["執行時間(YYYY-MM-DD HH:MM)", "事項內容", "狀態(todo/done)", "建立時間", "LIST"], value_input_option="USER_ENTERED")
    for r in rows:
        ws.append_row(r, value_input_option="USER_ENTERED")
    invalidate_sheet_cache("to-do")
# === [TODO_MODULE PART 1/3 END] ===


# === [TODO_MODULE PART 2/3 START] ===
# 【功能備註】共用 To-Do 模組（第2段：四層排序、自然語言解析與 /api/todos + /api/cf_todos 雙端點）
def get_all_todos(is_ops=False):
    rows = _read_raw_todo_rows(is_ops)
    if len(rows) <= 1:
        return [], ["一般"]

    latest, list_order = {}, ["一般"]
    for idx, r in enumerate(rows[1:]):
        if len(r) < 2 or not str(r[1]).strip():
            continue
        due = _norm_todo_dt(r[0])
        task = str(r[1]).strip()
        status = str(r[2]).strip().lower() if len(r) > 2 else "todo"
        created = _norm_todo_dt(r[3]) if len(r) > 3 else ""
        tlist = str(r[4]).strip() if len(r) > 4 and str(r[4]).strip() else "一般"
        if tlist not in list_order:
            list_order.append(tlist)
        latest[f"{tlist}::{task}"] = {
            "id": f"{tlist}::{task}",
            "due": due,
            "task": task,
            "status": status,
            "created": created,
            "list": tlist,
            "order": idx
        }

    items = [v for v in latest.values() if v["status"] != "deleted"]

    def _sort_key(x):
        is_done = 1 if x["status"] == "done" else 0
        m_ord = re.search(r"#ord:(\d+)", x["created"])
        manual_ord = int(m_ord.group(1)) if m_ord else 999999
        has_due = 0 if x["due"] else 1
        due_val = x["due"] if x["due"] else "9999-12-31 23:59"
        return (is_done, manual_ord, has_due, due_val, x["order"])

    items.sort(key=_sort_key)
    return items, list_order

def _parse_todo_ai(raw_txt, hk_now, is_ops):
    rule_res = _rule_parse_todo(raw_txt, hk_now)
    if rule_res:
        return rule_res
    wk_str = _WK_ZH[hk_now.weekday()]
    prompt = (
        f"現在香港時間：{hk_now.strftime('%Y-%m-%d %H:%M')} ({wk_str})。\n"
        f"請把用戶輸入拆解為待辦事項 JSON 陣列：[{{'due': 'YYYY-MM-DD HH:MM 或空字串', 'task': '精簡事項內容'}}]。\n"
        f"若無指定時間 due 填 ''；若有相對日期請推算精確日期並在 task 前加上「DD號 星期X」。只回傳純 JSON 陣列：\n{raw_txt}"
    )
    try:
        if is_ops:
            from ops_app import call_gemini_smart
            raw = call_gemini_smart([prompt], use_search=False, json_mode=True)
        else:
            from genie_app import call_gemini_smart
            raw = call_gemini_smart([prompt], use_search=False, json_mode=True)
        clean = re.sub(r"^```(?:json)?|```$", "", str(raw).strip(), flags=re.M).strip()
        arr = json.loads(clean)
        if isinstance(arr, list) and arr:
            return [{"due": str(x.get("due", "")).strip(), "task": str(x.get("task", "")).strip()} for x in arr if x.get("task")]
    except Exception:
        pass
    return [{"due": "", "task": raw_txt.strip()}]

@todo_bp.route("/api/todos", methods=["GET", "POST"])
@todo_bp.route("/api/cf_todos", methods=["GET", "POST"])
def api_todos_handler():
    is_ops = _is_ops()
    data = request.get_json(silent=True) or {}
    pin = request.args.get("pin") or data.get("pin")
    if not _verify_req_pin(pin):
        return jsonify({"error": "Unauthorized"}), 401

    try:
        if request.method == "GET":
            items, lists = get_all_todos(is_ops)
            return jsonify({"ok": True, "todos": items, "lists": lists})

        hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong"))
        now_str = hk_now.strftime("%Y-%m-%d %H:%M")
        act = data.get("action", "add")

        if act == "add":
            raw_txt = str(data.get("text") or data.get("task") or "").strip()
            tlist = str(data.get("list") or "一般").strip() or "一般"
            if not raw_txt:
                return jsonify({"error": "Empty task"}), 400
            parsed = _parse_todo_ai(raw_txt, hk_now, is_ops)
            rows = [[x["due"], x["task"], "todo", now_str, tlist] for x in parsed]
            _write_todo_rows(is_ops, rows)
        elif act in ("toggle", "done", "todo", "delete"):
            task = str(data.get("task") or "").strip()
            due = str(data.get("due") or "").strip()
            tlist = str(data.get("list") or "一般").strip() or "一般"
            new_st = "deleted" if act == "delete" else ("done" if act == "done" else ("todo" if act == "todo" else str(data.get("status", "done"))))
            _write_todo_rows(is_ops, [[due, task, new_st, now_str, tlist]])
        elif act == "reorder":
            ordered = data.get("items") or []
            tlist = str(data.get("list") or "一般").strip() or "一般"
            rows = [[x.get("due", ""), x.get("task", ""), x.get("status", "todo"), f"{now_str} #ord:{i+1}", tlist] for i, x in enumerate(ordered) if x.get("task")]
            if rows:
                _write_todo_rows(is_ops, rows)

        items, lists = get_all_todos(is_ops)
        return jsonify({"ok": True, "todos": items, "lists": lists})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
# === [TODO_MODULE PART 2/3 END] ===


# === [TODO_MODULE PART 3/3 START] ===
# 【功能備註】共用 To-Do 前端 TODO_JS（自動偵測 /genie 或 /ops 前綴、多清單標籤列、拖曳排序與手機版防跑版樣式）
TODO_JS = """
const TODO_API_PREFIX = location.pathname.startsWith("/ops") ? "/ops" : "/genie";
let curTodoList = localStorage.getItem("shared_todo_list") || "一般";
let todoLists = ["一般"];

function _getTodoPin(){
  if(typeof PIN !== "undefined" && PIN) return PIN;
  if(typeof pin !== "undefined" && pin) return pin;
  return localStorage.getItem(location.pathname.startsWith("/ops") ? "ops_pin" : "genie_pin") || "";
}

function renderTodos(){
  const box = document.getElementById("todoView");
  if(!box) return;
  if(!box.dataset.inited){
    box.dataset.inited = "1";
    box.style.cssText = "flex-direction:column;height:100%;overflow:hidden;padding:10px;gap:8px;background:inherit;";
    box.innerHTML = `
      <div id="todoListTabs" style="display:flex;gap:6px;overflow-x:auto;flex-shrink:0;padding-bottom:2px;"></div>
      <div style="display:flex;gap:6px;flex-shrink:0;">
        <input type="text" id="todoInp" placeholder="輸入待辦（例：聽日交報告 / 買影印紙）" style="flex:1;min-width:0;height:38px;padding:0 10px;border-radius:10px;border:1px solid #334155;background:#0f172a;color:#fff;font-size:14px;" onkeydown="if(event.key==='Enter')addTodoItem()">
        <button onclick="addTodoItem()" style="height:38px;padding:0 14px;border-radius:10px;border:none;background:#d97706;color:#fff;font-weight:700;cursor:pointer;">新增</button>
      </div>
      <div id="todoItemsBox" style="flex:1;overflow-y:auto;display:flex;flex-direction:column;gap:7px;padding-bottom:16px;"></div>
    `;
  }

  const tabsEl = document.getElementById("todoListTabs");
  if(tabsEl){
    tabsEl.innerHTML = "";
    const allLists = Array.from(new Set(["一般", ...todoLists, ...(Array.isArray(todos) ? todos.map(x=>x.list||"一般") : [])]));
    allLists.forEach(l => {
      const b = document.createElement("button");
      const active = (curTodoList === l);
      b.style.cssText = `padding:4px 10px;border-radius:12px;font-size:12px;white-space:nowrap;cursor:pointer;border:1px solid ${active?"#d97706":"#334155"};background:${active?"#9a5b13":"#1e293b"};color:${active?"#fef3c7":"#cbd5e1"};font-weight:${active?"700":"400"};`;
      b.textContent = l;
      b.onclick = () => { curTodoList = l; localStorage.setItem("shared_todo_list", l); renderTodos(); };
      tabsEl.appendChild(b);
    });
    const addL = document.createElement("button");
    addL.style.cssText = "padding:4px 9px;border-radius:12px;font-size:12px;white-space:nowrap;cursor:pointer;border:1px dashed #475569;background:transparent;color:#94a3b8;";
    addL.textContent = "+ 清單";
    addL.onclick = () => {
      const n = prompt("輸入新清單名稱：");
      if(n && n.trim()){ curTodoList = n.trim(); if(!todoLists.includes(curTodoList)) todoLists.push(curTodoList); localStorage.setItem("shared_todo_list", curTodoList); renderTodos(); }
    };
    tabsEl.appendChild(addL);
  }

  const listEl = document.getElementById("todoItemsBox");
  if(!listEl) return;
  listEl.innerHTML = "";
  const filtered = (Array.isArray(todos) ? todos : []).filter(x => (x.list || "一般") === curTodoList);
  if(filtered.length === 0){
    listEl.innerHTML = `<div style="text-align:center;color:#64748b;font-size:13px;margin-top:24px;">「${curTodoList}」暫無待辦事項</div>`;
    return;
  }

  filtered.forEach(item => {
    const done = (item.status === "done");
    const row = document.createElement("div");
    row.style.cssText = `display:flex;align-items:center;justify-content:space-between;gap:8px;padding:9px 11px;border-radius:10px;background:#1e293b;border:1px solid #334155;opacity:${done?"0.55":"1"};`;
    const left = document.createElement("div");
    left.style.cssText = `flex:1;min-width:0;cursor:pointer;font-size:14px;color:#f8fafc;word-break:break-word;${done?"text-decoration:line-through;":""}`;
    left.innerHTML = `${done?"☑️":"⬜"} ${esc(item.task)}` + (item.due ? ` <span style="font-size:11px;color:#fbbf24;">(${esc(item.due.slice(5,16))})</span>` : "");
    left.onclick = () => todoAction(done ? "todo" : "done", item);

    const del = document.createElement("button");
    del.style.cssText = "background:transparent;border:none;color:#94a3b8;font-size:14px;cursor:pointer;padding:2px 6px;";
    del.textContent = "✕";
    del.onclick = () => todoAction("delete", item);

    row.appendChild(left);
    row.appendChild(del);
    listEl.appendChild(row);
  });
}

async function addTodoItem(){
  const inp = document.getElementById("todoInp");
  const txt = inp ? inp.value.trim() : "";
  if(!txt) return;
  inp.value = "";
  await todoAction("add", {text: txt, list: curTodoList});
}

async function todoAction(act, item){
  const p = _getTodoPin();
  if(!p) return;
  try{
    const res = await fetch(TODO_API_PREFIX + "/api/todos", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: p, action: act, text: item.text || "", task: item.task || "", due: item.due || "", list: item.list || curTodoList})
    });
    const d = await res.json();
    if(d.ok && Array.isArray(d.todos)){
      todos = d.todos;
      if(Array.isArray(d.lists)) todoLists = d.lists;
      if(typeof saveState === "function") saveState();
      renderTodos();
    }
  }catch(e){}
}
"""
# === [TODO_MODULE PART 3/3 END] ===
