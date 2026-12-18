# === [CORE_DB 1/1] START ===
# 【功能備註】Genie與Ops共用gspread直連引擎、20秒TTL快取、並行預載與Sheet ID自動分流
import os
import re
import json
import time
import threading
from concurrent.futures import ThreadPoolExecutor
import gspread
from google.oauth2.service_account import Credentials

SCOPES = [
    "https://googleapis.com",
    "https://googleapis.com"
]

CACHE_TTL = 20.0
_CACHE_LOCK = threading.Lock()
_SHEET_CACHE = {}
_GC_CLIENT = None

def safe_float(val, default=0.0):
    if val is None:
        return default
    s = re.sub(r"[^0-9.\-]", "", str(val).strip())
    if not s or s in ("-", ".", "-."):
        return default
    try:
        return float(s)
    except Exception:
        return default

def col_val(row, idx):
    return str(row[idx]).strip() if len(row) > idx else ""

def _cache_key(system_name, sheet_name):
    return f"{str(system_name).strip().upper()}:{str(sheet_name).strip().lower()}"

def invalidate_sheet_cache(sheet_name=None, system_name=None):
    with _CACHE_LOCK:
        if sheet_name is None and system_name is None:
            _SHEET_CACHE.clear()
        elif sheet_name is None and system_name:
            prefix = f"{str(system_name).strip().upper()}:"
            for k in [k for k in _SHEET_CACHE if k.startswith(prefix)]:
                _SHEET_CACHE.pop(k, None)
        elif system_name:
            _SHEET_CACHE.pop(_cache_key(system_name, sheet_name), None)
        else:
            suffix = f":{str(sheet_name).strip().lower()}"
            for k in [k for k in _SHEET_CACHE if k.endswith(suffix)]:
                _SHEET_CACHE.pop(k, None)

def get_gspread_client():
    global _GC_CLIENT
    if _GC_CLIENT is not None:
        return _GC_CLIENT
    raw = os.environ.get("GOOGLE_CREDENTIALS_JSON", "").strip()
    if not raw:
        raise RuntimeError("Missing GOOGLE_CREDENTIALS_JSON")
    creds = Credentials.from_service_account_info(json.loads(raw), scopes=SCOPES)
    _GC_CLIENT = gspread.authorize(creds)
    return _GC_CLIENT

class DirectWorksheet:
    def __init__(self, system_name, ws, rows=None):
        self.system_name = system_name.upper()
        self._ws = ws
        self.title = ws.title
        self._rows = rows

    def get_all_values(self):
        if self._rows is not None:
            return self._rows
        ck = _cache_key(self.system_name, self.title)
        now = time.monotonic()
        with _CACHE_LOCK:
            cached = _SHEET_CACHE.get(ck)
            if cached and (now - cached[0]) < CACHE_TTL:
                self._rows = [list(r) for r in cached[1]]
                return self._rows
        vals = self._ws.get_all_values() or []
        with _CACHE_LOCK:
            _SHEET_CACHE[ck] = (time.monotonic(), [list(r) for r in vals])
        self._rows = [list(r) for r in vals]
        return self._rows

    def append_row(self, row, value_input_option="USER_ENTERED"):
        self._ws.append_row(row, value_input_option=value_input_option)
        if self._rows is not None:
            self._rows.append(list(row))
        invalidate_sheet_cache(self.title, self.system_name)

    def update_cell(self, r_idx, c_idx, val):
        self._ws.update_cell(r_idx, c_idx, val)
        if self._rows is not None:
            while len(self._rows) < r_idx:
                self._rows.append([])
            while len(self._rows[r_idx - 1]) < c_idx:
                self._rows[r_idx - 1].append("")
            self._rows[r_idx - 1][c_idx - 1] = val
        invalidate_sheet_cache(self.title, self.system_name)

    def update_row(self, r_idx, new_row, value_input_option="USER_ENTERED"):
        end_col = gspread.utils.rowcol_to_a1(r_idx, max(len(new_row), 1))
        self._ws.update(f"A{r_idx}:{end_col}", [new_row], value_input_option=value_input_option)
        if self._rows is not None and len(self._rows) >= r_idx:
            self._rows[r_idx - 1] = list(new_row)
        invalidate_sheet_cache(self.title, self.system_name)

    def delete_rows(self, r_idx):
        self._ws.delete_rows(r_idx)
        if self._rows is not None and len(self._rows) >= r_idx:
            self._rows.pop(r_idx - 1)
        invalidate_sheet_cache(self.title, self.system_name)

class DirectSpreadsheet:
    def __init__(self, system_name):
        self.system_name = system_name.strip().upper()
        gc = get_gspread_client()
        env_key = f"{self.system_name}_SHEET_ID"
        sheet_id = os.environ.get(env_key, "").strip() or os.environ.get("GOOGLE_SHEET_ID", "").strip()
        if not sheet_id:
            raise RuntimeError(f"Missing {env_key}")
        self._sh = gc.open_by_key(sheet_id)
        self._ws_map = None
        self._sheets = {}

    def _load_ws_index(self):
        if self._ws_map is None:
            self._ws_map = {ws.title.strip().lower(): ws for ws in self._sh.worksheets()}

    def get_or_init(self, name):
        key = str(name).strip().lower()
        if key in self._sheets:
            return self._sheets[key]
        self._load_ws_index()
        ws = self._ws_map.get(key)
        if not ws:
            return None
        dws = DirectWorksheet(self.system_name, ws)
        dws.get_all_values()
        self._sheets[key] = dws
        return dws

    def preload(self, names):
        self._load_ws_index()
        missing = []
        for n in names:
            if not n:
                continue
            k = str(n).strip().lower()
            if k not in self._sheets and k in self._ws_map:
                missing.append(k)
        if not missing:
            return
        def _fetch_one(k):
            dws = DirectWorksheet(self.system_name, self._ws_map[k])
            dws.get_all_values()
            return k, dws
        with ThreadPoolExecutor(max_workers=6) as ex:
            for k, dws in ex.map(_fetch_one, missing):
                self._sheets[k] = dws

    def add_worksheet(self, title, rows=1000, cols=8):
        self._load_ws_index()
        k = str(title).strip().lower()
        if k in self._ws_map:
            return self.get_or_init(title)
        ws = self._sh.add_worksheet(title=title, rows=rows, cols=cols)
        self._ws_map[k] = ws
        dws = DirectWorksheet(self.system_name, ws, [])
        self._sheets[k] = dws
        return dws

def get_sheet(system_name="GENIE"):
    return DirectSpreadsheet(system_name)

def get_ws_ci(sh, name):
    return sh.get_or_init(name)
# === [CORE_DB 1/1] END ===
