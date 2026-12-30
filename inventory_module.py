# === START: inventory_module.py (共用庫存結餘：按日期+行序重算、最新存貨總結與前端總覽卡片) ===
# Remain (剩餘/總數) is a derived value: replaying the full history sorted
# by (date, original row sequence) and cumulatively summing deltas gives
# the correct balance even when a backdated row was appended later (its
# stored remain was computed against the then-latest row, so trusting
# stored remain cells in date order would corrupt the balance).
# Exception: a row with an empty delta but a remain value is an opening /
# absolute snapshot — replay takes that remain as the running balance.
from hub_common import finite_decimal
from hub_config import normalize_category

# Barcode memory lives as a tail token cell on the inventory row, after
# the record_id: "BC:<code>" or "BC:<code>|<category>". Same tail-cell
# assumption as record_id (GAS append tolerates extra tail cells, no
# header change needed). Category is display metadata only; the balance
# key stays (item, brand) as before.
BARCODE_TOKEN_PREFIX = "BC:"


def clean_barcode(value):
    """Normalise a scanned/typed barcode, or '' when implausible."""
    s = str(value or "").strip().replace(" ", "").replace("\t", "")
    if not (4 <= len(s) <= 32):
        return ""
    if any(not (c.isalnum() or c in "-._") for c in s):
        return ""
    return s


def barcode_token(barcode, category=""):
    code = clean_barcode(barcode)
    if not code:
        return ""
    cat = str(category or "").strip().replace("|", "／")[:60]
    return BARCODE_TOKEN_PREFIX + code + (("|" + cat) if cat else "")


def parse_barcode_token(cell):
    """'BC:<code>|<category>' -> (code, category) or ('', '')."""
    s = str(cell or "").strip()
    if not s.startswith(BARCODE_TOKEN_PREFIX):
        return "", ""
    code, _, cat = s[len(BARCODE_TOKEN_PREFIX):].partition("|")
    code = clean_barcode(code)
    return (code, cat.strip()[:60]) if code else ("", "")


def _row_barcode(row, barcode_idx=None):
    if barcode_idx is not None:
        code = clean_barcode(_cell(row, barcode_idx))
        if code:
            return code, ""
    if isinstance(row, (list, tuple)):
        for cell in row:
            code, cat = parse_barcode_token(cell)
            if code:
                return code, cat
    return "", ""


def _to_num(val, default=0.0):
    if val in (None, "") or isinstance(val, bool):
        return default
    if isinstance(val, str):
        val = val.replace(",", "").strip()
        if not val:
            return default
    d = finite_decimal(val, default=None)
    if d is None:
        return default
    f = float(d)
    return int(f) if f.is_integer() else round(f, 2)


def _clean_num(val):
    return _to_num(val, 0)


def _key(item, sub):
    return f"{normalize_category(item)}||{normalize_category(sub)}"


def _header_index(headers, names):
    for name in names:
        if name in headers:
            return headers.index(name)
    return None


def _inventory_columns(values, sub_col_name="牌子"):
    """Locate inventory columns by header name (tolerates 牌子/位置 variants
    and 剩餘/總數, 出入庫數量/數量). Returns dict of indexes or None."""
    if not values or not isinstance(values, list) or not values:
        return None
    headers = [str(h).strip() for h in values[0]]
    cols = {
        "headers": headers,
        "date": _header_index(headers, ["日期"]),
        "item": _header_index(headers, ["項目"]),
        "sub": _header_index(headers, [sub_col_name, "牌子", "位置(選填)", "位置"]),
        "delta": _header_index(headers, ["出入庫數量", "數量"]),
        "unit": _header_index(headers, ["單位"]),
        "remain": _header_index(headers, ["剩餘", "總數"]),
        "barcode": _header_index(headers, ["Barcode", "barcode", "條碼"]),
    }
    if cols["item"] is None:
        return None
    return cols


def _cell(row, idx):
    if idx is None or not isinstance(row, (list, tuple)) or idx >= len(row):
        return ""
    return row[idx]


