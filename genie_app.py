# === [GENIE_APP 1/5] START ===
# 功能：Genie 個人生活總管 Blueprint - 依賴、環境變數、GAS 連線與 AI 雙引擎核心
import os
import json
import time
import base64
import threading
import requests
from flask import Blueprint, request, jsonify, Response
from google import genai
from google.genai import types

genie_bp = Blueprint("genie", __name__)

GENIE_PIN = os.environ.get("GENIE_PIN", "").strip()
GENIE_GAS_URL = os.environ.get("GENIE_GAS_URL", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "").strip()
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "").strip()

def check_genie_pin(pin_val):
    if not GENIE_PIN:
        return True
    return str(pin_val).strip() == GENIE_PIN

def call_genie_gas(payload, method="POST"):
    if not GENIE_GAS_URL:
        return {"status": "error", "message": "未設定 GENIE_GAS_URL"}
    try:
        if method.upper() == "GET":
            r = requests.get(GENIE_GAS_URL, params=payload, timeout=25)
        else:
            r = requests.post(GENIE_GAS_URL, json=payload, timeout=25)
        return r.json()
    except Exception as e:
        return {"status": "error", "message": f"GAS 連線異常: {str(e)}"}

from proj_module import init_proj_module, PROJ_CSS, PROJ_HTML, PROJ_JS
from todo_module import init_todo_module, TODO_CSS, TODO_HTML, TODO_JS
from tag_module import init_tag_module, TAG_CSS, TAG_HTML, TAG_JS

init_proj_module(genie_bp, check_genie_pin, call_genie_gas)
init_todo_module(genie_bp, check_genie_pin, call_genie_gas)
init_tag_module(genie_bp, check_genie_pin, call_genie_gas)

_cached_gemini_models = []
_models_last_fetch = 0

def get_gemini_model_candidates():
    global _cached_gemini_models, _models_last_fetch
    now = time.time()
    if _cached_gemini_models and (now - _models_last_fetch < 3600):
        return _cached_gemini_models
    candidates = []
    if GEMINI_MODEL:
        candidates.append(GEMINI_MODEL)
    try:
        if GEMINI_API_KEY:
            client = genai.Client(api_key=GEMINI_API_KEY)
            for m in client.models.list():
                name = getattr(m, "name", "") or ""
                if "gemini" in name.lower() and "flash" in name.lower():
                    short_name = name.replace("models/", "")
                    if short_name not in candidates:
                        candidates.append(short_name)
    except Exception as e:
        print("Gemini list models fallback:", e)
    for fallback in ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]:
        if fallback not in candidates:
            candidates.append(fallback)
    _cached_gemini_models = candidates
    _models_last_fetch = now
    return candidates
# === [GENIE_APP 1/5] END ===

# === [GENIE_APP 2/5] START ===
# 功能：Genie AI 雙引擎容錯調用 (Gemini 12s 超時 + Groq 備援)、圖示/Manifest 與 /api/chat 路由
def ask_ai_with_fallback(system_prompt, user_prompt, image_b64=None, image_mime="image/jpeg"):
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
                print(f"Genie Gemini ({model_name}) failed:", e)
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
                    "temperature": 0.4
                },
                timeout=15
            )
            data = r.json()
            if "choices" in data and data["choices"]:
                return data["choices"][0]["message"]["content"].strip()
        except Exception as e:
            print("Genie Groq fallback failed:", e)

    return "⚠️ 目前 AI 服務暫時繁忙，請稍後再試。"

GENIE_ICON_SVG = """<svg xmlns="http://w3.org" viewBox="0 0 512 512"><rect width="512" height="512" rx="112" fill="#F59E0B"/><circle cx="256" cy="256" r="150" fill="#FFFBEB"/><path d="M256 140l28 84h88l-71 52 27 84-72-52-72 52 27-84-71-52h88z" fill="#D97706"/></svg>"""

@genie_bp.route("/icon.png")
def genie_icon():
    return Response(GENIE_ICON_SVG, mimetype="image/svg+xml")

@genie_bp.route("/manifest.json")
def genie_manifest():
    return jsonify({
        "name": "Genie 個人生活總管",
        "short_name": "Genie",
        "start_url": "/genie",
        "display": "standalone",
        "background_color": "#FFFBF0",
        "theme_color": "#F59E0B",
        "icons": [{"src": "/genie/icon.png", "sizes": "512x512", "type": "image/svg+xml"}]
    })

