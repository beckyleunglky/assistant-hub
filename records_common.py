# records_common.py — shared record engine for Genie and Ops.
#
# Both systems keep separate blueprints, PINs, GAS clients and sheets; this
# module holds the record building + /api/record route logic they used to
# duplicate, parameterised by a per-system config dict:
#   {system, gas, specs (category -> sheet/label/field mapping builders),
#    pin_guard, inventory_sub_col, crosspost (Genie only) or None}
#
# Assumptions (GAS protocol, no GAS source available):
# - gas.read_sheet(name) -> rows, row 0 = headers;
#   gas.read_sheet_result(name) -> {ok, rows, error};
#   gas.post_json({sheet, action: append, rows}) /
#   {sheet, action: update, row_index, row} / {sheet, action: delete,
#   row_index} -> dict, success only when result["ok"] is truthy.
# - Appending one extra tail cell (the record_id) beyond the known core
#   columns is tolerated by the sheets; the ID is found again by scanning
#   the row for the exact token, so no header change is required.
import datetime
import hashlib
import json
import re
import threading
import time

from flask import jsonify, request

from hub_common import (
    PinGuard, find_row_by_record_id, gas_ok, new_record_id, parse_row_ref,
    resolve_row_index, row_record_id, validate_delete,
)
from hub_config import canonical_category, is_prepaid_category, load_config, normalize_category
from inventory_module import (
    barcode_token, calc_next_inventory_rows, clean_barcode, inventory_key,
    recompute_inventory_updates,
)
from record_module import calc_qty_unit_total, is_amount_category, is_inventory_category
from shared_core import get_hk_date_str, get_hk_time_str

MAX_ITEMS = 50
MAX_TEXT_CHARS = 4000
MAX_FIELD_CHARS = 500
MAX_IMAGE_B64_CHARS = 8_000_000  # ~8MB of base64 text
IMAGE_MIME_ALLOWLIST = {"image/jpeg", "image/png", "image/webp"}
BACKFILL_CAP_PER_LOAD = 50
GENERIC_ERROR = "處理失敗，請稍後再試"
SAVE_ERROR = "儲存失敗，請稍後再試"


# ------------------------------------------------------------------- helpers
def require_pin(pin_guard):
    """Return an error response, or None when the PIN check passes.
    PinGuard is fail-closed: 503 unset, 429 lockout, 401 wrong PIN;
    query-string PINs are not accepted."""
    ok, status, err = pin_guard.check(request)
    if ok:
        return None
    return jsonify({"ok": False, "error": err}), status


def _s(value):
    return str(value or "").strip()

def _date_str(value):
    """Sheet date -> YYYY-MM-DD in Hong Kong time.

    GAS serialises a date cell as a timezone-bearing instant, e.g. a
    2026-12-28 cell arrives as 2026-12-27T16:00:00.000Z (midnight HK).
    Taking the first 10 chars would show the previous day, so instants
    are converted to Asia/Hong_Kong first; bare dates pass through.
    """
    raw = _s(value).strip()
    if re.search(r"[T ]\d{2}:\d{2}", raw) and re.search(r"(Z|[+-]\d{2}:?\d{2})$", raw, re.I):
        try:
            dt = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00").replace("z", "+00:00"))
            if dt.tzinfo is not None:
                hk = datetime.timezone(datetime.timedelta(hours=8))
                return dt.astimezone(hk).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return raw[:10]



