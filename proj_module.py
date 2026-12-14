# === [PROJ_MODULE 1/5] START ===
# 【功能備註】Genie 獨立專案與雙層記憶模組（第1段：chat_logs讀寫、Core、Gemini專屬網址與黃色星標持久化）
import re
from datetime import datetime
import pytz
from flask import Blueprint, request, jsonify

proj_bp = Blueprint("proj_bp", __name__)

def _unpack_core_and_url(raw_col):
    s = str(raw_col or "")
    if "||URL||" in s:
        c, u = s.split("||URL||", 1)
        return c.strip(), u.strip()
    return s.strip(), ""

def _pack_core_and_url(core_txt, url_txt):
    c = str(core_txt or "").strip()
    u = str(url_txt or "").strip()
    return f"{c}||URL||{u}" if u else c

def load_cloud_projects(sh=None):
    from main import get_sheet, get_chat_ws, col_val
    projs = {
        "record": {"id": "record", "name": "📝 Record", "mode": "record", "core": "", "url": "", "msgs": []},
        "advisor": {"id": "advisor", "name": "💬 Consultant", "mode": "consultant", "core": "", "url": "", "msgs": []},
        "ocr": {"id": "ocr", "name": "🖼️ Image to Txt", "mode": "ocr", "core": "", "url": "", "msgs": []}
    }
    sh = sh or get_sheet()
    ws = get_chat_ws(sh)
    rows = ws.get_all_values()
    starred_set = set()
    cleared_idx = {}

    for idx, r in enumerate(rows[1:], start=2):
        pid = col_val(r, 0)
        role = col_val(r, 3)
        txt = col_val(r, 4)
        if not pid or pid in ("record", "ocr"):
            continue
        if role == "sys" and txt == "cleared":
            cleared_idx[pid] = idx
        elif role == "sys" and txt.startswith("star:"):
            parts = txt.split(":", 2)
            if len(parts) == 3:
                key = (pid, parts[2])
                if parts[1] == "1":
                    starred_set.add(key)
                else:
                    starred_set.discard(key)

    for idx, r in enumerate(rows[1:], start=2):
        pid = col_val(r, 0)
        pname = col_val(r, 1) or pid
        c_txt, u_txt = _unpack_core_and_url(col_val(r, 2))
        role = col_val(r, 3)
        msg_txt = col_val(r, 4)
        if not pid or pid in ("record", "ocr") or pname == "Image to Txt":
            continue
        if pid not in projs:
            projs[pid] = {"id": pid, "name": pname, "mode": "custom", "core": c_txt, "url": u_txt, "msgs": []}
        else:
            if pname and pid != "advisor":
                projs[pid]["name"] = pname
            if c_txt or u_txt or (role == "sys" and msg_txt == "core_updated"):
                projs[pid]["core"] = c_txt
                projs[pid]["url"] = u_txt
        if role in ("u", "b") and msg_txt and msg_txt not in ("created", "已建立專案"):
            is_star = (pid, msg_txt) in starred_set
            if idx <= cleared_idx.get(pid, 0) and not is_star:
                continue
            projs[pid]["msgs"].append({"role": role, "text": msg_txt, "star": is_star})

    for pid in projs:
        normals = [m for m in projs[pid]["msgs"] if not m.get("star")][-24:]
        merged = [m for m in projs[pid]["msgs"] if m.get("star") or m in normals]
        projs[pid]["msgs"] = merged[-35:]
    return projs
# === [PROJ_MODULE 1/5] END ===



