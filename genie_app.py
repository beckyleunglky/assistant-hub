# === START: genie_app.py (第 1A 段 - 藍圖設定、PIN 驗證與引入庫存模組) ===
import json
import zlib
import struct
from flask import Blueprint, request, jsonify, redirect, Response
from shared_core import genie_gas, ops_gas
from todo_module import (
    parse_todo_sheet,
    handle_todo_action,
    TODO_HTML_CARD,
    TODO_JS_LOGIC,
)
from record_module import (
    smart_parse_or_query,
    build_records_context,
    EDIT_MODAL_HTML,
    RECORD_JS_COMMON,
)
from inventory_module import (
    extract_barcode_products,
    get_latest_inventory_summary,
    build_inventory_prompt_block,
    INVENTORY_JS_HELPER,
)
from hub_common import ESCAPE_JS
from records_common import (
    GENIE_SPECS,
    backfill_record_ids,
    build_records,
    flag_crosspost_status,
    handle_record_action,
    make_system_config,
    require_pin,
    validate_parse_body,
)
from tag_module import (
    parse_tags_sheet,
    handle_tag_action,
    TAG_MODAL_HTML,
    TAG_JS_LOGIC,
)

genie_bp = Blueprint("genie", __name__)

def _make_star_png_192():
    w, h = 192, 192
    bg = (15, 23, 42, 255)
    fg = (251, 191, 36, 255)
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        dy = abs(y - 96) / 72.0
        for x in range(w):
            dx = abs(x - 96) / 72.0
            is_star = (dx ** 0.55 + dy ** 0.55) <= 1.0 if (dx <= 1.0 and dy <= 1.0) else False
            raw.extend(fg if is_star else bg)
    def chunk(tag, data):
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xffffffff)
    ihdr = struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")

# Separate PIN, GAS client and sheets from Ops; shared record logic lives
# in records_common. Cross-post target is Ops Purchasing via ops_gas.
_genie_cfg = make_system_config(
    "genie", genie_gas, GENIE_SPECS, "GENIE_PIN",
    inventory_sub_col="牌子", crosspost_gas=ops_gas)
_pin_guard = _genie_cfg["pin_guard"]


def _build_genie_records(sheets):
    return build_records(sheets, _genie_cfg)


# === END: genie_app.py (第 1A 段 - 藍圖設定、PIN 驗證與引入庫存模組) ===



# === START: genie_app.py (第 1B 段 - SW、PNG 圖示、純粹 Genie Manifest 與 /api/dash 路由) ===
@genie_bp.route("/")
def genie_root():
    return redirect("/genie/app")

@genie_bp.route("/sw.js")
def genie_sw():
    js = "self.addEventListener('install', e => self.skipWaiting()); self.addEventListener('activate', e => e.waitUntil(clients.claim())); self.addEventListener('fetch', e => {});"
    return Response(js, mimetype="application/javascript")

@genie_bp.route("/icon.png")
def genie_icon_png():
    return Response(_make_star_png_192(), mimetype="image/png")

@genie_bp.route("/manifest.json")
def genie_manifest():
    manifest = {
        "name": "Genie",
        "short_name": "Genie",
        "start_url": "/genie/app",
        "scope": "/genie/",
        "display": "standalone",
        "background_color": "#0f172a",
        "theme_color": "#0f172a",
        "icons": [
            {"src": "/genie/icon.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/genie/icon.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}
        ]
    }
    return Response(json.dumps(manifest, ensure_ascii=False), mimetype="application/manifest+json")

@genie_bp.route("/api/auth", methods=["POST"])
def genie_auth():
    err_resp = require_pin(_pin_guard)
    if err_resp:
        return err_resp
    return jsonify({"ok": True})

@genie_bp.route("/api/dash", methods=["GET"])
def genie_dash():
    err_resp = require_pin(_pin_guard)
    if err_resp:
        return err_resp
    try:
        force = request.args.get("force") == "1"
        if force:
            genie_gas.clear_cache()
        if not genie_gas.url:
            return jsonify({"ok": False, "error": "資料服務未設定"}), 500
        target_sheets = [
            "accounting", "intake", "Inventory", "medical record",
            "skincare", "to-do", "tags",
        ]
        sheets = genie_gas.read_multi_sheets(target_sheets, use_cache=not force)
        backfill_record_ids(sheets, _genie_cfg)
        records = flag_crosspost_status(_build_genie_records(sheets), _genie_cfg)
        todos, todo_lists = parse_todo_sheet(sheets.get("to-do", []), "to-do")
        return jsonify({
            "ok": True,
            "records": records,
            "inventory_summary": get_latest_inventory_summary(
                sheets.get("Inventory", []), sub_col_name="牌子"),
            "barcode_products": extract_barcode_products(
                sheets.get("Inventory", []), sub_col_name="牌子"),
            "todos": todos,
            "todo_lists": todo_lists,
            "tags": parse_tags_sheet(sheets.get("tags", [])),
        })
    except Exception:
        return jsonify({"ok": False, "error": "讀取失敗，請稍後再試"}), 500
# === END: genie_app.py (第 1B 段 - SW、PNG 圖示、純粹 Genie Manifest 與 /api/dash 路由) ===



# === START: genie_app.py (第 2A 段 - 解析查詢與紀錄增刪改，邏輯在 records_common) ===
@genie_bp.route("/api/parse", methods=["POST"])
def genie_parse():
    err_resp = require_pin(_pin_guard)
    if err_resp:
        return err_resp
    body = request.get_json(silent=True)
    err, status = validate_parse_body(body)
    if err:
        return jsonify(err), status
    text = str(body.get("text", "")).strip()
    prefer = str(body.get("engine", "gemini")).strip().lower()
    if not text and not body.get("image_b64"):
        return jsonify({"ok": False, "error": "請輸入內容、問題或上傳圖片"}), 400
    schema_hint = (
        "5 類新增紀錄格式：\n"
        "1) accounting（記帳，支援數量/單價/總金額任填兩項；輸入以 CF 開頭代表公司預付，sub_cat 必須用「CF」（唔好寫公司預付），item 唔好重複 CF）：{\"category\":\"accounting\",\"date\":\"YYYY-MM-DD\",\"sub_cat\":\"食|行|住|Kids|通訊|醫療|購物|CF\",\"item\":\"項目\",\"qty\":1,\"unit_price\":0,\"amount\":0,\"note\":\"付款方式\"}\n"
        "2) intake（飲食，無需營養值）：{\"category\":\"intake\",\"date\":\"YYYY-MM-DD\",\"item\":\"食物\",\"qty\":份量數字,\"unit\":\"單位(如g/份/碗)\"}\n"
        "3) inventory（庫存，入庫正數、消耗負數）：{\"category\":\"inventory\",\"date\":\"YYYY-MM-DD\",\"sub_cat\":\"牌子\",\"item\":\"物品\",\"qty\":數量,\"note\":\"單位\"}\n"
        "4) health（健康）：{\"category\":\"health\",\"date\":\"YYYY-MM-DD\",\"sub_cat\":\"Body Measurement\",\"item\":\"指標\",\"note\":\"數值連單位\"}\n"
        "5) skincare（護膚）：{\"category\":\"skincare\",\"date\":\"YYYY-MM-DD\",\"sub_cat\":\"早|晚\",\"item\":\"產品或儀器\",\"note\":\"皮膚狀況\"}"
    )
    try:
        sheets = genie_gas.read_multi_sheets(
            ["accounting", "intake", "Inventory", "medical record", "skincare"],
            use_cache=False)
        records = _build_genie_records(sheets)
        inv_block = build_inventory_prompt_block(sheets.get("Inventory", []), sub_col_name="牌子")
        rec_summary = build_records_context(records, query_text=text, limit=100)
        out = smart_parse_or_query(
            text, schema_hint, (inv_block + "\n\n" + rec_summary).strip(),
            prefer=prefer,
            client_date=str(body.get("client_date") or ""),
            client_time=str(body.get("client_time") or ""),
            client_tz=str(body.get("client_tz") or ""),
            image_b64=str(body.get("image_b64") or ""),
            image_mime=str(body.get("image_mime") or "image/jpeg"))
    except Exception:
        return jsonify({"ok": False, "error": "處理失敗，請稍後再試"}), 500
    if not out.get("ok"):
        return jsonify({"ok": False, "error": "處理失敗，請稍後再試"}), 500
    return jsonify(out)


@genie_bp.route("/api/record", methods=["POST"])
def genie_record():
    err_resp = require_pin(_pin_guard)
    if err_resp:
        return err_resp
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "輸入格式不正確"}), 400
    out, status = handle_record_action(_genie_cfg, body)
    return jsonify(out), status
