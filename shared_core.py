# === START: shared_core.py (第 1 段 - 雙 GAS 試算表引擎，支援 GET/POST 與並發讀取) ===
import copy
import logging
import os
import threading
import time
import json
import re
import datetime
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote
import pytz
import requests

logger = logging.getLogger(__name__)

HK_TZ = pytz.timezone("Asia/Hong_Kong")

# GasClient cache is per-process and bounded so a long-lived worker cannot
# grow it without limit; oldest entries are evicted first.
_CACHE_MAX_ENTRIES = 200
# Vision guard: cap the base64 payload (~7.5 MB decoded at this length)
# and only accept image types Gemini inline_data supports. Oversized or
# unsupported images are rejected before any provider call.
_MAX_IMAGE_B64_CHARS = 10_000_000
_ALLOWED_IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp",
                        "image/heic", "image/heif"}
# safe_json_extract input cap: AI replies are far smaller than this, and
# the balanced-bracket scan is quadratic on adversarial text.
_MAX_JSON_EXTRACT_CHARS = 200_000

def get_hk_now():
    return datetime.datetime.now(HK_TZ)

def get_hk_date_str():
    return get_hk_now().strftime("%Y-%m-%d")

def get_hk_time_str():
    return get_hk_now().strftime("%H:%M")

def get_hk_iso_str():
    return get_hk_now().strftime("%Y-%m-%d %H:%M:%S")

