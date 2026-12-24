# === START: tag_module.py (第 1 段 - 共用 Tag 後端讀取、新增、編輯與刪除引擎) ===
import time
from shared_core import get_hk_iso_str

def parse_tags_sheet(values):
    tags = []
    if not values or not isinstance(values, list) or len(values) < 2:
        return tags
    for row in values[1:]:
        if not isinstance(row, list) or not row:
            continue
        tid = str(row[0]).strip() if len(row) > 0 else ""
        name = str(row[1]).strip() if len(row) > 1 else ""
        tpl = str(row[2]).strip() if len(row) > 2 else ""
        created = str(row[3]).strip() if len(row) > 3 else ""
        cat = str(row[4]).strip() if len(row) > 4 else ""
        if not name or tid.startswith("TagID"):
            continue
        tags.append({
            "id": tid,
            "name": name,
            "template": tpl or name,
            "created": created,
            "category": cat
        })
    return tags

def handle_tag_action(gas_client, sheet_name, body):
    sub = str(body.get("sub_action") or "add").strip()
    values = gas_client.read_sheet(sheet_name, use_cache=False) or []

    if sub == "delete":
        tag_id = str(body.get("id") or "").strip()
        for idx, row in enumerate(values[1:], start=2):
            if row and str(row[0]).strip() == tag_id:
                res = gas_client.post_json({"sheet": sheet_name, "action": "delete", "row_index": idx})
                return {"ok": True, "res": res}
        return {"ok": False, "error": "Tag not found"}

    name = str(body.get("name") or "").strip()
    template = str(body.get("template") or "").strip() or name
    category = str(body.get("category") or "").strip()
    if not name:
        return {"ok": False, "error": "請輸入按鈕名稱"}

    if sub == "update":
        tag_id = str(body.get("id") or "").strip()
        for idx, row in enumerate(values[1:], start=2):
            if row and str(row[0]).strip() == tag_id:
                created = row[3] if len(row) > 3 else get_hk_iso_str()[:16]
                res = gas_client.post_json({
                    "sheet": sheet_name,
                    "action": "update",
                    "row_index": idx,
                    "row": [tag_id, name, template, created, category]
                })
                return {"ok": True, "res": res}
        return {"ok": False, "error": "Tag not found"}

    new_id = f"tag_{int(time.time() * 1000)}"
    created_at = str(body.get("client_time") or get_hk_iso_str()[:16]).strip()
    row = [new_id, name, template, created_at, category]
    res = gas_client.post_json({"sheet": sheet_name, "action": "append", "rows": [row]})
    return {"ok": True, "res": res}
# === END: tag_module.py (第 1 段 - 共用 Tag 後端讀取、新增、編輯與刪除引擎) ===

# === START: tag_module.py (第 2 段 - 共用 Tag 管理彈窗 HTML) ===
TAG_MODAL_HTML = r'''
<div id="tagMask" class="modal-mask hidden">
  <div class="modal-box" style="max-width:460px;">
    <div style="font-size:16px;font-weight:800;margin-bottom:8px;">🏷️ 常用字眼 Tag 管理</div>
    <input type="hidden" id="editTagId" value="">
    <div class="row">
      <input type="text" id="newTagName" placeholder="按鈕名稱（如：早餐 / 水吧發熱線）">
      <input type="text" id="newTagCat" placeholder="分類（如：食 / 維修）" style="max-width:140px;">
    </div>
    <div class="row">
      <input type="text" id="newTagTpl" placeholder="填入模板（如：早餐 乳酪：g ）">
      <button type="button" id="tagSubmitBtn" class="btn btn-sm" style="width:auto;white-space:nowrap;" onclick="addNewTag()">新增</button>
      <button type="button" id="tagCancelEditBtn" class="btn btn-sub btn-sm hidden" style="width:auto;white-space:nowrap;" onclick="cancelEditTag()">取消</button>
    </div>
    <div id="tagManageList" style="max-height:220px;overflow-y:auto;margin-top:8px;border-top:1px solid var(--border);padding-top:6px;"></div>
    <div class="row" style="margin-top:10px;margin-bottom:0;justify-content:flex-end;">
      <button class="btn btn-sub btn-sm" onclick="toggleTagModal(false)">關閉</button>
    </div>
  </div>
</div>
'''
# === END: tag_module.py (第 2 段 - 共用 Tag 管理彈窗 HTML) ===

