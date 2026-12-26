# notes_module.py — conversation收藏 (saved conversations) + legacy notes.
#
# Sheet layout (legacy positional columns, never moved):
#   [id, title, pinned, gemini_url/link, content(lines)]
# New收藏 entries reuse those columns: id=NOTE-xxxx record_id, title,
# pinned (optional), link (https only), summary (stored in content column).
# Extra fields are tail token cells so old sheets / extra columns survive:
#   "hub:note:tags=<urlencoded,comma,list>", "hub:note:date=YYYY-MM-DD",
#   "hub:note:kind=entry"
# Old rows surface as entries too: title=topic, summary=lines joined,
# link=gemini_url when https. Entries are individual — same-title rows are
# NEVER merged (that merge was the source of cross-row delete data loss).
# Patch-only writes preserve every untouched cell.
import datetime
import re
from urllib.parse import quote, unquote, urlsplit, parse_qsl, urlencode

from shared_core import get_hk_date_str
from hub_common import new_record_id, validate_delete, gas_ok

_ACTIONS = (
    "add_entry", "edit_entry", "delete_entry", "search",
    # legacy topic actions, kept working on individual rows:
    "create_topic", "rename_topic", "delete_topic", "save_meta",
    "add_line", "edit_line", "delete_line",
)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LINE_DATE_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2})\]")


def _err(msg, status=400):
    return {"ok": False, "error": msg, "status": status}


def _split_lines(raw_text):
    if not raw_text:
        return []
    return [line.strip() for line in str(raw_text).splitlines() if line.strip()]


def _cell(row, idx):
    if not isinstance(row, (list, tuple)) or idx >= len(row):
        return ""
    return str(row[idx] if row[idx] is not None else "").strip()


def _token(row, key):
    prefix = f"hub:note:{key}="
    for cell in row or []:
        s = str(cell).strip()
        if s.startswith(prefix):
            return unquote(s[len(prefix):].strip())
    return ""


def _set_token(row, key, value):
    prefix = f"hub:note:{key}="
    for i, cell in enumerate(row):
        if str(cell).strip().startswith(prefix):
            row[i] = prefix + quote(str(value), safe="")
            return row
    row.append(prefix + quote(str(value), safe=""))
    return row


def _safe_https(url):
    s = str(url or "").strip()
    return s if s.lower().startswith("https://") and len(s) > 8 else ""


def _normalize_url(url):
    """For dedupe: lower scheme/host, drop fragment + tracking params,
    sort query, strip trailing slash."""
    s = _safe_https(url)
    if not s:
        return ""
    try:
        parts = urlsplit(s)
    except ValueError:
        return s.lower()
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in ("fbclid", "gclid")]
    query.sort()
    path = parts.path.rstrip("/") or "/"
    return (f"{parts.scheme.lower()}://{parts.netloc.lower()}{path}"
            + (f"?{urlencode(query)}" if query else ""))


def _clean_tags(value):
    if isinstance(value, list):
        raw = value
    else:
        raw = re.split(r"[,，、]", str(value or ""))
    tags = []
    for t in raw:
        t = str(t).strip()[:50]
        if t and t not in tags:
            tags.append(t)
    return tags[:20]


def _entry_from_row(row, idx, sheet_name):
    nid = _cell(row, 0)
    title = _cell(row, 1)
    pinned = _cell(row, 2)
    link = _safe_https(_cell(row, 3))
    lines = _split_lines(_cell(row, 4))
    tags = _clean_tags(_token(row, "tags"))
    date = _token(row, "date")
    if not _DATE_RE.match(date or ""):
        date = ""
        for line in lines:
            m = _LINE_DATE_RE.match(line)
            if m:
                date = m.group(1)
                break
    return {
        "row_id": f"{sheet_name}:{idx}",
        "id": nid or f"note_{idx}",
        "raw_id": nid,
        "record_id": nid,
        "title": title or "未命名主題",
        "link": link,
        "gemini_url": link,
        "summary": "\n".join(lines),
        "lines": lines,
        "pinned": pinned,
        "tags": tags,
        "date": date,
        "is_entry": _token(row, "kind") == "entry",
    }