class GasClient:
    def __init__(self, env_var_name, cache_ttl=20, key=None, key_env_var=None):
        self.env_var_name = env_var_name
        self.cache_ttl = cache_ttl
        self.key = key
        self.key_env_var = key_env_var
        self._cache = {}
        self._cache_lock = threading.Lock()

    @property
    def url(self):
        return os.environ.get(self.env_var_name, "").strip()

    def _resolve_key(self):
        # Explicit key wins; otherwise read the named env var at call time
        # (same pattern as .url). None/empty = no key sent, i.e. the
        # original behaviour for clients constructed without a key.
        if self.key:
            return self.key
        if self.key_env_var:
            return os.environ.get(self.key_env_var, "").strip() or None
        return None

    def clear_cache(self):
        with self._cache_lock:
            self._cache.clear()

    def _prune_cache_locked(self, now):
        """Caller must hold _cache_lock. Drop expired entries, then evict
        oldest (insertion order) until within the entry cap."""
        expired = [k for k, (ts, _v) in self._cache.items()
                   if now - ts >= self.cache_ttl]
        for k in expired:
            self._cache.pop(k, None)
        while len(self._cache) > _CACHE_MAX_ENTRIES:
            oldest = next(iter(self._cache))
            self._cache.pop(oldest, None)

    def get_params(self, params, use_cache=True):
        target_url = self.url
        if not target_url:
            return {"ok": False, "error": f"Missing {self.env_var_name}"}

        # Cache key is built from the caller's params only (never the
        # secret key); the request itself gets a copy with the key added,
        # so the caller's dict is not mutated.
        try:
            cache_key = "GET:" + json.dumps(params, sort_keys=True, ensure_ascii=False)
        except (TypeError, ValueError):
            cache_key = "GET:" + repr(params)
        if use_cache:
            cached = None
            with self._cache_lock:
                entry = self._cache.get(cache_key)
                if entry is not None:
                    ts, value = entry
                    # Monotonic clock: TTL is immune to wall-clock jumps.
                    if time.monotonic() - ts < self.cache_ttl:
                        cached = value
                    else:
                        self._cache.pop(cache_key, None)
            if cached is not None:
                # Deepcopy outside the lock; the cached object is never
                # mutated after storing, and callers get their own copy
                # so they cannot pollute the cache.
                return copy.deepcopy(cached)

        effective_params = dict(params) if isinstance(params, dict) else params
        resolved_key = self._resolve_key()
        if resolved_key and isinstance(effective_params, dict):
            effective_params["key"] = resolved_key

        try:
            resp = requests.get(target_url, params=effective_params, timeout=25)
            if resp.status_code != 200:
                # Generic message only: never echo resp.text, the URL or
                # the key to callers. Detail stays server-side, redacted.
                logger.warning("GAS GET failed env=%s status=%s",
                               self.env_var_name, resp.status_code)
                return {"ok": False, "error": f"GAS HTTP {resp.status_code}"}
            try:
                data = resp.json()
            except Exception:
                logger.warning("GAS GET non-JSON response env=%s",
                               self.env_var_name)
                return {"ok": False, "error": "GAS response not JSON"}
            if isinstance(data, list):
                data = {"ok": True, "rows": data}
            elif isinstance(data, dict):
                # Respect an explicit ok (in particular ok=False from
                # GAS); only default it when GAS did not send one.
                if "ok" not in data:
                    data["ok"] = True
            else:
                return {"ok": False, "error": f"Unexpected GAS response type: {type(data).__name__}"}
            if use_cache and data.get("ok"):
                # Deepcopy before taking the lock; the returned object
                # stays caller-owned.
                stored = copy.deepcopy(data)
                now = time.monotonic()
                with self._cache_lock:
                    self._cache.pop(cache_key, None)  # refresh eviction order
                    self._cache[cache_key] = (now, stored)
                    self._prune_cache_locked(now)
            return data
        except Exception as e:
            # str(e) can embed the full URL incl. ?key=...; log only the
            # exception type server-side and return a generic message.
            logger.warning("GAS GET exception env=%s type=%s",
                           self.env_var_name, type(e).__name__)
            return {"ok": False, "error": "GAS request failed"}

    def read_sheet_result(self, sheet_name, use_cache=True):
        """Like read_sheet, but distinguishes a failed read from an empty
        sheet: {"ok": True, "rows": [...], "error": None} on success
        (rows may legitimately be []), {"ok": False, "rows": [],
        "error": ...} on failure."""
        res = self.get_params({"sheet": sheet_name}, use_cache=use_cache)
        if not isinstance(res, dict) or not res.get("ok"):
            error = res.get("error") if isinstance(res, dict) else None
            return {"ok": False, "rows": [], "error": error or "Unknown GAS error"}
        if "values" in res:
            rows = res.get("values")
        elif "rows" in res:
            rows = res.get("rows")
        else:
            rows = []
        if rows is None:
            rows = []
        if not isinstance(rows, list):
            return {"ok": False, "rows": [], "error": "Unexpected sheet payload: values/rows is not a list"}
        return {"ok": True, "rows": rows, "error": None}

    def read_sheet(self, sheet_name, use_cache=True):
        result = self.read_sheet_result(sheet_name, use_cache=use_cache)
        if not result.get("ok"):
            return []
        return result.get("rows", [])

    def read_multi_sheets_result(self, sheet_names, use_cache=True):
        """Parallel read keeping per-sheet success/failure:
        {name: {"ok": bool, "rows": [...], "error": str|None}}.
        Duplicate names are read once; workers are capped at 6 so a long
        sheet list cannot fan out unbounded requests to GAS."""
        names = list(dict.fromkeys(sheet_names or []))
        if not names:
            return {}
        out = {}
        with ThreadPoolExecutor(max_workers=min(6, len(names))) as pool:
            futures = {pool.submit(self.read_sheet_result, name, use_cache): name
                       for name in names}
            for fut, name in futures.items():
                try:
                    out[name] = fut.result()
                except Exception as e:
                    logger.warning("GAS multi-read exception env=%s type=%s",
                                   self.env_var_name, type(e).__name__)
                    out[name] = {"ok": False, "rows": [],
                                 "error": "GAS request failed"}
        return out

    def read_multi_sheets(self, sheet_names, use_cache=True):
        # Behaviour unchanged: {name: rows}, [] for a failed sheet.
        results = self.read_multi_sheets_result(sheet_names, use_cache=use_cache)
        return {name: (res.get("rows", []) if res.get("ok") else [])
                for name, res in results.items()}

    def post_json(self, payload):
        target_url = self.url
        if not target_url:
            return {"ok": False, "error": f"Missing {self.env_var_name}"}
        effective_payload = payload
        resolved_key = self._resolve_key()
        if resolved_key and isinstance(payload, dict):
            effective_payload = dict(payload)
            effective_payload["key"] = resolved_key
        try:
            resp = requests.post(
                target_url,
                json=effective_payload,
                headers={"Content-Type": "application/json"},
                timeout=25
            )
            # Clear the cache on every completed POST attempt, not only
            # on ok JSON: if the write may have landed (non-JSON 200,
            # HTTP error after GAS processed it), serving pre-write
            # cached rows is the worse failure. Clearing only costs a
            # refetch.
            self.clear_cache()
            if resp.status_code != 200:
                logger.warning("GAS POST failed env=%s status=%s",
                               self.env_var_name, resp.status_code)
                return {"ok": False, "error": f"GAS HTTP {resp.status_code}"}
            try:
                return resp.json()
            except Exception:
                # GAS answered 200 but not JSON (e.g. an HTML error
                # page): the write may or may not have happened, so
                # flag outcome_unknown instead of a plain failure that
                # invites a blind retry / duplicate write.
                logger.warning("GAS POST non-JSON 200 response env=%s",
                               self.env_var_name)
                return {"ok": False, "error": "GAS response not JSON",
                        "outcome_unknown": True}
        except Exception as e:
            # As above, the write may have landed before a timeout;
            # clear cache and flag it. str(e) may embed URL/key, so
            # only the exception type is logged.
            self.clear_cache()
            logger.warning("GAS POST exception env=%s type=%s",
                           self.env_var_name, type(e).__name__)
            return {"ok": False, "error": "GAS request failed",
                    "outcome_unknown": True}

