# === [TAG_MODULE 1/4] START ===
# 【功能備註】Genie 獨立自訂快捷 Tag 模組（第1段：Google Sheets tags 分頁雲端讀寫引擎）
import time
from datetime import datetime
import pytz
from flask import Blueprint, request, jsonify

tag_bp = Blueprint("tag_bp", __name__)

def _get_tags_ws(sh):
    from main import get_ws_ci
    ws = get_ws_ci(sh, "tags")
    if not ws:
        ws = sh.add_worksheet(title="tags", rows=500, cols=4)
        ws.append_row(["TagID", "Tag名稱", "預設欄位模板", "建立時間"], value_input_option="USER_ENTERED")
    return ws

def get_cloud_tags(sh=None):
    from main import get_sheet, col_val
    sh = sh or get_sheet()
    ws = _get_tags_ws(sh)
    rows = ws.get_all_values()
    out = list()
    for idx, r in enumerate(rows[1:], start=2):
        tid = col_val(r, 0)
        name = col_val(r, 1)
        tpl = col_val(r, 2)
        if not tid or not name or tid.startswith("TagID"):
            continue
        out.append({"row_index": idx, "id": tid, "name": name, "template": tpl})
    return out

def save_cloud_tag(tid, name, tpl):
    from main import get_sheet, col_val, invalidate_sheet_cache
    sh = get_sheet()
    ws = _get_tags_ws(sh)
    rows = ws.get_all_values()
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M")
    for idx, r in enumerate(rows[1:], start=2):
        if col_val(r, 0) == tid:
            ws.update_cell(idx, 2, name)
            ws.update_cell(idx, 3, tpl)
            invalidate_sheet_cache("tags")
            return get_cloud_tags(sh)
    new_id = tid or f"tag_{int(time.time() * 1000)}"
    ws.append_row([new_id, name, tpl, hk_now], value_input_option="USER_ENTERED")
    invalidate_sheet_cache("tags")
    return get_cloud_tags(sh)

def delete_cloud_tag(tid):
    from main import get_sheet, col_val, invalidate_sheet_cache
    sh = get_sheet()
    ws = _get_tags_ws(sh)
    rows = ws.get_all_values()
    to_del = [idx for idx, r in enumerate(rows[1:], start=2) if col_val(r, 0) == tid]
    for idx in reversed(to_del):
        ws.delete_rows(idx)
    invalidate_sheet_cache("tags")
    return get_cloud_tags(sh)
# === [TAG_MODULE 1/4] END ===


