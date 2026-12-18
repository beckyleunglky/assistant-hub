# === [PROJ_MODULE 1/5] START ===
# 功能：Project 專案看板模組 - 系統依賴、背景自動建表與列表查詢 API
import os
import threading
from flask import request, jsonify

def init_proj_module(app, check_pin_func, call_gas_func):
    GAS_WEBAPP_URL = os.environ.get("GENIE_GAS_URL", "").strip()

    def ensure_proj_sheet():
        try:
            call_gas_func({"action": "init_proj_sheet"}, method="POST")
        except Exception as e:
            print("Proj sheet init error:", e)

    threading.Thread(target=ensure_proj_sheet, daemon=True).start()

    @app.route("/api/proj/list", methods=["POST"])
    def proj_list():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        sheet_name = data.get("sheet_name", "Projects")
        res = call_gas_func({"action": "get_proj_list", "sheet_name": sheet_name}, method="GET")
        return jsonify(res)

    @app.route("/api/proj/add", methods=["POST"])
    def proj_add():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        res = call_gas_func({
            "action": "add_proj",
            "sheet_name": data.get("sheet_name", "Projects"),
            "name": data.get("name", ""),
            "target": data.get("target", ""),
            "progress": data.get("progress", ""),
            "remark": data.get("remark", ""),
            "status": data.get("status", "進行中")
        }, method="POST")
        return jsonify(res)
# === [PROJ_MODULE 1/5] END ===

# === [PROJ_MODULE 2/5] START ===
# 功能：Project 專案看板模組 - 項目更新、刪除與多專案分頁管理 API
    @app.route("/api/proj/update", methods=["POST"])
    def proj_update():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        res = call_gas_func({
            "action": "update_proj",
            "sheet_name": data.get("sheet_name", "Projects"),
            "row": data.get("row"),
            "name": data.get("name", ""),
            "target": data.get("target", ""),
            "progress": data.get("progress", ""),
            "remark": data.get("remark", ""),
            "status": data.get("status", "進行中")
        }, method="POST")
        return jsonify(res)

    @app.route("/api/proj/delete", methods=["POST"])
    def proj_delete():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        res = call_gas_func({
            "action": "delete_proj",
            "sheet_name": data.get("sheet_name", "Projects"),
            "row": data.get("row")
        }, method="POST")
        return jsonify(res)

    @app.route("/api/proj/sheets", methods=["POST"])
    def proj_sheets():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        return jsonify(call_gas_func({"action": "get_proj_sheets"}, method="GET"))

    @app.route("/api/proj/create_sheet", methods=["POST"])
    def proj_create_sheet():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        return jsonify(call_gas_func({"action": "create_proj_sheet", "title": data.get("title", "")}, method="POST"))

    @app.route("/api/proj/rename_sheet", methods=["POST"])
    def proj_rename_sheet():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        return jsonify(call_gas_func({"action": "rename_proj_sheet", "old_title": data.get("old_title", ""), "new_title": data.get("new_title", "")}, method="POST"))

    @app.route("/api/proj/delete_sheet", methods=["POST"])
    def proj_delete_sheet():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        return jsonify(call_gas_func({"action": "delete_proj_sheet", "title": data.get("title", "")}, method="POST"))
# === [PROJ_MODULE 2/5] END ===