def parse_notes_sheet(values, sheet_name="notes"):
    """Every row is its own entry; no same-title merge. Handles sheets
    with only the old 5 columns and rows with tail token cells."""
    notes = []
    if not values or not isinstance(values, list) or len(values) < 2:
        return notes
    for idx, row in enumerate(values[1:], start=2):
        if not isinstance(row, (list, tuple)):
            continue
        if not _cell(row, 0) and not _cell(row, 1) and not _cell(row, 4):
            continue
        notes.append(_entry_from_row(list(row), idx, sheet_name))
    return notes


def filter_entries(entries, query="", tag=""):
    """Keyword (title/summary/tags/link) + exact tag filter. Mirrored by
    the client-side filter in NOTES_JS_LOGIC."""
    q = str(query or "").strip().lower()
    tag = str(tag or "").strip()
    out = []
    for e in entries or []:
        if tag and tag not in (e.get("tags") or []):
            continue
        if q:
            hay = " ".join([
                str(e.get("title") or ""), str(e.get("summary") or ""),
                str(e.get("pinned") or ""), str(e.get("link") or ""),
                " ".join(e.get("tags") or []),
            ]).lower()
            if q not in hay:
                continue
        out.append(e)
    return out


# ------------------------------------------------------------------ actions
def _read_values(gas_client, sheet_name):
    try:
        result = gas_client.read_sheet_result(sheet_name, use_cache=False)
    except Exception:
        return None, "讀取收藏失敗，請稍後再試"
    if not isinstance(result, dict) or not result.get("ok"):
        return None, "讀取收藏失敗，請稍後再試"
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


def _resolve_row(values, sheet_name, body):
    """(row_index, error). record_id/id (col 0) first; supplied-but-unknown
    ID is an error, never a row fallback. row_id must name this sheet."""
    record_id = str(body.get("record_id") or "").strip()
    legacy_id = str(body.get("id") or "").strip()
    row_id = str(body.get("row_id") or "").strip()
    wanted = record_id or legacy_id
    if wanted.startswith("temp:") or row_id.startswith("temp:"):
        return None, "紀錄尚未同步完成，請稍候再試"
    if wanted:
        for idx, row in enumerate(values[1:], start=2):
            if isinstance(row, list) and _cell(row, 0) == wanted:
                return idx, None
        # Legacy frontend id form "row_<idx>_<nid>".
        for idx, row in enumerate(values[1:], start=2):
            if isinstance(row, list):
                nid = _cell(row, 0)
                if nid and wanted.endswith(f"_{nid}"):
                    return idx, None
        return None, "找不到該紀錄"
    if ":" in row_id:
        sheet, _, idx_str = row_id.partition(":")
        if sheet.strip() != sheet_name:
            return None, "找不到該紀錄"
        try:
            idx = int(idx_str)
        except ValueError:
            return None, "找不到該紀錄"
        if 2 <= idx <= len(values):
            return idx, None
    return None, "找不到該紀錄"


def _validate_entry_fields(body, require_title=False):
    out = {}
    if require_title or "title" in body:
        title = str(body.get("title") or "").strip()
        if not title:
            return None, "標題不能為空"
        if len(title) > 200:
            return None, "標題太長"
        out["title"] = title
    if "link" in body or "gemini_url" in body or "url" in body:
        link = str(body.get("link") or body.get("gemini_url")
                   or body.get("url") or "").strip()
        if link and not _safe_https(link):
            return None, "連結必須為 https:// 開頭"
        if len(link) > 2000:
            return None, "連結太長"
        out["link"] = link
    if "summary" in body:
        summary = str(body.get("summary") or "").strip()
        if len(summary) > 5000:
            return None, "摘要太長"
        out["summary"] = summary
    if "pinned" in body:
        pinned = str(body.get("pinned") or "").strip()
        if len(pinned) > 5000:
            return None, "置頂內容太長"
        out["pinned"] = pinned
    if "tags" in body:
        out["tags"] = _clean_tags(body.get("tags"))
    if "date" in body:
        date = str(body.get("date") or "").strip()
        if date and not _DATE_RE.match(date):
            return None, "日期格式應為 YYYY-MM-DD"
        out["date"] = date
    return out, None