genie_gas = GasClient("GENIE_GAS_URL")
ops_gas = GasClient("OPS_GAS_URL")
quant_gas = GasClient("QUANT_GAS_URL")

def _strip_trailing_commas(text):
    """Remove commas immediately before } or ], respecting JSON strings."""
    out = []
    in_string = False
    escaped = False
    n = len(text)
    for i, ch in enumerate(text):
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            continue
        if ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "}]":
                continue  # trailing comma: drop it
        out.append(ch)
    return "".join(out)

def _try_json_loads(text):
    try:
        return True, json.loads(text)
    except Exception:
        pass
    try:
        return True, json.loads(_strip_trailing_commas(text))
    except Exception:
        return False, None

def _extract_balanced(text, start):
    """Return the balanced {...} / [...] substring starting at text[start],
    respecting JSON strings and escapes, or None if it never balances
    (or mismatches) before the end of the text."""
    closers = {"{": "}", "[": "]"}
    stack = []
    in_string = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in closers:
            stack.append(closers[ch])
        elif ch in "}]":
            if not stack or stack[-1] != ch:
                return None
            stack.pop()
            if not stack:
                return text[start:i + 1]
    return None

def safe_json_extract(raw_text):
    # Already-parsed structures pass through; other non-strings are not
    # JSON text and yield None instead of raising.
    if isinstance(raw_text, (dict, list)):
        return raw_text
    if not isinstance(raw_text, str):
        return None
    if len(raw_text) > _MAX_JSON_EXTRACT_CHARS:
        # Oversized input: return None (the existing "no JSON found"
        # result callers already handle) rather than truncating, which
        # could silently parse a partial structure.
        logger.warning("safe_json_extract input too large: %d chars",
                       len(raw_text))
        return None
    text = raw_text.strip()
    if not text:
        return None
    ok, value = _try_json_loads(text)
    if ok:
        return value
    # Scan each { / [ as a candidate start (covers code fences and
    # surrounding prose, and skips bracketed prose before the real JSON).
    for i, ch in enumerate(text):
        if ch not in "{[":
            continue
        candidate = _extract_balanced(text, i)
        if candidate is None:
            continue
        ok, value = _try_json_loads(candidate)
        if ok:
            return value
    return None
# === END: shared_core.py (第 1 段 - 雙 GAS 試算表引擎，支援 GET/POST 與並發讀取) ===


