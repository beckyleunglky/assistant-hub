# === [TAG_MODULE PART 1/3 START] ===
# 【功能備註】共用 Tools 快捷標籤模組（第1段：Genie/Ops 雙系統自動分流讀寫與統一 API 路由）
import time
from datetime import datetime
import pytz
from flask import Blueprint, request, jsonify

tag_bp = Blueprint("tag_bp", __name__)

def _is_ops():
    return request.path.startswith("/ops")

def _verify_tag_pin(pin_val):
    if _is_ops():
        from ops_app import check_pin
        return check_pin(pin_val)
    from genie_app import check_pin
    return check_pin(pin_val)

def _get_genie_tags_ws(sh):
    from genie_app import get_ws_ci
    ws = get_ws_ci(sh, "tags")
    if not ws:
        ws = sh.add_worksheet(title="tags", rows=500, cols=5)
        ws.append_row(["TagID", "Tag名稱", "預設欄位模板", "建立時間", "分類"], value_input_option="USER_ENTERED")
    return ws

def get_shared_tags(is_ops=False):
    if is_ops:
        from ops_app import fetch_sheet, col
        _, rows = fetch_sheet("TAGS")
        latest = {}
        for r in (rows or []):
            if not isinstance(r, list) or len(r) < 2:
                continue
            tid = str(col(r, 0)).strip()
            name = str(col(r, 1)).strip()
            tpl = str(col(r, 2)).strip()
            cat = str(col(r, 4)).strip() or "一般"
            if not tid or tid.startswith("TagID"):
                continue
            if name == "__DELETED__":
                latest.pop(tid, None)
            elif name:
                latest[tid] = {"id": tid, "name": name, "template": tpl, "category": cat}
        return list(latest.values())

    from genie_app import get_sheet, col_val
    sh = get_sheet()
    ws = _get_genie_tags_ws(sh)
    rows = ws.get_all_values()
    out = []
    for idx, r in enumerate(rows[1:], start=2):
        tid = col_val(r, 0)
        name = col_val(r, 1)
        tpl = col_val(r, 2)
        cat = col_val(r, 4) or "一般"
        if not tid or not name or tid.startswith("TagID"):
            continue
        out.append({"row_index": idx, "id": tid, "name": name, "template": tpl, "category": cat})
    return out

def save_shared_tag(is_ops, tid, name, tpl, cat="一般"):
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M")
    cat_clean = str(cat or "一般").strip() or "一般"
    use_id = tid or f"tag_{int(time.time() * 1000)}"

    if is_ops:
        from ops_app import write_rows
        if not write_rows("TAGS", [[use_id, name, tpl, hk_now, cat_clean]]):
            raise RuntimeError("寫入 TAGS 分頁失敗，請確認試算表已有 TAGS 分頁")
        return get_shared_tags(True)

    from genie_app import get_sheet, col_val, invalidate_sheet_cache
    sh = get_sheet()
    ws = _get_genie_tags_ws(sh)
    rows = ws.get_all_values()
    for idx, r in enumerate(rows[1:], start=2):
        if col_val(r, 0) == tid:
            ws.update_cell(idx, 2, name)
            ws.update_cell(idx, 3, tpl)
            ws.update_cell(idx, 5, cat_clean)
            invalidate_sheet_cache("tags")
            return get_shared_tags(False)
    ws.append_row([use_id, name, tpl, hk_now, cat_clean], value_input_option="USER_ENTERED")
    invalidate_sheet_cache("tags")
    return get_shared_tags(False)

def delete_shared_tag(is_ops, tid):
    if is_ops:
        from ops_app import write_rows
        hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M")
        if not write_rows("TAGS", [[tid, "__DELETED__", "", hk_now, ""]]):
            raise RuntimeError("刪除失敗，請檢查試算表連線")
        return get_shared_tags(True)

    from genie_app import get_sheet, col_val, invalidate_sheet_cache
    sh = get_sheet()
    ws = _get_genie_tags_ws(sh)
    rows = ws.get_all_values()
    to_del = [idx for idx, r in enumerate(rows[1:], start=2) if col_val(r, 0) == tid]
    for idx in reversed(to_del):
        ws.delete_rows(idx)
    invalidate_sheet_cache("tags")
    return get_shared_tags(False)

