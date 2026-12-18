from datetime import datetime, timezone, timedelta
from core_db import gas_call

HKT = timezone(timedelta(hours=8))

def _now_str():
    return datetime.now(HKT).strftime("%Y-%m-%d %H:%M:%S")

def get_tags(system_name: str):
    """透過 GAS 讀取指定系統（GENIE 或 OPS）所有啟用中的快捷標籤"""
    res = gas_call(system_name, {"action": "get_sheet", "sheet": "TAGS"})
    rows = res.get("rows", [])
    if len(rows) <= 1:
        return []

    latest_by_label = {}
    for row in rows[1:]:
        if len(row) < 3:
            continue
        ts = str(row[0]).strip()
        label = str(row[1]).strip()
        command = str(row[2]).strip()
        category = str(row[3]).strip() if len(row) > 3 and str(row[3]).strip() else "General"
        status = str(row[4]).strip().upper() if len(row) > 4 and str(row[4]).strip() else "ACTIVE"
        if not label:
            continue
        latest_by_label[label] = {
            "timestamp": ts,
            "label": label,
            "command": command,
            "category": category,
            "status": status,
        }

    return [v for v in latest_by_label.values() if v["status"] != "DELETED"]

def save_tag(system_name: str, label: str, command: str, category: str = "General"):
    gas_call(system_name, {
        "action": "append",
        "sheet": "TAGS",
        "row": [_now_str(), label.strip(), command.strip(), category.strip() or "General", "ACTIVE"]
    })

def delete_tag(system_name: str, label: str):
    gas_call(system_name, {
        "action": "append",
        "sheet": "TAGS",
        "row": [_now_str(), label.strip(), "", "General", "DELETED"]
    })