# === END: genie_app.py (第 2A 段) ===


# === START: genie_app.py (第 2B 段 - Tags 增刪改、To-Do 共用呼叫 API) ===
@genie_bp.route("/api/tags", methods=["POST"])
def genie_tags():
    err_resp = require_pin(_pin_guard)
    if err_resp:
        return err_resp

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "輸入格式不正確"}), 400
    out = handle_tag_action(genie_gas, "tags", body)
    return jsonify(out), (200 if out.get("ok") else 400)

@genie_bp.route("/api/todo", methods=["POST"])
def genie_todo():
    err_resp = require_pin(_pin_guard)
    if err_resp:
        return err_resp

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "輸入格式不正確"}), 400
    out = handle_todo_action(genie_gas, "to-do", body)
    if not out.get("ok"):
        return jsonify(out), 400
    return jsonify(out)


# === END: genie_app.py (第 2B 段 - Tags 增刪改、To-Do 共用呼叫 API) ===




# === START: genie_app.py (第 3 段 - HTML 頭部、金色星星 Favicon 與純粹 Genie 標題) ===
GENIE_HTML_HEAD = r'''<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>Genie</title>
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,<svg xmlns='http://w3.org' viewBox='0 0 100 100'><rect width='100' height='100' rx='22' fill='%230f172a'/><path d='M50 14 C52 38 62 48 86 50 C62 52 52 62 50 86 C48 62 38 52 14 50 C38 48 48 38 50 14 Z' fill='%23fbbf24'/><circle cx='74' cy='26' r='4' fill='%23fef08a'/></svg>">
<link rel="manifest" href="/genie/manifest.json">
<style>
:root {
  --bg: #f8fafc; --card: #ffffff; --text: #0f172a; --muted: #64748b;
  --border: #e2e8f0; --primary: #2563eb; --primary-soft: #eff6ff;
  --danger: #ef4444; --success: #10b981;
}
body.dark {
  --bg: #0b1120; --card: #1e293b; --text: #f1f5f9; --muted: #94a3b8;
  --border: #334155; --primary: #3b82f6; --primary-soft: #172554;
}
* { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); padding-bottom: 76px; }
.topbar { position: sticky; top: 0; z-index: 30; background: var(--card); border-bottom: 1px solid var(--border); padding: 10px 14px; display: flex; align-items: center; justify-content: space-between; }
.brand { font-weight: 800; font-size: 17px; display: flex; align-items: center; gap: 6px; }
.top-actions { display: flex; align-items: center; gap: 8px; }
.icon-btn { background: var(--bg); border: 1px solid var(--border); color: var(--text); border-radius: 10px; padding: 6px 10px; font-size: 13px; cursor: pointer; text-decoration: none; }
.container { max-width: 680px; margin: 0 auto; padding: 12px; }
.card { background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 14px; margin-bottom: 12px; }
.card-title { font-size: 14px; font-weight: 700; margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; }
.row { display: flex; gap: 8px; margin-bottom: 8px; }
input, select, textarea { width: 100%; padding: 10px 12px; border-radius: 10px; border: 1px solid var(--border); background: var(--bg); color: var(--text); font-size: 14px; font-family: inherit; }
textarea { resize: vertical; min-height: 76px; }
.btn { border: none; border-radius: 10px; padding: 10px 14px; font-size: 14px; font-weight: 600; cursor: pointer; background: var(--primary); color: #fff; display: inline-flex; align-items: center; justify-content: center; gap: 6px; }
.btn-sub { background: var(--bg); color: var(--text); border: 1px solid var(--border); }
.btn-danger { background: var(--danger); color: #fff; }
.btn-sm { padding: 6px 10px; font-size: 12px; border-radius: 8px; }
.pill-group { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 10px; }
.pill { padding: 6px 12px; border-radius: 999px; font-size: 12px; font-weight: 600; border: 1px solid var(--border); background: var(--bg); color: var(--muted); cursor: pointer; }
.pill.active { background: var(--primary); color: #fff; border-color: var(--primary); }
.list-item { padding: 10px 0; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
.list-item:last-child { border-bottom: none; padding-bottom: 0; }
.day-bubble { background: var(--bg); border: 1px solid var(--border); border-radius: 14px; padding: 10px 12px 4px; margin-bottom: 10px; }
.day-bubble-head { display: flex; justify-content: space-between; align-items: center; font-weight: 800; font-size: 13px; padding-bottom: 6px; border-bottom: 1px solid var(--border); }
.day-bubble .list-item:last-child { border-bottom: none; }
.skin-cal { display: grid; grid-template-columns: repeat(7, minmax(0,1fr)); gap: 4px; margin-bottom: 10px; }
.skin-cal-wk { text-align: center; font-size: 11px; font-weight: 700; color: var(--muted); padding: 2px 0; }
.skin-cal-cell { min-height: 64px; border: 1px solid var(--border); border-radius: 10px; padding: 4px; background: var(--bg); cursor: pointer; overflow: hidden; }
.skin-cal-cell.today { border-color: var(--primary); box-shadow: inset 0 0 0 1px var(--primary); }
.skin-cal-cell.sel { background: var(--primary-soft); }
.skin-cal-cell.empty { opacity: .45; }
.skin-cal-day { font-size: 12px; font-weight: 800; }
.skin-cal-item { font-size: 10px; line-height: 1.35; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.badge { display: inline-block; padding: 2px 7px; border-radius: 6px; font-size: 11px; font-weight: 600; background: var(--primary-soft); color: var(--primary); }
.bottom-nav { position: fixed; bottom: 0; left: 0; right: 0; z-index: 40; background: var(--card); border-top: 1px solid var(--border); display: grid; grid-template-columns: repeat(2, 1fr); height: 62px; }
.nav-btn { border: none; background: transparent; color: var(--muted); display: flex; flex-direction: column; align-items: center; justify-content: center; font-size: 11px; font-weight: 600; gap: 3px; cursor: pointer; }
.nav-btn span.ico { font-size: 18px; }
.nav-btn.active { color: var(--primary); }
.page { display: none; }
.page.active { display: block; }
.modal-mask { position: fixed; inset: 0; background: rgba(15,23,42,0.75); z-index: 100; display: flex; align-items: center; justify-content: center; padding: 16px; }
.modal-box { background: var(--card); border: 1px solid var(--border); border-radius: 16px; padding: 20px; width: 100%; max-width: 380px; }
.muted { color: var(--muted); font-size: 12px; }
.hidden { display: none !important; }
</style>
</head>
'''
# === END: genie_app.py (第 3 段 - HTML 頭部、金色星星 Favicon 與純粹 Genie 標題) ===