# === [TAG_MODULE 2/4] START ===
# 【功能備註】Genie 獨立自訂快捷 Tag 模組（第2段：/api/tags 讀取、新增修改與刪除路由）
@tag_bp.route("/api/tags")
def api_tags():
    from main import check_pin
    if not check_pin(request.args.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        return jsonify({"tags": get_cloud_tags()})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@tag_bp.route("/api/tag_save", methods=["POST"])
def api_tag_save():
    from main import check_pin
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    tid = str(data.get("id", "")).strip()
    name = str(data.get("name", "")).strip()
    tpl = str(data.get("template", "")).strip()
    if not name or not tpl:
        return jsonify({"error": "請填寫 Tag 名稱及預設模板"}), 400
    try:
        return jsonify({"tags": save_cloud_tag(tid, name, tpl)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@tag_bp.route("/api/tag_delete", methods=["POST"])
def api_tag_delete():
    from main import check_pin
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    tid = str(data.get("id", "")).strip()
    if not tid:
        return jsonify({"error": "缺少 Tag ID"}), 400
    try:
        return jsonify({"tags": delete_cloud_tag(tid)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
# === [TAG_MODULE 2/4] END ===


# === [TAG_MODULE 3/4] START ===
# 【功能備註】Genie 獨立自訂快捷 Tag 模組（第3段：前端 TAG_JS 雲端同步、網格彈窗與即時搜尋過濾）
TAG_JS = """
let customTags = new Array();
let tagManageMode = false;
try { customTags = JSON.parse(localStorage.getItem("butler_custom_tags") || "[]"); } catch(e) { customTags = new Array(); }

async function loadCloudTags(){
  try {
    let r = await fetch("/api/tags?pin=" + encodeURIComponent(pin || ""), {cache: "no-store"});
    if(!r.ok) return;
    let d = await r.json();
    if(Array.isArray(d.tags)){
      customTags = d.tags;
      try { localStorage.setItem("butler_custom_tags", JSON.stringify(customTags)); } catch(e) {}
      let m = document.getElementById("tagModal");
      if(m && m.style.display === "flex") renderTagGrid();
    }
  } catch(e) {}
}

function toggleTagDrawer(){
  let m = document.getElementById("tagModal");
  if(!m) return;
  if(m.style.display === "flex"){ closeTagModal(); return; }
  tagManageMode = false;
  openTagManager();
}

function applyCustomTag(tpl){
  closeTagModal();
  let inp = document.getElementById("txt");
  if(!inp) return;
  inp.value = tpl;
  inp.focus();
  let pos = tpl.indexOf("：");
  if(pos === -1) pos = tpl.indexOf(":");
  if(pos !== -1) inp.setSelectionRange(pos + 1, pos + 1);
}

function renderTagDrawer(){
  let td = document.getElementById("tagDrawer");
  if(td) td.style.display = "none";
}
"""
# === [TAG_MODULE 3/4] END ===

# === [TAG_MODULE 4/4] START ===
# 【功能備註】Genie 獨立自訂快捷 Tag 模組（第4段：前端 TAG_JS 多列網格視窗與一鍵管理模式）
TAG_JS += """
function closeTagModal(){
  let m = document.getElementById("tagModal");
  if(m) m.style.display = "none";
}

async function addOrEditTag(existing){
  let name = prompt("請輸入 Tag 按鈕名稱（例如：🍜 食飯、🚇 地鐵葵興黃大仙）：", existing ? existing.name : "");
  if(name === null || !name.trim()) return;
  let tpl = prompt("請輸入預設欄位模板（例如：地鐵葵興黃大仙 $11 八達通）：", existing ? existing.template : "項目： | 金額： | 付款：");
  if(tpl === null || !tpl.trim()) return;
  try {
    let r = await fetch("/api/tag_save", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: pin, id: existing ? existing.id : "", name: name.trim(), template: tpl.trim()})
    });
    let d = await r.json();
    if(!r.ok || d.error) throw new Error(d.error || "儲存失敗");
    customTags = d.tags || new Array();
    try { localStorage.setItem("butler_custom_tags", JSON.stringify(customTags)); } catch(e) {}
    renderTagGrid();
  } catch(e) { alert("❌ " + e.message); }
}

async function deleteCustomTag(tg){
  let ok = true;
  try { ok = confirm("⚠️ 確定要刪除快捷 Tag「" + tg.name + "」嗎？"); } catch(e) { ok = true; }
  if(!ok) return;
  try {
    let r = await fetch("/api/tag_delete", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: pin, id: tg.id})
    });
    let d = await r.json();
    if(!r.ok || d.error) throw new Error(d.error || "刪除失敗");
    customTags = d.tags || new Array();
    try { localStorage.setItem("butler_custom_tags", JSON.stringify(customTags)); } catch(e) {}
    renderTagGrid();
  } catch(e) { alert("❌ " + e.message); }
}

function renderTagGrid(){
  let list = document.getElementById("tagList");
  let kwInp = document.getElementById("tagSearchInp");
  if(!list) return;
  let kw = kwInp ? kwInp.value.trim().toLowerCase() : "";
  let filtered = kw ? customTags.filter(t => t.name.toLowerCase().includes(kw) || t.template.toLowerCase().includes(kw)) : customTags;
  list.innerHTML = "";

  let grid = document.createElement("div");
  grid.style.cssText = "display:grid;grid-template-columns:repeat(auto-fill,minmax(108px,1fr));gap:8px;margin-top:4px";

  if(tagManageMode){
    let addBtn = document.createElement("button");
    addBtn.className = "chip ok";
    addBtn.style.cssText = "width:100%;padding:10px 6px;font-weight:bold;white-space:nowrap;overflow:hidden;text-overflow:ellipsis";
    addBtn.innerText = "➕ 新增 Tag";
    addBtn.onclick = () => addOrEditTag(null);
    grid.appendChild(addBtn);
  }

  filtered.forEach(tg => {
    if(!tagManageMode){
      let btn = document.createElement("button");
      btn.className = "chip";
      btn.style.cssText = "width:100%;padding:10px 6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis";
      btn.title = tg.name + " → " + tg.template;
      btn.innerText = tg.name;
      btn.onclick = () => applyCustomTag(tg.template);
      grid.appendChild(btn);
    } else {
      let card = document.createElement("div");
      card.style.cssText = "display:flex;flex-direction:column;gap:4px;padding:6px;border:1px solid #475569;border-radius:10px";
      let nm = document.createElement("div");
      nm.style.cssText = "font-size:13px;font-weight:bold;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;text-align:center";
      nm.innerText = tg.name;
      let act = document.createElement("div");
      act.style.cssText = "display:flex;gap:4px";
      let eb = document.createElement("button");
      eb.className = "p-btn"; eb.style.flex = "1"; eb.innerText = "✏️";
      eb.onclick = () => addOrEditTag(tg);
      let db = document.createElement("button");
      db.className = "p-btn del"; db.style.flex = "1"; db.innerText = "🗑️";
      db.onclick = () => deleteCustomTag(tg);
      act.appendChild(eb); act.appendChild(db);
      card.appendChild(nm); card.appendChild(act);
      grid.appendChild(card);
    }
  });

  if(!filtered.length && !tagManageMode){
    let empty = document.createElement("div");
    empty.style.cssText = "text-align:center;color:#94a3b8;font-size:13px;padding:18px 0";
    empty.innerText = kw ? "找不到符合的快捷 Tag" : "尚未設定自訂快捷 Tag，按右上角「⚙️ 管理」新增";
    list.appendChild(empty);
  } else {
    list.appendChild(grid);
  }
}

function openTagManager(){
  let m = document.getElementById("tagModal");
  if(!m) return;
  let hd = m.querySelector(".modal-hd");
  if(hd && !document.getElementById("tagModeBtn")){
    let mBtn = document.createElement("button");
    mBtn.id = "tagModeBtn";
    mBtn.className = "p-btn";
    mBtn.style.marginLeft = "auto";
    mBtn.style.marginRight = "6px";
    mBtn.onclick = () => { tagManageMode = !tagManageMode; mBtn.innerText = tagManageMode ? "✅ 完成" : "⚙️ 管理"; renderTagGrid(); };
    hd.insertBefore(mBtn, hd.lastElementChild);
  }
  let mBtn = document.getElementById("tagModeBtn");
  if(mBtn) mBtn.innerText = tagManageMode ? "✅ 完成" : "⚙️ 管理";

  let bd = document.getElementById("tagList");
  if(bd && !document.getElementById("tagSearchInp")){
    let sWrap = document.createElement("div");
    sWrap.style.marginBottom = "8px";
    let sInp = document.createElement("input");
    sInp.id = "tagSearchInp";
    sInp.type = "text";
    sInp.placeholder = "🔍 搜尋快捷 Tag...";
    sInp.style.cssText = "width:100%;box-sizing:border-box;padding:8px 10px;border-radius:10px;border:1px solid #475569;background:transparent;color:inherit;font-size:14px";
    sInp.oninput = renderTagGrid;
    sWrap.appendChild(sInp);
    bd.parentNode.insertBefore(sWrap, bd);
  }
  let sInp = document.getElementById("tagSearchInp");
  if(sInp) sInp.value = "";
  renderTagGrid();
  m.style.display = "flex";
}
"""
# === [TAG_MODULE 4/4] END ===