def _sorted_inventory_entries(values, sub_col_name="牌子"):
    """All data rows as entries sorted by (date, original row sequence).
    Each entry: row_index (1-based), seq, date, item, sub, unit, delta
    (None when the cell is empty), remain_raw, key, row."""
    cols = _inventory_columns(values, sub_col_name)
    if cols is None:
        return [], None
    entries = []
    for seq, row in enumerate(values[1:], start=2):
        if not isinstance(row, (list, tuple)):
            continue
        item = str(_cell(row, cols["item"]) or "").strip()
        if not item:
            continue
        sub = str(_cell(row, cols["sub"]) or "").strip()
        delta_raw = _cell(row, cols["delta"])
        barcode, barcode_cat = _row_barcode(row, cols.get("barcode"))
        entries.append({
            "row_index": seq,
            "seq": seq,
            "date": str(_cell(row, cols["date"]) or "")[:10],
            "item": item,
            "sub": sub,
            "unit": str(_cell(row, cols["unit"]) or "").strip(),
            "delta": None if delta_raw in (None, "") else _to_num(delta_raw, 0),
            "remain_raw": _cell(row, cols["remain"]),
            "barcode": barcode,
            "barcode_category": barcode_cat,
            "key": _key(item, sub),
            "row": list(row),
        })
    entries.sort(key=lambda e: (e["date"], e["seq"]))
    return entries, cols


def _replay_balances(entries):
    """Cumulative remain per entry in (date, seq) order. Mutates entries
    adding 'remain'; returns final balance per key."""
    balances = {}
    for e in entries:
        prev = balances.get(e["key"], 0)
        if e["delta"] is None and e["remain_raw"] not in (None, ""):
            cur = _to_num(e["remain_raw"], prev)  # opening snapshot
        else:
            cur = _clean_num(prev + (e["delta"] or 0))
        e["remain"] = cur
        balances[e["key"]] = cur
    return balances


def get_latest_inventory_summary(values, sub_col_name="牌子"):
    """每樣物品（項目 + 牌子/位置）最新結餘：latest by (date, row sequence),
    remain recomputed from the full sorted history (see module note)."""
    entries, _cols = _sorted_inventory_entries(values, sub_col_name)
    if not entries:
        return []
    _replay_balances(entries)
    latest = {}
    for e in entries:  # sorted ascending, so last write per key is latest
        latest[e["key"]] = {
            "item": e["item"], "sub": e["sub"], "remain": e["remain"],
            "unit": e["unit"], "date": e["date"],
        }
    return list(latest.values())


def extract_barcode_products(values, sub_col_name="牌子"):
    """barcode -> remembered product {barcode, item, brand, category,
    unit, remain}. Latest row carrying the barcode wins for metadata;
    remain is the replayed balance for that (item, brand)."""
    entries, _cols = _sorted_inventory_entries(values, sub_col_name)
    if not entries:
        return {}
    balances = _replay_balances(entries)
    products = {}
    for e in entries:  # sorted ascending; later rows overwrite metadata
        if not e.get("barcode"):
            continue
        products[e["barcode"]] = {
            "barcode": e["barcode"],
            "item": e["item"],
            "brand": e["sub"],
            "category": e.get("barcode_category") or "",
            "unit": e["unit"] or "件",
            "remain": balances.get(e["key"], 0),
        }
    return products


def build_inventory_prompt_block(values, sub_col_name="牌子"):
    """產生專供 AI 查詢回答的【最新現有庫存結餘總表】文字區塊。"""
    items = get_latest_inventory_summary(values, sub_col_name=sub_col_name)
    if not items:
        return ""
    lines = ["【最新現有庫存結餘總表（查詢庫存數量時請直接以此表最新剩餘為準，勿重複列出歷史流水）】"]
    for it in items:
        sub_txt = f" ({it['sub']})" if it["sub"] else ""
        lines.append(f"- {it['item']}{sub_txt}：最新剩餘 {it['remain']}{it['unit']}（更新日期：{it['date']}）")
    return "\n".join(lines)


def calc_next_inventory_rows(existing_values, pending_entries, sub_col_name="牌子"):
    """寫入多筆庫存變動前，根據全歷史（日期+行序重算）逐筆加減，產生完整列：
    [日期, 項目, 牌子/位置, 出入庫數量/數量, 單位, 最新剩餘/總數]
    Pending entries are applied in the order given; a backdated pending
    entry's remain is its balance at that point in the pending sequence
    (callers recompute stored remains after edit/delete; appends of
    backdated rows are corrected on the next edit/delete recompute)."""
    entries, _cols = _sorted_inventory_entries(existing_values, sub_col_name)
    bal_map = _replay_balances(entries)
    out_rows = []
    for ent in pending_entries:
        date_s = str(ent.get("date") or "").strip()
        item = str(ent.get("item") or "").strip()
        if not item:
            continue
        sub = str(ent.get("sub") or "").strip()
        delta = _to_num(ent.get("delta"), 0)
        unit = str(ent.get("unit") or "").strip()
        key = _key(item, sub)
        new_bal = _clean_num(bal_map.get(key, 0) + delta)
        bal_map[key] = new_bal
        out_rows.append([date_s, item, sub, _clean_num(delta), unit, new_bal])
    return out_rows


