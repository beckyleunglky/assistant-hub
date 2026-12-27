# === START: record_module.py (第 1 段 - 共用智慧一句寫入、單據圖片識別與無前綴查詢引擎) ===
import re
from decimal import Decimal, ROUND_HALF_UP
from shared_core import ask_ai, safe_json_extract, get_hk_date_str, get_hk_time_str
from hub_common import finite_decimal
from hub_config import DEFAULT_CONFIG, normalize_category

_CENT = Decimal("0.01")


def _money_decimal(value):
    """Finite Decimal or None (missing). NaN/inf/garbage count as missing,
    never as a number that can poison a stored total."""
    if value in (None, "") or isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.replace("$", "").replace(",", "").strip()
        if not value:
            return None
    return finite_decimal(value, default=None)


def _num_out(d):
    d = d.quantize(_CENT, rounding=ROUND_HALF_UP)
    return int(d) if d == d.to_integral_value() else float(d)


def calc_qty_unit_total(qty, unit_price, amount):
    """數量/單價/總金額三者互算 — the actual total is the source of truth.

    - amount provided, finite and non-zero: keep it exactly as given
      (receipt totals include discounts/rounding qty*unit cannot know);
      derive unit_price only when unit_price is missing/zero.
    - amount missing/zero and unit_price provided: amount = qty * unit.
    - both missing/zero: both stay 0. NaN/inf are treated as missing.
    """
    q = _money_decimal(qty)
    if q is None or q <= 0:
        q = Decimal(1)
    u = _money_decimal(unit_price)
    a = _money_decimal(amount)
    if a is not None and a != 0:
        if u is None or u == 0:
            u = a / q
    elif u is not None and u != 0:
        a = q * u
    else:
        u = Decimal(0)
        a = Decimal(0)
    return _num_out(q), _num_out(u), _num_out(a)


def is_amount_category(category, config=None):
    cfg = config or DEFAULT_CONFIG
    cats = {normalize_category(c) for c in cfg.get("amount_categories") or []}
    return normalize_category(category) in cats


def is_inventory_category(category, config=None):
    cfg = config or DEFAULT_CONFIG
    cats = {normalize_category(c) for c in cfg.get("inventory_categories") or []}
    return normalize_category(category) in cats

def smart_parse_or_query(
    text,
    schema_hint,
    records_summary,
    prefer="gemini",
    client_date="",
    client_time="",
    client_tz="",
    image_b64="",
    image_mime="image/jpeg",
):
    today = client_date or get_hk_date_str()
    now_time = client_time or get_hk_time_str()
    tz_label = f"（時區：{client_tz}）" if client_tz else ""
    img_note = (
        "\n【單據圖片識別指引】：使用者附加了一張單據、收據或截圖，請仔細辨識圖中的日期、商戶、各個商品/維修/庫存項目、數量、單價與總金額，"
        "若圖中有多樣商品請拆成多筆獨立項目；若使用者同時輸入補充文字（如付款方式、部門或分類），請套用到各項中。"
        if image_b64
        else ""
    )

    sys_prompt = (
        f"你是智能資料管家。使用者所在地當前日期 {today}，時間 {now_time}{tz_label}。\n"
        "請先判斷使用者的輸入是【A. 新增紀錄】還是【B. 查詢/提問過往紀錄】：\n"
        "【情況 A：新增紀錄】\n"
        "如果使用者在記錄一筆或多筆新事件（或上傳單據圖片要求入帳），"
        "請嚴格依照以下欄位規則拆解成獨立項目，回傳 JSON：{\"mode\":\"write\",\"items\":[...]}\n"
        f"{schema_hint}{img_note}\n"
        "【情況 B：查詢/提問過往紀錄】\n"
        "如果使用者在發問、統計、搜尋或核對過去的紀錄，請嚴格根據下方【紀錄清單】實際存在的資料回答，"
        "絕不可編造或虛構不存在的日期與時間；直接輸出重點答案，絕對不要加上「你的精準回答：」或「根據紀錄：」等開場前綴。"
        "回傳 JSON：{\"mode\":\"query\",\"answer\":\"直接回答內容\"}\n"
        f"【紀錄清單】：\n{records_summary}\n"
        "只輸出純 JSON，不要加任何 Markdown 標記。"
    )

    ai_res = ask_ai(
        text,
        system_prompt=sys_prompt,
        json_mode=True,
        prefer=prefer,
        image_b64=image_b64,
        image_mime=image_mime,
    )
    if not ai_res.get("ok"):
        # Never forward provider/exception text to the client.
        return {"ok": False, "error": "AI 處理失敗，請稍後再試"}

    parsed = safe_json_extract(ai_res.get("text", ""))
    if not parsed or not isinstance(parsed, dict):
        return {"ok": False, "error": "AI 回傳格式無法解析"}

    mode = str(parsed.get("mode") or "write").strip().lower()
    if mode == "query":
        ans = str(parsed.get("answer") or "找不到相關紀錄。").strip()
        ans = re.sub(r"^(你的精準回答|精準回答|回答|查詢結果)\s*[：:]\s*", "", ans)
        return {
            "ok": True,
            "mode": "query",
            "engine": ai_res.get("engine"),
            "answer": ans,
        }

    items = parsed.get("items")
    if not isinstance(items, list):
        items = [parsed] if parsed.get("item") else []
    items = [it for it in items if isinstance(it, dict)][:50]

    return {
        "ok": True,
        "mode": "write",
        "engine": ai_res.get("engine"),
        "items": items,
    }

