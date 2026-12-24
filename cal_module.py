# === START: cal_module.py (第 1 段 - 自動跟隨裝置所在時區的 Google Calendar 後端引擎) ===
import urllib.request
import json

def fetch_cal_events(gas_client, days=30, use_cache=True):
    events = []
    if not getattr(gas_client, "url", ""):
        return events
    try:
        sep = "&" if "?" in gas_client.url else "?"
        url = f"{gas_client.url}{sep}action=get_cal"
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for ev in data.get("events", []):
            events.append({
                "id": ev.get("id") or "",
                "title": ev.get("title") or "",
                "all_day": bool(ev.get("all_day")),
                "start": str(ev.get("start") or ""),
                "end": str(ev.get("end") or ""),
                "location": ev.get("location") or ""
            })
    except Exception:
        pass
    return events

def handle_cal_action(gas_client, body):
    sub = str(body.get("sub_action") or "add").strip()
    if sub == "delete":
        ev_id = str(body.get("id") or "").strip()
        if not ev_id:
            return {"ok": False, "error": "Missing event id"}
        res = gas_client.post_json({"action": "cal_update", "id": ev_id, "delete": True})
        return {"ok": True, "res": res}

    title = str(body.get("title") or "").strip()
    start_iso = str(body.get("start_iso") or "").strip()
    end_iso = str(body.get("end_iso") or "").strip()
    all_day = bool(body.get("all_day"))
    loc = str(body.get("location") or "").strip()

    if not title or not start_iso:
        return {"ok": False, "error": "請填寫標題與日期"}

    if all_day:
        res = gas_client.post_json({
            "action": "cal_add",
            "title": title,
            "all_day": True,
            "start": start_iso,
            "location": loc
        })
        return {"ok": True, "res": res}

    res = gas_client.post_json({
        "action": "cal_add",
        "title": title,
        "all_day": False,
        "start": start_iso,
        "end": end_iso or start_iso,
        "location": loc
    })
    return {"ok": True, "res": res}
# === END: cal_module.py (第 1 段 - 自動跟隨裝置所在時區的 Google Calendar 後端引擎) ===

# === START: cal_module.py (第 2 段 - 手機自適應月曆網格與 Tag 快捷填入 HTML) ===
CAL_HTML_CARD = r'''<div class="card" style="overflow:hidden;">
  <div class="card-title">
    <div style="display:flex;align-items:center;gap:6px;">
      <button class="btn btn-sub btn-sm" style="padding:4px 8px;" onclick="shiftCal(-1)">◀</button>
      <span id="calHeaderLabel" style="font-weight:800;font-size:15px;">2026年12月</span>
      <button class="btn btn-sub btn-sm" style="padding:4px 8px;" onclick="shiftCal(1)">▶</button>
    </div>
    <div class="pill-group" style="margin-bottom:0;">
      <button type="button" class="pill active" id="calViewMonthBtn" onclick="setCalView('month')">月</button>
      <button type="button" class="pill" id="calViewWeekBtn" onclick="setCalView('week')">週</button>
    </div>
  </div>
  <div style="display:grid;grid-template-columns:repeat(7,minmax(0,1fr));width:100%;text-align:center;font-size:11px;font-weight:700;color:var(--muted);margin-bottom:4px;">
    <div>日</div><div>一</div><div>二</div><div>三</div><div>四</div><div>五</div><div>六</div>
  </div>
  <div id="calGrid" style="display:grid;grid-template-columns:repeat(7,minmax(0,1fr));width:100%;gap:2px;"></div>
</div>

<div class="card">
  <div class="card-title">
    <span id="calSelDateTitle">📌 選定日期日程</span>
    <span class="muted" id="calCount">0 項</span>
  </div>
  <div id="calDayList" style="margin-bottom:10px;"><div class="muted">載入中...</div></div>
  <div style="border-top:1px dashed var(--border);padding-top:10px;">
    <div id="calTagBarWrap" style="margin-bottom:8px;">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px;">
        <span class="muted">🏷️ 常用字眼</span>
        <button type="button" class="btn btn-sub btn-sm" style="padding:3px 8px;font-size:11px;" onclick="toggleTagModal(true)">+ 管理 Tag</button>
      </div>
      <div class="pill-group" id="calTagCatList" style="margin-bottom:6px;"></div>
      <div class="pill-group hidden" id="calTagChipList" style="margin-bottom:4px;padding:8px;background:var(--bg);border-radius:10px;border:1px dashed var(--border);"></div>
    </div>
    <div class="row">
      <input type="text" id="calTitle" placeholder="新增日程標題（如：玲姐放假 / 師傅上門）">
    </div>
    <div class="row" style="align-items:center;">
      <label style="display:flex;align-items:center;gap:4px;font-size:13px;white-space:nowrap;cursor:pointer;">
        <input type="checkbox" id="calAllDay" checked onchange="toggleCalTimeRow()" style="width:auto;"> 全天
      </label>
      <input type="text" id="calLoc" placeholder="地點 / 備註（選填）">
    </div>
    <div class="row hidden" id="calTimeRow">
      <input type="time" id="calStartTime" value="10:00">
      <input type="time" id="calEndTime" value="11:00">
    </div>
    <button class="btn" style="width:100%;" onclick="addCalEvent()">寫入 Google 日曆</button>
  </div>
</div>'''
# === END: cal_module.py (第 2 段 - 手機自適應月曆網格與 Tag 快捷填入 HTML) ===