def _safe_num(val, default=0):
    if val in (None, "") or isinstance(val, bool):
        return default
    try:
        f = float(str(val).replace("$", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return default
    if f != f or f in (float("inf"), float("-inf")):
        return default
    return int(f) if f.is_integer() else round(f, 2)


def clean_time_str(val):
    s = str(val or "").strip()
    m_utc = re.search(r"T(\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?Z$", s)
    if m_utc:
        return f"{(int(m_utc.group(1)) + 8) % 24:02d}:{m_utc.group(2)}"
    m = re.search(r"T(\d{2}:\d{2})", s)
    if m:
        return m.group(1)
    m2 = re.search(r"(\d{1,2}:\d{2})", s)
    return m2.group(1).zfill(5) if m2 else ""


def rows_to_dicts(values, sheet_name):
    if not values or not isinstance(values, list) or len(values) < 2:
        return []
    headers = [str(h).strip() for h in values[0]]
    items = []
    for idx, row in enumerate(values[1:], start=2):
        if not isinstance(row, (list, tuple)):
            continue
        row_obj = {"row_id": f"{sheet_name}:{idx}", "_row_index": idx,
                   "_sheet": sheet_name, "_raw": list(row)}
        for col_i, h in enumerate(headers):
            row_obj[h] = row[col_i] if col_i < len(row) else ""
        items.append(row_obj)
    return items


def _field_lengths_ok(mapping):
    return all(not isinstance(v, str) or len(v) <= MAX_FIELD_CHARS
               for v in mapping.values())


def validate_parse_body(body):
    """Return (error_dict, status) or (None, None)."""
    if not isinstance(body, dict):
        return {"ok": False, "error": "輸入格式不正確"}, 400
    text = body.get("text", "")
    if not isinstance(text, str) or len(text) > MAX_TEXT_CHARS:
        return {"ok": False, "error": "輸入內容過長"}, 400
    image_b64 = body.get("image_b64") or ""
    if not isinstance(image_b64, str) or len(image_b64) > MAX_IMAGE_B64_CHARS:
        return {"ok": False, "error": "圖片過大"}, 400
    mime = _s(body.get("image_mime") or "image/jpeg").lower()
    if image_b64.startswith("data:"):
        mime = image_b64[5:].split(";", 1)[0].strip().lower() or mime
    if image_b64 and mime not in IMAGE_MIME_ALLOWLIST:
        return {"ok": False, "error": "圖片格式不支援"}, 400
    return None, None


def _load_cfg(cfg):
    if cfg.get("config") is not None:
        return cfg["config"]
    try:
        return load_config(cfg["gas"])
    except Exception:
        return load_config(None)


def make_system_config(system, gas, specs, pin_env_var, inventory_sub_col,
                       crosspost_gas=None):
    cfg = {
        "system": system,
        "gas": gas,
        "specs": specs,
        "pin_guard": PinGuard(pin_env_var),
        "inventory_sub_col": inventory_sub_col,
        "allowed_sheets": [spec["sheet"] for spec in specs.values()],
        "spec_by_sheet": {spec["sheet"]: (cat, spec) for cat, spec in specs.items()},
        "crosspost": None,
        "config": None,
    }
    if crosspost_gas is not None:
        cfg["crosspost"] = {"gas": crosspost_gas, "source_category": "accounting"}
    return cfg


def _spec_for_category(cfg, category):
    norm = normalize_category(category)
    for cat, spec in cfg["specs"].items():
        if norm == normalize_category(cat) or norm in {
                normalize_category(a) for a in spec.get("aliases", ())}:
            return cat, spec
    return None, None


# ------------------------------------------------------- per-category specs
# Each spec: sheet, label, aliases, and three field-mapping builders:
#   record(row_dict) -> dash record fields or None to skip the row
#   add_row(item, ctx) -> core cells (inventory: pending-entry dict)
#   edit_row(fields) -> core cells
# ctx: {default_date, now_time}. Core cells exclude the tail record_id,
# which the engine appends/preserves.

def _genie_accounting_record(r):
    if not r.get("項目") and not r.get("日期"):
        return None
    d, cat, item = _date_str(r.get("日期")), _s(r.get("消費類別")), _s(r.get("項目"))
    qty = r.get("數量") if r.get("數量") != "" else 1
    unit_p = r.get("單價") if r.get("單價") != "" else 0
    tot = r.get("總金額") if r.get("總金額") != "" else unit_p
    pay = _s(r.get("付款方式"))
    return {"date": d, "item": item, "amount": tot, "sub_cat": cat,
            "note": f"數量:{qty}" + (f" · {pay}" if pay else ""),
            "fields": {"date": d, "sub_cat": cat, "item": item, "qty": qty,
                       "unit_price": unit_p, "amount": tot, "payment": pay}}


def _genie_accounting_add(it, ctx):
    q, u, a = calc_qty_unit_total(it.get("qty", 1), it.get("unit_price", 0), it.get("amount", 0))
    # Trailing 0 preserves the pre-existing 8th accounting column.
    return [_s(it.get("date")) or ctx["default_date"], _s(it.get("sub_cat")) or "食",
            _s(it.get("item")), q, u, a, _s(it.get("note")) or "八達通", 0]


def _genie_accounting_edit(f):
    q, u, a = calc_qty_unit_total(f.get("qty", 1), f.get("unit_price", 0), f.get("amount", 0))
    return [_s(f.get("date")), _s(f.get("sub_cat")), _s(f.get("item")), q, u, a,
            _s(f.get("payment"))]


def _genie_intake_record(r):
    if not r.get("進食物"):
        return None
    d, t, food = _date_str(r.get("日期")), clean_time_str(r.get("時間")), _s(r.get("進食物"))
    qty, unit = _s(r.get("份量")), _s(r.get("單位"))
    return {"date": d, "item": food, "amount": 0, "sub_cat": t,
            "note": f"{qty}{unit}".strip(),
            "fields": {"date": d, "time": t, "item": food, "qty": qty, "unit": unit}}


def _genie_intake_add(it, ctx):
    qty = it.get("qty") if it.get("qty") not in (None, "") else 1
    unit = _s(it.get("unit")) or _s(it.get("note")) or "份"
    return [_s(it.get("date")) or ctx["default_date"], ctx["now_time"],
            _s(it.get("item")), qty, unit]


def _genie_intake_edit(f):
    return [_s(f.get("date")), _s(f.get("time")), _s(f.get("item")),
            f.get("qty", 1), _s(f.get("unit")) or "份"]


def _genie_inventory_record(r):
    if not r.get("項目"):
        return None
    d, item, brand = _date_str(r.get("日期")), _s(r.get("項目")), _s(r.get("牌子"))
    delta = r.get("出入庫數量") if r.get("出入庫數量") != "" else 0
    unit, rem = _s(r.get("單位")), (r.get("剩餘") if r.get("剩餘") != "" else "")
    return {"date": d, "item": item, "amount": 0, "sub_cat": brand or "庫存",
            "note": f"{delta}{unit}" + (f" (剩:{rem}{unit})" if rem != "" else ""),
            "fields": {"date": d, "item": item, "brand": brand, "qty": delta,
                       "unit": unit, "remain": rem}}


def _genie_inventory_add(it, ctx):
    qty = it.get("qty") if it.get("qty") is not None else (it.get("amount") or 1)
    return {"date": _s(it.get("date")) or ctx["default_date"], "item": _s(it.get("item")),
            "sub": _s(it.get("sub_cat")), "delta": qty, "unit": _s(it.get("note")) or "件",
            "barcode": clean_barcode(it.get("barcode")),
            "barcode_category": _s(it.get("barcode_category"))[:60]}


def _genie_inventory_edit(f):
    return [_s(f.get("date")), _s(f.get("item")), _s(f.get("brand")),
            f.get("qty", 0), _s(f.get("unit")), f.get("remain", "")]


def _genie_health_record(r):
    if not r.get("項目"):
        return None
    d, cat, item, val = _date_str(r.get("日期")), _s(r.get("類別")), _s(r.get("項目")), _s(r.get("數值"))
    return {"date": d, "item": f"{item}: {val}", "amount": 0, "sub_cat": cat, "note": "",
            "fields": {"date": d, "sub_cat": cat, "item": item, "value": val}}


def _genie_health_add(it, ctx):
    val = _s(it.get("note")) or _s(it.get("amount"))
    return [_s(it.get("date")) or ctx["default_date"],
            _s(it.get("sub_cat")) or "Body Measurement", _s(it.get("item")), val]


def _genie_health_edit(f):
    return [_s(f.get("date")), _s(f.get("sub_cat")), _s(f.get("item")), _s(f.get("value"))]


def _genie_skincare_record(r):
    if not r.get("使用產品") and not r.get("使用儀器mode"):
        return None
    d, ampm = _date_str(r.get("日期")), _s(r.get("早/晚"))
    prod, mode, cond = _s(r.get("使用產品")), _s(r.get("使用儀器mode")), _s(r.get("皮膚狀況"))
    return {"date": d, "item": prod or mode, "amount": 0, "sub_cat": ampm, "note": cond,
            "fields": {"date": d, "ampm": ampm, "product": prod, "mode": mode,
                       "condition": cond}}


def _genie_skincare_add(it, ctx):
    return [_s(it.get("date")) or ctx["default_date"], _s(it.get("sub_cat")) or "晚",
            _s(it.get("item")), "", _s(it.get("note"))]


def _genie_skincare_edit(f):
    return [_s(f.get("date")), _s(f.get("ampm")), _s(f.get("product")),
            _s(f.get("mode")), _s(f.get("condition"))]


GENIE_SPECS = {
    "accounting": {"sheet": "accounting", "label": "💰 記帳",
                   "record": _genie_accounting_record, "add_row": _genie_accounting_add,
                   "edit_row": _genie_accounting_edit},
    "intake": {"sheet": "intake", "label": "🍽️ 飲食", "aliases": ("diet",),
               "record": _genie_intake_record, "add_row": _genie_intake_add,
               "edit_row": _genie_intake_edit},
    "inventory": {"sheet": "Inventory", "label": "📦 庫存", "inventory": True,
                  "record": _genie_inventory_record, "add_row": _genie_inventory_add,
                  "edit_row": _genie_inventory_edit},
    "health": {"sheet": "medical record", "label": "❤️ 健康", "aliases": ("medical",),
               "record": _genie_health_record, "add_row": _genie_health_add,
               "edit_row": _genie_health_edit},
    "skincare": {"sheet": "skincare", "label": "✨ 護膚",
                 "record": _genie_skincare_record, "add_row": _genie_skincare_add,
                 "edit_row": _genie_skincare_edit},
}


def _ops_maintenance_record(r):
    if not r.get("項目") and not r.get("日期"):
        return None
    d, dept, item = _date_str(r.get("日期")), _s(r.get("維修部門")), _s(r.get("項目"))
    loc, fee, person = _s(r.get("位置")), _safe_num(r.get("費用"), 0), _s(r.get("維修人"))
    note = " · ".join(p for p in [loc, f"師傅:{person}" if person else ""] if p)
    return {"date": d, "item": item, "amount": fee, "sub_cat": dept, "note": note,
            "fields": {"date": d, "dept": dept, "item": item, "location": loc,
                       "amount": fee, "person": person}}


def _ops_maintenance_add(it, ctx):
    return [_s(it.get("date")) or ctx["default_date"], _s(it.get("dept")) or "公司",
            _s(it.get("item")), _s(it.get("location")), it.get("amount") or 0,
            _s(it.get("person"))]


def _ops_maintenance_edit(f):
    return [_s(f.get("date")), _s(f.get("dept")), _s(f.get("item")),
            _s(f.get("location")), f.get("amount", 0), _s(f.get("person"))]


def _ops_purchasing_record(r):
    if not r.get("項目") and not r.get("日期"):
        return None
    d, dept, item = _date_str(r.get("日期")), _s(r.get("部門")), _s(r.get("項目"))
    qty, unit_p = _safe_num(r.get("數量"), 1), _safe_num(r.get("單價"), 0)
    tot = _safe_num(r.get("總金額"), unit_p)
    return {"date": d, "item": item, "amount": tot, "sub_cat": dept,
            "note": f"數量:{qty} · 單價:${unit_p}",
            "fields": {"date": d, "dept": dept, "item": item, "qty": qty,
                       "unit_price": unit_p, "amount": tot}}


def _ops_purchasing_add(it, ctx):
    q, u, a = calc_qty_unit_total(it.get("qty", 1), it.get("unit_price", 0), it.get("amount", 0))
    return [_s(it.get("date")) or ctx["default_date"], _s(it.get("dept")) or "公司",
            _s(it.get("item")), q, u, a]


def _ops_purchasing_edit(f):
    q, u, a = calc_qty_unit_total(f.get("qty", 1), f.get("unit_price", 0), f.get("amount", 0))
    return [_s(f.get("date")), _s(f.get("dept")), _s(f.get("item")), q, u, a]


def _ops_inventory_record(r):
    if not r.get("項目"):
        return None
    d, item = _date_str(r.get("日期")), _s(r.get("項目"))
    loc = _s(r.get("位置(選填)") or r.get("位置"))
    qty, unit = _safe_num(r.get("數量"), 0), _s(r.get("單位"))
    tot = r.get("總數") if r.get("總數") != "" else ""
    return {"date": d, "item": item, "amount": 0, "sub_cat": loc or "庫存",
            "note": f"{qty}{unit}" + (f" (總數:{tot}{unit})" if tot != "" else ""),
            "fields": {"date": d, "item": item, "location": loc, "qty": qty,
                       "unit": unit, "total": tot}}


def _ops_inventory_add(it, ctx):
    qty = it.get("qty") if it.get("qty") not in (None, "") else 1
    return {"date": _s(it.get("date")) or ctx["default_date"], "item": _s(it.get("item")),
            "sub": _s(it.get("location")), "delta": qty, "unit": _s(it.get("unit")) or "個"}


def _ops_inventory_edit(f):
    return [_s(f.get("date")), _s(f.get("item")), _s(f.get("location")),
            f.get("qty", 0), _s(f.get("unit")), f.get("total", "")]


OPS_SPECS = {
    "maintenance": {"sheet": "Maintenance", "label": "🔧 維修",
                    "record": _ops_maintenance_record, "add_row": _ops_maintenance_add,
                    "edit_row": _ops_maintenance_edit},
    "purchasing": {"sheet": "Purchasing", "label": "🛒 採購",
                   "record": _ops_purchasing_record, "add_row": _ops_purchasing_add,
                   "edit_row": _ops_purchasing_edit},
    "inventory": {"sheet": "Inventory", "label": "📦 庫存", "inventory": True,
                  "record": _ops_inventory_record, "add_row": _ops_inventory_add,
                  "edit_row": _ops_inventory_edit},
}


# ------------------------------------------------------------- dash records
def build_records(sheets, cfg):
    records = []
    seen_record_ids = set()
    for cat, spec in cfg["specs"].items():
        for r in reversed(rows_to_dicts(sheets.get(spec["sheet"], []), spec["sheet"])):
            built = spec["record"](r)
            if built is None:
                continue
            rid = row_record_id(r["_raw"])
            # Same record_id twice = the same record duplicated in the
            # sheet (e.g. a double-append); show it once. Rows without
            # an ID, or with different IDs, are never merged — two
            # identical purchases stay two records.
            if rid:
                if rid in seen_record_ids:
                    continue
                seen_record_ids.add(rid)
            built.update({
                "row_id": r["row_id"],
                "record_id": rid,
                "category": cat,
                "cat_label": spec["label"],
            })
            records.append(built)
    records.sort(key=lambda x: str(x.get("date") or ""), reverse=True)
    return records


_ID_HEADER_NAMES = {"record_id", "id", "編號"}


def _ensure_record_id(row, headers=None, record_id=None):
    """Return (row_with_id, record_id). Existing ID tokens are preserved;
    a missing ID is appended as a tail cell (padded past the header width
    first, or placed in a trailing ID header column when one exists)."""
    row = list(row)
    existing = row_record_id(row)
    if existing:
        return row, existing
    rid = record_id or new_record_id()
    headers = [str(h).strip() for h in (headers or [])]
    if headers and normalize_category(headers[-1]) in _ID_HEADER_NAMES:
        while len(row) < len(headers) - 1:
            row.append("")
        if len(row) == len(headers) - 1:
            row.append(rid)
        elif not _s(row[len(headers) - 1]):
            row[len(headers) - 1] = rid
        else:
            row.append(rid)
    else:
        while len(row) < len(headers):
            row.append("")
        row.append(rid)
    return row, rid


def backfill_record_ids(sheets, cfg, cap=BACKFILL_CAP_PER_LOAD):
    """Best-effort legacy backfill on dash load: rows in record sheets
    without an ID get one via an update that preserves every existing
    cell and appends the ID at the tail. Capped per load; any failure is
    ignored silently so the dash never breaks because of backfill.
    Mutates `sheets` in place for successfully updated rows only."""
    done = 0
    for spec in cfg["specs"].values():
        if done >= cap:
            break
        sheet = spec["sheet"]
        values = sheets.get(sheet) or []
        if not isinstance(values, list) or len(values) < 2:
            continue
        headers = values[0]
        for idx in range(2, len(values) + 1):
            if done >= cap:
                break
            row = values[idx - 1]
            if not isinstance(row, (list, tuple)):
                continue
            if not any(_s(c) for c in row) or row_record_id(row):
                continue
            new_row, _rid = _ensure_record_id(row, headers)
            try:
                res = cfg["gas"].post_json({
                    "sheet": sheet, "action": "update",
                    "row_index": idx, "row": new_row})
            except Exception:
                continue
            if gas_ok(res):
                sheets[sheet] = list(values)
                sheets[sheet][idx - 1] = new_row
                values = sheets[sheet]
                done += 1
    return done


# ---------------------------------------------------------------- cross-post
# Genie accounting rows whose canonical sub_cat is a prepaid category
# (hub_config prepaid_categories) mirror into Ops Purchasing with the SAME
# record_id tail cell. Field mapping (Purchasing columns inferred from
# ops_app: [日期, 部門, 項目, 數量, 單價, 總金額]):
#   date -> 日期, canonical sub_cat (e.g. 公司預付) -> 部門 so cross-posted
#   rows are identifiable in Ops, item -> 項目, qty -> 數量,
#   unit_price -> 單價, amount -> 總金額. Payment has no Purchasing column
#   and is not copied. Only Purchasing rows carrying the matching
#   record_id are ever updated/deleted.
def _crosspost_target_sheet(cfg, hub_cfg):
    return _s((hub_cfg or {}).get("crosspost_target_sheet")) or "Purchasing"


def _accounting_core(date, sub_cat, item, qty, unit_price, amount, payment=""):
    q, u, a = calc_qty_unit_total(qty, unit_price, amount)
    return {"date": _s(date), "sub_cat": _s(sub_cat), "item": _s(item),
            "qty": q, "unit_price": u, "amount": a, "payment": _s(payment)}


def _core_from_item(it, default_date):
    return _accounting_core(_s(it.get("date")) or default_date, it.get("sub_cat"),
                            it.get("item"), it.get("qty", 1),
                            it.get("unit_price", 0), it.get("amount", 0),
                            it.get("note"))


def _core_from_fields(f):
    return _accounting_core(f.get("date"), f.get("sub_cat"), f.get("item"),
                            f.get("qty", 1), f.get("unit_price", 0),
                            f.get("amount", 0), f.get("payment"))


def _core_from_sheet_row(values, row_index):
    headers = [str(h).strip() for h in (values[0] if values else [])]
    row = list(values[row_index - 1])

    def cell(name, pos):
        if name in headers:
            i = headers.index(name)
            return row[i] if i < len(row) else ""
        return row[pos] if pos < len(row) else ""

    return _accounting_core(cell("日期", 0), cell("消費類別", 1), cell("項目", 2),
                            cell("數量", 3) or 1, cell("單價", 4) or 0,
                            cell("總金額", 5) or 0, cell("付款方式", 6))


def _purchasing_cells(core, hub_cfg):
    dept = canonical_category(core["sub_cat"], hub_cfg) or "公司預付"
    return [core["date"], dept, core["item"], core["qty"],
            core["unit_price"], core["amount"]]


def _read_sheet_fresh(gas, sheet):
    try:
        result = gas.read_sheet_result(sheet, use_cache=False)
    except TypeError:
        result = gas.read_sheet_result(sheet)
    except Exception:
        return None
    if not isinstance(result, dict) or not result.get("ok"):
        return None
    rows = result.get("rows")
    return rows if isinstance(rows, list) else None


def _crosspost_upsert(cfg, hub_cfg, core, record_id):
    """Create or update the linked Purchasing row (dedupe by record_id).
    Returns {ok, ...}; never touches rows without the matching ID."""
    gas = cfg["crosspost"]["gas"]
    sheet = _crosspost_target_sheet(cfg, hub_cfg)
    values = _read_sheet_fresh(gas, sheet)
    if values is None:
        return {"ok": False, "record_id": record_id, "error": "同步到 Ops 失敗，請稍後重試"}
    cells = _purchasing_cells(core, hub_cfg)
    existing_idx = find_row_by_record_id(values, record_id)
    try:
        if existing_idx:
            row = list(values[existing_idx - 1])
            while len(row) < len(cells):
                row.append("")
            row[:len(cells)] = cells
            row, _ = _ensure_record_id(row, values[0] if values else [], record_id)
            res = gas.post_json({"sheet": sheet, "action": "update",
                                 "row_index": existing_idx, "row": row})
        else:
            res = gas.post_json({"sheet": sheet, "action": "append",
                                 "rows": [cells + [record_id]]})
    except Exception:
        return {"ok": False, "record_id": record_id, "error": "同步到 Ops 失敗，請稍後重試"}
    if not gas_ok(res):
        return {"ok": False, "record_id": record_id, "error": "同步到 Ops 失敗，請稍後重試"}
    return {"ok": True, "record_id": record_id}


def _crosspost_delete_linked(cfg, hub_cfg, record_id):
    """Delete only the Purchasing row carrying record_id. Missing linked
    row counts as already synced (ok)."""
    gas = cfg["crosspost"]["gas"]
    sheet = _crosspost_target_sheet(cfg, hub_cfg)
    values = _read_sheet_fresh(gas, sheet)
    if values is None:
        return {"ok": False, "record_id": record_id, "error": "同步到 Ops 失敗，請稍後重試"}
    idx = find_row_by_record_id(values, record_id)
    if not idx:
        return {"ok": True, "record_id": record_id, "skipped": True}
    err = validate_delete(sheet, idx, [sheet], len(values))
    if err:
        return {"ok": False, "record_id": record_id, "error": "同步到 Ops 失敗，請稍後重試"}
    try:
        res = gas.post_json({"sheet": sheet, "action": "delete", "row_index": idx})
    except Exception:
        return {"ok": False, "record_id": record_id, "error": "同步到 Ops 失敗，請稍後重試"}
    if not gas_ok(res):
        return {"ok": False, "record_id": record_id, "error": "同步到 Ops 失敗，請稍後重試"}
    return {"ok": True, "record_id": record_id}


def _linked_exists(cfg, hub_cfg, record_id):
    if not record_id:
        return False
    sheet = _crosspost_target_sheet(cfg, hub_cfg)
    values = _read_sheet_fresh(cfg["crosspost"]["gas"], sheet)
    return bool(values) and find_row_by_record_id(values, record_id) is not None


def flag_crosspost_status(records, cfg):
    """On Genie dash: mark prepaid accounting records crosspost_ok=False
    when no Purchasing row carries their record_id (frontend then shows
    an unsynced warning + retry). Best-effort: if Ops cannot be read,
    records are left unflagged rather than falsely warned."""
    if not cfg.get("crosspost"):
        return records
    hub_cfg = _load_cfg(cfg)
    prepaid = [r for r in records
               if r.get("category") == cfg["crosspost"]["source_category"]
               and is_prepaid_category(r.get("sub_cat"), hub_cfg)]
    if not prepaid:
        return records
    sheet = _crosspost_target_sheet(cfg, hub_cfg)
    values = _read_sheet_fresh(cfg["crosspost"]["gas"], sheet)
    if values is None:
        return records
    known_ids = {_s(cell) for row in values[1:] if isinstance(row, (list, tuple))
                 for cell in row}
    for r in prepaid:
        r["crosspost_ok"] = bool(r.get("record_id")) and r["record_id"] in known_ids
    return records


# ------------------------------------------------------------ record actions
def _post(gas, payload):
    try:
        return gas.post_json(payload)
    except Exception:
        return {"ok": False}


def _recompute_inventory(cfg, spec, affected_keys):
    """Recompute stored remain cells for affected inventory items after
    edit/delete. Best-effort: failures never fail the main operation."""
    try:
        values = _read_sheet_fresh(cfg["gas"], spec["sheet"])
        if values is None:
            return False
        updates = recompute_inventory_updates(
            values, sub_col_name=cfg["inventory_sub_col"],
            affected_keys=affected_keys or None)
        ok = True
        for row_index, new_row in updates:
            res = _post(cfg["gas"], {"sheet": spec["sheet"], "action": "update",
                                     "row_index": row_index, "row": new_row})
            ok = ok and gas_ok(res)
        return ok
    except Exception:
        return False


def _inventory_key_from_cells(cfg, spec, cells):
    # Inventory core cells: [date, item, sub, delta, unit, remain/total]
    if not cells or len(cells) < 3:
        return None
    return inventory_key(cells[1], cells[2])


# ------------------------------------------------------- add idempotency
# A double-tap on 確認寫入 (or a retry after a slow/timed-out save that
# actually landed) used to append the whole batch twice: the button had
# no lock and every POST minted fresh record_ids. The frontend now sends
# a client_request_id that is stable for one preview (reused on retry,
# regenerated when the preview text changes); a repeat of the same ID
# returns the first result instead of appending again. As a fallback for
# older cached frontends, an identical items payload from the same system
# within a few seconds is also treated as the same submission. Only
# results that saved something are remembered, so a genuine total failure
# can still be retried immediately. In-process only: with multiple
# workers the client-side button lock is the primary guard.
_ADD_LOCK = threading.Lock()
_ADD_SEEN = {}  # key -> (monotonic_ts, result_dict, status)
_REQUEST_ID_TTL = 600        # seconds a client_request_id is remembered
_FINGERPRINT_WINDOW = 20     # seconds for identical-payload fallback
_ADD_SEEN_CAP = 200


def _add_dedupe_keys(cfg, body):
    keys = []
    req_id = _s(body.get("client_request_id"))
    if req_id and len(req_id) <= 80:
        keys.append(("req", cfg.get("system", ""), req_id))
    items = body.get("items")
    if items is None and (body.get("item") or body.get("category")):
        items = [body]
    if isinstance(items, list) and items:
        try:
            blob = json.dumps(items, sort_keys=True, ensure_ascii=False,
                              default=str)
        except Exception:
            blob = ""
        if blob:
            keys.append(("fp", cfg.get("system", ""),
                         hashlib.sha256(blob.encode("utf-8")).hexdigest()))
    return keys


def _handle_add_idempotent(cfg, body):
    keys = _add_dedupe_keys(cfg, body)
    # Serialise adds: low volume, and it closes the concurrent
    # double-submit race within one worker.
    with _ADD_LOCK:
        now = time.monotonic()
        for key in keys:
            hit = _ADD_SEEN.get(key)
            if not hit:
                continue
            ts, result, status = hit
            ttl = _REQUEST_ID_TTL if key[0] == "req" else _FINGERPRINT_WINDOW
            if now - ts <= ttl:
                out = dict(result)
                out["duplicate"] = True
                return out, status
            del _ADD_SEEN[key]
        out, status = _handle_add(cfg, body)
        if out.get("saved_count"):
            for key in keys:
                _ADD_SEEN[key] = (now, dict(out), status)
            if len(_ADD_SEEN) > _ADD_SEEN_CAP:
                for old in sorted(_ADD_SEEN, key=lambda k: _ADD_SEEN[k][0])[:50]:
                    del _ADD_SEEN[old]
        return out, status


def _handle_add(cfg, body):
    items = body.get("items")
    if items is None and (body.get("item") or body.get("category")):
        items = [body]
    if not isinstance(items, list) or not items:
        return {"ok": False, "error": "沒有可儲存的紀錄"}, 400
    if len(items) > MAX_ITEMS:
        return {"ok": False, "error": "一次最多儲存 50 筆"}, 400

    hub_cfg = _load_cfg(cfg)
    ctx = {"default_date": _s(body.get("client_date")) or get_hk_date_str(),
           "now_time": _s(body.get("client_time")) or get_hk_time_str()}

    # Validate everything before appending anything: unknown category or
    # malformed item rejects the whole request (no silent defaults).
    prepared = []
    for it in items:
        if not isinstance(it, dict) or not _field_lengths_ok(it):
            return {"ok": False, "error": "輸入格式不正確"}, 400
        cat, spec = _spec_for_category(cfg, it.get("category"))
        if spec is None:
            return {"ok": False, "error": "未知紀錄類別"}, 400
        if not _s(it.get("item")):
            continue
        prepared.append((cat, spec, it))
    if not prepared:
        return {"ok": False, "error": "沒有可儲存的紀錄"}, 400

    grouped = {}          # sheet -> [rows with tail record_id]
    pending_inv = []      # (entry, record_id)
    crosspost_jobs = []   # (record_id, core) for prepaid accounting rows
    record_ids = []
    for cat, spec, it in prepared:
        rid = new_record_id()
        record_ids.append(rid)
        if spec.get("inventory") or is_inventory_category(cat, hub_cfg):
            pending_inv.append((spec["add_row"](it, ctx), rid))
            continue
        row = spec["add_row"](it, ctx) + [rid]
        grouped.setdefault(spec["sheet"], []).append(row)
        if (cfg.get("crosspost") and cat == cfg["crosspost"]["source_category"]
                and is_amount_category(cat, hub_cfg)
                and is_prepaid_category(it.get("sub_cat"), hub_cfg)):
            crosspost_jobs.append((rid, _core_from_item(it, ctx["default_date"])))

    if pending_inv:
        inv_spec = next(s for s in cfg["specs"].values() if s.get("inventory"))
        existing = cfg["gas"].read_sheet(inv_spec["sheet"], use_cache=False) \
            if hasattr(cfg["gas"], "read_sheet") else []
        rows = calc_next_inventory_rows(
            existing, [e for e, _ in pending_inv],
            sub_col_name=cfg["inventory_sub_col"])
        inv_rows = []
        for row, (entry, rid) in zip(rows, pending_inv):
            cells = row + [rid]
            # Barcode memory is Genie-only; Ops rows never gain the token.
            if cfg.get("system") == "genie":
                token = barcode_token(entry.get("barcode"),
                                      entry.get("barcode_category"))
                if token:
                    cells.append(token)
            inv_rows.append(cells)
        grouped[inv_spec["sheet"]] = inv_rows

    results, saved_count = {}, 0
    for sheet, rows in grouped.items():
        ok = gas_ok(_post(cfg["gas"], {"sheet": sheet, "action": "append",
                                       "rows": rows}))
        results[sheet] = ok
        if ok:
            saved_count += len(rows)

    out = {"ok": all(results.values()), "results": results,
           "saved_count": saved_count, "record_ids": record_ids}
    if not any(results.values()):
        out["error"] = SAVE_ERROR
        return out, 502
    status = 200 if out["ok"] else 207
    if not out["ok"]:
        out["error"] = "部分紀錄儲存失敗，請核對清單"

    # Cross-post only rows whose Genie append actually succeeded.
    accounting_sheet = cfg["specs"][cfg["crosspost"]["source_category"]]["sheet"] \
        if cfg.get("crosspost") else None
    jobs = [(rid, core) for rid, core in crosspost_jobs
            if results.get(accounting_sheet)]
    if jobs:
        cp_results = [_crosspost_upsert(cfg, hub_cfg, core, rid) for rid, core in jobs]
        failed = [r for r in cp_results if not r["ok"]]
        out["crosspost"] = {
            "ok": not failed,
            "results": cp_results,
            "failed_record_ids": [r.get("record_id") for r in failed],
        }
        if failed:
            out["crosspost"]["error"] = "同步到 Ops Purchasing 失敗"
    return out, status


def _resolve_target(cfg, body):
    """Resolve edit/delete target to (cat, spec, sheet, values, row_index)
    or (None, error_dict, status). Sheet allowlist is enforced before any
    read; record_id wins over the legacy row_id row number."""
    record_id = _s(body.get("record_id"))
    row_id = _s(body.get("row_id"))
    sheet_from_ref, _idx = parse_row_ref(row_id)
    cat = spec = sheet = None
    if sheet_from_ref:
        if sheet_from_ref not in cfg["allowed_sheets"]:
            return None, {"ok": False, "error": "不容許操作此工作表"}, 400
        sheet = sheet_from_ref
        cat, spec = cfg["spec_by_sheet"][sheet]
    elif body.get("category"):
        cat, spec = _spec_for_category(cfg, body.get("category"))
        if spec is None:
            return None, {"ok": False, "error": "未知紀錄類別"}, 400
        sheet = spec["sheet"]
    elif record_id:
        for c, s in cfg["specs"].items():
            values = _read_sheet_fresh(cfg["gas"], s["sheet"])
            if values and find_row_by_record_id(values, record_id):
                return (c, s, s["sheet"], values,
                        find_row_by_record_id(values, record_id)), None, None
        return None, {"ok": False, "error": "紀錄不存在或已刪除"}, 400
    else:
        return None, {"ok": False, "error": "紀錄不存在或已刪除"}, 400

    values = _read_sheet_fresh(cfg["gas"], sheet)
    if values is None:
        return None, {"ok": False, "error": "資料服務暫時未能回應，請稍後再試"}, 502
    row_index, err = resolve_row_index(values, record_id or None, row_id or None)
    if err or row_index is None:
        return None, {"ok": False, "error": "紀錄不存在或已刪除"}, 400
    return (cat, spec, sheet, values, row_index), None, None


def _handle_edit(cfg, body):
    fields = body.get("fields")
    if not isinstance(fields, dict) or not _field_lengths_ok(fields):
        return {"ok": False, "error": "輸入格式不正確"}, 400
    target, err, status = _resolve_target(cfg, body)
    if err:
        return err, status
    cat, spec, sheet, values, row_index = target
    hub_cfg = _load_cfg(cfg)
    old_row = list(values[row_index - 1])
    new_cells = spec["edit_row"](fields)
    merged = list(old_row)
    while len(merged) < len(new_cells):
        merged.append("")
    for i, val in enumerate(new_cells):
        if val is not None:
            merged[i] = val
    merged, record_id = _ensure_record_id(merged, values[0] if values else [])
    res = _post(cfg["gas"], {"sheet": sheet, "action": "update",
                             "row_index": row_index, "row": merged})
    if not gas_ok(res):
        return {"ok": False, "error": SAVE_ERROR}, 502

    out = {"ok": True, "record_id": record_id}
    if spec.get("inventory"):
        affected = {_inventory_key_from_cells(cfg, spec, old_row),
                    _inventory_key_from_cells(cfg, spec, new_cells)} - {None}
        out["inventory_recomputed"] = _recompute_inventory(cfg, spec, affected)

    if cfg.get("crosspost") and cat == cfg["crosspost"]["source_category"]:
        core = _core_from_fields(fields)
        if is_prepaid_category(fields.get("sub_cat"), hub_cfg):
            out["crosspost"] = _crosspost_upsert(cfg, hub_cfg, core, record_id)
        elif _linked_exists(cfg, hub_cfg, record_id):
            # Category changed away from prepaid: remove the linked row.
            out["crosspost"] = _crosspost_delete_linked(cfg, hub_cfg, record_id)
    return out, 200


def _handle_delete(cfg, body):
    target, err, status = _resolve_target(cfg, body)
    if err:
        return err, status
    cat, spec, sheet, values, row_index = target
    err_msg = validate_delete(sheet, row_index, cfg["allowed_sheets"], len(values))
    if err_msg:
        return {"ok": False, "error": err_msg}, 400
    hub_cfg = _load_cfg(cfg)
    old_row = list(values[row_index - 1])
    record_id = _s(body.get("record_id")) or row_record_id(old_row)

    # Linked Ops row first: if that delete fails, abort before removing
    # the Genie row so the user can simply retry (no orphan either way).
    crosspost = None
    if cfg.get("crosspost") and cat == cfg["crosspost"]["source_category"] and record_id:
        core = _core_from_sheet_row(values, row_index)
        if is_prepaid_category(core["sub_cat"], hub_cfg) or \
                _linked_exists(cfg, hub_cfg, record_id):
            crosspost = _crosspost_delete_linked(cfg, hub_cfg, record_id)
            if not crosspost["ok"]:
                return {"ok": False, "error": "同步刪除 Ops 紀錄失敗，未刪除本筆",
                        "crosspost": crosspost}, 502

    res = _post(cfg["gas"], {"sheet": sheet, "action": "delete",
                             "row_index": row_index})
    if not gas_ok(res):
        out = {"ok": False, "error": "刪除失敗，請稍後再試"}
        if crosspost:
            out["crosspost"] = crosspost
        return out, 502

    out = {"ok": True, "record_id": record_id}
    if crosspost:
        out["crosspost"] = crosspost
    if spec.get("inventory"):
        affected = {_inventory_key_from_cells(cfg, spec, old_row)} - {None}
        out["inventory_recomputed"] = _recompute_inventory(cfg, spec, affected)
    return out, 200


def _handle_retry_crosspost(cfg, body):
    if not cfg.get("crosspost"):
        return {"ok": False, "error": "未知操作"}, 400
    record_id = _s(body.get("record_id"))
    if not record_id:
        return {"ok": False, "error": "缺少紀錄編號"}, 400
    cat = cfg["crosspost"]["source_category"]
    sheet = cfg["specs"][cat]["sheet"]
    values = _read_sheet_fresh(cfg["gas"], sheet)
    if values is None:
        return {"ok": False, "error": "資料服務暫時未能回應，請稍後再試"}, 502
    row_index = find_row_by_record_id(values, record_id)
    if not row_index:
        return {"ok": False, "error": "紀錄不存在或已刪除"}, 400
    hub_cfg = _load_cfg(cfg)
    core = _core_from_sheet_row(values, row_index)
    if is_prepaid_category(core["sub_cat"], hub_cfg):
        result = _crosspost_upsert(cfg, hub_cfg, core, record_id)
    elif _linked_exists(cfg, hub_cfg, record_id):
        result = _crosspost_delete_linked(cfg, hub_cfg, record_id)
    else:
        return {"ok": False, "error": "此紀錄並非公司預付"}, 400
    if not result["ok"]:
        return {"ok": False, "error": result["error"], "crosspost": result}, 502
    return {"ok": True, "crosspost": result}, 200


def handle_record_action(cfg, body):
    """Dispatch /api/record. Returns (dict, http_status). Unknown
    sub_action/category is a 400, never a silent append/default."""
    if not isinstance(body, dict):
        return {"ok": False, "error": "輸入格式不正確"}, 400
    sub = body.get("sub_action")
    try:
        if sub in (None, "", "add_record"):
            return _handle_add_idempotent(cfg, body)
        if sub == "edit_record":
            return _handle_edit(cfg, body)
        if sub == "delete_record":
            return _handle_delete(cfg, body)
        if sub == "retry_crosspost":
            return _handle_retry_crosspost(cfg, body)
    except Exception:
        return {"ok": False, "error": GENERIC_ERROR}, 500
    return {"ok": False, "error": "未知操作"}, 400
