# === START: quant_engine.py (第 1 段 - 報價指標、0.00%標準化、Quant_Config與Quant_Rules三層讀寫引擎) ===
import math
import re
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import requests
from shared_core import ask_ai, safe_json_extract

ET_TZ = ZoneInfo("America/New_York")
HKT_TZ = ZoneInfo("Asia/Hong_Kong")

def get_et_date_str():
    return datetime.now(ET_TZ).strftime("%Y-%m-%d")

def get_hkt_time_str():
    return datetime.now(HKT_TZ).strftime("%Y-%m-%d %H:%M HKT")

def parse_pct_value(val):
    """Parse a percentage-points value -> float, or None if invalid/empty.

    Strict: no multiply-by-100 guessing. 0.45 means 0.45% (not 45%).
    Accepts numbers and numeric strings, stripping a leading Sheets
    text-marker apostrophe and a trailing % sign.
    """
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        num = float(val)
        return num if math.isfinite(num) else None
    s = str(val).strip()
    if s.startswith("'"):
        s = s[1:].strip()
    if s.endswith("%"):
        s = s[:-1].strip()
    if not s:
        return None
    try:
        num = float(s)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None

def fmt_pct_str(val):
    num = parse_pct_value(val)
    if num is None:
        return ""
    if round(num, 2) == 0:
        num = 0.0  # avoid "-0.00%"
    sign = "+" if num > 0 else ""
    return f"{sign}{num:.2f}%"

def _gas_post_checked(q_gas_post, payload):
    """POST via GAS, raising RuntimeError unless status == 'success'."""
    res = q_gas_post(payload)
    if not isinstance(res, dict) or res.get("status") != "success":
        # Upstream message stays server-side; callers/clients get a generic
        # error (no GAS body / URL / secret can leak through it).
        detail = ""
        if isinstance(res, dict):
            detail = str(res.get("message") or res.get("error") or "").strip()
        print(f"[quant] GAS write failed sheet={payload.get('sheet', '')}: {detail[:120]}", flush=True)
        raise RuntimeError("GAS寫入失敗，請稍後再試")
    return res

def calc_rsi(closes, period=14):
    if len(closes) < period + 1:
        return None
    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, len(closes))]
    ag, al = sum(gains[:period]) / period, sum(losses[:period]) / period
    for i in range(period, len(gains)):
        ag = (ag * (period - 1) + gains[i]) / period
        al = (al * (period - 1) + losses[i]) / period
    if al == 0:
        return 50.0 if ag == 0 else 100.0  # flat market -> 50; gains only -> 100
    return round(100.0 - (100.0 / (1.0 + ag / al)), 2)

def _fmt_ma(val):
    return "數據不足" if val is None else f"${val}"

def fetch_quote_and_technicals(ticker):
    t = str(ticker or "").strip().upper()
    if not t:
        return {"ok": False, "ticker": t, "error": "Empty ticker"}
    closes, cur_p, prev_p = [], None, None
    quote_time, is_stale = None, True  # unknown age is treated as stale
    try:
        y_host = "query1.finance." + "yahoo.com"
        enc_t = urllib.parse.quote(t, safe="")
        res = requests.get(f"https://{y_host}/v8/finance/chart/{enc_t}?range=1y&interval=1d", headers={"User-Agent": "Mozilla/5.0"}, timeout=12).json()
        chart = (res or {}).get("chart") or {}
        y_err = chart.get("error")
        if y_err:
            print(f"[quant] Yahoo quote error {t}: {str(y_err)[:120]}", flush=True)
            return {"ok": False, "ticker": t, "error": "報價服務暫時無法使用"}
        result = chart.get("result") or []
        if not result:
            return {"ok": False, "ticker": t, "error": "無法取得報價"}
        r0 = result[0] or {}
        meta = r0.get("meta") or {}
        cur_p = meta.get("regularMarketPrice")
        # Previous close: meta previousClose only (NOT chartPreviousClose,
        # which is the close before the chart range); else second-last close.
        prev_p = meta.get("previousClose")
        raw_c = ((r0.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
        closes = [float(c) for c in raw_c if c is not None]
        rmt = meta.get("regularMarketTime")
        if rmt is not None:
            try:
                q_dt = datetime.fromtimestamp(float(rmt), tz=timezone.utc).astimezone(ET_TZ)
                quote_time = q_dt.isoformat()
                is_stale = (datetime.now(ET_TZ) - q_dt) > timedelta(days=7)
            except (TypeError, ValueError, OverflowError, OSError):
                quote_time, is_stale = None, True
    except Exception as e:
        print(f"[quant] quote fetch failed {t}: {type(e).__name__}", flush=True)
        return {"ok": False, "ticker": t, "error": "無法取得報價"}
    if cur_p is None and closes:
        cur_p = closes[-1]
    if prev_p is None:
        prev_p = closes[-2] if len(closes) >= 2 else cur_p
    if cur_p is None or prev_p is None:
        return {"ok": False, "ticker": t, "error": "無法取得報價"}
    try:
        cur_p, prev_p = round(float(cur_p), 2), round(float(prev_p), 2)
    except (TypeError, ValueError):
        return {"ok": False, "ticker": t, "error": "無法取得報價"}
    if not (math.isfinite(cur_p) and math.isfinite(prev_p)):
        return {"ok": False, "ticker": t, "error": "無法取得報價"}
    chg = round(((cur_p - prev_p) / prev_p) * 100, 2) if prev_p else 0.0
    def _ma(n):
        return round(sum(closes[-n:]) / n, 2) if len(closes) >= n else None
    return {
        "ok": True, "ticker": t, "price": cur_p, "prev_close": prev_p,
        "change_pct": chg, "change_pct_str": f"{'+' if chg > 0 else ''}{chg:.2f}%",
        "ma20": _ma(20), "ma50": _ma(50), "ma200": _ma(200), "rsi14": calc_rsi(closes, 14),
        "quote_time": quote_time, "is_stale": is_stale
    }

DEFAULT_QUANT_CONFIG = {
    "news_lookback_hours": ("8", "收市覆盤抓取盤中突發新聞時數"),
    "promote_threshold": ("3", "第三層規則建議升級至第二層的驗證次數門檻"),
    "news_keywords": ("Federal Reserve, FOMC, CPI, PCE, Gold, US Stock Market, Tech Stocks", "環球新聞搜尋關鍵字"),
    "custom_prompt_note": ("分析必須結合當刻基準價格與未來30日重要日曆，明確區分新聞催化與技術面。", "額外給 AI 的分析原則提示")
}

def load_quant_config(q_gas_get):
    rows = q_gas_get("Quant_Config") or []
    cfg, row_map = {}, {}
    for k, (def_v, _) in DEFAULT_QUANT_CONFIG.items():
        cfg[k] = def_v
    for r in rows:
        k = str(r.get("Key") or "").strip()
        if k:
            row_map[k] = int(r.get("_row") or 0)
            v = str(r.get("Value") or "").strip()
            if v != "":
                cfg[k] = v
    return cfg, row_map

def save_quant_config_item(q_gas_get, q_gas_post, key, value, desc="", row_map=None):
    # row_map lets a multi-item save load Quant_Config once instead of N+1.
    if row_map is None:
        _, row_map = load_quant_config(q_gas_get)
    now_hkt = get_hkt_time_str()
    def_desc = DEFAULT_QUANT_CONFIG.get(key, ("", ""))[1]
    data = {"Key": key, "Value": str(value).strip(), "Description": desc or def_desc, "UpdatedAt": now_hkt}
    try:
        if key in row_map and row_map[key] >= 2:
            _gas_post_checked(q_gas_post, {"sheet": "Quant_Config", "action": "update", "row": row_map[key], "data": data})
        else:
            _gas_post_checked(q_gas_post, {"sheet": "Quant_Config", "action": "append", "data": data})
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True}

def load_quant_rules(q_gas_get):
    rows = q_gas_get("Quant_Rules") or []
    out = []
    for r in rows:
        rid = str(r.get("RuleID") or "").strip()
        layer = str(r.get("Layer (L1/L2/L3)") or r.get("Layer") or "").strip().upper()
        target = str(r.get("Target (ALL/US/GOLD/個股代號)") or r.get("Target") or "ALL").strip().upper()
        content = str(r.get("Content") or "").strip()
        status = str(r.get("Status (active/archived)") or r.get("Status") or "active").strip().lower()
        updated = str(r.get("UpdatedAt") or "").strip()
        try:
            v_cnt = int(float(r.get("VerifyCount") or 0))
        except Exception:
            v_cnt = 0
        if not content or status == "archived":
            continue
        out.append({
            "row": int(r.get("_row") or 0),
            "id": rid or f"R_{r.get('_row', '')}",
            "layer": layer or "L1",
            "target": target or "ALL",
            "content": content,
            "verify_count": v_cnt,
            "status": status,
            "updated_at": updated
        })
    return out
# === END: quant_engine.py (第 1 段 - 報價指標、0.00%標準化、Quant_Config與Quant_Rules三層讀寫引擎) ===


# === START: quant_engine.py (第 2 段 - 三層規則CRUD、預設條目自動補齊、升級與繁體中文日曆同步) ===
def save_quant_rule(q_gas_get, q_gas_post, rule_id="", layer="L1", target="ALL", content="", verify_count=0, status="active"):
    rules = load_quant_rules(q_gas_get)
    now_hkt = get_hkt_time_str()
    clean_layer = str(layer or "L1").strip().upper()
    if clean_layer not in ("L1", "L2", "L3"):
        return {"ok": False, "error": "規則 layer 只接受 L1 / L2 / L3"}
    clean_status = str(status or "active").strip().lower()
    if clean_status not in ("active", "archived"):
        return {"ok": False, "error": "規則 status 只接受 active / archived"}
    clean_target = "ALL" if clean_layer == "L1" else (str(target or "ALL").strip().upper() or "ALL")
    clean_content = str(content or "").strip()
    if not clean_content:
        return {"ok": False, "error": "規則內容不能為空"}
    if len(clean_content) > 2000:
        return {"ok": False, "error": "規則內容太長（上限 2000 字）"}
    if isinstance(verify_count, bool):
        return {"ok": False, "error": "verify_count 格式不正確"}
    try:
        clean_verify_count = int(verify_count)
    except (TypeError, ValueError):
        return {"ok": False, "error": "verify_count 格式不正確"}
    if not 0 <= clean_verify_count <= 10000:
        return {"ok": False, "error": "verify_count 超出範圍（0–10000）"}

    target_r = next((x for x in rules if x["id"] == rule_id), None) if rule_id else None
    new_rid = rule_id or f"R_{uuid.uuid4().hex}"
    row_dict = {
        "RuleID": new_rid,
        "Layer (L1/L2/L3)": clean_layer,
        "Target (ALL/US/GOLD/個股代號)": clean_target,
        "Content": clean_content,
        "VerifyCount": clean_verify_count,
        "Status (active/archived)": clean_status,
        "UpdatedAt": now_hkt
    }
    try:
        if target_r and target_r["row"] >= 2:
            _gas_post_checked(q_gas_post, {"sheet": "Quant_Rules", "action": "update", "row": target_r["row"], "data": row_dict})
        else:
            _gas_post_checked(q_gas_post, {"sheet": "Quant_Rules", "action": "append", "data": row_dict})
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "id": new_rid}