# === [PROJ_MODULE 2/5] START ===
# 【功能備註】Genie 獨立專案與雙層記憶模組（第2段：Core與Gemini專屬網址更新、星標切換與Clear）
def _hk_ts():
    return datetime.now(pytz.timezone("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M")

def update_project_core(pid, pname, core_txt, url_txt=""):
    from main import save_chat_turn
    if not pid or pid in ("record", "advisor", "ocr"):
        return
    packed = _pack_core_and_url(core_txt, url_txt)
    save_chat_turn(pid, pname, packed, "sys", "core_updated", _hk_ts())

def toggle_msg_star(pid, pname, core_txt, msg_txt, is_star, url_txt=""):
    from main import save_chat_turn
    if not pid or not msg_txt or pid in ("record", "ocr"):
        return
    flag = "1" if is_star else "0"
    packed = _pack_core_and_url(core_txt, url_txt)
    save_chat_turn(pid, pname, packed, "sys", f"star:{flag}:{msg_txt}", _hk_ts())

def clear_unstarred_project(pid, pname, core_txt, url_txt=""):
    from main import save_chat_turn
    if not pid or pid in ("record", "ocr"):
        return
    packed = _pack_core_and_url(core_txt, url_txt)
    save_chat_turn(pid, pname, packed, "sys", "cleared", _hk_ts())

def rename_cloud_project(pid, new_name):
    from main import get_sheet, get_chat_ws, col_val
    if not pid or not new_name or pid in ("record", "advisor", "ocr"):
        return
    sh = get_sheet()
    ws = get_chat_ws(sh)
    rows = ws.get_all_values()
    for idx, r in enumerate(rows[1:], start=2):
        if col_val(r, 0) == pid:
            ws.update_cell(idx, 2, new_name)

def delete_cloud_project(pid):
    from main import get_sheet, get_chat_ws, col_val
    if not pid or pid in ("record", "advisor", "ocr"):
        return
    sh = get_sheet()
    ws = get_chat_ws(sh)
    rows = ws.get_all_values()
    to_del = [idx for idx, r in enumerate(rows[1:], start=2) if col_val(r, 0) == pid]
    for idx in reversed(to_del):
        ws.delete_rows(idx)
# === [PROJ_MODULE 2/5] END ===




# === [PROJ_MODULE 3/5] START ===
# 【功能備註】Genie 獨立專案與雙層記憶模組（第3段：三層精簡記憶Prompt組合與聯網思考引擎）
def handle_project_chat(sh, text, imgs, proj, ts_str):
    from main import save_chat_turn, build_sheets_context, _b64_to_part, call_gemini_smart
    pid = proj.get("id", "advisor")
    pname = proj.get("name", "💬 Chat")
    sh.preload(["chat_logs", "intake", "accounting"] if pid == "advisor" else ["chat_logs"])
    all_projs = load_cloud_projects(sh)
    p_cloud = all_projs.get(pid, {})
    core_txt = (proj.get("core") or p_cloud.get("core") or "").strip()
    all_msgs = p_cloud.get("msgs", [])

    star_msgs = [m["text"] for m in all_msgs if m.get("star")]
    recent_msgs = all_msgs[-8:]
    recent_set = {m["text"] for m in recent_msgs}
    extra_stars = [s for s in star_msgs if s not in recent_set][-10:]

    save_chat_turn(pid, pname, core_txt, "u", text or "📷 [圖片]", ts_str)
    ctx = build_sheets_context(sh) if pid == "advisor" else ""

    sys_msg = (
        f"專案名稱：{pname}。\n"
        "請用自然、精準、簡潔的繁體中文直接回答問題。\n"
        "【排版與語氣嚴格要求】：\n"
        "1. 嚴禁使用「作為你的專屬 AI 顧問」、「你好！很高興為你解答」等客套開場白，開門見山直接答重點。\n"
        "2. 嚴禁使用 ### 標題符號或大量 *** 星號框線，版面保持乾淨清爽（可用簡潔數字編號或 • 分點）。\n"
        "3. 遇到產品型號、規格、最新資訊或專業知識時，善用 Google 搜尋核實真確資料。"
    )
    if core_txt:
        sys_msg += f"\n\n【第一層：專案 CORE 核心設定與背景（最高優先級，必須嚴格遵守）】\n{core_txt}"
    if extra_stars:
        sys_msg += "\n\n【第二層：已加星標重點筆記】\n" + "\n".join(f"⭐ {s}" for s in extra_stars)
    if ctx:
        sys_msg += f"\n\n【用戶最新 Google Sheets 數據（僅供唯讀參考）】\n{ctx}"
    if recent_msgs:
        hist_txt = "\n".join([f"{'User' if m['role']=='u' else 'Assistant'}: {m['text']}" for m in recent_msgs])
        sys_msg += f"\n\n【第三層：近期對話上下文】\n{hist_txt}"

    parts = [f"{sys_msg}\n\n用戶最新訊息：{text}"] + [_b64_to_part(img_b64) for img_b64 in imgs]
    rep = call_gemini_smart(parts, use_search=True, json_mode=False).strip()
    rep = re.sub(r"^#{1,6}\s*", "", rep, flags=re.M).replace("***", "")
    save_chat_turn(pid, pname, core_txt, "b", rep, ts_str)
    return rep
# === [PROJ_MODULE 3/5] END ===



# === [PROJ_MODULE 4/5] START ===
# 【功能備註】Genie 獨立專案與雙層記憶模組（第4段：/api/*_proj 專案管理、Gemini連結與星標API路由）
@proj_bp.route("/api/new_proj", methods=["POST"])
def api_new_proj():
    from main import check_pin, save_chat_turn
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    proj = data.get("proj") or {}
    try:
        packed = _pack_core_and_url(proj.get("core", ""), proj.get("url", ""))
        save_chat_turn(proj.get("id", ""), proj.get("name", ""), packed, "sys", "created", _hk_ts())
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@proj_bp.route("/api/proj_core", methods=["POST"])
def api_proj_core():
    from main import check_pin
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        update_project_core(data.get("id", ""), data.get("name", ""), data.get("core", ""), data.get("url", ""))
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@proj_bp.route("/api/proj_star", methods=["POST"])
def api_proj_star():
    from main import check_pin
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        toggle_msg_star(data.get("id", ""), data.get("name", ""), data.get("core", ""), data.get("text", ""), bool(data.get("star")), data.get("url", ""))
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@proj_bp.route("/api/proj_clear", methods=["POST"])
def api_proj_clear():
    from main import check_pin
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        clear_unstarred_project(data.get("id", ""), data.get("name", ""), data.get("core", ""), data.get("url", ""))
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@proj_bp.route("/api/rename_proj", methods=["POST"])
def api_rename_proj():
    from main import check_pin
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        rename_cloud_project(data.get("id", ""), data.get("name", ""))
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@proj_bp.route("/api/delete_proj", methods=["POST"])
def api_delete_proj():
    from main import check_pin
    data = request.get_json(silent=True) or {}
    if not check_pin(data.get("pin")):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        delete_cloud_project(data.get("id", ""))
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
# === [PROJ_MODULE 4/5] END ===



# === [PROJ_MODULE 5/5] START ===
# 【功能備註】Genie 獨立專案與雙層記憶模組（第5段：前端 PROJ_JS 專屬Gemini直連、Core網址綁定與星標）
PROJ_JS = r"""
function closeCoreModal(){
  let m = document.getElementById("coreModal");
  if(m) m.style.display = "none";
}

function openCoreModal(){
  let p = getProj(curId);
  if(!p || ["record", "advisor", "ocr", "todo"].includes(p.id)) return;
  let m = document.getElementById("coreModal");
  let ta = document.getElementById("coreTextarea");
  let uInp = document.getElementById("coreUrlInput");
  let hd = document.getElementById("coreModalTitle");
  if(!m || !ta) return;
  if(hd) hd.innerText = "🧠 " + p.name + " — Core 與 Gemini 連結";
  ta.value = p.core || "";
  if(uInp) uInp.value = p.url || "";
  m.style.display = "flex";
}

async function saveCoreModal(){
  let p = getProj(curId);
  let ta = document.getElementById("coreTextarea");
  let uInp = document.getElementById("coreUrlInput");
  if(!p || !ta) return;
  let newCore = ta.value.trim();
  let newUrl = uInp ? uInp.value.trim() : (p.url || "");
  p.core = newCore;
  p.url = newUrl;
  closeCoreModal();
  renderChat();
  try {
    await fetch("/api/proj_core", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: pin, id: p.id, name: p.name, core: newCore, url: newUrl})
    });
  } catch(e) {}
}

async function openBoundGemini(){
  let p = getProj(curId);
  if(!p || ["record", "advisor", "ocr", "todo"].includes(p.id)) return;
  let targetUrl = (p.url || "").trim();
  if(!targetUrl){
    let inp = prompt("請貼入此專案專屬的官方 Gemini 網址（例如 https://google.com... 或 /app/...，留空則開首頁）：", "");
    if(inp === null) return;
    targetUrl = inp.trim() || ("https://" + "https://google.com");
    p.url = targetUrl;
    try {
      await fetch("/api/proj_core", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({pin: pin, id: p.id, name: p.name, core: p.core || "", url: targetUrl})
      });
    } catch(e) {}
  }
  let stars = (p.msgs || []).filter(m => m.star).map(m => "⭐ " + m.text);
  let clipParts = [];
  if(p.core) clipParts.push("【Core 背景】\n" + p.core);
  if(stars.length) clipParts.push("【重點筆記】\n" + stars.join("\n"));
  if(clipParts.length) copyTextSilent(clipParts.join("\n\n"));
  window.open(targetUrl, "_blank");
}

async function toggleBubbleStar(msgObj, starBtn, bubbleEl){
  let p = getProj(curId);
  if(!p || ["record", "ocr", "todo"].includes(p.id)) return;
  let nextStar = !msgObj.star;
  msgObj.star = nextStar;
  starBtn.innerText = nextStar ? "⭐" : "☆";
  starBtn.style.opacity = nextStar ? "1" : "0.55";
  bubbleEl.style.borderColor = nextStar ? "#eab308" : "";
  try {
    await fetch("/api/proj_star", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: pin, id: p.id, name: p.name, core: p.core || "", url: p.url || "", text: msgObj.text, star: nextStar})
    });
  } catch(e) {}
}

async function clearProjectUnstarred(){
  let p = getProj(curId);
  if(!p || ["record", "advisor", "ocr", "todo"].includes(p.id)) return;
  let ok = true;
  try { ok = confirm("🧹 確定清空未加星的對話紀錄嗎？（⭐ 黃色星標重點與 🧠 Core 會完整保留）"); } catch(e) { ok = true; }
  if(!ok) return;
  p.msgs = (p.msgs || []).filter(m => m.star);
  renderChat();
  try {
    await fetch("/api/proj_clear", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pin: pin, id: p.id, name: p.name, core: p.core || "", url: p.url || ""})
    });
  } catch(e) {}
}
"""
# === [PROJ_MODULE 5/5] END ===