def _find_duplicate(values, link, exclude_idx=None):
    norm = _normalize_url(link)
    if not norm:
        return None
    for idx, row in enumerate(values[1:], start=2):
        if idx == exclude_idx or not isinstance(row, list):
            continue
        if _normalize_url(_cell(row, 3)) == norm:
            return idx, row
    return None


def _apply_entry_fields(row, clean):
    while len(row) < 5:
        row.append("")
    if "title" in clean:
        row[1] = clean["title"]
    if "pinned" in clean:
        row[2] = clean["pinned"]
    if "link" in clean:
        row[3] = clean["link"]
    if "summary" in clean:
        row[4] = clean["summary"]
    if "tags" in clean:
        _set_token(row, "tags", ",".join(clean["tags"]))
    if "date" in clean:
        _set_token(row, "date", clean["date"])
    return row


def _action_add_entry(gas_client, sheet_name, values, body):
    clean, err = _validate_entry_fields(body, require_title=True)
    if err:
        return _err(err)
    dup = _find_duplicate(values, clean.get("link", ""))
    if dup:
        idx, row = dup
        return {"ok": False, "duplicate": True, "status": 409,
                "error": "呢條連結已經收藏咗",
                "existing": {"record_id": _cell(row, 0),
                             "title": _cell(row, 1),
                             "row_id": f"{sheet_name}:{idx}"}}
    rid = new_record_id("NOTE")
    width = max(len(values[0]) if values else 0, 5)
    row = [""] * width
    row[0] = rid
    clean.setdefault("date", get_hk_date_str())
    _apply_entry_fields(row, clean)
    _set_token(row, "kind", "entry")
    _res, perr = _post(gas_client, {
        "sheet": sheet_name, "action": "append", "rows": [row],
    }, "收藏失敗，請稍後再試")
    if perr:
        return _err(perr, 502)
    return {"ok": True, "record_id": rid, "id": rid}


def _action_edit_entry(gas_client, sheet_name, values, body):
    clean, err = _validate_entry_fields(body)
    if err:
        return _err(err)
    if not clean:
        return _err("沒有要更新的內容")
    idx, rerr = _resolve_row(values, sheet_name, body)
    if rerr:
        return _err(rerr, 404)
    if clean.get("link"):
        dup = _find_duplicate(values, clean["link"], exclude_idx=idx)
        if dup:
            return {"ok": False, "duplicate": True, "status": 409,
                    "error": "呢條連結已經收藏咗"}
    row = _apply_entry_fields(list(values[idx - 1]), clean)
    _res, perr = _post(gas_client, {
        "sheet": sheet_name, "action": "update", "row_index": idx, "row": row,
    }, "更新失敗，請稍後再試")
    if perr:
        return _err(perr, 502)
    return {"ok": True, "record_id": _cell(row, 0)}


def _action_delete_entry(gas_client, sheet_name, values, body):
    idx, err = _resolve_row(values, sheet_name, body)
    if err:
        return _err(err, 404)
    verr = validate_delete(sheet_name, idx, {sheet_name}, len(values))
    if verr:
        return _err(verr)
    _res, perr = _post(gas_client, {
        "sheet": sheet_name, "action": "delete", "row_index": idx,
    }, "刪除失敗，請稍後再試")
    if perr:
        return _err(perr, 502)
    return {"ok": True}


