import os
import re
import time
import base64
import requests

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
DEFAULT_GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()

_model_cache = {
    "gemini": {"models": [], "ts": 0},
    "groq_text": {"models": [], "ts": 0},
    "groq_vision": {"models": [], "ts": 0},
}

def _extract_ver(name: str):
    m = re.search(r'(\d+(?:\.\d+)?)', name)
    return float(m.group(1)) if m else 0.0

def get_live_gemini_models():
    now = time.time()
    if _model_cache["gemini"]["models"] and now - _model_cache["gemini"]["ts"] < 3600:
        return _model_cache["gemini"]["models"]
    if not GEMINI_API_KEY:
        return []
    try:
        r = requests.get(
            f"https://googleapis.com{GEMINI_API_KEY}",
            timeout=8
        )
        if r.status_code == 200:
            items = r.json().get("models", [])
            valid = []
            for m in items:
                name = m.get("name", "").replace("models/", "")
                methods = m.get("supportedGenerationMethods", [])
                if "generateContent" not in methods:
                    continue
                low = name.lower()
                if "gemini" not in low:
                    continue
                if any(bad in low for bad in ["preview", "exp", "vision", "embedding", "aqa", "imagen", "veo", "audio", "tts"]):
                    continue
                if "flash" in low or "pro" in low:
                    valid.append(name)
            valid.sort(key=lambda x: (1 if "flash" in x else 0, _extract_ver(x)), reverse=True)
            if valid:
                _model_cache["gemini"] = {"models": valid, "ts": now}
                return valid
    except Exception as e:
        print(f"[AI] 抓取 Gemini 模型清單失敗: {e}")
    return [DEFAULT_GEMINI_MODEL, "gemini-2.0-flash"]

def get_live_groq_models(vision: bool = False):
    key = "groq_vision" if vision else "groq_text"
    now = time.time()
    if _model_cache[key]["models"] and now - _model_cache[key]["ts"] < 3600:
        return _model_cache[key]["models"]
    if not GROQ_API_KEY:
        return []
    try:
        r = requests.get(
            "https://groq.com",
            headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
            timeout=8
        )
        if r.status_code == 200:
            items = r.json().get("data", [])
            valid = []
            for m in items:
                mid = m.get("id", "")
                low = mid.lower()
                if any(bad in low for bad in ["whisper", "guard", "tts", "playai", "distil"]):
                    continue
                if vision:
                    if "vision" in low or "scout" in low or "maverick" in low:
                        valid.append(mid)
                else:
                    if ("llama" in low or "qwen" in low or "gemma" in low) and "vision" not in low:
                        valid.append(mid)
            valid.sort(key=lambda x: ("70b" in x.lower(), _extract_ver(x)), reverse=True)
            if valid:
                _model_cache[key] = {"models": valid, "ts": now}
                return valid
    except Exception as e:
        print(f"[AI] 抓取 Groq 模型清單失敗: {e}")
    return ["meta-llama/llama-4-scout-17b-16e-instruct"] if vision else ["llama-3.3-70b-versatile"]

def call_ai(prompt: str, system_instruction: str = "", image_bytes: bytes = None, mime_type: str = "image/jpeg", json_mode: bool = False) -> str:
    """優先使用動態抓取的 Gemini 模型 (12秒超時)，失敗自動切換 Groq"""
    last_err = None

    # 1. 嘗試 Gemini
    if GEMINI_API_KEY:
        for model_name in get_live_gemini_models()[:2]:
            try:
                url = f"https://googleapis.com{model_name}:generateContent?key={GEMINI_API_KEY}"
                parts = [{"text": prompt}]
                if image_bytes:
                    b64_data = base64.b64encode(image_bytes).decode("utf-8")
                    parts.append({"inline_data": {"mime_type": mime_type, "data": b64_data}})
                payload = {
                    "contents": [{"role": "user", "parts": parts}],
                    "generationConfig": {"temperature": 0.3}
                }
                if system_instruction:
                    payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
                if json_mode:
                    payload["generationConfig"]["responseMimeType"] = "application/json"

                resp = requests.post(url, json=payload, timeout=12)
                if resp.status_code == 200:
                    candidates = resp.json().get("candidates", [])
                    if candidates:
                        return candidates[0]["content"]["parts"][0]["text"].strip()
                last_err = f"Gemini {model_name} HTTP {resp.status_code}"
            except Exception as e:
                last_err = f"Gemini {model_name} 錯誤: {e}"
                print(f"[AI] {last_err}")

    # 2. 備援 Groq
    if GROQ_API_KEY:
        for model_name in get_live_groq_models(vision=bool(image_bytes))[:2]:
            try:
                groq_url = "https://groq.com"
                headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
                messages = []
                if system_instruction:
                    messages.append({"role": "system", "content": system_instruction})

                if image_bytes:
                    b64_data = base64.b64encode(image_bytes).decode("utf-8")
                    messages.append({
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64_data}"}}
                        ]
                    })
                else:
                    messages.append({"role": "user", "content": prompt})

                payload = {"model": model_name, "messages": messages, "temperature": 0.3}
                if json_mode:
                    payload["response_format"] = {"type": "json_object"}

                resp = requests.post(groq_url, headers=headers, json=payload, timeout=20)
                if resp.status_code == 200:
                    return resp.json()["choices"][0]["message"]["content"].strip()
                last_err = f"Groq {model_name} HTTP {resp.status_code}"
            except Exception as e:
                last_err = f"Groq {model_name} 錯誤: {e}"
                print(f"[AI] {last_err}")

    raise RuntimeError(f"AI 服務暫時無法回應 ({last_err})")