# === [PROJ_MODULE 3/5] START ===
PROJ_CSS = """
.proj-modal-card { width: 95%; max-width: 720px; height: 86vh; max-height: 820px; display: flex; flex-direction: column; overflow: hidden; padding: 0 !important; background: #FFFBF0; border: 1px solid #FDE68A; }
.proj-header { padding: 14px 18px 10px 18px; background: #FFF8E7; border-bottom: 1px solid #FDE68A; display: flex; justify-content: space-between; align-items: center; }
.proj-title { font-size: 16px; font-weight: 800; color: #78350F; display: flex; align-items: center; gap: 6px; }
.proj-tabs-bar { display: flex; align-items: center; gap: 6px; padding: 8px 16px; background: #FEF3C7; border-bottom: 1px solid #FDE68A; overflow-x: auto; white-space: nowrap; }
.proj-tabs-bar::-webkit-scrollbar { height: 3px; }
.proj-tab-btn { padding: 5px 12px; border-radius: 16px; border: 1px solid #FCD34D; background: #FFFFFF; color: #92400E; font-size: 12px; font-weight: 700; cursor: pointer; display: inline-flex; align-items: center; gap: 5px; transition: all 0.15s; }
.proj-tab-btn.active { background: #F59E0B; color: #FFFFFF; border-color: #D97706; box-shadow: 0 2px 6px rgba(245, 158, 11, 0.25); }
.proj-tab-add { padding: 5px 10px; border-radius: 16px; border: 1px dashed #D97706; background: rgba(255,255,255,0.6); color: #B45309; font-size: 12px; font-weight: 700; cursor: pointer; }
.proj-tab-add:hover { background: #FFFFFF; }
.proj-toolbar { padding: 10px 16px; background: #FFFFFF; border-bottom: 1px solid #F3F4F6; display: flex; gap: 8px; flex-wrap: wrap; align-items: center; justify-content: space-between; }
.proj-body { flex: 1; overflow-y: auto; padding: 14px 16px; display: flex; flex-direction: column; gap: 10px; }
.proj-card { background: #FFFFFF; border: 1px solid #FDE68A; border-left: 4px solid #F59E0B; border-radius: 12px; padding: 12px 14px; box-shadow: 0 2px 6px rgba(120, 53, 15, 0.04); transition: transform 0.1s; }
.proj-card.done { border-left-color: #10B981; opacity: 0.78; background: #F9FAFB; }
.proj-card-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; margin-bottom: 6px; }
.proj-name { font-size: 15px; font-weight: 800; color: #1F2937; word-break: break-word; }
.proj-badge { font-size: 11px; font-weight: 700; padding: 3px 8px; border-radius: 10px; white-space: nowrap; }
.proj-badge.doing { background: #FEF3C7; color: #B45309; }
.proj-badge.done { background: #D1FAE5; color: #065F46; }
.proj-grid { display: grid; grid-template-columns: 1fr; gap: 5px; font-size: 13px; color: #4B5563; background: #FFFDF7; padding: 8px 10px; border-radius: 8px; border: 1px solid #FEF3C7; }
.proj-field-label { font-weight: 700; color: #92400E; font-size: 11.5px; margin-right: 4px; }
.proj-actions { display: flex; justify-content: flex-end; gap: 6px; margin-top: 8px; }
.proj-mini-btn { padding: 4px 10px; border-radius: 8px; border: 1px solid #E5E7EB; background: #F9FAFB; font-size: 12px; font-weight: 600; color: #374151; cursor: pointer; }
.proj-mini-btn:hover { background: #F3F4F6; }
.proj-form-box { background: #FFF8E7; border-bottom: 1px solid #FDE68A; padding: 12px 16px; display: none; flex-direction: column; gap: 8px; }
.proj-form-row { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
@media (max-width: 540px) { .proj-form-row { grid-template-columns: 1fr; } }
.proj-input { width: 100%; padding: 8px 10px; border-radius: 8px; border: 1px solid #FCD34D; font-size: 13px; background: #FFFFFF; box-sizing: border-box; font-family: inherit; }
"""