def _action_legacy_line(gas_client, sheet_name, values, body, sub):
    """add_line / edit_line / delete_line on ONE row only. delete_line
    with line_text requires an exact match in that row — no index
    fallback, no cross-row search, so nothing else can be deleted."""
    idx, err = _resolve_row(values, sheet_name, body)
    if err:
        return _err(err, 404)
    row = list(values[idx - 1])
    while len(row) < 5:
        row.append("")
    lines = _split_lines(row[4])
    if sub == "add_line":
        text = str(body.get("text") or "").strip().replace("\n", " ")
        if not text or len(text) > 1000:
            return _err("筆記內容不能為空或太長")
        date_prefix = str(body.get("client_date") or get_hk_date_str()).strip()
        if not _DATE_RE.match(date_prefix):
            date_prefix = get_hk_date_str()
        lines.insert(0, f"[{date_prefix}] {text}")
    elif sub == "edit_line":
        new_line = str(body.get("new_line") or "").strip().replace("\n", " ")
        if not new_line or len(new_line) > 1000:
            return _err("筆記內容不能為空或太長")
        try:
            line_idx = int(body.get("line_index", -1))
        except (TypeError, ValueError):
            return _err("找不到該條筆記", 404)
        if not (0 <= line_idx < len(lines)):
            return _err("找不到該條筆記", 404)
        lines[line_idx] = new_line
    else:  # delete_line
        target_text = str(body.get("line_text") or "").strip()
        if target_text:
            if target_text not in lines:
                return _err("找不到要刪除的筆記紀錄", 404)
            lines.remove(target_text)
        else:
            try:
                line_idx = int(body.get("line_index", -1))
            except (TypeError, ValueError):
                return _err("找不到要刪除的筆記紀錄", 404)
            if not (0 <= line_idx < len(lines)):
                return _err("找不到要刪除的筆記紀錄", 404)
            lines.pop(line_idx)
    row[4] = "\n".join(lines)
    _res, perr = _post(gas_client, {
        "sheet": sheet_name, "action": "update", "row_index": idx, "row": row,
    }, "更新失敗，請稍後再試")
    if perr:
        return _err(perr, 502)
    return {"ok": True}


def handle_notes_action(gas_client, sheet_name, body):
    if not isinstance(body, dict):
        return _err("請求格式無效")
    sub = str(body.get("sub_action") or "").strip()
    if sub not in _ACTIONS:
        return _err("未知操作")
    values, rerr = _read_values(gas_client, sheet_name)
    if rerr:
        return _err(rerr, 502)
    if not values:
        values = [["id", "title", "pinned", "gemini_url", "content"]]

    if sub == "search":
        entries = filter_entries(parse_notes_sheet(values, sheet_name),
                                 body.get("q") or body.get("query") or "",
                                 body.get("tag") or "")
        return {"ok": True, "entries": entries, "count": len(entries)}
    if sub == "add_entry":
        return _action_add_entry(gas_client, sheet_name, values, body)
    if sub == "edit_entry":
        return _action_edit_entry(gas_client, sheet_name, values, body)
    if sub in ("delete_entry", "delete_topic"):
        return _action_delete_entry(gas_client, sheet_name, values, body)
    if sub == "create_topic":
        title = str(body.get("title") or "").strip()
        if not title or len(title) > 200:
            return _err("主題名稱不能為空或太長")
        return _action_add_entry(gas_client, sheet_name, values,
                                 {"title": title})
    if sub == "rename_topic":
        title = str(body.get("title") or "").strip()
        if not title or len(title) > 200:
            return _err("主題名稱不能為空或太長")
        return _action_edit_entry(gas_client, sheet_name, values,
                                  {**body, "title": title})
    if sub == "save_meta":
        clean_body = {**body}
        # Legacy save_meta sent gemini_url; validate https when non-empty.
        return _action_edit_entry(gas_client, sheet_name, values, clean_body)
    return _action_legacy_line(gas_client, sheet_name, values, body, sub)


