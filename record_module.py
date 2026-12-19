# === START: record_module.py (第 1 段 - 共用智慧一句寫入與查詢過往紀錄 AI 核心引擎) ===
from shared_core import ask_ai, safe_json_extract, get_hk_date_str, get_hk_time_str

def smart_parse_or_query(text, schema_hint, records_summary, prefer="gemini"):
    today = get_hk_date_str()
    now_time = get_hk_time_str()
    sys_prompt = (
        f"你是智能資料管家。今天香港日期 {today}，時間 {now_time}。\n"
        "請先判斷使用者的輸入是【A. 新增紀錄】還是【B. 查詢/提問過往紀錄】：\n"
        "【情況 A：新增紀錄】\n"
        "如果使用者在記錄一筆或多筆新事件（例如消費、飲食、庫存變動、測量數值、維修、採購），"
        "請嚴格依照以下欄位規則拆解成獨立項目，回傳 JSON：{\"mode\":\"write\",\"items\":[...]}\n"
        f"{schema_hint}\n"
        "【情況 B：查詢/提問過往紀錄】\n"
        "如果使用者在發問、統計、搜尋或核對過去的紀錄（例如：幾時買過、食咗幾多錢、剩幾多庫存、上次維修係幾時），"
        "請根據下方提供的【近期紀錄摘要】精準計算並用自然繁體中文回答，回傳 JSON：{\"mode\":\"query\",\"answer\":\"你的詳細回答\"}\n"
        f"【近期紀錄摘要】：\n{records_summary}\n"
        "只輸出純 JSON，不要加任何 Markdown 標記。"
    )

    ai_res = ask_ai(text, system_prompt=sys_prompt, json_mode=True, prefer=prefer)
    if not ai_res.get("ok"):
        return {"ok": False, "error": ai_res.get("error", "AI 處理失敗")}

    parsed = safe_json_extract(ai_res.get("text", ""))
    if not parsed or not isinstance(parsed, dict):
        return {"ok": False, "error": "AI 回傳格式無法解析"}

    mode = str(parsed.get("mode") or "write").strip().lower()
    if mode == "query":
        return {
            "ok": True,
            "mode": "query",
            "engine": ai_res.get("engine"),
            "answer": str(parsed.get("answer") or "找不到相關紀錄。").strip()
        }

    items = parsed.get("items")
    if not isinstance(items, list):
        items = [parsed] if parsed.get("item") else []

    return {
        "ok": True,
        "mode": "write",
        "engine": ai_res.get("engine"),
        "items": items
    }

def build_records_context(records, limit=80):
    lines = []
    for r in (records or [])[:limit]:
        cat = r.get("cat_label") or r.get("category") or ""
        dt = r.get("date") or ""
        item = r.get("item") or ""
        sub = r.get("sub_cat") or ""
        note = r.get("note") or ""
        amt = r.get("amount")
        amt_s = f"${amt}" if amt else ""
        lines.append(f"{dt} [{cat}] {item} {amt_s} {sub} {note}".strip())
    return "\n".join(lines)
# === END: record_module.py (第 1 段 - 共用智慧一句寫入與查詢過往紀錄 AI 核心引擎) ===

# === START: record_module.py (第 2 段 - 共用智慧輸入與預覽/查詢雙模式前端 JS 與小標題表單工具) ===
RECORD_JS_COMMON = r'''
let PARSED_ITEMS = [];

function clearPreviewBox() {
  document.getElementById("smartInput").value = "";
  document.getElementById("previewBox").classList.add("hidden");
  document.getElementById("previewTextArea").value = "";
  const saveBtn = document.getElementById("confirmSaveBtn");
  if (saveBtn) saveBtn.classList.remove("hidden");
  PARSED_ITEMS = [];
}

function labeledField(label, inputHtml) {
  return '<div style="flex:1;min-width:0;"><div class="muted" style="font-size:11px;margin-bottom:3px;font-weight:600;">' + label + '</div>' + inputHtml + '</div>';
}

async function aiParseInput() {
  const text = document.getElementById("smartInput").value.trim();
  if (!text) return alert("請先輸入內容或問題");
  setSync("處理中...");
  try {
    const res = await fetch(BASE_PATH + "/api/parse", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ text })
    });
    const out = await res.json();
    if (!out.ok) {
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
      setSync("已回答");
      return;
    }

    PARSED_ITEMS = out.items || [];
    pTitle.textContent = "📋 解析結果（共 " + PARSED_ITEMS.length + " 項）";
    if (pHint) pHint.textContent = "可直接改字";
    pArea.value = formatItemsToLines(PARSED_ITEMS);
    if (saveBtn) saveBtn.classList.remove("hidden");
    pBox.classList.remove("hidden");
    setSync("已解析");
  } catch (e) {
    setSync("連線錯誤", false);
  }
}

async function confirmSaveRecord() {
  const raw = document.getElementById("previewTextArea").value.trim();
  const items = parseLinesToItems(raw);
  if (!items.length) return alert("預覽內容不能為空");
  setSync("寫入中...");
  try {
    const res = await fetch(BASE_PATH + "/api/record", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ items })
    });
    const out = await res.json();
    if (!out.ok) {
      setSync("寫入失敗", false);
      return alert(out.error || "寫入失敗");
    }
    clearPreviewBox();
    await loadDash(true);
  } catch (e) {
    setSync("連線失敗", false);
  }
}
'''
# === END: record_module.py (第 2 段 - 共用智慧輸入與預覽/查詢雙模式前端 JS 與小標題表單工具) ===