PROJ_HTML = """
<div id="projModal" class="modal-overlay" onclick="if(event.target===this) closeModal('projModal')">
    <div class="modal-card proj-modal-card">
        <div class="proj-header">
            <div class="proj-title">📊 Project 專案進度看板</div>
            <div style="display:flex; gap:6px; align-items:center;">
                <button class="proj-mini-btn" onclick="openProjForm()" style="background:#F59E0B; color:white; border:none;">+ 新增項目</button>
                <button class="proj-mini-btn" onclick="exportProjReport()" title="匯出文字進度報告">📤 匯出</button>
                <button class="proj-mini-btn" onclick="loadProjList(true)" title="重新整理">🔄</button>
                <button class="proj-mini-btn" onclick="closeModal('projModal')" style="background:#FEE2E2; color:#991B1B; border:none;">✕</button>
            </div>
        </div>
        <div class="proj-tabs-bar" id="projTabsBar">
            <button class="proj-tab-btn active" onclick="switchProjSheet('Projects')">📁 Projects</button>
            <button class="proj-tab-add" onclick="createNewProjSheet()">+ 新建專案表</button>
        </div>
        <div id="projFormBox" class="proj-form-box">
            <div style="font-size:13px; font-weight:800; color:#78350F; display:flex; justify-content:space-between;">
                <span id="projFormTitle">➕ 新增專案進度項目</span>
                <span style="font-size:11px; color:#B45309;" id="projFormSheetHint">工作表: Projects</span>
            </div>
            <input type="hidden" id="projEditRow" value="">
            <div class="proj-form-row">
                <input type="text" id="projNameInput" class="proj-input" placeholder="項目名稱 / 階段 (例: 網站前端改版)">
                <select id="projStatusInput" class="proj-input">
                    <option value="進行中">🟡 進行中</option>
                    <option value="待開始">⚪ 待開始</option>
                    <option value="已完成">🟢 已完成</option>
                </select>
            </div>
            <input type="text" id="projTargetInput" class="proj-input" placeholder="🎯 Target 目標 (例: 5月底前完成上線)">
            <input type="text" id="projProgressInput" class="proj-input" placeholder="📈 Progress 目前進度 (例: 已完成首頁設計 60%)">
            <input type="text" id="projRemarkInput" class="proj-input" placeholder="📝 Remark 備註 / 卡點">
            <div style="display:flex; justify-content:flex-end; gap:8px;">
                <button class="proj-mini-btn" onclick="closeProjForm()">取消</button>
                <button id="projSaveBtn" class="proj-mini-btn" onclick="saveProjItem()" style="background:#F59E0B; color:white; border:none;">💾 儲存項目</button>
            </div>
        </div>
        <div class="proj-toolbar">
            <div style="display:flex; align-items:center; gap:6px;">
                <span id="projCurrentSheetTitle" style="font-size:13px; font-weight:800; color:#78350F;">當前專案：Projects</span>
                <button id="projRenameSheetBtn" class="proj-mini-btn" onclick="renameCurrentProjSheet()" style="display:none; padding:2px 7px; font-size:11px;">✏️ 改名</button>
                <button id="projDelSheetBtn" class="proj-mini-btn" onclick="deleteCurrentProjSheet()" style="display:none; padding:2px 7px; font-size:11px; color:#DC2626;">🗑️ 刪表</button>
            </div>
            <select id="projFilterStatus" class="proj-mini-btn" onchange="renderProjItems()">
                <option value="ALL">全部狀態</option>
                <option value="ACTIVE">未完成 (進行中/待開始)</option>
                <option value="已完成">已完成</option>
            </select>
        </div>
        <div id="projBody" class="proj-body">
            <div style="text-align:center; color:#9CA3AF; padding:30px;">載入專案資料中...</div>
        </div>
    </div>
</div>
"""
# === [PROJ_MODULE 3/5] END ===



# === [PROJ_MODULE 4/5] START ===
PROJ_JS = """
let currentProjSheet = 'Projects';
let projSheetsList = ['Projects'];
let projItemsCache = [];

function openProjModal() {
    document.getElementById('projModal').style.display = 'flex';
    closeProjForm();
    loadProjSheets().then(() => loadProjList(false));
}

async function loadProjSheets() {
    try {
        const res = await fetch('/genie/api/proj/sheets', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin })
        });
        const data = await res.json();
        if (data.status === 'success' && Array.isArray(data.sheets) && data.sheets.length > 0) {
            projSheetsList = data.sheets;
            if (!projSheetsList.includes(currentProjSheet)) {
                currentProjSheet = projSheetsList[0];
            }
        }
    } catch (e) { console.error('Load proj sheets error:', e); }
    renderProjTabs();
}

function renderProjTabs() {
    const bar = document.getElementById('projTabsBar');
    let html = '';
    projSheetsList.forEach(name => {
        const activeClass = (name === currentProjSheet) ? 'active' : '';
        const safeName = name.replace(/'/g, "\\\\'");
        html += `<button class="proj-tab-btn ${activeClass}" onclick="switchProjSheet('${safeName}')">📁 ${escapeHtml(name)}</button>`;
    });
    html += `<button class="proj-tab-add" onclick="createNewProjSheet()">+ 新建專案表</button>`;
    bar.innerHTML = html;

    document.getElementById('projCurrentSheetTitle').innerText = '當前專案：' + currentProjSheet;
    document.getElementById('projFormSheetHint').innerText = '工作表: ' + currentProjSheet;
    const isDefault = (currentProjSheet === 'Projects');
    document.getElementById('projRenameSheetBtn').style.display = isDefault ? 'none' : 'inline-block';
    document.getElementById('projDelSheetBtn').style.display = isDefault ? 'none' : 'inline-block';
}

function switchProjSheet(sheetName) {
    currentProjSheet = sheetName;
    closeProjForm();
    renderProjTabs();
    loadProjList(false);
}

async function createNewProjSheet() {
    const title = prompt('請輸入新專案工作表名稱（例如：AI轉型計畫、裝修工程）：');
    if (!title || !title.trim()) return;
    const cleanTitle = title.trim();
    try {
        const res = await fetch('/genie/api/proj/create_sheet', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin, title: cleanTitle })
        });
        const data = await res.json();
        if (data.status === 'success') {
            currentProjSheet = data.title || cleanTitle;
            await loadProjSheets();
            await loadProjList(true);
        } else {
            alert('建立失敗：' + (data.message || '未知錯誤'));
        }
    } catch (e) { alert('連線錯誤'); }
}

async function renameCurrentProjSheet() {
    if (currentProjSheet === 'Projects') return;
    const newTitle = prompt('請輸入新的專案名稱：', currentProjSheet);
    if (!newTitle || !newTitle.trim() || newTitle.trim() === currentProjSheet) return;
    try {
        const res = await fetch('/genie/api/proj/rename_sheet', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin, old_title: currentProjSheet, new_title: newTitle.trim() })
        });
        const data = await res.json();
        if (data.status === 'success') {
            currentProjSheet = newTitle.trim();
            await loadProjSheets();
            await loadProjList(true);
        } else {
            alert('改名失敗：' + (data.message || '未知錯誤'));
        }
    } catch (e) { alert('連線錯誤'); }
}

async function deleteCurrentProjSheet() {
    if (currentProjSheet === 'Projects') return;
    if (!confirm(`確定要刪除整張專案表「${currentProjSheet}」嗎？此操作無法復原。`)) return;
    try {
        const res = await fetch('/genie/api/proj/delete_sheet', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin, title: currentProjSheet })
        });
        const data = await res.json();
        if (data.status === 'success') {
            currentProjSheet = 'Projects';
            await loadProjSheets();
            await loadProjList(true);
        } else {
            alert('刪除失敗：' + (data.message || '未知錯誤'));
        }
    } catch (e) { alert('連線錯誤'); }
}

async function loadProjList(forceRefresh) {
    const body = document.getElementById('projBody');
    body.innerHTML = '<div style="text-align:center; color:#9CA3AF; padding:30px;">⏳ 正在讀取專案進度...</div>';
    try {
        const res = await fetch('/genie/api/proj/list', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin, sheet_name: currentProjSheet, force: forceRefresh })
        });
        const data = await res.json();
        if (data.status === 'success') {
            projItemsCache = data.items || [];
            renderProjItems();
        } else {
            body.innerHTML = `<div style="text-align:center; color:#EF4444; padding:20px;">讀取失敗：${escapeHtml(data.message || '')}</div>`;
        }
    } catch (e) {
        body.innerHTML = '<div style="text-align:center; color:#EF4444; padding:20px;">網路連線異常</div>';
    }
}
"""
# === [PROJ_MODULE 4/5] END ===