# === START: cal_module.py (第 3 段 - 日期時區轉換、切換控制與新增/刪除日程 JS) ===
CAL_JS_LOGIC = r'''
let CAL_VIEW = "month";
let CAL_CURSOR = new Date();
let CAL_SELECTED = "";

function _fmtYMD(dt) {
  const y = dt.getFullYear();
  const m = String(dt.getMonth() + 1).padStart(2, "0");
  const d = String(dt.getDate()).padStart(2, "0");
  return y + "-" + m + "-" + d;
}

function _localIsoWithOffset(dateStr, timeStr) {
  const parts = dateStr.split("-").map(Number);
  const tParts = (timeStr || "00:00").split(":").map(Number);
  const dt = new Date(parts[0], parts[1] - 1, parts[2], tParts[0] || 0, tParts[1] || 0, 0);
  const offMin = -dt.getTimezoneOffset();
  const sign = offMin >= 0 ? "+" : "-";
  const absMin = Math.abs(offMin);
  const oh = String(Math.floor(absMin / 60)).padStart(2, "0");
  const om = String(absMin % 60).padStart(2, "0");
  const hh = String(dt.getHours()).padStart(2, "0");
  const mm = String(dt.getMinutes()).padStart(2, "0");
  return dateStr + "T" + hh + ":" + mm + ":00" + sign + oh + ":" + om;
}

function _parseEventLocal(ev) {
  const raw = String(ev.start || "");
  if (!raw) return { date: "", time: "全天" };
  const dt = new Date(raw);
  if (isNaN(dt.getTime())) return { date: raw.slice(0, 10), time: ev.all_day ? "全天" : "" };
  const dStr = _fmtYMD(dt);
  if (ev.all_day) return { date: dStr, time: "全天" };
  const hh = String(dt.getHours()).padStart(2, "0");
  const mm = String(dt.getMinutes()).padStart(2, "0");
  return { date: dStr, time: hh + ":" + mm };
}

function setCalView(v) {
  CAL_VIEW = v;
  document.getElementById("calViewMonthBtn").classList.toggle("active", v === "month");
  document.getElementById("calViewWeekBtn").classList.toggle("active", v === "week");
  renderEvents();
}

function shiftCal(step) {
  if (CAL_VIEW === "month") {
    CAL_CURSOR = new Date(CAL_CURSOR.getFullYear(), CAL_CURSOR.getMonth() + step, 1);
  } else {
    CAL_CURSOR = new Date(CAL_CURSOR.getFullYear(), CAL_CURSOR.getMonth(), CAL_CURSOR.getDate() + step * 7);
  }
  renderEvents();
}

function selectCalDate(dStr) {
  CAL_SELECTED = dStr;
  renderEvents();
}

function toggleCalTimeRow() {
  const isAll = document.getElementById("calAllDay").checked;
  document.getElementById("calTimeRow").classList.toggle("hidden", isAll);
}

async function addCalEvent() {
  const title = document.getElementById("calTitle").value.trim();
  if (!title) return alert("請輸入日程標題");
  const targetDate = CAL_SELECTED || _fmtYMD(new Date());
  const all_day = document.getElementById("calAllDay").checked;
  const st = document.getElementById("calStartTime").value || "09:00";
  const et = document.getElementById("calEndTime").value || "10:00";
  setSync("寫入日曆...");
  await fetch(BASE_PATH + "/api/cal", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({
      sub_action: "add",
      title,
      all_day,
      start_iso: _localIsoWithOffset(targetDate, all_day ? "00:00" : st),
      end_iso: _localIsoWithOffset(targetDate, all_day ? "23:59" : et),
      location: document.getElementById("calLoc").value.trim()
    })
  });
  document.getElementById("calTitle").value = "";
  document.getElementById("calLoc").value = "";
  await loadDash(true);
}

async function deleteCalEvent(evId) {
  if (!confirm("確定刪除此日程？")) return;
  setSync("刪除日程...");
  await fetch(BASE_PATH + "/api/cal", {
    method: "POST",
    headers: apiHeaders(),
    body: JSON.stringify({ sub_action: "delete", id: evId })
  });
  await loadDash(true);
}
'''
# === END: cal_module.py (第 3 段 - 日期時區轉換、切換控制與新增/刪除日程 JS) ===


