# === [OPS_APP 1/4] START ===
# 功能：Ops 公司行政助理 Blueprint - 依賴、環境變數、OPS GAS 連線與三大共用模組掛載
import os
import base64
import requests
from flask import Blueprint, request, jsonify, Response
from google import genai
from google.genai import types
from genie_app import get_gemini_model_candidates

ops_bp = Blueprint("ops", __name__)

OPS_PIN = os.environ.get("OPS_PIN", "").strip()
OPS_GAS_URL = os.environ.get("OPS_GAS_URL", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()

def check_ops_pin(pin_val):
    if not OPS_PIN:
        return True
    return str(pin_val).strip() == OPS_PIN

def call_ops_gas(payload, method="POST"):
    if not OPS_GAS_URL:
        return {"status": "error", "message": "未設定 OPS_GAS_URL"}
    try:
        if method.upper() == "GET":
            r = requests.get(OPS_GAS_URL, params=payload, timeout=25)
        else:
            r = requests.post(OPS_GAS_URL, json=payload, timeout=25)
        return r.json()
    except Exception as e:
        return {"status": "error", "message": f"OPS GAS 連線異常: {str(e)}"}

from proj_module import init_proj_module, PROJ_CSS, PROJ_HTML, PROJ_JS
from todo_module import init_todo_module, TODO_CSS, TODO_HTML, TODO_JS
from tag_module import init_tag_module, TAG_CSS, TAG_HTML, TAG_JS

init_proj_module(ops_bp, check_ops_pin, call_ops_gas)
init_todo_module(ops_bp, check_ops_pin, call_ops_gas)
init_tag_module(ops_bp, check_ops_pin, call_ops_gas)

def ask_ops_ai(system_prompt, user_prompt, image_b64=None, image_mime="image/jpeg"):
    if GEMINI_API_KEY:
        client = genai.Client(api_key=GEMINI_API_KEY, http_options={"timeout": 12000})
        for model_name in get_gemini_model_candidates():
            try:
                contents = [user_prompt]
                if image_b64:
                    raw_bytes = base64.b64decode(image_b64)
                    contents.append(types.Part.from_bytes(data=raw_bytes, mime_type=image_mime))
                resp = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=types.GenerateContentConfig(system_instruction=system_prompt)
                )
                if resp and resp.text:
                    return resp.text.strip()
            except Exception as e:
                print(f"Ops Gemini ({model_name}) failed:", e)
                continue

    if GROQ_API_KEY:
        try:
            r = requests.post(
                "https://groq.com",
                headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
                json={
                    "model": "llama-3.3-70b-versatile",
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt}
                    ],
                    "temperature": 0.3
                },
                timeout=15
            )
            data = r.json()
            if "choices" in data and data["choices"]:
                return data["choices"][0]["message"]["content"].strip()
        except Exception as e:
            print("Ops Groq fallback failed:", e)

    return "⚠️ 目前 Ops AI 服務暫時繁忙，請稍後再試。"
# === [OPS_APP 1/4] END ===

# === [OPS_APP 2/4] START ===
# 功能：Ops 商務圖示 SVG、独立 PWA Manifest、PIN 驗證與 /api/chat 行政對話路由
OPS_ICON_SVG = """<svg xmlns="http://w3.org" viewBox="0 0 512 512"><rect width="512" height="512" rx="112" fill="#2563EB"/><rect x="130" y="140" width="252" height="64" rx="14" fill="#DBEAFE"/><rect x="130" y="224" width="252" height="64" rx="14" fill="#93C5FD"/><rect x="130" y="308" width="252" height="64" rx="14" fill="#FFFFFF"/></svg>"""

@ops_bp.route("/icon.png")
def ops_icon():
    return Response(OPS_ICON_SVG, mimetype="image/svg+xml")

@ops_bp.route("/manifest.json")
def ops_manifest():
    return jsonify({
        "name": "Ops 公司行政助理",
        "short_name": "Ops",
        "start_url": "/ops",
        "display": "standalone",
        "background_color": "#F8FAFC",
        "theme_color": "#2563EB",
        "icons": [{"src": "/ops/icon.png", "sizes": "512x512", "type": "image/svg+xml"}]
    })

@ops_bp.route("/api/verify_pin", methods=["POST"])
def ops_verify_pin():
    data = request.json or {}
    if check_ops_pin(data.get("pin", "")):
        return jsonify({"status": "success"})
    return jsonify({"status": "unauthorized"}), 401

