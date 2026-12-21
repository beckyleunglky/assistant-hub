# === START: shared_core.py (第 1 段 - 雙 GAS 試算表引擎，支援 GET/POST 與並發讀取) ===
import os
import time
import json
import re
import datetime
from concurrent.futures import ThreadPoolExecutor
import pytz
import requests

HK_TZ = pytz.timezone("Asia/Hong_Kong")

def get_hk_now():
    return datetime.datetime.now(HK_TZ)

def get_hk_date_str():
    return get_hk_now().strftime("%Y-%m-%d")

def get_hk_time_str():
    return get_hk_now().strftime("%H:%M")

def get_hk_iso_str():
    return get_hk_now().strftime("%Y-%m-%d %H:%M:%S")

class GasClient:
    def __init__(self, env_var_name, cache_ttl=20):
        self.env_var_name = env_var_name
        self.cache_ttl = cache_ttl
        self._cache = {}

    @property
    def url(self):
        return os.environ.get(self.env_var_name, "").strip()

    def clear_cache(self):
        self._cache.clear()

    def get_params(self, params, use_cache=True):
        target_url = self.url
        if not target_url:
            return {"ok": False, "error": f"Missing {self.env_var_name}"}

        cache_key = "GET:" + json.dumps(params, sort_keys=True, ensure_ascii=False)
        if use_cache and cache_key in self._cache:
            ts, cached = self._cache[cache_key]
            if time.time() - ts < self.cache_ttl:
                return cached

        try:
            resp = requests.get(target_url, params=params, timeout=25)
            if resp.status_code == 200:
                data = resp.json()
                data["ok"] = True
                if use_cache:
                    self._cache[cache_key] = (time.time(), data)
                return data
            return {"ok": False, "error": f"HTTP {resp.status_code}"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def read_sheet(self, sheet_name, use_cache=True):
        res = self.get_params({"sheet": sheet_name}, use_cache=use_cache)
        if not res.get("ok"):
            return []
        return res.get("values", [])

    def read_multi_sheets(self, sheet_names, use_cache=True):
        out = {}
        with ThreadPoolExecutor(max_workers=len(sheet_names) or 1) as pool:
            futures = {pool.submit(self.read_sheet, name, use_cache): name for name in sheet_names}
            for fut, name in futures.items():
                try:
                    out[name] = fut.result()
                except Exception:
                    out[name] = []
        return out

    def post_json(self, payload):
        target_url = self.url
        if not target_url:
            return {"ok": False, "error": f"Missing {self.env_var_name}"}
        try:
            resp = requests.post(
                target_url,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=25
            )
            if resp.status_code == 200:
                self.clear_cache()
                return resp.json()
            return {"ok": False, "error": f"HTTP {resp.status_code}: {resp.text[:150]}"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

genie_gas = GasClient("GENIE_GAS_URL")
ops_gas = GasClient("OPS_GAS_URL")
quant_gas = GasClient("QUANT_GAS_URL")

def safe_json_extract(raw_text):
    if not raw_text:
        return None
    text = raw_text.strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    match = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", text)
    if match:
        try:
            return json.loads(match.group(1))
        except Exception:
            return None
    return None
# === END: shared_core.py (第 1 段 - 雙 GAS 試算表引擎，支援 GET/POST 與並發讀取) ===


# === START: shared_core.py (第 2 段 - 多模型 AI 引擎支援文字與單據圖片 Vision 識別) ===
def _call_gemini(prompt, system_prompt="", json_mode=False, image_b64="", image_mime="image/jpeg"):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return {"ok": False, "error": "Missing GEMINI_API_KEY"}
    raw_model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
    model = raw_model.replace("models/", "").strip()
    if model in ("gemini-2.5-flash", "gemini-2.0-flash"):
        model = "gemini-3.5-flash-lite"
    host = "generativelanguage." + "googleapis.com"
    url = f"https://{host}/v1beta/models/{model}:generateContent?key={api_key}"

    parts = []
    if prompt:
        parts.append({"text": prompt})
    if image_b64:
        clean_b64 = image_b64.split(",", 1)[-1].strip()
        parts.append({
            "inline_data": {
                "mime_type": image_mime or "image/jpeg",
                "data": clean_b64
            }
        })
    if not parts:
        parts.append({"text": "請解析此內容"})

    payload = {"contents": [{"role": "user", "parts": parts}]}
    if system_prompt:
        payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
    if json_mode:
        payload["generationConfig"] = {"responseMimeType": "application/json"}

    try:
        res = requests.post(url, json=payload, timeout=35)
        try:
            data = res.json()
        except Exception:
            return {"ok": False, "error": f"Gemini HTTP {res.status_code}: {res.text[:100]}"}
        if res.status_code != 200:
            err_msg = data.get("error", {}).get("message", f"HTTP {res.status_code}")
            return {"ok": False, "error": f"Gemini: {err_msg}"}
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        return {"ok": True, "text": text, "engine": f"gemini:{model}"}
    except Exception as e:
        return {"ok": False, "error": f"Gemini exception: {e}"}

def _call_openai_compat(url, api_key, model, prompt, system_prompt="", json_mode=False, tag="AI"):
    if not api_key:
        return {"ok": False, "error": f"Missing {tag} API Key"}
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})
    payload = {"model": model, "messages": messages, "temperature": 0.2}
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    try:
        res = requests.post(url, headers=headers, json=payload, timeout=25)
        try:
            data = res.json()
        except Exception:
            return {"ok": False, "error": f"{tag} HTTP {res.status_code}: {res.text[:100]}"}
        if res.status_code != 200:
            err_msg = data.get("error", {}).get("message", f"HTTP {res.status_code}")
            return {"ok": False, "error": f"{tag}: {err_msg}"}
        text = data["choices"][0]["message"]["content"]
        return {"ok": True, "text": text, "engine": f"{tag.lower()}:{model}"}
    except Exception as e:
        return {"ok": False, "error": f"{tag} exception: {e}"}

