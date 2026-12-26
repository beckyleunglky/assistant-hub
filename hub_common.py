# hub_common.py — shared safety helpers for Genie / Ops / Quant.
# PIN guard (fail-closed + rate limit), record IDs, delete validation,
# GAS result checks, error sanitising, and the JS escaping snippet that
# every embedded frontend should include before using innerHTML.
import hmac
import math
import os
import threading
import time
import uuid
from decimal import Decimal, InvalidOperation

# ---------------------------------------------------------------- PIN guard
class PinGuard:
    """Fail-closed PIN check with per-IP lockout.

    - PIN env unset/empty -> (False, 503) so a misconfigured deploy never
      exposes data APIs.
    - PIN accepted from X-App-Pin header or JSON body "pin" only.
      Query-string PIN is deliberately NOT accepted (logs/history leak).
    - Constant-time compare; 5 failures lock the IP for 60s.
    """

    def __init__(self, env_var, max_failures=5, lock_seconds=60):
        self.env_var = env_var
        self.max_failures = max_failures
        self.lock_seconds = lock_seconds
        self._failures = {}
        self._lock = threading.Lock()

    def _client_ip(self, req):
        # Behind Render's proxy remote_addr is the proxy; first XFF hop is
        # the real client. Direct deployments simply have no XFF.
        xff = req.headers.get("X-Forwarded-For", "")
        if xff:
            return xff.split(",")[0].strip()
        return req.remote_addr or "unknown"

    def check(self, req):
        """Return (ok, http_status, error_message)."""
        expected = os.environ.get(self.env_var, "").strip()
        if not expected:
            return False, 503, "PIN 未設定，系統暫停開放"
        ip = self._client_ip(req)
        now = time.monotonic()
        with self._lock:
            rec = self._failures.get(ip)
            if rec and rec[1] > now:
                return False, 429, "嘗試次數過多，請稍後再試"
        provided = req.headers.get("X-App-Pin", "").strip()
        if not provided and getattr(req, "is_json", False):
            body = req.get_json(silent=True) or {}
            if isinstance(body, dict):
                provided = str(body.get("pin", "")).strip()
        if provided and hmac.compare_digest(provided, expected):
            with self._lock:
                self._failures.pop(ip, None)
            return True, 200, None
        with self._lock:
            count, _until = self._failures.get(ip, (0, 0))
            count += 1
            until = now + self.lock_seconds if count >= self.max_failures else 0
            self._failures[ip] = (0 if until else count, until)
        return False, 401, "PIN 碼錯誤"


# ---------------------------------------------------------------- record IDs
def new_record_id(prefix="REC"):
    return f"{prefix}-{uuid.uuid4().hex[:12].upper()}"


ID_HEADERS = ("record_id", "Record_ID", "ID", "id", "編號")


def find_row_by_record_id(values, record_id):
    """Return 1-based row index whose any cell exactly equals record_id,
    or None. IDs are unique tokens, so scanning all cells is safe and
    tolerates the ID column living at the tail without a header yet."""
    if not record_id or not values:
        return None
    rid = str(record_id).strip()
    for idx, row in enumerate(values[1:], start=2):
        if not isinstance(row, (list, tuple)):
            continue
        for cell in row:
            if str(cell).strip() == rid:
                return idx
    return None


def row_record_id(row):
    """Best-effort: an ID-looking token in the row (PREFIX-XXXXXXXXXXXX)."""
    if not isinstance(row, (list, tuple)):
        return ""
    for cell in row:
        s = str(cell).strip()
        if len(s) >= 10 and "-" in s:
            head, _, tail = s.partition("-")
            if head.isalpha() and len(tail) >= 8 and all(c in "0123456789ABCDEFabcdef" for c in tail):
                return s
    return ""


def parse_row_ref(row_id):
    """Parse legacy 'sheet:index' row_id -> (sheet, index) or (None, None)."""
    if not row_id or ":" not in str(row_id):
        return None, None
    sheet, _, idx = str(row_id).partition(":")
    sheet = sheet.strip()
    try:
        return sheet, int(idx)
    except (TypeError, ValueError):
        return sheet, None


def validate_delete(sheet, row_index, allowed_sheets, total_rows):
    """Return error string or None. Blocks arbitrary-sheet deletes, header
    row (1), zero/negative and out-of-range rows."""
    if sheet not in allowed_sheets:
        return "不容許刪除此工作表"
    if not isinstance(row_index, int) or isinstance(row_index, bool):
        return "行號無效"
    if row_index < 2:
        return "唔可以刪除標題行"
    if total_rows is not None and row_index > total_rows:
        return "行號超出範圍"
    return None


def resolve_row_index(values, record_id=None, row_id=None):
    """ID first (stable), legacy row number as fallback. Returns
    (row_index, error)."""
    if record_id:
        idx = find_row_by_record_id(values, record_id)
        if idx:
            return idx, None
    _sheet, idx = parse_row_ref(row_id)
    if idx is None:
        return None, "紀錄不存在或已刪除"
    if values is not None and not (2 <= idx <= len(values)):
        return None, "紀錄不存在或已刪除"
    return idx, None


# ---------------------------------------------------------------- GAS helpers
def gas_ok(res):
    return isinstance(res, dict) and bool(res.get("ok"))


def sanitize_gas_error(res, fallback="資料服務暫時未能回應，請稍後再試"):
    """Never leak exception text / URLs / provider bodies to the client."""
    return fallback


def checked_result(res, fallback="儲存失敗，請稍後再試"):
    if gas_ok(res):
        return {"ok": True}
    return {"ok": False, "error": fallback}


# ---------------------------------------------------------------- numbers
def finite_decimal(value, default=None):
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        return default
    if not d.is_finite():
        return default
    return d


def finite_float(value, default=0.0):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


# ---------------------------------------------------------------- JS snippet
# Include once in each frontend before any innerHTML rendering.
ESCAPE_JS = r"""
function escapeHtml(v){return String(v==null?'':v).replace(/[&<>"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});}
function escapeAttr(v){return escapeHtml(v);}
function safeUrl(v){var s=String(v||'').trim();return /^https:\/\//i.test(s)?s:'';}
"""
