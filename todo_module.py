# todo_module.py — shared To-Do engine (Genie + Ops).
#
# Sheet layout (legacy positional columns, never moved):
#   [due, text, status, created, list]  (columns are located by header
#   name/alias when present, else these positions)
# New fields live in tail cells so old sheets / extra columns survive:
#   record_id : plain cell "TODO-XXXXXXXXXXXX" (or the record_id/ID header
#               column when the sheet has one)
#   priority  : header column if present, else tail cell "hub:priority=high"
#   sort_order: header column if present, else tail cell "hub:sort=10"
#   recur     : header column if present, else tail cell "hub:recur=weekly"
#   completed : header column if present, else tail cell "hub:completed=..."
# Patch-only writes: toggle/edit read the current row and change only the
# intended cells, preserving every other cell (including unknown extras).
# Deleting a list MOVES its todos to the default list "一般" (never hides
# or drops them), then marks the list deleted via a __LIST__ marker row.
import calendar
import datetime
import re

from shared_core import get_hk_iso_str
from hub_common import (
    new_record_id, find_row_by_record_id, row_record_id,
    validate_delete, gas_ok, finite_float,
)
from hub_config import load_config

DEFAULT_LIST = "一般"
LIST_MARKER = "__LIST__"
PRIORITIES = ("high", "normal", "low")
RECURRENCES = ("none", "daily", "weekly", "monthly")
_ACTIONS = ("add", "create_list", "delete_list", "toggle", "edit",
            "delete", "reorder", "backfill_ids")
_MAINTENANCE_CAP = 50

_ALIASES = {
    "due": ("執行時間(YYYY-MM-DD HH:mm)", "執行時間(YYYY-MM-DD HH:MM)",
            "執行時間", "到期日", "due", "date"),
    "text": ("事項內容", "事項", "text", "task", "item", "內容"),
    "status": ("狀態(todo/done)", "狀態(TODO/DONE)", "狀態", "status", "done"),
    "created": ("建立時間", "建立時間]", "created_at", "created"),
    "list": ("LIST", "List", "list", "dept", "部門", "tag", "分頁", "清單"),
    "priority": ("priority", "優先級", "優先"),
    "record_id": ("record_id", "Record_ID", "編號"),
    "sort": ("sort_order", "排序"),
    "recur": ("recur", "recurring", "重複", "週期"),
    "completed": ("completed_at", "完成時間"),
}
_FALLBACK_COL = {"due": 0, "text": 1, "status": 2, "created": 3, "list": 4}
_TOKEN_PREFIX = "hub:"
_DUE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$")


# ------------------------------------------------------------------ helpers
def _headers(values):
    if not values or not isinstance(values[0], (list, tuple)):
        return []
    return [str(h).strip() for h in values[0]]


def _col_map(headers):
    """field -> column index or None (header alias wins, legacy fallback)."""
    cols = {}
    for field, aliases in _ALIASES.items():
        idx = None
        for alias in aliases:
            if alias in headers:
                idx = headers.index(alias)
                break
        if idx is None:
            idx = _FALLBACK_COL.get(field)
        cols[field] = idx
    return cols


def _cell(row, idx):
    if idx is None or not isinstance(row, (list, tuple)) or idx >= len(row):
        return ""
    return str(row[idx] if row[idx] is not None else "").strip()


def _token(row, key):
    prefix = f"{_TOKEN_PREFIX}{key}="
    for cell in row or []:
        s = str(cell).strip()
        if s.startswith(prefix):
            return s[len(prefix):].strip()
    return ""


def _set_token(row, key, value):
    prefix = f"{_TOKEN_PREFIX}{key}="
    for i, cell in enumerate(row):
        if str(cell).strip().startswith(prefix):
            row[i] = prefix + str(value)
            return row
    row.append(prefix + str(value))
    return row


def _set_field(row, cols, field, value):
    """Write a field to its header column if it has one, else a tail token.
    Legacy positional fields always have a column."""
    idx = cols.get(field)
    if idx is not None:
        while len(row) <= idx:
            row.append("")
        row[idx] = value
    else:
        _set_token(row, field, value)
    return row


def _get_field(row, cols, field):
    val = _cell(row, cols.get(field))
    if val:
        return val
    return _token(row, field)


def _row_record_id(row, cols):
    val = _cell(row, cols.get("record_id"))
    if val:
        return val
    for cell in row or []:
        s = str(cell).strip()
        if s.startswith(("TODO-", "REC-")) and len(s) >= 10:
            return s
    return row_record_id(row)


def _set_record_id(row, cols, rid):
    idx = cols.get("record_id")
    if idx is not None:
        while len(row) <= idx:
            row.append("")
        row[idx] = rid
    else:
        row.append(rid)
    return row