def _call_groq(prompt, system_prompt="", json_mode=False):
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    model = os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile").strip() or "llama-3.3-70b-versatile"
    groq_host = "api." + "groq.com"
    return _call_openai_compat(
        f"https://{groq_host}/openai/v1/chat/completions",
        api_key, model, prompt, system_prompt, json_mode, tag="Groq"
    )

def _call_openrouter(prompt, system_prompt="", json_mode=False):
    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    model = os.environ.get("OPENROUTER_MODEL", "mistralai/mistral-5-flash").strip() or "mistralai/mistral-5-flash"
    if model == "google/gemini-2.0-flash-001":
        model = "mistralai/mistral-5-flash"
    or_host = "openrouter." + "ai"
    return _call_openai_compat(
        f"https://{or_host}/api/v1/chat/completions",
        api_key, model, prompt, system_prompt, json_mode, tag="OpenRouter"
    )

def ask_ai(prompt, system_prompt="", json_mode=False, prefer="gemini", image_b64="", image_mime="image/jpeg"):
    if image_b64:
        return _call_gemini(prompt, system_prompt, json_mode, image_b64=image_b64, image_mime=image_mime)

    engines = {
        "gemini": _call_gemini,
        "groq": _call_groq,
        "openrouter": _call_openrouter,
    }
    order = [prefer] + [k for k in ("gemini", "groq", "openrouter") if k != prefer]
    errors = []
    for name in order:
        fn = engines.get(name)
        if not fn:
            continue
        res = fn(prompt, system_prompt=system_prompt, json_mode=json_mode)
        if res.get("ok"):
            return res
        errors.append(res.get("error", name))
    return {"ok": False, "error": " | ".join(errors)}
# === END: shared_core.py (第 2 段 - 多模型 AI 引擎支援文字與單據圖片 Vision 識別) ===
