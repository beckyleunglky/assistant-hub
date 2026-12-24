# === START: tag_module.py (第 1 段 - 共用快捷 Tag 模組：GAS 讀取、新增、編輯與刪除引擎) ===
import time
from shared_core import get_hk_iso_str

def parse_tags_sheet(values, sheet_name="tags"):
    tags = []
    if not values or not isinstance(values, list) or len(values) < 2:
        return tags
    for idx, row in enumerate(values[1:], start=2):
        if not isinstance(row, list):
            continue
        tid = str(row[0]).strip() if len(row) > 0 else ""
        name = str(row[1]).strip() if len(row) > 1 else ""
        tpl = str(row[2]).strip() if len(row) > 2 else ""
        created = str(row[3]).strip() if len(row) > 3 else ""
        cat = str(row[4]).strip() if len(row) > 4 else "一般"
        if not name or tid.startswith("TagID"):
            continue
        tags.append({
            "row_id": f"{sheet_name}:{idx}",
            "id": tid or f"row_{idx}",
            "name": name,
            "template": tpl,
            "created": created,
            "category": cat or "一般"
        })
    return tags

def _clear_tags_cache(gas_client, sheet_name):
    if hasattr(gas_client, "cache") and isinstance(gas_client.cache, dict):
        gas_client.cache.pop(sheet_name, None)

def handle_tag_action(gas_client, sheet_name, body):
    sub = str(body.get("sub_action") or "save").strip()

    if sub == "delete":
        row_id = str(body.get("row_id") or "")
        if ":" not in row_id:
            return {"ok": False, "error": "Invalid row_id"}
        s_name, idx_str = row_id.split(":", 1)
        res = gas_client.post_json({
            "sheet": s_name,
            "action": "delete",
            "row_index": int(idx_str)
        })
        _clear_tags_cache(gas_client, sheet_name)
        if isinstance(res, dict) and res.get("ok") is False:
            return {"ok": False, "error": res.get("error", "刪除失敗")}
        return {"ok": True, "res": res}

    name = str(body.get("name") or "").strip()
    tpl = str(body.get("template") or "").strip()
    cat = str(body.get("category") or "一般").strip() or "一般"
    if not name or not tpl:
        return {"ok": False, "error": "請填寫 Tag 名稱及預設內容"}

    row_id = str(body.get("row_id") or "").strip()
    hk_now = get_hk_iso_str()[:16]

    if ":" in row_id:
        s_name, idx_str = row_id.split(":", 1)
        row_index = int(idx_str)
        tid = str(body.get("id") or f"tag_{int(time.time() * 1000)}").strip()
        created = str(body.get("created") or hk_now).strip()
        row = [tid, name, tpl, created, cat]
        res = gas_client.post_json({
            "sheet": s_name,
            "action": "update",
            "row_index": row_index,
            "row": row
        })
        _clear_tags_cache(gas_client, sheet_name)
        if isinstance(res, dict) and res.get("ok") is False:
            return {"ok": False, "error": res.get("error", "更新 Tag 失敗")}
        return {"ok": True, "res": res}

    new_id = f"tag_{int(time.time() * 1000)}"
    row = [new_id, name, tpl, hk_now, cat]
    res = gas_client.post_json({
        "sheet": sheet_name,
        "action": "append",
        "rows": [row]
    })
    _clear_tags_cache(gas_client, sheet_name)
    if isinstance(res, dict) and res.get("ok") is False:
        return {"ok": False, "error": res.get("error", "新增 Tag 失敗")}
    return {"ok": True, "id": new_id, "res": res}
# === END: tag_module.py (第 1 段 - 共用快捷 Tag 模組：GAS 讀取、新增、編輯與刪除引擎) ===


