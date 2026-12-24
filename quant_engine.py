# === START: quant_engine.py (第 1 段 - 報價指標、0.00%標準化、Quant_Rules三層讀寫與Quant_Config引擎) ===
import time
import urllib.parse
import xml.etree.ElementTree as ET
import requests
from datetime import datetime, timedelta, timezone
from shared_core import ask_ai, safe_json_extract

ET_TZ = timezone(timedelta(hours=-5))
HKT_TZ = timezone(timedelta(hours=8))

def get_et_date_str():
    return datetime.now(ET_TZ).strftime("%Y-%m-%d")

def get_et_time_str():
    return datetime.now(ET_TZ).strftime("%Y-%m-%d %H:%M")

def get_hkt_time_str():
    return datetime.now(HKT_TZ).strftime("%Y-%m-%d %H:%M HKT")

def fmt_pct_str(val):
    if val is None or str(val).strip() == "":
        return ""
    s = str(val).strip()
    try:
        if "%" in s:
            num = float(s.replace("%", "").replace("+", "").strip())
        else:
            num = float(s)
            if abs(num) < 0.5 and num != 0:
                num = num * 100.0
        sign = "+" if num > 0 else ""
        return f"{sign}{num:.2f}%"
    except Exception:
        return s

def calc_rsi(closes, period=14):
    if len(closes) < period + 1:
        return None
    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, len(closes))]
    ag, al = sum(gains[:period]) / period, sum(losses[:period]) / period
    for i in range(period, len(gains)):
        ag = (ag * (period - 1) + gains[i]) / period
        al = (al * (period - 1) + losses[i]) / period
    return 100.0 if al == 0 else round(100.0 - (100.0 / (1.0 + ag / al)), 2)

def fetch_quote_and_technicals(ticker):
    t = str(ticker or "").strip().upper()
    if not t:
        return {"ok": False, "ticker": t, "error": "Empty ticker"}
    closes, cur_p, prev_p = [], None, None
    try:
        y_host = "query1.finance." + "yahoo.com"
        res = requests.get(f"https://{y_host}/v8/finance/chart/{t}?range=1y&interval=1d", headers={"User-Agent": "Mozilla/5.0"}, timeout=12).json()
        r0 = (res.get("chart", {}).get("result") or [{}])[0]
        meta = r0.get("meta", {})
        cur_p = meta.get("regularMarketPrice")
        prev_p = meta.get("chartPreviousClose") or meta.get("previousClose")
        raw_c = (r0.get("indicators", {}).get("quote") or [{}])[0].get("close", [])
        closes = [float(c) for c in raw_c if c is not None]
    except Exception:
        pass
    if cur_p is None and closes:
        cur_p = closes[-1]
    if prev_p is None:
        prev_p = closes[-2] if len(closes) >= 2 else cur_p
    if cur_p is None:
        return {"ok": False, "ticker": t, "error": "無法取得報價"}
    cur_p, prev_p = round(float(cur_p), 2), round(float(prev_p), 2)
    chg = round(((cur_p - prev_p) / prev_p) * 100, 2) if prev_p else 0.0
    ma20 = round(sum(closes[-20:]) / len(closes[-20:]), 2) if len(closes) >= 5 else cur_p
    ma50 = round(sum(closes[-50:]) / len(closes[-50:]), 2) if len(closes) >= 10 else ma20
    ma200 = round(sum(closes[-200:]) / len(closes[-200:]), 2) if len(closes) >= 30 else ma50
    return {
        "ok": True, "ticker": t, "price": cur_p, "prev_close": prev_p,
        "change_pct": chg, "change_pct_str": f"{'+' if chg > 0 else ''}{chg:.2f}%",
        "ma20": ma20, "ma50": ma50, "ma200": ma200, "rsi14": calc_rsi(closes, 14)
    }

def calc_us_trade_fee(broker, asset_type, action, qty, price):
    b = str(broker or "Futu").strip().lower()
    atype, act = str(asset_type or "STOCK").upper(), str(action or "BUY").upper()
    q, p = abs(float(qty or 0)), abs(float(price or 0))
    if q <= 0 or "firstrade" in b or b == "ft":
        return 0.0
    if atype == "OPTION":
        return round(max(0.99, 0.65 * q) + 0.30 * q + 0.03 * q + (0.002 * q if act in ("SELL", "STO", "STC") else 0.0), 2)
    sec = round(q * p * 0.0000278, 2) if act == "SELL" else 0.0
    taf = min(8.30, round(0.000166 * q, 2)) if act == "SELL" else 0.0
    return round(max(0.99, 0.0049 * q) + max(1.00, 0.005 * q) + sec + taf, 2)