@genie_bp.route("/api/verify_pin", methods=["POST"])
def genie_verify_pin():
    data = request.json or {}
    if check_genie_pin(data.get("pin", "")):
        return jsonify({"status": "success"})
    return jsonify({"status": "unauthorized"}), 401

@genie_bp.route("/api/chat", methods=["POST"])
def genie_chat():
    data = request.json or {}
    if not check_genie_pin(data.get("pin", "")):
        return jsonify({"status": "unauthorized"}), 401

    user_msg = (data.get("message") or "").strip()
    image_b64 = data.get("image_b64")
    image_mime = data.get("image_mime", "image/jpeg")
    history = data.get("history", [])

    sys_prompt = (
        "你是 Genie，專屬的個人生活與效率總管。請以繁體中文（香港粵語或書面語自然切換）精準、簡潔回覆。"
        "若用戶要求記錄待辦事項、查詢行程、整理筆記或規劃專案，請提供清晰結構化步驟與建議。"
    )
    hist_text = ""
    for h in history[-6:]:
        role = "用戶" if h.get("role") == "user" else "Genie"
        hist_text += f"{role}: {h.get('text', '')}\n"

    full_prompt = f"{hist_text}用戶: {user_msg}" if hist_text else user_msg
    reply = ask_ai_with_fallback(sys_prompt, full_prompt, image_b64=image_b64, image_mime=image_mime)
    return jsonify({"status": "success", "reply": reply})
# === [GENIE_APP 2/5] END ===

# === [GENIE_APP 3/5] START ===
# 功能：Genie 主頁面路由、暖金主題 CSS 與 HTML 結構
@genie_bp.route("/")
@genie_bp.route("")
def genie_index():
    html = f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>Genie 個人生活總管</title>
