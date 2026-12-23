# === START: notes_module.py (第 1 段 - 共用主題筆記後端讀取、同名去重、改名、編輯與刪除引擎) ===
import time
from shared_core import get_hk_date_str

def _split_lines(raw_text):
    if not raw_text:
        return []
    return [line.strip() for line in str(raw_text).splitlines() if line.strip()]

def parse_notes_sheet(values, sheet_name="notes"):
    notes = []
    seen_titles = {}
    if not values or not isinstance(values, list) or len(values) < 2:
        return notes

    for idx, row in enumerate(values[1:], start=2):
        if not isinstance(row, list):
            continue
        nid = str(row[0]).strip() if len(row) > 0 else ""
        title = str(row[1]).strip() if len(row) > 1 else ""
        pinned = str(row[2]).strip() if len(row) > 2 else ""
        gem_url = str(row[3]).strip() if len(row) > 3 else ""
        raw_content = str(row[4]).strip() if len(row) > 4 else ""

        if not title and not nid:
            continue

        clean_title = title or "未命名主題"
        lines = _split_lines(raw_content)

        if clean_title in seen_titles:
            existing = seen_titles[clean_title]
            if pinned and not existing["pinned"]:
                existing["pinned"] = pinned
            if gem_url and not existing["gemini_url"]:
                existing["gemini_url"] = gem_url
            for l in lines:
                if l not in existing["lines"]:
                    existing["lines"].append(l)
            continue

        obj = {
            "row_id": f"{sheet_name}:{idx}",
            "id": f"row_{idx}_{nid}" if nid else f"note_{idx}",
            "raw_id": nid,
            "title": clean_title,
            "pinned": pinned,
            "gemini_url": gem_url,
            "lines": lines
        }
        seen_titles[clean_title] = obj
        notes.append(obj)
    return notes

def _find_note_row(gas_client, sheet_name, row_id, note_id):
    values = gas_client.read_sheet(sheet_name, use_cache=False)
    if not values or len(values) < 2:
        return None, None, values
    target_idx = None
    if row_id and ":" in str(row_id):
        try:
            target_idx = int(str(row_id).split(":", 1)[1])
        except Exception:
            target_idx = None
    if target_idx and 2 <= target_idx <= len(values):
        return target_idx, list(values[target_idx - 1]), values
    clean_nid = str(note_id or "").strip()
    for idx, row in enumerate(values[1:], start=2):
        if row:
            r0 = str(row[0]).strip()
            if r0 and (r0 == clean_nid or clean_nid.endswith(f"_{r0}")):
                return idx, list(row), values
    return None, None, values

def _clear_sheet_cache(gas_client, sheet_name):
    if hasattr(gas_client, "cache") and isinstance(gas_client.cache, dict):
        gas_client.cache.pop(sheet_name, None)

