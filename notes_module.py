# === START: notes_module.py (第 1 段 - 共用主題筆記後端讀取、置頂重點、Gemini連結與條列筆記引擎) ===
import time
from shared_core import get_hk_date_str

def parse_notes_sheet(values, sheet_name="notes"):
    if not values or len(values) < 2:
        return []

    headers = [str(h).strip() for h in values[0]]
    note_map = {}

    for idx, row in enumerate(values[1:], start=2):
        r = {}
        for col_i, h in enumerate(headers):
            r[h] = row[col_i] if col_i < len(row) else ""

        nid = str(r.get("NoteID") or r.get("ProjectID") or "").strip()
        title = str(r.get("主題名稱") or r.get("Project名") or nid).strip()
        if not nid and not title:
            continue
        if not nid:
            nid = title.lower().replace(" ", "_")[:24]

        pinned = str(r.get("置頂重點") or r.get("人設指令") or "").strip()
        gem_url = str(r.get("Gemini連結") or "").strip()
        item_txt = str(r.get("筆記內容") or r.get("內容") or "").strip()

        if nid not in note_map:
            note_map[nid] = {
                "note_id": nid,
                "title": title,
                "pinned": pinned,
                "gemini_url": gem_url,
                "meta_row_id": f"{sheet_name}:{idx}",
                "entries": []
            }
        else:
            if pinned:
                note_map[nid]["pinned"] = pinned
                note_map[nid]["meta_row_id"] = f"{sheet_name}:{idx}"
            if gem_url:
                note_map[nid]["gemini_url"] = gem_url
                note_map[nid]["meta_row_id"] = f"{sheet_name}:{idx}"

        if item_txt:
            note_map[nid]["entries"].append({
                "row_id": f"{sheet_name}:{idx}",
                "text": item_txt
            })

    for obj in note_map.values():
        obj["entries"].reverse()

    return list(note_map.values())

def handle_notes_action(gas_client, sheet_name, body):
    sub = str(body.get("sub_action") or "").strip()

    if sub == "create_topic":
        title = str(body.get("title") or "").strip()
        if not title:
            return {"ok": False, "error": "請輸入主題名稱"}
        nid = f"note_{int(time.time() * 1000)}"
        pinned = str(body.get("pinned") or "").strip()
        gem_url = str(body.get("gemini_url") or "").strip()
        row = [nid, title, pinned, gem_url, ""]
        res = gas_client.post_json({"sheet": sheet_name, "action": "append", "rows": [row]})
        return {"ok": True, "note_id": nid, "res": res}

    if sub == "save_meta":
        meta_row_id = str(body.get("meta_row_id") or "")
        nid = str(body.get("note_id") or "").strip()
        title = str(body.get("title") or "").strip()
        pinned = str(body.get("pinned") or "").strip()
        gem_url = str(body.get("gemini_url") or "").strip()

        if ":" in meta_row_id:
            _, idx_str = meta_row_id.split(":", 1)
            row_index = int(idx_str)
            values = gas_client.read_sheet(sheet_name, use_cache=False)
            existing_entry = ""
            if values and len(values) >= row_index and len(values[row_index - 1]) >= 5:
                existing_entry = values[row_index - 1][4]
            row = [nid, title, pinned, gem_url, existing_entry]
            res = gas_client.post_json({
                "sheet": sheet_name,
                "action": "update",
                "row_index": row_index,
                "row": row
            })
            return {"ok": True, "res": res}

        row = [nid, title, pinned, gem_url, ""]
        res = gas_client.post_json({"sheet": sheet_name, "action": "append", "rows": [row]})
        return {"ok": True, "res": res}

    if sub == "add_entry":
        nid = str(body.get("note_id") or "").strip()
        title = str(body.get("title") or "").strip()
        text = str(body.get("text") or "").strip()
        if not text:
            return {"ok": False, "error": "請輸入筆記內容"}
        dated_text = f"[{get_hk_date_str()}] {text}"
        row = [nid, title, "", "", dated_text]
        res = gas_client.post_json({"sheet": sheet_name, "action": "append", "rows": [row]})
        return {"ok": True, "res": res}

    if sub == "delete_entry":
        row_id = str(body.get("row_id") or "")
        if ":" not in row_id:
            return {"ok": False, "error": "Invalid row_id"}
        _, idx_str = row_id.split(":", 1)
        res = gas_client.post_json({
            "sheet": sheet_name,
            "action": "delete",
            "row_index": int(idx_str)
        })
        return {"ok": True, "res": res}

    return {"ok": False, "error": "Unknown sub_action"}
