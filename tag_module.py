# tag_module.py — shared quick-phrase Tag engine (Genie + Ops).
#
# Sheet layout (legacy positional): [id, name, template, created, category]
# Unknown actions are errors (never silently treated as add); empty IDs
# are rejected; deletes/updates only ever touch this module's own sheet
# and a validated in-bounds row; every GAS result is checked.
import time

from shared_core import get_hk_iso_str
from hub_common import validate_delete, gas_ok

_ACTIONS = ("add", "update", "delete")
_HEADER_IDS = {"tagid", "id", "編號"}


def _err(msg, status=400):
    return {"ok": False, "error": msg, "status": status}


def _cell(row, idx):
    if not isinstance(row, (list, tuple)) or idx >= len(row):
        return ""
    return str(row[idx] if row[idx] is not None else "").strip()


def parse_tags_sheet(values):
    tags = []
    if not values or not isinstance(values, list) or len(values) < 2:
        return tags
    for idx, row in enumerate(values[1:], start=2):
        if not isinstance(row, (list, tuple)) or not row:
            continue
        tid = _cell(row, 0)
        name = _cell(row, 1)
        if not name or tid.lower() in _HEADER_IDS or tid.startswith("TagID"):
            continue
        tags.append({
            "id": tid,
            "record_id": tid,
            "row_index": idx,
            "name": name,
            "template": _cell(row, 2) or name,
            "created": _cell(row, 3),
            "category": _cell(row, 4),
        })
    return tags


def _read_values(gas_client, sheet_name):
    try:
        result = gas_client.read_sheet_result(sheet_name, use_cache=False)
    except Exception:
        return None, "讀取 Tag 失敗，請稍後再試"
    if not isinstance(result, dict) or not result.get("ok"):
        return None, "讀取 Tag 失敗，請稍後再試"
    rows = result.get("rows") or []
    return [list(r) if isinstance(r, (list, tuple)) else r for r in rows], None


def _post(gas_client, payload, fail_msg="儲存失敗，請稍後再試"):
    try:
        res = gas_client.post_json(payload)
    except Exception:
        return None, fail_msg
    if not gas_ok(res):
        return None, fail_msg
    return res, None


def _find_tag_row(values, tag_id):
    for idx, row in enumerate(values[1:], start=2):
        if isinstance(row, list) and _cell(row, 0) == tag_id:
            return idx
    return None


def _validate_tag_fields(body):
    name = str(body.get("name") or "").strip()
    template = str(body.get("template") or "").strip() or name
    category = str(body.get("category") or "").strip()
    if not name:
        return None, "請輸入按鈕名稱"
    if len(name) > 100 or len(template) > 1000 or len(category) > 50:
        return None, "Tag 內容太長"
    return {"name": name, "template": template, "category": category}, None