def _strict_bool(value):
    """True/False for real bools and unambiguous 1/0/'true'/'false';
    None for anything else (missing, 'yes', objects...)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return None


def _clean_priority(value, default="normal"):
    v = str(value or "").strip().lower()
    return v if v in PRIORITIES else default


def _clean_recur(value, default="none"):
    v = str(value or "").strip().lower()
    return v if v in RECURRENCES else default


def _parse_date(value):
    s = str(value or "").strip().replace("T", " ")
    if len(s) < 10:
        return None
    try:
        return datetime.date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
    except (ValueError, IndexError):
        return None


def _advance_due(due, recur):
    """Next occurrence due string, preserving any HH:MM suffix."""
    base = _parse_date(due) or datetime.date.today()
    if recur == "daily":
        nxt = base + datetime.timedelta(days=1)
    elif recur == "weekly":
        nxt = base + datetime.timedelta(days=7)
    elif recur == "monthly":
        month = base.month + 1
        year = base.year + (month - 1) // 12
        month = (month - 1) % 12 + 1
        day = min(base.day, calendar.monthrange(year, month)[1])
        nxt = datetime.date(year, month, day)
    else:
        return due
    suffix = ""
    s = str(due or "").strip()
    if len(s) > 10:
        suffix = " " + s[11:16] if len(s) >= 16 else ""
    return nxt.isoformat() + suffix


def _is_done(status_raw):
    return status_raw in ("done", "true", "1", "已完成")


def _err(msg, status=400):
    return {"ok": False, "error": msg, "status": status}


# ------------------------------------------------------------------ parse
def parse_todo_sheet(values, sheet_name, archive_after_days=30):
    """Pure parse. Returns (todos, todo_lists) for host compatibility.
    Archived items (status=archived, or done longer than archive_after_days
    by completed/created date) are included flagged archived=True so the UI
    can hide them from the main list and offer a view-archived toggle;
    archived_count is in each item's sibling count via len([archived]).
    Todos belonging to a deleted list surface under the default list —
    they are never hidden or lost."""
    todos = []
    todo_lists = [DEFAULT_LIST]
    deleted_lists = set()
    if not values or len(values) < 2:
        return todos, todo_lists

    headers = _headers(values)
    cols = _col_map(headers)
    status_col = (cols["status"] + 1) if cols.get("status") is not None else 3
    today = datetime.date.today()
    try:
        archive_days = int(archive_after_days)
    except (TypeError, ValueError):
        archive_days = 30

    for idx, row in enumerate(values[1:], start=2):
        if not isinstance(row, (list, tuple)):
            continue
        row = list(row)
        status_raw = _get_field(row, cols, "status").lower()
        list_name = _get_field(row, cols, "list") or DEFAULT_LIST
        text_val = _get_field(row, cols, "text")

        if text_val == LIST_MARKER:
            if status_raw == "deleted":
                deleted_lists.add(list_name)
                if list_name in todo_lists and list_name != DEFAULT_LIST:
                    todo_lists.remove(list_name)
            else:
                deleted_lists.discard(list_name)
                if list_name not in todo_lists:
                    todo_lists.append(list_name)
            continue
        if status_raw == "deleted" or not text_val:
            continue
        if list_name in deleted_lists:
            list_name = DEFAULT_LIST  # deleted list: keep the todo visible
        if list_name not in todo_lists:
            todo_lists.append(list_name)

        done = _is_done(status_raw)
        completed = _get_field(row, cols, "completed")
        created = _get_field(row, cols, "created")
        archived = status_raw == "archived"
        if not archived and done and archive_days >= 0:
            ref = _parse_date(completed) or _parse_date(created)
            if ref and (today - ref).days > archive_days:
                archived = True
        sort_raw = _get_field(row, cols, "sort")
        sort_order = finite_float(sort_raw, None) if sort_raw != "" else None
        todos.append({
            "row_id": f"{sheet_name}:{idx}",
            "record_id": _row_record_id(row, cols),
            "status_col": status_col,
            "text": text_val,
            "due": _get_field(row, cols, "due"),
            "tag": list_name,
            "created": created,
            "done": done or archived,
            "archived": archived,
            "priority": _clean_priority(_get_field(row, cols, "priority")),
            "recur": _clean_recur(_get_field(row, cols, "recur")),
            "sort_order": sort_order,
            "completed_at": completed,
            "_idx": idx,
        })

    def _sort_key(t):
        # Manual order first (asc); unsorted legacy items newest-first after.
        if t["sort_order"] is not None:
            return (0, t["sort_order"], -t["_idx"])
        return (1, 0, -t["_idx"])

    todos.sort(key=_sort_key)
    for t in todos:
        t.pop("_idx", None)
    return todos, todo_lists


# ------------------------------------------------------------- maintenance
def _read_values(gas_client, sheet_name):
    """(values, error). Distinguishes read failure from an empty sheet."""
    try:
        result = gas_client.read_sheet_result(sheet_name, use_cache=False)
    except Exception:
        return None, "讀取待辦失敗，請稍後再試"
    if not isinstance(result, dict) or not result.get("ok"):
        return None, "讀取待辦失敗，請稍後再試"
    rows = result.get("rows") or []
    return [list(r) if isinstance(r, (list, tuple)) else r for r in rows], None


def _archive_after_days(gas_client):
    try:
        cfg = load_config(gas_client)
        return int(cfg.get("todo_archive_after_days", 30))
    except Exception:
        return 30


def _maintenance(gas_client, sheet_name, values):
    """Backfill missing record IDs and archive old completed todos.
    Best-effort: capped, failures ignored, local copy updated in place.
    Returns number of rows updated."""
    if not values or len(values) < 2:
        return 0
    cols = _col_map(_headers(values))
    archive_days = _archive_after_days(gas_client)
    today = datetime.date.today()
    updated = 0
    for idx in range(2, len(values) + 1):
        if updated >= _MAINTENANCE_CAP:
            break
        row = values[idx - 1]
        if not isinstance(row, list):
            continue
        if _get_field(row, cols, "text") == LIST_MARKER:
            continue
        status_raw = _get_field(row, cols, "status").lower()
        if status_raw == "deleted" or not _get_field(row, cols, "text"):
            continue
        new_row = list(row)
        changed = False
        if not _row_record_id(new_row, cols):
            _set_record_id(new_row, cols, new_record_id("TODO"))
            changed = True
        if _is_done(status_raw) and archive_days >= 0:
            ref = (_parse_date(_get_field(new_row, cols, "completed"))
                   or _parse_date(_get_field(new_row, cols, "created")))
            if ref and (today - ref).days > archive_days:
                _set_field(new_row, cols, "status", "archived")
                changed = True
        if not changed:
            continue
        try:
            res = gas_client.post_json({
                "sheet": sheet_name, "action": "update",
                "row_index": idx, "row": new_row,
            })
        except Exception:
            continue
        if gas_ok(res):
            values[idx - 1] = new_row
            updated += 1
    return updated


def _resolve_row(values, sheet_name, body):
    """(row_index, error). record_id first; a supplied-but-unknown
    record_id is an error (never fall back to a possibly-shifted row).
    Legacy row_id fallback must name this sheet and be in bounds."""
    record_id = str(body.get("record_id") or "").strip()
    row_id = str(body.get("row_id") or "").strip()
    if record_id.startswith("temp:") or row_id.startswith("temp:"):
        return None, "事項尚未同步完成，請稍候再試"
    if record_id:
        idx = find_row_by_record_id(values, record_id)
        if idx:
            return idx, None
        return None, "紀錄不存在或已刪除"
    if ":" in row_id:
        sheet, _, idx_str = row_id.partition(":")
        if sheet.strip() != sheet_name:
            return None, "紀錄不存在或已刪除"
        try:
            idx = int(idx_str)
        except ValueError:
            return None, "紀錄不存在或已刪除"
        if 2 <= idx <= len(values):
            return idx, None
    return None, "紀錄不存在或已刪除"


def _validate_text_fields(body, require_text=False):
    """Validate shared add/edit fields. Returns (clean_dict, error)."""
    out = {}
    if require_text or "text" in body:
        text = str(body.get("text") or "").strip()
        if not text:
            return None, "待辦內容不能為空"
        if len(text) > 500:
            return None, "待辦內容太長"
        if text == LIST_MARKER:
            return None, "此內容為系統保留字"
        out["text"] = text
    if "due" in body:
        due = str(body.get("due") or "").strip()
        if due and (len(due) > 32 or not _DUE_RE.match(due)):
            return None, "日期格式應為 YYYY-MM-DD 或 YYYY-MM-DD HH:MM"
        out["due"] = due.replace("T", " ")
    if "tag" in body or "list" in body:
        tag = str(body.get("tag") or body.get("list") or "").strip() or DEFAULT_LIST
        if len(tag) > 50:
            return None, "分頁名稱太長"
        out["list"] = tag
    if "priority" in body:
        p = str(body.get("priority") or "").strip().lower()
        if p not in PRIORITIES:
            return None, "優先級無效"
        out["priority"] = p
    if "recur" in body:
        r = str(body.get("recur") or "").strip().lower()
        if r not in RECURRENCES:
            return None, "重複設定無效"
        out["recur"] = r
    return out, None


def _post(gas_client, payload, fail_msg="儲存失敗，請稍後再試"):
    try:
        res = gas_client.post_json(payload)
    except Exception:
        return None, fail_msg
    if not gas_ok(res):
        return None, fail_msg
    return res, None


def _spawn_next_occurrence(gas_client, sheet_name, cols, source_row):
    """Append the next occurrence of a recurring todo. Returns error/None."""
    recur = _clean_recur(_get_field(source_row, cols, "recur"))
    if recur == "none":
        return None
    row = list(source_row)
    _set_field(row, cols, "status", "todo")
    _set_field(row, cols, "due",
               _advance_due(_get_field(source_row, cols, "due"), recur))
    _set_field(row, cols, "created", get_hk_iso_str()[:16])
    _set_field(row, cols, "completed", "")
    # Replace the copied ID cell in place so no duplicate ID survives.
    old_id = _row_record_id(source_row, cols)
    rid = new_record_id("TODO")
    replaced = False
    for i, cell in enumerate(row):
        if str(cell).strip() == old_id and old_id:
            row[i] = rid
            replaced = True
            break
    if not replaced:
        _set_record_id(row, cols, rid)
    _res, err = _post(gas_client, {
        "sheet": sheet_name, "action": "append", "rows": [row],
    }, "已完成，但建立下一次重複事項失敗")
    return err


def _complete_or_uncomplete(gas_client, sheet_name, values, idx, done):
    """Patch status/completed only; spawn next occurrence on a fresh
    completion of a recurring todo. Returns result dict."""
    cols = _col_map(_headers(values))
    cur = list(values[idx - 1])
    was_done = _is_done(_get_field(cur, cols, "status").lower())
    row = list(cur)
    _set_field(row, cols, "status", "done" if done else "todo")
    _set_field(row, cols, "completed", get_hk_iso_str()[:16] if done else "")
    _res, err = _post(gas_client, {
        "sheet": sheet_name, "action": "update", "row_index": idx, "row": row,
    }, "更新失敗，請稍後再試")
    if err:
        return _err(err, 502)
    values[idx - 1] = row
    if done and not was_done:
        spawn_err = _spawn_next_occurrence(gas_client, sheet_name, cols, row)
        if spawn_err:
            return {"ok": False, "error": spawn_err, "partial": True,
                    "status": 502}
    return {"ok": True, "record_id": _row_record_id(row, cols)}


# ------------------------------------------------------------------ actions
def _action_add(gas_client, sheet_name, values, body):
    clean, err = _validate_text_fields(body, require_text=True)
    if err:
        return _err(err)
    cols = _col_map(_headers(values))
    width = max(len(_headers(values)), 5)
    row = [""] * width
    _set_field(row, cols, "due", clean.get("due", ""))
    _set_field(row, cols, "text", clean["text"])
    _set_field(row, cols, "status", "todo")
    created = str(body.get("client_time") or get_hk_iso_str()[:16]).strip()[:32]
    _set_field(row, cols, "created", created)
    _set_field(row, cols, "list", clean.get("list", DEFAULT_LIST))
    _set_field(row, cols, "priority", clean.get("priority", "normal"))
    _set_field(row, cols, "recur", clean.get("recur", "none"))
    # If manual ordering is in use, new items go to the top.
    sorts = []
    for r in values[1:]:
        if isinstance(r, list):
            s = _get_field(r, cols, "sort")
            if s != "":
                v = finite_float(s, None)
                if v is not None:
                    sorts.append(v)
    if sorts:
        _set_field(row, cols, "sort", str(min(sorts) - 1))
    rid = new_record_id("TODO")
    _set_record_id(row, cols, rid)
    _res, perr = _post(gas_client, {
        "sheet": sheet_name, "action": "append", "rows": [row],
    }, "新增失敗，請稍後再試")
    if perr:
        return _err(perr, 502)
    return {"ok": True, "record_id": rid}


def _action_create_list(gas_client, sheet_name, values, body):
    name = str(body.get("tag") or body.get("list") or body.get("name") or "").strip()
    if not name or len(name) > 50:
        return _err("分頁名稱無效")
    if name == DEFAULT_LIST:
        return {"ok": True, "list": name}
    cols = _col_map(_headers(values))
    for r in values[1:]:
        if (isinstance(r, list)
                and _get_field(r, cols, "text") == LIST_MARKER
                and _get_field(r, cols, "list") == name
                and _get_field(r, cols, "status").lower() != "deleted"):
            return {"ok": True, "list": name}  # already exists
    width = max(len(_headers(values)), 5)
    row = [""] * width
    _set_field(row, cols, "text", LIST_MARKER)
    _set_field(row, cols, "status", "todo")
    _set_field(row, cols, "created", get_hk_iso_str()[:16])
    _set_field(row, cols, "list", name)
    _set_record_id(row, cols, new_record_id("TODO"))
    _res, perr = _post(gas_client, {
        "sheet": sheet_name, "action": "append", "rows": [row],
    }, "建立分頁失敗，請稍後再試")
    if perr:
        return _err(perr, 502)
    return {"ok": True, "list": name}


def _action_delete_list(gas_client, sheet_name, values, body):
    """Move the list's todos to the default list, then mark it deleted.
    Aborts before marking if any move fails, so nothing is hidden."""
    name = str(body.get("tag") or body.get("list") or body.get("name") or "").strip()
    if not name or name == DEFAULT_LIST:
        return _err("不能刪除預設分頁")
    cols = _col_map(_headers(values))
    moved = 0
    marker_idx = None
    for idx in range(2, len(values) + 1):
        row = values[idx - 1]
        if not isinstance(row, list):
            continue
        if _get_field(row, cols, "list") != name:
            continue
        if _get_field(row, cols, "text") == LIST_MARKER:
            marker_idx = idx
            continue
        if _get_field(row, cols, "status").lower() == "deleted":
            continue
        new_row = list(row)
        _set_field(new_row, cols, "list", DEFAULT_LIST)
        _res, perr = _post(gas_client, {
            "sheet": sheet_name, "action": "update",
            "row_index": idx, "row": new_row,
        }, "搬移事項失敗，分頁未刪除")
        if perr:
            return {"ok": False, "error": perr, "moved": moved, "status": 502}
        values[idx - 1] = new_row
        moved += 1
    if marker_idx is not None:
        marker = list(values[marker_idx - 1])
        _set_field(marker, cols, "status", "deleted")
        _res, perr = _post(gas_client, {
            "sheet": sheet_name, "action": "update",
            "row_index": marker_idx, "row": marker,
        }, "刪除分頁失敗，請稍後再試")
    else:
        width = max(len(_headers(values)), 5)
        marker = [""] * width
        _set_field(marker, cols, "text", LIST_MARKER)
        _set_field(marker, cols, "status", "deleted")
        _set_field(marker, cols, "created", get_hk_iso_str()[:16])
        _set_field(marker, cols, "list", name)
        _set_record_id(marker, cols, new_record_id("TODO"))
        _res, perr = _post(gas_client, {
            "sheet": sheet_name, "action": "append", "rows": [marker],
        }, "刪除分頁失敗，請稍後再試")
    if perr:
        return {"ok": False, "error": perr, "moved": moved, "status": 502}
    return {"ok": True, "moved": moved, "list": name}


def _action_toggle(gas_client, sheet_name, values, body):
    done = _strict_bool(body.get("done"))
    if done is None:
        return _err("done 必須為 true/false")
    idx, err = _resolve_row(values, sheet_name, body)
    if err:
        return _err(err, 404)
    cols = _col_map(_headers(values))
    if _get_field(values[idx - 1], cols, "text") == LIST_MARKER:
        return _err("紀錄不存在或已刪除", 404)
    return _complete_or_uncomplete(gas_client, sheet_name, values, idx, done)


def _action_edit(gas_client, sheet_name, values, body):
    clean, err = _validate_text_fields(body)
    if err:
        return _err(err)
    if not clean and "done" not in body:
        return _err("沒有要更新的內容")
    idx, rerr = _resolve_row(values, sheet_name, body)
    if rerr:
        return _err(rerr, 404)
    cols = _col_map(_headers(values))
    cur = list(values[idx - 1])
    if _get_field(cur, cols, "text") == LIST_MARKER:
        return _err("紀錄不存在或已刪除", 404)
    row = list(cur)
    for field, value in clean.items():
        _set_field(row, cols, field, value)
    done = None
    if "done" in body:
        done = _strict_bool(body.get("done"))
        if done is None:
            return _err("done 必須為 true/false")
        was_done = _is_done(_get_field(cur, cols, "status").lower())
        _set_field(row, cols, "status", "done" if done else "todo")
        if done and not was_done:
            _set_field(row, cols, "completed", get_hk_iso_str()[:16])
        elif not done:
            _set_field(row, cols, "completed", "")
    _res, perr = _post(gas_client, {
        "sheet": sheet_name, "action": "update", "row_index": idx, "row": row,
    }, "更新失敗，請稍後再試")
    if perr:
        return _err(perr, 502)
    values[idx - 1] = row
    if done and not _is_done(_get_field(cur, cols, "status").lower()):
        spawn_err = _spawn_next_occurrence(gas_client, sheet_name, cols, row)
        if spawn_err:
            return {"ok": False, "error": spawn_err, "partial": True,
                    "status": 502}
    return {"ok": True, "record_id": _row_record_id(row, cols)}


def _action_delete(gas_client, sheet_name, values, body):
    idx, err = _resolve_row(values, sheet_name, body)
    if err:
        return _err(err, 404)
    verr = validate_delete(sheet_name, idx, {sheet_name}, len(values))
    if verr:
        return _err(verr)
    cols = _col_map(_headers(values))
    if _get_field(values[idx - 1], cols, "text") == LIST_MARKER:
        return _err("紀錄不存在或已刪除", 404)
    _res, perr = _post(gas_client, {
        "sheet": sheet_name, "action": "delete", "row_index": idx,
    }, "刪除失敗，請稍後再試")
    if perr:
        return _err(perr, 502)
    return {"ok": True}


def _action_reorder(gas_client, sheet_name, values, body):
    ids = body.get("ordered_record_ids") or body.get("record_ids") or []
    if not isinstance(ids, list) or not ids or len(ids) > 500:
        return _err("排序資料無效")
    seen = set()
    ordered = []
    for rid in ids:
        rid = str(rid or "").strip()
        if not rid or rid.startswith("temp:"):
            return _err("事項尚未同步完成，請稍候再試")
        if rid not in seen:
            seen.add(rid)
            ordered.append(rid)
    cols = _col_map(_headers(values))
    # Resolve everything first so a bad ID writes nothing.
    targets = []
    for pos, rid in enumerate(ordered):
        idx = find_row_by_record_id(values, rid)
        if not idx:
            return _err("紀錄不存在或已刪除", 404)
        targets.append((idx, pos * 10))
    for idx, sort_val in targets:
        row = list(values[idx - 1])
        _set_field(row, cols, "sort", str(sort_val))
        _res, perr = _post(gas_client, {
            "sheet": sheet_name, "action": "update",
            "row_index": idx, "row": row,
        }, "排序儲存失敗，請稍後再試")
        if perr:
            return {"ok": False, "error": perr, "partial": True, "status": 502}
        values[idx - 1] = row
    return {"ok": True, "count": len(targets)}


def handle_todo_action(gas_client, default_sheet, body):
    if not isinstance(body, dict):
        return _err("請求格式無效")
    sub = str(body.get("sub_action") or "").strip()
    # Legacy clients sent add without sub_action / with text __LIST__.
    if not sub:
        sub = "add"
    if sub == "add" and str(body.get("text") or "").strip() == LIST_MARKER:
        sub = "create_list"
    if sub not in _ACTIONS:
        return _err("未知操作")
    values, rerr = _read_values(gas_client, default_sheet)
    if rerr:
        return _err(rerr, 502)
    if not values:
        values = [["due", "text", "status", "created", "list"]]
    maintained = _maintenance(gas_client, default_sheet, values)
    if sub == "backfill_ids":
        return {"ok": True, "updated": maintained}
    handler = {
        "add": _action_add,
        "create_list": _action_create_list,
        "delete_list": _action_delete_list,
        "toggle": _action_toggle,
        "edit": _action_edit,
        "delete": _action_delete,
        "reorder": _action_reorder,
    }[sub]
    return handler(gas_client, default_sheet, values, body)


# ------------------------------------------------------------------ HTML
TODO_HTML_CARD = r'''<div id="editTodoMask" class="modal-mask hidden">
  <div class="modal-box" style="max-width:420px;">
    <div style="font-size:16px;font-weight:800;margin-bottom:10px;">✏️ 修改待辦事項</div>
    <input type="hidden" id="editTodoRowId">
    <input type="hidden" id="editTodoRecordId">
    <div style="margin-bottom:8px;">
      <div class="muted" style="font-size:11px;margin-bottom:3px;font-weight:600;">事項內容</div>
      <input type="text" id="editTodoText" placeholder="待辦內容" maxlength="500">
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
    <div class="row">
      <div style="flex:1;min-width:0;">
        <div class="muted" style="font-size:11px;margin-bottom:3px;font-weight:600;">優先級</div>
        <select id="editTodoPriority">
          <option value="high">🔴 高</option>
          <option value="normal">🟡 一般</option>
          <option value="low">⚪ 低</option>
        </select>
      </div>
      <div style="flex:1;min-width:0;">
        <div class="muted" style="font-size:11px;margin-bottom:3px;font-weight:600;">重複</div>
        <select id="editTodoRecur">
          <option value="none">不重複</option>
          <option value="daily">每日</option>
          <option value="weekly">每週</option>
          <option value="monthly">每月</option>
        </select>
      </div>
    </div>
    <div class="row" style="margin-top:12px;margin-bottom:0;justify-content:space-between;align-items:center;">
      <button class="btn btn-danger btn-sm" id="editTodoDeleteBtn" onclick="deleteTodoItem()">🗑️ 刪除</button>
      <div style="display:flex;gap:8px;">
        <button class="btn btn-sub btn-sm" onclick="closeEditTodoModal()">取消</button>
        <button class="btn btn-sm" id="editTodoSaveBtn" style="background:var(--success);" onclick="saveEditedTodo()">儲存修改</button>
      </div>
    </div>
  </div>
</div>

<div class="card">
  <div class="card-title">
    <span>📌 待辦分頁</span>
    <span style="display:flex;gap:6px;">
      <button class="btn btn-sub btn-sm" style="padding:3px 8px;font-size:11px;" onclick="deleteTodoList()">刪分頁</button>
      <button class="btn btn-sub btn-sm" style="padding:3px 8px;font-size:11px;" onclick="createTodoList()">+ 新分頁</button>
    </span>
  </div>
  <div class="pill-group" id="todoListTabs" style="margin-bottom:10px;"></div>
  <style>
    .todo-add { display:flex; gap:8px; margin-bottom:8px; }
    .todo-add #todoText { flex:1 1 auto; min-width:0; }
    .todo-add #todoDue { flex:0 1 150px; min-width:0; }
    .todo-add #todoPriority, .todo-add #todoRecur { flex:0 1 96px; min-width:0; }
    .todo-add #todoAddBtn { flex:0 0 auto; width:auto; white-space:nowrap; }
    @media (max-width:640px) {
      .todo-add { display:grid; grid-template-columns:1fr 1fr 1fr; }
      .todo-add #todoText { grid-column:1 / 3; grid-row:1; }
      .todo-add #todoAddBtn { grid-column:3; grid-row:1; }
      .todo-add #todoDue { grid-column:1; grid-row:2; }
      .todo-add #todoPriority { grid-column:2; grid-row:2; }
      .todo-add #todoRecur { grid-column:3; grid-row:2; }
      .todo-add #todoDue, .todo-add #todoPriority, .todo-add #todoRecur { width:100%; max-width:none; }
    }
  </style>
  <div class="todo-add">
    <input type="text" id="todoText" placeholder="在目前分頁新增待辦..." maxlength="500" onkeydown="if(event.key==='Enter')addTodo()">
    <input type="date" id="todoDue">
    <select id="todoPriority" title="優先級">
      <option value="high">🔴 高</option>
      <option value="normal" selected>🟡 一般</option>
      <option value="low">⚪ 低</option>
    </select>
    <select id="todoRecur" title="重複">
      <option value="none" selected>不重複</option>
      <option value="daily">每日</option>
      <option value="weekly">每週</option>
      <option value="monthly">每月</option>
    </select>
    <button class="btn" id="todoAddBtn" onclick="addTodo()">新增</button>
  </div>
  <div style="display:flex;justify-content:space-between;align-items:center;margin-top:8px;padding-top:8px;border-top:1px solid var(--border);">
    <span style="font-size:13px;font-weight:700;" id="todoCurrentTitle">📌 一般</span>
    <span style="display:flex;gap:8px;align-items:center;">
      <label style="font-size:12px;cursor:pointer;"><input type="checkbox" id="todoShowDone" onchange="renderTodos()" style="width:auto;"> 已完成 <span id="todoDoneCount"></span></label>
      <label style="font-size:12px;cursor:pointer;"><input type="checkbox" id="todoShowArchived" onchange="renderTodos()" style="width:auto;"> 已封存 <span id="todoArchivedCount"></span></label>
      <span class="muted" id="todoCount">0 項</span>
    </span>
  </div>
  <div id="todoList" style="margin-top:6px;"><div class="muted">載入中...</div></div>
</div>'''

# ------------------------------------------------------------------ JS
_ESCAPE_GUARD_JS = r'''
if (typeof escapeHtml === "undefined") {
  var escapeHtml = function (v) { return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) { return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]; }); };
}
if (typeof escapeAttr === "undefined") { var escapeAttr = function (v) { return escapeHtml(v); }; }
if (typeof safeUrl === "undefined") { var safeUrl = function (v) { var s = String(v || "").trim(); return /^https:\/\//i.test(s) ? s : ""; }; }
function _jsArg(v) { return escapeAttr(JSON.stringify(String(v == null ? "" : v))); }
'''

TODO_JS_LOGIC = _ESCAPE_GUARD_JS + r'''
let CURRENT_TODO_LIST = "一般";
let TODO_BUSY = false;
let TODO_DRAG_ID = "";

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

function _todayLocalStr() {
  const d = new Date();
  return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
}

function _todoIsTemp(t) {
  return !t || String(t.row_id || "").startsWith("temp:") || String(t.record_id || "").startsWith("temp:");
}

async function _todoPost(payload) {
  const res = await fetch(BASE_PATH + "/api/todo", {
    method: "POST", headers: apiHeaders(), body: JSON.stringify(payload)
  });
  const out = await res.json().catch(() => ({ ok: false, error: "伺服器回應無效" }));
  if (!res.ok || !out.ok) throw new Error(out.error || "操作失敗");
  return out;
}

function selectTodoList(listName) {
  CURRENT_TODO_LIST = listName;
  renderTodos();
}

async function createTodoList() {
  if (TODO_BUSY) return;
  const name = prompt("請輸入新 To-Do 分頁名稱（例如：Travel、工作、採購）：");
  if (!name || !name.trim()) return;
  const cleanName = name.trim();
  const backupLists = [...(DASH_DATA.todo_lists || [])];
  const backupCurrent = CURRENT_TODO_LIST;
  DASH_DATA.todo_lists = [...new Set([...backupLists, cleanName])];
  CURRENT_TODO_LIST = cleanName;
  renderTodos();
  TODO_BUSY = true;
  setSync("同步分頁...");
  try {
    await _todoPost({ sub_action: "create_list", tag: cleanName });
    setSync("已同步");
  } catch (e) {
    DASH_DATA.todo_lists = backupLists;
    CURRENT_TODO_LIST = backupCurrent;
    renderTodos();
    setSync("同步失敗", false);
    alert("建立分頁失敗：" + e.message);
  } finally { TODO_BUSY = false; }
}

async function deleteTodoList() {
  if (TODO_BUSY) return;
  if (CURRENT_TODO_LIST === "一般") return alert("預設分頁「一般」不能刪除");
  if (!confirm("刪除分頁「" + CURRENT_TODO_LIST + "」？入面嘅事項會搬去「一般」，唔會唔見。")) return;
  TODO_BUSY = true;
  setSync("刪除分頁...");
  try {
    await _todoPost({ sub_action: "delete_list", tag: CURRENT_TODO_LIST });
    CURRENT_TODO_LIST = "一般";
    setSync("已同步");
    await loadDash(true);
  } catch (e) {
    setSync("刪除失敗", false);
    alert("刪除分頁失敗：" + e.message);
    await loadDash(true);
  } finally { TODO_BUSY = false; }
}

async function addTodo() {
  if (TODO_BUSY) return;
  const inputEl = document.getElementById("todoText");
  const text = inputEl.value.trim();
  if (!text) return alert("請輸入待辦內容");
  const targetList = CURRENT_TODO_LIST || "一般";
  const rawDate = document.getElementById("todoDue").value;
  const dueVal = rawDate ? (rawDate + " 09:00") : "";
  const priority = document.getElementById("todoPriority").value;
  const recur = document.getElementById("todoRecur").value;
  const tempId = "temp:" + Date.now();
  DASH_DATA.todos = [{ row_id: tempId, record_id: tempId, status_col: 3, text, due: dueVal, tag: targetList, created: nowLocalStr(), done: false, priority, recur }, ...(DASH_DATA.todos || [])];
  renderTodos();
  TODO_BUSY = true;
  setSync("同步中...");
  try {
    await _todoPost({ sub_action: "add", text, due: dueVal, tag: targetList, priority, recur, client_time: nowLocalStr() });
    inputEl.value = "";
    setSync("已同步");
    await loadDash(true);
  } catch (e) {
    DASH_DATA.todos = (DASH_DATA.todos || []).filter(x => x.row_id !== tempId);
    renderTodos();
    setSync("新增失敗", false);
    alert("新增失敗：" + e.message);
  } finally { TODO_BUSY = false; }
}

async function toggleTodo(rowId, done, statusCol) {
  if (TODO_BUSY) return;
  const target = (DASH_DATA.todos || []).find(x => x.row_id === rowId);
  if (!target || _todoIsTemp(target)) return;
  target.done = !done;
  renderTodos();
  TODO_BUSY = true;
  setSync("同步中...");
  try {
    await _todoPost({ sub_action: "toggle", row_id: rowId, record_id: target.record_id || "", done: !done });
    setSync("已同步");
    if (target.recur && target.recur !== "none" && !done) await loadDash(true);
  } catch (e) {
    target.done = done;
    renderTodos();
    setSync("更新失敗", false);
    alert("勾選失敗：" + e.message);
    await loadDash(true);
  } finally { TODO_BUSY = false; }
}

function openEditTodoModal(rowId) {
  const t = (DASH_DATA.todos || []).find(x => x.row_id === rowId);
  if (!t || _todoIsTemp(t)) return;
  document.getElementById("editTodoRowId").value = t.row_id;
  document.getElementById("editTodoRecordId").value = t.record_id || "";
  document.getElementById("editTodoText").value = t.text || "";
  document.getElementById("editTodoDue").value = formatLocalDue(t.due);
  document.getElementById("editTodoPriority").value = t.priority || "normal";
  document.getElementById("editTodoRecur").value = t.recur || "none";
  const lists = [...new Set(["一般", ...(DASH_DATA.todo_lists || []), ...(DASH_DATA.todos || []).map(x => x.tag || "一般")])];
  const sel = document.getElementById("editTodoTag");
  sel.innerHTML = lists.map(l => '<option value="' + escapeAttr(l) + '">' + escapeHtml(l) + '</option>').join("");
  sel.value = t.tag || "一般";
  document.getElementById("editTodoMask").classList.remove("hidden");
}

function closeEditTodoModal() {
  const m = document.getElementById("editTodoMask");
  if (m) m.classList.add("hidden");
}

async function saveEditedTodo() {
  if (TODO_BUSY) return;
  const rowId = document.getElementById("editTodoRowId").value;
  const recordId = document.getElementById("editTodoRecordId").value;
  const text = document.getElementById("editTodoText").value.trim();
  if (!text) return alert("待辦內容不能為空");
  const due = document.getElementById("editTodoDue").value.trim();
  const tag = document.getElementById("editTodoTag").value || "一般";
  const priority = document.getElementById("editTodoPriority").value;
  const recur = document.getElementById("editTodoRecur").value;
  const target = (DASH_DATA.todos || []).find(x => x.row_id === rowId);
  const backup = target ? { ...target } : null;
  if (target) { target.text = text; target.due = due; target.tag = tag; target.priority = priority; target.recur = recur; }
  renderTodos();
  TODO_BUSY = true;
  setSync("更新中...");
  try {
    await _todoPost({ sub_action: "edit", row_id: rowId, record_id: recordId, text, due, tag, priority, recur });
    closeEditTodoModal();
    setSync("已同步");
  } catch (e) {
    if (target && backup) Object.assign(target, backup);
    renderTodos();
    setSync("更新失敗", false);
    alert("更新失敗：" + e.message);
  } finally { TODO_BUSY = false; }
}

async function deleteTodoItem() {
  if (TODO_BUSY) return;
  if (!confirm("確定要永久刪除這項待辦？")) return;
  const rowId = document.getElementById("editTodoRowId").value;
  const recordId = document.getElementById("editTodoRecordId").value;
  const backup = [...(DASH_DATA.todos || [])];
  DASH_DATA.todos = backup.filter(x => x.row_id !== rowId);
  renderTodos();
  TODO_BUSY = true;
  setSync("刪除中...");
  try {
    await _todoPost({ sub_action: "delete", row_id: rowId, record_id: recordId });
    closeEditTodoModal();
    setSync("已同步");
    await loadDash(true);
  } catch (e) {
    DASH_DATA.todos = backup;
    renderTodos();
    setSync("刪除失敗", false);
    alert("刪除失敗：" + e.message);
  } finally { TODO_BUSY = false; }
}

function todoDragStart(ev, rowId) {
  TODO_DRAG_ID = rowId;
  if (ev.dataTransfer) { ev.dataTransfer.effectAllowed = "move"; ev.dataTransfer.setData("text/plain", rowId); }
}
function todoDragOver(ev) { ev.preventDefault(); if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move"; }

async function todoDrop(ev, targetRowId) {
  ev.preventDefault();
  const dragId = TODO_DRAG_ID;
  TODO_DRAG_ID = "";
  if (!dragId || dragId === targetRowId || TODO_BUSY) return;
  const visible = _visibleTodos();
  const from = visible.findIndex(x => x.row_id === dragId);
  const to = visible.findIndex(x => x.row_id === targetRowId);
  if (from < 0 || to < 0) return;
  if (visible.some(_todoIsTemp)) return alert("有事項尚未同步完成，請稍候再排序");
  const backup = (DASH_DATA.todos || []).map(t => ({ ...t }));
  const reordered = [...visible];
  const moved = reordered.splice(from, 1)[0];
  reordered.splice(to, 0, moved);
  reordered.forEach((t, i) => { t.sort_order = i * 10; });
  renderTodos();
  TODO_BUSY = true;
  setSync("儲存排序...");
  try {
    await _todoPost({ sub_action: "reorder", ordered_record_ids: reordered.map(t => t.record_id).filter(Boolean) });
    setSync("已同步");
  } catch (e) {
    DASH_DATA.todos = backup;
    renderTodos();
    setSync("排序失敗", false);
    alert("排序儲存失敗：" + e.message);
    await loadDash(true);
  } finally { TODO_BUSY = false; }
}

function _visibleTodos() {
  const showArchived = document.getElementById("todoShowArchived") && document.getElementById("todoShowArchived").checked;
  const showDone = document.getElementById("todoShowDone") && document.getElementById("todoShowDone").checked;
  return (DASH_DATA.todos || [])
    .filter(t => (t.tag || "一般") === CURRENT_TODO_LIST
      && (t.archived ? showArchived : (showDone || !t.done)))
    .sort((a, b) => {
      const doneDiff = Number(Boolean(a.done)) - Number(Boolean(b.done));
      if (doneDiff) return doneDiff;
      const sa = (a.sort_order == null ? null : Number(a.sort_order));
      const sb = (b.sort_order == null ? null : Number(b.sort_order));
      if (sa != null && sb != null) return sa - sb;
      if (sa != null) return -1;
      if (sb != null) return 1;
      return 0;
    });
}

function renderTodos() {
  const tabEl = document.getElementById("todoListTabs");
  const listEl = document.getElementById("todoList");
  if (!tabEl || !listEl) return;
  const allTodos = DASH_DATA.todos || [];
  const lists = [...new Set(["一般", ...(DASH_DATA.todo_lists || []), ...allTodos.map(t => t.tag || "一般")])];
  if (!lists.includes(CURRENT_TODO_LIST)) CURRENT_TODO_LIST = lists[0] || "一般";
  tabEl.innerHTML = lists.map(l => {
    const act = CURRENT_TODO_LIST === l ? " active" : "";
    return '<button type="button" class="pill' + act + '" onclick="selectTodoList(' + _jsArg(l) + ')">' + escapeHtml(l) + '</button>';
  }).join("");
  const titleEl = document.getElementById("todoCurrentTitle");
  if (titleEl) titleEl.textContent = "📌 " + CURRENT_TODO_LIST;
  const archivedCount = allTodos.filter(t => t.archived).length;
  const archEl = document.getElementById("todoArchivedCount");
  if (archEl) archEl.textContent = archivedCount ? "(" + archivedCount + ")" : "";
  const doneCount = allTodos.filter(t => (t.tag || "一般") === CURRENT_TODO_LIST && t.done && !t.archived).length;
  const doneEl = document.getElementById("todoDoneCount");
  if (doneEl) doneEl.textContent = doneCount ? "(" + doneCount + ")" : "";
  const filtered = _visibleTodos();
  document.getElementById("todoCount").textContent = filtered.length + " 項";
  if (!filtered.length) {
    listEl.innerHTML = '<div class="muted">' + (doneCount
      ? "冇未完成事項 🎉（已完成 " + doneCount + " 項，剔「已完成」睇返）"
      : "此分頁暫無待辦事項") + '</div>';
    return;
  }
  const today = _todayLocalStr();
  const prioBadge = { high: '<span class="badge" style="background:#fee2e2;color:#b91c1c;">🔴 高</span> ', normal: "", low: '<span class="badge">⚪ 低</span> ' };
  const recurLabel = { daily: "每日", weekly: "每週", monthly: "每月" };
  listEl.innerHTML = filtered.map(t => {
    const isDone = Boolean(t.done);
    const isTemp = _todoIsTemp(t);
    const dueDisp = formatLocalDue(t.due);
    const dueDate = dueDisp ? dueDisp.slice(0, 10) : "";
    const overdue = !isDone && dueDate && dueDate < today;
    const dis = isTemp ? " disabled" : "";
    return '<div class="list-item" draggable="' + (!isTemp && !t.archived) + '"'
      + ' ondragstart="todoDragStart(event,' + _jsArg(t.row_id) + ')" ondragover="todoDragOver(event)" ondrop="todoDrop(event,' + _jsArg(t.row_id) + ')"'
      + (overdue ? ' style="border-left:3px solid var(--danger);background:rgba(220,38,38,0.06);"' : "")
      + (isTemp ? ' style="opacity:0.6;"' : "") + '>'
      + '<div style="flex:1;min-width:0;' + (isDone ? "text-decoration:line-through;opacity:0.55;" : "") + '">'
      + '<div style="font-weight:600;font-size:14px;">' + (prioBadge[t.priority] || "") + escapeHtml(t.text || "")
      + (t.archived ? ' <span class="badge">已封存</span>' : "")
      + (isTemp ? ' <span class="badge">同步中…</span>' : "") + '</div>'
      + '<div class="muted">' + (dueDisp ? "📅 " + escapeHtml(dueDisp) : "")
      + (overdue ? ' <span style="color:var(--danger);font-weight:700;">逾期</span>' : "")
      + (t.recur && t.recur !== "none" ? " 🔁 " + escapeHtml(recurLabel[t.recur] || t.recur) : "")
      + '</div></div>'
      + '<div style="display:flex;gap:5px;align-items:center;">'
      + '<button class="icon-btn" style="padding:4px 7px;"' + dis + ' onclick="openEditTodoModal(' + _jsArg(t.row_id) + ')">✏️</button>'
      + '<button class="btn btn-sub btn-sm"' + dis + ' onclick="toggleTodo(' + _jsArg(t.row_id) + ', ' + isDone + ', ' + Number(t.status_col || 3) + ')">' + (isDone ? "↩️" : "✅") + '</button>'
      + '</div></div>';
  }).join("");
}
'''