def handle_notes_action(gas_client, sheet_name, body):
    sub = str(body.get("sub_action") or "").strip()

    if sub == "create_topic":
        title = str(body.get("title") or "").strip()
        if not title:
            return {"ok": False, "error": "主題名稱不能為空"}
        nid = f"note_{int(time.time() * 1000)}"
        row = [nid, title, "", "", ""]
        res = gas_client.post_json({"sheet": sheet_name, "action": "append", "rows": [row]})
        _clear_sheet_cache(gas_client, sheet_name)
        return {"ok": True, "id": nid, "res": res}

    row_index, cur, all_values = _find_note_row(gas_client, sheet_name, body.get("row_id"), body.get("id"))
    if not row_index or cur is None:
        return {"ok": False, "error": "找不到該主題筆記"}

    while len(cur) < 5:
        cur.append("")
    topic_title = str(cur[1]).strip()

    if sub == "delete_topic":
        res = gas_client.post_json({
            "sheet": sheet_name,
            "action": "delete",
            "row_index": row_index
        })
        _clear_sheet_cache(gas_client, sheet_name)
        if isinstance(res, dict) and res.get("ok") is False:
            return {"ok": False, "error": res.get("error", "刪除主題失敗")}
        return {"ok": True, "res": res}

    if sub == "delete_line":
        line_idx = int(body.get("line_index", -1))
        target_text = str(body.get("line_text") or "").strip()
        lines = _split_lines(cur[4])

        # 1. 優先在主列比對內容或索引
        if target_text and target_text in lines:
            lines.remove(target_text)
            cur[4] = "\n".join(lines)
        elif 0 <= line_idx < len(lines) and not target_text:
            lines.pop(line_idx)
            cur[4] = "\n".join(lines)
        else:
            # 2. 若因同名主題合併而不在主列，跨列搜尋所有同標題的列並刪除
            found_other = False
            if all_values and topic_title:
                for idx, r in enumerate(all_values[1:], start=2):
                    if idx == row_index or not isinstance(r, list):
                        continue
                    r_title = str(r[1]).strip() if len(r) > 1 else ""
                    if r_title == topic_title:
                        r_copy = list(r)
                        while len(r_copy) < 5:
                            r_copy.append("")
                        r_lines = _split_lines(r_copy[4])
                        if target_text and target_text in r_lines:
                            r_lines.remove(target_text)
                            r_copy[4] = "\n".join(r_lines)
                            res = gas_client.post_json({
                                "sheet": sheet_name,
                                "action": "update",
                                "row_index": idx,
                                "row": r_copy[:5]
                            })
                            _clear_sheet_cache(gas_client, sheet_name)
                            return {"ok": True, "res": res}
            # 3. 最後保底：若內容有空白差異，改用模糊比對或直接按索引刪除
            norm_target = "".join(target_text.split())
            matched_i = next((i for i, l in enumerate(lines) if "".join(l.split()) == norm_target), -1)
            if matched_i >= 0:
                lines.pop(matched_i)
                cur[4] = "\n".join(lines)
            elif 0 <= line_idx < len(lines):
                lines.pop(line_idx)
                cur[4] = "\n".join(lines)
            else:
                return {"ok": False, "error": "找不到要刪除的筆記紀錄"}

    elif sub == "rename_topic":
        new_title = str(body.get("title") or "").strip()
        if not new_title:
            return {"ok": False, "error": "主題名稱不能為空"}
        cur[1] = new_title
    elif sub == "save_meta":
        cur[2] = str(body.get("pinned") or "").strip()
        cur[3] = str(body.get("gemini_url") or "").strip()
    elif sub == "add_line":
        text = str(body.get("text") or "").strip().replace("\n", " ")
        if not text:
            return {"ok": False, "error": "筆記內容不能為空"}
        date_prefix = str(body.get("client_date") or get_hk_date_str()).strip()
        new_entry = f"[{date_prefix}] {text}"
        lines = _split_lines(cur[4])
        lines.insert(0, new_entry)
        cur[4] = "\n".join(lines)
    elif sub == "edit_line":
        line_idx = int(body.get("line_index", -1))
        new_line = str(body.get("new_line") or "").strip().replace("\n", " ")
        if not new_line:
            return {"ok": False, "error": "筆記內容不能為空"}
        lines = _split_lines(cur[4])
        if 0 <= line_idx < len(lines):
            lines[line_idx] = new_line
            cur[4] = "\n".join(lines)
        else:
            return {"ok": False, "error": "找不到該條筆記"}
    else:
        return {"ok": False, "error": "未知操作"}

    res = gas_client.post_json({
        "sheet": sheet_name,
        "action": "update",
        "row_index": row_index,
        "row": cur[:5]
    })
    _clear_sheet_cache(gas_client, sheet_name)
    if isinstance(res, dict) and res.get("ok") is False:
        return {"ok": False, "error": res.get("error", "GAS 更新失敗")}
    return {"ok": True, "res": res}
# === END: notes_module.py (第 1 段 - 共用主題筆記後端讀取、同名去重、改名、編輯與刪除引擎) ===