# === START: tag_module.py (第 3 段 - 共用 Tag 前端分類展開、光標定位與增刪改 JS) ===
TAG_JS_LOGIC = r'''
let ACTIVE_TAG_CAT = "";
let ACTIVE_CAL_TAG_CAT = "";

function toggleTagModal(show) {
  const m = document.getElementById("tagMask");
  if (!m) return;
  if (show) {
    cancelEditTag();
    renderTagManageList();
    m.classList.remove("hidden");
  } else {
    m.classList.add("hidden");
  }
}

function _fillTargetInput(box, tpl) {
  if (!box) return;
  const isTextarea = box.tagName === "TEXTAREA";
  const cur = box.value;
  const prefix = (isTextarea && cur && !cur.endsWith("\n")) ? cur + "\n" : cur;
  box.value = prefix + tpl;
  box.focus();
  const c1 = tpl.indexOf("：");
  const c2 = tpl.indexOf(":");
  let pos = -1;
  if (c1 !== -1 && c2 !== -1) pos = Math.min(c1, c2);
  else if (c1 !== -1) pos = c1;
  else if (c2 !== -1) pos = c2;
  if (pos !== -1 && box.setSelectionRange) {
    const targetPos = prefix.length + pos + 1;
    box.setSelectionRange(targetPos, targetPos);
  }
}

function toggleTagCategory(cat) {
  const chipEl = document.getElementById("tagChipList");
  if (!chipEl) return;
  if (ACTIVE_TAG_CAT === cat) {
    ACTIVE_TAG_CAT = "";
    chipEl.classList.add("hidden");
    renderTags();
    return;
  }
  ACTIVE_TAG_CAT = cat;
  renderTags();
  const tags = DASH_DATA.tags || [];
  const matched = tags.map((t, i) => ({ ...t, _idx: i }))
    .filter(t => (t.category || "未分類") === cat);
  chipEl.innerHTML = matched.map(t =>
    '<button type="button" class="pill" style="padding:4px 10px;" onclick="applyTagTemplate(' + t._idx + ')">' + t.name + '</button>'
  ).join("");
  chipEl.classList.remove("hidden");
}

function applyTagTemplate(idx) {
  const tg = (DASH_DATA.tags || [])[idx];
  if (!tg) return;
  _fillTargetInput(document.getElementById("smartInput"), tg.template || tg.name || "");
  ACTIVE_TAG_CAT = "";
  const chipEl = document.getElementById("tagChipList");
  if (chipEl) chipEl.classList.add("hidden");
  renderTags();
}

function toggleCalTagCategory(cat) {
  const chipEl = document.getElementById("calTagChipList");
  if (!chipEl) return;
  if (ACTIVE_CAL_TAG_CAT === cat) {
    ACTIVE_CAL_TAG_CAT = "";
    chipEl.classList.add("hidden");
    renderTags();
    return;
  }
  ACTIVE_CAL_TAG_CAT = cat;
  renderTags();
  const tags = DASH_DATA.tags || [];
  const matched = tags.map((t, i) => ({ ...t, _idx: i }))
    .filter(t => (t.category || "未分類") === cat);
  chipEl.innerHTML = matched.map(t =>
    '<button type="button" class="pill" style="padding:4px 10px;" onclick="applyCalTagTemplate(' + t._idx + ')">' + t.name + '</button>'
  ).join("");
  chipEl.classList.remove("hidden");
}

function applyCalTagTemplate(idx) {
  const tg = (DASH_DATA.tags || [])[idx];
  if (!tg) return;
  const calInp = document.getElementById("calTitleInput") || document.getElementById("newEventTitle") || document.querySelector("#page-cal input[type='text']");
  _fillTargetInput(calInp, tg.template || tg.name || "");
  ACTIVE_CAL_TAG_CAT = "";
  const chipEl = document.getElementById("calTagChipList");
  if (chipEl) chipEl.classList.add("hidden");
  renderTags();
}

function renderTags() {
  const tags = DASH_DATA.tags || [];
  const cats = [...new Set(tags.map(t => t.category || "未分類"))];

  const catEl = document.getElementById("tagCatList");
  if (catEl) {
    if (!tags.length) {
      catEl.innerHTML = '<span class="muted">暫無常用字眼，按右上「+ 管理 Tag」新增</span>';
    } else {
      catEl.innerHTML = cats.map(c => {
        const isAct = ACTIVE_TAG_CAT === c ? " active" : "";
        return '<button type="button" class="pill' + isAct + '" style="padding:4px 12px;" onclick="toggleTagCategory(\'' + c.replace(/'/g, "\\'") + '\')">' + c + '</button>';
      }).join("");
    }
  }

  const calCatEl = document.getElementById("calTagCatList");
  if (calCatEl) {
    if (!tags.length) {
      calCatEl.innerHTML = '<span class="muted">暫無常用字眼，按右上「+ 管理 Tag」新增</span>';
    } else {
      calCatEl.innerHTML = cats.map(c => {
        const isAct = ACTIVE_CAL_TAG_CAT === c ? " active" : "";
        return '<button type="button" class="pill' + isAct + '" style="padding:4px 12px;" onclick="toggleCalTagCategory(\'' + c.replace(/'/g, "\\'") + '\')">' + c + '</button>';
      }).join("");
    }
  }
}

function startEditTag(tagId) {
  const tg = (DASH_DATA.tags || []).find(x => x.id === tagId);
  if (!tg) return;
  document.getElementById("editTagId").value = tg.id || "";
  document.getElementById("newTagName").value = tg.name || "";
  document.getElementById("newTagCat").value = tg.category || "";
  document.getElementById("newTagTpl").value = tg.template || "";
  const btn = document.getElementById("tagSubmitBtn");
  if (btn) btn.textContent = "儲存";
  const cBtn = document.getElementById("tagCancelEditBtn");
  if (cBtn) cBtn.classList.remove("hidden");
  document.getElementById("newTagName").focus();
}

function cancelEditTag() {
  const idEl = document.getElementById("editTagId");
  if (idEl) idEl.value = "";
  const nEl = document.getElementById("newTagName");
  if (nEl) nEl.value = "";
  const cEl = document.getElementById("newTagCat");
  if (cEl) cEl.value = "";
  const tEl = document.getElementById("newTagTpl");
  if (tEl) tEl.value = "";
  const btn = document.getElementById("tagSubmitBtn");
  if (btn) btn.textContent = "新增";
  const cBtn = document.getElementById("tagCancelEditBtn");
  if (cBtn) cBtn.classList.add("hidden");
}

function renderTagManageList() {
  const listEl = document.getElementById("tagManageList");
  if (!listEl) return;
  const tags = DASH_DATA.tags || [];
  if (!tags.length) {
    listEl.innerHTML = '<div class="muted">暫無 Tag 模板</div>';
    return;
  }
  listEl.innerHTML = tags.map(t => {
    const safeId = (t.id || "").replace(/'/g, "\\'");
    return '<div class="list-item"><div style="flex:1;min-width:0;"><div style="font-weight:700;font-size:13px;">' + t.name + ' <span class="badge">' + (t.category || "未分類") + '</span></div><div class="muted" style="margin-top:2px;word-break:break-all;">' + (t.template || "") + '</div></div><div style="display:flex;gap:4px;flex-shrink:0;"><button type="button" class="btn btn-sub btn-sm" onclick="startEditTag(\'' + safeId + '\')">編輯</button><button type="button" class="btn btn-danger btn-sm" onclick="deleteTag(\'' + safeId + '\')">刪除</button></div></div>';
  }).join("");
}

async function addNewTag() {
  const editId = document.getElementById("editTagId").value.trim();
  const name = document.getElementById("newTagName").value.trim();
  const template = document.getElementById("newTagTpl").value.trim();
  const category = document.getElementById("newTagCat").value.trim();
  if (!name) return alert("請輸入按鈕名稱");
  setSync(editId ? "更新 Tag..." : "新增 Tag...");
  const payload = editId
    ? { sub_action: "update", id: editId, name, template: template || name, category }
    : { sub_action: "add", name, template: template || name, category };
  const res = await fetch(BASE_PATH + "/api/tags", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify(payload)
  });
  const out = await res.json();
  if (!out.ok) {
    setSync("操作失敗", false);
    return alert(out.error || "儲存失敗");
  }
  cancelEditTag();
  await loadDash(true);
  renderTagManageList();
}

async function deleteTag(tagId) {
  if (!confirm("確定刪除此 Tag？")) return;
  setSync("刪除 Tag...");
  const res = await fetch(BASE_PATH + "/api/tags", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "delete", id: tagId })
  });
  const out = await res.json();
  if (!out.ok) {
    setSync("刪除失敗", false);
    return alert(out.error || "刪除失敗");
  }
  await loadDash(true);
  renderTagManageList();
}
'''
# === END: tag_module.py (第 3 段 - 共用 Tag 前端分類展開、光標定位與增刪改 JS) ===

