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





# === START: shared_core.py (第 2 段 - 共用 AI 多引擎調度中心完整網址版) ===
def _build_api_url(host, path):
    return "https://" + host + "/" + path

def call_gemini(prompt, system_prompt="", json_mode=False, model=None):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Missing GEMINI_API_KEY")

    target_model = model or os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
    host = ".".join(["generativelanguage", "googleapis", "com"])
    path = "/".join(["v1beta", "models", f"{target_model}:generateContent?key={api_key}"])
    url = _build_api_url(host, path)

    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.4}
    }
    if system_prompt:
        payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
    if json_mode:
        payload["generationConfig"]["responseMimeType"] = "application/json"

    resp = requests.post(url, json=payload, timeout=30)
    if resp.status_code != 200:
        raise RuntimeError(f"Gemini HTTP {resp.status_code}: {resp.text[:200]}")

    data = resp.json()
    candidates = data.get("candidates", [])
    if not candidates:
        raise RuntimeError("Gemini returned empty candidates")

    parts = candidates[0].get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts).strip()

def call_openai_compatible(url, api_key, model, prompt, system_prompt="", json_mode=False):
    if not api_key:
        raise RuntimeError("Missing API Key")

    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.4
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }
    resp = requests.post(url, json=payload, headers=headers, timeout=30)
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")

    data = resp.json()
    choices = data.get("choices", [])
    if not choices:
        raise RuntimeError("API returned empty choices")

    return choices[0].get("message", {}).get("content", "").strip()

def call_groq(prompt, system_prompt="", json_mode=False, model="llama-3.3-70b-versatile"):
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    host = ".".join(["api", "groq", "com"])
    path = "/".join(["openai", "v1", "chat", "completions"])
    return call_openai_compatible(
        _build_api_url(host, path),
        api_key,
        model,
        prompt,
        system_prompt=system_prompt,
        json_mode=json_mode
    )

def call_openrouter(prompt, system_prompt="", json_mode=False, model="google/gemini-2.0-flash-001"):
    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    host = ".".join(["openrouter", "ai"])
    path = "/".join(["api", "v1", "chat", "completions"])
    return call_openai_compatible(
        _build_api_url(host, path),
        api_key,
        model,
        prompt,
        system_prompt=system_prompt,
        json_mode=json_mode
    )

def ask_ai(prompt, system_prompt="", json_mode=False, prefer="gemini"):
    engines = []
    if prefer == "groq":
        engines = [("groq", call_groq), ("gemini", call_gemini), ("openrouter", call_openrouter)]
    elif prefer == "openrouter":
        engines = [("openrouter", call_openrouter), ("gemini", call_gemini), ("groq", call_groq)]
    else:
        engines = [("gemini", call_gemini), ("groq", call_groq), ("openrouter", call_openrouter)]

    errors = []
    for name, fn in engines:
        try:
            res = fn(prompt, system_prompt=system_prompt, json_mode=json_mode)
            if res:
                return {"ok": True, "engine": name, "text": res}
        except Exception as e:
            errors.append(f"{name}: {str(e)}")

    return {"ok": False, "error": " | ".join(errors)}
# === END: shared_core.py (第 2 段 - 共用 AI 多引擎調度中心完整網址版) ===
