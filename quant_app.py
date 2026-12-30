# === START: quant_app.py (第 1 段 - Blueprint 初始化、GAS 金鑰驗證讀寫與 Dashboard 數據聚合 API) ===
import os
import hmac
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import requests
from flask import Blueprint, request, jsonify, Response
from hub_common import ESCAPE_JS
from quant_engine import (
    fmt_pct_str,
    load_quant_config,
    save_quant_config_item,
    ensure_default_rules,
    save_quant_rule,
    promote_rule_to_l2,
    delete_quant_rule,
    run_quant_cron,
    get_et_date_str,
    fetch_quote_and_technicals,
    latest_valuations,
)

quant_bp = Blueprint("quant_bp", __name__)

# Fail closed: no hardcoded PIN / GAS secret fallbacks. Unset env => feature disabled.
QUANT_PIN = (os.environ.get("QUANT_PIN") or os.environ.get("PIN") or "").strip()
QUANT_GAS_URL = (os.environ.get("QUANT_GAS_URL") or "").strip()
QUANT_GAS_SECRET = (os.environ.get("QUANT_GAS_SECRET") or os.environ.get("GAS_API_SECRET") or "").strip()

TICKER_RE = re.compile(r"^[A-Z0-9.\-^=]{1,15}$")
CONFIG_WHITELIST = {
    "news_lookback_hours",
    "promote_threshold",
    "news_keywords",
    "custom_prompt_note",
}
# Canonical Asset_Type values as stored in the sheet / shown in the UI.
ASSET_TYPE_MAP = {"STOCK": "STOCK", "INDEX": "index", "GOLD": "Gold"}
RULE_LAYERS = ("L1", "L2", "L3")
RULE_STATUSES = ("active", "archived")
_GAS_GENERIC_ERROR = "GAS 服務暫時無法使用，請稍後再試"


class QuantGasError(Exception):
    """Raised when a GAS read fails (missing config, HTTP/GAS error, bad JSON)."""


# Per-process in-memory PIN rate limiting (not shared across workers/replicas).
_PIN_MAX_FAILURES = 5
_PIN_LOCK_SECONDS = 60
_pin_failures = {}  # ip -> {"fails": int, "locked_until": float}
_pin_lock = threading.Lock()


def _client_ip(req):
    # Behind Render's proxy remote_addr is the proxy; first XFF hop is the
    # real client (mirrors hub_common.PinGuard). No XFF -> remote_addr.
    xff = req.headers.get("X-Forwarded-For", "")
    if xff:
        return xff.split(",")[0].strip() or "unknown"
    return req.remote_addr or "unknown"


def _pin_ip_locked(req):
    ip = _client_ip(req)
    now = time.time()
    with _pin_lock:
        entry = _pin_failures.get(ip)
        if not entry:
            return False
        if entry.get("locked_until", 0) > now:
            return True
        if entry.get("locked_until"):
            # Lock expired: reset the counter.
            _pin_failures.pop(ip, None)
        return False


def _record_pin_failure(ip):
    now = time.time()
    with _pin_lock:
        entry = _pin_failures.get(ip) or {"fails": 0, "locked_until": 0}
        if entry.get("locked_until") and entry["locked_until"] <= now:
            entry = {"fails": 0, "locked_until": 0}
        entry["fails"] = int(entry.get("fails") or 0) + 1
        if entry["fails"] >= _PIN_MAX_FAILURES:
            entry["locked_until"] = now + _PIN_LOCK_SECONDS
        _pin_failures[ip] = entry
        if len(_pin_failures) > 10000:
            for k in [k for k, v in _pin_failures.items()
                      if not v.get("locked_until") or v["locked_until"] <= now]:
                _pin_failures.pop(k, None)


def _clear_pin_failures(ip):
    with _pin_lock:
        _pin_failures.pop(ip, None)


def _check_quant_pin(req):
    if not QUANT_PIN:
        return False
    if _pin_ip_locked(req):
        return False
    # Header or JSON body only -- never the query string (URLs get logged).
    p = req.headers.get("X-App-Pin") or req.headers.get("X-Pin") or ""
    if not p and req.is_json:
        body = req.get_json(silent=True) or {}
        if isinstance(body, dict):
            p = str(body.get("pin") or "")
    supplied = str(p).strip()
    if supplied and hmac.compare_digest(supplied.encode("utf-8"), QUANT_PIN.encode("utf-8")):
        _clear_pin_failures(_client_ip(req))
        return True
    if supplied:
        _record_pin_failure(_client_ip(req))
    return False


def _server_error_response(exc):
    print(f"[quant] server error: {type(exc).__name__}: {exc}", flush=True)
    return jsonify({"ok": False, "error": "伺服器暫時無法處理，請稍後再試"}), 500


def _rule_result_response(out):
    if isinstance(out, dict) and out.get("ok"):
        return jsonify(out)
    err = str((out or {}).get("error") or "")
    if err.startswith("GAS寫入失敗"):
        return jsonify({"ok": False, "error": _GAS_GENERIC_ERROR}), 502
    # Remaining engine rule errors are controlled validation messages.
    return jsonify({"ok": False, "error": err or "操作失敗"}), 400


def _gas_error_response(exc):
    # Log detail server-side only; QuantGasError messages are sanitized
    # (no URL / secret / upstream body) by construction below.
    print(f"[quant] GAS error: {type(exc).__name__}: {exc}", flush=True)
    return jsonify({"ok": False, "error": _GAS_GENERIC_ERROR}), 502


def q_gas_get(sheet_name):
    if not QUANT_GAS_URL or not QUANT_GAS_SECRET:
        raise QuantGasError("GAS URL/secret not configured")
    try:
        r = requests.get(
            QUANT_GAS_URL,
            params={"key": QUANT_GAS_SECRET, "sheet": sheet_name},
            timeout=15
        )
        r.raise_for_status()
        j = r.json()
    except QuantGasError:
        raise
    except Exception as e:
        # Do not include str(e): request errors may embed the URL incl. key.
        raise QuantGasError(f"GAS GET failed for sheet {sheet_name!r}: {type(e).__name__}") from e
    if not isinstance(j, dict) or j.get("status") != "success":
        raise QuantGasError(f"GAS GET returned non-success status for sheet {sheet_name!r}")
    rows = j.get("rows")
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise QuantGasError(f"GAS GET returned non-list rows for sheet {sheet_name!r}")
    return rows


def q_gas_post(payload):
    if not QUANT_GAS_URL or not QUANT_GAS_SECRET:
        return {"status": "error", "message": "GAS not configured"}
    try:
        body = dict(payload)
        body["key"] = QUANT_GAS_SECRET
        r = requests.post(QUANT_GAS_URL, json=body, timeout=20)
        r.raise_for_status()
        j = r.json()
        if not isinstance(j, dict):
            return {"status": "error", "message": "GAS request failed"}
        return j
    except Exception as e:
        print(f"[quant] GAS POST failed: {type(e).__name__}", flush=True)
        return {"status": "error", "message": "GAS request failed"}


@quant_bp.route("/")
@quant_bp.route("/app")
def quant_home():
    return Response(render_quant_html(), mimetype="text/html")


@quant_bp.route("/api/auth", methods=["POST"])
def quant_auth():
    if _pin_ip_locked(request):
        return jsonify({"ok": False, "error": "嘗試次數過多，請稍後再試"}), 429
    if _check_quant_pin(request):
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "PIN 碼錯誤"}), 401