def ensure_default_rules(q_gas_get, q_gas_post, watchlist_tickers):
    rules = load_quant_rules(q_gas_get)
    now_hkt = get_hkt_time_str()
    to_append = []

    if not any(r["layer"] == "L1" for r in rules):
        to_append.extend([
            {"RuleID": "L1_DEF_1", "Layer (L1/L2/L3)": "L1", "Target (ALL/US/GOLD/個股代號)": "ALL",
             "Content": "抓取上一次收市後的環球財經新聞進行分析", "VerifyCount": 1, "Status (active/archived)": "active", "UpdatedAt": now_hkt},
            {"RuleID": "L1_DEF_2", "Layer (L1/L2/L3)": "L1", "Target (ALL/US/GOLD/個股代號)": "ALL",
             "Content": "分析未來 30 日大市重要日程", "VerifyCount": 1, "Status (active/archived)": "active", "UpdatedAt": now_hkt}
        ])

    for tk in (watchlist_tickers or []):
        clean_tk = str(tk or "").strip().upper()
        if not clean_tk:
            continue
        if not any(r["layer"] == "L2" and r["target"] == clean_tk for r in rules):
            to_append.extend([
                {"RuleID": f"L2_{clean_tk}_1", "Layer (L1/L2/L3)": "L2", "Target (ALL/US/GOLD/個股代號)": clean_tk,
                 "Content": f"抓取上一次收市後的 {clean_tk} 新聞進行分析", "VerifyCount": 1, "Status (active/archived)": "active", "UpdatedAt": now_hkt},
                {"RuleID": f"L2_{clean_tk}_2", "Layer (L1/L2/L3)": "L2", "Target (ALL/US/GOLD/個股代號)": clean_tk,
                 "Content": f"分析 {clean_tk} 未來 30 日宏觀與財報日曆", "VerifyCount": 1, "Status (active/archived)": "active", "UpdatedAt": now_hkt}
            ])

    if to_append:
        # Deliberate: GAS failure propagates as RuntimeError (this function
        # returns a rules list, not a dict); callers/dash catch exceptions.
        _gas_post_checked(q_gas_post, {"sheet": "Quant_Rules", "action": "append", "data": to_append})
        return load_quant_rules(q_gas_get)
    return rules

def promote_rule_to_l2(q_gas_get, q_gas_post, rule_id):
    rules = load_quant_rules(q_gas_get)
    target_r = next((x for x in rules if x["id"] == rule_id), None)
    if not target_r or target_r["row"] < 2:
        return {"ok": False, "error": "找不到該規則"}
    if target_r["layer"] != "L3":
        return {"ok": False, "error": "只有第三層 (L3) 規則可以升級至第二層"}
    if not target_r["target"] or target_r["target"] == "ALL":
        return {"ok": False, "error": "規則 Target 為 ALL，不能升級至第二層（需指定標的）"}
    cfg, _ = load_quant_config(q_gas_get)
    try:
        threshold = int(float(cfg.get("promote_threshold") or 3))
    except (TypeError, ValueError):
        threshold = 3
    if target_r["verify_count"] < threshold:
        return {"ok": False, "error": f"驗證次數未達升級門檻（{target_r['verify_count']}/{threshold}）"}
    row_dict = {
        "RuleID": target_r["id"],
        "Layer (L1/L2/L3)": "L2",
        "Target (ALL/US/GOLD/個股代號)": target_r["target"],
        "Content": target_r["content"],
        "VerifyCount": target_r["verify_count"],
        "Status (active/archived)": "active",
        "UpdatedAt": get_hkt_time_str()
    }
    try:
        _gas_post_checked(q_gas_post, {"sheet": "Quant_Rules", "action": "update", "row": target_r["row"], "data": row_dict})
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True}

def delete_quant_rule(q_gas_get, q_gas_post, rule_id):
    rules = load_quant_rules(q_gas_get)
    target_r = next((x for x in rules if x["id"] == rule_id), None)
    if not target_r or target_r["row"] < 2:
        return {"ok": False, "error": "找不到該規則"}
    try:
        _gas_post_checked(q_gas_post, {"sheet": "Quant_Rules", "action": "delete", "row": target_r["row"]})
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True}

def _parse_news_window(window):
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([mhdw])\s*", str(window or "").strip().lower())
    if not m:
        return timedelta(days=1)
    amount = float(m.group(1))
    unit = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}[m.group(2)]
    return timedelta(**{unit: amount})

def fetch_rss_news(query, limit=6, window="1d"):
    if not query:
        return []
    q = urllib.parse.quote(f"{query} when:{window}")
    g_host = "news." + "google.com"
    url = f"https://{g_host}/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
    cutoff = datetime.now(timezone.utc) - _parse_news_window(window)
    out = []
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        if r.status_code == 200:
            root = ET.fromstring(r.content)
            for item in root.findall(".//item"):
                if len(out) >= limit:
                    break
                t = item.find("title")
                if t is None or not t.text:
                    continue
                p = item.find("pubDate")
                pub_dt = None
                if p is not None and p.text:
                    try:
                        pub_dt = parsedate_to_datetime(p.text.strip())
                    except (TypeError, ValueError):
                        pub_dt = None
                if pub_dt is None:
                    continue  # undated/unparseable: cannot verify freshness
                if pub_dt.tzinfo is None:
                    pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                if pub_dt < cutoff:
                    continue
                link_el = item.find("link")
                link = link_el.text.strip() if (link_el is not None and link_el.text) else ""
                ts = pub_dt.astimezone(ET_TZ).strftime("%Y-%m-%d %H:%M ET")
                out.append(f"- {t.text.strip()} [{ts}] ({link})" if link else f"- {t.text.strip()} [{ts}]")
    except Exception as e:
        print(f"[quant] RSS news failed: {type(e).__name__}", flush=True)
        out.append("- [新聞讀取異常]")
    return out

def get_news_bundle(cfg, ticker="", intraday=False):
    hours = str(cfg.get("news_lookback_hours") or "8").strip().rstrip("hH").strip() or "8"
    kw = cfg.get("news_keywords") or "Federal Reserve, FOMC, CPI, Gold, US Stock Market"
    win = f"{hours}h" if intraday else "1d"
    g_news = fetch_rss_news(kw, limit=7, window=win)
    txt = f"【環球財經新聞({'盤中' + hours + '小時突發' if intraday else '上一次收市後'})】\n" + ("\n".join(g_news) if g_news else "無")
    if ticker:
        t_news = fetch_rss_news(f"{ticker} stock OR market news", limit=5, window=win)
        if t_news:
            txt += f"\n【{ticker} 相關新聞】\n" + "\n".join(t_news)
    return txt