<link rel="manifest" href="/genie/manifest.json">
<link rel="icon" href="/genie/icon.png">
<meta name="theme-color" content="#F59E0B">
<style>
:root {{
    --bg-main: #FFFBF0;
    --bg-header: #FFF8E7;
    --accent: #F59E0B;
    --accent-dark: #D97706;
    --text-main: #1F2937;
    --border-soft: #FDE68A;
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg-main); color: var(--text-main); height: 100dvh; display: flex; flex-direction: column; overflow: hidden; }}
.topbar {{ background: var(--bg-header); border-bottom: 1px solid var(--border-soft); padding: 10px 14px; display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-shrink: 0; }}
.brand {{ font-size: 16px; font-weight: 800; color: #78350F; display: flex; align-items: center; gap: 6px; }}
.nav-btns {{ display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }}
.nav-btn {{ padding: 6px 10px; border-radius: 10px; border: 1px solid #FCD34D; background: #FFFFFF; color: #92400E; font-size: 12px; font-weight: 700; cursor: pointer; display: inline-flex; align-items: center; gap: 4px; text-decoration: none; }}
.nav-btn:hover {{ background: #FEF3C7; }}
.chat-wrap {{ flex: 1; overflow-y: auto; padding: 14px; display: flex; flex-direction: column; gap: 10px; max-width: 820px; width: 100%; margin: 0 auto; }}
.msg {{ max-width: 84%; padding: 10px 14px; border-radius: 16px; font-size: 14px; line-height: 1.55; word-break: break-word; white-space: pre-wrap; }}
.msg.user {{ align-self: flex-end; background: var(--accent); color: #FFFFFF; border-bottom-right-radius: 4px; box-shadow: 0 2px 6px rgba(245, 158, 11, 0.25); }}
.msg.bot {{ align-self: flex-start; background: #FFFFFF; border: 1px solid var(--border-soft); color: #1F2937; border-bottom-left-radius: 4px; box-shadow: 0 2px 6px rgba(120, 53, 15, 0.04); }}
.msg img {{ max-width: 220px; border-radius: 10px; display: block; margin-bottom: 6px; }}
.bottom-dock {{ background: #FFFFFF; border-top: 1px solid var(--border-soft); padding-bottom: env(safe-area-inset-bottom, 6px); flex-shrink: 0; }}
.input-area {{ max-width: 820px; margin: 0 auto; padding: 8px 12px; display: flex; gap: 8px; align-items: flex-end; }}
.input-box {{ flex: 1; border: 1px solid #FCD34D; border-radius: 14px; padding: 9px 12px; font-size: 14px; font-family: inherit; resize: none; max-height: 110px; background: #FFFDF7; outline: none; }}
.icon-btn {{ width: 38px; height: 38px; border-radius: 12px; border: 1px solid #FDE68A; background: #FFFBEB; color: #B45309; font-size: 16px; cursor: pointer; display: flex; align-items: center; justify-content: center; flex-shrink: 0; }}
.send-btn {{ height: 38px; padding: 0 16px; border-radius: 12px; border: none; background: var(--accent); color: #FFFFFF; font-weight: 700; font-size: 14px; cursor: pointer; flex-shrink: 0; }}
.send-btn:disabled {{ opacity: 0.5; }}
.modal-overlay {{ display: none; position: fixed; inset: 0; background: rgba(17, 24, 39, 0.5); z-index: 999; align-items: center; justify-content: center; padding: 12px; }}
.modal-card {{ background: #FFFFFF; border-radius: 16px; padding: 18px; box-shadow: 0 10px 30px rgba(0,0,0,0.18); }}
.pin-overlay {{ position: fixed; inset: 0; background: #FFFBF0; z-index: 2000; display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 20px; }}
.pin-card {{ background: #FFFFFF; border: 1px solid #FDE68A; border-radius: 18px; padding: 26px 22px; width: 100%; max-width: 340px; text-align: center; box-shadow: 0 8px 24px rgba(120, 53, 15, 0.08); }}
.img-preview-bar {{ max-width: 820px; margin: 0 auto; padding: 6px 14px 0 14px; display: none; align-items: center; gap: 8px; font-size: 12px; color: #92400E; }}
{PROJ_CSS}
{TODO_CSS}
{TAG_CSS}
</style>
</head>
<body>
<div id="pinOverlay" class="pin-overlay">
    <div class="pin-card">
        <div style="font-size:36px; margin-bottom:8px;">✨</div>
        <h2 style="margin:0 0 6px 0; color:#78350F; font-size:18px;">Genie 個人生活總管</h2>
        <p style="margin:0 0 14px 0; font-size:12.5px; color:#92400E;">請輸入存取 PIN 碼解鎖</p>
        <input type="password" id="pinInput" placeholder="輸入 PIN 碼" style="width:100%; padding:10px; border-radius:10px; border:1px solid #FCD34D; font-size:15px; text-align:center; margin-bottom:10px;" onkeydown="if(event.key==='Enter') verifyPin()">
        <button onclick="verifyPin()" style="width:100%; padding:10px; border-radius:10px; border:none; background:#F59E0B; color:white; font-weight:700; font-size:14px; cursor:pointer;">解鎖進入</button>
        <div id="pinErr" style="color:#DC2626; font-size:12px; margin-top:8px;"></div>
    </div>
</div>
<div class="topbar">
    <div class="brand">✨ Genie</div>
    <div class="nav-btns">
        <button class="nav-btn" onclick="openTodoModal()">✅ To-Do</button>
        <button class="nav-btn" onclick="openProjModal()">📊 Project</button>
        <a class="nav-btn" href="/ops" style="background:#EFF6FF; border-color:#BFDBFE; color:#1E40AF;">💼 切換 Ops</a>
    </div>
</div>
<div id="chatWrap" class="chat-wrap">
    <div class="msg bot">你好！我係 **Genie** ✨\n有咩行程、待辦事項或者專案想我幫你跟進？</div>
</div>
<div class="bottom-dock">
    <div id="quickTagsBar" class="quick-tags-bar"></div>
    <div id="imgPreviewBar" class="img-preview-bar">
        <span id="imgFileName">已附加圖片</span>
        <button onclick="clearImage()" style="border:none; background:#FEE2E2; color:#991B1B; border-radius:6px; padding:2px 6px; cursor:pointer; font-size:11px;">移除</button>
    </div>
    <div class="input-area">
        <input type="file" id="imgInput" accept="image/*" style="display:none" onchange="handleImageSelect(event)">
        <button class="icon-btn" onclick="document.getElementById('imgInput').click()" title="上傳圖片">📷</button>
        <textarea id="userInput" class="input-box" rows="1" placeholder="輸入訊息或指令..." onkeydown="if(event.key==='Enter' && !event.shiftKey){{ event.preventDefault(); sendMsg(); }}"></textarea>
        <button id="sendBtn" class="send-btn" onclick="sendMsg()">發送</button>
    </div>
</div>
{PROJ_HTML}
{TODO_HTML}
{TAG_HTML}
# === [GENIE_APP 3/5] END ===


# === [GENIE_APP 4/5] START ===
# 功能：Genie 主頁面 HTML 結構 (頂部導航列、對話區、輸入框與 PROJ/TODO/TAG 彈窗)
<body>
<div id="pinOverlay" class="pin-overlay">
    <div class="pin-card">
        <div style="font-size:36px; margin-bottom:8px;">✨</div>
        <h2 style="margin:0 0 6px 0; color:#78350F; font-size:18px;">Genie 個人生活總管</h2>
        <p style="margin:0 0 14px 0; font-size:12.5px; color:#92400E;">請輸入存取 PIN 碼解鎖</p>
        <input type="password" id="pinInput" placeholder="輸入 PIN 碼" style="width:100%; padding:10px; border-radius:10px; border:1px solid #FCD34D; font-size:15px; text-align:center; margin-bottom:10px;" onkeydown="if(event.key==='Enter') verifyPin()">
        <button onclick="verifyPin()" style="width:100%; padding:10px; border-radius:10px; border:none; background:#F59E0B; color:white; font-weight:700; font-size:14px; cursor:pointer;">解鎖進入</button>
        <div id="pinErr" style="color:#DC2626; font-size:12px; margin-top:8px;"></div>
    </div>
</div>

<div class="topbar">
    <div class="brand">✨ Genie</div>
    <div class="nav-btns">
        <button class="nav-btn" onclick="openTodoModal()">✅ To-Do</button>
        <button class="nav-btn" onclick="openProjModal()">📊 Project</button>
        <a class="nav-btn" href="/ops" style="background:#EFF6FF; border-color:#BFDBFE; color:#1E40AF;">💼 切換 Ops</a>
    </div>
</div>

<div id="chatWrap" class="chat-wrap">
    <div class="msg bot">你好！我係 **Genie** ✨\n有咩行程、待辦事項或者專案想我幫你跟進？</div>
</div>

<div class="bottom-dock">
    <div id="quickTagsBar" class="quick-tags-bar"></div>
    <div id="imgPreviewBar" class="img-preview-bar">
        <span id="imgFileName">已附加圖片</span>
        <button onclick="clearImage()" style="border:none; background:#FEE2E2; color:#991B1B; border-radius:6px; padding:2px 6px; cursor:pointer; font-size:11px;">移除</button>
    </div>
    <div class="input-area">
        <input type="file" id="imgInput" accept="image/*" style="display:none" onchange="handleImageSelect(event)">
        <button class="icon-btn" onclick="document.getElementById('imgInput').click()" title="上傳圖片">📷</button>
        <textarea id="userInput" class="input-box" rows="1" placeholder="輸入訊息或指令..." onkeydown="if(event.key==='Enter' && !event.shiftKey){{ event.preventDefault(); sendMsg(); }}"></textarea>
        <button id="sendBtn" class="send-btn" onclick="sendMsg()">發送</button>
    </div>
</div>

{PROJ_HTML}
{TODO_HTML}
{TAG_HTML}
# === [GENIE_APP 4/5] END ===

# === [GENIE_APP 5/5] START ===
# 功能：Genie 前端核心 JS 邏輯 (PIN 驗證、對話、圖片上傳與 PROJ/TODO/TAG 腳本整合)
<script>
let currentPin = localStorage.getItem('genie_pin') || '';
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
        const res = await fetch('/genie/api/verify_pin', {{
            method: 'POST',
            headers: {{ 'Content-Type': 'application/json' }},
            body: JSON.stringify({{ pin: pinToTry }})
        }});
        if (res.ok) {{
            currentPin = pinToTry;
            localStorage.setItem('genie_pin', currentPin);
            document.getElementById('pinOverlay').style.display = 'none';
            loadQuickTags();
        }} else {{
            document.getElementById('pinOverlay').style.display = 'flex';
            if (autoPin === undefined) {{
                document.getElementById('pinErr').innerText = 'PIN 碼不正確，請重試';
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
        document.getElementById('imgFileName').innerText = '🖼️ ' + file.name;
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
    appendMessage('user', text || '（傳送了一張圖片）', previewUrl);
    input.value = '';

    const payload = {{
        pin: currentPin,
        message: text,
        image_b64: selectedImgB64,
        image_mime: selectedImgMime,
        history: chatHistory
    }};
    clearImage();
    const loadingDiv = appendMessage('bot', '⏳ Genie 思考中...');

    try {{
        const res = await fetch('/genie/api/chat', {{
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
# === [GENIE_APP 5/5] END ===