def handle_tag_action(gas_client, sheet_name, body):
    if not isinstance(body, dict):
        return _err("請求格式無效")
    sub = str(body.get("sub_action") or "").strip()
    if sub not in _ACTIONS:
        return _err("未知操作")

    values, rerr = _read_values(gas_client, sheet_name)
    if rerr:
        return _err(rerr, 502)
    if not values:
        values = [["id", "name", "template", "created", "category"]]

    if sub == "delete":
        tag_id = str(body.get("id") or body.get("record_id") or "").strip()
        if not tag_id:
            return _err("缺少 Tag ID")
        idx = _find_tag_row(values, tag_id)
        if idx is None:
            return _err("Tag 不存在", 404)
        verr = validate_delete(sheet_name, idx, {sheet_name}, len(values))
        if verr:
            return _err(verr)
        _res, perr = _post(gas_client, {
            "sheet": sheet_name, "action": "delete", "row_index": idx,
        }, "刪除 Tag 失敗，請稍後再試")
        if perr:
            return _err(perr, 502)
        return {"ok": True}

    clean, verr = _validate_tag_fields(body)
    if verr:
        return _err(verr)

    if sub == "update":
        tag_id = str(body.get("id") or body.get("record_id") or "").strip()
        if not tag_id:
            return _err("缺少 Tag ID")
        idx = _find_tag_row(values, tag_id)
        if idx is None:
            return _err("Tag 不存在", 404)
        row = list(values[idx - 1])  # preserve extra columns
        while len(row) < 5:
            row.append("")
        row[0] = tag_id
        row[1] = clean["name"]
        row[2] = clean["template"]
        if not str(row[3]).strip():
            row[3] = get_hk_iso_str()[:16]
        row[4] = clean["category"]
        _res, perr = _post(gas_client, {
            "sheet": sheet_name, "action": "update",
            "row_index": idx, "row": row,
        }, "更新 Tag 失敗，請稍後再試")
        if perr:
            return _err(perr, 502)
        return {"ok": True, "id": tag_id}

    new_id = f"tag_{int(time.time() * 1000)}"
    created_at = str(body.get("client_time") or get_hk_iso_str()[:16]).strip()[:32]
    width = max(len(values[0]) if values else 0, 5)
    row = [""] * width
    row[0] = new_id
    row[1] = clean["name"]
    row[2] = clean["template"]
    row[3] = created_at
    row[4] = clean["category"]
    _res, perr = _post(gas_client, {
        "sheet": sheet_name, "action": "append", "rows": [row],
    }, "新增 Tag 失敗，請稍後再試")
    if perr:
        return _err(perr, 502)
    return {"ok": True, "id": new_id}