DEFAULT_QUANT_CONFIG = {
    "news_lookback_hours": ("8", "收市覆盤抓取盤中突發新聞時數"),
    "promote_threshold": ("3", "第三層規則建議升級至第二層的驗證次數門檻"),
    "news_keywords": ("Federal Reserve, FOMC, CPI, PCE, Gold, US Stock Market, Tech Stocks", "環球新聞搜尋關鍵字"),
    "custom_prompt_note": ("分析必須結合當刻基準指數、未來日曆及觀察股催化劑，避免被單日雜訊誤導。", "額外給 AI 的分析原則提示")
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

def save_quant_config_item(q_gas_get, q_gas_post, key, value, desc=""):
    _, row_map = load_quant_config(q_gas_get)
    now_hkt = get_hkt_time_str()
    def_desc = DEFAULT_QUANT_CONFIG.get(key, ("", ""))[1]
    data = {"Key": key, "Value": str(value).strip(), "Description": desc or def_desc, "UpdatedAt": now_hkt}
    if key in row_map and row_map[key] >= 2:
        q_gas_post({"sheet": "Quant_Config", "action": "update", "row": row_map[key], "data": data})
    else:
        q_gas_post({"sheet": "Quant_Config", "action": "append", "data": data})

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
            "row_id": f"Quant_Rules:{r.get('_row', '')}",
            "id": rid or f"R_{r.get('_row', '')}",
            "layer": layer or "L1",
            "target": target or "ALL",
            "content": content,
            "verify_count": v_cnt,
            "status": status,
            "updated_at": updated
        })
    return out
# === END: quant_engine.py (第 1 段 - 報價指標、0.00%標準化、Quant_Rules三層讀寫與Quant_Config引擎) ===

# === START: quant_engine.py (第 2 段 - 三層規則CRUD與升級、RSS新聞、中文日曆與觀察股聯動) ===
def save_quant_rule(q_gas_get, q_gas_post, rule_id="", layer="L1", target="ALL", content="", verify_count=1, status="active"):
    rules = load_quant_rules(q_gas_get)
    now_hkt = get_hkt_time_str()
    clean_layer = str(layer or "L1").strip().upper()
    clean_target = "ALL" if clean_layer == "L1" else (str(target or "US").strip().upper() or "US")
    clean_content = str(content or "").strip()
    if not clean_content:
        return {"ok": False, "error": "規則內容不能為空"}

    target_r = next((x for x in rules if x["id"] == rule_id), None) if rule_id else None
    new_rid = rule_id or f"R{int(time.time() * 1000) % 1000000}"
    row_dict = {
        "RuleID": new_rid,
        "Layer (L1/L2/L3)": clean_layer,
        "Target (ALL/US/GOLD/個股代號)": clean_target,
        "Content": clean_content,
        "VerifyCount": int(verify_count),
        "Status (active/archived)": status,
        "UpdatedAt": now_hkt
    }
    if target_r and target_r["row"] >= 2:
        q_gas_post({"sheet": "Quant_Rules", "action": "update", "row": target_r["row"], "data": row_dict})
    else:
        q_gas_post({"sheet": "Quant_Rules", "action": "append", "data": row_dict})
    return {"ok": True, "id": new_rid}

def promote_rule_to_l2(q_gas_get, q_gas_post, rule_id):
    rules = load_quant_rules(q_gas_get)
    target_r = next((x for x in rules if x["id"] == rule_id), None)
    if not target_r or target_r["row"] < 2:
        return {"ok": False, "error": "找不到該規則"}
    new_target = target_r["target"] if target_r["target"] != "ALL" else "US"
    row_dict = {
        "RuleID": target_r["id"],
        "Layer (L1/L2/L3)": "L2",
        "Target (ALL/US/GOLD/個股代號)": new_target,
        "Content": target_r["content"],
        "VerifyCount": target_r["verify_count"],
        "Status (active/archived)": "active",
        "UpdatedAt": get_hkt_time_str()
    }
    q_gas_post({"sheet": "Quant_Rules", "action": "update", "row": target_r["row"], "data": row_dict})
    return {"ok": True}

