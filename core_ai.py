import os
import base64
import requests

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()

def call_ai(prompt: str, system_instruction: str = "", image_bytes: bytes = None, mime_type: str = "image/jpeg", json_mode: bool = False) -> str:
    """
    優先使用 Gemini 2.5 Flash (12秒超時)，失敗或超時自動切換至 Groq 備援
    """
    # 1. 嘗試 Gemini
    if GEMINI_API_KEY:
        try:
            url = f"https://googleapis.com{GEMINI_API_KEY}"
            parts = [{"text": prompt}]
            if image_bytes:
                b64_data = base64.b64encode(image_bytes).decode("utf-8")
                parts.append({
                    "inline_data": {
                        "mime_type": mime_type,
                        "data": b64_data
                    }
                })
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
                data = resp.json()
                candidates = data.get("candidates", [])
                if candidates:
                    return candidates[0]["content"]["parts"][0]["text"].strip()
        except Exception as e:
            print(f"[AI] Gemini 失敗，切換 Groq: {e}")

    # 2. 備援 Groq
    if GROQ_API_KEY:
        try:
            groq_url = "https://groq.com"
            headers = {
                "Authorization": f"Bearer {GROQ_API_KEY}",
                "Content-Type": "application/json"
            }
            messages = []
            if system_instruction:
                messages.append({"role": "system", "content": system_instruction})

            if image_bytes:
                model = "meta-llama/llama-4-scout-17b-16e-instruct"
                b64_data = base64.b64encode(image_bytes).decode("utf-8")
                messages.append({
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64_data}"}}
                    ]
                })
            else:
                model = "llama-3.3-70b-versatile"
                messages.append({"role": "user", "content": prompt})

            payload = {
                "model": model,
                "messages": messages,
                "temperature": 0.3
            }
            if json_mode:
                payload["response_format"] = {"type": "json_object"}

            resp = requests.post(groq_url, headers=headers, json=payload, timeout=20)
            if resp.status_code == 200:
                return resp.json()["choices"][0]["message"]["content"].strip()
            else:
                raise RuntimeError(f"Groq HTTP {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            print(f"[AI] Groq 亦失敗: {e}")
            raise RuntimeError(f"AI 服務暫時無法使用 ({e})")

    raise RuntimeError("未設定 GEMINI_API_KEY 或 GROQ_API_KEY")