# === START: notes_module.py (第 2 段 - 共用主題筆記分頁膠囊版 HTML 與編輯彈窗) ===
NOTES_HTML_CARD = r'''<div id="editNoteLineMask" class="modal-mask hidden">
  <div class="modal-box" style="max-width:440px;">
    <div style="font-size:16px;font-weight:800;margin-bottom:10px;">✏️ 修改筆記紀錄</div>
    <input type="hidden" id="editNoteLineIdx">
    <div style="margin-bottom:8px;">
      <div class="muted" style="font-size:11px;margin-bottom:3px;font-weight:600;">筆記內容（含日期標籤）</div>
      <textarea id="editNoteLineInput" oninput="autoGrowNoteBox(this)" style="min-height:80px;overflow-y:hidden;line-height:1.55;"></textarea>
    </div>
    <div class="row" style="margin-top:12px;margin-bottom:0;justify-content:flex-end;gap:8px;">
      <button class="btn btn-sub btn-sm" onclick="closeEditNoteLineModal()">取消</button>
      <button class="btn btn-sm" style="background:var(--success);" onclick="saveEditedNoteLine()">儲存修改</button>
    </div>
  </div>
</div>

<div class="card">
  <div class="card-title">
    <span>📂 主題筆記</span>
    <button class="btn btn-sub btn-sm" style="padding:3px 8px;font-size:11px;" onclick="createNoteTopic()">+ 新主題</button>
  </div>
  <div class="pill-group" id="noteTopicTabs" style="margin-bottom:10px;"></div>
  <div id="noteActiveBody"><div class="muted">載入中...</div></div>
</div>'''
# === END: notes_module.py (第 2 段 - 共用主題筆記分頁膠囊版 HTML 與編輯彈窗) ===


