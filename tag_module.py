# === [TAG_MODULE 1/2] START ===
# 功能：Tag 常用指令捷徑模組 - 後端 API、樣式 (TAG_CSS) 與管理彈窗 (TAG_HTML)
import threading
from flask import request, jsonify

def init_tag_module(app, check_pin_func, call_gas_func):
    def ensure_tag_sheet():
        try:
            call_gas_func({"action": "init_tag_sheet"}, method="POST")
        except Exception as e:
            print("Tag sheet init error:", e)

    threading.Thread(target=ensure_tag_sheet, daemon=True).start()

    @app.route("/api/tags/list", methods=["POST"])
    def tags_list():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        return jsonify(call_gas_func({"action": "get_tags"}, method="GET"))

    @app.route("/api/tags/add", methods=["POST"])
    def tags_add():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        return jsonify(call_gas_func({"action": "add_tag", "label": data.get("label", ""), "prompt": data.get("prompt", "")}, method="POST"))

    @app.route("/api/tags/delete", methods=["POST"])
    def tags_delete():
        data = request.json or {}
        if not check_pin_func(data.get("pin", "")):
            return jsonify({"status": "unauthorized"}), 401
        return jsonify(call_gas_func({"action": "delete_tag", "row": data.get("row")}, method="POST"))

TAG_CSS = """
.quick-tags-bar { display: flex; gap: 6px; padding: 6px 12px 2px 12px; overflow-x: auto; white-space: nowrap; align-items: center; max-width: 820px; margin: 0 auto; width: 100%; box-sizing: border-box; }
.quick-tags-bar::-webkit-scrollbar { height: 2px; }
.q-tag-chip { padding: 4px 11px; border-radius: 14px; border: 1px solid #FDE68A; background: #FFFBEB; color: #92400E; font-size: 12px; font-weight: 600; cursor: pointer; transition: all 0.15s; flex-shrink: 0; }
.q-tag-chip:hover { background: #FEF3C7; border-color: #F59E0B; }
.q-tag-manage { padding: 4px 9px; border-radius: 14px; border: 1px dashed #D97706; background: transparent; color: #B45309; font-size: 11.5px; font-weight: 700; cursor: pointer; flex-shrink: 0; }
.tag-list-item { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 8px 10px; border: 1px solid #FDE68A; border-radius: 8px; background: #FFFDF7; margin-bottom: 6px; }
"""

TAG_HTML = """
<div id="tagManageModal" class="modal-overlay" onclick="if(event.target===this) closeModal('tagManageModal')">
    <div class="modal-card" style="max-width:480px; width:92%; background:#FFFBF0; border:1px solid #FDE68A;">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
            <h3 style="margin:0; font-size:16px; color:#78350F;">🏷️ 管理快捷指令標籤</h3>
            <button class="proj-mini-btn" onclick="closeModal('tagManageModal')" style="background:#FEE2E2; color:#991B1B; border:none;">✕</button>
        </div>
        <div style="display:flex; flex-direction:column; gap:8px; margin-bottom:14px; background:#FFF8E7; padding:10px; border-radius:10px; border:1px solid #FDE68A;">
            <input type="text" id="newTagLabel" class="proj-input" placeholder="按鈕顯示名稱 (例: 📅 今日行程)">
            <input type="text" id="newTagPrompt" class="proj-input" placeholder="點擊後帶入的指令 (例: 幫我查詢今天的所有行事曆與待辦)">
            <button onclick="addQuickTag()" style="padding:8px; border-radius:8px; border:none; background:#F59E0B; color:white; font-weight:700; cursor:pointer;">+ 新增快捷標籤</button>
        </div>
        <div id="tagManageList" style="max-height:260px; overflow-y:auto;"></div>
    </div>
</div>
"""
# === [TAG_MODULE 1/2] END ===