def get_30d_calendar_text(cal_rows, ticker=""):
    today_dt = datetime.now(ET_TZ).date()
    end_dt = today_dt + timedelta(days=30)
    tk_up = str(ticker or "").strip().upper()
    lines = []
    for r in (cal_rows or []):
        try:
            ev_dt = datetime.strptime(str(r.get("Date") or "")[:10], "%Y-%m-%d").date()
        except Exception:
            continue
        if today_dt - timedelta(days=1) <= ev_dt <= end_dt:
            ev_tk = str(r.get("Ticker") or "MACRO").upper()
            if ev_tk == "MACRO" or not tk_up or ev_tk == tk_up:
                lines.append(f"- [{ev_dt}] [{ev_tk}] {r.get('Title','')} ({r.get('Impact_Note','')})")
    return "\n".join(lines) if lines else "未來 30 日暫無已登錄重要日曆事件。"

def _ask_ai_error(ai):
    """Return an error string if an ask_ai result is not ok, else None."""
    if not isinstance(ai, dict):
        return "AI回應格式異常"
    if not ai.get("ok"):
        # Provider error text stays server-side only.
        print(f"[quant] AI call failed: {str(ai.get('error') or '')[:160]}", flush=True)
        return "AI呼叫失敗"
    return None

def _extract_event_list(parsed):
    """Accept a JSON array, or an object wrapping a list (e.g. {"events": [...]})."""
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, dict):
        for key in ("events", "data", "items", "results", "calendar"):
            if isinstance(parsed.get(key), list):
                return parsed[key]
        for value in parsed.values():
            if isinstance(value, list):
                return value
    return None

def sync_online_calendar_engine(q_gas_get, q_gas_post, trigger_label="自動排程"):
    today_et = get_et_date_str()
    now_hkt = get_hkt_time_str()
    cal_rows = q_gas_get("Catalyst_Calendar") or []
    watchlist = q_gas_get("Watchlist") or []
    existing = {f"{str(r.get('Date',''))[:10]}_{str(r.get('Ticker','')).upper()}_{str(r.get('Title',''))[:8]}" for r in cal_rows}
    new_rows, errs = [], []

    macro_prompt = (
        f"今天美東日期是 {today_et}。請列出未來 30 日內美國重要宏觀經濟日曆（FOMC 議息、CPI 通脹、核心 PCE、非農就業 NFP、GDP、初請失業金等）。"
        "必須全部使用繁體中文撰寫標題與影響說明。"
        '只輸出純 JSON 陣列：[{"Date":"YYYY-MM-DD","Ticker":"MACRO","Event_Type":"宏觀數據","Title":"美國聯儲局議息決議 (FOMC)","Impact_Note":"高波動，影響美股與黃金方向"}]'
    )
    macro_call = ask_ai(macro_prompt, system_prompt="只輸出合法JSON陣列，所有文字必須為繁體中文。", json_mode=True)
    macro_err = _ask_ai_error(macro_call)
    macro_ai = None if macro_err else _extract_event_list(safe_json_extract(macro_call.get("text", "")))
    if macro_err:
        errs.append(f"宏觀日曆AI失敗: {macro_err}")
    elif isinstance(macro_ai, list):
        for ev in macro_ai:
            if not isinstance(ev, dict):
                continue
            d, title = str(ev.get("Date") or "")[:10], str(ev.get("Title") or "").strip()
            k = f"{d}_MACRO_{title[:8]}"
            if d >= today_et and title and k not in existing:
                existing.add(k)
                new_rows.append({
                    "Date": d, "Ticker": "MACRO",
                    "Event_Type": str(ev.get("Event_Type") or "宏觀數據"),
                    "Title": title,
                    "Impact_Note": str(ev.get("Impact_Note") or "重要宏觀催化")
                })
    else:
        errs.append("宏觀日曆解析空值")

    y_host = "query1.finance." + "yahoo.com"
    for w in watchlist[:20]:
        tk = str(w.get("Ticker") or "").strip().upper()
        if not tk or tk in ("SPY", "QQQ", "GC=F"):
            continue
        try:
            enc_tk = urllib.parse.quote(tk, safe="")
            rj = requests.get(f"https://{y_host}/v10/finance/quoteSummary/{enc_tk}?modules=calendarEvents", headers={"User-Agent": "Mozilla/5.0"}, timeout=8).json()
            e_list = (((rj or {}).get("quoteSummary") or {}).get("result") or [{}])[0].get("calendarEvents", {}).get("earnings", {}).get("earningsDate", [])
            if e_list:
                ed = str(e_list[0].get("fmt") or "")[:10]
                etitle = f"{tk} 季度財報公布"
                k = f"{ed}_{tk}_{etitle[:8]}"
                if ed >= today_et and k not in existing:
                    existing.add(k)
                    new_rows.append({
                        "Date": ed, "Ticker": tk, "Event_Type": "觀察股財報",
                        "Title": etitle, "Impact_Note": f"觀察股 {tk} 業績催化，留意隱含波動率"
                    })
        except Exception as e:
            print(f"[quant] earnings calendar failed {tk}: {type(e).__name__}", flush=True)
            errs.append(f"{tk} 財報日曆失敗")

    if new_rows:
        try:
            _gas_post_checked(q_gas_post, {"sheet": "Catalyst_Calendar", "action": "append", "data": new_rows})
        except RuntimeError as e:
            errs.append(str(e))
            new_rows = []

    if errs:
        print(f"[quant] calendar sync errors: {'; '.join(errs)[:300]}", flush=True)
    # status_msg is shown on the dashboard: keep it free of upstream detail.
    status_msg = f"⚠️ {now_hkt} ({trigger_label}) | 同步異常，請稍後再試" if (errs and not new_rows) else f"✅ {now_hkt} ({trigger_label}) | 新增 {len(new_rows)} 筆中文事件"
    save_quant_config_item(q_gas_get, q_gas_post, "cal_sync_status", status_msg, desc="日曆最後同步狀態")
    return {"ok": not errs or bool(new_rows), "added": len(new_rows), "status_msg": status_msg,
            **({"error": "日曆同步部分失敗"} if errs else {})}
# === END: quant_engine.py (第 2 段 - 三層規則CRUD、預設條目自動補齊、升級與繁體中文日曆同步) ===


# === START: quant_engine.py (第 3 段 - 開市前推演引擎：三層規則 + 基準價格 + 即日與30D預測) ===
def _format_rules_for_prompt(all_rules, ticker, include_l3=True):
    """Rules block for prompts. include_l3=False (A版) must not leak any
    L3 content; include_l3=True (B版) lists L3 with verify counts."""
    tk = str(ticker or "").strip().upper()
    l1 = [f"1.{i+1} {r['content']}" for i, r in enumerate([x for x in all_rules if x["layer"] == "L1"])]
    l2 = [f"2.{i+1} {r['content']}" for i, r in enumerate([x for x in all_rules if x["layer"] == "L2" and x["target"] == tk])]
    block = (
        "【第一層：Macro 開市前推演必須分析條件 (Applied for All)】\n" + ("\n".join(l1) if l1 else "無") + "\n\n"
        + f"【第二層：{tk} 專屬規則】\n" + ("\n".join(l2) if l2 else "無")
    )
    if include_l3:
        l3 = [f"3.{i+1} [{r['id']}] (已驗證 {r['verify_count']} 次) {r['content']}"
              for i, r in enumerate([x for x in all_rules if x["layer"] == "L3" and x["target"] == tk])]
        block += "\n\n" + f"【第三層：{tk} 每日覆盤累積規律 (待驗證)】\n" + ("\n".join(l3) if l3 else "無")
    return block

def _validate_dir_pct(label, direction, pct_val):
    """Return an error string if direction/magnitude are inconsistent, else None."""
    if direction not in ("升", "跌", "震盪"):
        return f"{label}方向無效: {direction or '(空)'}"
    if pct_val is None:
        return f"{label}幅度無法解析"
    if direction == "升" and not pct_val > 0:
        return f"{label}方向為升但幅度 {fmt_pct_str(pct_val)} 不大於 0"
    if direction == "跌" and not pct_val < 0:
        return f"{label}方向為跌但幅度 {fmt_pct_str(pct_val)} 不小於 0"
    if direction == "震盪" and abs(pct_val) > 0.5:
        return f"{label}方向為震盪但幅度 {fmt_pct_str(pct_val)} 超出 ±0.50%"
    return None

# --- Trading-day guard (no external calendar dependency) ---
# Exact rule, deliberately conservative because there is no holiday feed:
#   * Sat/Sun (ET): pre and post always skip. Settle is exempt (it only
#     reads already-closed daily bars, so a weekend run is harmless).
#   * Post: the quote's ET date must equal today (ET). On a weekday holiday
#     the latest quote is dated the previous trading day, so post skips
#     instead of writing stale "actuals"; a missing/unparseable quote date
#     also skips (today's close cannot be proven).
#   * Pre: quote date may be the last trading day (Monday pre-open legitimately
#     sees Friday's quote, 3 calendar days old; a Tuesday after a Monday
#     holiday sees Friday, 4 days). Pre skips only when the quote is more
#     than 4 calendar days old, future-dated, or undated. Limitation: a
#     weekday-holiday pre-open run is indistinguishable from a normal
#     pre-open run (both see the previous close), so that day's prediction
#     may be written; its post run will skip, and the next trading day's
#     pre run writes a fresh dated row. No stale actuals / L3 updates result.
def _quote_et_date(quote):
    raw = (quote or {}).get("quote_time")
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ET_TZ)
    return dt.astimezone(ET_TZ).date()