@ops_bp.route("/api/chat", methods=["POST"])
def ops_chat():
    data = request.json or {}
    if not check_ops_pin(data.get("pin", "")):
        return jsonify({"status": "unauthorized"}), 401

    user_msg = (data.get("message") or "").strip()
    image_b64 = data.get("image_b64")
    image_mime = data.get("image_mime", "image/jpeg")
    history = data.get("history", [])

    sys_prompt = (
        "你是 Ops，專業的公司行政與營運總管。請以精煉、條理分明的繁體中文回覆。"
        "擅長處理公司行政流程、合約與文件摘要、部門專案追蹤、會議紀要與待辦任務拆解。"
    )
    hist_text = ""
    for h in history[-6:]:
        role = "同事" if h.get("role") == "user" else "Ops"
        hist_text += f"{role}: {h.get('text', '')}\n"

    full_prompt = f"{hist_text}同事: {user_msg}" if hist_text else user_msg
    reply = ask_ops_ai(sys_prompt, full_prompt, image_b64=image_b64, image_mime=image_mime)
    return jsonify({"status": "success", "reply": reply})
# === [OPS_APP 2/4] END ===


# === [OPS_APP 3/4] START ===
# 功能：Ops 主頁面路由、商務藍主題覆寫樣式與 HTML 結構
@ops_bp.route("/")
@ops_bp.route("")
def ops_index():
    html = f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>Ops 公司行政助理</title>