@quant_bp.route("/api/dash", methods=["GET"])
def quant_dash():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    try:
        cfg, _ = load_quant_config(q_gas_get)
        watch_rows = q_gas_get("Watchlist") or []
        watchlist = []
        tickers = []
        for w in watch_rows:
            tk = str(w.get("Ticker") or "").strip().upper()
            if tk and tk != "TICKER":
                tickers.append(tk)
                watchlist.append({
                    "row": w.get("_row"),
                    "ticker": tk,
                    "asset_type": str(w.get("Asset_Type") or "STOCK").strip(),
                    "added_date": str(w.get("Added_Date") or "").strip(),
                    "watch_id": str(w.get("Watch_ID") or "").strip()
                })

        rules = ensure_default_rules(q_gas_get, q_gas_post, tickers)
        stk_logs = q_gas_get("Stock_Logs") or []
        mkt_logs = q_gas_get("Market_Logs") or []
        cal_rows = q_gas_get("Catalyst_Calendar") or []

        def _first(r, *keys):
            for k in keys:
                if r.get(k) not in (None, ""):
                    return r.get(k)
            return ""

        def _base_price(r):
            try:
                v = float(str(_first(r, "Base_Price")).strip().lstrip("'"))
                return v if v > 0 else ""
            except (TypeError, ValueError):
                return ""

        def _norm_log(r):
            dt = str(r.get("Date") or "").strip()[:10]
            tk = str(r.get("Ticker") or r.get("Category") or "").strip().upper()
            if tk == "MARKET":
                tk = "SPY"
            elif tk == "GOLD":
                tk = "GC=F"
            return {
                "row": r.get("_row"),
                "date": dt,
                "ticker": tk,
                "pre_dir": str(r.get("Pre_Pred_Dir") or ""),
                "pre_pct": fmt_pct_str(r.get("Pre_Pred_Pct")),
                "pre_analysis": str(r.get("Pre_Analysis") or ""),
                "post_pct": fmt_pct_str(r.get("Post_Actual_Pct")),
                "post_analysis": str(r.get("Post_Analysis") or ""),
                "lesson": str(r.get("Reflection_Lesson") or ""),
                "updated_at": str(r.get("Updated_At") or ""),
                "status": str(r.get("Status") or ""),
                "pred_30d_dir": str(_first(r, "Pred_30D_Dir", "Pred_30d_Dir", "Pre_30D_Dir") or ""),
                "pred_30d_pct": fmt_pct_str(_first(r, "Pred_30D_Pct", "Pred_30d_Pct", "Pre_30D_Pct")),
                "pred_30d_target_date": str(_first(r, "Pred_30D_Target_Date", "Pred_30d_Target_Date") or "")[:10],
                "actual_30d_pct": fmt_pct_str(_first(r, "Actual_30D_Pct", "Actual_30d_Pct")),
                "base_price": _base_price(r),
                "engine": str(r.get("Engine") or ""),
                "pred_b_dir": str(r.get("Pred_B_Dir") or ""),
                "pred_b_pct": fmt_pct_str(r.get("Pred_B_Pct")),
                "pred_b_analysis": str(r.get("Pred_B_Analysis") or ""),
                "pred_b_30d_dir": str(r.get("Pred_B_30D_Dir") or ""),
                "pred_b_30d_pct": fmt_pct_str(r.get("Pred_B_30D_Pct")),
                "engine_b": str(r.get("Engine_B") or ""),
                "engine_post": str(r.get("Engine_Post") or ""),
                "log_id": _first(r, "Log_ID", "Log_Id", "LogID"),
            }

        records = [_norm_log(r) for r in reversed(stk_logs[-80:]) if r.get("Date")]
        for r in reversed(mkt_logs[-40:]):
            if r.get("Date"):
                records.append(_norm_log(r))
        records.sort(key=lambda x: x["date"], reverse=True)

        calendar = []
        for c in cal_rows:
            dt = str(c.get("Date") or "").strip()[:10]
            title = str(c.get("Title") or "").strip()
            if dt and title and dt != "Date":
                calendar.append({
                    "date": dt,
                    "ticker": str(c.get("Ticker") or "MACRO").upper(),
                    "event_type": str(c.get("Event_Type") or "重要事件"),
                    "title": title,
                    "impact_note": str(c.get("Impact_Note") or "")
                })
        calendar.sort(key=lambda x: x["date"])

        return jsonify({
            "ok": True,
            "config": cfg,
            "rules": rules,
            "watchlist": watchlist,
            "records": records,
            "valuations": latest_valuations(stk_logs),
            "calendar": calendar
        })
    except QuantGasError as e:
        return _gas_error_response(e)
    except Exception as e:
        return _server_error_response(e)
# === END: quant_app.py (第 1 段 - Blueprint 初始化、GAS 金鑰驗證讀寫與 Dashboard 數據聚合 API) ===

# --- Live quotes for 現價一覽 (authenticated, read-only, cached) ---
_QUOTE_CACHE = {}  # ticker -> (expires_at_epoch, quote_dict)
_QUOTE_CACHE_LOCK = threading.Lock()
_QUOTE_TTL_SECONDS = 60

def _cached_quote(ticker):
    now = time.time()
    with _QUOTE_CACHE_LOCK:
        hit = _QUOTE_CACHE.get(ticker)
        if hit and hit[0] > now:
            return hit[1]
    try:
        q = fetch_quote_and_technicals(ticker)
    except Exception as e:
        print(f"[quant] quote failed {ticker}: {type(e).__name__}", flush=True)
        q = {"ok": False}
    if isinstance(q, dict) and q.get("ok"):
        try:
            price = float(q["price"]); prev = float(q["prev_close"])
            out = {
                "ok": True, "ticker": ticker, "price": price, "prev_close": prev,
                "change_amt": round(price - prev, 2),
                "change_pct": float(q.get("change_pct") or 0),
                "quote_time": q.get("quote_time"), "is_stale": bool(q.get("is_stale")),
            }
        except (TypeError, ValueError, KeyError):
            out = {"ok": False, "ticker": ticker}
    else:
        out = {"ok": False, "ticker": ticker}
    with _QUOTE_CACHE_LOCK:
        _QUOTE_CACHE[ticker] = (now + _QUOTE_TTL_SECONDS, out)
    return out

@quant_bp.route("/api/quotes", methods=["GET"])
def quant_quotes_api():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    raw = str(request.args.get("tickers") or "")
    tickers = []
    for part in raw.split(","):
        tk = part.strip().upper()
        if tk and TICKER_RE.fullmatch(tk) and tk not in tickers:
            tickers.append(tk)
    tickers = tickers[:20]
    quotes = {}
    if tickers:
        # Parallel fetch; each Yahoo call has its own timeout in the engine.
        # Failures degrade to ok:false per ticker (UI shows 暫無報價).
        with ThreadPoolExecutor(max_workers=min(5, len(tickers))) as pool:
            for tk, q in zip(tickers, pool.map(_cached_quote, tickers)):
                quotes[tk] = q
    # (per-ticker failures already degrade to ok:false in _cached_quote)
    hkt = timezone(timedelta(hours=8))
    return jsonify({
        "ok": True, "quotes": quotes,
        "updated_at": datetime.now(hkt).strftime("%Y-%m-%d %H:%M HKT"),
    })





# === START: quant_app.py (第 2 段 - 規則 CRUD、升級、Macro設定、Watchlist增刪與推演覆盤 API) ===
@quant_bp.route("/api/rules", methods=["POST"])
def quant_rules_api():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "Invalid request"}), 400
    sub = str(body.get("sub_action") or "save").strip()
    if sub not in ("save", "delete", "promote"):
        return jsonify({"ok": False, "error": "不支援的操作"}), 400
    try:
        if sub in ("delete", "promote"):
            rule_id = str(body.get("id") or "").strip()
            if not rule_id or len(rule_id) > 128:
                return jsonify({"ok": False, "error": "規則 id 格式不正確"}), 400
            fn = delete_quant_rule if sub == "delete" else promote_rule_to_l2
            return _rule_result_response(fn(q_gas_get, q_gas_post, rule_id))

        layer = str(body.get("layer") or "L1").strip().upper()
        if layer not in RULE_LAYERS:
            return jsonify({"ok": False, "error": "layer 只接受 L1 / L2 / L3"}), 400
        status = str(body.get("status") or "active").strip().lower()
        if status not in RULE_STATUSES:
            return jsonify({"ok": False, "error": "status 只接受 active / archived"}), 400
        target = str(body.get("target") or "ALL").strip().upper()
        if layer == "L1":
            if target not in ("ALL", ""):
                return jsonify({"ok": False, "error": "L1 規則 target 必須為 ALL"}), 400
            target = "ALL"
        elif not TICKER_RE.fullmatch(target):
            return jsonify({"ok": False, "error": "股票代號格式不正確"}), 400
        content = str(body.get("content") or "").strip()
        if not content:
            return jsonify({"ok": False, "error": "規則內容不能為空"}), 400
        if len(content) > 2000:
            return jsonify({"ok": False, "error": "規則內容太長（上限 2000 字）"}), 400
        rule_id = str(body.get("id") or "").strip()
        if len(rule_id) > 128:
            return jsonify({"ok": False, "error": "規則 id 格式不正確"}), 400
        raw_verify = body.get("verify_count")
        if raw_verify in (None, ""):
            verify_count = 0
        elif isinstance(raw_verify, bool) or (isinstance(raw_verify, float) and not raw_verify.is_integer()):
            return jsonify({"ok": False, "error": "verify_count 格式不正確"}), 400
        else:
            try:
                verify_count = int(raw_verify)
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "verify_count 格式不正確"}), 400
        if not 0 <= verify_count <= 10000:
            return jsonify({"ok": False, "error": "verify_count 超出範圍（0–10000）"}), 400

        out = save_quant_rule(
            q_gas_get, q_gas_post,
            rule_id=rule_id,
            layer=layer,
            target=target,
            content=content,
            verify_count=verify_count,
            status=status
        )
        return _rule_result_response(out)
    except QuantGasError as e:
        return _gas_error_response(e)
    except Exception as e:
        return _server_error_response(e)


def _validate_config_items(items):
    """Return (clean_items, error). Numeric ranges + length caps."""
    if not items:
        return None, "items 不能為空"
    clean = {}
    for k, v in items.items():
        if isinstance(v, bool) or v is None or isinstance(v, (dict, list)):
            return None, f"{k} 格式不正確"
        if k in ("news_lookback_hours", "promote_threshold"):
            lo, hi = (1, 168) if k == "news_lookback_hours" else (1, 100)
            if isinstance(v, float) and not v.is_integer():
                return None, f"{k} 必須為整數"
            try:
                num = int(str(v).strip())
            except (TypeError, ValueError):
                return None, f"{k} 必須為整數"
            if not lo <= num <= hi:
                return None, f"{k} 超出範圍（{lo}–{hi}）"
            clean[k] = str(num)
        elif k == "news_keywords":
            text = str(v).strip()
            if len(text) > 500:
                return None, "news_keywords 太長（上限 500 字）"
            clean[k] = text
        elif k == "custom_prompt_note":
            text = str(v).strip()
            if len(text) > 2000:
                return None, "custom_prompt_note 太長（上限 2000 字）"
            clean[k] = text
        else:  # pragma: no cover - whitelist checked by caller
            return None, "不支援的設定項目"
    return clean, None