def delete_quant_rule(q_gas_get, q_gas_post, rule_id):
    rules = load_quant_rules(q_gas_get)
    target_r = next((x for x in rules if x["id"] == rule_id), None)
    if not target_r or target_r["row"] < 2:
        return {"ok": False, "error": "找不到該規則"}
    q_gas_post({"sheet": "Quant_Rules", "action": "delete", "row": target_r["row"]})
    return {"ok": True}

def fetch_rss_news(query, limit=6, window="1d"):
    if not query:
        return []
    q = urllib.parse.quote(f"{query} when:{window}")
    g_host = "news." + "google.com"
    url = f"https://{g_host}/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
    out = []
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        if r.status_code == 200:
            root = ET.fromstring(r.content)
            for item in root.findall(".//item")[:limit]:
                t = item.find("title")
                p = item.find("pubDate")
                if t is not None and t.text:
                    ts = p.text[:22] if (p is not None and p.text) else ""
                    out.append(f"- {t.text.strip()} [{ts}]")
    except Exception as e:
        out.append(f"- [新聞讀取異常: {str(e)[:30]}]")
    return out

def get_news_bundle(cfg, ticker="", intraday=False):
    hours = str(cfg.get("news_lookback_hours") or "8").strip()
    kw = cfg.get("news_keywords") or "Federal Reserve, FOMC, CPI, Gold, US Stock Market"
    win = f"{hours}h" if intraday else "1d"
    g_news = fetch_rss_news(kw, limit=7, window=win)
    txt = f"【環球財經新聞({'盤中' + hours + '小時突發' if intraday else '過去24小時'})】\n" + ("\n".join(g_news) if g_news else "無")
    if ticker:
        t_news = fetch_rss_news(f"{ticker} stock OR market news", limit=4, window=win)
        if t_news:
            txt += f"\n【{ticker} 相關新聞】\n" + "\n".join(t_news)
    return txt

def get_upcoming_catalysts_and_watchlist(cal_rows, watchlist_rows, days_ahead=14):
    today_dt = datetime.now(ET_TZ).date()
    end_dt = today_dt + timedelta(days=days_ahead)
    watch_tks = [str(w.get("Ticker") or "").strip().upper() for w in (watchlist_rows or []) if str(w.get("Ticker") or "").strip()]
    cal_lines = []
    for r in (cal_rows or []):
        try:
            ev_dt = datetime.strptime(str(r.get("Date") or "")[:10], "%Y-%m-%d").date()
        except Exception:
            continue
        if today_dt - timedelta(days=1) <= ev_dt <= end_dt:
            tk = str(r.get("Ticker") or "MACRO").upper()
            cal_lines.append(f"- [{ev_dt}] [{tk}] {r.get('Title','')} ({r.get('Impact_Note','')})")
    cal_txt = "\n".join(cal_lines) if cal_lines else "未來14日暫無已登錄重要日曆事件。"
    watch_txt = ", ".join(watch_tks) if watch_tks else "無"
    return cal_txt, watch_txt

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
    macro_ai = safe_json_extract(ask_ai(macro_prompt, system_prompt="只輸出合法JSON陣列，所有文字必須為繁體中文。", json_mode=True).get("text", ""))
    if isinstance(macro_ai, list):
        for ev in macro_ai:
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
    for w in watchlist[:15]:
        tk = str(w.get("Ticker") or "").strip().upper()
        if not tk or tk in ("SPY", "QQQ", "GC=F"):
            continue
        try:
            rj = requests.get(f"https://{y_host}/v10/finance/quoteSummary/{tk}?modules=calendarEvents", headers={"User-Agent": "Mozilla/5.0"}, timeout=8).json()
            e_list = rj.get("quoteSummary", {}).get("result", [{}])[0].get("calendarEvents", {}).get("earnings", {}).get("earningsDate", [])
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
        except Exception:
            pass

    if new_rows:
        res = q_gas_post({"sheet": "Catalyst_Calendar", "action": "append", "data": new_rows})
        if res.get("status") != "success":
            errs.append(f"GAS寫入異常:{res.get('message','')[:20]}")

    status_msg = f"⚠️ {now_hkt} ({trigger_label}) | 異常: {'; '.join(errs)}" if (errs and not new_rows) else f"✅ {now_hkt} ({trigger_label}) | 新增 {len(new_rows)} 筆中文事件"
    save_quant_config_item(q_gas_get, q_gas_post, "cal_sync_status", status_msg, desc="日曆最後同步狀態")
    return {"ok": True, "added": len(new_rows), "status_msg": status_msg}