# ------------------------------------------------------------------ HTML
NOTES_HTML_CARD = r'''<div id="editNoteMask" class="modal-mask hidden">
  <div class="modal-box" style="max-width:460px;">
    <div style="font-size:16px;font-weight:800;margin-bottom:10px;">✏️ 修改收藏</div>
    <input type="hidden" id="editNoteRecordId">
    <input type="hidden" id="editNoteRowId">
    <div style="margin-bottom:8px;">
      <div class="muted" style="font-size:11px;margin-bottom:3px;font-weight:600;">標題</div>
      <input type="text" id="editNoteTitle" maxlength="200" placeholder="對話標題">
    </div>
    <div style="margin-bottom:8px;">
      <div class="muted" style="font-size:11px;margin-bottom:3px;font-weight:600;">連結（https）</div>
      <input type="text" id="editNoteLink" placeholder="https://...">
    </div>
    <div style="margin-bottom:8px;">
      <div class="muted" style="font-size:11px;margin-bottom:3px;font-weight:600;">摘要</div>
      <textarea id="editNoteSummary" style="min-height:80px;line-height:1.55;" placeholder="呢段對話講咩、結論係咩"></textarea>
    </div>
    <div style="margin-bottom:8px;">
      <div class="muted" style="font-size:11px;margin-bottom:3px;font-weight:600;">標籤（逗號分隔）</div>
      <input type="text" id="editNoteTags" placeholder="例如：投資, Gemini">
    </div>
    <div class="row" style="margin-top:12px;margin-bottom:0;justify-content:flex-end;gap:8px;">
      <button class="btn btn-sub btn-sm" onclick="closeEditNoteModal()">取消</button>
      <button class="btn btn-sm" style="background:var(--success);" onclick="saveEditedNote()">儲存修改</button>
    </div>
  </div>
</div>

<div class="card">
  <div class="card-title">
    <span>🔖 對話收藏</span>
    <span class="muted" id="noteCount"></span>
  </div>
  <div class="row">
    <input type="text" id="noteSearch" placeholder="搜尋標題 / 摘要 / 標籤..." oninput="renderNotes()">
    <select id="noteTagFilter" style="max-width:150px;" onchange="renderNotes()"><option value="">全部標籤</option></select>
  </div>
  <div style="border:1px dashed var(--border);border-radius:10px;padding:10px;margin:10px 0;">
    <div class="row">
      <input type="text" id="noteNewTitle" maxlength="200" placeholder="新收藏標題">
      <input type="text" id="noteNewLink" placeholder="https:// 對話連結">
    </div>
    <div class="row">
      <input type="text" id="noteNewSummary" placeholder="摘要（選填）">
      <input type="text" id="noteNewTags" style="max-width:180px;" placeholder="標籤，逗號分隔">
      <button class="btn" id="noteAddBtn" style="width:auto;white-space:nowrap;" onclick="addNoteEntry()">收藏</button>
    </div>
  </div>
  <div id="noteList"><div class="muted">載入中...</div></div>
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

NOTES_JS_LOGIC = _ESCAPE_GUARD_JS + r'''
let NOTE_BUSY = false;

function filterNoteEntries(entries, query, tag) {
  const q = String(query || "").trim().toLowerCase();
  const wantedTag = String(tag || "").trim();
  return (entries || []).filter(e => {
    if (wantedTag && !(e.tags || []).includes(wantedTag)) return false;
    if (!q) return true;
    const hay = [e.title || "", e.summary || "", e.pinned || "", e.link || e.gemini_url || "", (e.tags || []).join(" ")].join(" ").toLowerCase();
    return hay.includes(q);
  });
}

