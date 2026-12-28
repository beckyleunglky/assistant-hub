# cal_module.py — Google Calendar via GAS (Ops).
#
# fetch_cal_events keeps returning a plain list for host compatibility,
# but the list carries .ok / .error attributes so a read failure is
# distinguishable from a genuinely empty calendar; new host code should
# prefer fetch_cal_events_result() -> {"ok", "events", "error"}.
# handle_cal_action checks every GAS result — no false success.
import json
import re
import urllib.request

from hub_common import gas_ok

_ACTIONS = ("add", "edit", "delete")
_ISO_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2})?([+-]\d{2}:?\d{2}|Z)?)?$")


class CalEventList(list):
    """list of events + read status (ok=False means the read failed)."""
    def __init__(self, events=(), ok=True, error=None):
        super().__init__(events)
        self.ok = ok
        self.error = error


def _err(msg, status=400):
    return {"ok": False, "error": msg, "status": status}


def _clean_event(ev):
    if not isinstance(ev, dict):
        return None
    return {
        "id": str(ev.get("id") or ""),
        "title": str(ev.get("title") or ""),
        "all_day": bool(ev.get("all_day")),
        "start": str(ev.get("start") or ""),
        "end": str(ev.get("end") or ""),
        "location": str(ev.get("location") or ""),
    }


def fetch_cal_events_result(gas_client, days=30, use_cache=True):
    """{"ok": bool, "events": [...], "error": str|None}. Uses the GAS
    client's get_params when available so the shared key + cache apply."""
    if not getattr(gas_client, "url", "") and not hasattr(gas_client, "get_params"):
        return {"ok": False, "events": [], "error": "日曆服務未設定"}
    try:
        if hasattr(gas_client, "get_params"):
            data = gas_client.get_params({"action": "get_cal"},
                                         use_cache=use_cache)
        else:
            sep = "&" if "?" in gas_client.url else "?"
            req = urllib.request.Request(
                f"{gas_client.url}{sep}action=get_cal", method="GET")
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return {"ok": False, "events": [], "error": "讀取日曆失敗，請稍後再試"}
    if not isinstance(data, dict) or data.get("ok") is False:
        return {"ok": False, "events": [], "error": "讀取日曆失敗，請稍後再試"}
    raw_events = data.get("events")
    if raw_events is None:
        raw_events = []
    if not isinstance(raw_events, list):
        return {"ok": False, "events": [], "error": "讀取日曆失敗，請稍後再試"}
    events = [e for e in (_clean_event(ev) for ev in raw_events) if e]
    return {"ok": True, "events": events, "error": None}


def fetch_cal_events(gas_client, days=30, use_cache=True):
    result = fetch_cal_events_result(gas_client, days=days,
                                     use_cache=use_cache)
    return CalEventList(result["events"], ok=result["ok"],
                        error=result["error"])


def _strict_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return default


def _post(gas_client, payload, fail_msg):
    try:
        res = gas_client.post_json(payload)
    except Exception:
        return _err(fail_msg, 502)
    if not gas_ok(res):
        return _err(fail_msg, 502)
    return {"ok": True}


def handle_cal_action(gas_client, body):
    if not isinstance(body, dict):
        return _err("請求格式無效")
    sub = str(body.get("sub_action") or "").strip()
    if not sub:
        sub = "add"  # legacy clients
    if sub not in _ACTIONS:
        return _err("未知操作")

    if sub == "delete":
        ev_id = str(body.get("id") or "").strip()
        if not ev_id or len(ev_id) > 500:
            return _err("缺少日程 ID")
        return _post(gas_client,
                     {"action": "cal_update", "id": ev_id, "delete": True},
                     "刪除日程失敗，請稍後再試")

    title = str(body.get("title") or "").strip()
    start_iso = str(body.get("start_iso") or "").strip()
    end_iso = str(body.get("end_iso") or "").strip()
    all_day = _strict_bool(body.get("all_day"), default=False)
    loc = str(body.get("location") or "").strip()
    if not title or len(title) > 200:
        return _err("請填寫標題（最多 200 字）")
    if len(loc) > 500:
        return _err("地點太長")
    if not start_iso or not _ISO_RE.match(start_iso):
        return _err("日期格式無效")
    if end_iso and not _ISO_RE.match(end_iso):
        return _err("結束日期格式無效")
    if end_iso and end_iso < start_iso:
        return _err("結束時間不能早於開始時間")

    ev_id = str(body.get("id") or "").strip()
    if sub == "edit" and (not ev_id or len(ev_id) > 500):
        return _err("缺少日程 ID")
    payload = {
        "action": "cal_update" if sub == "edit" else "cal_add",
        "title": title, "all_day": all_day,
        "start": start_iso, "end": end_iso or start_iso, "location": loc,
    }
    if sub == "edit":
        payload["id"] = ev_id
    return _post(gas_client, payload,
                 "更新日曆失敗，請稍後再試" if sub == "edit" else "寫入日曆失敗，請稍後再試")