# === START: notes_module.py (第 3 段 - 主題改名、刪除主題、複製與筆記增刪改前端 JS) ===
NOTES_JS_LOGIC = r'''
let ACTIVE_NOTE_ID = "";

function autoGrowNoteBox(el) {
  if (!el) return;
  el.style.height = "auto";
  el.style.height = (el.scrollHeight + 2) + "px";
}

function selectNoteTopic(nid) {
  ACTIVE_NOTE_ID = nid;
  renderNotes();
}

function _copyTextSafe(txt, msg) {
  if (!txt) return alert("目前沒有可複製的內容");
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(txt).then(() => setSync(msg || "已複製")).catch(() => {
      prompt("請手動複製以下內容：", txt);
    });
  } else {
    prompt("請手動複製以下內容：", txt);
  }
}

async function createNoteTopic() {
  const title = prompt("請輸入新筆記主題名稱（例如：投資策略、公司制度、旅遊）：");
  if (!title || !title.trim()) return;
  setSync("建立主題...");
  const res = await fetch(BASE_PATH + "/api/notes", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "create_topic", title: title.trim() })
  });
  const out = await res.json();
  if (out.id) ACTIVE_NOTE_ID = out.id;
  await loadDash(true);
}

async function renameCurrentTopic() {
  const n = (DASH_DATA.notes || []).find(x => x.id === ACTIVE_NOTE_ID);
  if (!n) return;
  const nextTitle = prompt("請輸入新的主題名稱：", n.title || "");
  if (!nextTitle || !nextTitle.trim() || nextTitle.trim() === n.title) return;
  n.title = nextTitle.trim();
  renderNotes();
  setSync("更新主題名...");
  const res = await fetch(BASE_PATH + "/api/notes", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "rename_topic", row_id: n.row_id, id: n.id, title: nextTitle.trim() })
  });
  const out = await res.json();
  if (!out.ok) return alert("改名失敗：" + (out.error || "未知錯誤"));
  setSync("已同步");
}

async function deleteCurrentTopic() {
  const n = (DASH_DATA.notes || []).find(x => x.id === ACTIVE_NOTE_ID);
  if (!n) return;
  if (!confirm("確定要永久刪除整個「" + (n.title || "未命名") + "」主題及其所有筆記嗎？")) return;
  setSync("刪除主題...");
  try {
    const res = await fetch(BASE_PATH + "/api/notes", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ sub_action: "delete_topic", row_id: n.row_id, id: n.id })
    });
    const out = await res.json();
    if (!out.ok) {
      setSync("刪除失敗", false);
      return alert("刪除主題失敗：" + (out.error || "未知錯誤"));
    }
    ACTIVE_NOTE_ID = "";
    await loadDash(true);
  } catch (e) {
    setSync("連線失敗", false);
    alert("連線失敗，請重試");
  }
}

function copyPinnedOnly() {
  const el = document.getElementById("notePinnedBox");
  _copyTextSafe(el ? el.value.trim() : "", "已複製置頂重點");
}

function copySingleNoteLine(lineIdx) {
  const n = (DASH_DATA.notes || []).find(x => x.id === ACTIVE_NOTE_ID);
  if (!n || !n.lines || !n.lines[lineIdx]) return;
  _copyTextSafe(n.lines[lineIdx], "已複製該條筆記");
}

function copyFullTopicForAI() {
  const n = (DASH_DATA.notes || []).find(x => x.id === ACTIVE_NOTE_ID);
  if (!n) return;
  const pinnedEl = document.getElementById("notePinnedBox");
  const pinnedTxt = pinnedEl ? pinnedEl.value.trim() : (n.pinned || "");
  const parts = ["# 主題：" + (n.title || "未命名主題")];
  if (pinnedTxt) {
    parts.push("\n## 📌 置頂重點 / 長期備忘\n" + pinnedTxt);
  }
  if (n.lines && n.lines.length) {
    parts.push("\n## 📝 近期筆記紀錄\n" + n.lines.map(l => "- " + l).join("\n"));
  }
  _copyTextSafe(parts.join("\n"), "已複製 AI 整理格式");
}

async function saveNoteMeta() {
  const n = (DASH_DATA.notes || []).find(x => x.id === ACTIVE_NOTE_ID);
  if (!n) return;
  const pinned = document.getElementById("notePinnedBox").value.trim();
  const gemini_url = document.getElementById("noteUrlBox").value.trim();
  n.pinned = pinned;
  n.gemini_url = gemini_url;
  setSync("儲存設定...");
  await fetch(BASE_PATH + "/api/notes", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "save_meta", row_id: n.row_id, id: n.id, pinned, gemini_url })
  });
  setSync("已儲存");
}

async function addNoteLine() {
  const n = (DASH_DATA.notes || []).find(x => x.id === ACTIVE_NOTE_ID);
  if (!n) return;
  const inp = document.getElementById("noteNewLineInput");
  const text = inp.value.trim();
  if (!text) return alert("請輸入筆記內容");
  const d = new Date();
  const client_date = d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  inp.value = "";
  n.lines = ["[" + client_date + "] " + text, ...(n.lines || [])];
  renderNotes();
  setSync("寫入筆記...");
  await fetch(BASE_PATH + "/api/notes", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "add_line", row_id: n.row_id, id: n.id, text, client_date })
  });
  await loadDash(true);
}
'''
# === END: notes_module.py (第 3 段 - 主題改名、刪除主題、複製與筆記增刪改前端 JS) ===