# === START: genie_app.py (第 4 段 - PIN 驗證彈窗、Tag 管理彈窗與金色星星頂部導航列) ===
GENIE_HTML_TOP = TAG_MODAL_HTML + r'''<body>

<div id="pinMask" class="modal-mask">
  <div class="modal-box">
    <div style="font-size:18px;font-weight:800;margin-bottom:6px;">✨ Genie 驗證</div>
    <div class="muted" style="margin-bottom:14px;">請輸入 Genie 專用 PIN 碼解鎖系統</div>
    <input type="password" id="pinInput" inputmode="numeric" placeholder="輸入 PIN 碼" style="margin-bottom:10px;text-align:center;font-size:18px;letter-spacing:4px;" onkeydown="if(event.key==='Enter')submitPin()">
    <button class="btn" style="width:100%;" onclick="submitPin()">解鎖進入</button>
    <div id="pinErr" class="muted" style="color:var(--danger);margin-top:8px;text-align:center;"></div>
  </div>
</div>

<div class="topbar">
  <div class="brand">✨ Genie <span class="badge" id="syncBadge">就緒</span></div>
  <div class="top-actions">
    <button class="icon-btn" onclick="toggleTheme()" id="themeBtn">🌙</button>
    <button class="icon-btn" onclick="loadDash(true)">🔄</button>
  </div>
</div>
'''
# === END: genie_app.py (第 4 段 - PIN 驗證彈窗、Tag 管理彈窗與金色星星頂部導航列) ===



# === START: genie_app.py (第 5 段 - Record 介面純圖示 📷 拍照 + 🖼️ 選圖與無捲軸預覽框 HTML) ===
GENIE_HTML_RECORD = EDIT_MODAL_HTML + r'''
<div class="container">
  <div id="page-record" class="page active">
    <div class="card">
      <div id="tagBarWrap" style="margin-bottom:8px;">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px;">
          <span class="muted">🏷️ 常用字眼</span>
          <button class="btn btn-sub btn-sm" style="padding:3px 8px;font-size:11px;" onclick="toggleTagModal(true)">+ 管理 Tag</button>
        </div>
        <div class="pill-group" id="tagCatList" style="margin-bottom:6px;"></div>
        <div class="pill-group hidden" id="tagChipList" style="margin-bottom:4px;padding:8px;background:var(--bg);border-radius:10px;border:1px dashed var(--border);"></div>
      </div>
      <textarea id="smartInput" placeholder="輸入紀錄或提問過往數據..."></textarea>
      <div id="photoPreviewWrap" class="hidden" style="margin-top:8px;padding:8px;background:var(--bg);border-radius:10px;border:1px dashed var(--border);display:flex;align-items:center;justify-content:space-between;gap:8px;">
        <div style="display:flex;align-items:center;gap:8px;">
          <img id="photoThumb" src="" style="width:44px;height:44px;object-fit:cover;border-radius:6px;">
          <span class="muted" id="photoNameLabel">已選取單據圖片</span>
        </div>
        <button type="button" class="btn btn-sub btn-sm" onclick="clearSelectedPhoto()">移除圖片</button>
      </div>
      <input type="file" id="cameraFileInput" accept="image/*" capture="environment" class="hidden" onchange="handlePhotoSelected(this)">
      <input type="file" id="galleryFileInput" accept="image/*" class="hidden" onchange="handlePhotoSelected(this)">
      <div class="row" style="margin-top:8px;">
        <button type="button" class="btn btn-sub" style="width:auto;padding:10px 12px;font-size:16px;" title="即影拍照" onclick="document.getElementById('cameraFileInput').click()">📷</button>
        <button type="button" class="btn btn-sub" style="width:auto;padding:10px 12px;font-size:16px;" title="選取相片" onclick="document.getElementById('galleryFileInput').click()">🖼️</button>
        <button class="btn" style="flex:1;" onclick="aiParseInput()">解析 / 查詢</button>
        <button class="btn btn-sub" onclick="clearPreviewBox()">清除</button>
      </div>
      <div id="previewBox" class="hidden" style="margin-top:12px;padding-top:12px;border-top:1px dashed var(--border);">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
          <span style="font-size:13px;font-weight:700;" id="previewTitle">📋 解析結果</span>
          <span class="muted" id="previewHint">可直接改字</span>
        </div>
        <textarea id="previewTextArea" oninput="autoResizeBox(this)" style="min-height:90px;overflow-y:hidden;font-size:13px;line-height:1.6;"></textarea>
        <button id="confirmSaveBtn" class="btn" style="width:100%;margin-top:8px;background:var(--success);" onclick="confirmSaveRecord()">確認寫入 Google Sheet</button>
      </div>
    </div>

    <div class="card">
      <div class="card-title"><span>📋 近期紀錄</span><span class="muted" id="recCount">0 筆</span></div>
      <div class="pill-group" id="recFilterGroup">
        <button class="pill active" onclick="filterRecords('all', this)">全部</button>
        <button class="pill" onclick="filterRecords('accounting', this)">💰 記帳</button>
        <button class="pill" onclick="filterRecords('intake', this)">🍽️ 飲食</button>
        <button class="pill" onclick="filterRecords('inventory', this)">📦 庫存</button>
        <button class="pill" onclick="filterRecords('skincare', this)">✨ 護膚</button>
      </div>
      <div id="barcodeBar" class="hidden" style="margin-bottom:10px;">
        <button type="button" class="btn" style="width:100%;" onclick="openBarcodeScanner()">📷 掃 barcode 入庫／出庫</button>
      </div>
      <div id="invSummaryBox" class="hidden"></div>
      <div id="recordList"><div class="muted">載入中...</div></div>
    </div>
  </div>

  <div id="barcodeMask" class="modal-mask hidden">
    <div class="modal-box" style="max-height:92vh;overflow-y:auto;">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
        <span style="font-size:16px;font-weight:800;">📷 掃 barcode</span>
        <button type="button" class="btn btn-sub btn-sm" onclick="closeBarcodeScanner()">✕</button>
      </div>
      <video id="barcodeVideo" playsinline muted class="hidden" style="width:100%;border-radius:12px;background:#000;aspect-ratio:4/3;object-fit:cover;"></video>
      <div id="barcodeScanHint" class="muted" style="margin:8px 0;">準備鏡頭中...</div>
      <div class="row">
        <input type="text" id="barcodeManual" inputmode="numeric" placeholder="或者手動輸入 barcode 號碼">
        <button type="button" class="btn btn-sub" style="white-space:nowrap;" onclick="barcodeManualSubmit()">用呢個號碼</button>
      </div>
      <div id="barcodeForm" class="hidden" style="margin-top:10px;padding-top:10px;border-top:1px dashed var(--border);">
        <div id="barcodeKnown" class="muted" style="margin-bottom:8px;"></div>
        <div class="row">
          <input type="text" id="bcItem" placeholder="產品名稱（必填）">
          <input type="text" id="bcCategory" placeholder="分類（如紙巾）">
        </div>
        <div class="row">
          <input type="text" id="bcBrand" placeholder="牌子">
          <input type="text" id="bcUnit" placeholder="單位（如包）" value="件">
        </div>
        <div class="row">
          <button type="button" id="bcDirIn" class="btn" style="flex:1;" onclick="setBarcodeDir(1)">＋ 入庫</button>
          <button type="button" id="bcDirOut" class="btn btn-sub" style="flex:1;" onclick="setBarcodeDir(-1)">－ 出庫</button>
          <input type="number" id="bcQty" min="0" step="any" value="1" style="max-width:96px;text-align:center;">
        </div>
        <button type="button" id="bcConfirmBtn" class="btn" style="width:100%;background:var(--success);" onclick="confirmBarcodeSave()">確認寫入庫存</button>
      </div>
    </div>
  </div>
'''
# === END: genie_app.py (第 5 段 - Record 介面純圖示 📷 拍照 + 🖼️ 選圖與無捲軸預覽框 HTML) ===