# === END: quant_engine.py (第 2 段 - 三層規則CRUD與升級、RSS新聞、中文日曆與觀察股聯動) ===


# === START: quant_engine.py (第 3 段 - 開市前推演引擎：三層規則 + 基準指數 + 觀察股與中文日曆) ===
def _target_key_from_asset(ticker, asset_category):
    cat = str(asset_category or "").upper()
    tk = str(ticker or "").upper()
    if "GOLD" in cat or tk == "GC=F":
        return "GOLD", "黃金 (GC=F)"
    if "INDEX" in cat or "MARKET" in cat or tk in ("SPY", "QQQ"):
        return "US", "美股大市 (SPY)"
    return tk, f"觀察股 ({tk})"

def _format_rules_for_prompt(all_rules, target_key):
    l1 = [f"- [{r['id']}] {r['content']}" for r in all_rules if r["layer"] == "L1"]
    l2 = [f"- [{r['id']}] {r['content']}" for r in all_rules if r["layer"] == "L2" and r["target"] in (target_key, "STOCK" if target_key not in ("US", "GOLD") else target_key)]
    l3 = [f"- [{r['id']}] (已驗證 {r['verify_count']} 次) {r['content']}" for r in all_rules if r["layer"] == "L3" and r["target"] in (target_key, "ALL")]
    return (
        "【第一層：Macro 全域鐵律 (Applied for All)】\n" + ("\n".join(l1) if l1 else "無") + "\n\n"
        + f"【第二層：{target_key} 主體專屬規則】\n" + ("\n".join(l2) if l2 else "無") + "\n\n"
        + "【第三層：每日覆盤實驗室候選規則 (參考驗證中)】\n" + ("\n".join(l3) if l3 else "無")
    )

