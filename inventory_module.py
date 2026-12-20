# === START: inventory_module.py (第 1 段 - 共用庫存結餘自動加減、最新現有存貨總結與前端總覽卡片) ===
def _to_num(val, default=0.0):
    if val in (None, ""):
        return default
    try:
        f = float(str(val).replace(",", "").strip())
        return int(f) if f.is_integer() else round(f, 2)
    except Exception:
        return default

def _clean_num(val):
    try:
        f = float(val)
        return int(f) if f.is_integer() else round(f, 2)
    except Exception:
        return 0

def get_latest_inventory_summary(values, sub_col_name="牌子"):
    """
    從 Inventory 試算表提取每樣物品（按 項目 + 牌子/位置）的最新一筆剩餘數量。
    """
    if not values or not isinstance(values, list) or len(values) < 2:
        return []

    headers = [str(h).strip() for h in values[0]]
    latest_map = {}

    for row in values[1:]:
        if not isinstance(row, list):
            continue
        r = {headers[i]: (row[i] if i < len(row) else "") for i in range(len(headers))}
        item = str(r.get("項目") or "").strip()
        if not item:
            continue

        sub = str(r.get(sub_col_name) or r.get("牌子") or r.get("位置(選填)") or r.get("位置") or "").strip()
        unit = str(r.get("單位") or "").strip()
        date_s = str(r.get("日期") or "")[:10]

        rem_raw = r.get("剩餘") if "剩餘" in r else r.get("總數")
        delta_raw = r.get("出入庫數量") if "出入庫數量" in r else r.get("數量")

        key = f"{item}||{sub}".lower()
        prev_rem = latest_map[key]["remain"] if key in latest_map else 0
        delta_val = _to_num(delta_raw, 0)

        if rem_raw not in (None, ""):
            cur_rem = _to_num(rem_raw, prev_rem + delta_val)
        else:
            cur_rem = _clean_num(prev_rem + delta_val)

        latest_map[key] = {
            "item": item,
            "sub": sub,
            "remain": cur_rem,
            "unit": unit,
            "date": date_s
        }

    return list(latest_map.values())

def build_inventory_prompt_block(values, sub_col_name="牌子"):
    """
    產生專供 AI 查詢回答的【最新現有庫存結餘總表】文字區塊。
    """
    items = get_latest_inventory_summary(values, sub_col_name=sub_col_name)
    if not items:
        return ""
    lines = ["【最新現有庫存結餘總表（查詢庫存數量時請直接以此表最新剩餘為準，勿重複列出歷史流水）】"]
    for it in items:
        sub_txt = f" ({it['sub']})" if it["sub"] else ""
        lines.append(f"- {it['item']}{sub_txt}：最新剩餘 {it['remain']}{it['unit']}（更新日期：{it['date']}）")
    return "\n".join(lines)

def calc_next_inventory_rows(existing_values, pending_entries, sub_col_name="牌子"):
    """
    寫入多筆庫存變動前，自動根據現有最新結餘逐筆加減，產生完整試算表列：
    [日期, 項目, 牌子/位置, 出入庫數量/數量, 單位, 最新剩餘/總數]
    """
    summary = get_latest_inventory_summary(existing_values, sub_col_name=sub_col_name)
    bal_map = {f"{x['item']}||{x['sub']}".lower(): _to_num(x["remain"], 0) for x in summary}

    out_rows = []
    for ent in pending_entries:
        date_s = str(ent.get("date") or "").strip()
        item = str(ent.get("item") or "").strip()
        if not item:
            continue
        sub = str(ent.get("sub") or "").strip()
        delta = _to_num(ent.get("delta"), 0)
        unit = str(ent.get("unit") or "").strip()

        key = f"{item}||{sub}".lower()
        cur_bal = bal_map.get(key, 0)
        new_bal = _clean_num(cur_bal + delta)
        bal_map[key] = new_bal

        out_rows.append([date_s, item, sub, _clean_num(delta), unit, new_bal])

    return out_rows

INVENTORY_JS_HELPER = r'''
function renderInventorySummaryCard(containerId) {
  const box = document.getElementById(containerId);
  if (!box) return;
  if (CURRENT_FILTER !== "inventory") {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  const list = DASH_DATA.inventory_summary || [];
  if (!list.length) {
    box.classList.add("hidden");
    return;
  }
  box.classList.remove("hidden");
  box.innerHTML = '<div style="padding:10px;margin-bottom:10px;border-radius:10px;background:var(--primary-soft);border:1px solid var(--border);">'
    + '<div style="font-size:12px;font-weight:800;color:var(--primary);margin-bottom:6px;">📦 最新現有庫存總覽</div>'
    + '<div style="display:flex;flex-wrap:wrap;gap:6px;">'
    + list.map(x => {
        const sub = x.sub ? ' · ' + x.sub : '';
        return '<span style="font-size:12px;padding:4px 8px;border-radius:8px;background:var(--card);border:1px solid var(--border);font-weight:600;">'
          + x.item + '<span class="muted">' + sub + '</span>：<b>' + x.remain + (x.unit || '') + '</b></span>';
      }).join("")
    + '</div></div>';
}
'''
# === END: inventory_module.py (第 1 段 - 共用庫存結餘自動加減、最新現有存貨總結與前端總覽卡片) ===