@quant_bp.route("/api/config", methods=["POST"])
def quant_config_api():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "Invalid request"}), 400
    items = body.get("items")
    if not isinstance(items, dict):
        return jsonify({"ok": False, "error": "items 格式不正確"}), 400
    if any(k not in CONFIG_WHITELIST for k in items):
        return jsonify({"ok": False, "error": "不支援的設定項目"}), 400
    clean, err = _validate_config_items(items)
    if err:
        return jsonify({"ok": False, "error": err}), 400
    try:
        # Load Quant_Config once for the whole batch (not once per item),
        # and check every save result instead of assuming success.
        _, row_map = load_quant_config(q_gas_get)
        saved = []
        for k, v in clean.items():
            out = save_quant_config_item(q_gas_get, q_gas_post, k, v, row_map=row_map)
            if not (isinstance(out, dict) and out.get("ok")):
                print(f"[quant] config save failed key={k}: {(out or {}).get('error', '')}", flush=True)
                return jsonify({
                    "ok": False,
                    "error": f"設定 {k} 儲存失敗，請稍後再試",
                    "failed_key": k,
                    "saved": saved,
                }), 502
            saved.append(k)
    except QuantGasError as e:
        return _gas_error_response(e)
    except Exception as e:
        return _server_error_response(e)
    return jsonify({"ok": True, "saved": saved})


@quant_bp.route("/api/watchlist", methods=["POST"])
def quant_watchlist_api():
    if not _check_quant_pin(request):
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "Invalid request"}), 400
    sub = str(body.get("sub_action") or "add").strip()
    if sub not in ("add", "delete"):
        return jsonify({"ok": False, "error": "不支援的操作"}), 400
    try:
        if sub == "delete":
            raw_row = body.get("row")
            if isinstance(raw_row, bool):
                return jsonify({"ok": False, "error": "row 格式不正確"}), 400
            try:
                row_idx = int(raw_row or 0)
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "row 格式不正確"}), 400
            if row_idx < 2:
                return jsonify({"ok": False, "error": "row 格式不正確"}), 400
            out = q_gas_post({"sheet": "Watchlist", "action": "delete", "row": row_idx})
            if isinstance(out, dict) and out.get("status") == "error":
                return _gas_error_response(QuantGasError("GAS POST delete Watchlist failed"))
            return jsonify({"ok": True})

        tk = str(body.get("ticker") or "").strip().upper()
        if not tk:
            return jsonify({"ok": False, "error": "請輸入股票代號"}), 400
        if not TICKER_RE.fullmatch(tk):
            return jsonify({"ok": False, "error": "股票代號格式不正確"}), 400
        raw_type = str(body.get("asset_type") or "").strip()
        if raw_type:
            atype = ASSET_TYPE_MAP.get(raw_type.upper())
            if atype is None:
                return jsonify({"ok": False, "error": "asset_type 只接受 STOCK / index / Gold"}), 400
        else:
            atype = "index" if tk in ("SPY", "QQQ") else ("Gold" if tk == "GC=F" else "STOCK")
        # Dedupe (case-insensitive; tickers are stored upper-case).
        existing = {
            str(w.get("Ticker") or "").strip().upper()
            for w in (q_gas_get("Watchlist") or [])
        }
        if tk in existing:
            return jsonify({"ok": False, "error": f"{tk} 已在自選清單", "duplicate": True}), 409
        out = q_gas_post({
            "sheet": "Watchlist",
            "action": "append",
            "data": {
                "Ticker": tk,
                "Asset_Type": atype,
                "Added_Date": get_et_date_str(),
                # Tail ID column (same auto-append assumption as Pred_B_* /
                # Engine_Post). Rules already carry RuleID; Stock_Logs Log_ID.
                "Watch_ID": f"W-{uuid.uuid4().hex[:12].upper()}",
            }
        })
        if isinstance(out, dict) and out.get("status") == "error":
            return _gas_error_response(QuantGasError("GAS POST append Watchlist failed"))
        ensure_default_rules(q_gas_get, q_gas_post, [tk])
        return jsonify({"ok": True})
    except QuantGasError as e:
        return _gas_error_response(e)
    except RuntimeError as e:
        return _gas_error_response(e)
    except Exception as e:
        return _server_error_response(e)


# No manual run API: pre/post/settle run only via /api/cron/<mode>.

@quant_bp.route("/api/cron/<mode>", methods=["GET", "POST"])
def quant_cron_api(mode):
    # Secret only from CRON_SECRET env (no PIN fallback); fail closed if unset.
    # Header only (X-Cron-Secret, legacy X-Cron-Key) -- never ?key= query.
    secret = (os.environ.get("CRON_SECRET") or "").strip()
    if not secret:
        return jsonify({"ok": False, "error": "Cron not configured"}), 503
    req_key = request.headers.get("X-Cron-Secret") or request.headers.get("X-Cron-Key") or ""
    if not hmac.compare_digest(str(req_key).strip().encode("utf-8"), secret.encode("utf-8")):
        return jsonify({"ok": False, "error": "Forbidden"}), 403
    if mode not in ("pre", "post", "settle"):
        return jsonify({"ok": False, "error": "mode 只接受 pre / post / settle"}), 400
    try:
        return jsonify(run_quant_cron(q_gas_get, q_gas_post, mode=mode))
    except QuantGasError as e:
        return _gas_error_response(e)
    except Exception as e:
        return _server_error_response(e)
# === END: quant_app.py (第 2 段 - 規則 CRUD、升級、Macro設定、Watchlist增刪與推演覆盤 API) ===

# === START: quant_app.py (第 3 段 - 新 UI：富途牛牛式自選 / 現價一覽 / 個股詳情) ===
# UI ported from the Muse web-app prototype Chan approved. Backend APIs and
# all security fixes above are unchanged; quotes come from /api/quotes.
QUANT_CSS = r'''
:root{
  --bg:#f1f5f9;--card:#ffffff;--border:#cbd5e1;--text:#0f172a;--muted:#64748b;
  --primary:#2563eb;--primary-soft:rgba(37,99,235,.10);
  --up:#e11d48;--up-soft:rgba(225,29,72,.10);      /* 港股慣例：紅升 */
  --down:#059669;--down-soft:rgba(5,150,105,.12);  /* 綠跌 */
  --gold:#d97706;--gold-soft:rgba(217,119,6,.14);
}
body.dark{
  --bg:#0b1120;--card:#131c31;--border:#24324d;--text:#f1f5f9;--muted:#94a3b8;
  --primary:#3b82f6;--primary-soft:rgba(59,130,246,.16);
  --up:#fb7185;--up-soft:rgba(251,113,133,.15);
  --down:#34d399;--down-soft:rgba(52,211,153,.15);
  --gold:#f59e0b;--gold-soft:rgba(245,158,11,.16);
}
*{box-sizing:border-box}
html,body{max-width:100%;overflow-x:clip}
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--text);padding-bottom:72px}
.topbar{position:sticky;top:0;z-index:60;background:var(--card);border-bottom:1px solid var(--border);padding:8px 12px 6px;box-shadow:0 2px 8px rgba(15,23,42,.08)}
.topbar-row{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px}
.brand{font-weight:800;font-size:16px;display:flex;align-items:center;gap:8px;min-width:0}
.chip-bar{display:flex;gap:6px;overflow-x:auto;padding-bottom:4px;scrollbar-width:none}
.chip-bar::-webkit-scrollbar{display:none}
.chip{flex:0 0 auto;background:var(--bg);color:var(--muted);border:1px solid var(--border);border-radius:999px;padding:6px 14px;font-size:13px;font-weight:700;white-space:nowrap;cursor:pointer}
.chip.active{background:var(--primary);color:#fff;border-color:var(--primary)}
.container{max-width:680px;margin:0 auto;padding:12px}
.card{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:12px;margin-bottom:12px}
.card-hd{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px;flex-wrap:wrap}
.title{font-weight:800;font-size:15px}
.muted{color:var(--muted);font-size:12px}
.row{display:flex;gap:6px;margin-bottom:8px}
input,select,textarea{width:100%;background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:9px;padding:8px 10px;font-size:13px;font-family:inherit;min-width:0}
textarea{resize:vertical}
.btn{background:var(--primary);color:#fff;border:none;border-radius:9px;padding:9px 12px;font-size:13px;font-weight:700;cursor:pointer}
.btn-sub{background:rgba(148,163,184,.16);color:var(--text)}
.btn-gold{background:var(--gold);color:#fff}
.btn-danger{background:var(--down-soft);color:var(--down)}
.btn-sm{padding:4px 9px;font-size:11.5px}
.btn[disabled]{opacity:.55;cursor:wait}
.badge{display:inline-block;padding:2px 7px;border-radius:6px;font-size:11px;font-weight:700;background:var(--primary-soft);color:var(--primary)}
.badge-up{background:var(--up-soft);color:var(--up)}
.badge-down{background:var(--down-soft);color:var(--down)}
.badge-gold{background:var(--gold-soft);color:var(--gold)}
.quote-head,.quote-row{display:grid;grid-template-columns:minmax(0,1.2fr) .9fr .8fr .8fr;gap:6px;align-items:center;padding:8px 2px}
.quote-head{color:var(--muted);font-size:11.5px;font-weight:700;border-bottom:1px solid var(--border)}
.quote-row{border-bottom:1px solid var(--border);cursor:pointer;text-align:left;background:none;border-left:none;border-right:none;border-top:none;width:100%;color:var(--text);font-family:inherit}
.quote-row:last-child{border-bottom:none}
.q-name{font-weight:800;font-size:14px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.q-sub{color:var(--muted);font-size:11px;font-weight:400}
.q-num{text-align:right;font-variant-numeric:tabular-nums;font-size:13.5px;font-weight:700}
.q-pct{text-align:right}
.pct-tag{display:inline-block;min-width:64px;text-align:center;padding:3px 6px;border-radius:6px;font-weight:800;font-size:12.5px;font-variant-numeric:tabular-nums}
.pct-up{background:var(--up-soft);color:var(--up)}
.pct-down{background:var(--down-soft);color:var(--down)}
.pct-flat{background:rgba(148,163,184,.16);color:var(--muted)}
.up{color:var(--up)} .down{color:var(--down)}
.detail-price{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}
.big-price{font-size:28px;font-weight:800;font-variant-numeric:tabular-nums}
.period-bar{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:10px}
.period-btn{background:var(--bg);border:2px solid var(--border);color:var(--muted);border-radius:12px;padding:10px 6px;font-size:15px;font-weight:800;cursor:pointer}
.period-btn .cnt{display:block;font-size:11px;font-weight:600;margin-top:2px}
.period-btn.active{border-color:var(--primary);color:var(--primary);background:var(--primary-soft)}
.score-grid{display:grid;grid-template-columns:repeat(2,1fr);gap:8px}
.ab-table{width:100%;border-collapse:collapse;font-size:13px;font-variant-numeric:tabular-nums}
.ab-table th,.ab-table td{padding:7px 6px;border-bottom:1px solid var(--border);text-align:right}
.ab-table th:first-child,.ab-table td:first-child{text-align:left;color:var(--muted);font-weight:700}
.ab-table thead th{color:var(--text);font-weight:800}
.ab-win{color:var(--primary);font-weight:800}
.score-cell{background:var(--bg);border:1px solid var(--border);border-radius:10px;padding:9px 10px}
.score-label{color:var(--muted);font-size:11.5px;font-weight:700}
.score-val{font-size:19px;font-weight:800;margin-top:2px;font-variant-numeric:tabular-nums}
.log-item{border-top:1px solid var(--border);padding:10px 0}
.log-item:first-child{border-top:none;padding-top:2px}
.stage{margin-top:8px;font-size:13px;line-height:1.55;word-break:break-word}
.stage-hd{font-weight:800;font-size:12.5px;margin-bottom:2px}
.rule-box{background:var(--bg);border:1px solid var(--border);border-radius:10px;padding:9px 10px;margin-bottom:8px;font-size:13px;line-height:1.5;word-break:break-word}
.rule-actions{display:flex;gap:6px;margin-top:7px;flex-wrap:wrap}
.page{display:none}.page.active{display:block}
.hidden{display:none!important}
.nav-bar{position:fixed;bottom:0;left:0;right:0;z-index:60;background:var(--card);border-top:1px solid var(--border);display:flex}
.nav-btn{flex:1;background:none;border:none;color:var(--muted);padding:8px 4px;font-size:11px;font-weight:700;display:flex;flex-direction:column;align-items:center;gap:2px;cursor:pointer}
.nav-btn.active{color:var(--primary)}
.modal-mask{position:fixed;inset:0;z-index:100;background:rgba(0,0,0,.65);display:flex;align-items:center;justify-content:center;padding:14px}
.modal-box{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:14px;width:100%;max-width:420px;max-height:88vh;overflow-y:auto}
'''