def run_pre_market_prediction(q_gas_get, q_gas_post, ticker, asset_category="STOCK"):
    today_et = get_et_date_str()
    cfg, _ = load_quant_config(q_gas_get)
    all_rules = load_quant_rules(q_gas_get)
    target_key, cat_label = _target_key_from_asset(ticker, asset_category)

    quote = fetch_quote_and_technicals(ticker)
    if not quote.get("ok"):
        return {"ok": False, "error": quote.get("error", "報價失敗")}

    cal_rows = q_gas_get("Catalyst_Calendar") or []
    watch_rows = q_gas_get("Watchlist") or []
    cal_txt, watch_txt = get_upcoming_catalysts_and_watchlist(cal_rows, watch_rows, days_ahead=14)
    news_txt = get_news_bundle(cfg, ticker=ticker, intraday=False)
    rules_prompt_block = _format_rules_for_prompt(all_rules, target_key)
    custom_note = cfg.get("custom_prompt_note") or ""

    prompt = (
        f"今日美東日期：{today_et} | 分析標的：{ticker} ({cat_label})\n"
        f"【出 Record 當刻基準報價】{ticker} 現價: ${quote['price']} (昨收: ${quote['prev_close']}, 變動: {quote['change_pct_str']}) | "
        f"MA20:${quote['ma20']} | MA50:${quote['ma50']} | MA200:${quote['ma200']} | RSI14:{quote['rsi14']}\n"
        f"【當前觀察股清單 (分析必須一併考慮觀察股動向與財報影響)】{watch_txt}\n"
        f"【未來 14 日中文重要日曆 (宏觀 + 觀察股財報)】\n{cal_txt}\n"
        f"{news_txt}\n"
        f"{rules_prompt_block}\n"
        f"【額外分析原則】{custom_note}\n"
        "請綜合以上三層規則、基準指數、重要日曆與觀察股催化，輸出繁體中文分析。\n"
        "注意：pct_1d 與 pct_30d 必須嚴格為 0.00% 格式（例如 +0.45% 或 -1.20%）。\n"
        '只輸出純 JSON 物件：{"dir_1d":"升/跌/震盪","pct_1d":"+0.45%","analysis_1d":"結合新聞、日曆與觀察股的精簡分析",'
        '"dir_30d":"升/跌/震盪","pct_30d":"+2.50%","analysis_30d":"30日波段趨勢分析"}'
    )
    ai_res = safe_json_extract(ask_ai(prompt, system_prompt="你是量化投資推演引擎，只輸出合法JSON物件，全部使用繁體中文。", json_mode=True).get("text", ""))
    if not isinstance(ai_res, dict):
        return {"ok": False, "error": "AI推演格式解析失敗"}

    pct_1d_fmt = fmt_pct_str(ai_res.get("pct_1d") or "+0.00%")
    pct_30d_fmt = fmt_pct_str(ai_res.get("pct_30d") or "+0.00%")
    dir_1d = str(ai_res.get("dir_1d") or "震盪").strip()
    ref_tag = f"[基準 {ticker} ${quote['price']}]"

    is_mkt = target_key in ("US", "GOLD")
    sheet = "Market_Logs" if is_mkt else "Stock_Logs"
    key_col = "Category" if is_mkt else "Ticker"
    key_val = "MARKET" if target_key == "US" else ("GOLD" if target_key == "GOLD" else ticker.upper())

    combined_analysis = (
        f"{ref_tag} [1D預測 {dir_1d} {pct_1d_fmt} | 30D {ai_res.get('dir_30d','')} {pct_30d_fmt}] "
        f"{ai_res.get('analysis_1d','')} || [30D波段] {ai_res.get('analysis_30d','')}"
    )
    row_data = {
        "Date": today_et,
        key_col: key_val,
        "Pre_Pred_Dir": dir_1d,
        "Pre_Pred_Pct": f"'{pct_1d_fmt}",
        "Pre_Analysis": combined_analysis,
        "Updated_At": get_hkt_time_str(),
        "Status": "PRE_DONE"
    }
    q_gas_post({"sheet": sheet, "action": "append", "data": row_data})
    return {"ok": True, "ticker": ticker, "ref_price": quote["price"], "prediction": ai_res}
# === END: quant_engine.py (第 3 段 - 開市前推演引擎：三層規則 + 基準指數 + 觀察股與中文日曆) ===