def _trading_day_guard(mode, quote, today):
    """Return a skip-reason code, or None if the run may proceed."""
    if today.weekday() >= 5:
        return "weekend_et"
    qd = _quote_et_date(quote)
    if qd is None:
        return "quote_date_unknown"
    if qd > today:
        return "quote_date_future"
    if mode == "post" and qd != today:
        return "quote_not_today"
    if mode == "pre" and (today - qd).days > 4:
        return "quote_stale_over_4d"
    return None

def _skip_result(tk, today_et, reason):
    return {"ok": True, "skipped": True, "ticker": tk, "date": today_et,
            "reason": reason}

def _find_log_row(logs, date_str, tk):
    return next(
        (r for r in reversed(logs or [])
         if str(r.get("Date", ""))[:10] == date_str
         and str(r.get("Ticker", "")).strip().upper() == tk),
        None,
    )

def _is_post_done(row):
    return bool(row) and str(row.get("Status") or "").strip().upper() == "POST_DONE"

def _pre_fetch_context(q_gas_get, q_gas_post, tk, asset_category, today_et):
    """Fetch everything pre needs. Returns (ctx, early_result); exactly one
    is not None. early_result is a skip/error dict to return as-is."""
    today = datetime.strptime(today_et, "%Y-%m-%d").date()
    if today.weekday() >= 5:
        return None, _skip_result(tk, today_et, "weekend_et")
    cfg, _ = load_quant_config(q_gas_get)
    try:
        all_rules = ensure_default_rules(q_gas_get, q_gas_post, [tk])
    except RuntimeError as e:
        return None, {"ok": False, "ticker": tk, "error": str(e)}
    # Idempotency / no data mixing: a POST_DONE row is final for the day;
    # a same-day pre rerun must not overwrite predictions post already used.
    existing_row = _find_log_row(q_gas_get("Stock_Logs") or [], today_et, tk)
    if _is_post_done(existing_row):
        return None, _skip_result(tk, today_et, "already_done")
    quote = fetch_quote_and_technicals(tk)
    if not quote.get("ok"):
        return None, {"ok": False, "ticker": tk, "error": quote.get("error", "報價失敗")}
    guard = _trading_day_guard("pre", quote, today)
    if guard:
        return None, _skip_result(tk, today_et, guard)
    cal_rows = q_gas_get("Catalyst_Calendar") or []
    ctx = {
        "today_et": today_et, "ticker": tk,
        "asset_category": str(asset_category or "STOCK")[:20],
        "cfg": cfg, "all_rules": all_rules, "quote": quote,
        "existing_row": existing_row,
        "cal_30d_txt": get_30d_calendar_text(cal_rows, ticker=tk),
        "news_txt": get_news_bundle(cfg, ticker=tk, intraday=False),
    }
    return ctx, None

def _build_pre_prompts(ctx):
    """Shared base/tail prompt; A/B differ only in the rules block between."""
    tk, quote = ctx["ticker"], ctx["quote"]
    base_prompt = (
        f"今日美東日期：{ctx['today_et']} | 分析標的：{tk} ({ctx['asset_category']})\n"
        f"【出 Record 當刻基準價格】{tk} 現價: ${quote['price']} (昨收: ${quote['prev_close']}, 變動: {quote['change_pct_str']}) | "
        f"MA20:{_fmt_ma(quote.get('ma20'))} | MA50:{_fmt_ma(quote.get('ma50'))} | MA200:{_fmt_ma(quote.get('ma200'))} | "
        f"RSI14:{quote['rsi14'] if quote.get('rsi14') is not None else '數據不足'} | "
        f"報價時間:{quote.get('quote_time') or '未知'}{' (報價已過期)' if quote.get('is_stale') else ''}\n"
        f"【未來 30 日重要宏觀與 {tk} 日曆】\n{ctx['cal_30d_txt']}\n"
        f"{ctx['news_txt']}\n"
    )
    tail_prompt = (
        f"【額外分析原則】{ctx['cfg'].get('custom_prompt_note') or ''}\n"
        "注意：pct_1d 與 pct_30d 必須嚴格為 0.00% 格式（例如 +0.45% 或 -1.20%）。\n"
        '只輸出純 JSON 物件：{"dir_1d":"升/跌/震盪","pct_1d":"+0.45%","analysis_1d":"即日開市前推演重點",'
        '"dir_30d":"升/跌/震盪","pct_30d":"+2.50%","analysis_30d":"未來30日波段趨勢推演"}'
    )
    return base_prompt, tail_prompt

def _call_pre_prediction(base_prompt, tail_prompt, rules_block, instruction):
    """One A or B prediction. Returns (pred_dict_or_None, error_or_None)."""
    prompt = base_prompt + rules_block + "\n" + instruction + "\n" + tail_prompt
    ai_call = ask_ai(prompt, system_prompt="你是量化投資推演引擎，只輸出合法JSON物件，全部使用繁體中文。", json_mode=True)
    ai_err = _ask_ai_error(ai_call)
    if ai_err:
        return None, f"AI推演失敗: {ai_err}"
    ai_res = safe_json_extract(ai_call.get("text", ""))
    if not isinstance(ai_res, dict):
        return None, "AI推演格式解析失敗"
    dir_1d = str(ai_res.get("dir_1d") or "").strip()
    dir_30d = str(ai_res.get("dir_30d") or "").strip()
    pct_1d_val = parse_pct_value(ai_res.get("pct_1d"))
    pct_30d_val = parse_pct_value(ai_res.get("pct_30d"))
    for label, direction, pct_val in (("1D", dir_1d, pct_1d_val), ("30D", dir_30d, pct_30d_val)):
        validation_err = _validate_dir_pct(label, direction, pct_val)
        if validation_err:
            return None, f"AI推演驗證失敗: {validation_err}"
    return {
        "dir_1d": dir_1d, "pct_1d_fmt": fmt_pct_str(pct_1d_val),
        "dir_30d": dir_30d, "pct_30d_fmt": fmt_pct_str(pct_30d_val),
        "analysis_1d": str(ai_res.get("analysis_1d") or ""),
        "analysis_30d": str(ai_res.get("analysis_30d") or ""),
        "engine": str(ai_call.get("engine") or ""),
        "raw": ai_res,
    }, None

def _persist_pre_prediction(q_gas_post, ctx, pred_a, err_a, pred_b, err_b):
    tk, today_et, quote = ctx["ticker"], ctx["today_et"], ctx["quote"]
    existing_row = ctx["existing_row"]
    ref_tag = f"[基準 {tk} ${quote['price']}]"
    target_date = (datetime.strptime(today_et, "%Y-%m-%d").date() + timedelta(days=30)).isoformat()
    log_id = str(existing_row.get("Log_ID") or "").strip() if existing_row else ""
    if not log_id:
        log_id = str(uuid.uuid4())
    row_data = {
        "Date": today_et,
        "Ticker": tk,
        "Updated_At": get_hkt_time_str(),
        # POST_DONE rows never reach here (skipped in fetch); keep PRE_DONE.
        "Status": "PRE_DONE",
        "Log_ID": log_id,
        "Pred_30D_Target_Date": target_date,
        "Base_Price": quote["price"],
    }
    # A failed side is cleared, not left stale from an earlier same-day run,
    # so A/B scoring never mixes runs.
    if pred_a is not None:
        row_data.update({
            "Pre_Pred_Dir": pred_a["dir_1d"],
            "Pre_Pred_Pct": f"'{pred_a['pct_1d_fmt']}",
            "Pre_Analysis": (
                f"{ref_tag} [A版 L1+L2] [1D {pred_a['dir_1d']} {pred_a['pct_1d_fmt']}] {pred_a['analysis_1d']} "
                f"|| [30D {pred_a['dir_30d']} {pred_a['pct_30d_fmt']}] {pred_a['analysis_30d']}"
            ),
            "Pred_30D_Dir": pred_a["dir_30d"],
            "Pred_30D_Pct": f"'{pred_a['pct_30d_fmt']}",
            "Engine": pred_a["engine"],
        })
    else:
        row_data.update({"Pre_Pred_Dir": "", "Pre_Pred_Pct": "", "Pre_Analysis": "",
                         "Pred_30D_Dir": "", "Pred_30D_Pct": "", "Engine": ""})
    if pred_b is not None:
        row_data.update({
            "Pred_B_Dir": pred_b["dir_1d"],
            "Pred_B_Pct": f"'{pred_b['pct_1d_fmt']}",
            "Pred_B_Analysis": (
                f"{ref_tag} [B版 L1+L2+L3] [1D {pred_b['dir_1d']} {pred_b['pct_1d_fmt']}] {pred_b['analysis_1d']} "
                f"|| [30D {pred_b['dir_30d']} {pred_b['pct_30d_fmt']}] {pred_b['analysis_30d']}"
            ),
            "Pred_B_30D_Dir": pred_b["dir_30d"],
            "Pred_B_30D_Pct": f"'{pred_b['pct_30d_fmt']}",
            "Engine_B": pred_b["engine"],
        })
    else:
        row_data.update({"Pred_B_Dir": "", "Pred_B_Pct": "", "Pred_B_Analysis": "",
                         "Pred_B_30D_Dir": "", "Pred_B_30D_Pct": "", "Engine_B": ""})
    try:
        if existing_row:
            existing_row_num = int(existing_row.get("_row") or 0)
            if existing_row_num < 2:
                return {"ok": False, "ticker": tk, "error": "已存在同日紀錄但欠缺有效行號，未重複寫入"}
            # Actual_30D_Pct intentionally omitted on update (preserve it).
            _gas_post_checked(q_gas_post, {"sheet": "Stock_Logs", "action": "update", "row": existing_row_num, "data": row_data})
        else:
            row_data["Actual_30D_Pct"] = ""
            _gas_post_checked(q_gas_post, {"sheet": "Stock_Logs", "action": "append", "data": row_data})
    except RuntimeError as e:
        return {"ok": False, "ticker": tk, "error": str(e)}
    result = {
        "ok": True, "ticker": tk, "ref_price": quote["price"],
        "prediction_a": pred_a["raw"] if pred_a else None,
        "prediction_b": pred_b["raw"] if pred_b else None,
        "engine_a": pred_a["engine"] if pred_a else "",
        "engine_b": pred_b["engine"] if pred_b else "",
        "log_id": log_id,
        "quote_time": quote.get("quote_time"), "is_stale": quote.get("is_stale"),
    }
    if err_a:
        result["error_a"] = err_a
    if err_b:
        result["error_b"] = err_b
    return result