# === START: tag_module.py (第 2 段 - Tools 視窗與新增/編輯 Tag 專屬彈窗 HTML) ===
TAG_MODAL_HTML = """
<div id="tagModal" class="modal-mask hidden" style="z-index:1050;">
  <div class="modal-card" style="max-width:440px;">
    <div class="modal-hd" style="display:flex;align-items:center;gap:6px;margin-bottom:10px;">
      <span style="font-weight:800;font-size:16px;">🧰 Tools 快捷標籤</span>
      <button type="button" id="tagModeBtn" class="btn btn-sub btn-sm" style="margin-left:auto;" onclick="toggleTagManageMode()">⚙️ 管理</button>
      <button type="button" class="icon-btn" onclick="closeTagModal()">✕</button>
    </div>
    <div style="display:flex;flex-direction:column;gap:6px;margin-bottom:8px;">
      <input type="text" id="tagSearchInp" placeholder="🔍 搜尋標籤名稱或內容..." oninput="renderTagGrid()">
      <div id="tagCatBar" style="display:flex;gap:6px;overflow-x:auto;padding-bottom:2px;"></div>
    </div>
    <div id="tagList" style="max-height:55vh;overflow-y:auto;"></div>
  </div>
</div>

<div id="tagEditMask" class="modal-mask hidden" style="z-index:1100;">
  <div class="modal-card" style="max-width:380px;">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
      <span id="tagEditTitle" style="font-weight:800;font-size:15px;">✏️ 編輯 Tag</span>
      <button type="button" class="icon-btn" onclick="closeTagEditModal()">✕</button>
    </div>
    <input type="hidden" id="editTagRowId">
    <input type="hidden" id="editTagId">
    <input type="hidden" id="editTagCreated">
    <div style="display:flex;flex-direction:column;gap:8px;">
      <div>
        <div class="muted" style="font-size:12px;margin-bottom:3px;">Tag 名稱</div>
        <input type="text" id="editTagName" placeholder="例如：飲食紀錄、開支">
      </div>
      <div>
        <div class="muted" style="font-size:12px;margin-bottom:3px;">分類</div>
        <input type="text" id="editTagCat" placeholder="例如：生活、工作、一般">
      </div>
      <div>
        <div class="muted" style="font-size:12px;margin-bottom:3px;">預設內容模板</div>
        <textarea id="editTagTpl" rows="3" placeholder="點擊後自動填入的文字，例如：飲食："></textarea>
      </div>
      <div style="display:flex;gap:8px;margin-top:4px;">
        <button type="button" class="btn btn-sub" style="flex:1;" onclick="closeTagEditModal()">取消</button>
        <button type="button" class="btn" style="flex:1;" onclick="submitTagEdit()">💾 儲存更新</button>
      </div>
    </div>
  </div>
</div>
"""
# === END: tag_module.py (第 2 段 - Tools 視窗與新增/編輯 Tag 專屬彈窗 HTML) ===
# === START: tag_module.py (第 3 段 - 前端分類篩選、套用與網格渲染 JS) ===
TAG_JS_LOGIC = r"""
let tagManageMode = false;
let selectedTagCat = "全部";

function openTagManager() {
  const m = document.getElementById("tagModal");
  if (!m) return;
  const sInp = document.getElementById("tagSearchInp");
  if (sInp) sInp.value = "";
  updateTagModeBtn();
  renderTagGrid();
  m.classList.remove("hidden");
  m.style.display = "flex";
}

function closeTagModal() {
  const m = document.getElementById("tagModal");
  if (!m) return;
  m.classList.add("hidden");
  m.style.display = "none";
}

function toggleTagManageMode() {
  tagManageMode = !tagManageMode;
  updateTagModeBtn();
  renderTagGrid();
}

function updateTagModeBtn() {
  const b = document.getElementById("tagModeBtn");
  if (b) b.innerText = tagManageMode ? "✅ 完成" : "⚙️ 管理";
}

function applyCustomTag(tpl) {
  closeTagModal();
  const inp = document.getElementById("txt") || document.getElementById("intakeInput");
  if (!inp) return;
  inp.value = tpl;
  inp.focus();
  let pos = tpl.indexOf("：");
  if (pos === -1) pos = tpl.indexOf(":");
  if (pos !== -1 && inp.setSelectionRange) {
    inp.setSelectionRange(pos + 1, pos + 1);
  }
}

function renderTagCatBar() {
  const bar = document.getElementById("tagCatBar");
  if (!bar) return;
  const tags = (typeof DASH_DATA !== "undefined" && DASH_DATA.tags) ? DASH_DATA.tags : [];
  const cats = ["全部"];
  tags.forEach(t => {
    const c = (t.category || "一般").trim();
    if (c && !cats.includes(c)) cats.push(c);
  });
  if (!cats.includes(selectedTagCat)) selectedTagCat = "全部";
  bar.innerHTML = cats.map(c => {
    const act = selectedTagCat === c ? " active" : "";
    return '<button type="button" class="pill' + act + '" onclick="selectTagCat(\'' + c.replace(/'/g, "\\'") + '\')">' + c + '</button>';
  }).join("");
}

function selectTagCat(c) {
  selectedTagCat = c;
  renderTagGrid();
}

function renderTagGrid() {
  renderTagCatBar();
  const list = document.getElementById("tagList");
  const kwInp = document.getElementById("tagSearchInp");
  if (!list) return;
  const kw = kwInp ? kwInp.value.trim().toLowerCase() : "";
  const tags = (typeof DASH_DATA !== "undefined" && DASH_DATA.tags) ? DASH_DATA.tags : [];

  const filtered = tags.filter(t => {
    const catOk = selectedTagCat === "全部" || (t.category || "一般") === selectedTagCat;
    const kwOk = !kw || (t.name || "").toLowerCase().includes(kw) || (t.template || "").toLowerCase().includes(kw);
    return catOk && kwOk;
  });

  let html = '<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(112px,1fr));gap:8px;margin-top:4px;">';
  if (tagManageMode) {
    html += '<button type="button" class="btn" style="padding:10px 6px;font-size:13px;" onclick="openTagEditModal(null)">➕ 新增 Tag</button>';
  }

  filtered.forEach((tg, idx) => {
    const safeRowId = (tg.row_id || "").replace(/'/g, "\\'");
    if (!tagManageMode) {
      const safeTpl = (tg.template || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'").replace(/\n/g, "\\n");
      html += '<button type="button" class="btn btn-sub" style="padding:10px 6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;" title="' + (tg.template || "").replace(/"/g, "&quot;") + '" onclick="applyCustomTag(\'' + safeTpl + '\')">' + (tg.name || "") + '</button>';
    } else {
      html += '<div style="display:flex;flex-direction:column;gap:4px;padding:8px;border:1px solid var(--border);border-radius:10px;">'
        + '<div style="font-size:13px;font-weight:700;text-align:center;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">' + (tg.name || "") + '</div>'
        + '<div class="muted" style="font-size:11px;text-align:center;">' + (tg.category || "一般") + '</div>'
        + '<div style="display:flex;gap:4px;margin-top:2px;">'
        + '<button type="button" class="icon-btn" style="flex:1;padding:4px;" title="編輯" onclick="openTagEditModal(\'' + safeRowId + '\')">✏️</button>'
        + '<button type="button" class="icon-btn" style="flex:1;padding:4px;color:var(--danger);" title="刪除" onclick="deleteCustomTag(\'' + safeRowId + '\')">🗑️</button>'
        + '</div></div>';
    }
  });
  html += '</div>';

  if (!filtered.length && !tagManageMode) {
    list.innerHTML = '<div class="muted" style="text-align:center;padding:20px 0;">暫無符合的 Tag，按右上「⚙️ 管理」新增或編輯</div>';
  } else {
    list.innerHTML = html;
  }
}
"""
# === END: tag_module.py (第 3 段 - 前端分類篩選、套用與網格渲染 JS) ===


