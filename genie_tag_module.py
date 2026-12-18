# === [TAG_MODULE 1/4] START ===
# 【功能備註】Genie 獨立自訂快捷 Tag 模組（第1段：Google Sheets tags 5欄雲端讀寫與分類支援）
import time
from datetime import datetime
import pytz
from flask import Blueprint, request, jsonify

tag_bp = Blueprint("tag_bp", __name__)

def _get_tags_ws(sh):
    from genie_app import get_ws_ci
    ws = get_ws_ci(sh, "tags")
    if not ws:
        ws = sh.add_worksheet(title="tags", rows=500, cols=5)
        ws.append_row(["TagID", "Tag名稱", "預設欄位模板", "建立時間", "分類"], value_input_option="USER_ENTERED")
    return ws

def get_cloud_tags(sh=None):
    from genie_app import get_sheet, col_val
    sh = sh or get_sheet()
    ws = _get_tags_ws(sh)
    rows = ws.get_all_values()
    out = list()
    for idx, r in enumerate(rows[1:], start=2):
        tid = col_val(r, 0)
        name = col_val(r, 1)
        tpl = col_val(r, 2)
        cat = col_val(r, 4) or "一般"
        if not tid or not name or tid.startswith("TagID"):
            continue
        out.append({"row_index": idx, "id": tid, "name": name, "template": tpl, "category": cat})
    return out