# === [TAG_MODULE 2/2] START ===
# 功能：Tag 常用指令捷徑模組 - 前端互動邏輯 (TAG_JS，已對齊 /genie API 前綴)
TAG_JS = """
let quickTagsCache = [
    { row: null, label: '📅 今日行程', prompt: '幫我列出今天的行事曆與待辦事項' },
    { row: null, label: '📊 專案總覽', prompt: '幫我總結目前所有進行中專案的進度' },
    { row: null, label: '💡 靈感整理', prompt: '幫我把剛才的想法整理成結構化筆記並存入 Google Docs' }
];

async function loadQuickTags() {
    renderQuickTagsBar();
    try {
        const res = await fetch('/genie/api/tags/list', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin })
        });
        const data = await res.json();
        if (data.status === 'success' && Array.isArray(data.tags)) {
            if (data.tags.length > 0) {
                quickTagsCache = data.tags;
            }
            renderQuickTagsBar();
            renderTagManageList();
        }
    } catch (e) { console.error('Load tags error:', e); }
}

function renderQuickTagsBar() {
    const bar = document.getElementById('quickTagsBar');
    if (!bar) return;
    let html = '';
    quickTagsCache.forEach((t, idx) => {
        html += `<button class="q-tag-chip" onclick="applyQuickTag(${idx})">${escapeHtml(t.label)}</button>`;
    });
    html += `<button class="q-tag-manage" onclick="openTagManageModal()">⚙️ 標籤</button>`;
    bar.innerHTML = html;
}

function applyQuickTag(idx) {
    const t = quickTagsCache[idx];
    if (!t) return;
    const input = document.getElementById('userInput');
    if (input) {
        input.value = t.prompt;
        input.focus();
    }
}

function openTagManageModal() {
    document.getElementById('tagManageModal').style.display = 'flex';
    renderTagManageList();
}

function renderTagManageList() {
    const listEl = document.getElementById('tagManageList');
    if (!listEl) return;
    const customTags = quickTagsCache.filter(t => t.row !== null && t.row !== undefined);
    if (customTags.length === 0) {
        listEl.innerHTML = '<div style="text-align:center; color:#9CA3AF; font-size:12px; padding:16px;">目前顯示預設標籤，新增自訂標籤後將同步至 Google Sheets</div>';
        return;
    }
    let html = '';
    customTags.forEach(t => {
        html += `<div class="tag-list-item">
            <div style="min-width:0; flex:1;">
                <div style="font-weight:700; font-size:13px; color:#78350F;">${escapeHtml(t.label)}</div>
                <div style="font-size:11.5px; color:#6B7280; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${escapeHtml(t.prompt)}</div>
            </div>
            <button class="proj-mini-btn" onclick="deleteQuickTag(${t.row})" style="color:#DC2626;">🗑️</button>
        </div>`;
    });
    listEl.innerHTML = html;
}

async function addQuickTag() {
    const label = document.getElementById('newTagLabel').value.trim();
    const promptText = document.getElementById('newTagPrompt').value.trim();
    if (!label || !promptText) { alert('請填寫名稱與指令內容'); return; }
    try {
        const res = await fetch('/genie/api/tags/add', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin, label: label, prompt: promptText })
        });
        const data = await res.json();
        if (data.status === 'success') {
            document.getElementById('newTagLabel').value = '';
            document.getElementById('newTagPrompt').value = '';
            await loadQuickTags();
        } else {
            alert('新增失敗：' + (data.message || '未知錯誤'));
        }
    } catch (e) { alert('連線錯誤'); }
}

async function deleteQuickTag(row) {
    if (!confirm('確定要刪除此快捷標籤嗎？')) return;
    try {
        const res = await fetch('/genie/api/tags/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin: currentPin, row: row })
        });
        const data = await res.json();
        if (data.status === 'success') {
            await loadQuickTags();
        }
    } catch (e) { alert('連線錯誤'); }
}
"""
# === [TAG_MODULE 2/2] END ===