# === START: genie_app.py (第 6 段 - 共用 To-Do 分頁及底部 2 分頁導航列 HTML) ===
GENIE_HTML_TABS = r'''  <div id="page-todo" class="page">
''' + TODO_HTML_CARD + r'''
  </div>

</div>

<nav class="bottom-nav">
  <button class="nav-btn active" onclick="switchTab('record', this)"><span class="ico">📝</span>Record</button>
  <button class="nav-btn" onclick="switchTab('todo', this)"><span class="ico">📌</span>To-Do</button>
</nav>
'''
# === END: genie_app.py (第 6 段 - 共用 To-Do 分頁及底部 2 分頁導航列 HTML) ===

# === START: genie_app.py (第 7 段 - 前端 JS 核心狀態、PIN 驗證、Tag 快捷與儀表板載入) ===
GENIE_JS_CORE = "<script>\n" + ESCAPE_JS + r'''
const BASE_PATH = "/genie";
// PIN lives in sessionStorage only (cleared when the tab/app closes);
// drop any copy left in localStorage by older versions.
localStorage.removeItem("genie_pin");
let APP_PIN = sessionStorage.getItem("genie_pin") || "";
let DASH_DATA = { records: [], inventory_summary: [], barcode_products: {}, todos: [], todo_lists: [], tags: [] };
let CURRENT_FILTER = "all";

function apiHeaders() {
  return { "Content-Type": "application/json", "X-App-Pin": APP_PIN };
}

function setSync(text, ok = true) {
  const el = document.getElementById("syncBadge");
  if (!el) return;
  el.textContent = text;
  el.style.color = ok ? "var(--primary)" : "var(--danger)";
}

function toggleTheme() {
  const isDark = document.body.classList.toggle("dark");
  localStorage.setItem("genie_theme", isDark ? "dark" : "light");
  document.getElementById("themeBtn").textContent = isDark ? "☀️" : "🌙";
}

function initTheme() {
  if (localStorage.getItem("genie_theme") === "dark") {
    document.body.classList.add("dark");
    document.getElementById("themeBtn").textContent = "☀️";
  }
}

function switchTab(tab, btn) {
  document.querySelectorAll(".page").forEach(p => p.classList.remove("active"));
  document.querySelectorAll(".nav-btn").forEach(b => b.classList.remove("active"));
  const target = document.getElementById("page-" + tab);
  if (target) target.classList.add("active");
  if (btn) {
    btn.classList.add("active");
  } else {
    const autoBtn = document.querySelector('.nav-btn[onclick*="\'' + tab + '\'"]');
    if (autoBtn) autoBtn.classList.add("active");
  }
  localStorage.setItem("genie_last_tab", tab);
}

''' + TAG_JS_LOGIC + r'''
async function submitPin() {
  const input = document.getElementById("pinInput").value.trim();
  const errEl = document.getElementById("pinErr");
  errEl.textContent = "";
  try {
    const res = await fetch(BASE_PATH + "/api/auth", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin: input })
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok && data.ok) {
      APP_PIN = input;
      sessionStorage.setItem("genie_pin", APP_PIN);
      document.getElementById("pinMask").classList.add("hidden");
      loadDash(false);
    } else {
      errEl.textContent = data.error || "PIN 碼錯誤";
    }
  } catch (e) {
    errEl.textContent = "連線失敗，請重試";
  }
}

async function loadDash(force = false) {
  setSync("同步中...");
  try {
    const res = await fetch(BASE_PATH + "/api/dash" + (force ? "?force=1" : ""), {
      headers: { "X-App-Pin": APP_PIN }
    });
    if (res.status === 401 || res.status === 429 || res.status === 503) {
      document.getElementById("pinMask").classList.remove("hidden");
      setSync("未解鎖", false);
      return;
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      setSync("讀取失敗", false);
      return;
    }
    DASH_DATA = {
      records: data.records || [],
      inventory_summary: data.inventory_summary || [],
      barcode_products: data.barcode_products || {},
      todos: data.todos || [],
      todo_lists: data.todo_lists || [],
      tags: data.tags || []
    };
    renderTags();
    renderRecords();
    renderTodos();
    setSync("已同步");
  } catch (e) {
    setSync("離線", false);
  }
}
'''
# === END: genie_app.py (第 7 段 - 前端 JS 核心狀態、PIN 驗證、Tag 快捷與儀表板載入) ===



