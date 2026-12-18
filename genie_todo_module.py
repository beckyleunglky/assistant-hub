# === [TODO_MODULE 1/4] START ===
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

# === [TODO_MODULE 1/4] END ===




# === [TODO_MODULE 2/4] START ===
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

# === [TODO_MODULE 2/4] END ===



# === [TODO_MODULE 3/6] START ===
# 功能：Genie 獨立 To-Do 模組（第3段：to-do 多清單讀取、E欄LIST分類與四層智慧排序）
def get_genie_todos(sh):
    from genie_app import get_ws_ci, col_val
    ws = get_ws_ci(sh, "to-do")
    if not ws:
        return {"todos": list(), "lists": ["一般"]}
    hk_today = datetime.now(pytz.timezone("Asia/Hong_Kong")).strftime("%Y-%m-%d")
    latest_map = {}
    list_names = ["一般"]
    for idx, r in enumerate(ws.get_all_values(), start=1):
        if not isinstance(r, list) or len(r) < 2:
            continue
        c0, task_txt = col_val(r, 0), col_val(r, 1)
        if c0.startswith("執行時間") or task_txt.startswith("事項內容") or not task_txt:
            continue
        status = col_val(r, 2).lower() or "todo"
        dt_s = _norm_todo_dt(c0)
        created_s = col_val(r, 3)
        lst_name = col_val(r, 4) or "一般"
        if task_txt == "__LIST__":
            if status == "deleted":
                list_names = [x for x in list_names if x != lst_name]
                for k in list(latest_map.keys()):
                    if latest_map[k]["list"] == lst_name:
                        del latest_map[k]
            elif lst_name not in list_names:
                list_names.append(lst_name)
            continue
        if lst_name not in list_names and status != "deleted":
            list_names.append(lst_name)
        latest_map[f"{lst_name}|{dt_s}|{task_txt}"] = {
            "row_index": idx, "due": dt_s, "task": task_txt,
            "status": status, "created": created_s, "list": lst_name
        }

    def _todo_sort_key(x):
        d = x["due"]
        if not d:
            return (1, "", x["row_index"])
        ymd = d[:10]
        if ymd == hk_today:
            return (0, d, x["row_index"])
        if ymd > hk_today:
            return (2, d, x["row_index"])
        return (3, d, x["row_index"])

    valid_items = [v for v in latest_map.values() if v["status"] != "deleted"]
    active = [v for v in valid_items if v["status"] != "done"]
    done_list = [v for v in valid_items if v["status"] == "done"]
    active.sort(key=_todo_sort_key)
    if "一般" not in list_names:
        list_names.insert(0, "一般")
    return {"todos": (active + done_list[-12:])[:60], "lists": list_names}

def append_genie_todos(sh, rows):
    from genie_app import get_ws_ci, invalidate_sheet_cache
    ws = get_ws_ci(sh, "to-do")
    if not ws:
        ws = sh.add_worksheet(title="to-do", rows=1000, cols=5)
        ws.append_row(["執行時間(YYYY-MM-DD HH:MM)", "事項內容", "狀態(todo/done)", "建立時間", "LIST"], value_input_option="USER_ENTERED")
    for r in rows:
        ws.append_row(r, value_input_option="USER_ENTERED")
    invalidate_sheet_cache("to-do")

def parse_todo_items(txt, hk_now):
    rule_hit = _rule_parse_todo(txt, hk_now)
    if rule_hit:
        return rule_hit
    from genie_app import call_gemini_smart
    cal_map = [f"{(hk_now+timedelta(days=i)).strftime('%Y-%m-%d')} = {(hk_now+timedelta(days=i)).day:02d}號 {_WK_ZH[(hk_now+timedelta(days=i)).weekday()]}" for i in range(14)]
    sys_p = '你係待辦解析員。若用戶文字含日期/星期，對照日曆換算並輸出 {"todos":[{"due":"YYYY-MM-DD HH:MM","task":"XX號 星期幾 事項"}]}；若完全無提及日期星期，due 填 ""，task 原樣保留。只輸出純 JSON。'
    try:
        raw_j = call_gemini_smart([f"{sys_p}\n日曆：\n" + "\n".join(cal_map) + f"\n輸入：{txt}"], use_search=False, json_mode=True).strip()
        if raw_j.startswith("```"):
            raw_j = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_j, flags=re.S).strip()
        items = json.loads(raw_j).get("todos") or list()
        if items:
            return items
    except Exception:
        pass
    return [{"due": "", "task": txt}]