# === START: shared_core.py (第 2 段 - 多模型 AI 引擎支援文字與單據圖片 Vision 識別) ===
def _extract_error_message(data, fallback):
    """Pull a message out of a provider error payload whose "error" field
    may be a dict, a plain string, or something else entirely."""
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            message = err.get("message")
            if message:
                return str(message)
            return str(err) if err else fallback
        if isinstance(err, str) and err:
            return err
        if err is not None:
            return str(err)
        message = data.get("message")
        if message:
            return str(message)
    return fallback

def _is_retryable_status(status_code):
    return status_code == 429 or (isinstance(status_code, int) and status_code >= 500)

def _validate_image_input(image_b64, image_mime):
    """Return an error dict if the vision input is oversized or an
    unsupported type, else None. Only rejects; valid input is untouched
    (image/jpg is normalised to image/jpeg by the caller)."""
    if not image_b64:
        return None
    if not isinstance(image_b64, str) or len(image_b64) > _MAX_IMAGE_B64_CHARS:
        return {"ok": False, "error": "Image too large",
                "status_code": 400, "retryable": False}
    mime = (image_mime or "image/jpeg").strip().lower()
    if mime == "image/jpg":
        mime = "image/jpeg"
    if mime not in _ALLOWED_IMAGE_MIMES:
        return {"ok": False, "error": f"Unsupported image type: {mime}",
                "status_code": 400, "retryable": False}
    return None

def _call_gemini(prompt, system_prompt="", json_mode=False, image_b64="", image_mime="image/jpeg",
                 timeout=35, temperature=None, max_tokens=None):
    image_error = _validate_image_input(image_b64, image_mime)
    if image_error is not None:
        return image_error
    if (image_mime or "").strip().lower() == "image/jpg":
        image_mime = "image/jpeg"
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return {"ok": False, "error": "Missing GEMINI_API_KEY", "status_code": None,
                "retryable": False, "missing_key": True}
    raw_model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
    model = raw_model.replace("models/", "").strip()
    if model in ("gemini-2.5-flash", "gemini-2.0-flash"):
        logger.warning("GEMINI_MODEL %r remapped to %r",
                       model, "gemini-3.5-flash-lite")
        model = "gemini-3.5-flash-lite"
    host = "generativelanguage." + "googleapis.com"
    # API key goes in the x-goog-api-key header, never in the URL query.
    # Model is quoted as a single path segment so an env value containing
    # "/" or other reserved characters cannot alter the URL path.
    url = f"https://{host}/v1beta/models/{quote(model, safe='')}:generateContent"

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
    generation_config = {}
    if json_mode:
        generation_config["responseMimeType"] = "application/json"
    if temperature is not None:
        generation_config["temperature"] = temperature
    if max_tokens is not None:
        generation_config["maxOutputTokens"] = max_tokens
    if generation_config:
        payload["generationConfig"] = generation_config

    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    try:
        res = requests.post(url, headers=headers, json=payload, timeout=timeout)
        try:
            data = res.json()
        except Exception:
            return {"ok": False, "error": f"Gemini HTTP {res.status_code}: {res.text[:100]}",
                    "status_code": res.status_code,
                    "retryable": _is_retryable_status(res.status_code)}
        if res.status_code != 200:
            err_msg = _extract_error_message(data, f"HTTP {res.status_code}")
            return {"ok": False, "error": f"Gemini: {err_msg}",
                    "status_code": res.status_code,
                    "retryable": _is_retryable_status(res.status_code)}
        if not isinstance(data, dict):
            return {"ok": False, "error": "Gemini: unexpected response shape",
                    "status_code": res.status_code, "retryable": False}
        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            feedback = data.get("promptFeedback")
            reason = feedback.get("blockReason") if isinstance(feedback, dict) else None
            detail = f" ({reason})" if reason else ""
            return {"ok": False, "error": f"Gemini: no candidates in response{detail}",
                    "status_code": res.status_code, "retryable": False}
        candidate = candidates[0]
        if not isinstance(candidate, dict):
            return {"ok": False, "error": "Gemini: unexpected candidate shape",
                    "status_code": res.status_code, "retryable": False}
        content = candidate.get("content")
        if isinstance(content, str):
            return {"ok": True, "text": content, "engine": f"gemini:{model}"}
        if isinstance(content, list):
            resp_parts = content
        elif isinstance(content, dict):
            resp_parts = content.get("parts")
        else:
            resp_parts = None
        if isinstance(resp_parts, dict):
            resp_parts = [resp_parts]
        elif isinstance(resp_parts, str):
            resp_parts = [{"text": resp_parts}]
        texts = []
        if isinstance(resp_parts, list):
            for part in resp_parts:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    texts.append(part["text"])
                elif isinstance(part, str):
                    texts.append(part)
        if not texts:
            finish = candidate.get("finishReason")
            detail = f" (finishReason: {finish})" if finish else ""
            return {"ok": False, "error": f"Gemini: no text in response{detail}",
                    "status_code": res.status_code, "retryable": False}
        return {"ok": True, "text": "".join(texts), "engine": f"gemini:{model}"}
    except Exception as e:
        return {"ok": False, "error": f"Gemini exception: {e}", "status_code": None,
                "retryable": True}