async function _notePost(payload) {
  const res = await fetch(BASE_PATH + "/api/notes", {
    method: "POST", headers: apiHeaders(), body: JSON.stringify(payload)
  });
  const out = await res.json().catch(() => ({ ok: false, error: "伺服器回應無效" }));
  if (!res.ok || !out.ok) {
    const err = new Error(out.error || "操作失敗");
    err.duplicate = Boolean(out.duplicate);
    err.existing = out.existing || null;
    throw err;
  }
  return out;
}

function _noteFind(recordId, rowId) {
  return (DASH_DATA.notes || []).find(x =>
    (recordId && x.record_id === recordId) || (rowId && x.row_id === rowId));
}

async function addNoteEntry() {
  if (NOTE_BUSY) return;
  const titleEl = document.getElementById("noteNewTitle");
  const linkEl = document.getElementById("noteNewLink");
  const summaryEl = document.getElementById("noteNewSummary");
  const tagsEl = document.getElementById("noteNewTags");
  const title = titleEl.value.trim();
  const link = linkEl.value.trim();
  if (!title) return alert("請輸入標題");
  if (link && !safeUrl(link)) return alert("連結必須為 https:// 開頭");
  NOTE_BUSY = true;
  setSync("收藏中...");
  try {
    await _notePost({ sub_action: "add_entry", title, link, summary: summaryEl.value.trim(), tags: tagsEl.value.trim() });
    titleEl.value = ""; linkEl.value = ""; summaryEl.value = ""; tagsEl.value = "";
    setSync("已同步");
    await loadDash(true);
  } catch (e) {
    setSync("收藏失敗", false);
    alert(e.duplicate ? ("呢條連結已經收藏咗" + (e.existing && e.existing.title ? "：「" + e.existing.title + "」" : "")) : ("收藏失敗：" + e.message));
  } finally { NOTE_BUSY = false; }
}

function openEditNoteModal(recordId, rowId) {
  const n = _noteFind(recordId, rowId);
  if (!n) return;
  document.getElementById("editNoteRecordId").value = n.record_id || "";
  document.getElementById("editNoteRowId").value = n.row_id || "";
  document.getElementById("editNoteTitle").value = n.title || "";
  document.getElementById("editNoteLink").value = n.link || n.gemini_url || "";
  document.getElementById("editNoteSummary").value = n.summary || "";
  document.getElementById("editNoteTags").value = (n.tags || []).join(", ");
  document.getElementById("editNoteMask").classList.remove("hidden");
}

function closeEditNoteModal() {
  const m = document.getElementById("editNoteMask");
  if (m) m.classList.add("hidden");
}

async function saveEditedNote() {
  if (NOTE_BUSY) return;
  const recordId = document.getElementById("editNoteRecordId").value;
  const rowId = document.getElementById("editNoteRowId").value;
  const title = document.getElementById("editNoteTitle").value.trim();
  const link = document.getElementById("editNoteLink").value.trim();
  if (!title) return alert("標題不能為空");
  if (link && !safeUrl(link)) return alert("連結必須為 https:// 開頭");
  NOTE_BUSY = true;
  setSync("更新收藏...");
  try {
    await _notePost({
      sub_action: "edit_entry", record_id: recordId, row_id: rowId, title, link,
      summary: document.getElementById("editNoteSummary").value.trim(),
      tags: document.getElementById("editNoteTags").value.trim()
    });
    closeEditNoteModal();
    setSync("已同步");
    await loadDash(true);
  } catch (e) {
    setSync("更新失敗", false);
    alert("更新失敗：" + e.message);
  } finally { NOTE_BUSY = false; }
}

async function deleteNoteEntry(recordId, rowId) {
  if (NOTE_BUSY) return;
  const n = _noteFind(recordId, rowId);
  if (!confirm("確定刪除收藏「" + ((n && n.title) || "未命名") + "」？")) return;
  const backup = [...(DASH_DATA.notes || [])];
  DASH_DATA.notes = backup.filter(x => x !== n);
  renderNotes();
  NOTE_BUSY = true;
  setSync("刪除收藏...");
  try {
    await _notePost({ sub_action: "delete_entry", record_id: recordId, row_id: rowId });
    setSync("已同步");
    await loadDash(true);
  } catch (e) {
    DASH_DATA.notes = backup;
    renderNotes();
    setSync("刪除失敗", false);
    alert("刪除失敗：" + e.message);
  } finally { NOTE_BUSY = false; }
}