# ------------------------------------------------------------------ HTML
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
      <input type="text" id="calTitle" maxlength="200" placeholder="新增日程標題（如：玲姐放假 / 師傅上門）">
    </div>
    <div class="row" style="align-items:center;">
      <label style="display:flex;align-items:center;gap:4px;font-size:13px;white-space:nowrap;cursor:pointer;">
        <input type="checkbox" id="calAllDay" checked onchange="toggleCalTimeRow()" style="width:auto;"> 全天
      </label>
      <input type="text" id="calLoc" placeholder="地點 / 備註（選填）">
    </div>
    <div class="row" style="align-items:center;">
      <span class="muted" style="white-space:nowrap;">開始</span>
      <input type="date" id="calStartDate" onchange="onCalStartDateChange()">
      <span class="muted" style="white-space:nowrap;">結束</span>
      <input type="date" id="calEndDate">
      <button type="button" class="btn btn-sub btn-sm hidden" id="calCancelEditBtn" onclick="cancelCalEdit()">取消編輯</button>
    </div>
    <div class="row hidden" id="calTimeRow">
      <input type="time" id="calStartTime" value="10:00">
      <input type="time" id="calEndTime" value="11:00">
    </div>
    <button class="btn" id="calAddBtn" style="width:100%;" onclick="addCalEvent()">寫入 Google 日曆</button>
  </div>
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