def _call_openai_compat(url, api_key, model, prompt, system_prompt="", json_mode=False, tag="AI",
                        timeout=25, temperature=None, max_tokens=None):
    if not api_key:
        return {"ok": False, "error": f"Missing {tag} API Key", "status_code": None,
                "retryable": False, "missing_key": True}
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})
    # temperature=None keeps the historical 0.2 default; an explicit
    # value (including 0) overrides it. max_tokens only when provided.
    payload = {"model": model, "messages": messages,
               "temperature": 0.2 if temperature is None else temperature}
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    try:
        res = requests.post(url, headers=headers, json=payload, timeout=timeout)
        try:
            data = res.json()
        except Exception:
            return {"ok": False, "error": f"{tag} HTTP {res.status_code}: {res.text[:100]}",
                    "status_code": res.status_code,
                    "retryable": _is_retryable_status(res.status_code)}
        if res.status_code != 200:
            err_msg = _extract_error_message(data, f"HTTP {res.status_code}")
            return {"ok": False, "error": f"{tag}: {err_msg}",
                    "status_code": res.status_code,
                    "retryable": _is_retryable_status(res.status_code)}
        if not isinstance(data, dict):
            return {"ok": False, "error": f"{tag}: unexpected response shape",
                    "status_code": res.status_code, "retryable": False}
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            return {"ok": False, "error": f"{tag}: no choices in response",
                    "status_code": res.status_code, "retryable": False}
        choice = choices[0]
        if not isinstance(choice, dict):
            return {"ok": False, "error": f"{tag}: unexpected choice shape",
                    "status_code": res.status_code, "retryable": False}
        message = choice.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            texts = []
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    texts.append(part["text"])
                elif isinstance(part, str):
                    texts.append(part)
            content = "".join(texts) if texts else None
        if not isinstance(content, str):
            return {"ok": False, "error": f"{tag}: no text in response",
                    "status_code": res.status_code, "retryable": False}
        return {"ok": True, "text": content, "engine": f"{tag.lower()}:{model}"}
    except Exception as e:
        return {"ok": False, "error": f"{tag} exception: {e}", "status_code": None,
                "retryable": True}

def _call_groq(prompt, system_prompt="", json_mode=False,
               timeout=25, temperature=None, max_tokens=None):
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    model = os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile").strip() or "llama-3.3-70b-versatile"
    groq_host = "api." + "groq.com"
    return _call_openai_compat(
        f"https://{groq_host}/openai/v1/chat/completions",
        api_key, model, prompt, system_prompt, json_mode, tag="Groq",
        timeout=timeout, temperature=temperature, max_tokens=max_tokens
    )