function setNoteTagFilter(tag) {
  const sel = document.getElementById("noteTagFilter");
  if (sel) sel.value = tag;
  renderNotes();
}

function renderNotes() {
  const listEl = document.getElementById("noteList");
  if (!listEl) return;
  const entries = DASH_DATA.notes || [];
  const tagSel = document.getElementById("noteTagFilter");
  const allTags = [...new Set(entries.flatMap(e => e.tags || []))].sort();
  if (tagSel) {
    const current = tagSel.value;
    tagSel.innerHTML = '<option value="">全部標籤</option>'
      + allTags.map(t => '<option value="' + escapeAttr(t) + '">' + escapeHtml(t) + '</option>').join("");
    tagSel.value = allTags.includes(current) ? current : "";
  }
  const query = document.getElementById("noteSearch") ? document.getElementById("noteSearch").value : "";
  const filtered = filterNoteEntries(entries, query, tagSel ? tagSel.value : "");
  const countEl = document.getElementById("noteCount");
  if (countEl) countEl.textContent = filtered.length + " / " + entries.length + " 項";
  if (!filtered.length) {
    listEl.innerHTML = '<div class="muted">' + (entries.length ? "搜尋唔到符合嘅收藏" : "暫無收藏，喺上面貼上對話連結加入") + '</div>';
    return;
  }
  listEl.innerHTML = filtered.map(n => {
    const url = safeUrl(n.link || n.gemini_url || "");
    const titleHtml = url
      ? '<a href="' + escapeAttr(url) + '" target="_blank" rel="noopener noreferrer" style="font-weight:700;font-size:14px;">' + escapeHtml(n.title || "未命名") + '</a>'
      : '<span style="font-weight:700;font-size:14px;">' + escapeHtml(n.title || "未命名") + '</span>';
    const tagsHtml = (n.tags || []).map(t =>
      '<button type="button" class="pill" style="padding:2px 8px;font-size:11px;" onclick="setNoteTagFilter(' + _jsArg(t) + ')">' + escapeHtml(t) + '</button>'
    ).join(" ");
    return '<div class="list-item" style="align-items:flex-start;gap:8px;">'
      + '<div style="flex:1;min-width:0;">'
      + '<div>' + titleHtml
      + (n.date ? ' <span class="muted" style="font-size:11px;">' + escapeHtml(n.date) + '</span>' : "")
      + '</div>'
      + (n.summary ? '<div style="font-size:13px;line-height:1.5;word-break:break-word;white-space:pre-wrap;margin-top:2px;">' + escapeHtml(n.summary) + '</div>' : "")
      + (n.pinned ? '<div class="muted" style="font-size:12.5px;white-space:pre-wrap;margin-top:2px;">📌 ' + escapeHtml(n.pinned) + '</div>' : "")
      + (tagsHtml ? '<div style="margin-top:4px;display:flex;gap:4px;flex-wrap:wrap;">' + tagsHtml + '</div>' : "")
      + '</div>'
      + '<div style="display:flex;gap:4px;flex-shrink:0;">'
      + '<button type="button" class="icon-btn" style="padding:3px 6px;font-size:11px;" onclick="openEditNoteModal(' + _jsArg(n.record_id) + ',' + _jsArg(n.row_id) + ')">✏️</button>'
      + '<button type="button" class="icon-btn" style="padding:3px 6px;font-size:11px;color:var(--danger);" onclick="deleteNoteEntry(' + _jsArg(n.record_id) + ',' + _jsArg(n.row_id) + ')">🗑️</button>'
      + '</div></div>';
  }).join("");
}
'''