QUANT_HTML_BODY = r'''<body>
<div id="pinMask" class="modal-mask">
  <div class="modal-box" style="text-align:center;">
    <div style="font-size:26px;margin-bottom:6px;">📈</div>
    <div style="font-weight:800;font-size:17px;margin-bottom:4px;">Quant</div>
    <div class="muted" style="margin-bottom:12px;">請輸入 PIN 碼解鎖</div>
    <input type="password" id="pinInput" inputmode="numeric" autocomplete="current-password" placeholder="PIN" style="text-align:center;font-size:18px;letter-spacing:4px;margin-bottom:10px;">
    <button class="btn" id="pinSubmitBtn" style="width:100%;">解鎖進入</button>
    <div id="pinErr" class="muted" style="color:var(--up);margin-top:8px;"></div>
  </div>
</div>

<div id="ruleEditMask" class="modal-mask hidden">
  <div class="modal-box">
    <div class="card-hd">
      <span class="title" id="ruleModalTitle">✏️ 編輯規則</span>
      <button class="btn btn-sub btn-sm" data-action="close-rule-modal">✕</button>
    </div>
    <input type="hidden" id="editRuleId">
    <input type="hidden" id="editRuleVerify" value="0">
    <div class="row">
      <select id="editRuleLayer">
        <option value="L1">第一層：Macro 全域規則 (L1 / ALL)</option>
        <option value="L2">第二層：自選股專屬規則 (L2)</option>
        <option value="L3">第三層：覆盤累積規律 (L3 待驗證)</option>
      </select>
    </div>
    <div class="row" id="editRuleTargetRow">
      <input type="text" id="editRuleTarget" placeholder="股票代號（如 SPY / GC=F / NVDA）">
    </div>
    <div class="row">
      <textarea id="editRuleContent" rows="4" placeholder="輸入具體分析條件或交易規律..."></textarea>
    </div>
    <div class="row" style="justify-content:flex-end;margin-bottom:0;">
      <button class="btn btn-sub" data-action="close-rule-modal">取消</button>
      <button class="btn" data-action="save-rule-modal">💾 儲存</button>
    </div>
  </div>
</div>

<div id="watchMask" class="modal-mask hidden">
  <div class="modal-box">
    <div class="card-hd">
      <span class="title">⭐ 管理自選</span>
      <button class="btn btn-sub btn-sm" data-action="close-watch-modal">✕</button>
    </div>
    <div class="row">
      <input type="text" id="newWatchTicker" placeholder="輸入股票代號（如 TSLA / QQQ）">
      <select id="newWatchType" style="max-width:110px;">
        <option value="STOCK">STOCK</option>
        <option value="index">index</option>
        <option value="Gold">Gold</option>
      </select>
      <button class="btn btn-sm" style="white-space:nowrap;" data-action="add-watchlist">+ 加入</button>
    </div>
    <div id="watchManageList" style="max-height:280px;overflow-y:auto;"></div>
  </div>
</div>

<header class="topbar">
  <div class="topbar-row">
    <div class="brand"><span>📈 Quant</span><span class="badge" id="syncBadge">就緒</span></div>
    <div style="display:flex;gap:6px;">
      <button class="btn btn-sub btn-sm" id="themeBtn" data-action="toggle-theme">🌙</button>
      <button class="btn btn-sub btn-sm" data-action="sync">🔄 同步</button>
    </div>
  </div>
  <nav class="chip-bar" id="chipBar" aria-label="自選"></nav>
</header>

<main class="container">
  <!-- 自選：現價一覽 -->
  <section id="page-watch" class="page active">
    <div class="card">
      <div class="card-hd">
        <span class="title">自選 · 現價一覽</span>
        <button class="btn btn-sub btn-sm" data-action="open-watch-modal">+ 自選股</button>
      </div>
      <div class="quote-head"><span>名稱</span><span style="text-align:right;">現價</span><span style="text-align:right;">漲跌額</span><span style="text-align:right;">漲跌幅</span></div>
      <div id="quoteList"><div class="muted" style="padding:10px 2px;">載入中...</div></div>
      <div class="muted" id="quoteUpdated" style="margin-top:8px;"></div>
    </div>
    <div class="card" id="watchCalendarCard">
      <div class="card-hd"><span class="title">📅 重要日曆</span><span class="muted">催化事件</span></div>
      <div id="watchCalendar"><div class="muted">載入中...</div></div>
    </div>
  </section>

  <!-- 個股詳情 -->
  <section id="page-detail" class="page">
    <div class="card">
      <div class="card-hd">
        <div><span class="title" id="detailTicker">—</span> <span class="badge" id="detailType"></span></div>
        <span class="muted" id="detailAdded"></span>
      </div>
      <div class="muted" style="margin-bottom:4px;">現價一覽</div>
      <div id="detailQuote"><div class="muted">暫無報價</div></div>
      <div class="muted" style="margin-top:10px;">🌅 開市前推演同 🌃 收市覆盤由排程自動執行，唔使手動㩒。</div>
    </div>

    <div class="card" style="border-left:4px solid var(--gold);">
      <div class="card-hd"><span class="title">🎯 AI 估值 · 買入區</span><span class="muted" id="valDate"></span></div>
      <div id="valuationBox"><div class="muted">估值由排程每星期自動更新，未有數據。</div></div>
    </div>

    <div class="card">
      <div class="card-hd"><span class="title">推演週期</span><span class="muted" id="scoreNote"></span></div>
      <div class="period-bar">
        <button class="period-btn active" id="period1dBtn" data-action="period" data-period="1D">⚡ 即日 (1D)<span class="cnt" id="period1dCnt">0 筆</span></button>
        <button class="period-btn" id="period30dBtn" data-action="period" data-period="30D">📆 30日 (30D)<span class="cnt" id="period30dCnt">0 筆</span></button>
      </div>
      <div id="scoreBox"></div>
    </div>

    <div class="period-bar" role="tablist" aria-label="記錄與規則">
      <button class="period-btn active" id="detailLogsTab" data-action="detail-tab" data-tab="logs">📋 推演與覆盤記錄</button>
      <button class="period-btn" id="detailRulesTab" data-action="detail-tab" data-tab="rules">📜 相關規則<span class="cnt" id="stockRuleCount"></span></button>
    </div>

    <div class="card" id="detailLogsCard">
      <div class="card-hd"><span class="title">推演與覆盤記錄</span><span class="muted" id="logCount"></span></div>
      <div id="logList"><div class="muted">載入中...</div></div>
    </div>

    <div class="card hidden" id="detailRulesCard" style="border-left:4px solid var(--primary);">
      <div class="card-hd">
        <span class="title">📜 相關規則 (L2 / L3)</span>
        <button class="btn btn-sm" data-action="add-stock-rule">+ 新增規則</button>
      </div>
      <div id="stockRules"></div>
    </div>
  </section>

  <!-- Macro：L1 全域規則 -->
  <section id="page-macro" class="page">
    <div class="card" style="border-left:4px solid var(--gold);">
      <div class="card-hd">
        <div>
          <span class="badge badge-gold">第一層 L1 · 全域</span>
          <div class="title" style="margin-top:4px;">🌐 Macro 全域規則</div>
        </div>
        <button class="btn btn-gold btn-sm" data-action="add-macro-rule">+ 新增</button>
      </div>
      <div class="muted" style="margin-bottom:10px;">所有自選股做開市前推演時都會先跟呢啲條件。可以新增同編輯。</div>
      <div id="macroL1List"></div>
    </div>
    <div class="card">
      <div class="card-hd"><span class="title">⚙️ 覆盤與新聞參數</span></div>
      <div class="row">
        <div style="flex:1;"><div class="muted" style="margin-bottom:3px;">新聞抓取時數</div><input type="number" id="cfgNewsHours" value="8"></div>
        <div style="flex:1;"><div class="muted" style="margin-bottom:3px;">L3 升級門檻（驗證次數）</div><input type="number" id="cfgPromoteThreshold" value="3"></div>
      </div>
      <div class="row"><div style="width:100%;"><div class="muted" style="margin-bottom:3px;">新聞搜尋關鍵字</div><input type="text" id="cfgNewsKeywords"></div></div>
      <div class="row"><div style="width:100%;"><div class="muted" style="margin-bottom:3px;">額外全域分析提示</div><textarea id="cfgCustomNote" rows="2"></textarea></div></div>
      <button class="btn" style="width:100%;" data-action="save-config">💾 儲存 Macro 參數</button>
    </div>
  </section>

  <!-- 重要日曆 -->
  <section id="page-cal" class="page">
    <div class="card">
      <div class="card-hd">
        <div><div class="title">📅 未來 30 日重要日曆</div><div class="muted" id="calSyncLabel"></div></div>
        <span class="muted">排程自動同步</span>
      </div>
      <div id="calendarContainer"><div class="muted">載入中...</div></div>
    </div>
  </section>
</main>

<nav class="nav-bar">
  <button class="nav-btn active" id="nav-watch" data-action="nav" data-view="watch"><span>⭐</span>自選</button>
  <button class="nav-btn" id="nav-macro" data-action="nav" data-view="macro"><span>🌐</span>Macro</button>
  <button class="nav-btn" id="nav-cal" data-action="nav" data-view="cal"><span>📅</span>重要日曆</button>
</nav>
'''