# === START: quant_engine.py (第 4 段 - 收市覆盤：8小時突發新聞歸因 + 第三層驗證次數累加與排程) ===
def run_post_market_reflection(q_gas_get, q_gas_post, ticker, asset_category="STOCK"):
    today_et = get_et_date_str()
    cfg, _ = load_quant_config(q_gas_get)
    all_rules = load_quant_rules(q_gas_get)
    target_key, cat_label = _target_key_from_asset(ticker, asset_category)

    quote = fetch_quote_and_technicals(ticker)
    if not quote.get("ok"):
        return {"ok": False, "error": "收市報價失敗"}

    is_mkt = target_key in ("US", "GOLD")
    sheet = "Market_Logs" if is_mkt else "Stock_Logs"
    key_col = "Category" if is_mkt else "Ticker"
    key_val = "MARKET" if target_key == "US" else ("GOLD" if target_key == "GOLD" else ticker.upper())

    logs = q_gas_get(sheet) or []
    target_row = next((r for r in reversed(logs) if str(r.get("Date", ""))[:10] == today_et and str(r.get(key_col, "")).upper() == key_val), None)
    pre_pct_clean = fmt_pct_str(target_row.get("Pre_Pred_Pct", "")) if target_row else ""
    pre_info = f"方向:{target_row.get('Pre_Pred_Dir','無')} | 幅度:{pre_pct_clean} | 依據:{target_row.get('Pre_Analysis','無')}" if target_row else "今日無開市前紀錄"

    intraday_news = get_news_bundle(cfg, ticker=ticker, intraday=True)
    l3_candidates = [r for r in all_rules if r["layer"] == "L3" and r["target"] in (target_key, "ALL")]
    l3_list_txt = "\n".join([f"- {r['id']}: {r['content']} (目前驗證:{r['verify_count']}次)" for r in l3_candidates]) or "目前無第三層候選規則"
    hours = cfg.get("news_lookback_hours") or "8"

    prompt = (
        f"今日美東：{today_et} | 標的：{ticker} ({cat_label}) | 收市價：${quote['price']} | 實際收市漲跌：{quote['change_pct_str']}\n"
        f"【1. 開市前基準價與預測】\n{pre_info}\n"
        f"【2. 盤中過去 {hours} 小時突發新聞頭條】\n{intraday_news}\n"
        f"【3. 目前第三層(L3)待驗證規則清單】\n{l3_list_txt}\n"
        "請執行收市三維覆盤：\n"
        "A. 比較開市前預期與實際收市表現，結合盤中突發新聞找出差異原因。\n"
        "B. 檢查上述 L3 待驗證規則在今日走勢中是否應驗，輸出 verified_rule_ids（今日應驗的 RuleID 陣列）。\n"
        "C. 若今日出現偏差且並非一次性突發黑天鵝新聞，提煉一條可複用的新候選規則放入 new_l3_rule（否則留空字串）。\n"
        '只輸出純 JSON：{"cause_type":"突發新聞主導 / 技術與結構偏差 / 預測準確","post_analysis":"差異原因詳細覆盤(含收市價參考)","lesson":"一句核心結論","verified_rule_ids":["R123"],"new_l3_rule":""}'
    )
    ai_res = safe_json_extract(ask_ai(prompt, system_prompt="你是量化三維覆盤引擎，只輸出合法JSON物件，全部使用繁體中文。", json_mode=True).get("text", ""))
    if not isinstance(ai_res, dict):
        return {"ok": False, "error": "覆盤JSON解析失敗"}

    actual_str = quote["change_pct_str"]
    upd_data = {
        "Post_Actual_Pct": f"'{actual_str}",
        "Post_Analysis": f"[收市 ${quote['price']}] [{ai_res.get('cause_type','')}] {ai_res.get('post_analysis','')}",
        "Reflection_Lesson": ai_res.get("lesson", ""),
        "Updated_At": get_hkt_time_str(),
        "Status": "POST_DONE"
    }
    if target_row and int(target_row.get("_row") or 0) >= 2:
        q_gas_post({"sheet": sheet, "action": "update", "row": int(target_row["_row"]), "data": upd_data})
    else:
        upd_data.update({"Date": today_et, key_col: key_val})
        q_gas_post({"sheet": sheet, "action": "append", "data": upd_data})

    verified_ids = set(ai_res.get("verified_rule_ids") or [])
    for r in l3_candidates:
        if r["id"] in verified_ids:
            save_quant_rule(
                q_gas_get, q_gas_post,
                rule_id=r["id"], layer="L3", target=r["target"],
                content=r["content"], verify_count=r["verify_count"] + 1, status="active"
            )

    new_l3 = str(ai_res.get("new_l3_rule") or "").strip()
    if new_l3:
        save_quant_rule(
            q_gas_get, q_gas_post,
            rule_id="", layer="L3", target=target_key,
            content=new_l3, verify_count=1, status="active"
        )

    return {"ok": True, "ticker": ticker, "close_price": quote["price"], "actual_pct": actual_str, "reflection": ai_res}

def run_quant_cron(q_gas_get, q_gas_post, mode="pre"):
    results = []
    if mode == "pre":
        results.append({"calendar_sync": sync_online_calendar_engine(q_gas_get, q_gas_post, trigger_label="開市前自動排程")})
    targets = [("SPY", "INDEX"), ("GC=F", "GOLD")]
    for w in (q_gas_get("Watchlist") or []):
        tk = str(w.get("Ticker") or "").strip().upper()
        if tk and tk not in ("SPY", "GC=F"):
            targets.append((tk, str(w.get("Asset_Type") or "STOCK").upper()))
    fn = run_pre_market_prediction if mode == "pre" else run_post_market_reflection
    for tk, cat in targets:
        results.append(fn(q_gas_get, q_gas_post, tk, asset_category=cat))
    return {"ok": True, "mode": mode, "count": len(results), "details": results}
# === END: quant_engine.py (第 4 段 - 收市覆盤：8小時突發新聞歸因 + 第三層驗證次數累加與排程) ===