# === START: genie_app.py (第 8A 段 - 前端 JS 多筆純文字預覽格式與解析 支援數量單價總金額) ===
GENIE_JS_RECORD = r'''
function _localTodayStr() { const n = new Date(); return n.getFullYear() + "-" + String(n.getMonth()+1).padStart(2,"0") + "-" + String(n.getDate()).padStart(2,"0"); }
function formatItemsToLines(items) {
  return items.map(it => {
    const c = it.category || "accounting";
    const d = it.date || _localTodayStr();
    if (c === "intake") {
      return "[intake] " + d + " | " + (it.item || "") + " | " + (it.qty ?? 1) + " | " + (it.unit || "份");
    }
    if (c === "inventory") {
      return "[inventory] " + d + " | " + (it.item || "") + " | " + (it.sub_cat || "") + " | " + (it.qty || 1) + " | " + (it.note || "件");
    }
    if (c === "health") {
      return "[health] " + d + " | " + (it.item || "") + " | " + (it.sub_cat || "Body Measurement") + " | " + (it.note || "");
    }
    if (c === "skincare") {
      return "[skincare] " + d + " | " + (it.item || "") + " | " + (it.sub_cat || "晚") + " | " + (it.note || "");
    }
    const q = Number(it.qty || 1) || 1;
    let u = Number(it.unit_price || 0) || 0;
    let a = Number(it.amount || 0) || 0;
    if (u > 0 && a <= 0) a = Number((q * u).toFixed(2));
    else if (a > 0 && u <= 0) u = Number((a / q).toFixed(2));
    return "[accounting] " + d + " | " + (it.item || "") + " | " + (it.sub_cat || "食") + " | 數量:" + q + " | 單價:" + u + " | 總金額:" + a + " | " + (it.note || "八達通");
  }).join("\n");
}

function parseLinesToItems(rawText) {
  return rawText.split("\n").map(l => l.trim()).filter(Boolean).map(line => {
    const m = line.match(/^\[([a-zA-Z]+)\]\s*([^|]+)\|(.*)$/);
    if (!m) {
      return { category: "accounting", date: _localTodayStr(), item: line, qty: 1, unit_price: 0, amount: 0 };
    }
    const cat = m[1].trim().toLowerCase();
    const date = m[2].trim();
    const p = m[3].split("|").map(x => x.trim());
    if (cat === "intake") {
      return {
        category: "intake",
        date,
        item: p[0] || "",
        qty: p[1] !== undefined && p[1] !== "" ? Number(p[1]) : 1,
        unit: p[2] || "份"
      };
    }
    if (cat === "inventory") {
      return { category: "inventory", date, item: p[0] || "", sub_cat: p[1] || "", qty: Number(p[2] || 1), note: p[3] || "件" };
    }
    if (cat === "health") {
      return { category: "health", date, item: p[0] || "", sub_cat: p[1] || "Body Measurement", note: p[2] || "" };
    }
    if (cat === "skincare") {
      return { category: "skincare", date, item: p[0] || "", sub_cat: p[1] || "晚", note: p[2] || "" };
    }
    if (p.length >= 6) {
      const q = Number((p[2] || "1").replace(/^數量:/, "")) || 1;
      const u = Number((p[3] || "0").replace(/^單價:/, "")) || 0;
      const a = Number((p[4] || "0").replace(/^總金額:/, "")) || 0;
      return { category: "accounting", date, item: p[0] || "", sub_cat: p[1] || "食", qty: q, unit_price: u, amount: a, note: p[5] || "八達通" };
    }
    return { category: "accounting", date, item: p[0] || "", sub_cat: p[1] || "食", qty: 1, unit_price: 0, amount: Number(p[2] || 0), note: p[3] || "八達通" };
  });
}
'''
# === END: genie_app.py (第 8A 段 - 前端 JS 多筆純文字預覽格式與解析 支援數量單價總金額) ===