def _call_openrouter(prompt, system_prompt="", json_mode=False,
                     timeout=25, temperature=None, max_tokens=None):
    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    model = os.environ.get("OPENROUTER_MODEL", "mistralai/mistral-5-flash").strip() or "mistralai/mistral-5-flash"
    if model == "google/gemini-2.0-flash-001":
        logger.warning("OPENROUTER_MODEL %r remapped to %r",
                       model, "mistralai/mistral-5-flash")
        model = "mistralai/mistral-5-flash"
    or_host = "openrouter." + "ai"
    return _call_openai_compat(
        f"https://{or_host}/api/v1/chat/completions",
        api_key, model, prompt, system_prompt, json_mode, tag="OpenRouter",
        timeout=timeout, temperature=temperature, max_tokens=max_tokens
    )

def ask_ai(prompt, system_prompt="", json_mode=False, prefer="gemini", image_b64="", image_mime="image/jpeg",
           temperature=None, max_tokens=None, deadline=60, retry_backoff=True,
           fallback_on_client_error=False):
    # deadline is an overall seconds budget across providers/retries
    # (default 60, so attempts cannot stack to 35+25+25=85s).
    # deadline=None or 0 disables it, restoring the old stacking.
    budget = deadline if (deadline is not None and deadline > 0) else None
    started = time.monotonic()

    def remaining():
        if budget is None:
            return None
        return budget - (time.monotonic() - started)

    engines = {
        "gemini": (_call_gemini, 35),
        "groq": (_call_groq, 25),
        "openrouter": (_call_openrouter, 25),
    }

    def attempt(name):
        """Call one provider, retrying transient failures (429/5xx/
        network) up to 2 times with 1s/2s backoff, all within budget."""
        fn, default_timeout = engines[name]
        max_attempts = 3 if retry_backoff else 1
        res = None
        for attempt_index in range(max_attempts):
            left = remaining()
            if left is not None and left <= 0:
                return {"ok": False, "error": f"Deadline exceeded before {name} attempt",
                        "status_code": None, "retryable": False,
                        "deadline_exceeded": True}
            timeout = default_timeout if left is None else min(default_timeout, left)
            kwargs = {"system_prompt": system_prompt, "json_mode": json_mode,
                      "timeout": timeout, "temperature": temperature,
                      "max_tokens": max_tokens}
            if name == "gemini":
                kwargs["image_b64"] = image_b64
                kwargs["image_mime"] = image_mime
            res = fn(prompt, **kwargs)
            if not isinstance(res, dict):
                res = {"ok": False, "error": f"{name}: unexpected result",
                       "status_code": None, "retryable": False}
            if res.get("ok"):
                return res
            status_code = res.get("status_code")
            retryable = res.get("retryable")
            if retryable is None:
                retryable = _is_retryable_status(status_code) or (
                    status_code is None and not res.get("missing_key"))
            if not retryable or attempt_index >= max_attempts - 1:
                return res
            backoff = (1, 2)[attempt_index]
            left = remaining()
            if left is not None and left <= backoff:
                # No room to sleep and still make another attempt.
                return res
            time.sleep(backoff)
        return res

    if image_b64:
        # Vision stays Gemini-only, but honours temperature/max_tokens/
        # deadline/retry like the text path.
        return attempt("gemini")

    order = [prefer] + [k for k in ("gemini", "groq", "openrouter") if k != prefer]
    errors = []
    last_status_code = None
    for name in order:
        if name not in engines:
            continue
        res = attempt(name)
        if res.get("ok"):
            return res
        errors.append(res.get("error", name))
        last_status_code = res.get("status_code")
        if res.get("deadline_exceeded"):
            break
        if res.get("missing_key") or (
                last_status_code is None
                and str(res.get("error", "")).startswith("Missing ")):
            continue  # no key for this provider: skip to the next one
        if last_status_code in (400, 422) and not fallback_on_client_error:
            # Parameter error: the next provider would likely reject the
            # same request, so return immediately instead of falling through.
            return {"ok": False, "error": " | ".join(errors),
                    "status_code": last_status_code, "retryable": False}
        left = remaining()
        if left is not None and left <= 0:
            break
    return {"ok": False, "error": " | ".join(errors), "status_code": last_status_code}
# === END: shared_core.py (第 2 段 - 多模型 AI 引擎支援文字與單據圖片 Vision 識別) ===