@tag_bp.route("/api/tags")
@tag_bp.route("/api/cf_tags")
def api_tags_get():
    if not _verify_tag_pin(request.args.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        return jsonify({"tags": get_shared_tags(_is_ops())})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@tag_bp.route("/api/tag_save", methods=["POST"])
@tag_bp.route("/api/cf_tag_save", methods=["POST"])
def api_tags_save():
    data = request.get_json(silent=True) or {}
    if not _verify_tag_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    tid = str(data.get("id", "")).strip()
    name = str(data.get("name", "")).strip()
    tpl = str(data.get("template", "")).strip()
    cat = str(data.get("category", "一般")).strip() or "一般"
    if not name or not tpl:
        return jsonify({"error": "請填寫捷徑名稱及內容"}), 400
    try:
        return jsonify({"tags": save_shared_tag(_is_ops(), tid, name, tpl, cat)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@tag_bp.route("/api/tag_delete", methods=["POST"])
@tag_bp.route("/api/cf_tag_delete", methods=["POST"])
def api_tags_delete():
    data = request.get_json(silent=True) or {}
    if not _verify_tag_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    tid = str(data.get("id", "")).strip()
    if not tid:
        return jsonify({"error": "缺少捷徑 ID"}), 400
    try:
        return jsonify({"tags": delete_shared_tag(_is_ops(), tid)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
# === [TAG_MODULE PART 1/3 END] ===

# === [TAG_MODULE PART 2/3 START] ===
# 【功能備註】共用 Tools 前端 TAG_JS（自動偵測 /genie 或 /ops 前綴、專屬 Stat 統計工具、分類列與搜尋過濾）
TAG_JS = """
const TAG_IS_OPS = location.pathname.startsWith("/ops");
const TAG_API_PREFIX = TAG_IS_OPS ? "/ops" : "/genie";
let curTagCat = "全部";
let tagManageMode = false;

function _getTagPin(){
  if(typeof PIN !== "undefined" && PIN) return PIN;
  if(typeof pin !== "undefined" && pin) return pin;
  return localStorage.getItem(TAG_IS_OPS ? "ops_pin" : "genie_pin") || "";
}

function _getStatTools(){
  if(TAG_IS_OPS){
    return [
      {label:"📊 本月統計", cmd:"本月統計"},
      {label:"📅 近期日程", cmd:"日程"},
      {label:"📦 庫存總覽", cmd:"庫存總覽"},
      {label:"🔧 新增維修", fill:"維修 位置：｜問題：｜承辦商：｜費用："},
      {label:"🛒 新增採購", fill:"採購 項目：｜數量：｜單價：｜供應商："}
    ];
  }
  return [
    {label:"🥗 Diet 飲食統計", cmd:"Diet"},
    {label:"⚖️ Body 體脂趨勢", cmd:"Body"},
    {label:"💰 Expense 支出統計", cmd:"Expense"},
    {label:"🧴 Skin 護膚紀錄", cmd:"Skin"},
    {label:"📦 Stock 居家庫存", cmd:"Stock"}
  ];
}

function renderQuickTags(activeTab){
  const bar = document.getElementById("quickTags") || document.getElementById("sumDrawer");
  if(!bar) return;
  const list = Array.isArray(tags) ? tags : [];
  if(bar.id === "quickTags"){
    bar.innerHTML = "";
    list.slice(0, 12).forEach(t => {
      const b = document.createElement("button");
      b.className = "tag-chip";
      b.textContent = t.name;
      b.onclick = () => useTagTemplate(t);
      bar.appendChild(b);
    });
  }
}

function useTagTemplate(t){
  const tpl = String(t.template || "");
  if(typeof curProj !== "undefined" && (curProj === "To-Do" || curProj === "Tools")){
    if(typeof switchProj === "function") switchProj("紀錄");
  }
  const inp = document.getElementById("t") || document.getElementById("msgInput");
  if(tpl.endsWith("：") || tpl.endsWith(":") || tpl.includes("｜")){
    if(inp){ inp.value = tpl; inp.focus(); }
  }else{
    if(typeof sendCmd === "function") sendCmd(tpl);
    else if(typeof send === "function") send(tpl, false);
  }
}

function renderTags(){
  const box = document.getElementById("tagView") || document.getElementById("tagList");
  if(!box) return;
  if(!box.dataset.inited){
    box.dataset.inited = "1";
    box.style.cssText = "flex-direction:column;height:100%;overflow-y:auto;padding:10px;gap:10px;background:inherit;";
    box.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
        <span style="font-size:13px;font-weight:700;color:#fbbf24;">📊 系統快捷統計 / 模板</span>
        <button id="tagMgrToggle" onclick="toggleTagManage()" style="padding:4px 10px;border-radius:10px;font-size:12px;border:1px solid #475569;background:#1e293b;color:#cbd5e1;cursor:pointer;">⚙️ 管理捷徑</button>
      </div>
      <div id="statToolsBar" style="display:flex;flex-wrap:wrap;gap:6px;"></div>
      <div id="tagCreateBox" style="display:none;flex-direction:column;gap:6px;padding:10px;border-radius:10px;background:#1e293b;border:1px solid #334155;">
        <input type="hidden" id="editTagId" value="">
        <div style="display:flex;gap:6px;">
          <input type="text" id="tagNameInp" placeholder="捷徑名稱（例：早餐咖啡）" style="flex:1;min-width:0;height:36px;padding:0 10px;border-radius:8px;border:1px solid #334155;background:#0f172a;color:#fff;font-size:13px;">
          <input type="text" id="tagCatInp" placeholder="分類" value="一般" style="width:85px;height:36px;padding:0 8px;border-radius:8px;border:1px solid #334155;background:#0f172a;color:#fff;font-size:13px;">
        </div>
        <input type="text" id="tagTplInp" placeholder="指令或填入模板（結尾加「：」可先填入輸入框再補字）" style="height:36px;padding:0 10px;border-radius:8px;border:1px solid #334155;background:#0f172a;color:#fff;font-size:13px;">
        <div style="display:flex;gap:6px;justify-content:flex-end;">
          <button onclick="resetTagForm()" style="height:32px;padding:0 10px;border-radius:8px;border:1px solid #475569;background:transparent;color:#94a3b8;font-size:12px;cursor:pointer;">清除</button>
          <button onclick="saveTagItem()" style="height:32px;padding:0 14px;border-radius:8px;border:none;background:#d97706;color:#fff;font-weight:700;font-size:12px;cursor:pointer;">儲存捷徑</button>
        </div>
      </div>
      <div style="display:flex;gap:6px;align-items:center;">
        <input type="text" id="tagSearchInp" oninput="renderTagCards()" placeholder="🔍 搜尋捷徑名稱或內容..." style="flex:1;height:34px;padding:0 10px;border-radius:10px;border:1px solid #334155;background:#0f172a;color:#fff;font-size:13px;">
      </div>
      <div id="tagCatTabs" style="display:flex;gap:6px;overflow-x:auto;flex-shrink:0;padding-bottom:2px;"></div>
      <div id="tagCardsBox" style="display:flex;flex-direction:column;gap:7px;padding-bottom:18px;"></div>
    `;
  }
  const stBar = document.getElementById("statToolsBar");
  if(stBar){
    stBar.innerHTML = "";
    _getStatTools().forEach(s => {
      const b = document.createElement("button");
      b.style.cssText = "padding:6px 10px;border-radius:10px;font-size:12px;border:1px solid #9a5b13;background:rgba(217,119,6,0.16);color:#fef3c7;cursor:pointer;font-weight:600;";
      b.textContent = s.label;
      b.onclick = () => {
        if(typeof switchProj === "function") switchProj("紀錄");
        if(s.fill){
          const inp = document.getElementById("t") || document.getElementById("msgInput");
          if(inp){ inp.value = s.fill; inp.focus(); }
        }else if(s.cmd){
          if(typeof sendCmd === "function") sendCmd(s.cmd);
          else if(typeof send === "function") send(s.cmd, false);
        }
      };
      stBar.appendChild(b);
    });
  }
  renderTagCards();
}
"""
# === [TAG_MODULE PART 2/3 END] ===

# === [TAG_MODULE PART 3/3 START] ===
# 【功能備註】共用 Tools 前端 TAG_JS（第3段：分類篩選、搜尋過濾、新增/編輯/刪除捷徑 API 互動與 OPS_TAG_JS 別名）
TAG_JS += """
function toggleTagManage(){
  tagManageMode = !tagManageMode;
  const box = document.getElementById("tagCreateBox");
  const btn = document.getElementById("tagMgrToggle");
  if(box) box.style.display = tagManageMode ? "flex" : "none";
  if(btn) btn.textContent = tagManageMode ? "✅ 完成管理" : "⚙️ 管理捷徑";
  renderTagCards();
}

function resetTagForm(){
  if(document.getElementById("editTagId")) document.getElementById("editTagId").value = "";
  if(document.getElementById("tagNameInp")) document.getElementById("tagNameInp").value = "";
  if(document.getElementById("tagTplInp")) document.getElementById("tagTplInp").value = "";
  if(document.getElementById("tagCatInp")) document.getElementById("tagCatInp").value = "一般";
}

function editTagForm(t){
  if(!tagManageMode) toggleTagManage();
  document.getElementById("editTagId").value = t.id || "";
  document.getElementById("tagNameInp").value = t.name || "";
  document.getElementById("tagTplInp").value = t.template || "";
  document.getElementById("tagCatInp").value = t.category || "一般";
  document.getElementById("tagNameInp").focus();
}

function renderTagCards(){
  const list = Array.isArray(tags) ? tags : [];
  const catBar = document.getElementById("tagCatTabs");
  const cardsEl = document.getElementById("tagCardsBox");
  const kw = (document.getElementById("tagSearchInp")?.value || "").trim().toLowerCase();
  if(!catBar || !cardsEl) return;

  const cats = ["全部", ...Array.from(new Set(list.map(x => x.category || "一般")))];
  if(!cats.includes(curTagCat)) curTagCat = "全部";
  catBar.innerHTML = "";
  cats.forEach(c => {
    const b = document.createElement("button");
    const act = (curTagCat === c);
    b.style.cssText = `padding:4px 10px;border-radius:12px;font-size:12px;white-space:nowrap;cursor:pointer;border:1px solid ${act?"#d97706":"#334155"};background:${act?"#9a5b13":"#1e293b"};color:${act?"#fef3c7":"#cbd5e1"};`;
    b.textContent = c;
    b.onclick = () => { curTagCat = c; renderTagCards(); };
    catBar.appendChild(b);
  });

  const filtered = list.filter(t => {
    if(curTagCat !== "全部" && (t.category || "一般") !== curTagCat) return false;
    if(kw && !String(t.name).toLowerCase().includes(kw) && !String(t.template).toLowerCase().includes(kw)) return false;
    return true;
  });

  cardsEl.innerHTML = "";
  if(filtered.length === 0){
    cardsEl.innerHTML = `<div style="text-align:center;color:#64748b;font-size:13px;margin-top:16px;">暫無符合的捷徑標籤（點右上「⚙️ 管理捷徑」可新增）</div>`;
    return;
  }

  filtered.forEach(t => {
    const row = document.createElement("div");
    row.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:8px;padding:9px 11px;border-radius:10px;background:#1e293b;border:1px solid #334155;";
    const left = document.createElement("div");
    left.style.cssText = "flex:1;min-width:0;cursor:pointer;";
    left.innerHTML = `<div style="font-size:14px;font-weight:600;color:#f8fafc;">🏷️ ${esc(t.name)} <span style="font-size:11px;color:#fbbf24;background:rgba(217,119,6,0.16);padding:1px 6px;border-radius:6px;">${esc(t.category||"一般")}</span></div><div style="font-size:12px;color:#94a3b8;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px;">${esc(t.template)}</div>`;
    left.onclick = () => useTagTemplate(t);
    row.appendChild(left);

    if(tagManageMode){
      const actBox = document.createElement("div");
      actBox.style.cssText = "display:flex;gap:4px;flex-shrink:0;";
      const eb = document.createElement("button");
      eb.style.cssText = "background:#334155;border:none;color:#f8fafc;border-radius:6px;padding:4px 8px;font-size:12px;cursor:pointer;";
      eb.textContent = "編輯";
      eb.onclick = () => editTagForm(t);
      const db = document.createElement("button");
      db.style.cssText = "background:#991b1b;border:none;color:#fff;border-radius:6px;padding:4px 8px;font-size:12px;cursor:pointer;";
      db.textContent = "刪除";
      db.onclick = () => deleteTagItem(t.id);
      actBox.appendChild(eb); actBox.appendChild(db);
      row.appendChild(actBox);
    }
    cardsEl.appendChild(row);
  });
}

async function saveTagItem(){
  const p = _getTagPin();
  const id = document.getElementById("editTagId")?.value || "";
  const name = document.getElementById("tagNameInp")?.value.trim() || "";
  const template = document.getElementById("tagTplInp")?.value.trim() || "";
  const category = document.getElementById("tagCatInp")?.value.trim() || "一般";
  if(!p || !name || !template) return;
  try{
    const res = await fetch(TAG_API_PREFIX + "/api/tag_save", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: p, id, name, template, category})
    });
    const d = await res.json();
    if(Array.isArray(d.tags)){
      tags = d.tags;
      if(typeof saveState === "function") saveState();
      resetTagForm(); renderTagCards();
      if(typeof renderQuickTags === "function") renderQuickTags();
    }
  }catch(e){}
}

async function deleteTagItem(id){
  const p = _getTagPin();
  if(!p || !id || !confirm("確定刪除此捷徑？")) return;
  try{
    const res = await fetch(TAG_API_PREFIX + "/api/tag_delete", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: p, id})
    });
    const d = await res.json();
    if(Array.isArray(d.tags)){
      tags = d.tags;
      if(typeof saveState === "function") saveState();
      renderTagCards();
      if(typeof renderQuickTags === "function") renderQuickTags();
    }
  }catch(e){}
}
"""

OPS_TAG_JS = TAG_JS
# === [TAG_MODULE PART 3/3 END] ===