# === START: genie_app.py (第 8B 段 - 前端 JS 呼叫共用小標題表單渲染、庫存總覽小卡與近期紀錄列表) ===
GENIE_JS_RECORD_LIST = r'''
const GENIE_EDIT_SCHEMAS = {
  accounting: [
    [["date", "日期", "date"], ["sub_cat", "消費類別", "text"]],
    [["item", "項目名稱", "text"]],
    [["qty", "數量", "number"], ["unit_price", "單價", "number"], ["amount", "總金額", "number"]],
    [["payment", "付款方式", "text"]]
  ],
  intake: [
    [["date", "日期", "date"], ["time", "時間 (HH:MM)", "text"]],
    [["item", "進食物", "text"]],
    [["qty", "份量", "text"], ["unit", "單位", "text"]]
  ],
  inventory: [
    [["date", "日期", "date"], ["brand", "牌子", "text"]],
    [["item", "項目名稱", "text"]],
    [["qty", "出入庫數量", "number"], ["unit", "單位", "text"], ["remain", "剩餘數量", "number"]]
  ],
  health: [
    [["date", "日期", "date"], ["sub_cat", "測量類別", "text"]],
    [["item", "測量項目", "text"], ["value", "數值", "text"]]
  ],
  skincare: [
    [["date", "日期", "date"], ["ampm", "早/晚", "text"]],
    [["product", "使用產品", "text"], ["mode", "儀器模式", "text"]],
    [["condition", "皮膚狀況", "text"]]
  ]
};

function filterRecords(type, btn) {
  CURRENT_FILTER = type;
  document.querySelectorAll("#recFilterGroup .pill").forEach(p => p.classList.remove("active"));
  if (btn) btn.classList.add("active");
  renderRecords();
}

function openEditModal(idx) {
  const r = (DASH_DATA.records || [])[idx];
  if (!r) return;
  const f = r.fields || {};
  const cat = r.category || "accounting";
  document.getElementById("editRowId").value = r.row_id || "";
  document.getElementById("editRecordId").value = r.record_id || "";
  document.getElementById("editCategory").value = cat;
  document.getElementById("editModalTitle").textContent = "✏️ 修改紀錄（" + (r.cat_label || cat) + "）";
  const schema = GENIE_EDIT_SCHEMAS[cat] || GENIE_EDIT_SCHEMAS.accounting;
  document.getElementById("editDynamicFields").innerHTML = renderLabeledSchema(schema, f);
  document.getElementById("editRecMask").classList.remove("hidden");
}

async function saveEditedRecord() {
  const cat = document.getElementById("editCategory").value;
  const g = id => (document.getElementById(id) ? document.getElementById(id).value.trim() : "");
  let fields = {};
  if (cat === "accounting") fields = { date: g("ef_date"), sub_cat: g("ef_sub_cat"), item: g("ef_item"), qty: Number(g("ef_qty") || 1), unit_price: Number(g("ef_unit_price") || 0), amount: Number(g("ef_amount") || 0), payment: g("ef_payment") };
  else if (cat === "intake") fields = { date: g("ef_date"), time: g("ef_time"), item: g("ef_item"), qty: g("ef_qty") || "1", unit: g("ef_unit") || "份" };
  else if (cat === "inventory") fields = { date: g("ef_date"), item: g("ef_item"), brand: g("ef_brand"), qty: Number(g("ef_qty") || 0), unit: g("ef_unit"), remain: g("ef_remain") };
  else if (cat === "health") fields = { date: g("ef_date"), sub_cat: g("ef_sub_cat"), item: g("ef_item"), value: g("ef_value") };
  else fields = { date: g("ef_date"), ampm: g("ef_ampm"), product: g("ef_product"), mode: g("ef_mode"), condition: g("ef_condition") };

  setSync("更新中...");
  try {
    const res = await fetch(BASE_PATH + "/api/record", { method: "POST", headers: apiHeaders(), body: JSON.stringify({ sub_action: "edit_record", row_id: document.getElementById("editRowId").value, record_id: document.getElementById("editRecordId").value, fields }) });
    const out = await res.json().catch(() => ({}));
    if (!res.ok || !out.ok) { alert(out.error || "更新失敗"); await loadDash(true); return; }
    if (out.crosspost && !out.crosspost.ok) alert("已儲存，但同步到 Ops Purchasing 失敗，清單會標示未同步。");
  } catch (e) { alert("連線失敗，未儲存"); return; }
  closeEditModal();
  await loadDash(true);
}

async function deleteCurrentRecord() {
  if (!confirm("確定要永久刪除這筆紀錄？")) return;
  setSync("刪除中...");
  try {
    const res = await fetch(BASE_PATH + "/api/record", { method: "POST", headers: apiHeaders(), body: JSON.stringify({ sub_action: "delete_record", row_id: document.getElementById("editRowId").value, record_id: document.getElementById("editRecordId").value }) });
    const out = await res.json().catch(() => ({}));
    if (!res.ok || !out.ok) { alert(out.error || "刪除失敗"); await loadDash(true); return; }
    if (out.crosspost && !out.crosspost.ok) alert("已刪除，但 Ops 同步刪除失敗。");
  } catch (e) { alert("連線失敗，未刪除"); return; }
  closeEditModal();
  await loadDash(true);
}

// 近期紀錄：全部/記帳/飲食同一日一個 bubble（最近 7 日）；護膚 14 日 calendar；健康唔顯示（Sheet 資料保留）
const RECENT_DAY_LIMIT = 7;
const GROUPED_CATS = ["all", "accounting", "intake"];
function _recordDayKey(r) {
  const raw = String((r && r.date) || "").trim();
  // Timezone-bearing instant: convert to Asia/Hong_Kong local date.
  if (/[T ]\d{2}:\d{2}/.test(raw) && /(Z|[+-]\d{2}:?\d{2})$/i.test(raw)) {
    const dt = new Date(raw);
    if (!isNaN(dt.getTime())) {
      const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Hong_Kong", year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(dt);
      const g = t => (parts.find(x => x.type === t) || {}).value || "";
      if (g("year")) return g("year") + "-" + g("month") + "-" + g("day");
    }
  }
  // Bare date / naive datetime: stored Y-M-D prefix is the local date.
  const m = raw.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!m) return "";
  const y = Number(m[1]), mo = Number(m[2]), d = Number(m[3]);
  const dt = new Date(y, mo - 1, d);
  if (dt.getFullYear() !== y || dt.getMonth() !== mo - 1 || dt.getDate() !== d) return "";
  return m[1] + "-" + m[2] + "-" + m[3];
}
function _recordDayLabel(key) {
  if (!key) return "未標日期";
  const p = key.split("-").map(Number);
  const dt = new Date(p[0], p[1] - 1, p[2]);
  const wk = "日一二三四五六"[dt.getDay()];
  return key + "（星期" + wk + "）";
}
function groupRecentDays(records) {
  const byDay = new Map();
  const undated = [];
  (records || []).forEach(r => {
    const k = _recordDayKey(r);
    if (!k) { undated.push(r); return; }
    if (!byDay.has(k)) byDay.set(k, []);
    byDay.get(k).push(r);
  });
  const keys = Array.from(byDay.keys()).sort().reverse();
  const days = keys.slice(0, RECENT_DAY_LIMIT).map(k => ({ key: k, items: byDay.get(k) }));
  if (undated.length) days.push({ key: "", items: undated });
  return { days, totalDays: keys.length };
}

let SKIN_CAL_SEL = "";
function _skinCalDays() {
  const now = new Date();
  const days = [];
  for (let i = 13; i >= 0; i--) {
    const dt = new Date(now.getFullYear(), now.getMonth(), now.getDate() - i);
    days.push({ key: dt.getFullYear() + "-" + String(dt.getMonth()+1).padStart(2,"0") + "-" + String(dt.getDate()).padStart(2,"0"), dt });
  }
  return days;
}
function selectSkinCalDay(key) { SKIN_CAL_SEL = key; renderRecords(); }
function _renderSkincareCalendar(filtered) {
  const byDay = new Map();
  filtered.forEach(r => { const k = _recordDayKey(r); if (!byDay.has(k)) byDay.set(k, []); byDay.get(k).push(r); });
  const days = _skinCalDays();
  const todayKey = days[days.length - 1].key;
  if (!SKIN_CAL_SEL || !days.some(d => d.key === SKIN_CAL_SEL)) SKIN_CAL_SEL = todayKey;
  const wkHead = "日一二三四五六".split("").map(w => '<div class="skin-cal-wk">' + w + '</div>').join("");
  // align first cell to its weekday column
  const lead = days[0].dt.getDay();
  const blanks = Array.from({length: lead}, () => '<div></div>').join("");
  const cells = days.map(({key, dt}) => {
    const items = byDay.get(key) || [];
    const cls = "skin-cal-cell" + (key === todayKey ? " today" : "") + (key === SKIN_CAL_SEL ? " sel" : "") + (items.length ? "" : " empty");
    const lines = items.slice(0, 4).map(r => '<div class="skin-cal-item">' + escapeHtml((r.sub_cat ? r.sub_cat + " " : "") + (r.item || "")) + '</div>').join("")
      + (items.length > 4 ? '<div class="skin-cal-item">+' + (items.length - 4) + '</div>' : "");
    return '<div class="' + cls + '" onclick="selectSkinCalDay(\'' + key + '\')"><div class="skin-cal-day">' + dt.getDate() + '</div>' + lines + '</div>';
  }).join("");
  const selItems = byDay.get(SKIN_CAL_SEL) || [];
  const detail = '<div class="day-bubble"><div class="day-bubble-head"><span>🗓️ ' + escapeHtml(_recordDayLabel(SKIN_CAL_SEL)) + '</span><span class="muted">' + selItems.length + ' 筆</span></div>'
    + (selItems.length ? selItems.map(r => _renderRecordItem(r, true)).join("") : '<div class="muted" style="padding:8px 0;">呢日冇護膚紀錄</div>')
    + '</div>';
  return '<div class="skin-cal">' + wkHead + blanks + cells + '</div>' + detail;
}

function _renderRecordItem(r, grouped) {
    const amt = Number(r.amount || 0);
    const amtText = amt ? "$" + amt.toLocaleString() : "";
    const warn = r.crosspost_ok === false
      ? '<div style="margin-top:3px;color:var(--danger);font-size:12px;">⚠️ 未同步到 Ops <button class="btn btn-sub btn-sm" data-record-id="' + escapeAttr(r.record_id || "") + '" onclick="retryCrosspost(this)">重試同步</button></div>'
      : "";
    const meta = [];
    if ((!grouped || !_recordDayKey(r)) && r.date) meta.push(r.date);
    if (r.sub_cat) meta.push(r.sub_cat);
    if (r.note) meta.push(r.note);
    return '<div class="list-item"><div style="flex:1;"><div style="font-weight:700;font-size:14px;"><span class="badge">' + escapeHtml(r.cat_label || r.category) + '</span> ' + escapeHtml(r.item || "") + '</div>'
      + (meta.length ? '<div class="muted" style="margin-top:3px;">' + escapeHtml(meta.join(" · ")) + '</div>' : "")
      + warn + '</div><div style="display:flex;align-items:center;gap:6px;"><span style="font-weight:700;font-size:14px;">' + escapeHtml(amtText) + '</span><button class="icon-btn" style="padding:3px 7px;" data-edit-idx="' + r._origIdx + '" onclick="openEditModal(Number(this.dataset.editIdx))">編輯</button></div></div>';
}

function renderRecords() {
  const bcBar = document.getElementById("barcodeBar");
  if (bcBar) bcBar.classList.toggle("hidden", CURRENT_FILTER !== "inventory");
  renderInventorySummaryCard("invSummaryBox");
  const listEl = document.getElementById("recordList");
  const all = (DASH_DATA.records || []).map((r, i) => ({ ...r, _origIdx: i }));
  const filtered = all.filter(r => r.category !== "health" && (CURRENT_FILTER === "all" || r.category === CURRENT_FILTER));
  if (!filtered.length && CURRENT_FILTER !== "skincare") {
    document.getElementById("recCount").textContent = "0 筆";
    listEl.innerHTML = '<div class="muted">暫無符合條件的紀錄</div>';
    return;
  }
  if (CURRENT_FILTER === "skincare") {
    document.getElementById("recCount").textContent = filtered.length + " 筆 · 最近14日";
    listEl.innerHTML = _renderSkincareCalendar(filtered);
    return;
  }
  if (GROUPED_CATS.includes(CURRENT_FILTER)) {
    const grouped = groupRecentDays(filtered);
    document.getElementById("recCount").textContent = filtered.length + " 筆" + (grouped.totalDays > RECENT_DAY_LIMIT ? " · 最近" + RECENT_DAY_LIMIT + "日" : "");
    listEl.innerHTML = grouped.days.map(day =>
      '<div class="day-bubble"><div class="day-bubble-head"><span>🗓️ ' + escapeHtml(_recordDayLabel(day.key)) + '</span><span class="muted">' + day.items.length + ' 筆</span></div>'
      + day.items.map(r => _renderRecordItem(r, true)).join("")
      + '</div>'
    ).join("");
    return;
  }
  document.getElementById("recCount").textContent = filtered.length + " 筆";
  listEl.innerHTML = filtered.slice(0, 45).map(r => _renderRecordItem(r, false)).join("");
}
'''
# === END: genie_app.py (第 8B 段 - 前端 JS 呼叫共用小標題表單渲染、庫存總覽小卡與近期紀錄列表) ===



