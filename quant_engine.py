# === START: quant_engine_base.py (基礎引入、雙源報價、技術指標、手續費與日曆篩選) ===
from shared_core import ask_ai, safe_json_extract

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
    lo30, hi30 = (round(min(closes[-22:]), 2), round(max(closes[-22:]), 2)) if closes else (cur_p, cur_p)
    return {
        "ok": True, "ticker": t, "price": cur_p, "prev_close": prev_p, "change_pct": chg,
        "ma20": ma20, "ma50": ma50, "ma200": ma200, "range_30d": f"${lo30}-${hi30}", "rsi14": calc_rsi(closes, 14)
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

def get_upcoming_catalysts(cal_rows, ticker="MACRO", days_ahead=7):
    today_dt = datetime.now(ET_TZ).date()
    end_dt = today_dt + timedelta(days=days_ahead)
    out = []
    for r in (cal_rows or []):
        try:
            ev_dt = datetime.strptime(str(r.get("Date") or "")[:10], "%Y-%m-%d").date()
        except Exception:
            continue
        if today_dt - timedelta(days=1) <= ev_dt <= end_dt and str(r.get("Ticker") or "MACRO").upper() in ("MACRO", ticker.upper()):
            out.append(f"- [{ev_dt}] {r.get('Ticker','')}: {r.get('Title','')} ({r.get('Impact_Note','')})")
    return "\n".join(out) if out else "未來區間內暫無重大日曆事件。"
# === END: quant_engine_base.py ===



# === START: quant_engine_part1.py (動態規則讀寫 + 財經新聞RSS) ===
import urllib.parse
import xml.etree.ElementTree as ET
import requests
from datetime import datetime, timedelta, timezone

ET_TZ = timezone(timedelta(hours=-5))
HKT_TZ = timezone(timedelta(hours=8))

def get_et_date_str():
    return datetime.now(ET_TZ).strftime("%Y-%m-%d")

def get_et_time_str():
    return datetime.now(ET_TZ).strftime("%Y-%m-%d %H:%M")

def get_hkt_time_str():
    return datetime.now(HKT_TZ).strftime("%Y-%m-%d %H:%M HKT")

def get_hkt_time_str():
    return datetime.now(HKT_TZ).strftime("%Y-%m-%d %H:%M HKT")

def load_system_rules_dict(q_gas_get):
    rows = q_gas_get("System_Rules") or []
    rules, row_map = {}, {}
    for r in rows:
        k = str(r.get("Rule_Key") or "").strip()
        if k:
            row_map[k] = int(r.get("_row") or 0)
            rules[k] = str(r.get("Rule_Value") or "").strip()
    return rules, row_map

def save_system_rule_item(q_gas_get, q_gas_post, rule_key, rule_value, bump_ts=False):
    _, row_map = load_system_rules_dict(q_gas_get)
    now_hkt = get_hkt_time_str()
    data = {"Rule_Key": rule_key, "Rule_Value": str(rule_value), "Updated_At": now_hkt}
    if rule_key in row_map and row_map[rule_key] >= 2:
        q_gas_post({"sheet": "System_Rules", "action": "update", "row": row_map[rule_key], "data": data})
    else:
        q_gas_post({"sheet": "System_Rules", "action": "append", "data": data})
    if bump_ts and rule_key != "RULES_LAST_UPDATED":
        save_system_rule_item(q_gas_get, q_gas_post, "RULES_LAST_UPDATED", now_hkt, bump_ts=False)

def fetch_rss_news(query, limit=6, window="1d"):
    if not query:
        return []
    q = urllib.parse.quote(f"{query} when:{window}")
    url = f"https://google.com{q}&hl=en-US&gl=US&ceid=US:en"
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

def get_news_bundle(rules, ticker="", intraday=False):
    limit = int(float(rules.get("NEWS_LIMIT") or 6))
    kw = rules.get("NEWS_KEYWORDS") or "Federal Reserve, FOMC, CPI, Gold, US Stock Market"
    win = "8h" if intraday else "1d"
    g_news = fetch_rss_news(kw, limit=limit, window=win)
    txt = f"【環球財經新聞({'盤中8h' if intraday else '24h'})】\n" + ("\n".join(g_news) if g_news else "無")
    if ticker:
        t_news = fetch_rss_news(f"{ticker} stock OR market news", limit=4, window=win)
        if t_news:
            txt += f"\n【{ticker} 相關新聞】\n" + "\n".join(t_news)
    return txt
# === END: quant_engine_part1.py ===

# === START: quant_engine_part2.py (自動同步日曆 + 兩層規則分類器) ===
def get_layer_rule_keys(asset_category):
    cat = str(asset_category or "").upper()
    if "GOLD" in cat or "GC=F" in cat:
        return "L1_GLOBAL_1D", "L1_GLOBAL_30D", "L2_GOLD_1D", "L2_GOLD_30D", "黃金(GC=F)"
    if "INDEX" in cat or cat in ("SPY", "QQQ"):
        return "L1_GLOBAL_1D", "L1_GLOBAL_30D", "L2_INDEX_1D", "L2_INDEX_30D", "美股大市(SPY/QQQ)"
    return "L1_GLOBAL_1D", "L1_GLOBAL_30D", "L2_STOCK_1D", "L2_STOCK_30D", "觀察個股"

def sync_online_calendar_engine(q_gas_get, q_gas_post, trigger_label="自動排程"):
    today_et = get_et_date_str()
    now_hkt = get_hkt_time_str()
    cal_rows = q_gas_get("Catalyst_Calendar") or []
    watchlist = q_gas_get("Watchlist") or []
    existing = {f"{str(r.get('Date',''))[:10]}_{str(r.get('Title',''))[:16]}" for r in cal_rows}
    new_rows, errs = [], []

    macro_prompt = (
        f"Today is {today_et}. List major US macro events (FOMC, CPI, Core PCE, NFP) in the next 30 days. "
        'Output pure JSON array only: [{"Date":"YYYY-MM-DD","Ticker":"MACRO","Event_Type":"MACRO","Title":"Event Name","Impact_Note":"High Volatility"}]'
    )
    macro_ai = safe_json_extract(ask_ai(macro_prompt, system_prompt="Output valid JSON array only.", json_mode=True).get("text", ""))
    if isinstance(macro_ai, list):
        for ev in macro_ai:
            d, title = str(ev.get("Date") or "")[:10], str(ev.get("Title") or "").strip()
            k = f"{d}_{title[:16]}"
            if d >= today_et and title and k not in existing:
                existing.add(k)
                new_rows.append({"Date": d, "Ticker": "MACRO", "Event_Type": "MACRO", "Title": title, "Impact_Note": str(ev.get("Impact_Note") or "宏觀催化")})
    else:
        errs.append("宏觀日曆解析空值")

    y_host = "query1.finance." + "yahoo.com"
    for w in watchlist[:12]:
        tk = str(w.get("Ticker") or "").strip().upper()
        if not tk or tk in ("SPY", "QQQ", "GC=F"):
            continue
        try:
            rj = requests.get(f"https://{y_host}/v10/finance/quoteSummary/{tk}?modules=calendarEvents", headers={"User-Agent": "Mozilla/5.0"}, timeout=8).json()
            e_list = rj.get("quoteSummary", {}).get("result", [{}])[0].get("calendarEvents", {}).get("earnings", {}).get("earningsDate", [])
            if e_list:
                ed = str(e_list[0].get("fmt") or "")[:10]
                etitle = f"{tk} Earnings 季度財報"
                k = f"{ed}_{etitle[:16]}"
                if ed >= today_et and k not in existing:
                    existing.add(k)
                    new_rows.append({"Date": ed, "Ticker": tk, "Event_Type": "EARNINGS", "Title": etitle, "Impact_Note": "Yahoo財報日"})
        except Exception:
            pass

    if new_rows:
        res = q_gas_post({"sheet": "Catalyst_Calendar", "action": "append", "data": new_rows})
        if res.get("status") != "success":
            errs.append(f"GAS寫入異常:{res.get('message','')[:20]}")

    status_msg = f"⚠️ {now_hkt} ({trigger_label}) | 異常: {'; '.join(errs)}" if (errs and not new_rows) else f"✅ {now_hkt} ({trigger_label}) | 新增 {len(new_rows)} 筆未來事件"
    save_system_rule_item(q_gas_get, q_gas_post, "CAL_SYNC_STATUS", status_msg, bump_ts=False)
    return {"ok": True, "added": len(new_rows), "status_msg": status_msg}
# === END: quant_engine_part2.py ===

# === START: quant_engine_part3.py (開市前新聞 + 日曆 + 兩層鐵律推演) ===
def run_pre_market_prediction(q_gas_get, q_gas_post, ticker, asset_category="STOCK"):
    today_et = get_et_date_str()
    rules, _ = load_system_rules_dict(q_gas_get)
    l1_1d, l1_30d, l2_1d, l2_30d, cat_label = get_layer_rule_keys(asset_category)
    quote = fetch_quote_and_technicals(ticker)
    if not quote.get("ok"):
        return {"ok": False, "error": quote.get("error", "報價失敗")}

    cal_rows = q_gas_get("Catalyst_Calendar") or []
    cal_1d = get_upcoming_catalysts(cal_rows, ticker=ticker, days_ahead=3)
    cal_30d = get_upcoming_catalysts(cal_rows, ticker=ticker, days_ahead=30)
    news_txt = get_news_bundle(rules, ticker=ticker, intraday=False)

    prompt = (
        f"今日美東日期：{today_et} | 標的：{ticker} ({cat_label})\n"
        f"【即時技術面】現價:${quote['price']} (昨收:{quote['prev_close']}, 變動:{quote['change_pct']}%) | "
        f"MA20:${quote['ma20']} | MA50:${quote['ma50']} | MA200:${quote['ma200']} | RSI14:{quote['rsi14']}\n"
        f"{news_txt}\n"
        f"【未來3日催化日曆】\n{cal_1d}\n【未來30日催化日曆】\n{cal_30d}\n"
        f"【第一層：全域鐵律(Apply For All)】\n- 1D: {rules.get(l1_1d) or '無'}\n- 30D: {rules.get(l1_30d) or '無'}\n"
        f"【第二層：{cat_label}專屬鐵律】\n- 1D: {rules.get(l2_1d) or '無'}\n- 30D: {rules.get(l2_30d) or '無'}\n"
        f"【執行指示】\n{rules.get('PRE_RULES') or ''}\n"
        '只輸出純JSON物件：{"dir_1d":"看漲/看跌/震盪","pct_1d":"+0.8%","analysis_1d":"結合新聞與技術面的精簡分析",'
        '"dir_30d":"看漲/看跌/震盪","pct_30d":"+3.5%","analysis_30d":"30日波段趨勢與日曆催化分析"}'
    )
    ai_res = safe_json_extract(ask_ai(prompt, system_prompt="你是量化投資推演引擎，只輸出合法JSON物件。", json_mode=True).get("text", ""))
    if not isinstance(ai_res, dict):
        return {"ok": False, "error": "AI推演格式解析失敗"}

    is_mkt = str(asset_category).upper() in ("INDEX", "GOLD", "MARKET") or ticker.upper() in ("SPY", "QQQ", "GC=F")
    sheet = "Market_Logs" if is_mkt else "Stock_Logs"
    key_col = "Category" if is_mkt else "Ticker"
    key_val = asset_category.upper() if is_mkt else ticker.upper()

    combined_analysis = f"[1D新聞與技術] {ai_res.get('analysis_1d','')} || [30D波段] {ai_res.get('analysis_30d','')} || [開市前新聞摘要] {news_txt[:350]}"
    row_data = {
        "Date": today_et, key_col: key_val,
        "Pre_Pred_Dir": f"1D:{ai_res.get('dir_1d','')} / 30D:{ai_res.get('dir_30d','')}",
        "Pre_Pred_Pct": f"1D:{ai_res.get('pct_1d','')} / 30D:{ai_res.get('pct_30d','')}",
        "Pre_Analysis": combined_analysis, "Updated_At": get_hkt_time_str(), "Status": "PRE_DONE"
    }
    q_gas_post({"sheet": sheet, "action": "append", "data": row_data})
    return {"ok": True, "ticker": ticker, "prediction": ai_res}
# === END: quant_engine_part3.py ===

# === START: quant_engine_part4.py (收市三維覆盤 + 兩層累積鐵律 + 排程入口) ===
def run_post_market_reflection(q_gas_get, q_gas_post, ticker, asset_category="STOCK"):
    today_et = get_et_date_str()
    rules, _ = load_system_rules_dict(q_gas_get)
    l1_1d, _, l2_1d, _, cat_label = get_layer_rule_keys(asset_category)
    quote = fetch_quote_and_technicals(ticker)
    if not quote.get("ok"):
        return {"ok": False, "error": "收市報價失敗"}

    is_mkt = str(asset_category).upper() in ("INDEX", "GOLD", "MARKET") or ticker.upper() in ("SPY", "QQQ", "GC=F")
    sheet = "Market_Logs" if is_mkt else "Stock_Logs"
    key_col = "Category" if is_mkt else "Ticker"
    key_val = asset_category.upper() if is_mkt else ticker.upper()

    logs = q_gas_get(sheet) or []
    target_row = next((r for r in reversed(logs) if str(r.get("Date", ""))[:10] == today_et and str(r.get(key_col, "")).upper() == key_val), None)
    pre_info = f"方向:{target_row.get('Pre_Pred_Dir','無')} | 幅度:{target_row.get('Pre_Pred_Pct','無')} | 依據:{target_row.get('Pre_Analysis','無')}" if target_row else "今日無開市前紀錄"
    intraday_news = get_news_bundle(rules, ticker=ticker, intraday=True)
    max_rules = int(float(rules.get("MAX_RULES_PER_LAYER") or 8))
    thresh = rules.get("UPDATE_THRESHOLD") or "1.5"

    prompt = (
        f"今日美東：{today_et} | 標的：{ticker} ({cat_label}) | 實際收市變動：{quote['change_pct']}% (收盤:${quote['price']})\n"
        f"【1. 開市前新聞與預測】\n{pre_info}\n"
        f"【2. 開市期間(盤中8小時)新聞】\n{intraday_news}\n"
        f"【現行第一層全域鐵律({l1_1d})】\n{rules.get(l1_1d) or '暫無'}\n"
        f"【現行第二層專屬鐵律({l2_1d})】\n{rules.get(l2_1d) or '暫無'}\n"
        f"【覆盤指示】\n{rules.get('POST_RULES') or ''}\n"
        f"門檻：誤差超過 ±{thresh}% 或方向睇錯先可新增/合併規則，每層上限 {max_rules} 條，每條保留格式 [Rxx] [新聞催化/技術面] 內容 (Updated: {today_et} | 驗證: X次)。\n"
        '只輸出純JSON：{"driver":"新聞催化 或 技術面 或 預測準確","post_analysis":"三維覆盤結論","lesson":"一句核心教訓",'
        '"update_l1":true/false,"new_l1_rules":"完整累積的第一層條目清單","update_l2":true/false,"new_l2_rules":"完整累積的第二層條目清單"}'
    )
    ai_res = safe_json_extract(ask_ai(prompt, system_prompt="你是量化三維覆盤引擎，只輸出合法JSON物件。", json_mode=True).get("text", ""))
    if not isinstance(ai_res, dict):
        return {"ok": False, "error": "覆盤JSON解析失敗"}

    upd_data = {
        "Post_Actual_Pct": f"{quote['change_pct']}%",
        "Post_Analysis": f"[{ai_res.get('driver','')}] {ai_res.get('post_analysis','')}",
        "Reflection_Lesson": ai_res.get("lesson", ""),
        "Updated_At": get_hkt_time_str(), "Status": "POST_DONE"
    }
    if target_row and int(target_row.get("_row") or 0) >= 2:
        q_gas_post({"sheet": sheet, "action": "update", "row": int(target_row["_row"]), "data": upd_data})
    else:
        upd_data.update({"Date": today_et, key_col: key_val})
        q_gas_post({"sheet": sheet, "action": "append", "data": upd_data})

    if ai_res.get("update_l1") and ai_res.get("new_l1_rules"):
        save_system_rule_item(q_gas_get, q_gas_post, l1_1d, ai_res["new_l1_rules"], bump_ts=True)
    if ai_res.get("update_l2") and ai_res.get("new_l2_rules"):
        save_system_rule_item(q_gas_get, q_gas_post, l2_1d, ai_res["new_l2_rules"], bump_ts=True)
    return {"ok": True, "ticker": ticker, "reflection": ai_res}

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
# === END: quant_engine_part4.py ===