def build_records_context(records, query_text="", limit=100):
    all_recs = records or []
    keywords = [w.lower() for w in re.findall(r"[\u4e00-\u9fff]+|[a-zA-Z0-9]+", query_text or "") if len(w) >= 1]
    matched = []
    if keywords:
        for r in all_recs:
            blob = f"{r.get('item','')} {r.get('sub_cat','')} {r.get('note','')}".lower()
            if any(k in blob for k in keywords):
                matched.append(r)

    chosen = []
    seen = set()
    for r in (matched + all_recs[:limit]):
        rid = r.get("row_id") or id(r)
        if rid in seen:
            continue
        seen.add(rid)
        chosen.append(r)
        if len(chosen) >= 130:
            break

    lines = []
    for r in chosen:
        cat = r.get("cat_label") or r.get("category") or ""
        dt = r.get("date") or ""
        item = r.get("item") or ""
        sub = r.get("sub_cat") or ""
        note = r.get("note") or ""
        amt = r.get("amount")
        amt_s = f"${amt}" if amt else ""
        lines.append(f"{dt} [{cat}] {item} {amt_s} {sub} {note}".strip())
    return "\n".join(lines)
# === END: record_module.py (第 1 段 - 共用智慧一句寫入、單據圖片識別與無前綴查詢引擎) ===



# === START: record_module.py (第 2 段 - 共用單據圖片壓縮上傳、無捲軸自動撐高預覽框與小標題修改彈窗) ===
EDIT_MODAL_HTML = r'''<div id="editRecMask" class="modal-mask hidden">
  <div class="modal-box" style="max-width:440px;">
    <div style="font-size:16px;font-weight:800;margin-bottom:10px;" id="editModalTitle">✏️ 修改紀錄內容</div>
    <input type="hidden" id="editRowId">
    <input type="hidden" id="editRecordId">
    <input type="hidden" id="editCategory">
    <div id="editDynamicFields"></div>
    <div class="row" style="margin-top:12px;margin-bottom:0;justify-content:space-between;align-items:center;">
      <button class="btn btn-danger btn-sm" onclick="deleteCurrentRecord()">🗑️ 刪除</button>
      <div style="display:flex;gap:8px;">
        <button class="btn btn-sub btn-sm" onclick="closeEditModal()">取消</button>
        <button class="btn btn-sm" style="background:var(--success);" onclick="saveEditedRecord()">儲存修改</button>
      </div>
    </div>
  </div>
</div>'''