# === START: cal_module.py (第 4 段 - 月曆網格與單日日程渲染 JS) ===
CAL_JS_LOGIC += r'''
function renderEvents() {
  const grid = document.getElementById("calGrid");
  const dayList = document.getElementById("calDayList");
  if (!grid || !dayList) return;

  const todayStr = _fmtYMD(new Date());
  if (!CAL_SELECTED) CAL_SELECTED = todayStr;

  const evs = DASH_DATA.events || [];
  const evMap = {};
  evs.forEach(e => {
    const parsed = _parseEventLocal(e);
    if (!parsed.date) return;
    if (!evMap[parsed.date]) evMap[parsed.date] = [];
    evMap[parsed.date].push({ ...e, _localDate: parsed.date, _localTime: parsed.time });
  });

  let cells = [];
  if (CAL_VIEW === "month") {
    const y = CAL_CURSOR.getFullYear(), m = CAL_CURSOR.getMonth();
    document.getElementById("calHeaderLabel").textContent = y + "年" + (m + 1) + "月";
    const firstDow = new Date(y, m, 1).getDay();
    const daysInMonth = new Date(y, m + 1, 0).getDate();
    for (let i = 0; i < firstDow; i++) cells.push(null);
    for (let d = 1; d <= daysInMonth; d++) cells.push(new Date(y, m, d));
  } else {
    const dow = CAL_CURSOR.getDay();
    const startOfWeek = new Date(CAL_CURSOR.getFullYear(), CAL_CURSOR.getMonth(), CAL_CURSOR.getDate() - dow);
    const endOfWeek = new Date(startOfWeek.getFullYear(), startOfWeek.getMonth(), startOfWeek.getDate() + 6);
    document.getElementById("calHeaderLabel").textContent = (startOfWeek.getMonth() + 1) + "/" + startOfWeek.getDate() + " - " + (endOfWeek.getMonth() + 1) + "/" + endOfWeek.getDate();
    for (let i = 0; i < 7; i++) {
      cells.push(new Date(startOfWeek.getFullYear(), startOfWeek.getMonth(), startOfWeek.getDate() + i));
    }
  }

  grid.innerHTML = cells.map(dt => {
    if (!dt) return '<div style="min-width:0;min-height:46px;"></div>';
    const dStr = _fmtYMD(dt);
    const dayEvs = evMap[dStr] || [];
    const isSel = dStr === CAL_SELECTED;
    const isToday = dStr === todayStr;
    const bg = isSel ? "var(--primary)" : (isToday ? "var(--primary-soft)" : "var(--bg)");
    const fg = isSel ? "#fff" : "var(--text)";
    const tagHtml = dayEvs.slice(0, 2).map(x =>
      '<div style="width:100%;font-size:9px;line-height:1.15;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;background:' + (isSel ? "rgba(255,255,255,0.22)" : "var(--primary-soft)") + ';color:' + (isSel ? "#fff" : "var(--primary)") + ';border-radius:3px;padding:1px 2px;margin-top:2px;">' + x.title + '</div>'
    ).join("");
    return '<div onclick="selectCalDate(\'' + dStr + '\')" style="min-width:0;overflow:hidden;min-height:48px;padding:4px 2px;border-radius:8px;border:1px solid var(--border);background:' + bg + ';color:' + fg + ';cursor:pointer;text-align:center;">'
      + '<div style="font-size:12px;font-weight:' + (isToday || isSel ? "800" : "500") + ';">' + dt.getDate() + '</div>'
      + tagHtml
      + '</div>';
  }).join("");

  document.getElementById("calSelDateTitle").textContent = "📌 " + CAL_SELECTED + " 日程";
  const selEvs = evMap[CAL_SELECTED] || [];
  document.getElementById("calCount").textContent = selEvs.length + " 項";
  if (!selEvs.length) {
    dayList.innerHTML = '<div class="muted">當日暫無日程，可在下方新增</div>';
  } else {
    dayList.innerHTML = selEvs.map(e =>
      '<div class="list-item"><div style="flex:1;"><div style="font-weight:700;font-size:14px;"><span class="badge">' + (e._localTime || "全天") + '</span> ' + e.title + '</div>'
      + (e.location ? '<div class="muted" style="margin-top:2px;">📍 ' + e.location + '</div>' : '')
      + '</div><button class="icon-btn" style="padding:2px 7px;font-size:11px;color:var(--danger);" onclick="deleteCalEvent(\'' + e.id + '\')">刪除</button></div>'
    ).join("");
  }
}
'''
# === END: cal_module.py (第 4 段 - 月曆網格與單日日程渲染 JS) ===