# === START: tag_module.py (第 4 段 - 前端新增/編輯 Tag 儲存更新與刪除 API 串接 JS) ===
TAG_JS_LOGIC += r"""
function openTagEditModal(rowId) {
  const mask = document.getElementById("tagEditMask");
  if (!mask) return;
  const tags = (typeof DASH_DATA !== "undefined" && DASH_DATA.tags) ? DASH_DATA.tags : [];
  const existing = rowId ? tags.find(x => x.row_id === rowId) : null;

  document.getElementById("tagEditTitle").innerText = existing ? "✏️ 編輯 Tag" : "➕ 新增 Tag";
  document.getElementById("editTagRowId").value = existing ? (existing.row_id || "") : "";
  document.getElementById("editTagId").value = existing ? (existing.id || "") : "";
  document.getElementById("editTagCreated").value = existing ? (existing.created || "") : "";
  document.getElementById("editTagName").value = existing ? (existing.name || "") : "";
  document.getElementById("editTagCat").value = existing
    ? (existing.category || "一般")
    : (selectedTagCat !== "全部" ? selectedTagCat : "一般");
  document.getElementById("editTagTpl").value = existing ? (existing.template || "") : "";

  mask.classList.remove("hidden");
  mask.style.display = "flex";
}

function closeTagEditModal() {
  const mask = document.getElementById("tagEditMask");
  if (!mask) return;
  mask.classList.add("hidden");
  mask.style.display = "none";
}

async function submitTagEdit() {
  const row_id = document.getElementById("editTagRowId").value.trim();
  const id = document.getElementById("editTagId").value.trim();
  const created = document.getElementById("editTagCreated").value.trim();
  const name = document.getElementById("editTagName").value.trim();
  const category = document.getElementById("editTagCat").value.trim() || "一般";
  const template = document.getElementById("editTagTpl").value.trim();

  if (!name || !template) {
    return alert("請填寫 Tag 名稱及預設內容模板");
  }

  closeTagEditModal();
  if (typeof setSync === "function") setSync("儲存 Tag...");
  try {
    const res = await fetch(BASE_PATH + "/api/tags", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({
        sub_action: "save",
        row_id,
        id,
        created,
        name,
        category,
        template
      })
    });
    const out = await res.json();
    if (!out.ok) {
      if (typeof setSync === "function") setSync("儲存失敗", false);
      return alert("儲存 Tag 失敗：" + (out.error || "未知錯誤"));
    }
    if (typeof loadDash === "function") {
      await loadDash(true);
    }
    renderTagGrid();
    if (typeof setSync === "function") setSync("已同步");
  } catch (e) {
    if (typeof setSync === "function") setSync("連線失敗", false);
    alert("連線失敗，請重試");
  }
}

async function deleteCustomTag(rowId) {
  const tags = (typeof DASH_DATA !== "undefined" && DASH_DATA.tags) ? DASH_DATA.tags : [];
  const tg = tags.find(x => x.row_id === rowId);
  if (!tg) return;
  if (!confirm("確定要刪除 Tag「" + tg.name + "」嗎？")) return;

  if (typeof setSync === "function") setSync("刪除 Tag...");
  try {
    const res = await fetch(BASE_PATH + "/api/tags", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ sub_action: "delete", row_id: rowId })
    });
    const out = await res.json();
    if (!out.ok) {
      if (typeof setSync === "function") setSync("刪除失敗", false);
      return alert("刪除失敗：" + (out.error || "未知錯誤"));
    }
    if (typeof loadDash === "function") {
      await loadDash(true);
    }
    renderTagGrid();
    if (typeof setSync === "function") setSync("已同步");
  } catch (e) {
    if (typeof setSync === "function") setSync("連線失敗", false);
    alert("連線失敗，請重試");
  }
}
"""
# === END: tag_module.py (第 4 段 - 前端新增/編輯 Tag 儲存更新與刪除 API 串接 JS) ===

