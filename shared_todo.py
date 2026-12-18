from datetime import datetime, timezone, timedelta
from core_db import gas_call

HKT = timezone(timedelta(hours=8))

def _now_str():
    return datetime.now(HKT).strftime("%Y-%m-%d %H:%M:%S")

def get_todos(system_name: str):
    """透過 GAS 讀取指定系統（GENIE 或 OPS）所有未刪除的 To-Do 項目"""
    res = gas_call(system_name, {"action": "get_sheet", "sheet": "TO-DO"})
    rows = res.get("rows", [])
    if len(rows) <= 1:
        return []

    latest_by_task = {}
    for row in rows[1:]:
        if len(row) < 3:
            continue
        ts = str(row[0]).strip()
        task = str(row[1]).strip()
        status = str(row[2]).strip().upper()
        list_name = str(row[3]).strip() if len(row) > 3 and str(row[3]).strip() else "General"
        note = str(row[4]).strip() if len(row) > 4 else ""
        if not task:
            continue
        key = f"{list_name}::{task}"
        latest_by_task[key] = {
            "timestamp": ts,
            "task": task,
            "status": status,
            "list_name": list_name,
            "note": note,
        }

    result = [v for v in latest_by_task.values() if v["status"] != "DELETED"]
    result.sort(key=lambda x: (x["status"] == "DONE", x["timestamp"]))
    return result

def add_todo(system_name: str, task: str, list_name: str = "General", note: str = ""):
    gas_call(system_name, {
        "action": "append",
        "sheet": "TO-DO",
        "row": [_now_str(), task.strip(), "OPEN", list_name.strip() or "General", note.strip()]
    })

def update_todo_status(system_name: str, task: str, status: str, list_name: str = "General", note: str = ""):
    gas_call(system_name, {
        "action": "append",
        "sheet": "TO-DO",
        "row": [_now_str(), task.strip(), status.strip().upper(), list_name.strip() or "General", note.strip()]
    })