# ------------------------------------------------------------------ HTML
TAG_MODAL_HTML = r'''
<div id="tagMask" class="modal-mask hidden">
  <div class="modal-box" style="max-width:460px;">
    <div style="font-size:16px;font-weight:800;margin-bottom:8px;">🏷️ 常用字眼 Tag 管理</div>
    <input type="hidden" id="editTagId" value="">
    <div class="row">
      <input type="text" id="newTagName" maxlength="100" placeholder="按鈕名稱（如：早餐 / 水吧發熱線）">
      <input type="text" id="newTagCat" maxlength="50" placeholder="分類（如：食 / 維修）" style="max-width:140px;">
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

# ------------------------------------------------------------------ JS
_ESCAPE_GUARD_JS = r'''
if (typeof escapeHtml === "undefined") {
  var escapeHtml = function (v) { return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) { return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]; }); };
}
if (typeof escapeAttr === "undefined") { var escapeAttr = function (v) { return escapeHtml(v); }; }
if (typeof safeUrl === "undefined") { var safeUrl = function (v) { var s = String(v || "").trim(); return /^https:\/\//i.test(s) ? s : ""; }; }
function _jsArg(v) { return escapeAttr(JSON.stringify(String(v == null ? "" : v))); }
'''

TAG_JS_LOGIC = _ESCAPE_GUARD_JS + r'''
let ACTIVE_TAG_CAT = "";
let ACTIVE_CAL_TAG_CAT = "";
let TAG_BUSY = false;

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

function _tagChipsHtml(cat, applyFn) {
  return (DASH_DATA.tags || []).map((t, i) => ({ ...t, _idx: i }))
    .filter(t => (t.category || "未分類") === cat)
    .map(t => '<button type="button" class="pill" style="padding:4px 10px;" onclick="' + applyFn + '(' + t._idx + ')">' + escapeHtml(t.name || "") + '</button>')
    .join("");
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
  chipEl.innerHTML = _tagChipsHtml(cat, "applyTagTemplate");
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
  chipEl.innerHTML = _tagChipsHtml(cat, "applyCalTagTemplate");
  chipEl.classList.remove("hidden");
}

function applyCalTagTemplate(idx) {
  const tg = (DASH_DATA.tags || [])[idx];
  if (!tg) return;
  const calInp = document.getElementById("calTitle")
    || document.getElementById("calTitleInput")
    || document.getElementById("newEventTitle")
    || document.querySelector("#page-cal input[type='text']");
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
    catEl.innerHTML = !tags.length
      ? '<span class="muted">暫無常用字眼，按右上「+ 管理 Tag」新增</span>'
      : cats.map(c => {
          const isAct = ACTIVE_TAG_CAT === c ? " active" : "";
          return '<button type="button" class="pill' + isAct + '" style="padding:4px 12px;" onclick="toggleTagCategory(' + _jsArg(c) + ')">' + escapeHtml(c) + '</button>';
        }).join("");
  }
  const calCatEl = document.getElementById("calTagCatList");
  if (calCatEl) {
    calCatEl.innerHTML = !tags.length
      ? '<span class="muted">暫無常用字眼，按右上「+ 管理 Tag」新增</span>'
      : cats.map(c => {
          const isAct = ACTIVE_CAL_TAG_CAT === c ? " active" : "";
          return '<button type="button" class="pill' + isAct + '" style="padding:4px 12px;" onclick="toggleCalTagCategory(' + _jsArg(c) + ')">' + escapeHtml(c) + '</button>';
        }).join("");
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
  ["editTagId", "newTagName", "newTagCat", "newTagTpl"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.value = "";
  });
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
  listEl.innerHTML = tags.map(t =>
    '<div class="list-item"><div style="flex:1;min-width:0;"><div style="font-weight:700;font-size:13px;">'
    + escapeHtml(t.name || "") + ' <span class="badge">' + escapeHtml(t.category || "未分類") + '</span></div>'
    + '<div class="muted" style="margin-top:2px;word-break:break-all;">' + escapeHtml(t.template || "") + '</div></div>'
    + '<div style="display:flex;gap:4px;flex-shrink:0;">'
    + '<button type="button" class="btn btn-sub btn-sm" onclick="startEditTag(' + _jsArg(t.id) + ')">編輯</button>'
    + '<button type="button" class="btn btn-danger btn-sm" onclick="deleteTag(' + _jsArg(t.id) + ')">刪除</button>'
    + '</div></div>'
  ).join("");
}

async function _tagPost(payload) {
  const res = await fetch(BASE_PATH + "/api/tags", {
    method: "POST", headers: apiHeaders(), body: JSON.stringify(payload)
  });
  const out = await res.json().catch(() => ({ ok: false, error: "伺服器回應無效" }));
  if (!res.ok || !out.ok) throw new Error(out.error || "操作失敗");
  return out;
}

async function addNewTag() {
  if (TAG_BUSY) return;
  const editId = document.getElementById("editTagId").value.trim();
  const name = document.getElementById("newTagName").value.trim();
  const template = document.getElementById("newTagTpl").value.trim();
  const category = document.getElementById("newTagCat").value.trim();
  if (!name) return alert("請輸入按鈕名稱");
  TAG_BUSY = true;
  setSync(editId ? "更新 Tag..." : "新增 Tag...");
  try {
    await _tagPost(editId
      ? { sub_action: "update", id: editId, name, template: template || name, category }
      : { sub_action: "add", name, template: template || name, category });
    cancelEditTag();
    setSync("已同步");
    await loadDash(true);
    renderTagManageList();
  } catch (e) {
    setSync("操作失敗", false);
    alert("儲存 Tag 失敗：" + e.message);
  } finally { TAG_BUSY = false; }
}

async function deleteTag(tagId) {
  if (TAG_BUSY || !tagId) return;
  if (!confirm("確定刪除此 Tag？")) return;
  TAG_BUSY = true;
  setSync("刪除 Tag...");
  try {
    await _tagPost({ sub_action: "delete", id: tagId });
    setSync("已同步");
    await loadDash(true);
    renderTagManageList();
  } catch (e) {
    setSync("刪除失敗", false);
    alert("刪除 Tag 失敗：" + e.message);
  } finally { TAG_BUSY = false; }
}
'''