def recompute_inventory_updates(values, sub_col_name="牌子", affected_keys=None):
    """After an inventory edit/delete: replay full history sorted by
    (date, seq) and return [(row_index, new_row), ...] for rows whose
    stored remain cell differs from the recomputed balance. Only rows
    whose (item, sub) key is in affected_keys are returned when given.
    Other cells (including any tail record_id) are preserved."""
    entries, cols = _sorted_inventory_entries(values, sub_col_name)
    if cols is None or cols["remain"] is None:
        return []
    _replay_balances(entries)
    updates = []
    for e in entries:
        if affected_keys is not None and e["key"] not in affected_keys:
            continue
        if e["remain_raw"] not in (None, "") and _to_num(e["remain_raw"], None) == e["remain"]:
            continue
        new_row = list(e["row"])
        while len(new_row) <= cols["remain"]:
            new_row.append("")
        new_row[cols["remain"]] = e["remain"]
        updates.append((e["row_index"], new_row))
    return updates


def inventory_key(item, sub):
    return _key(item, sub)


INVENTORY_JS_HELPER = r"""
// Group latest balances by item/category: brands summed together,
// zero balances hidden. Brand detail only on tap-to-expand.
function invGroupSummary(list) {
  const groups = [];
  const byKey = {};
  (list || []).forEach(x => {
    const remain = Number(x.remain);
    if (!x.item || !isFinite(remain) || remain === 0) return;
    const key = String(x.item).trim().toLowerCase();
    if (!byKey[key]) {
      byKey[key] = { item: String(x.item).trim(), totals: {}, brands: [] };
      groups.push(byKey[key]);
    }
    const unit = String(x.unit || "").trim();
    byKey[key].totals[unit] = (byKey[key].totals[unit] || 0) + remain;
    byKey[key].brands.push({ sub: String(x.sub || "").trim(), remain: remain, unit: unit });
  });
  return groups.filter(g => Object.values(g.totals).some(v => v !== 0));
}
function _invFmtNum(n) { return String(Math.round(n * 100) / 100); }
function _invTotalsText(totals) {
  return Object.keys(totals).filter(u => totals[u] !== 0)
    .map(u => _invFmtNum(totals[u]) + u).join(" + ");
}
let INV_EXPANDED = {};
function toggleInvGroup(key) {
  INV_EXPANDED[key] = !INV_EXPANDED[key];
  if (typeof renderRecords === "function") renderRecords();
}
function renderInventorySummaryCard(containerId) {
  const box = document.getElementById(containerId);
  if (!box) return;
  if (CURRENT_FILTER !== "inventory") {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  const groups = invGroupSummary(DASH_DATA.inventory_summary || []);
  if (!groups.length) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.classList.remove("hidden");
  box.innerHTML = '<div style="padding:10px;margin-bottom:10px;border-radius:10px;background:var(--primary-soft);border:1px solid var(--border);">'
    + '<div style="font-size:12px;font-weight:800;color:var(--primary);margin-bottom:6px;">📦 最新現有庫存總覽</div>'
    + groups.map(g => {
        const key = g.item.toLowerCase();
        const open = !!INV_EXPANDED[key];
        const hasBrands = g.brands.some(b => b.sub);
        let html = '<div onclick="toggleInvGroup(' + escapeAttr(JSON.stringify(key)) + ')" style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:7px 8px;border-radius:8px;background:var(--card);border:1px solid var(--border);margin-bottom:6px;cursor:pointer;font-size:13px;">'
          + '<span style="font-weight:700;">' + escapeHtml(g.item)
          + (hasBrands ? ' <span class="muted" style="font-size:11px;">' + (open ? "▾" : "▸ 牌子") + '</span>' : '')
          + '</span><b>' + escapeHtml(_invTotalsText(g.totals)) + '</b></div>';
        if (open && hasBrands) {
          html += '<div style="margin:-2px 0 8px 14px;">' + g.brands.map(b =>
            '<div style="display:flex;justify-content:space-between;padding:3px 8px;font-size:12px;" class="muted"><span>'
            + escapeHtml(b.sub || "一般") + '</span><span>' + _invFmtNum(b.remain) + escapeHtml(b.unit) + '</span></div>'
          ).join("") + '</div>';
        }
        return html;
      }).join("")
    + '</div>';
}
"""
# === END: inventory_module.py ===