RECORD_JS_COMMON = r'''
let PARSED_ITEMS = [];
let SELECTED_PHOTO_B64 = "";
let SELECTED_PHOTO_MIME = "image/jpeg";

function autoResizeBox(el) {
  if (!el) return;
  el.style.height = "auto";
  el.style.height = (el.scrollHeight + 4) + "px";
}

function getDeviceClock() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  let tz = "";
  try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch (e) {}
  return { client_date: y + "-" + m + "-" + day, client_time: hh + ":" + mm, client_tz: tz };
}

function clearSelectedPhoto() {
  SELECTED_PHOTO_B64 = "";
  SELECTED_PHOTO_MIME = "image/jpeg";
  ["receiptFileInput", "cameraFileInput", "galleryFileInput"].forEach(id => {
    const inp = document.getElementById(id);
    if (inp) inp.value = "";
  });
  const wrap = document.getElementById("photoPreviewWrap");
  if (wrap) wrap.classList.add("hidden");
  const thumb = document.getElementById("photoThumb");
  if (thumb) thumb.src = "";
}

function handlePhotoSelected(inputEl) {
  const file = inputEl && inputEl.files && inputEl.files[0];
  if (!file) return;
  setSync("壓縮圖片...");
  const reader = new FileReader();
  reader.onload = function(e) {
    const img = new Image();
    img.onload = function() {
      const maxDim = 1280;
      let w = img.width, h = img.height;
      if (w > maxDim || h > maxDim) {
        if (w > h) { h = Math.round(h * maxDim / w); w = maxDim; }
        else { w = Math.round(w * maxDim / h); h = maxDim; }
      }
      const canvas = document.createElement("canvas");
      canvas.width = w;
      canvas.height = h;
      const ctx = canvas.getContext("2d");
      ctx.drawImage(img, 0, 0, w, h);
      const dataUrl = canvas.toDataURL("image/jpeg", 0.82);
      SELECTED_PHOTO_B64 = dataUrl;
      SELECTED_PHOTO_MIME = "image/jpeg";

      const thumb = document.getElementById("photoThumb");
      if (thumb) thumb.src = dataUrl;
      const lbl = document.getElementById("photoNameLabel");
      if (lbl) lbl.textContent = file.name || "已選取單據圖片";
      const wrap = document.getElementById("photoPreviewWrap");
      if (wrap) wrap.classList.remove("hidden");
      setSync("圖片就緒");
    };
    img.src = e.target.result;
  };
  reader.readAsDataURL(file);
}

function clearPreviewBox() {
  document.getElementById("smartInput").value = "";
  clearSelectedPhoto();
  document.getElementById("previewBox").classList.add("hidden");
  const pArea = document.getElementById("previewTextArea");
  pArea.value = "";
  pArea.style.height = "auto";
  const saveBtn = document.getElementById("confirmSaveBtn");
  if (saveBtn) saveBtn.classList.remove("hidden");
  PARSED_ITEMS = [];
}

function labeledField(label, inputHtml) {
  return '<div style="flex:1;min-width:0;"><div class="muted" style="font-size:11px;margin-bottom:3px;font-weight:600;">' + escapeHtml(label) + '</div>' + inputHtml + '</div>';
}

function syncQtyPriceTotal(changed) {
  const qEl = document.getElementById("ef_qty");
  const uEl = document.getElementById("ef_unit_price");
  const aEl = document.getElementById("ef_amount");
  if (!qEl || !uEl || !aEl) return;
  const q = parseFloat(qEl.value) || 0;
  const u = parseFloat(uEl.value) || 0;
  const a = parseFloat(aEl.value) || 0;

  if (changed === "qty" || changed === "unit_price") {
    if (q > 0 && u > 0) {
      aEl.value = Number((q * u).toFixed(2));
    } else if (changed === "qty" && q > 0 && a > 0 && u === 0) {
      uEl.value = Number((a / q).toFixed(2));
    }
  } else if (changed === "amount") {
    if (q > 0 && a > 0) {
      uEl.value = Number((a / q).toFixed(2));
    }
  }
}

function renderLabeledSchema(schemaRows, fields) {
  return schemaRows.map(rowSpec => {
    const cols = rowSpec.map(col => {
      const key = col[0], label = col[1], type = col[2] || "text";
      const val = fields[key] !== undefined && fields[key] !== null ? fields[key] : "";
      let extra = "";
      if (key === "qty" || key === "unit_price" || key === "amount") {
        extra = ' oninput="syncQtyPriceTotal(\'' + key + '\')"';
      }
      return labeledField(label, '<input type="' + escapeAttr(type) + '" id="ef_' + escapeAttr(key) + '" value="' + escapeAttr(val) + '"' + extra + '>');
    }).join("");
    return '<div class="row">' + cols + '</div>';
  }).join("");
}

function closeEditModal() {
  const m = document.getElementById("editRecMask");
  if (m) m.classList.add("hidden");
}

async function aiParseInput() {
  const text = document.getElementById("smartInput").value.trim();
  if (!text && !SELECTED_PHOTO_B64) return alert("請先輸入內容、問題或選取單據圖片");
  setSync(SELECTED_PHOTO_B64 ? "識別單據中..." : "處理中...");
  try {
    const clk = getDeviceClock();
    const res = await fetch(BASE_PATH + "/api/parse", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({
        text,
        image_b64: SELECTED_PHOTO_B64,
        image_mime: SELECTED_PHOTO_MIME,
        ...clk
      })
    });
    const out = await res.json().catch(() => ({}));
    if (!res.ok || !out.ok) {
      setSync("失敗", false);
      return alert(out.error || "處理失敗");
    }
    const pBox = document.getElementById("previewBox");
    const pTitle = document.getElementById("previewTitle");
    const pHint = document.getElementById("previewHint");
    const pArea = document.getElementById("previewTextArea");
    const saveBtn = document.getElementById("confirmSaveBtn");

    if (out.mode === "query") {
      PARSED_ITEMS = [];
      pTitle.textContent = "💡 查詢結果";
      if (pHint) pHint.textContent = "根據紀錄回答";
      pArea.value = out.answer || "找不到相關紀錄。";
      if (saveBtn) saveBtn.classList.add("hidden");
      pBox.classList.remove("hidden");
      autoResizeBox(pArea);
      setSync("已回答");
      return;
    }

    PARSED_ITEMS = out.items || [];
    pTitle.textContent = "📋 解析結果（共 " + PARSED_ITEMS.length + " 項）";
    if (pHint) pHint.textContent = "可直接改字";
    pArea.value = formatItemsToLines(PARSED_ITEMS);
    if (saveBtn) saveBtn.classList.remove("hidden");
    pBox.classList.remove("hidden");
    autoResizeBox(pArea);
    setSync("已解析");
  } catch (e) {
    setSync("連線錯誤", false);
  }
}

let SAVE_IN_FLIGHT = false;
let SAVE_REQUEST_ID = "";
let SAVE_REQUEST_RAW = "";
function _saveRequestId(raw) {
  // Stable for one preview so a retry after a slow/timed-out save is
  // recognised server-side as the same submission; editing the preview
  // (or a fresh parse) mints a new ID.
  if (SAVE_REQUEST_ID && SAVE_REQUEST_RAW === raw) return SAVE_REQUEST_ID;
  SAVE_REQUEST_RAW = raw;
  SAVE_REQUEST_ID = (window.crypto && crypto.randomUUID)
    ? crypto.randomUUID()
    : "req-" + Date.now() + "-" + Math.random().toString(36).slice(2, 10);
  return SAVE_REQUEST_ID;
}

async function confirmSaveRecord() {
  if (SAVE_IN_FLIGHT) return;
  const raw = document.getElementById("previewTextArea").value.trim();
  const items = parseLinesToItems(raw);
  if (!items.length) return alert("預覽內容不能為空");
  SAVE_IN_FLIGHT = true;
  const saveBtn = document.getElementById("confirmSaveBtn");
  if (saveBtn) { saveBtn.disabled = true; saveBtn.textContent = "寫入中..."; }
  setSync("寫入中...");
  try {
    const clk = getDeviceClock();
    const res = await fetch(BASE_PATH + "/api/record", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ items, client_request_id: _saveRequestId(raw), ...clk })
    });
    const out = await res.json().catch(() => ({}));
    if (!res.ok || !out.ok) {
      // Keep the preview/input intact so nothing typed is lost; reload the
      // list so any partially-saved rows (207) are visible before retrying.
      setSync("寫入失敗", false);
      alert((out.error || "寫入失敗") + (out.saved_count ? "（已儲存 " + out.saved_count + " 筆，請核對清單後再改預覽內容）" : ""));
      await loadDash(true);
      return;
    }
    if (out.crosspost && !out.crosspost.ok) {
      alert("已儲存，但同步到 Ops Purchasing 失敗，紀錄清單會標示未同步，可按「重試同步」。");
    }
    SAVE_REQUEST_ID = "";
    SAVE_REQUEST_RAW = "";
    clearPreviewBox();
    await loadDash(true);
  } catch (e) {
    setSync("連線失敗", false);
  } finally {
    SAVE_IN_FLIGHT = false;
    if (saveBtn) { saveBtn.disabled = false; saveBtn.textContent = "確認寫入 Google Sheet"; }
  }
}

async function retryCrosspost(btn) {
  const recordId = btn && btn.dataset ? btn.dataset.recordId : "";
  if (!recordId) return;
  setSync("同步中...");
  try {
    const res = await fetch(BASE_PATH + "/api/record", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ sub_action: "retry_crosspost", record_id: recordId })
    });
    const out = await res.json().catch(() => ({}));
    if (!res.ok || !out.ok) {
      setSync("同步失敗", false);
      alert(out.error || "同步失敗，請稍後再試");
      await loadDash(true);
      return;
    }
    await loadDash(true);
  } catch (e) {
    setSync("連線失敗", false);
    alert("連線失敗，請稍後再試");
  }
}
'''
# === END: record_module.py (第 2 段 - 共用單據圖片壓縮上傳、無捲軸自動撐高預覽框與小標題修改彈窗) ===