# === START: notes_module.py (第 4 段 - 編輯彈窗、左右分欄日期拍齊與頁面渲染 JS) ===
NOTES_JS_LOGIC += r'''
function openEditNoteLineModal(lineIdx) {
  const n = (DASH_DATA.notes || []).find(x => x.id === ACTIVE_NOTE_ID);
  if (!n || !n.lines || n.lines[lineIdx] === undefined) return;
  document.getElementById("editNoteLineIdx").value = lineIdx;
  const inp = document.getElementById("editNoteLineInput");
  inp.value = n.lines[lineIdx];
  document.getElementById("editNoteLineMask").classList.remove("hidden");
  setTimeout(() => autoGrowNoteBox(inp), 10);
}

function closeEditNoteLineModal() {
  const m = document.getElementById("editNoteLineMask");
  if (m) m.classList.add("hidden");
}

async function saveEditedNoteLine() {
  const n = (DASH_DATA.notes || []).find(x => x.id === ACTIVE_NOTE_ID);
  if (!n) return;
  const lineIdx = Number(document.getElementById("editNoteLineIdx").value);
  const newLine = document.getElementById("editNoteLineInput").value.trim();
  if (!newLine) return alert("筆記內容不能為空");
  n.lines[lineIdx] = newLine;
  closeEditNoteLineModal();
  renderNotes();
  setSync("更新筆記...");
  const res = await fetch(BASE_PATH + "/api/notes", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "edit_line", row_id: n.row_id, id: n.id, line_index: lineIdx, new_line: newLine })
  });
  const out = await res.json();
  if (!out.ok) return alert("修改失敗：" + (out.error || "未知錯誤"));
  setSync("已同步");
}

async function deleteNoteLine(lineIdx) {
  if (!confirm("確定刪除此條筆記？")) return;
  const n = (DASH_DATA.notes || []).find(x => x.id === ACTIVE_NOTE_ID);
  if (!n || !n.lines) return;
  const targetText = n.lines[lineIdx] || "";
  const backup = [...n.lines];
  n.lines.splice(lineIdx, 1);
  renderNotes();
  setSync("刪除筆記...");
  try {
    const res = await fetch(BASE_PATH + "/api/notes", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({
        sub_action: "delete_line",
        row_id: n.row_id,
        id: n.id,
        line_index: lineIdx,
        line_text: targetText
      })
    });
    const out = await res.json();
    if (!out.ok) {
      n.lines = backup;
      renderNotes();
      setSync("刪除失敗", false);
      return alert("刪除筆記失敗：" + (out.error || "未知錯誤"));
    }
    setSync("已同步");
  } catch (e) {
    n.lines = backup;
    renderNotes();
    setSync("連線失敗", false);
    alert("連線失敗，請重試");
  }
}

function renderNotes() {
  const tabEl = document.getElementById("noteTopicTabs");
  const bodyEl = document.getElementById("noteActiveBody");
  if (!tabEl || !bodyEl) return;

  const list = DASH_DATA.notes || [];
  if (!list.length) {
    tabEl.innerHTML = "";
    bodyEl.innerHTML = '<div class="muted">暫無主題筆記，按右上「+ 新主題」建立</div>';
    return;
  }
  if (!list.some(x => x.id === ACTIVE_NOTE_ID)) {
    ACTIVE_NOTE_ID = list[0].id;
  }

  tabEl.innerHTML = list.map(n => {
    const act = n.id === ACTIVE_NOTE_ID ? " active" : "";
    return '<button type="button" class="pill' + act + '" onclick="selectNoteTopic(\'' + n.id.replace(/'/g, "\\'") + '\')">' + (n.title || "未命名") + '</button>';
  }).join("");

  const cur = list.find(x => x.id === ACTIVE_NOTE_ID) || list[0];
  const lines = cur.lines || [];
  const gemBtn = cur.gemini_url
    ? '<a href="' + cur.gemini_url.replace(/"/g, "&quot;") + '" target="_blank" class="btn btn-sub btn-sm" style="text-decoration:none;">✨ Gemini</a>'
    : '<button type="button" class="btn btn-sub btn-sm" onclick="alert(\'請先在下方貼上此主題的專屬 Gemini 對話連結並儲存\')">✨ Gemini</button>';

  const linesHtml = lines.length
    ? lines.map((line, i) => {
        const m = line.match(/^\[([^\]]+)\]\s*(.*)$/);
        const dtPart = m ? m[1] : "";
        const txtPart = m ? m[2] : line;
        return '<div class="list-item" style="align-items:flex-start;gap:8px;">'
          + (dtPart ? '<span class="badge" style="flex-shrink:0;margin-top:2px;font-family:monospace;">' + dtPart + '</span>' : '')
          + '<div style="flex:1;min-width:0;font-size:13.5px;line-height:1.5;word-break:break-word;">' + txtPart + '</div>'
          + '<div style="display:flex;gap:4px;flex-shrink:0;">'
          + '<button type="button" class="icon-btn" style="padding:3px 6px;font-size:11px;" title="複製" onclick="copySingleNoteLine(' + i + ')">📋</button>'
          + '<button type="button" class="icon-btn" style="padding:3px 6px;font-size:11px;" title="修改" onclick="openEditNoteLineModal(' + i + ')">✏️</button>'
          + '<button type="button" class="icon-btn" style="padding:3px 6px;font-size:11px;color:var(--danger);" title="刪除" onclick="deleteNoteLine(' + i + ')">🗑️</button>'
          + '</div></div>';
      }).join("")
    : '<div class="muted" style="padding:6px 0;">尚無條列筆記</div>';

  bodyEl.innerHTML =
    '<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;margin-bottom:10px;padding-bottom:8px;border-bottom:1px solid var(--border);">'
    + '<div style="display:flex;align-items:center;gap:6px;"><span style="font-size:16px;font-weight:800;">' + (cur.title || "") + '</span>'
    + '<button type="button" class="icon-btn" style="padding:2px 7px;font-size:11px;" onclick="renameCurrentTopic()">✏️ 改名</button>'
    + '<button type="button" class="icon-btn" style="padding:2px 7px;font-size:11px;color:var(--danger);" onclick="deleteCurrentTopic()">🗑️ 刪主題</button></div>'
    + '<div style="display:flex;gap:6px;">' + gemBtn
    + '<button type="button" class="btn btn-sm" onclick="copyFullTopicForAI()">📋 複製全部 (AI)</button></div>'
    + '</div>'
    + '<div style="margin-bottom:10px;">'
    + '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">'
    + '<span class="muted" style="font-weight:700;">📌 置頂重點 / 長期備忘</span>'
    + '<div style="display:flex;gap:6px;">'
    + '<button type="button" class="btn btn-sub btn-sm" style="padding:2px 8px;font-size:11px;" onclick="copyPinnedOnly()">📋 複製</button>'
    + '<button type="button" class="btn btn-sm" style="padding:2px 8px;font-size:11px;background:var(--success);" onclick="saveNoteMeta()">💾 儲存</button>'
    + '</div></div>'
    + '<textarea id="notePinnedBox" oninput="autoGrowNoteBox(this)" placeholder="輸入此主題的長期重點、規則或常用資料..." style="min-height:60px;overflow-y:hidden;font-size:13px;line-height:1.55;">' + (cur.pinned || "") + '</textarea>'
    + '</div>'
    + '<div class="row" style="margin-bottom:12px;">'
    + '<input type="text" id="noteUrlBox" value="' + (cur.gemini_url || "").replace(/"/g, "&quot;") + '" placeholder="貼上專屬 Gemini 對話連結 (https://...)">'
    + '<button type="button" class="btn btn-sub btn-sm" style="white-space:nowrap;" onclick="saveNoteMeta()">儲存連結</button>'
    + '</div>'
    + '<div style="border-top:1px dashed var(--border);padding-top:10px;">'
    + '<div class="muted" style="font-weight:700;margin-bottom:6px;">📝 條列筆記紀錄（' + lines.length + ' 條）</div>'
    + '<div class="row">'
    + '<input type="text" id="noteNewLineInput" placeholder="新增一條筆記..." onkeydown="if(event.key===\'Enter\')addNoteLine()">'
    + '<button type="button" class="btn" style="width:auto;white-space:nowrap;" onclick="addNoteLine()">加入</button>'
    + '</div>'
    + '<div>' + linesHtml + '</div>'
    + '</div>';

  setTimeout(() => autoGrowNoteBox(document.getElementById("notePinnedBox")), 10);
}
'''
# === END: notes_module.py (第 4 段 - 編輯彈窗、左右分欄日期拍齊與頁面渲染 JS) ===