# === [PROJ_MODULE 5/5] START ===
PROJ_JS += """
function renderProjItems() {
    const body = document.getElementById('projBody');
    const filter = document.getElementById('projFilterStatus').value;
    let filtered = projItemsCache;
    if (filter === 'ACTIVE') {
        filtered = projItemsCache.filter(x => x.status !== '已完成');
    } else if (filter === '已完成') {
        filtered = projItemsCache.filter(x => x.status === '已完成');
    }

    if (!filtered || filtered.length === 0) {
        body.innerHTML = `<div style="text-align:center; color:#9CA3AF; padding:36px 16px;">
            <div style="font-size:28px; margin-bottom:8px;">📋</div>
            <div>此專案工作表目前沒有符合條件的項目</div>
            <div style="font-size:12px; margin-top:4px;">點擊上方「+ 新增項目」開始記錄目標與進度</div>
        </div>`;
        return;
    }

    let html = '';
    filtered.forEach(item => {
        const isDone = (item.status === '已完成');
        const badgeClass = isDone ? 'done' : 'doing';
        const statusIcon = isDone ? '🟢' : (item.status === '待開始' ? '⚪' : '🟡');
        html += `<div class="proj-card ${isDone ? 'done' : ''}">
            <div class="proj-card-top">
                <div class="proj-name">${escapeHtml(item.name || '未命名項目')}</div>
                <span class="proj-badge ${badgeClass}">${statusIcon} ${escapeHtml(item.status || '進行中')}</span>
            </div>
            <div class="proj-grid">
                <div><span class="proj-field-label">🎯 Target 目標：</span>${escapeHtml(item.target || '-')}</div>
                <div><span class="proj-field-label">📈 Progress 進度：</span>${escapeHtml(item.progress || '-')}</div>
                <div><span class="proj-field-label">📝 Remark 備註：</span>${escapeHtml(item.remark || '-')}</div>
            </div>
            <div class="proj-actions">
                <button class="proj-mini-btn" onclick="discussProjItem(${item.row})">💬 問 Genie 建議</button>
                <button class="proj-mini-btn" onclick="editProjItem(${item.row})">✏️ 編輯</button>
                <button class="proj-mini-btn" onclick="deleteProjItem(${item.row})" style="color:#DC2626;">🗑️ 刪除</button>
            </div>
        </div>`;
    });
    body.innerHTML = html;
}

function openProjForm(item = null) {
    const box = document.getElementById('projFormBox');
    box.style.display = 'flex';
    if (item) {
        document.getElementById('projFormTitle').innerText = '✏️ 編輯專案項目';
        document.getElementById('projEditRow').value = item.row;
        document.getElementById('projNameInput').value = item.name || '';
        document.getElementById('projStatusInput').value = item.status || '進行中';
        document.getElementById('projTargetInput').value = item.target || '';
        document.getElementById('projProgressInput').value = item.progress || '';
        document.getElementById('projRemarkInput').value = item.remark || '';
    } else {
        document.getElementById('projFormTitle').innerText = '➕ 新增專案進度項目';
        document.getElementById('projEditRow').value = '';
        document.getElementById('projNameInput').value = '';
        document.getElementById('projStatusInput').value = '進行中';
        document.getElementById('projTargetInput').value = '';
        document.getElementById('projProgressInput').value = '';
        document.getElementById('projRemarkInput').value = '';
    }
    document.getElementById('projNameInput').focus();
}

function closeProjForm() {
    document.getElementById('projFormBox').style.display = 'none';
}

function editProjItem(row) {
    const item = projItemsCache.find(x => x.row === row);
    if (item) openProjForm(item);
}

async function saveProjItem() {
    const name = document.getElementById('projNameInput').value.trim();
    if (!name) { alert('請輸入項目名稱'); return; }
    const row = document.getElementById('projEditRow').value;
    const payload = {
        pin: currentPin,
        sheet_name: currentProjSheet,
        name: name,
        status: document.getElementById('projStatusInput').value,
        target: document.getElementById('projTargetInput').value.trim(),
        progress: document.getElementById('projProgressInput').value.trim(),
        remark: document.getElementById('projRemarkInput').value.trim()
    };
    const btn = document.getElementById('projSaveBtn');
    btn.disabled = true;
    btn.innerText = '儲存中...';
    try {
        let url = '/genie/api/proj/add';
        if (row) {
            url = '/genie/api/proj/update';
            payload.row = parseInt(row, 10);
        }
        const res = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (data.status === 'success') {
            closeProjForm();
            await loadProjList(true);
        } else {
            alert('儲存失敗：' + (data.message || '未知錯誤'));
        }
    } catch (e) {
        alert('連線錯誤');
    } finally {
        btn.disabled = false;
        btn.innerText = '💾 儲存項目';
    }
}

async function deleteProjItem(row) {
    if (!confirm('確定要刪除此專案項目嗎？')) return;
    try {
        const res = await fetch('/genie/api/proj/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin, sheet_name: currentProjSheet, row: row })
        });
        const data = await res.json();
        if (data.status === 'success') {
            await loadProjList(true);
        } else {
            alert('刪除失敗：' + (data.message || '未知錯誤'));
        }
    } catch (e) { alert('連線錯誤'); }
}

function discussProjItem(row) {
    const item = projItemsCache.find(x => x.row === row);
    if (!item) return;
    closeModal('projModal');
    const promptText = `請幫我分析專案【${currentProjSheet}】中的項目「${item.name}」：\\n- 目標：${item.target || '無'}\\n- 目前進度：${item.progress || '無'}\\n- 備註：${item.remark || '無'}\\n請給我下一步具體行動建議與潛在風險提醒。`;
    const input = document.getElementById('userInput');
    if (input) {
        input.value = promptText;
        input.focus();
    }
}

function exportProjReport() {
    if (!projItemsCache || projItemsCache.length === 0) {
        alert('目前沒有資料可匯出');
        return;
    }
    let lines = [`📊 專案進度報告：【${currentProjSheet}】`];
    projItemsCache.forEach((item, idx) => {
        lines.push(`${idx + 1}. [${item.status}] ${item.name}`);
        if (item.target) lines.push(`   🎯 目標：${item.target}`);
        if (item.progress) lines.push(`   📈 進度：${item.progress}`);
        if (item.remark) lines.push(`   📝 備註：${item.remark}`);
    });
    const text = lines.join('\\n');
    navigator.clipboard.writeText(text).then(() => {
        alert('✅ 已將專案進度報告複製到剪貼簿！');
    }).catch(() => {
        prompt('請手動複製以下報告：', text);
    });
}
"""
# === [PROJ_MODULE 5/5] END ===