<link rel="manifest" href="/ops/manifest.json">
<link rel="icon" href="/ops/icon.png">
<meta name="theme-color" content="#2563EB">
<style>
:root {{
    --bg-main: #F8FAFC;
    --bg-header: #EFF6FF;
    --accent: #2563EB;
    --accent-dark: #1D4ED8;
    --text-main: #0F172A;
    --border-soft: #BFDBFE;
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg-main); color: var(--text-main); height: 100dvh; display: flex; flex-direction: column; overflow: hidden; }}
.topbar {{ background: var(--bg-header); border-bottom: 1px solid var(--border-soft); padding: 10px 14px; display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-shrink: 0; }}
.brand {{ font-size: 16px; font-weight: 800; color: #1E3A8A; display: flex; align-items: center; gap: 6px; }}
.nav-btns {{ display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }}
.nav-btn {{ padding: 6px 10px; border-radius: 10px; border: 1px solid #93C5FD; background: #FFFFFF; color: #1E40AF; font-size: 12px; font-weight: 700; cursor: pointer; display: inline-flex; align-items: center; gap: 4px; text-decoration: none; }}
.nav-btn:hover {{ background: #DBEAFE; }}
.chat-wrap {{ flex: 1; overflow-y: auto; padding: 14px; display: flex; flex-direction: column; gap: 10px; max-width: 820px; width: 100%; margin: 0 auto; }}
.msg {{ max-width: 84%; padding: 10px 14px; border-radius: 16px; font-size: 14px; line-height: 1.55; word-break: break-word; white-space: pre-wrap; }}
.msg.user {{ align-self: flex-end; background: var(--accent); color: #FFFFFF; border-bottom-right-radius: 4px; box-shadow: 0 2px 6px rgba(37, 99, 235, 0.25); }}
.msg.bot {{ align-self: flex-start; background: #FFFFFF; border: 1px solid #E2E8F0; color: #0F172A; border-bottom-left-radius: 4px; box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04); }}
.msg img {{ max-width: 220px; border-radius: 10px; display: block; margin-bottom: 6px; }}
.bottom-dock {{ background: #FFFFFF; border-top: 1px solid var(--border-soft); padding-bottom: env(safe-area-inset-bottom, 6px); flex-shrink: 0; }}
.input-area {{ max-width: 820px; margin: 0 auto; padding: 8px 12px; display: flex; gap: 8px; align-items: flex-end; }}
.input-box {{ flex: 1; border: 1px solid #93C5FD; border-radius: 14px; padding: 9px 12px; font-size: 14px; font-family: inherit; resize: none; max-height: 110px; background: #F8FAFC; outline: none; }}
.icon-btn {{ width: 38px; height: 38px; border-radius: 12px; border: 1px solid #BFDBFE; background: #EFF6FF; color: #1D4ED8; font-size: 16px; cursor: pointer; display: flex; align-items: center; justify-content: center; flex-shrink: 0; }}
.send-btn {{ height: 38px; padding: 0 16px; border-radius: 12px; border: none; background: var(--accent); color: #FFFFFF; font-weight: 700; font-size: 14px; cursor: pointer; flex-shrink: 0; }}
.send-btn:disabled {{ opacity: 0.5; }}
.modal-overlay {{ display: none; position: fixed; inset: 0; background: rgba(15, 23, 42, 0.55); z-index: 999; align-items: center; justify-content: center; padding: 12px; }}
.modal-card {{ background: #FFFFFF; border-radius: 16px; padding: 18px; box-shadow: 0 10px 30px rgba(0,0,0,0.18); }}
.pin-overlay {{ position: fixed; inset: 0; background: #F8FAFC; z-index: 2000; display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 20px; }}
.pin-card {{ background: #FFFFFF; border: 1px solid #BFDBFE; border-radius: 18px; padding: 26px 22px; width: 100%; max-width: 340px; text-align: center; box-shadow: 0 8px 24px rgba(37, 99, 235, 0.08); }}
.img-preview-bar {{ max-width: 820px; margin: 0 auto; padding: 6px 14px 0 14px; display: none; align-items: center; gap: 8px; font-size: 12px; color: #1E40AF; }}
{PROJ_CSS}
{TODO_CSS}
{TAG_CSS}
/* Ops 商務藍覆寫共用彈窗色系 */
.proj-modal-card, .todo-modal-card {{ background: #F8FAFC !important; border-color: #CBD5E1 !important; }}
.proj-header, .todo-header {{ background: #EFF6FF !important; border-bottom-color: #BFDBFE !important; }}
.proj-title, .todo-title {{ color: #1E3A8A !important; }}
.proj-tabs-bar, .todo-tabs-bar {{ background: #DBEAFE !important; border-bottom-color: #BFDBFE !important; }}
.proj-tab-btn, .todo-tab-btn, .q-tag-chip {{ border-color: #93C5FD !important; color: #1E40AF !important; background: #FFFFFF !important; }}
.proj-tab-btn.active, .todo-tab-btn.active {{ background: #2563EB !important; color: #FFFFFF !important; border-color: #1D4ED8 !important; }}
.proj-card, .todo-item {{ border-color: #CBD5E1 !important; border-left-color: #2563EB !important; }}
</style>
</head>
<body>
<div id="pinOverlay" class="pin-overlay">
    <div class="pin-card">
        <div style="font-size:36px; margin-bottom:8px;">💼</div>
        <h2 style="margin:0 0 6px 0; color:#1E3A8A; font-size:18px;">Ops 公司行政助理</h2>
        <p style="margin:0 0 14px 0; font-size:12.5px; color:#1E40AF;">請輸入部門存取 PIN 碼解鎖</p>
        <input type="password" id="pinInput" placeholder="輸入 PIN 碼" style="width:100%; padding:10px; border-radius:10px; border:1px solid #93C5FD; font-size:15px; text-align:center; margin-bottom:10px;" onkeydown="if(event.key==='Enter') verifyPin()">
        <button onclick="verifyPin()" style="width:100%; padding:10px; border-radius:10px; border:none; background:#2563EB; color:white; font-weight:700; font-size:14px; cursor:pointer;">解鎖進入</button>
        <div id="pinErr" style="color:#DC2626; font-size:12px; margin-top:8px;"></div>
    </div>
</div>

<div class="topbar">
    <div class="brand">💼 Ops</div>
    <div class="nav-btns">
        <button class="nav-btn" onclick="openTodoModal()">✅ To-Do</button>
        <button class="nav-btn" onclick="openProjModal()">📊 Project</button>
        <a class="nav-btn" href="/genie" style="background:#FFFBEB; border-color:#FCD34D; color:#92400E;">✨ 切換 Genie</a>
    </div>
</div>

<div id="chatWrap" class="chat-wrap">
    <div class="msg bot">你好！我係 **Ops** 💼\n請指示需要跟進的行政任務、會議紀要或部門專案。</div>
</div>

<div class="bottom-dock">
    <div id="quickTagsBar" class="quick-tags-bar"></div>
    <div id="imgPreviewBar" class="img-preview-bar">
        <span id="imgFileName">已附加文件/圖片</span>
        <button onclick="clearImage()" style="border:none; background:#FEE2E2; color:#991B1B; border-radius:6px; padding:2px 6px; cursor:pointer; font-size:11px;">移除</button>
    </div>
    <div class="input-area">
        <input type="file" id="imgInput" accept="image/*" style="display:none" onchange="handleImageSelect(event)">
        <button class="icon-btn" onclick="document.getElementById('imgInput').click()" title="上傳圖片/單據">📷</button>
        <textarea id="userInput" class="input-box" rows="1" placeholder="輸入行政指令或貼上文件內容..." onkeydown="if(event.key==='Enter' && !event.shiftKey){{ event.preventDefault(); sendMsg(); }}"></textarea>
        <button id="sendBtn" class="send-btn" onclick="sendMsg()">發送</button>
    </div>
</div>
{PROJ_HTML}
{TODO_HTML}
{TAG_HTML}
# === [OPS_APP 3/4] END ===


# === [OPS_APP 4/4] START ===
# 功能：Ops 前端核心 JS (含 /genie/api -> /ops/api 自動轉發攔截器與三大共用模組腳本)
<script>
const _origFetch = window.fetch;
window.fetch = function(url, options) {{
    if (typeof url === 'string' && url.startsWith('/genie/api/')) {{
        url = url.replace('/genie/api/', '/ops/api/');
    }}
    return _origFetch.call(this, url, options);
}};

let currentPin = localStorage.getItem('ops_pin') || '';
let chatHistory = [];
let selectedImgB64 = null;
let selectedImgMime = 'image/jpeg';

function escapeHtml(str) {{
    if (str === null || str === undefined) return '';
    return String(str).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}}

function closeModal(id) {{
    const el = document.getElementById(id);
    if (el) el.style.display = 'none';
}}

async function verifyPin(autoPin) {{
    const pinToTry = autoPin !== undefined ? autoPin : document.getElementById('pinInput').value.trim();
    try {{
        const res = await fetch('/ops/api/verify_pin', {{
            method: 'POST',
            headers: {{ 'Content-Type': 'application/json' }},
            body: JSON.stringify({{ pin: pinToTry }})
        }});
        if (res.ok) {{
            currentPin = pinToTry;
            localStorage.setItem('ops_pin', currentPin);
            document.getElementById('pinOverlay').style.display = 'none';
            loadQuickTags();
        }} else {{
            document.getElementById('pinOverlay').style.display = 'flex';
            if (autoPin === undefined) {{
                document.getElementById('pinErr').innerText = '部門 PIN 碼不正確，請重試';
            }}
        }}
    }} catch (e) {{
        document.getElementById('pinErr').innerText = '伺服器連線中，請稍候再試';
    }}
}}

function handleImageSelect(e) {{
    const file = e.target.files[0];
    if (!file) return;
    selectedImgMime = file.type || 'image/jpeg';
    const reader = new FileReader();
    reader.onload = function(ev) {{
        const dataUrl = ev.target.result;
        selectedImgB64 = dataUrl.split(',')[1];
        document.getElementById('imgFileName').innerText = '📄 ' + file.name;
        document.getElementById('imgPreviewBar').style.display = 'flex';
    }};
    reader.readAsDataURL(file);
}}

function clearImage() {{
    selectedImgB64 = null;
    document.getElementById('imgInput').value = '';
    document.getElementById('imgPreviewBar').style.display = 'none';
}}

function appendMessage(role, text, imgUrl) {{
    const wrap = document.getElementById('chatWrap');
    const div = document.createElement('div');
    div.className = 'msg ' + role;
    let html = '';
    if (imgUrl) html += `<img src="${{imgUrl}}">`;
    html += escapeHtml(text);
    div.innerHTML = html;
    wrap.appendChild(div);
    wrap.scrollTop = wrap.scrollHeight;
    return div;
}}

async function sendMsg() {{
    const input = document.getElementById('userInput');
    const text = input.value.trim();
    if (!text && !selectedImgB64) return;
    const btn = document.getElementById('sendBtn');
    btn.disabled = true;

    const previewUrl = selectedImgB64 ? `data:${{selectedImgMime}};base64,${{selectedImgB64}}` : null;
    appendMessage('user', text || '（傳送了一張文件圖片）', previewUrl);
    input.value = '';

    const payload = {{
        pin: currentPin,
        message: text,
        image_b64: selectedImgB64,
        image_mime: selectedImgMime,
        history: chatHistory
    }};
    clearImage();
    const loadingDiv = appendMessage('bot', '⏳ Ops 處理中...');

    try {{
        const res = await fetch('/ops/api/chat', {{
            method: 'POST',
            headers: {{ 'Content-Type': 'application/json' }},
            body: JSON.stringify(payload)
        }});
        const data = await res.json();
        if (data.status === 'success') {{
            loadingDiv.innerText = data.reply;
            chatHistory.push({{ role: 'user', text: text }});
            chatHistory.push({{ role: 'bot', text: data.reply }});
        }} else {{
            loadingDiv.innerText = '⚠️ 錯誤：' + (data.message || '未授權或伺服器異常');
        }}
    }} catch (e) {{
        loadingDiv.innerText = '⚠️ 網路連線異常，請重試';
    }} finally {{
        btn.disabled = false;
        document.getElementById('chatWrap').scrollTop = document.getElementById('chatWrap').scrollHeight;
    }}
}}

{PROJ_JS}
{TODO_JS}
{TAG_JS}

window.addEventListener('DOMContentLoaded', () => {{
    verifyPin(currentPin);
}});
</script>
</body>
</html>"""
    return html
# === [OPS_APP 4/4] END ===