def run_pre_market_prediction(q_gas_get, q_gas_post, ticker, asset_category="STOCK"):
    today_et = get_et_date_str()
    tk = str(ticker or "").strip().upper()
    if not tk:
        return {"ok": False, "ticker": tk, "error": "Empty ticker"}
    ctx, early = _pre_fetch_context(q_gas_get, q_gas_post, tk, asset_category, today_et)
    if early is not None:
        return early
    # A/B 對照預測：同一基準價/新聞/日曆，prompt 只差規則部分。
    # A版（正式）= L1+L2；B版（實驗）= L1+L2+L3。
    base_prompt, tail_prompt = _build_pre_prompts(ctx)
    pred_a, err_a = _call_pre_prediction(
        base_prompt, tail_prompt,
        _format_rules_for_prompt(ctx["all_rules"], tk, include_l3=False),
        "請嚴格執行上述第一層及第二層規則，輸出繁體中文分析。")
    pred_b, err_b = _call_pre_prediction(
        base_prompt, tail_prompt,
        _format_rules_for_prompt(ctx["all_rules"], tk, include_l3=True),
        "請嚴格執行上述第一層、第二層及第三層規則，輸出繁體中文分析。")
    if pred_a is None and pred_b is None:
        return {"ok": False, "ticker": tk,
                "error": f"A版失敗: {err_a}；B版失敗: {err_b}"}
    return _persist_pre_prediction(q_gas_post, ctx, pred_a, err_a, pred_b, err_b)
# === END: quant_engine.py (第 3 段 - 開市前推演引擎：三層規則 + 基準價格 + 即日與30D預測) ===



# === START: quant_engine.py (30D 自動結算) ===
def _parse_base_price(row):
    """Baseline price for 30D settlement: Base_Price column first, else
    parse the [基準 TK $X] / 現價 $X tag embedded in analysis text.
    Returns float > 0 or None (never fabricates)."""
    raw = row.get("Base_Price")
    try:
        val = float(str(raw).strip().lstrip("'")) if raw not in (None, "") else None
    except (TypeError, ValueError):
        val = None
    if val is not None and math.isfinite(val) and val > 0:
        return val
    patterns = [
        r"\[基準[^\]]*?\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
        r"基準價格[^$]{0,20}\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
        r"現價\s*[:：]?\s*\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
    ]
    for field in ("Pre_Analysis", "Pred_B_Analysis"):
        text = str(row.get(field) or "")
        for pat in patterns:
            m = re.search(pat, text)
            if m:
                try:
                    val = float(m.group(1).replace(",", ""))
                except ValueError:
                    continue
                if math.isfinite(val) and val > 0:
                    return val
    return None