def save_cloud_tag(tid, name, tpl, cat="一般"):
    from genie_app import get_sheet, col_val, invalidate_sheet_cache
    sh = get_sheet()
    ws = _get_tags_ws(sh)
    rows = ws.get_all_values()
    hk_now = datetime.now(pytz.timezone("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M")
    cat_clean = str(cat or "一般").strip() or "一般"
    for idx, r in enumerate(rows[1:], start=2):
        if col_val(r, 0) == tid:
            ws.update_cell(idx, 2, name)
            ws.update_cell(idx, 3, tpl)
            ws.update_cell(idx, 5, cat_clean)
            invalidate_sheet_cache("tags")
            return get_cloud_tags(sh)
    new_id = tid or f"tag_{int(time.time() * 1000)}"
    ws.append_row([new_id, name, tpl, hk_now, cat_clean], value_input_option="USER_ENTERED")
    invalidate_sheet_cache("tags")
    return get_cloud_tags(sh)

def delete_cloud_tag(tid):
    from genie_app import get_sheet, col_val, invalidate_sheet_cache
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
# 【功能備註】Genie 獨立自訂快捷 Tag 模組（第2段：/api/tags 讀取、含分類新增修改與刪除路由）
@tag_bp.route("/api/tags")
def api_tags():
    from genie_app import check_pin
    if not check_pin(request.args.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        return jsonify({"tags": get_cloud_tags()})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@tag_bp.route("/api/tag_save", methods=["POST"])
def api_tag_save():
    from genie_app import check_pin
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    tid = str(data.get("id", "")).strip()
    name = str(data.get("name", "")).strip()
    tpl = str(data.get("template", "")).strip()
    cat = str(data.get("category", "一般")).strip() or "一般"
    if not name or not tpl:
        return jsonify({"error": "請填寫 Tag 名稱及預設模板"}), 400
    try:
        return jsonify({"tags": save_cloud_tag(tid, name, tpl, cat)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@tag_bp.route("/api/tag_delete", methods=["POST"])
def api_tag_delete():
    from genie_app import check_pin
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
# 【功能備註】Genie 獨立快捷工具模組（第3段：前端 TAG_JS 雲端同步、Stat融入分類列與光標填入）
TAG_JS = """
let customTags = new Array();
let tagManageMode = false;
let selectedTagCat = "全部";
const STAT_TOOLS = [
  {name: "🥗 Diet", cmd: "Diet"},
  {name: "🩺 Body", cmd: "Body"},
  {name: "💸 Expense", cmd: "Expense"},
  {name: "✨ Skin", cmd: "Skin"},
  {name: "📦 Stock", cmd: "Inventory"}
];
try { customTags = JSON.parse(localStorage.getItem("butler_custom_tags") || "[]"); } catch(e) { customTags = new Array(); }

async function loadCloudTags(){
  try {
    let r = await fetch("/genie/api/tags?pin=" + encodeURIComponent(pin || ""), {cache: "no-store"});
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

function renderTagCatBar(){
  let bar = document.getElementById("tagCatBar");
  if(!bar) return;
  let cats = ["全部", "📊 Stat"];
  customTags.forEach(t => { let c = (t.category || "一般").trim(); if(c && !cats.includes(c)) cats.push(c); });
  if(!cats.includes(selectedTagCat)) selectedTagCat = "全部";
  bar.innerHTML = "";
  cats.forEach(c => {
    let b = document.createElement("button");
    b.className = "chip" + (selectedTagCat === c ? " ok" : "");
    b.style.cssText = "padding:4px 10px;font-size:12px;flex:0 0 auto";
    b.innerText = c;
    b.onclick = () => { selectedTagCat = c; renderTagGrid(); };
    bar.appendChild(b);
  });
}
"""
# === [TAG_MODULE 3/4] END ===






# === [TAG_MODULE 4/4] START ===
# 【功能備註】Genie 獨立快捷工具模組（第4段：前端 TAG_JS Tools網格視窗與精簡捷徑管理）
TAG_JS += """
function closeTagModal(){
  let m = document.getElementById("tagModal");
  if(m) m.style.display = "none";
}

async function addOrEditTag(existing){
  let name = prompt("1/3 捷徑名稱：", existing ? existing.name : "");
  if(name === null || !name.trim()) return;
  let defCat = existing ? (existing.category || "一般") : (selectedTagCat !== "全部" && selectedTagCat !== "📊 Stat" ? selectedTagCat : "一般");
  let cat = prompt("2/3 捷徑分類：", defCat);
  if(cat === null) return;
  let tpl = prompt("3/3 捷徑內容：", existing ? existing.template : "");
  if(tpl === null || !tpl.trim()) return;
  try {
    let r = await fetch("/genie/api/tag_save", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: pin, id: existing ? existing.id : "", name: name.trim(), category: cat.trim() || "一般", template: tpl.trim()})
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
  try { ok = confirm("⚠️ 確定要刪除捷徑「" + tg.name + "」嗎？"); } catch(e) { ok = true; }
  if(!ok) return;
  try {
    let r = await fetch("/genie/api/tag_delete", {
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
  renderTagCatBar();
  let list = document.getElementById("tagList");
  let kwInp = document.getElementById("tagSearchInp");
  if(!list) return;
  let kw = kwInp ? kwInp.value.trim().toLowerCase() : "";
  list.innerHTML = "";
  let grid = document.createElement("div");
  grid.style.cssText = "display:grid;grid-template-columns:repeat(auto-fill,minmax(108px,1fr));gap:8px;margin-top:4px";

  if(tagManageMode){
    let addBtn = document.createElement("button");
    addBtn.className = "chip ok";
    addBtn.style.cssText = "width:100%;padding:10px 6px;font-weight:bold;white-space:nowrap;overflow:hidden;text-overflow:ellipsis";
    addBtn.innerText = "➕ 新增捷徑";
    addBtn.onclick = () => addOrEditTag(null);
    grid.appendChild(addBtn);
  }

  let hasAny = false;
  if(!tagManageMode && (selectedTagCat === "全部" || selectedTagCat === "📊 Stat")){
    STAT_TOOLS.forEach(st => {
      if(kw && !st.name.toLowerCase().includes(kw) && !st.cmd.toLowerCase().includes(kw)) return;
      hasAny = true;
      let btn = document.createElement("button");
      btn.className = "chip";
      btn.style.cssText = "width:100%;padding:10px 6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis";
      btn.innerText = st.name;
      btn.onclick = () => { closeTagModal(); runSummary(st.cmd); };
      grid.appendChild(btn);
    });
  }

  if(selectedTagCat !== "📊 Stat"){
    let filtered = customTags.filter(t => {
      let catOk = selectedTagCat === "全部" || (t.category || "一般") === selectedTagCat;
      let kwOk = !kw || t.name.toLowerCase().includes(kw) || t.template.toLowerCase().includes(kw) || (t.category || "").toLowerCase().includes(kw);
      return catOk && kwOk;
    });
    filtered.forEach(tg => {
      hasAny = true;
      if(!tagManageMode){
        let btn = document.createElement("button");
        btn.className = "chip";
        btn.style.cssText = "width:100%;padding:10px 6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis";
        btn.title = "[" + (tg.category || "一般") + "] " + tg.name + " → " + tg.template;
        btn.innerText = tg.name;
        btn.onclick = () => applyCustomTag(tg.template);
        grid.appendChild(btn);
      } else {
        let card = document.createElement("div");
        card.style.cssText = "display:flex;flex-direction:column;gap:4px;padding:6px;border:1px solid #475569;border-radius:10px";
        let nm = document.createElement("div");
        nm.style.cssText = "font-size:13px;font-weight:bold;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;text-align:center";
        nm.innerText = tg.name;
        let sub = document.createElement("div");
        sub.style.cssText = "font-size:11px;color:#94a3b8;text-align:center";
        sub.innerText = tg.category || "一般";
        let act = document.createElement("div");
        act.style.cssText = "display:flex;gap:4px";
        let eb = document.createElement("button");
        eb.className = "p-btn"; eb.style.flex = "1"; eb.innerText = "✏️";
        eb.onclick = () => addOrEditTag(tg);
        let db = document.createElement("button");
        db.className = "p-btn del"; db.style.flex = "1"; db.innerText = "🗑️";
        db.onclick = () => deleteCustomTag(tg);
        act.appendChild(eb); act.appendChild(db);
        card.appendChild(nm); card.appendChild(sub); card.appendChild(act);
        grid.appendChild(card);
      }
    });
  }

  if(!hasAny && !tagManageMode){
    let empty = document.createElement("div");
    empty.style.cssText = "text-align:center;color:#94a3b8;font-size:13px;padding:18px 0";
    empty.innerText = kw ? "找不到符合的捷徑" : "此分類暫無捷徑，按右上角「⚙️ 管理」新增";
    list.appendChild(empty);
  } else {
    list.appendChild(grid);
  }
}

function openTagManager(){
  let m = document.getElementById("tagModal");
  if(!m) return;
  let hd = m.querySelector(".modal-hd");
  if(hd){
    let titleSpan = hd.querySelector("span");
    if(titleSpan) titleSpan.innerText = "🧰 Tools";
    if(!document.getElementById("tagModeBtn")){
      let mBtn = document.createElement("button");
      mBtn.id = "tagModeBtn"; mBtn.className = "p-btn"; mBtn.style.marginLeft = "auto"; mBtn.style.marginRight = "6px";
      mBtn.onclick = () => { tagManageMode = !tagManageMode; mBtn.innerText = tagManageMode ? "✅ 完成" : "⚙️ 管理"; renderTagGrid(); };
      hd.insertBefore(mBtn, hd.lastElementChild);
    }
  }
  let mBtn = document.getElementById("tagModeBtn");
  if(mBtn) mBtn.innerText = tagManageMode ? "✅ 完成" : "⚙️ 管理";

  let bd = document.getElementById("tagList");
  if(bd && !document.getElementById("tagSearchInp")){
    let topBox = document.createElement("div");
    topBox.style.cssText = "display:flex;flex-direction:column;gap:6px;margin-bottom:8px";
    let sInp = document.createElement("input");
    sInp.id = "tagSearchInp"; sInp.type = "text"; sInp.placeholder = "🔍 Search Tools...";
    sInp.style.cssText = "width:100%;box-sizing:border-box;padding:8px 10px;border-radius:10px;border:1px solid #475569;background:transparent;color:inherit;font-size:14px";
    sInp.oninput = renderTagGrid;
    let cBar = document.createElement("div");
    cBar.id = "tagCatBar";
    cBar.style.cssText = "display:flex;gap:6px;overflow-x:auto;padding-bottom:2px";
    topBox.appendChild(sInp); topBox.appendChild(cBar);
    bd.parentNode.insertBefore(topBox, bd);
  }
  let sInp = document.getElementById("tagSearchInp");
  if(sInp) sInp.value = "";
  renderTagGrid();
  m.style.display = "flex";
}
"""
# === [TAG_MODULE 4/4] END ===