# === END: notes_module.py (第 1 段 - 共用主題筆記後端讀取、置頂重點、Gemini連結與條列筆記引擎) ===

# === START: notes_module.py (第 2 段 - 共用主題筆記前端 HTML 手風琴介面與 JS 邏輯) ===
NOTES_HTML_CARD = r'''<div class="card">
  <div class="card-title">
    <span>📂 主題筆記（點擊展開）</span>
    <button class="btn btn-sub btn-sm" style="padding:4px 10px;font-size:12px;" onclick="createNewNoteTopic()">+ 新主題</button>
  </div>
  <div id="notesAccordionList"><div class="muted">載入中...</div></div>
</div>'''

NOTES_JS_LOGIC = r'''
let OPEN_NOTE_ID = "";

function toggleNoteTopic(nid) {
  OPEN_NOTE_ID = (OPEN_NOTE_ID === nid) ? "" : nid;
  renderNotes();
}

async function createNewNoteTopic() {
  const title = prompt("請輸入新主題名稱（例如：Diet、Skin、旅遊、工作）：");
  if (!title || !title.trim()) return;
  setSync("建立主題...");
  const res = await fetch(BASE_PATH + "/api/notes", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "create_topic", title: title.trim() })
  });
  const out = await res.json();
  if (out.ok && out.note_id) OPEN_NOTE_ID = out.note_id;
  await loadDash(true);
}

async function saveNoteMeta(idx) {
  const n = (DASH_DATA.notes || [])[idx];
  if (!n) return;
  const pinned = document.getElementById("note_pin_" + idx).value.trim();
  const gemini_url = document.getElementById("note_url_" + idx).value.trim();
  setSync("儲存主題資料...");
  await fetch(BASE_PATH + "/api/notes", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({
      sub_action: "save_meta",
      meta_row_id: n.meta_row_id,
      note_id: n.note_id,
      title: n.title,
      pinned,
      gemini_url
    })
  });
  await loadDash(true);
}

async function addNoteEntry(idx) {
  const n = (DASH_DATA.notes || [])[idx];
  if (!n) return;
  const input = document.getElementById("note_add_" + idx);
  const text = input.value.trim();
  if (!text) return alert("請輸入筆記內容");
  input.value = "";
  setSync("新增筆記...");
  await fetch(BASE_PATH + "/api/notes", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({
      sub_action: "add_entry",
      note_id: n.note_id,
      title: n.title,
      text
    })
  });
  await loadDash(true);
}

async function deleteNoteEntry(rowId) {
  if (!confirm("確定刪除此條筆記？")) return;
  setSync("刪除筆記...");
  await fetch(BASE_PATH + "/api/notes", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "delete_entry", row_id: rowId })
  });
  await loadDash(true);
}

function copyNoteBundle(idx) {
  const n = (DASH_DATA.notes || [])[idx];
  if (!n) return;
  const lines = ["【主題：" + n.title + "】"];
  if (n.pinned) lines.push("重點備忘：\n" + n.pinned);
  if (n.entries && n.entries.length) {
    lines.push("近期筆記：\n" + n.entries.map(e => "- " + e.text).join("\n"));
  }
  navigator.clipboard.writeText(lines.join("\n\n"));
  setSync("已複製筆記");
}

function renderNotes() {
  const container = document.getElementById("notesAccordionList");
  if (!container) return;
  const notes = DASH_DATA.notes || [];
  if (!notes.length) {
    container.innerHTML = '<div class="muted">暫無主題筆記，按右上「+ 新主題」建立</div>';
    return;
  }

  container.innerHTML = notes.map((n, idx) => {
    const isOpen = OPEN_NOTE_ID === n.note_id;
    const count = (n.entries || []).length;
    const arrow = isOpen ? "▾" : "▸";
    const gemBtn = n.gemini_url
      ? '<a href="' + n.gemini_url + '" target="_blank" class="btn btn-sm" style="text-decoration:none;">✨ 開啟 Gemini</a>'
      : '<a href="https://google.com" target="_blank" class="btn btn-sub btn-sm" style="text-decoration:none;">✨ Gemini</a>';

    let bodyHtml = "";
    if (isOpen) {
      const entriesHtml = count
        ? n.entries.map(e => '<div class="list-item" style="padding:7px 0;"><div style="flex:1;font-size:13px;line-height:1.45;">' + e.text + '</div><button class="icon-btn" style="padding:2px 6px;font-size:11px;color:var(--danger);" onclick="deleteNoteEntry(\'' + e.row_id + '\')">刪除</button></div>').join("")
        : '<div class="muted" style="padding:6px 0;">尚無條列筆記</div>';

      bodyHtml = '<div style="padding:10px;background:var(--bg);border-radius:10px;border:1px solid var(--border);margin-top:6px;">'
        + '<div class="muted" style="margin-bottom:4px;">📌 置頂重點 / 長期備忘</div>'
        + '<textarea id="note_pin_' + idx + '" style="min-height:68px;font-size:13px;margin-bottom:8px;" placeholder="輸入此主題的長期重點、個人偏好或常用資料...">' + (n.pinned || "") + '</textarea>'
        + '<div class="muted" style="margin-bottom:4px;">🔗 專屬 Gemini 對話連結</div>'
        + '<div class="row" style="margin-bottom:8px;">'
        + '<input type="url" id="note_url_' + idx + '" placeholder="貼上 https://google.com... 連結" value="' + (n.gemini_url || "") + '" style="font-size:13px;">'
        + '<button class="btn btn-sm" style="background:var(--success);white-space:nowrap;" onclick="saveNoteMeta(' + idx + ')">儲存</button>'
        + '</div>'
        + '<div class="row" style="margin-bottom:10px;justify-content:flex-start;">'
        + gemBtn
        + '<button class="btn btn-sub btn-sm" onclick="copyNoteBundle(' + idx + ')">📋 複製全部筆記</button>'
        + '</div>'
        + '<div style="border-top:1px dashed var(--border);padding-top:8px;">'
        + '<div class="muted" style="margin-bottom:6px;">📝 條列筆記紀錄</div>'
        + '<div class="row" style="margin-bottom:6px;">'
        + '<input type="text" id="note_add_' + idx + '" placeholder="新增一條筆記..." onkeydown="if(event.key===\'Enter\')addNoteEntry(' + idx + ')">'
        + '<button class="btn btn-sm" style="width:auto;" onclick="addNoteEntry(' + idx + ')">加入</button>'
        + '</div>'
        + entriesHtml
        + '</div></div>';
    }

    return '<div style="border-bottom:1px solid var(--border);padding:8px 0;">'
      + '<div onclick="toggleNoteTopic(\'' + n.note_id + '\')" style="display:flex;justify-content:space-between;align-items:center;cursor:pointer;padding:4px 2px;">'
      + '<div style="font-weight:700;font-size:15px;">' + arrow + ' 📁 ' + n.title + '</div>'
      + '<span class="badge">' + count + ' 條</span>'
      + '</div>'
      + bodyHtml
      + '</div>';
  }).join("");
}
'''
# === END: notes_module.py (第 2 段 - 共用主題筆記前端 HTML 手風琴介面與 JS 邏輯) ===