def _fetch_daily_closes(ticker, start_date, end_date):
    """Yahoo daily closes between start/end (dates, ET). Returns
    ({date_iso: close}, error_str_or_None). Today's bar is excluded
    before 16:00 ET (provisional intraday price, not a close)."""
    t = str(ticker or "").strip().upper()
    try:
        p1 = int(datetime(start_date.year, start_date.month, start_date.day, tzinfo=ET_TZ).timestamp()) - 86400
        p2 = int(datetime(end_date.year, end_date.month, end_date.day, tzinfo=ET_TZ).timestamp()) + 2 * 86400
        y_host = "query1.finance." + "yahoo.com"
        enc_t = urllib.parse.quote(t, safe="")
        res = requests.get(
            f"https://{y_host}/v8/finance/chart/{enc_t}?period1={p1}&period2={p2}&interval=1d",
            headers={"User-Agent": "Mozilla/5.0"}, timeout=12).json()
        chart = (res or {}).get("chart") or {}
        if chart.get("error"):
            print(f"[quant] Yahoo history error {t}: {str(chart['error'])[:120]}", flush=True)
            return {}, "歷史報價服務暫時無法使用"
        result = chart.get("result") or []
        if not result:
            return {}, "無法取得歷史報價"
        r0 = result[0] or {}
        stamps = r0.get("timestamp") or []
        raw_c = ((r0.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
        now_et = datetime.now(ET_TZ)
        closes = {}
        for ts, c in zip(stamps, raw_c):
            if c is None:
                continue
            try:
                d = datetime.fromtimestamp(float(ts), tz=timezone.utc).astimezone(ET_TZ).date()
                val = float(c)
            except (TypeError, ValueError, OverflowError, OSError):
                continue
            if not math.isfinite(val) or val <= 0:
                continue
            if d > end_date:
                continue
            if d == now_et.date() and now_et.hour < 16:
                continue  # market not closed yet: not a final close
            closes[d.isoformat()] = val
        return closes, None
    except Exception as e:
        print(f"[quant] history fetch failed {t}: {type(e).__name__}", flush=True)
        return {}, "無法取得歷史報價"

def settle_due_30d(q_gas_get, q_gas_post, ticker=None):
    """Settle due 30D predictions in Stock_Logs.

    Due = Pred_30D_Target_Date <= today (ET), Actual_30D_Pct empty, and a
    30D prediction exists. Actual = close on target date (or first trading
    day after, never future / not-yet-closed) vs Base_Price. Idempotent:
    settled rows are untouched. Per-row errors are isolated.
    Returns {"settled": [...], "skipped": [...], "errors": [...]}.
    """
    summary = {"settled": [], "skipped": [], "errors": []}
    today = datetime.now(ET_TZ).date()
    want_tk = str(ticker or "").strip().upper() or None
    logs = q_gas_get("Stock_Logs") or []

    due = []
    for r in logs:
        tk = str(r.get("Ticker") or "").strip().upper()
        if not tk or (want_tk and tk != want_tk):
            continue
        if str(r.get("Actual_30D_Pct") or "").strip().strip("'") != "":
            continue  # already settled (or manually filled): untouched
        has_pred = (parse_pct_value(r.get("Pred_30D_Pct")) is not None
                    or parse_pct_value(r.get("Pred_B_30D_Pct")) is not None)
        if not has_pred:
            continue
        target_raw = str(r.get("Pred_30D_Target_Date") or "").strip()[:10]
        try:
            target = datetime.strptime(target_raw, "%Y-%m-%d").date()
        except ValueError:
            summary["skipped"].append({"ticker": tk, "date": str(r.get("Date") or "")[:10],
                                        "reason": f"到期日無效或缺失: {target_raw or '(空)'}"})
            continue
        if target > today:
            continue  # not due yet
        due.append((r, tk, target))

    # One history fetch per ticker covering its earliest due target.
    closes_by_tk, fetch_err_by_tk = {}, {}
    for tk in {tk for _, tk, _ in due}:
        start = min(t for _, k, t in due if k == tk)
        closes_by_tk[tk], fetch_err_by_tk[tk] = _fetch_daily_closes(tk, start, today)

    for r, tk, target in due:
        entry = {"ticker": tk, "date": str(r.get("Date") or "")[:10],
                 "target_date": target.isoformat(), "log_id": str(r.get("Log_ID") or "")}
        try:
            row_num = int(r.get("_row") or 0)
            if row_num < 2:
                summary["skipped"].append({**entry, "reason": "欠缺有效行號"})
                continue
            base = _parse_base_price(r)
            if base is None:
                summary["skipped"].append({**entry, "reason": "無 Base_Price 且分析文字解析唔到基準價"})
                continue
            if fetch_err_by_tk.get(tk):
                summary["errors"].append({**entry, "error": fetch_err_by_tk[tk]})
                continue
            closes = closes_by_tk.get(tk) or {}
            close_date = next((d for d in sorted(closes) if d >= target.isoformat()), None)
            if close_date is None:
                summary["skipped"].append({**entry, "reason": "到期日後未有已收市交易日數據，待下次結算"})
                continue
            close = closes[close_date]
            actual_pct = (close / base - 1.0) * 100.0
            actual_str = fmt_pct_str(actual_pct)
            upd = {"Actual_30D_Pct": f"'{actual_str}", "Updated_At": get_hkt_time_str()}
            if str(r.get("Base_Price") or "").strip() == "":
                upd["Base_Price"] = base  # backfill parsed baseline for audit
            _gas_post_checked(q_gas_post, {"sheet": "Stock_Logs", "action": "update",
                                           "row": row_num, "data": upd})
            summary["settled"].append({**entry, "base_price": base, "close": close,
                                        "close_date": close_date, "actual_30d_pct": actual_str})
        except Exception as e:
            print(f"[quant] settle row failed {tk}: {type(e).__name__}: {e}", flush=True)
            summary["errors"].append({**entry, "error": "結算寫入失敗，請稍後再試"})
    return summary
# === END: quant_engine.py (30D 自動結算) ===


# === START: quant_engine.py (第 4 段 - 收市覆盤：8小時突發新聞、判定[新聞催化]/[技術面]與L3驗證次數累加) ===
def _post_fetch_context(q_gas_get, tk, today_et):
    """Fetch everything post needs. Returns (ctx, early_result)."""
    # Idempotency first: a POST_DONE row means reflection already ran;
    # a cron retry must not re-verify L3 or append another new L3 rule.
    target_row = _find_log_row(q_gas_get("Stock_Logs") or [], today_et, tk)
    if _is_post_done(target_row):
        return None, _skip_result(tk, today_et, "already_done")
    today = datetime.strptime(today_et, "%Y-%m-%d").date()
    if today.weekday() >= 5:
        return None, _skip_result(tk, today_et, "weekend_et")
    cfg, _ = load_quant_config(q_gas_get)
    all_rules = load_quant_rules(q_gas_get)
    quote = fetch_quote_and_technicals(tk)
    if not quote.get("ok"):
        return None, {"ok": False, "ticker": tk, "error": quote.get("error") or "收市報價失敗"}
    guard = _trading_day_guard("post", quote, today)
    if guard:
        return None, _skip_result(tk, today_et, guard)
    ctx = {
        "today_et": today_et, "ticker": tk, "cfg": cfg,
        "all_rules": all_rules, "quote": quote, "target_row": target_row,
        "intraday_news": get_news_bundle(cfg, ticker=tk, intraday=True),
        "l3_candidates": [r for r in all_rules if r["layer"] == "L3" and r["target"] == tk],
    }
    return ctx, None

def _build_post_prompt(ctx):
    tk, target_row, quote = ctx["ticker"], ctx["target_row"], ctx["quote"]
    pre_pct_clean = fmt_pct_str(target_row.get("Pre_Pred_Pct", "")) if target_row else ""
    pre_b_pct_clean = fmt_pct_str(target_row.get("Pred_B_Pct", "")) if target_row else ""
    pre_info = (
        f"A版(L1+L2) 方向:{target_row.get('Pre_Pred_Dir','無')} | 幅度:{pre_pct_clean} | 依據:{target_row.get('Pre_Analysis','無')}\n"
        f"B版(L1+L2+L3) 方向:{target_row.get('Pred_B_Dir','無')} | 幅度:{pre_b_pct_clean} | 依據:{target_row.get('Pred_B_Analysis','無')}"
    ) if target_row else "今日無開市前紀錄"
    l3_list_txt = "\n".join([f"- {r['id']}: {r['content']} (目前驗證:{r['verify_count']}次)" for r in ctx["l3_candidates"]]) or "目前無第三層候選規則"
    hours = ctx["cfg"].get("news_lookback_hours") or "8"
    return (
        f"今日美東：{ctx['today_et']} | 標的：{tk} | 收市價：${quote['price']} | 實際收市漲跌：{quote['change_pct_str']}\n"
        f"【1. 開市前基準價格與預期】\n{pre_info}\n"
        f"【2. 盤中過去 {hours} 小時突發新聞頭條】\n{ctx['intraday_news']}\n"
        f"【3. 目前 {tk} 第三層(L3)待驗證規律清單】\n{l3_list_txt}\n"
        "請執行收市三維覆盤：\n"
        "A. 比對開市前預期與實際收市表現，分析差異原因，並嚴格判定主導原因為「新聞催化」或「技術面」。\n"
        "B. 檢查上述 L3 待驗證規律在今日走勢中是否應驗，輸出 verified_rule_ids（今日應驗的 RuleID 陣列）；"
        "同時輸出 failed_rule_ids（今日走勢明確違反/推翻的 L3 RuleID 陣列，無明確違反就留空陣列，唔好估）。\n"
        "C. 若今日出現可複用的價格/技術規律（非一次性突發新聞），提煉成一條精簡規則放入 new_l3_rule（否則留空字串）。\n"
        '只輸出純 JSON：{"driver":"新聞催化 或 技術面","post_analysis":"比對預期與實際收市的差異原因(含收市價參考)","lesson":"一句核心覆盤結論","verified_rule_ids":["R123"],"failed_rule_ids":[],"new_l3_rule":""}'
    )

def _call_post_reflection(prompt):
    """Returns (ai_res_or_None, engine, error_or_None)."""
    ai_call = ask_ai(prompt, system_prompt="你是量化三維覆盤引擎，只輸出合法JSON物件，全部使用繁體中文。", json_mode=True)
    ai_err = _ask_ai_error(ai_call)
    if ai_err:
        return None, "", f"AI覆盤失敗: {ai_err}"
    ai_res = safe_json_extract(ai_call.get("text", ""))
    if not isinstance(ai_res, dict):
        return None, "", "覆盤JSON解析失敗"
    return ai_res, str(ai_call.get("engine") or ""), None

def _apply_l3_updates(q_gas_get, q_gas_post, ctx, ai_res):
    """Verify/failed count updates + optional new L3. Returns error list."""
    tk = ctx["ticker"]
    write_errors = []
    raw_verified = ai_res.get("verified_rule_ids")
    verified_ids = set(raw_verified) if isinstance(raw_verified, (list, tuple, set)) else set()
    raw_failed = ai_res.get("failed_rule_ids")
    # Only candidate ids count; a rule listed as both verified and failed
    # is treated as verified (no deduction).
    failed_ids = (set(raw_failed) if isinstance(raw_failed, (list, tuple, set)) else set()) - verified_ids
    for r in ctx["l3_candidates"]:
        if r["id"] in verified_ids:
            save_res = save_quant_rule(
                q_gas_get, q_gas_post,
                rule_id=r["id"], layer="L3", target=tk,
                content=r["content"], verify_count=r["verify_count"] + 1, status="active"
            )
            if not save_res.get("ok"):
                write_errors.append(f"L3驗證次數更新失敗({r['id']})")
        elif r["id"] in failed_ids:
            save_res = save_quant_rule(
                q_gas_get, q_gas_post,
                rule_id=r["id"], layer="L3", target=tk,
                content=r["content"], verify_count=max(0, r["verify_count"] - 1), status="active"
            )
            if not save_res.get("ok"):
                write_errors.append(f"L3扣分更新失敗({r['id']})")
    new_l3 = str(ai_res.get("new_l3_rule") or "").strip()[:2000]
    if new_l3:
        save_res = save_quant_rule(
            q_gas_get, q_gas_post,
            rule_id="", layer="L3", target=tk,
            content=new_l3, verify_count=0, status="active"
        )
        if not save_res.get("ok"):
            write_errors.append("新增L3規則失敗")
    return write_errors

def _persist_post_reflection(q_gas_get, q_gas_post, ctx, ai_res, engine):
    tk, today_et, quote, target_row = ctx["ticker"], ctx["today_et"], ctx["quote"], ctx["target_row"]
    driver_tag = "新聞催化" if "新聞" in str(ai_res.get("driver") or "") else "技術面"
    actual_str = quote["change_pct_str"]
    upd_data = {
        "Post_Actual_Pct": f"'{actual_str}",
        "Post_Analysis": f"[收市 ${quote['price']}] [{driver_tag}] {ai_res.get('post_analysis','')}",
        "Reflection_Lesson": ai_res.get("lesson", ""),
        "Updated_At": get_hkt_time_str(),
        "Status": "POST_DONE",
        # Tail column: post engine never overwrites Engine (A) / Engine_B.
        "Engine_Post": engine,
    }
    log_id = str(target_row.get("Log_ID") or "").strip() if target_row else ""
    if not log_id:
        log_id = str(uuid.uuid4())
        upd_data["Log_ID"] = log_id
    try:
        if target_row and int(target_row.get("_row") or 0) >= 2:
            _gas_post_checked(q_gas_post, {"sheet": "Stock_Logs", "action": "update", "row": int(target_row["_row"]), "data": upd_data})
        else:
            upd_data.update({"Date": today_et, "Ticker": tk, "Log_ID": log_id})
            _gas_post_checked(q_gas_post, {"sheet": "Stock_Logs", "action": "append", "data": upd_data})
    except RuntimeError as e:
        return {"ok": False, "ticker": tk, "error": str(e)}

    write_errors = _apply_l3_updates(q_gas_get, q_gas_post, ctx, ai_res)

    # 30D auto-settlement for this ticker; failure must not fail reflection.
    try:
        settlement = settle_due_30d(q_gas_get, q_gas_post, ticker=tk)
    except Exception as e:
        print(f"[quant] post settle failed {tk}: {type(e).__name__}", flush=True)
        settlement = {"settled": [], "skipped": [], "errors": [{"ticker": tk, "error": "結算失敗，請稍後再試"}]}

    result = {
        "ok": not write_errors, "ticker": tk, "close_price": quote["price"],
        "actual_pct": actual_str, "driver": driver_tag, "reflection": ai_res,
        "log_id": log_id, "engine": engine, "engine_post": engine,
        "settlement_30d": settlement
    }
    if write_errors:
        result["error"] = "; ".join(write_errors)
    return result

def run_post_market_reflection(q_gas_get, q_gas_post, ticker, asset_category="STOCK"):
    today_et = get_et_date_str()
    tk = str(ticker or "").strip().upper()
    if not tk:
        return {"ok": False, "ticker": tk, "error": "Empty ticker"}
    ctx, early = _post_fetch_context(q_gas_get, tk, today_et)
    if early is not None:
        return early
    ai_res, engine, err = _call_post_reflection(_build_post_prompt(ctx))
    if err:
        return {"ok": False, "ticker": tk, "error": err}
    return _persist_post_reflection(q_gas_get, q_gas_post, ctx, ai_res, engine)

# === START: quant_engine.py (AI 估值 + 買入區 + 紅隊反證) ===
# Valuation is generated on the existing pre-market cron only (no manual
# button), at most VALUATION_MAX_PER_RUN tickers per run so the cron does
# not balloon: each valuation is two AI calls (freeze the conclusion,
# then a red-team pass that tries to refute it without changing numbers).
# Results are stored as Val_* tail columns on that day's Stock_Logs row
# (same GAS tail-column assumption as Pred_B_* / Engine_Post); the dash
# shows the latest valuation per ticker. Refresh cadence: weekly.
VALUATION_REFRESH_DAYS = 7
VALUATION_MAX_PER_RUN = 2
_VAL_FIELDS = ("Val_Low", "Val_Base", "Val_High", "Val_Margin_Pct",
               "Val_Buy_Low", "Val_Buy_High", "Val_Method", "Val_Thesis",
               "Val_RedTeam", "Val_RedTeam_Verdict", "Val_Date",
               "Val_Engine", "Val_RedTeam_Engine")


def _val_num(value):
    try:
        num = float(str(value).strip().lstrip("'").replace(",", ""))
    except (TypeError, ValueError, AttributeError):
        return None
    return num if math.isfinite(num) and num > 0 else None


def compute_buy_zone(fair_low, fair_base, margin_pct):
    """Buy zone = fair value discounted by the safety margin.
    Returns (buy_low, buy_high) rounded, or (None, None)."""
    if not fair_low or not fair_base or margin_pct is None:
        return None, None
    factor = 1.0 - (margin_pct / 100.0)
    if factor <= 0:
        return None, None
    return round(fair_low * factor, 2), round(fair_base * factor, 2)


def distance_to_buy_zone(price, buy_high):
    """% the price sits above the buy-zone top; <=0 means in the zone.
    None when either input is missing/invalid (never fabricated)."""
    p, b = _val_num(price), _val_num(buy_high)
    if p is None or b is None:
        return None
    return round((p / b - 1.0) * 100.0, 2)


def validate_valuation(raw, price):
    """Validate an AI valuation dict against the reference price.
    Returns (clean_dict_or_None, error_or_None). Sanity bounds keep a
    hallucinated number (e.g. 10x the price) out of the sheet."""
    if not isinstance(raw, dict):
        return None, "估值格式解析失敗"
    method = str(raw.get("method") or "").strip()[:60]
    thesis = str(raw.get("thesis") or "").strip()[:1200]
    if method.upper() == "N/A" or raw.get("applicable") is False:
        return {"applicable": False, "method": method or "N/A",
                "thesis": thesis}, None
    low = _val_num(raw.get("fair_low"))
    base = _val_num(raw.get("fair_base"))
    high = _val_num(raw.get("fair_high"))
    margin = parse_pct_value(raw.get("safety_margin_pct"))
    if low is None or base is None or high is None:
        return None, "估值缺少合理價 low/base/high"
    if not (low <= base <= high):
        return None, "估值 low/base/high 次序不正確"
    ref = _val_num(price)
    if ref is not None and not (0.2 * ref <= base <= 3.0 * ref):
        return None, "估值合理價偏離現價太遠，已拒絕寫入"
    if margin is None or not (0 <= margin <= 50):
        return None, "安全邊際超出範圍（0–50%）"
    buy_low, buy_high = compute_buy_zone(low, base, margin)
    return {
        "applicable": True, "fair_low": round(low, 2),
        "fair_base": round(base, 2), "fair_high": round(high, 2),
        "margin_pct": round(margin, 2), "buy_low": buy_low,
        "buy_high": buy_high, "method": method or "AI估值",
        "thesis": thesis,
    }, None


def parse_valuation_row(row):
    """Stock_Logs row dict -> valuation dict or None (no Val_Date)."""
    if not isinstance(row, dict):
        return None
    date = str(row.get("Val_Date") or "").strip()[:10]
    if not date:
        return None
    return {
        "date": date,
        "ticker": str(row.get("Ticker") or "").strip().upper(),
        "fair_low": _val_num(row.get("Val_Low")),
        "fair_base": _val_num(row.get("Val_Base")),
        "fair_high": _val_num(row.get("Val_High")),
        "margin_pct": parse_pct_value(row.get("Val_Margin_Pct")),
        "buy_low": _val_num(row.get("Val_Buy_Low")),
        "buy_high": _val_num(row.get("Val_Buy_High")),
        "method": str(row.get("Val_Method") or ""),
        "thesis": str(row.get("Val_Thesis") or ""),
        "redteam": str(row.get("Val_RedTeam") or ""),
        "redteam_verdict": str(row.get("Val_RedTeam_Verdict") or ""),
        "engine": str(row.get("Val_Engine") or ""),
        "redteam_engine": str(row.get("Val_RedTeam_Engine") or ""),
    }


def latest_valuations(logs):
    """ticker -> newest valuation dict from Stock_Logs rows."""
    out = {}
    for row in logs or []:
        val = parse_valuation_row(row)
        if not val or not val["ticker"]:
            continue
        cur = out.get(val["ticker"])
        if cur is None or val["date"] >= cur["date"]:
            out[val["ticker"]] = val
    return out


def _valuation_due(latest, today_et):
    if not latest:
        return True
    try:
        last = datetime.strptime(latest["date"], "%Y-%m-%d").date()
        today = datetime.strptime(today_et, "%Y-%m-%d").date()
    except (ValueError, KeyError):
        return True
    return (today - last).days >= VALUATION_REFRESH_DAYS


def _call_valuation(tk, asset_category, quote, cfg):
    """First pass: freeze a valuation conclusion. Returns
    (clean_or_None, engine, error_or_None)."""
    cat = str(asset_category or "STOCK").upper()
    if tk == "GC=F" or cat == "GOLD":
        # Gold has no cash flows: no DCF, no invented fair value.
        return ({"applicable": False, "method": "N/A",
                 "thesis": "黃金無現金流，唔做 DCF 估值；買入判斷睇技術面同宏觀，唔好用估值區間。"},
                "", None)
    kind = "指數 ETF（用指數盈利收益率／forward PE 區間估值，唔好當單一公司 DCF）" \
        if cat == "INDEX" or tk in ("SPY", "QQQ") else "上市公司（DCF／PE 倍數等基本面方法）"
    prompt = (
        f"標的：{tk}（{kind}）| 現價 ${quote['price']} | 昨收 ${quote['prev_close']} | "
        f"MA20:{_fmt_ma(quote.get('ma20'))} | MA50:{_fmt_ma(quote.get('ma50'))} | "
        f"MA200:{_fmt_ma(quote.get('ma200'))} | RSI14:{quote['rsi14'] if quote.get('rsi14') is not None else '數據不足'}\n"
        f"【額外分析原則】{cfg.get('custom_prompt_note') or ''}\n"
        "請俾出未來 12 個月合理價區間 fair_low / fair_base / fair_high（美元，同現價同一單位），"
        "同安全邊際 safety_margin_pct（0–50，數字，唔好加 % 號）：買入區 = 合理價打呢個折扣。"
        "method 簡述用咩估值方法；thesis 講明關鍵假設同不確定性，唔好扮有即時財報數據，"
        "唔肯定就擴闊區間。只輸出純 JSON："
        '{"fair_low":0,"fair_base":0,"fair_high":0,"safety_margin_pct":15,'
        '"method":"估值方法","thesis":"假設與不確定性"}'
    )
    ai_call = ask_ai(prompt, system_prompt="你是估值分析引擎，只輸出合法JSON物件，全部使用繁體中文。", json_mode=True)
    ai_err = _ask_ai_error(ai_call)
    if ai_err:
        return None, "", f"AI估值失敗: {ai_err}"
    clean, err = validate_valuation(safe_json_extract(ai_call.get("text", "")),
                                    quote["price"])
    if err:
        return None, str(ai_call.get("engine") or ""), err
    return clean, str(ai_call.get("engine") or ""), None


def _call_red_team(tk, quote, frozen):
    """Second pass: try to refute the frozen valuation. Numbers are
    read-only here. Returns (redteam_dict, engine); failure degrades to
    a stored note instead of losing the frozen valuation."""
    prompt = (
        f"標的：{tk} | 現價 ${quote['price']}\n"
        f"【已凍結估值結論，唔准改數字】合理價 low {frozen.get('fair_low')} / "
        f"base {frozen.get('fair_base')} / high {frozen.get('fair_high')}，"
        f"安全邊際 {frozen.get('margin_pct')}%，方法：{frozen.get('method')}，"
        f"論據：{frozen.get('thesis')}\n"
        "你係紅隊，專搵相反證據推翻呢個估值：假設邊度最脆弱、咩情況合理價會大幅低過 base、"
        "安全邊際夠唔夠。只輸出純 JSON："
        '{"verdict":"企得住/有保留/唔企得住","counter_evidence":"最強反方證據，簡短"}'
    )
    ai_call = ask_ai(prompt, system_prompt="你是紅隊驗證引擎，只輸出合法JSON物件，全部使用繁體中文。", json_mode=True)
    ai_err = _ask_ai_error(ai_call)
    if ai_err:
        return {"verdict": "未完成", "counter_evidence": f"紅隊未完成（{ai_err}），估值未經反方驗證。"}, ""
    res = safe_json_extract(ai_call.get("text", ""))
    if not isinstance(res, dict):
        return {"verdict": "未完成", "counter_evidence": "紅隊回覆解析失敗，估值未經反方驗證。"}, str(ai_call.get("engine") or "")
    verdict = str(res.get("verdict") or "").strip()
    if verdict not in ("企得住", "有保留", "唔企得住"):
        verdict = "有保留"
    return {"verdict": verdict,
            "counter_evidence": str(res.get("counter_evidence") or "").strip()[:1200]}, \
        str(ai_call.get("engine") or "")


def _persist_valuation(q_gas_get, q_gas_post, tk, today_et, frozen,
                       engine, redteam, redteam_engine):
    data = {
        "Val_Low": frozen.get("fair_low") or "",
        "Val_Base": frozen.get("fair_base") or "",
        "Val_High": frozen.get("fair_high") or "",
        "Val_Margin_Pct": frozen.get("margin_pct") if frozen.get("margin_pct") is not None else "",
        "Val_Buy_Low": frozen.get("buy_low") or "",
        "Val_Buy_High": frozen.get("buy_high") or "",
        "Val_Method": frozen.get("method") or "",
        "Val_Thesis": frozen.get("thesis") or "",
        "Val_RedTeam": (redteam or {}).get("counter_evidence") or "",
        "Val_RedTeam_Verdict": (redteam or {}).get("verdict") or "",
        "Val_Date": today_et,
        "Val_Engine": engine or "",
        "Val_RedTeam_Engine": redteam_engine or "",
    }
    existing = _find_log_row(q_gas_get("Stock_Logs") or [], today_et, tk)
    if existing and int(existing.get("_row") or 0) >= 2:
        _gas_post_checked(q_gas_post, {"sheet": "Stock_Logs", "action": "update",
                                       "row": int(existing["_row"]), "data": data})
    else:
        data.update({"Date": today_et, "Ticker": tk})
        _gas_post_checked(q_gas_post, {"sheet": "Stock_Logs", "action": "append",
                                       "data": data})
    return data


def run_valuation_update(q_gas_get, q_gas_post, watch_rows):
    """Weekly AI valuation for due tickers, oldest first, capped per run.
    Per-ticker failures are isolated and reported, never fatal."""
    today_et = get_et_date_str()
    cfg, _ = load_quant_config(q_gas_get)
    latest = latest_valuations(q_gas_get("Stock_Logs") or [])
    due = []
    for w in watch_rows or []:
        tk = str(w.get("Ticker") or "").strip().upper()
        if not tk:
            continue
        last = latest.get(tk)
        if _valuation_due(last, today_et):
            due.append((last["date"] if last else "", tk,
                        str(w.get("Asset_Type") or "STOCK")))
    due.sort()
    results = []
    for _last_date, tk, cat in due[:VALUATION_MAX_PER_RUN]:
        try:
            quote = fetch_quote_and_technicals(tk)
            if not quote.get("ok"):
                results.append({"ok": False, "ticker": tk,
                                "error": quote.get("error") or "報價失敗"})
                continue
            frozen, engine, err = _call_valuation(tk, cat, quote, cfg)
            if err or frozen is None:
                results.append({"ok": False, "ticker": tk, "error": err})
                continue
            # Freeze first, then red-team refutation (numbers read-only).
            if frozen.get("applicable"):
                redteam, rt_engine = _call_red_team(tk, quote, frozen)
            else:
                redteam = {"verdict": "不適用",
                           "counter_evidence": "估值不適用，無需紅隊反證。"}
                rt_engine = ""
            _persist_valuation(q_gas_get, q_gas_post, tk, today_et, frozen,
                               engine, redteam, rt_engine)
            results.append({
                "ok": True, "ticker": tk, "applicable": bool(frozen.get("applicable")),
                "fair_base": frozen.get("fair_base"),
                "buy_high": frozen.get("buy_high"),
                "distance_pct": distance_to_buy_zone(quote["price"],
                                                     frozen.get("buy_high")),
                "redteam_verdict": redteam.get("verdict"),
            })
        except Exception as e:
            print(f"[quant] valuation failed {tk}: {type(e).__name__}: {e}", flush=True)
            results.append({"ok": False, "ticker": tk, "error": "估值更新失敗，請稍後再試"})
    return {"updated": results,
            "due_remaining": max(0, len(due) - VALUATION_MAX_PER_RUN)}
# === END: quant_engine.py (AI 估值 + 買入區 + 紅隊反證) ===


def run_quant_cron(q_gas_get, q_gas_post, mode="pre"):
    if mode not in ("pre", "post", "settle"):
        return {"ok": False, "mode": mode, "error": "mode 只接受 pre / post / settle"}
    results = []
    if mode == "settle":
        try:
            results.append({"settlement_30d": settle_due_30d(q_gas_get, q_gas_post)})
        except Exception as e:
            print(f"[quant] cron settle failed: {type(e).__name__}: {e}", flush=True)
            results.append({"settlement_30d": {"settled": [], "skipped": [],
                                               "errors": [{"error": "結算失敗，請稍後再試"}]}})
        return {"ok": True, "mode": mode, "count": len(results), "details": results}
    # Weekend (ET): scheduled pre/post do nothing at all (incl. calendar
    # sync). Per-ticker guards in pre/post also cover weekday holidays.
    today_et = get_et_date_str()
    if datetime.strptime(today_et, "%Y-%m-%d").date().weekday() >= 5:
        return {"ok": True, "mode": mode, "skipped": True, "reason": "weekend_et",
                "date": today_et, "count": 0, "details": []}
    if mode == "pre":
        try:
            results.append({"calendar_sync": sync_online_calendar_engine(q_gas_get, q_gas_post, trigger_label="開市前自動排程")})
        except Exception as e:
            print(f"[quant] cron calendar sync failed: {type(e).__name__}: {e}", flush=True)
            results.append({"calendar_sync": {"ok": False, "error": "日曆同步失敗，請稍後再試"}})
    watch_rows = q_gas_get("Watchlist") or []
    for w in watch_rows:
        tk = str(w.get("Ticker") or "").strip().upper()
        if tk:
            cat = str(w.get("Asset_Type") or "STOCK").upper()
            fn = run_pre_market_prediction if mode == "pre" else run_post_market_reflection
            try:
                results.append(fn(q_gas_get, q_gas_post, tk, asset_category=cat))
            except Exception as e:
                print(f"[quant] cron {mode} failed {tk}: {type(e).__name__}: {e}", flush=True)
                results.append({"ok": False, "ticker": tk, "error": "執行失敗，請稍後再試"})
    if mode == "pre":
        # Weekly AI valuation + red-team, capped per run; failure here
        # never fails the predictions already written above.
        try:
            results.append({"valuation": run_valuation_update(
                q_gas_get, q_gas_post, watch_rows)})
        except Exception as e:
            print(f"[quant] cron valuation failed: {type(e).__name__}: {e}", flush=True)
            results.append({"valuation": {"updated": [],
                                          "error": "估值更新失敗，請稍後再試"}})
    if mode == "post":
        # Settle all due 30D rows (incl. tickers no longer on watchlist).
        try:
            results.append({"settlement_30d": settle_due_30d(q_gas_get, q_gas_post)})
        except Exception as e:
            print(f"[quant] cron post settle failed: {type(e).__name__}: {e}", flush=True)
            results.append({"settlement_30d": {"settled": [], "skipped": [],
                                               "errors": [{"error": "結算失敗，請稍後再試"}]}})
    return {"ok": True, "mode": mode, "count": len(results), "details": results}
# === END: quant_engine.py (第 4 段 - 收市覆盤：8小時突發新聞、判定[新聞催化]/[技術面]與L3驗證次數累加) ===