# === START: genie_app.py (barcode 掃描入庫：瀏覽器內置 BarcodeDetector) ===
GENIE_JS_BARCODE = r'''
// Barcode inventory (Genie only). Native BarcodeDetector (Chrome on
// Android); manual number input is the fallback everywhere else.
// First scan of a code: user fills name/category/brand/unit once and
// the row's tail token remembers it (server side). Known code: product
// is prefilled, user picks in/out + qty, confirm before any write.
let BC_STATE = { code: "", dir: 1, stream: null, timer: null, saving: false, reqId: "", reqRaw: "" };

function _bcCleanCode(v) {
  const s = String(v || "").trim().replace(/\s+/g, "");
  return (/^[A-Za-z0-9._-]{4,32}$/.test(s)) ? s : "";
}
function _bcStopCamera() {
  if (BC_STATE.timer) { clearInterval(BC_STATE.timer); BC_STATE.timer = null; }
  if (BC_STATE.stream) {
    BC_STATE.stream.getTracks().forEach(t => { try { t.stop(); } catch (e) {} });
    BC_STATE.stream = null;
  }
  const v = document.getElementById("barcodeVideo");
  if (v) { v.srcObject = null; v.classList.add("hidden"); }
}
function closeBarcodeScanner() {
  _bcStopCamera();
  document.getElementById("barcodeMask").classList.add("hidden");
}
function setBarcodeDir(dir) {
  BC_STATE.dir = dir < 0 ? -1 : 1;
  document.getElementById("bcDirIn").className = "btn" + (BC_STATE.dir > 0 ? "" : " btn-sub");
  document.getElementById("bcDirOut").className = "btn" + (BC_STATE.dir < 0 ? "" : " btn-sub");
}
function _bcShowProduct(code) {
  BC_STATE.code = code;
  BC_STATE.reqId = ""; BC_STATE.reqRaw = "";
  _bcStopCamera();
  const known = (DASH_DATA.barcode_products || {})[code];
  document.getElementById("barcodeScanHint").textContent = "Barcode：" + code;
  document.getElementById("bcItem").value = known ? (known.item || "") : "";
  document.getElementById("bcCategory").value = known ? (known.category || "") : "";
  document.getElementById("bcBrand").value = known ? (known.brand || "") : "";
  document.getElementById("bcUnit").value = known ? (known.unit || "件") : "件";
  document.getElementById("bcQty").value = "1";
  setBarcodeDir(1);
  document.getElementById("barcodeKnown").textContent = known
    ? ("認得呢件產品，現有庫存 " + known.remain + (known.unit || "") + "。揀入庫／出庫同數量，確認先寫入。")
    : "第一次掃呢個 barcode，入一次產品資料，之後系統會記住。";
  document.getElementById("barcodeForm").classList.remove("hidden");
}
function barcodeManualSubmit() {
  const code = _bcCleanCode(document.getElementById("barcodeManual").value);
  if (!code) return alert("barcode 號碼格式唔啱，請再檢查");
  _bcShowProduct(code);
}
async function openBarcodeScanner() {
  document.getElementById("barcodeMask").classList.remove("hidden");
  document.getElementById("barcodeForm").classList.add("hidden");
  document.getElementById("barcodeManual").value = "";
  BC_STATE.code = "";
  const hint = document.getElementById("barcodeScanHint");
  if (!("BarcodeDetector" in window) || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    hint.textContent = "呢個瀏覽器唔支援自動掃描，請手動輸入 barcode 號碼。";
    return;
  }
  hint.textContent = "準備鏡頭中...（第一次要俾鏡頭權限）";
  try {
    const wanted = ["ean_13", "ean_8", "upc_a", "upc_e", "code_128", "code_39", "itf", "codabar"];
    let formats = wanted;
    try {
      const supported = await BarcodeDetector.getSupportedFormats();
      const hit = wanted.filter(f => supported.includes(f));
      if (hit.length) formats = hit;
    } catch (e) {}
    const detector = new BarcodeDetector({ formats: formats });
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: "environment" } }, audio: false
    });
    BC_STATE.stream = stream;
    const video = document.getElementById("barcodeVideo");
    video.srcObject = stream;
    video.classList.remove("hidden");
    await video.play();
    hint.textContent = "將 barcode 對準鏡頭...";
    BC_STATE.timer = setInterval(async () => {
      if (!BC_STATE.stream) return;
      try {
        const found = await detector.detect(video);
        if (found && found.length) {
          const code = _bcCleanCode(found[0].rawValue);
          if (code) _bcShowProduct(code);
        }
      } catch (e) { /* transient frame errors: keep scanning */ }
    }, 300);
  } catch (e) {
    _bcStopCamera();
    hint.textContent = "開唔到鏡頭（可能未俾權限），請手動輸入 barcode 號碼。";
  }
}
function _bcRequestId(raw) {
  // Stable per identical payload: retry after a slow save is recognised
  // server-side as the same submission; editing the form mints a new ID.
  if (BC_STATE.reqId && BC_STATE.reqRaw === raw) return BC_STATE.reqId;
  BC_STATE.reqRaw = raw;
  BC_STATE.reqId = (window.crypto && crypto.randomUUID)
    ? crypto.randomUUID()
    : "bc-" + Date.now() + "-" + Math.random().toString(36).slice(2, 10);
  return BC_STATE.reqId;
}
async function confirmBarcodeSave() {
  if (BC_STATE.saving) return;
  const item = document.getElementById("bcItem").value.trim();
  const qtyAbs = Number(document.getElementById("bcQty").value);
  if (!BC_STATE.code) return alert("未有 barcode 號碼");
  if (!item) return alert("請入產品名稱");
  if (!isFinite(qtyAbs) || qtyAbs <= 0) return alert("數量要大過 0");
  const payloadItem = {
    category: "inventory",
    date: (typeof _localTodayStr === "function") ? _localTodayStr() : "",
    item: item,
    sub_cat: document.getElementById("bcBrand").value.trim(),
    qty: BC_STATE.dir * qtyAbs,
    note: document.getElementById("bcUnit").value.trim() || "件",
    barcode: BC_STATE.code,
    barcode_category: document.getElementById("bcCategory").value.trim()
  };
  const raw = JSON.stringify(payloadItem);
  BC_STATE.saving = true;
  const btn = document.getElementById("bcConfirmBtn");
  if (btn) { btn.disabled = true; btn.textContent = "寫入中..."; }
  setSync("寫入中...");
  try {
    const res = await fetch(BASE_PATH + "/api/record", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ items: [payloadItem], client_request_id: _bcRequestId(raw), client_date: payloadItem.date })
    });
    const out = await res.json().catch(() => ({}));
    if (!res.ok || !out.ok) {
      setSync("寫入失敗", false);
      alert(out.error || "寫入失敗，未入庫，請重試");
      await loadDash(true);
      return;
    }
    BC_STATE.reqId = ""; BC_STATE.reqRaw = "";
    closeBarcodeScanner();
    await loadDash(true);
  } catch (e) {
    setSync("連線失敗", false);
    alert("連線失敗，未入庫，請重試");
  } finally {
    BC_STATE.saving = false;
    if (btn) { btn.disabled = false; btn.textContent = "確認寫入庫存"; }
  }
}
'''
# === END: genie_app.py (barcode 掃描入庫) ===