QUANT_JS = r'''
<script>
"use strict";
const BASE_PATH = "/quant";
// PIN kept in sessionStorage only (cleared when the tab/app closes),
// never localStorage. Sent as X-App-Pin header, matching backend auth.
let APP_PIN = "";
try { APP_PIN = sessionStorage.getItem("quant_pin") || ""; } catch (e) { APP_PIN = ""; }
let DASH_DATA = { config: {}, rules: [], watchlist: [], records: [], valuations: {}, calendar: [] };
let QUOTES = {};           // ticker -> quote object from /api/quotes
let QUOTES_LOADING = false;
let VIEW = "watch";        // watch | detail | macro | cal
let ACTIVE_TICKER = "";
let PERIOD = "1D";         // 1D | 30D
let DETAIL_TAB = "logs";   // logs | rules（個股詳情：記錄／規則分頁）

function apiHeaders() {
  return { "Content-Type": "application/json", "X-App-Pin": APP_PIN };
}
function escHtml(v) {
  // escapeHtml comes from hub_common.ESCAPE_JS, injected before this script.
  return escapeHtml(v);
}
function escBr(v) { return escHtml(v).replace(/\n/g, "<br>"); }
function setSync(txt, ok) {
  const b = document.getElementById("syncBadge");
  b.textContent = txt;
  b.className = "badge" + (ok === false ? " badge-up" : "");
}
function parsePct(s) {
  if (s == null) return null;
  const n = parseFloat(String(s).replace("%", "").replace("+", "").trim());
  return Number.isFinite(n) ? n : null;
}
function fmtSigned(n, digits) {
  const d = digits == null ? 2 : digits;
  return (n > 0 ? "+" : "") + n.toFixed(d);
}
function pctTagHtml(pct) {
  if (pct == null) return '<span class="pct-tag pct-flat">—</span>';
  const cls = pct > 0 ? "pct-up" : (pct < 0 ? "pct-down" : "pct-flat");
  return '<span class="pct-tag ' + cls + '">' + escHtml(fmtSigned(pct) + "%") + "</span>";
}
function dirBadge(dir, pctStr) {
  const p = parsePct(pctStr);
  if (p == null && !dir) return "";
  const cls = p > 0 ? "badge-up" : (p < 0 ? "badge-down" : "");
  const label = [dir, pctStr].filter(Boolean).join(" ");
  return '<span class="badge ' + cls + '">' + escHtml(label) + "</span>";
}

/* ---------- theme ---------- */
function initTheme() {
  let saved = "dark";
  try { saved = localStorage.getItem("quant_theme") || "dark"; } catch (e) {}
  document.body.classList.toggle("dark", saved === "dark");
  document.getElementById("themeBtn").textContent = saved === "dark" ? "☀️" : "🌙";
}
function toggleTheme() {
  const isDark = document.body.classList.toggle("dark");
  try { localStorage.setItem("quant_theme", isDark ? "dark" : "light"); } catch (e) {}
  document.getElementById("themeBtn").textContent = isDark ? "☀️" : "🌙";
}

/* ---------- PIN ---------- */
async function submitPin() {
  const val = document.getElementById("pinInput").value.trim();
  if (!val) return;
  const err = document.getElementById("pinErr");
  err.textContent = "";
  try {
    const res = await fetch(BASE_PATH + "/api/auth", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-App-Pin": val },
      body: JSON.stringify({})
    });
    const out = await res.json().catch(() => ({}));
    if (res.ok && out.ok) {
      APP_PIN = val;
      try { sessionStorage.setItem("quant_pin", val); } catch (e) {}
      document.getElementById("pinMask").classList.add("hidden");
      loadDash();
    } else {
      err.textContent = out.error || "PIN 碼錯誤";
    }
  } catch (e) {
    err.textContent = "連線失敗，請稍後再試";
  }
}
function requirePin() {
  APP_PIN = "";
  try { sessionStorage.removeItem("quant_pin"); } catch (e) {}
  document.getElementById("pinMask").classList.remove("hidden");
}

/* ---------- data ---------- */
async function loadDash() {
  setSync("同步中...");
  try {
    const res = await fetch(BASE_PATH + "/api/dash", { headers: apiHeaders() });
    if (res.status === 401) { requirePin(); setSync("請重新登入", false); return; }
    const out = await res.json().catch(() => ({}));
    if (!res.ok || !out.ok) throw new Error(out.error || "讀取失敗");
    DASH_DATA = out;
    const tickers = (DASH_DATA.watchlist || []).map(w => w.ticker);
    if (!tickers.includes(ACTIVE_TICKER)) ACTIVE_TICKER = tickers[0] || "";
    setSync("已同步");
    renderAll();
    loadQuotes();
  } catch (e) {
    setSync("讀取失敗", false);
    document.getElementById("quoteList").innerHTML =
      '<div class="muted" style="padding:10px 2px;">讀取失敗：' + escHtml(e.message || "") + "，請㩒同步再試。</div>";
  }
}
async function loadQuotes() {
  const tickers = (DASH_DATA.watchlist || []).map(w => w.ticker).filter(Boolean);
  if (!tickers.length || QUOTES_LOADING) return;
  QUOTES_LOADING = true;
  try {
    const res = await fetch(BASE_PATH + "/api/quotes?tickers=" + encodeURIComponent(tickers.join(",")),
      { headers: apiHeaders() });
    if (res.status === 401) { requirePin(); return; }
    const out = await res.json().catch(() => ({}));
    if (out && out.quotes) {
      QUOTES = out.quotes;
      renderQuoteList();
      renderDetailQuote();
      renderValuation();
      const el = document.getElementById("quoteUpdated");
      el.textContent = out.updated_at ? ("報價更新：" + out.updated_at + "（紅升綠跌）") : "";
    }
  } catch (e) {
    /* quotes are best-effort; list keeps 暫無報價 */
  } finally {
    QUOTES_LOADING = false;
  }
}

/* ---------- navigation ---------- */
function showView(view) {
  VIEW = view;
  ["watch", "detail", "macro", "cal"].forEach(v => {
    document.getElementById("page-" + v).classList.toggle("active", v === view);
  });
  document.getElementById("nav-watch").classList.toggle("active", view === "watch" || view === "detail");
  document.getElementById("nav-macro").classList.toggle("active", view === "macro");
  document.getElementById("nav-cal").classList.toggle("active", view === "cal");
  renderChips();
  window.scrollTo(0, 0);
}
function selectTicker(tk) {
  ACTIVE_TICKER = tk;
  DETAIL_TAB = "logs";
  renderDetail();
  showView("detail");
}
function renderChips() {
  const bar = document.getElementById("chipBar");
  const watch = DASH_DATA.watchlist || [];
  let html = '<button class="chip' + (VIEW === "watch" ? " active" : "") +
    '" data-action="chip-watch">自選</button>';
  html += watch.map(w =>
    '<button class="chip' + (VIEW === "detail" && w.ticker === ACTIVE_TICKER ? " active" : "") +
    '" data-action="chip-ticker" data-ticker="' + escHtml(w.ticker) + '">' +
    escHtml(w.ticker) + "</button>"
  ).join("");
  bar.innerHTML = html;
}

/* ---------- 現價一覽 ---------- */
function quoteCells(tk) {
  const q = QUOTES[tk];
  if (!q || !q.ok) {
    return '<span class="q-num muted">' + (QUOTES_LOADING ? "載入中" : "暫無報價") + "</span>" +
      '<span class="q-num muted">—</span><span class="q-pct">' + pctTagHtml(null) + "</span>";
  }
  const cls = q.change_pct > 0 ? "up" : (q.change_pct < 0 ? "down" : "");
  return '<span class="q-num">' + escHtml(Number(q.price).toFixed(2)) + "</span>" +
    '<span class="q-num ' + cls + '">' + escHtml(fmtSigned(Number(q.change_amt))) + "</span>" +
    '<span class="q-pct">' + pctTagHtml(Number(q.change_pct)) + "</span>";
}
/* ---------- AI 估值 / 買入區距離 ---------- */
function valuationOf(tk) {
  return (DASH_DATA.valuations || {})[tk] || null;
}
function valDistancePct(tk) {
  const v = valuationOf(tk);
  const q = QUOTES[tk];
  if (!v || !v.buy_high || !q || !q.ok || !(Number(q.price) > 0)) return null;
  return (Number(q.price) / Number(v.buy_high) - 1) * 100;
}
function valDistanceHtml(tk) {
  const v = valuationOf(tk);
  if (!v) return '<div class="q-sub">估值待排程</div>';
  if (!v.buy_high) return '<div class="q-sub">估值 N/A</div>';
  const d = valDistancePct(tk);
  if (d == null) return '<div class="q-sub">買入區 ≤ ' + escHtml(Number(v.buy_high).toFixed(2)) + "</div>";
  if (d <= 0) return '<div class="q-sub"><span class="badge badge-gold">已入買入區</span></div>';
  return '<div class="q-sub">距買入區 +' + escHtml(d.toFixed(1)) + "%</div>";
}
function renderQuoteList() {
  const watch = DASH_DATA.watchlist || [];
  const el = document.getElementById("quoteList");
  if (!watch.length) {
    el.innerHTML = '<div class="muted" style="padding:10px 2px;">未有自選股，㩒「+ 自選股」加入。</div>';
    return;
  }
  el.innerHTML = watch.map(w =>
    '<button class="quote-row" data-action="chip-ticker" data-ticker="' + escHtml(w.ticker) + '">' +
      '<span><span class="q-name">' + escHtml(w.ticker) + '</span> ' +
      '<span class="q-sub">' + escHtml(w.asset_type || "") + "</span>" +
      valDistanceHtml(w.ticker) + "</span>" +
      quoteCells(w.ticker) +
    "</button>"
  ).join("");
}

/* ---------- scoring ---------- */
function tickerRecords(tk) {
  return (DASH_DATA.records || []).filter(r => r.ticker === tk);
}
function scoreRecords(pairs) {
  // pairs: [{pred, actual}] in percentage points
  if (!pairs.length) return null;
  let dirHit = 0, magHit = 0, absErr = 0, bias = 0;
  pairs.forEach(p => {
    if (Math.sign(p.pred) === Math.sign(p.actual)) dirHit++;
    const err = p.pred - p.actual;
    if (Math.abs(err) <= 0.5) magHit++;
    absErr += Math.abs(err);
    bias += err;
  });
  const n = pairs.length;
  return {
    n: n,
    dirRate: dirHit / n * 100,
    magRate: magHit / n * 100,
    mae: absErr / n,
    bias: bias / n
  };
}
function currentScore(tk, variant) {
  const recs = tickerRecords(tk);
  const pairs = [];
  recs.forEach(r => {
    let pred, actual;
    if (PERIOD === "1D") {
      pred = parsePct(variant === "B" ? r.pred_b_pct : r.pre_pct);
      actual = parsePct(r.post_pct);
    } else {
      pred = parsePct(variant === "B" ? r.pred_b_30d_pct : r.pred_30d_pct);
      actual = parsePct(r.actual_30d_pct);
    }
    if (pred != null && actual != null) pairs.push({ pred: pred, actual: actual });
  });
  return scoreRecords(pairs);
}
function renderScore() {
  const box = document.getElementById("scoreBox");
  const a = currentScore(ACTIVE_TICKER, "A");
  const b = currentScore(ACTIVE_TICKER, "B");
  document.getElementById("scoreNote").textContent =
    (PERIOD === "1D" ? "即日推演 vs 收市實際" : "30日推演 vs 到期實際") + " · A/B 對照";
  if (!a && !b) {
    box.innerHTML = '<div class="muted">未有足夠已結算記錄計命中率' +
      (PERIOD === "30D" ? "（30日推演要到期結算後先有實際幅度）" : "") + "。數據不足，唔作假數。</div>";
    return;
  }
  const fmt = (s, key, suffix) => s ? s[key].toFixed(key === "mae" ? 2 : 0) + suffix : "—";
  const winCls = (better) => better ? ' class="ab-win"' : "";
  const row = (label, va, vb, aBetter, bBetter) =>
    "<tr><td>" + escHtml(label) + "</td><td" + winCls(aBetter) + ">" + escHtml(va) +
    "</td><td" + winCls(bBetter) + ">" + escHtml(vb) + "</td></tr>";
  const both = a && b;
  box.innerHTML =
    '<table class="ab-table"><thead><tr><th></th><th>A版 L1+L2（正式）</th><th>B版 L1+L2+L3（實驗）</th></tr></thead><tbody>' +
    row("方向命中率", fmt(a, "dirRate", "%"), fmt(b, "dirRate", "%"),
        both && a.dirRate > b.dirRate, both && b.dirRate > a.dirRate) +
    row("幅度命中率（誤差 ≤0.5%）", fmt(a, "magRate", "%"), fmt(b, "magRate", "%"),
        both && a.magRate > b.magRate, both && b.magRate > a.magRate) +
    row("平均幅度誤差 MAE", fmt(a, "mae", "%"), fmt(b, "mae", "%"),
        both && a.mae < b.mae, both && b.mae < a.mae) +
    row("已結算樣本", a ? String(a.n) + " 筆" : "0 筆", b ? String(b.n) + " 筆" : "0 筆", false, false) +
    "</tbody></table>" +
    '<div class="muted" style="margin-top:6px;">B版加入待驗證 L3 規律；樣本少嗰陣只作參考，唔好太早下定論。</div>';
}

/* ---------- 個股詳情 ---------- */
function renderDetailQuote() {
  const el = document.getElementById("detailQuote");
  if (!el) return;
  const q = QUOTES[ACTIVE_TICKER];
  if (!q || !q.ok) {
    el.innerHTML = '<div class="muted">' + (QUOTES_LOADING ? "報價載入中..." : "暫無報價") + "</div>";
    return;
  }
  const cls = q.change_pct > 0 ? "up" : (q.change_pct < 0 ? "down" : "");
  el.innerHTML =
    '<div class="detail-price"><span class="big-price ' + cls + '">' +
      escHtml(Number(q.price).toFixed(2)) + "</span>" +
      '<span class="' + cls + '" style="font-weight:800;">' +
      escHtml(fmtSigned(Number(q.change_amt))) + " (" + escHtml(fmtSigned(Number(q.change_pct)) + "%") + ")</span>" +
    "</div>" +
    '<div class="muted">昨收 ' + escHtml(Number(q.prev_close).toFixed(2)) +
      (q.quote_time ? " · 報價時間 " + escHtml(String(q.quote_time).replace("T", " ").slice(0, 16)) : "") +
      (q.is_stale ? " · 數據可能已過期" : "") + "</div>";
}
function renderValuation() {
  const box = document.getElementById("valuationBox");
  if (!box) return;
  const v = valuationOf(ACTIVE_TICKER);
  document.getElementById("valDate").textContent = v && v.date ? ("估值日期：" + v.date) : "";
  if (!v) {
    box.innerHTML = '<div class="muted">估值由排程每星期自動更新（開市前 cron，每次最多更新 2 隻），未有數據。</div>';
    return;
  }
  if (!v.buy_high) {
    box.innerHTML = '<div class="stage"><div class="stage-hd">估值不適用（' +
      escHtml(v.method || "N/A") + '）</div>' + escBr(v.thesis || "") + "</div>";
    return;
  }
  const money = n => (n == null ? "—" : "$" + Number(n).toFixed(2));
  const d = valDistancePct(ACTIVE_TICKER);
  const distHtml = d == null
    ? '<span class="badge">距離待報價</span>'
    : (d <= 0
      ? '<span class="badge badge-gold">已入買入區</span>'
      : '<span class="badge">距買入區 +' + escHtml(d.toFixed(1)) + "%</span>");
  const verdictCls = v.redteam_verdict === "唔企得住" ? "badge-up"
    : (v.redteam_verdict === "企得住" ? "badge-down" : "badge-gold");
  box.innerHTML =
    '<div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-bottom:8px;">' +
      distHtml +
      '<span class="badge">安全邊際 ' + escHtml(v.margin_pct == null ? "—" : Number(v.margin_pct).toFixed(0) + "%") + "</span>" +
      (v.method ? '<span class="muted">' + escHtml(v.method) + "</span>" : "") +
    "</div>" +
    '<table class="ab-table"><tbody>' +
      "<tr><td>合理價 low / base / high</td><td>" +
        escHtml(money(v.fair_low) + " / " + money(v.fair_base) + " / " + money(v.fair_high)) + "</td></tr>" +
      "<tr><td>買入區</td><td>" + escHtml(money(v.buy_low) + " – " + money(v.buy_high)) + "</td></tr>" +
    "</tbody></table>" +
    (v.thesis ? '<div class="stage"><div class="stage-hd">估值論據（已凍結）</div>' + escBr(v.thesis) + "</div>" : "") +
    '<div class="stage"><div class="stage-hd">🟥 紅隊反證 ' +
      (v.redteam_verdict ? '<span class="badge ' + verdictCls + '">' + escHtml(v.redteam_verdict) + "</span>" : "") +
      "</div>" + escBr(v.redteam || "未有紅隊記錄。") + "</div>" +
    '<div class="muted" style="margin-top:6px;">AI 估值只作參考，唔係買賣建議；數字每星期排程更新，紅隊唔會改凍結咗嘅估值。</div>';
}
function renderLogs() {
  const recsAll = tickerRecords(ACTIVE_TICKER);
  const recs = PERIOD === "1D" ? recsAll : recsAll.filter(r => parsePct(r.pred_30d_pct) != null || r.pred_30d_dir || parsePct(r.pred_b_30d_pct) != null || r.pred_b_30d_dir);
  document.getElementById("logCount").textContent = recs.length + " 筆";
  const el = document.getElementById("logList");
  if (!recs.length) {
    el.innerHTML = '<div class="muted">未有' + (PERIOD === "1D" ? "即日" : "30日") + "推演記錄。</div>";
    return;
  }
  el.innerHTML = recs.map(r => {
    let h = '<div class="log-item"><div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">' +
      '<b>' + escHtml(r.date) + "</b>";
    if (PERIOD === "1D") {
      h += '<span class="badge">A版</span>' + dirBadge(r.pre_dir, r.pre_pct);
      if (r.pred_b_dir || r.pred_b_pct) h += '<span class="badge badge-gold">B版</span>' + dirBadge(r.pred_b_dir, r.pred_b_pct);
      const actual = parsePct(r.post_pct);
      if (actual != null) {
        h += '<span class="badge ' + (actual > 0 ? "badge-up" : (actual < 0 ? "badge-down" : "")) +
          '">實際 ' + escHtml(r.post_pct) + "</span>";
        const pred = parsePct(r.pre_pct);
        if (pred != null) {
          const err = Math.abs(pred - actual);
          h += '<span class="badge ' + (err <= 0.5 ? "badge-down" : "badge-gold") + '">誤差 ' +
            escHtml(err.toFixed(2)) + "%</span>";
        }
      }
    } else {
      h += '<span class="badge">A版</span>' + dirBadge(r.pred_30d_dir, r.pred_30d_pct);
      if (r.pred_b_30d_dir || r.pred_b_30d_pct) h += '<span class="badge badge-gold">B版</span>' + dirBadge(r.pred_b_30d_dir, r.pred_b_30d_pct);
      if (r.pred_30d_target_date) h += '<span class="badge">到期 ' + escHtml(r.pred_30d_target_date) + "</span>";
      if (r.base_price) h += '<span class="badge">基準 $' + escHtml(Number(r.base_price).toFixed(2)) + "</span>";
      const actual30 = parsePct(r.actual_30d_pct);
      if (actual30 != null) {
        h += '<span class="badge ' + (actual30 > 0 ? "badge-up" : (actual30 < 0 ? "badge-down" : "")) +
          '">已結算 實際 ' + escHtml(r.actual_30d_pct) + "</span>";
      } else {
        const todayStr = new Date().toISOString().slice(0, 10);
        const due = r.pred_30d_target_date && r.pred_30d_target_date <= todayStr;
        h += '<span class="badge badge-gold">' + (due ? "待結算" : "未到期") + "</span>";
      }
    }
    if (r.engine) h += '<span class="muted">A:' + escHtml(r.engine) + "</span>";
    if (r.engine_b) h += '<span class="muted">B:' + escHtml(r.engine_b) + "</span>";
    if (r.engine_post) h += '<span class="muted">覆盤:' + escHtml(r.engine_post) + "</span>";
    h += "</div>";
    if (r.pre_analysis) h += '<div class="stage"><div class="stage-hd">🌅 開市前推演（A版 L1+L2）</div>' + escBr(r.pre_analysis) + "</div>";
    if (r.pred_b_analysis) h += '<div class="stage"><div class="stage-hd">🧪 開市前推演（B版 L1+L2+L3）</div>' + escBr(r.pred_b_analysis) + "</div>";
    if (PERIOD === "1D" && r.post_analysis) h += '<div class="stage"><div class="stage-hd">🌃 收市覆盤</div>' + escBr(r.post_analysis) + "</div>";
    if (PERIOD === "1D" && r.lesson) h += '<div class="stage"><div class="stage-hd" style="color:var(--gold);">🧪 覆盤結果</div>' + escBr(r.lesson) + "</div>";
    h += "</div>";
    return h;
  }).join("");
}
function ruleBoxHtml(r, threshold) {
  const canPromote = r.layer === "L3";
  let h = '<div class="rule-box">' +
    '<span class="badge ' + (r.layer === "L1" ? "badge-gold" : (r.layer === "L3" ? "badge-down" : "")) + '">' +
      escHtml(r.layer) + "</span> " +
    '<span class="muted">' + escHtml(r.target) +
      (r.layer === "L3" ? " · 已驗證 " + escHtml(r.verify_count) + "/" + escHtml(threshold) : "") +
    "</span>" +
    '<div style="margin-top:4px;">' + escBr(r.content) + "</div>" +
    '<div class="rule-actions">' +
      '<button class="btn btn-sub btn-sm" data-action="edit-rule" data-id="' + escHtml(r.id) + '">✏️ 編輯</button>';
  if (canPromote) {
    h += '<button class="btn btn-sm" data-action="promote-rule" data-id="' + escHtml(r.id) + '">⬆️ 升級至 L2</button>' +
         '<button class="btn btn-danger btn-sm" data-action="drop-rule" data-id="' + escHtml(r.id) + '">Drop</button>';
  } else {
    h += '<button class="btn btn-danger btn-sm" data-action="delete-rule" data-id="' + escHtml(r.id) + '">刪除</button>';
  }
  h += "</div></div>";
  return h;
}
function promoteThreshold() {
  const v = parseInt((DASH_DATA.config || {}).promote_threshold, 10);
  return Number.isFinite(v) && v > 0 ? v : 3;
}
function renderStockRules() {
  const rules = (DASH_DATA.rules || []).filter(r =>
    (r.layer === "L2" || r.layer === "L3") && (r.target === ACTIVE_TICKER || r.target === "ALL"));
  document.getElementById("stockRuleCount").textContent = rules.length + " 條";
  const el = document.getElementById("stockRules");
  el.innerHTML = rules.length
    ? rules.map(r => ruleBoxHtml(r, promoteThreshold())).join("")
    : '<div class="muted">未有相關規則。</div>';
}
function renderDetail() {
  const w = (DASH_DATA.watchlist || []).find(x => x.ticker === ACTIVE_TICKER) || {};
  document.getElementById("detailTicker").textContent = ACTIVE_TICKER || "—";
  document.getElementById("detailType").textContent = w.asset_type || "";
  document.getElementById("detailAdded").textContent = w.added_date ? ("加入日期：" + w.added_date) : "";
  const recs = tickerRecords(ACTIVE_TICKER);
  const n30 = recs.filter(r => parsePct(r.pred_30d_pct) != null || r.pred_30d_dir || parsePct(r.pred_b_30d_pct) != null || r.pred_b_30d_dir).length;
  document.getElementById("period1dCnt").textContent = recs.length + " 筆記錄";
  document.getElementById("period30dCnt").textContent = n30 + " 筆記錄";
  document.getElementById("period1dBtn").classList.toggle("active", PERIOD === "1D");
  document.getElementById("period30dBtn").classList.toggle("active", PERIOD === "30D");
  renderDetailQuote();
  renderValuation();
  renderScore();
  renderLogs();
  renderStockRules();
  document.getElementById("detailLogsTab").classList.toggle("active", DETAIL_TAB === "logs");
  document.getElementById("detailRulesTab").classList.toggle("active", DETAIL_TAB === "rules");
  document.getElementById("detailLogsCard").classList.toggle("hidden", DETAIL_TAB !== "logs");
  document.getElementById("detailRulesCard").classList.toggle("hidden", DETAIL_TAB !== "rules");
}

/* ---------- Macro / 日曆 ---------- */
function renderMacro() {
  const rules = (DASH_DATA.rules || []).filter(r => r.layer === "L1");
  document.getElementById("macroL1List").innerHTML = rules.length
    ? rules.map(r => ruleBoxHtml(r, promoteThreshold())).join("")
    : '<div class="muted">未有 Macro 全域規則，㩒「+ 新增」加入。</div>';
  const cfg = DASH_DATA.config || {};
  document.getElementById("cfgNewsHours").value = cfg.news_lookback_hours || "8";
  document.getElementById("cfgPromoteThreshold").value = cfg.promote_threshold || "3";
  document.getElementById("cfgNewsKeywords").value = cfg.news_keywords || "";
  document.getElementById("cfgCustomNote").value = cfg.custom_prompt_note || "";
}
function calendarHtml(limit) {
  const cal = (DASH_DATA.calendar || []).slice(0, limit || 60);
  if (!cal.length) return '<div class="muted">未有日曆事件，排程同步後會自動更新。</div>';
  return cal.map(c =>
    '<div class="log-item"><div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">' +
      "<b>" + escHtml(c.date) + "</b>" +
      '<span class="badge ' + (c.ticker && c.ticker !== "MACRO" ? "badge-gold" : "") + '">' +
        escHtml((c.ticker && c.ticker !== "MACRO") ? c.ticker + " " + c.event_type : c.event_type) + "</span></div>" +
      '<div style="font-weight:700;font-size:13.5px;margin-top:3px;">' + escHtml(c.title) + "</div>" +
      (c.impact_note ? '<div class="muted" style="margin-top:2px;">' + escHtml(c.impact_note) + "</div>" : "") +
    "</div>"
  ).join("");
}
function renderCalendar() {
  document.getElementById("calendarContainer").innerHTML = calendarHtml(60);
  document.getElementById("watchCalendar").innerHTML = calendarHtml(8);
  const cfg = DASH_DATA.config || {};
  document.getElementById("calSyncLabel").textContent = cfg.cal_sync_status || "";
}

/* ---------- actions ---------- */
async function apiPost(path, body) {
  const res = await fetch(BASE_PATH + path, {
    method: "POST", headers: apiHeaders(), body: JSON.stringify(body || {})
  });
  if (res.status === 401) { requirePin(); throw new Error("請重新登入"); }
  const out = await res.json().catch(() => ({}));
  if (!res.ok || out.ok === false) throw new Error(out.error || "操作失敗");
  return out;
}
function openRuleModal(ruleId, defLayer, defTarget) {
  const existing = ruleId ? (DASH_DATA.rules || []).find(x => x.id === ruleId) : null;
  document.getElementById("ruleModalTitle").textContent = existing ? "✏️ 編輯規則" : "➕ 新增規則";
  document.getElementById("editRuleId").value = existing ? existing.id : "";
  document.getElementById("editRuleVerify").value = existing ? (parseInt(existing.verify_count, 10) || 0) : 0;
  document.getElementById("editRuleLayer").value = existing ? existing.layer : (defLayer || "L1");
  document.getElementById("editRuleTarget").value = existing ? existing.target : (defTarget || "ALL");
  document.getElementById("editRuleContent").value = existing ? existing.content : "";
  onRuleLayerChange();
  document.getElementById("ruleEditMask").classList.remove("hidden");
}
function onRuleLayerChange() {
  const layer = document.getElementById("editRuleLayer").value;
  document.getElementById("editRuleTargetRow").classList.toggle("hidden", layer === "L1");
}
async function saveRuleModal() {
  const layer = document.getElementById("editRuleLayer").value;
  const content = document.getElementById("editRuleContent").value.trim();
  if (!content) return alert("請輸入規則內容");
  const body = {
    sub_action: "save",
    id: document.getElementById("editRuleId").value.trim(),
    layer: layer,
    target: layer === "L1" ? "ALL" :
      (document.getElementById("editRuleTarget").value.trim().toUpperCase() || ACTIVE_TICKER),
    content: content,
    verify_count: parseInt(document.getElementById("editRuleVerify").value || "0", 10) || 0
  };
  document.getElementById("ruleEditMask").classList.add("hidden");
  setSync("儲存規則...");
  try { await apiPost("/api/rules", body); await loadDash(); }
  catch (e) { setSync("儲存失敗", false); alert(e.message); }
}
async function ruleAction(sub, id, confirmMsg) {
  if (confirmMsg && !confirm(confirmMsg)) return;
  setSync("處理中...");
  try { await apiPost("/api/rules", { sub_action: sub, id: id }); await loadDash(); }
  catch (e) { setSync("操作失敗", false); alert(e.message); }
}
function renderWatchManageList() {
  const watch = DASH_DATA.watchlist || [];
  document.getElementById("watchManageList").innerHTML = watch.length ? watch.map(w =>
    '<div class="rule-box" style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
      "<div><b>" + escHtml(w.ticker) + '</b> <span class="badge">' + escHtml(w.asset_type) + "</span> " +
      '<span class="muted">' + escHtml(w.added_date) + "</span></div>" +
      '<button class="btn btn-danger btn-sm" data-action="delete-watchlist" data-row="' +
        escHtml(parseInt(w.row, 10) || 0) + '" data-ticker="' + escHtml(w.ticker) + '">移除</button></div>'
  ).join("") : '<div class="muted">未有自選股。</div>';
}
async function addWatchlist() {
  const ticker = document.getElementById("newWatchTicker").value.trim().toUpperCase();
  if (!ticker) return alert("請輸入代號");
  setSync("新增自選股...");
  try {
    await apiPost("/api/watchlist", {
      sub_action: "add", ticker: ticker,
      asset_type: document.getElementById("newWatchType").value
    });
    document.getElementById("newWatchTicker").value = "";
    ACTIVE_TICKER = ticker;
    await loadDash();
    renderWatchManageList();
  } catch (e) { setSync("新增失敗", false); alert(e.message); }
}
async function deleteWatchlist(row, ticker) {
  if (!confirm("確定移除自選股 " + ticker + "？")) return;
  setSync("移除自選股...");
  try {
    await apiPost("/api/watchlist", { sub_action: "delete", row: row });
    await loadDash();
    renderWatchManageList();
  } catch (e) { setSync("移除失敗", false); alert(e.message); }
}
async function saveConfig() {
  setSync("儲存設定...");
  try {
    await apiPost("/api/config", { items: {
      news_lookback_hours: document.getElementById("cfgNewsHours").value.trim() || "8",
      promote_threshold: document.getElementById("cfgPromoteThreshold").value.trim() || "3",
      news_keywords: document.getElementById("cfgNewsKeywords").value.trim(),
      custom_prompt_note: document.getElementById("cfgCustomNote").value.trim()
    }});
    await loadDash();
  } catch (e) { setSync("儲存失敗", false); alert(e.message); }
}

function renderAll() {
  renderChips();
  renderQuoteList();
  renderDetail();
  renderMacro();
  renderCalendar();
  showView(VIEW);
}

/* ---------- events (no inline onclick; data attributes only) ---------- */
document.addEventListener("click", function (ev) {
  const btn = ev.target.closest("[data-action]");
  if (!btn) return;
  const action = btn.getAttribute("data-action");
  if (action === "toggle-theme") toggleTheme();
  else if (action === "sync") loadDash();
  else if (action === "chip-watch") showView("watch");
  else if (action === "chip-ticker") selectTicker(btn.getAttribute("data-ticker"));
  else if (action === "nav") showView(btn.getAttribute("data-view"));
  else if (action === "period") { PERIOD = btn.getAttribute("data-period"); renderDetail(); }
  else if (action === "detail-tab") { DETAIL_TAB = btn.getAttribute("data-tab"); renderDetail(); }
  else if (action === "add-macro-rule") openRuleModal(null, "L1", "ALL");
  else if (action === "add-stock-rule") openRuleModal(null, "L2", ACTIVE_TICKER);
  else if (action === "edit-rule") openRuleModal(btn.getAttribute("data-id"));
  else if (action === "close-rule-modal") document.getElementById("ruleEditMask").classList.add("hidden");
  else if (action === "save-rule-modal") saveRuleModal();
  else if (action === "promote-rule") ruleAction("promote", btn.getAttribute("data-id"), "確定將此規律升級至 L2 專屬規則？");
  else if (action === "drop-rule") ruleAction("delete", btn.getAttribute("data-id"), "確定 Drop（淘汰並移除）此條待驗證規律？");
  else if (action === "delete-rule") ruleAction("delete", btn.getAttribute("data-id"), "確定刪除此規則？");
  else if (action === "open-watch-modal") { renderWatchManageList(); document.getElementById("watchMask").classList.remove("hidden"); }
  else if (action === "close-watch-modal") document.getElementById("watchMask").classList.add("hidden");
  else if (action === "add-watchlist") addWatchlist();
  else if (action === "delete-watchlist") deleteWatchlist(parseInt(btn.getAttribute("data-row"), 10) || 0, btn.getAttribute("data-ticker"));
  else if (action === "save-config") saveConfig();
});
document.getElementById("pinSubmitBtn").addEventListener("click", submitPin);
document.getElementById("pinInput").addEventListener("keydown", function (ev) {
  if (ev.key === "Enter") submitPin();
});
document.getElementById("editRuleLayer").addEventListener("change", onRuleLayerChange);

window.addEventListener("DOMContentLoaded", function () {
  initTheme();
  if (APP_PIN) {
    document.getElementById("pinMask").classList.add("hidden");
    loadDash();
  }
});
</script>
'''

def render_quant_html():
    return (
        '<!DOCTYPE html><html lang="zh-HK"><head><meta charset="UTF-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>Quant</title><style>' + QUANT_CSS + '</style></head>'
        + QUANT_HTML_BODY
        + "<script>" + ESCAPE_JS + "</script>"
        + QUANT_JS
    )
# === END: quant_app.py (第 3 段 - 新 UI) ===
