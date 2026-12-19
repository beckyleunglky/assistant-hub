# === START: cal_module.py (共用 Google Calendar 日程讀取、新增與前端卡片模組) ===
def fetch_cal_events(gas_client, days=14, use_cache=True):
    events = []
    try:
        cal_res = gas_client.post_json({"action": "cal_list", "days": days})
        if isinstance(cal_res, dict) and cal_res.get("ok"):
            for ev in cal_res.get("events", []):
                events.append({
                    "id": ev.get("id") or "",
                    "title": ev.get("title") or "",
                    "start": str(ev.get("start") or "")[:16].replace("T", " "),
                    "desc": ev.get("desc") or ""
                })
    except Exception:
        pass
    return events

def handle_cal_action(gas_client, body):
    title = str(body.get("title") or "").strip()
    start_str = str(body.get("start") or "").strip()
    if not title or not start_str:
        return {"ok": False, "error": "請填寫活動標題與時間"}
    res = gas_client.post_json({
        "action": "cal_add",
        "title": title,
        "start": start_str,
        "desc": str(body.get("desc") or "").strip()
    })
    return {"ok": True, "res": res}

CAL_HTML_CARD = r'''<div class="card">
  <div class="card-title"><span>📅 新增日程 (Google Calendar)</span></div>
  <div class="row">
    <input type="text" id="calTitle" placeholder="日程標題（例如：玲姐放假 / 師傅上門）">
  </div>
  <div class="row">
    <input type="datetime-local" id="calStart">
    <input type="text" id="calDesc" placeholder="備註（選填）">
  </div>
  <button class="btn" style="width:100%;" onclick="addCalEvent()">寫入 Google 日曆</button>
</div>
<div class="card">
  <div class="card-title"><span>未來 14 天日程</span><span class="muted" id="calCount">0 項</span></div>
  <div id="calList"><div class="muted">載入中...</div></div>
</div>'''

CAL_JS_LOGIC = r'''
async function addCalEvent() {
  const title = document.getElementById("calTitle").value.trim();
  const start = document.getElementById("calStart").value;
  if (!title || !start) return alert("請填寫日程標題與時間");
  setSync("寫入日曆...");
  await fetch(BASE_PATH + "/api/cal", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ title, start, desc: document.getElementById("calDesc").value.trim() })
  });
  document.getElementById("calTitle").value = "";
  document.getElementById("calDesc").value = "";
  await loadDash(true);
}

function renderEvents() {
  const listEl = document.getElementById("calList");
  if (!listEl) return;
  const evs = DASH_DATA.events || [];
  document.getElementById("calCount").textContent = evs.length + " 項";
  if (!evs.length) {
    listEl.innerHTML = '<div class="muted">未來 14 天暫無日程</div>';
    return;
  }
  listEl.innerHTML = evs.map(e =>
    '<div class="list-item"><div style="flex:1;"><div style="font-weight:700;font-size:14px;">' + (e.title || "") + '</div><div class="muted" style="margin-top:3px;">🕒 ' + (e.start || "") + (e.desc ? " · " + e.desc : "") + '</div></div></div>'
  ).join("");
}
'''
# === END: cal_module.py (共用 Google Calendar 日程讀取、新增與前端卡片模組) ===