# === START: genie_app.py (第 9 段 - 前端初始化、SW 註冊與 /app 頁面組裝路由) ===
GENIE_JS_INIT = r'''
document.addEventListener("DOMContentLoaded", () => {
initTheme();
const savedGenieTab = localStorage.getItem("genie_last_tab");
if (savedGenieTab && document.getElementById("page-" + savedGenieTab)) {
  switchTab(savedGenieTab);
}

  const todayInput = document.getElementById("recDate");
  if (todayInput) todayInput.value = (typeof _localTodayStr === "function") ? _localTodayStr() : "";
  if (APP_PIN) {
    document.getElementById("pinMask").classList.add("hidden");
    loadDash(false);
  }
});
</script>
</body>
</html>
'''

@genie_bp.route("/app")
def genie_app_page():
    full_html = (
        GENIE_HTML_HEAD
        + GENIE_HTML_TOP
        + GENIE_HTML_RECORD
        + GENIE_HTML_TABS
        + GENIE_JS_CORE
        + RECORD_JS_COMMON
        + INVENTORY_JS_HELPER
        + GENIE_JS_RECORD
        + GENIE_JS_RECORD_LIST
        + GENIE_JS_BARCODE
        + TODO_JS_LOGIC
        + GENIE_JS_INIT
    )
    return Response(full_html, mimetype="text/html")
# === END: genie_app.py (第 9 段 - 前端初始化、SW 註冊與 /app 頁面組裝路由) ===