CAL_JS_LOGIC = _ESCAPE_GUARD_JS + r'''
let CAL_VIEW = "month";
let CAL_CURSOR = new Date();
let CAL_SELECTED = "";
let CAL_BUSY = false;
let CAL_EDIT_ID = "";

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

// All-day / date-only values: split Y/M/D directly — never through
// new Date(iso), which would shift the day across timezones.
function _dateOnlyParts(raw) {
  const m = String(raw || "").match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!m) return null;
  return { y: Number(m[1]), m: Number(m[2]), d: Number(m[3]), str: m[1] + "-" + m[2] + "-" + m[3] };
}

// All-day date from GAS may arrive as a timezone-bearing instant
// (e.g. 2026-12-25T16:00:00Z = 2026-12-26 in Hong Kong). Convert those
// to the local date; only bare date / naive values use the Y-M-D prefix.
function _allDayDateStr(raw) {
  const s = String(raw || "").trim();
  if (/(Z|[+-]\d{2}:?\d{2})$/i.test(s)) {
    const dt = new Date(s);
    if (!isNaN(dt.getTime())) return _fmtYMD(dt);
  }
  const p = _dateOnlyParts(s);
  return p ? p.str : "";
}

function _parseEventLocal(ev) {
  const raw = String(ev.start || "");
  if (!raw) return { date: "", time: "全天" };
  if (ev.all_day || /^\d{4}-\d{2}-\d{2}$/.test(raw.trim())) {
    return { date: _allDayDateStr(raw), time: "全天" };
  }
  const dt = new Date(raw);
  if (isNaN(dt.getTime())) {
    const p = _dateOnlyParts(raw);
    return { date: p ? p.str : "", time: "" };
  }
  const hh = String(dt.getHours()).padStart(2, "0");
  const mm = String(dt.getMinutes()).padStart(2, "0");
  return { date: _fmtYMD(dt), time: hh + ":" + mm };
}

// Every calendar date an event covers: [{date, time}] — multi-day events
// render on each covered day. All-day end is exclusive (Google style);
// a timed event ending exactly at midnight does not cover that last day.
function _eventCoveredDays(ev) {
  const start = _parseEventLocal(ev);
  if (!start.date) return [];
  const sp = _dateOnlyParts(start.date);
  let lastDate = start.date;
  let endTime = "";
  const rawEnd = String(ev.end || "");
  if (rawEnd) {
    if (ev.all_day || /^\d{4}-\d{2}-\d{2}$/.test(rawEnd.trim())) {
      const ep = _dateOnlyParts(_allDayDateStr(rawEnd));
      if (ep) {
        const endExclusive = new Date(ep.y, ep.m - 1, ep.d);
        const last = new Date(endExclusive.getFullYear(), endExclusive.getMonth(), endExclusive.getDate() - 1);
        if (_fmtYMD(last) >= start.date) lastDate = _fmtYMD(last);
      }
    } else {
      const endDt = new Date(rawEnd);
      if (!isNaN(endDt.getTime())) {
        lastDate = _fmtYMD(endDt);
        endTime = String(endDt.getHours()).padStart(2, "0") + ":" + String(endDt.getMinutes()).padStart(2, "0");
        if (endTime === "00:00" && lastDate > start.date) {
          const prev = new Date(endDt.getFullYear(), endDt.getMonth(), endDt.getDate() - 1);
          lastDate = _fmtYMD(prev);
          endTime = "";
        }
      }
    }
  }
  const days = [];
  let cursor = new Date(sp.y, sp.m - 1, sp.d);
  for (let i = 0; i < 62; i++) {
    const dStr = _fmtYMD(cursor);
    if (dStr > lastDate) break;
    let time = start.time;
    if (dStr !== start.date) time = (dStr === lastDate && endTime) ? "至 " + endTime : "全天";
    days.push({ date: dStr, time });
    cursor = new Date(cursor.getFullYear(), cursor.getMonth(), cursor.getDate() + 1);
  }
  return days.length ? days : [{ date: start.date, time: start.time }];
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
  if (!CAL_EDIT_ID) {
    const startEl = document.getElementById("calStartDate");
    const endEl = document.getElementById("calEndDate");
    if (startEl) startEl.value = dStr;
    if (endEl && (!endEl.value || endEl.value < dStr)) endEl.value = dStr;
  }
  renderEvents();
}
function onCalStartDateChange() {
  const v = document.getElementById("calStartDate").value;
  if (!v) return;
  CAL_SELECTED = v;
  const endEl = document.getElementById("calEndDate");
  if (endEl && (!endEl.value || endEl.value < v)) endEl.value = v;
  renderEvents();
}
function cancelCalEdit() {
  CAL_EDIT_ID = "";
  document.getElementById("calTitle").value = "";
  document.getElementById("calLoc").value = "";
  document.getElementById("calAddBtn").textContent = "寫入 Google 日曆";
  document.getElementById("calCancelEditBtn").classList.add("hidden");
}
function editCalEvent(evId) {
  const ev = (DASH_DATA.events || []).find(e => e.id === evId);
  if (!ev) return;
  const days = _eventCoveredDays(ev);
  if (!days.length) return;
  CAL_EDIT_ID = evId;
  CAL_SELECTED = days[0].date;
  document.getElementById("calTitle").value = ev.title || "";
  document.getElementById("calLoc").value = ev.location || "";
  document.getElementById("calAllDay").checked = !!ev.all_day;
  document.getElementById("calStartDate").value = days[0].date;
  document.getElementById("calEndDate").value = days[days.length - 1].date;
  toggleCalTimeRow();
  document.getElementById("calAddBtn").textContent = "儲存修改";
  document.getElementById("calCancelEditBtn").classList.remove("hidden");
  renderEvents();
  document.getElementById("calTitle").focus();
}

function toggleCalTimeRow() {
  const isAll = document.getElementById("calAllDay").checked;
  document.getElementById("calTimeRow").classList.toggle("hidden", isAll);
}

async function _calPost(payload) {
  const res = await fetch(BASE_PATH + "/api/cal", {
    method: "POST", headers: apiHeaders(), body: JSON.stringify(payload)
  });
  const out = await res.json().catch(() => ({ ok: false, error: "伺服器回應無效" }));
  if (!res.ok || !out.ok) throw new Error(out.error || "操作失敗");
  return out;
}

async function addCalEvent() {
  if (CAL_BUSY) return;
  const titleEl = document.getElementById("calTitle");
  const locEl = document.getElementById("calLoc");
  const title = titleEl.value.trim();
  if (!title) return alert("請輸入日程標題");
  const targetDate = document.getElementById("calStartDate").value || CAL_SELECTED || _fmtYMD(new Date());
  const all_day = document.getElementById("calAllDay").checked;
  const st = document.getElementById("calStartTime").value || "09:00";
  const et = document.getElementById("calEndTime").value || "10:00";
  const endDate = document.getElementById("calEndDate").value || targetDate;
  if (endDate < targetDate) return alert("結束日期不能早於開始日期");
  if (!all_day && endDate === targetDate && et <= st) return alert("結束時間要遲過開始時間");
  CAL_BUSY = true;
  setSync("寫入日曆...");
  try {
    await _calPost({
      sub_action: CAL_EDIT_ID ? "edit" : "add", id: CAL_EDIT_ID, title, all_day,
      start_iso: _localIsoWithOffset(targetDate, all_day ? "00:00" : st),
      end_iso: _localIsoWithOffset(endDate, all_day ? "23:59" : et),
      location: locEl.value.trim()
    });
    cancelCalEdit();
    setSync("已同步");
    await loadDash(true);
  } catch (e) {
    setSync("寫入失敗", false);
    alert("寫入日曆失敗：" + e.message);
  } finally { CAL_BUSY = false; }
}

async function deleteCalEvent(evId) {
  if (CAL_BUSY || !evId) return;
  if (!confirm("確定刪除此日程？")) return;
  const backup = [...(DASH_DATA.events || [])];
  DASH_DATA.events = backup.filter(e => e.id !== evId);
  renderEvents();
  CAL_BUSY = true;
  setSync("刪除日程...");
  try {
    await _calPost({ sub_action: "delete", id: evId });
    setSync("已同步");
    await loadDash(true);
  } catch (e) {
    DASH_DATA.events = backup;
    renderEvents();
    setSync("刪除失敗", false);
    alert("刪除日程失敗：" + e.message);
  } finally { CAL_BUSY = false; }
}

function renderEvents() {
  const grid = document.getElementById("calGrid");
  const dayList = document.getElementById("calDayList");
  if (!grid || !dayList) return;
  const todayStr = _fmtYMD(new Date());
  if (!CAL_SELECTED) CAL_SELECTED = todayStr;
  const evMap = {};
  (DASH_DATA.events || []).forEach(e => {
    _eventCoveredDays(e).forEach(day => {
      if (!evMap[day.date]) evMap[day.date] = [];
      evMap[day.date].push({ ...e, _localDate: day.date, _localTime: day.time });
    });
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
      '<div style="width:100%;font-size:9px;line-height:1.15;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;background:' + (isSel ? "rgba(255,255,255,0.22)" : "var(--primary-soft)") + ';color:' + (isSel ? "#fff" : "var(--primary)") + ';border-radius:3px;padding:1px 2px;margin-top:2px;">' + escapeHtml(x.title || "") + '</div>'
    ).join("");
    return '<div onclick="selectCalDate(' + _jsArg(dStr) + ')" style="min-width:0;overflow:hidden;min-height:48px;padding:4px 2px;border-radius:8px;border:1px solid var(--border);background:' + bg + ';color:' + fg + ';cursor:pointer;text-align:center;">'
      + '<div style="font-size:12px;font-weight:' + (isToday || isSel ? "800" : "500") + ';">' + dt.getDate() + '</div>'
      + tagHtml + '</div>';
  }).join("");
  document.getElementById("calSelDateTitle").textContent = "📌 " + CAL_SELECTED + " 日程";
  const selEvs = evMap[CAL_SELECTED] || [];
  document.getElementById("calCount").textContent = selEvs.length + " 項";
  if (!selEvs.length) {
    dayList.innerHTML = '<div class="muted">當日暫無日程，可在下方新增</div>';
  } else {
    dayList.innerHTML = selEvs.map(e =>
      '<div class="list-item"><div style="flex:1;min-width:0;"><div style="font-weight:700;font-size:14px;"><span class="badge">' + escapeHtml(e._localTime || "全天") + '</span> ' + escapeHtml(e.title || "") + '</div>'
      + (e.location ? '<div class="muted" style="margin-top:2px;">📍 ' + escapeHtml(e.location) + '</div>' : '')
      + '</div><button class="icon-btn" style="padding:2px 7px;font-size:11px;" onclick="editCalEvent(' + _jsArg(e.id) + ')">編輯</button><button class="icon-btn" style="padding:2px 7px;font-size:11px;color:var(--danger);" onclick="deleteCalEvent(' + _jsArg(e.id) + ')">刪除</button></div>'
    ).join("");
  }
}
'''