# === [TODO_MODULE 3/6] END ===

# === [TODO_MODULE 4/6] START ===
# 功能：Genie 獨立 To-Do 模組（第4段：/api/todos、新增、修改、勾選及多清單管理路由）
@todo_bp.route("/api/todos")
def api_todos():
    from genie_app import check_pin, get_sheet
    if not check_pin(request.args.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        return jsonify(get_genie_todos(get_sheet()))
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@todo_bp.route("/api/todo_add", methods=["POST"])
def api_todo_add():
    from genie_app import check_pin, get_sheet
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    txt = str(data.get("text", "")).strip()
    lst_name = str(data.get("list_name", "")).strip() or "一般"
    if not txt:
        return jsonify({"error": "請輸入待辦事項"}), 400
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong"))
    ts_full = hk_now.strftime("%Y-%m-%d %H:%M")
    try:
        items = parse_todo_items(txt, hk_now)
        rows = [[it.get("due", ""), it.get("task", txt), "todo", ts_full, lst_name] for it in items if it.get("task")]
        sh = get_sheet()
        append_genie_todos(sh, rows)
        return jsonify(get_genie_todos(sh))
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@todo_bp.route("/api/todo_edit", methods=["POST"])
def api_todo_edit():
    from genie_app import check_pin, get_sheet
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    new_txt = str(data.get("new_text", "")).strip()
    if not new_txt:
        return jsonify({"error": "內容不可為空"}), 400
    old_due, old_task = str(data.get("old_due", "")).strip(), str(data.get("old_task", "")).strip()
    lst_name = str(data.get("list_name", "")).strip() or "一般"
    status = "done" if str(data.get("status", "")).strip() == "done" else "todo"
    created = str(data.get("created", "")).strip()
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong"))
    ts_full = hk_now.strftime("%Y-%m-%d %H:%M")
    try:
        sh = get_sheet()
        rows = [[old_due, old_task, "deleted", created, lst_name]] if old_task else list()
        for it in parse_todo_items(new_txt, hk_now):
            if it.get("task"):
                rows.append([it.get("due", ""), it.get("task"), status, created or ts_full, lst_name])
        append_genie_todos(sh, rows)
        return jsonify(get_genie_todos(sh))
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@todo_bp.route("/api/todo_toggle", methods=["POST"])
def api_todo_toggle():
    from genie_app import check_pin, get_sheet
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    new_status = "done" if str(data.get("status", "")).strip() == "done" else "todo"
    due_s, task_s, created_s = str(data.get("due", "")).strip(), str(data.get("task", "")).strip(), str(data.get("created", "")).strip()
    lst_name = str(data.get("list_name", "")).strip() or "一般"
    if task_s:
        append_genie_todos(get_sheet(), [[due_s, task_s, new_status, created_s, lst_name]])
    return jsonify({"ok": True})

@todo_bp.route("/api/todo_list_manage", methods=["POST"])
def api_todo_list_manage():
    from genie_app import check_pin, get_sheet
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    action = str(data.get("action", "")).strip()
    name = str(data.get("name", "")).strip()
    new_name = str(data.get("new_name", "")).strip()
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong"))
    ts_full = hk_now.strftime("%Y-%m-%d %H:%M")
    sh = get_sheet()
    if action == "create":
        if not name:
            return jsonify({"error": "請輸入清單名稱"}), 400
        append_genie_todos(sh, [["", "__LIST__", "active", ts_full, name]])
        return jsonify(get_genie_todos(sh))
    if action == "rename":
        if not name or not new_name or name == "一般":
            return jsonify({"error": "無效的清單名稱"}), 400
        cur = get_genie_todos(sh).get("todos") or list()
        rows = [["", "__LIST__", "deleted", ts_full, name], ["", "__LIST__", "active", ts_full, new_name]]
        for it in cur:
            if it.get("list") == name:
                rows.append([it["due"], it["task"], "deleted", it["created"], name])
                rows.append([it["due"], it["task"], it["status"], it["created"] or ts_full, new_name])
        append_genie_todos(sh, rows)
        return jsonify(get_genie_todos(sh))
    if action == "delete":
        if not name or name == "一般":
            return jsonify({"error": "預設清單「一般」不可刪除"}), 400
        cur = get_genie_todos(sh).get("todos") or list()
        rows = [["", "__LIST__", "deleted", ts_full, name]]
        for it in cur:
            if it.get("list") == name:
                rows.append([it["due"], it["task"], "deleted", it["created"], name])
        append_genie_todos(sh, rows)
        return jsonify(get_genie_todos(sh))
    return jsonify({"error": "未知操作"}), 400
# === [TODO_MODULE 4/6] END ===



# === [TODO_MODULE 5/6] START ===
# 功能：Genie 獨立 To-Do 模組（第5段：前端樣式注入修復、多清單標籤列、新增、改名與刪除清單UI）
TODO_JS_1 = r"""
let _gnAllTodos = [];
let _gnTodoLists = ["一般"];
let _gnCurTodoList = localStorage.getItem("butler_cur_todo_list") || "一般";

function ensureGenieTodoStyle(){
  if(document.getElementById("gnTodoFixStyle")) return;
  let st = document.createElement("style");
  st.id = "gnTodoFixStyle";
  st.textContent = `
    #todoView .td-add-box{display:flex !important;align-items:center;gap:8px;padding:10px 12px;width:100%;box-sizing:border-box}
    #todoView #tdInp{flex:1 1 auto !important;min-width:0 !important;width:auto !important}
    #todoView #tdAddBtn{flex:0 0 auto !important;white-space:nowrap !important;padding:0 14px !important}
    #todoList{display:flex;flex-direction:column;gap:8px;padding:10px 12px;overflow-y:auto}
    #todoList .td-item{display:flex !important;flex-direction:row !important;align-items:center !important;gap:8px;padding:10px 12px;border-radius:10px;border:1px solid #334155;background:#1e293b;cursor:pointer}
    #todoList .td-item.today{border-color:#d97706;background:#2a1808}
    #todoList .td-item.done{opacity:.5;text-decoration:line-through}
    #todoList .td-drag{flex:0 0 auto;line-height:1}
    #todoList .td-chk{flex:0 0 auto;font-size:17px;line-height:1}
    #todoList .td-prefix{flex:0 0 92px;width:92px;font-size:13.5px;font-weight:600;color:#fbbf24;white-space:nowrap}
    #todoList .td-title{flex:1 1 auto;min-width:0;font-size:14.5px;font-weight:600;word-break:break-word}
    #todoList .td-edit{flex:0 0 auto;margin-left:auto;background:transparent;border:1px solid #475569;color:#cbd5e1;border-radius:8px;padding:4px 8px;font-size:12px;cursor:pointer}
    html.is-pc #todoList .td-item{background:#f8fafc;border-color:#cbd5e1;color:#0f172a}
    html.is-pc #todoList .td-item.today{background:#fffbeb;border-color:#d97706}
    html.is-pc #todoList .td-prefix{color:#b45309}
    html.is-pc #todoList .td-edit{border-color:#cbd5e1;color:#334155}
  `;
  document.head.appendChild(st);
}
ensureGenieTodoStyle();

function updateTodoHeaderWeek(){
  let now = new Date();
  let wks = ["星期日","星期一","星期二","星期三","星期四","星期五","星期六"];
  let ymd = now.getFullYear() + "-" + String(now.getMonth() + 1).padStart(2, "0") + "-" + String(now.getDate()).padStart(2, "0");
  let hdr = Array.from(document.querySelectorAll("div,span,h1,h2,h3,p")).find(el => el.children.length === 0 && /To-Do\s+\d{4}-\d{2}-\d{2}/.test(el.textContent));
  if(hdr) hdr.textContent = "📌 To-Do " + ymd + " " + wks[now.getDay()];
}
document.addEventListener("DOMContentLoaded", updateTodoHeaderWeek);

function ensureGenieTodoListBar(){
  ensureGenieTodoStyle();
  let box = document.getElementById("todoList");
  if(!box || !box.parentNode) return null;
  let bar = document.getElementById("gnTodoListBar");
  if(!bar){
    bar = document.createElement("div");
    bar.id = "gnTodoListBar";
    bar.style.cssText = "display:flex;flex-wrap:wrap;gap:6px;padding:8px 12px;border-bottom:1px solid #334155;align-items:center;";
    box.parentNode.insertBefore(bar, box);
  }
  return bar;
}
function renderGenieTodoListBar(){
  let bar = ensureGenieTodoListBar();
  if(!bar) return;
  if(!_gnTodoLists.includes(_gnCurTodoList)) _gnCurTodoList = "一般";
  try { localStorage.setItem("butler_cur_todo_list", _gnCurTodoList); } catch(e) {}
  bar.innerHTML = "";
  _gnTodoLists.forEach(name => {
    let cnt = _gnAllTodos.filter(x => (x.list || "一般") === name && x.status !== "done").length;
    let btn = document.createElement("button");
    let active = name === _gnCurTodoList;
    btn.textContent = name + (cnt > 0 ? " (" + cnt + ")" : "");
    btn.style.cssText = "padding:5px 11px;border-radius:10px;font-size:13px;font-weight:600;cursor:pointer;border:1px solid " + (active ? "#d97706" : "#475569") + ";background:" + (active ? "#9a5b13" : "transparent") + ";color:" + (active ? "#fef3c7" : "inherit") + ";";
    btn.onclick = () => { _gnCurTodoList = name; renderGenieTodoListBar(); renderTodoItems(_gnAllTodos); };
    bar.appendChild(btn);
  });
  let addBtn = document.createElement("button");
  addBtn.textContent = "➕ 新清單";
  addBtn.style.cssText = "padding:5px 10px;border-radius:10px;font-size:12px;cursor:pointer;border:1px dashed #64748b;background:transparent;color:inherit;opacity:.85;";
  addBtn.onclick = async () => {
    let n = prompt("輸入新 To-Do List 名稱（例如：買嘢、美容、旅行）：");
    if(!n || !n.trim()) return;
    n = n.trim();
    if(_gnTodoLists.includes(n)){ _gnCurTodoList = n; renderGenieTodoListBar(); renderTodoItems(_gnAllTodos); return; }
    let r = await fetch("/genie/api/todo_list_manage", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({pin:pin, action:"create", name:n})});
    let d = await r.json();
    if(d.todos){ _gnAllTodos = d.todos; _gnTodoLists = d.lists || ["一般", n]; _gnCurTodoList = n; renderGenieTodoListBar(); renderTodoItems(_gnAllTodos); }
  };
  bar.appendChild(addBtn);

  if(_gnCurTodoList !== "一般"){
    let renBtn = document.createElement("button");
    renBtn.textContent = "✏️";
    renBtn.title = "重新命名此清單";
    renBtn.style.cssText = "margin-left:auto;padding:4px 8px;border-radius:8px;font-size:12px;cursor:pointer;border:1px solid #475569;background:transparent;color:inherit;";
    renBtn.onclick = async () => {
      let nn = prompt("將清單「" + _gnCurTodoList + "」改名為：", _gnCurTodoList);
      if(!nn || !nn.trim() || nn.trim() === _gnCurTodoList) return;
      nn = nn.trim();
      let r = await fetch("/genie/api/todo_list_manage", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({pin:pin, action:"rename", name:_gnCurTodoList, new_name:nn})});
      let d = await r.json();
      if(d.todos){ _gnAllTodos = d.todos; _gnTodoLists = d.lists || ["一般"]; _gnCurTodoList = nn; renderGenieTodoListBar(); renderTodoItems(_gnAllTodos); }
    };
    bar.appendChild(renBtn);

    let delBtn = document.createElement("button");
    delBtn.textContent = "🗑️";
    delBtn.title = "刪除此清單";
    delBtn.style.cssText = "padding:4px 8px;border-radius:8px;font-size:12px;cursor:pointer;border:1px solid #991b1b;background:#991b1b;color:#fff;";
    delBtn.onclick = async () => {
      if(!confirm("確定刪除清單「" + _gnCurTodoList + "」及其內所有事項？")) return;
      let r = await fetch("/genie/api/todo_list_manage", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({pin:pin, action:"delete", name:_gnCurTodoList})});
      let d = await r.json();
      if(d.todos){ _gnAllTodos = d.todos; _gnTodoLists = d.lists || ["一般"]; _gnCurTodoList = "一般"; renderGenieTodoListBar(); renderTodoItems(_gnAllTodos); }
    };
    bar.appendChild(delBtn);
  }
}
"""
# === [TODO_MODULE 5/6] END ===




# === [TODO_MODULE 6/6] START ===
# 功能：Genie 獨立 To-Do 模組（第6段：四層排序、拖曳調序、項目渲染、覆寫openTodoModal/addTodoInModal及JS合併）
TODO_JS_2 = r"""
function splitTodoDisplay(raw){
  let s = String(raw || "").trim().replace(/^(\d)號/, "0$1號");
  let m = s.match(/^(\d{2}號\s*星期[一二三四五六日天])\s*(.*)$/);
  if(m) return {prefix: m[1].replace(/\s+/g, " "), title: m[2] || ""};
  return {prefix: "", title: s};
}
function _tdKey(it){ return (it.list || "一般") + "|" + (it.due || "") + "|" + (it.task || ""); }
function _tdGroup(it, tdYmd){
  if(it.status === "done") return 4;
  if(!it.due) return 1;
  let ymd = String(it.due).slice(0, 10);
  if(ymd === tdYmd) return 0;
  return ymd > tdYmd ? 2 : 3;
}
function applySavedTodoOrder(list, tdYmd){
  let ord = new Array();
  try { ord = JSON.parse(localStorage.getItem("butler_todo_order_" + _gnCurTodoList) || "[]"); } catch(e) { ord = new Array(); }
  return list.slice().sort((a, b) => {
    let ga = _tdGroup(a, tdYmd), gb = _tdGroup(b, tdYmd);
    if(ga !== gb) return ga - gb;
    if((ga === 2 || ga === 3) && a.due !== b.due) return String(a.due).localeCompare(String(b.due));
    let ia = Array.isArray(ord) ? ord.indexOf(_tdKey(a)) : -1;
    let ib = Array.isArray(ord) ? ord.indexOf(_tdKey(b)) : -1;
    if(ia === -1 && ib === -1) return 0;
    if(ia === -1) return 1;
    if(ib === -1) return -1;
    return ia - ib;
  });
}
function saveTodoDomOrder(){
  let keys = Array.from(document.querySelectorAll("#todoList .td-item")).map(el => el.dataset.key).filter(Boolean);
  try { localStorage.setItem("butler_todo_order_" + _gnCurTodoList, JSON.stringify(keys)); } catch(e) {}
}
function bindTodoDrag(box, row, handle){
  let dragging = false, startY = 0;
  function onMove(clientY){
    if(!dragging) return;
    row.style.transform = "translateY(" + (clientY - startY) + "px)";
    let siblings = Array.from(box.querySelectorAll(".td-item:not(.td-dragging)"));
    for(let sib of siblings){
      let rect = sib.getBoundingClientRect();
      if(clientY < rect.top + rect.height / 2){ box.insertBefore(row, sib); startY = clientY; row.style.transform = "translateY(0)"; return; }
    }
    box.appendChild(row); startY = clientY; row.style.transform = "translateY(0)";
  }
  function onEnd(){
    if(!dragging) return;
    dragging = false; row.classList.remove("td-dragging"); row.style.transform = ""; row.style.zIndex = "";
    saveTodoDomOrder();
  }
  handle.addEventListener("touchstart", e => { e.stopPropagation(); dragging = true; startY = e.touches[0].clientY; row.classList.add("td-dragging"); row.style.zIndex = "20"; }, {passive: true});
  handle.addEventListener("touchmove", e => { if(dragging){ e.preventDefault(); onMove(e.touches[0].clientY); } }, {passive: false});
  handle.addEventListener("touchend", onEnd);
  handle.addEventListener("mousedown", e => {
    e.stopPropagation(); e.preventDefault(); dragging = true; startY = e.clientY; row.classList.add("td-dragging"); row.style.zIndex = "20";
    let mm = ev => onMove(ev.clientY);
    let mu = () => { window.removeEventListener("mousemove", mm); window.removeEventListener("mouseup", mu); onEnd(); };
    window.addEventListener("mousemove", mm); window.addEventListener("mouseup", mu);
  });
}
function renderTodoItems(allList){
  updateTodoHeaderWeek();
  if(Array.isArray(allList)) _gnAllTodos = allList;
  renderGenieTodoListBar();
  let box = document.getElementById("todoList");
  let list = _gnAllTodos.filter(it => (it.list || "一般") === _gnCurTodoList);
  if(!list.length){ box.innerHTML = "<div style='text-align:center;padding:20px;color:#94a3b8'>「" + _gnCurTodoList + "」目前沒有待辦事項</div>"; return; }
  let now = new Date();
  let tdPref = String(now.getDate()).padStart(2, "0") + "號";
  let tdYmd = now.getFullYear() + "-" + String(now.getMonth() + 1).padStart(2, "0") + "-" + String(now.getDate()).padStart(2, "0");
  list = applySavedTodoOrder(list, tdYmd);
  box.innerHTML = "";
  list.forEach(it => {
    let isDone = it.status === "done";
    let parts = splitTodoDisplay(it.task);
    let isToday = (parts.prefix && parts.prefix.startsWith(tdPref)) || (it.due && String(it.due).startsWith(tdYmd));
    let row = document.createElement("div");
    row.className = "td-item" + (isToday && !isDone ? " today" : "") + (isDone ? " done" : "");
    row.dataset.key = _tdKey(it);
    row.innerHTML = "<span class='td-drag' title='按住上下拖曳排序' style='cursor:grab;opacity:.55;padding:2px 4px;font-size:16px;user-select:none;touch-action:none'>⠿</span><div class='td-chk'>" + (isDone ? "✅" : "⬜") + "</div><div class='td-prefix'></div><div class='td-title'></div><button class='td-edit' title='修改'>✏️</button>";
    let prefEl = row.querySelector(".td-prefix");
    if(parts.prefix){ prefEl.innerText = parts.prefix; } else { prefEl.innerText = "　　 　　　"; prefEl.style.visibility = "hidden"; }
    row.querySelector(".td-title").innerText = parts.title;
    let dragEl = row.querySelector(".td-drag");
    dragEl.onclick = e => e.stopPropagation();
    bindTodoDrag(box, row, dragEl);
    let editBtn = row.querySelector(".td-edit");
    editBtn.onclick = async (e) => {
      e.stopPropagation();
      let newTxt = prompt("修改待辦內容（如輸入新日期/星期會自動更新排序）：", it.task);
      if(newTxt === null) return;
      newTxt = newTxt.trim();
      if(!newTxt || newTxt === it.task) return;
      editBtn.innerText = "⏳";
      try {
        let r = await fetch("/genie/api/todo_edit", {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({pin: pin, old_due: it.due, old_task: it.task, new_text: newTxt, status: isDone ? "done" : "todo", created: it.created, list_name: _gnCurTodoList})
        });
        let d = await r.json();
        if(!r.ok || d.error) throw new Error(d.error || "修改失敗");
        _gnTodoLists = d.lists || _gnTodoLists;
        renderTodoItems(d.todos || new Array());
      } catch(err) { editBtn.innerText = "✏️"; alert("⚠️ " + err.message); }
    };
    row.onclick = async () => {
      isDone = !isDone;
      it.status = isDone ? "done" : "todo";
      row.classList.toggle("done", isDone);
      row.classList.toggle("today", isToday && !isDone);
      row.querySelector(".td-chk").innerText = isDone ? "✅" : "⬜";
      renderGenieTodoListBar();
      await fetch("/genie/api/todo_toggle", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({pin: pin, due: it.due, task: it.task, status: isDone ? "done" : "todo", created: it.created, list_name: _gnCurTodoList})
      });
    };
    box.appendChild(row);
  });
}
window.openTodoModal = async function(){
  updateTodoHeaderWeek();
  let box = document.getElementById("todoList");
  if(box) box.innerHTML = "⏳ 載入中...";
  try {
    let r = await fetch("/genie/api/todos?pin=" + encodeURIComponent(pin || ""), {cache: "no-store"});
    let d = await r.json();
    _gnTodoLists = Array.isArray(d.lists) && d.lists.length ? d.lists : ["一般"];
    renderTodoItems(d.todos || new Array());
  } catch(e) { if(box) box.innerHTML = "⚠️ 載入失敗：" + e.message; }
};
window.addTodoInModal = async function(){
  let inp = document.getElementById("tdInp"), btn = document.getElementById("tdAddBtn");
  if(!inp || !btn) return;
  let val = inp.value.trim();
  if(!val || btn.disabled) return;
  btn.disabled = true; let sec = 0; btn.innerText = "⏳ 0s";
  let iv = setInterval(() => { sec++; btn.innerText = "⏳ " + sec + "s"; }, 1000);
  try {
    let r = await fetch("/genie/api/todo_add", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: pin, text: val, list_name: _gnCurTodoList})
    });
    let d = await r.json();
    clearInterval(iv); btn.disabled = false; btn.innerText = "➕ 新增";
    if(!r.ok || d.error) throw new Error(d.error || "新增失敗");
    inp.value = "";
    _gnTodoLists = Array.isArray(d.lists) && d.lists.length ? d.lists : _gnTodoLists;
    renderTodoItems(d.todos || new Array());
  } catch(e) { clearInterval(iv); btn.disabled = false; btn.innerText = "➕ 新增"; alert("⚠️ " + e.message); }
};
window.loadTodos = window.openTodoModal;
window.openTodoView = window.openTodoModal;
window.addTodo = window.addTodoInModal;
"""
TODO_JS = TODO_JS_1 + "\n" + TODO_JS_2
# === [TODO_MODULE 6/6] END ===
