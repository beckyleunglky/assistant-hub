# === START: quant_engine.py (第 1 段 - 報價指標、0.00%標準化、Quant_Config與Quant_Rules三層讀寫引擎) ===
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
def save_quant_rule(q_gas_get, q_gas_post, rule_id="", layer="L1", target="ALL", content="", verify_count=1, status="active"):
    rules = load_quant_rules(q_gas_get)
    now_hkt = get_hkt_time_str()
    clean_layer = str(layer or "L1").strip().upper()
    clean_target = "ALL" if clean_layer == "L1" else (str(target or "SPY").strip().upper() or "SPY")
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
        q_gas_post({"sheet": "Quant_Rules", "action": "append", "data": to_append})
        return load_quant_rules(q_gas_get)
    return rules

def promote_rule_to_l2(q_gas_get, q_gas_post, rule_id):
    rules = load_quant_rules(q_gas_get)
    target_r = next((x for x in rules if x["id"] == rule_id), None)
    if not target_r or target_r["row"] < 2:
        return {"ok": False, "error": "找不到該規則"}
    row_dict = {
        "RuleID": target_r["id"],
        "Layer (L1/L2/L3)": "L2",
        "Target (ALL/US/GOLD/個股代號)": target_r["target"] if target_r["target"] != "ALL" else "SPY",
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
    for w in watchlist[:20]:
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
# === END: quant_engine.py (第 2 段 - 三層規則CRUD、預設條目自動補齊、升級與繁體中文日曆同步) ===


# === START: quant_engine.py (第 3 段 - 開市前推演引擎：三層規則 + 基準價格 + 即日與30D預測) ===
def _format_rules_for_prompt(all_rules, ticker):
    tk = str(ticker or "").strip().upper()
    l1 = [f"1.{i+1} {r['content']}" for i, r in enumerate([x for x in all_rules if x["layer"] == "L1"])]
    l2 = [f"2.{i+1} {r['content']}" for i, r in enumerate([x for x in all_rules if x["layer"] == "L2" and x["target"] == tk])]
    l3 = [f"3.{i+1} [{r['id']}] (已驗證 {r['verify_count']} 次) {r['content']}" for i, r in enumerate([x for x in all_rules if x["layer"] == "L3" and x["target"] == tk])]
    return (
        "【第一層：Macro 開市前推演必須分析條件 (Applied for All)】\n" + ("\n".join(l1) if l1 else "無") + "\n\n"
        + f"【第二層：{tk} 專屬規則】\n" + ("\n".join(l2) if l2 else "無") + "\n\n"
        + f"【第三層：{tk} 每日覆盤累積規律 (待驗證)】\n" + ("\n".join(l3) if l3 else "無")
    )

def run_pre_market_prediction(q_gas_get, q_gas_post, ticker, asset_category="STOCK"):
    today_et = get_et_date_str()
    tk = str(ticker or "").strip().upper()
    cfg, _ = load_quant_config(q_gas_get)
    all_rules = ensure_default_rules(q_gas_get, q_gas_post, [tk])

    quote = fetch_quote_and_technicals(tk)
    if not quote.get("ok"):
        return {"ok": False, "error": quote.get("error", "報價失敗")}

    cal_rows = q_gas_get("Catalyst_Calendar") or []
    cal_30d_txt = get_30d_calendar_text(cal_rows, ticker=tk)
    news_txt = get_news_bundle(cfg, ticker=tk, intraday=False)
    rules_block = _format_rules_for_prompt(all_rules, tk)
    custom_note = cfg.get("custom_prompt_note") or ""

    prompt = (
        f"今日美東日期：{today_et} | 分析標的：{tk} ({asset_category})\n"
        f"【出 Record 當刻基準價格】{tk} 現價: ${quote['price']} (昨收: ${quote['prev_close']}, 變動: {quote['change_pct_str']}) | "
        f"MA20:${quote['ma20']} | MA50:${quote['ma50']} | MA200:${quote['ma200']} | RSI14:{quote['rsi14']}\n"
        f"【未來 30 日重要宏觀與 {tk} 日曆】\n{cal_30d_txt}\n"
        f"{news_txt}\n"
        f"{rules_block}\n"
        f"【額外分析原則】{custom_note}\n"
        "請嚴格執行上述第一層、第二層及第三層規則，輸出繁體中文分析。\n"
        "注意：pct_1d 與 pct_30d 必須嚴格為 0.00% 格式（例如 +0.45% 或 -1.20%）。\n"
        '只輸出純 JSON 物件：{"dir_1d":"升/跌/震盪","pct_1d":"+0.45%","analysis_1d":"即日開市前推演重點",'
        '"dir_30d":"升/跌/震盪","pct_30d":"+2.50%","analysis_30d":"未來30日波段趨勢推演"}'
    )
    ai_res = safe_json_extract(ask_ai(prompt, system_prompt="你是量化投資推演引擎，只輸出合法JSON物件，全部使用繁體中文。", json_mode=True).get("text", ""))
    if not isinstance(ai_res, dict):
        return {"ok": False, "error": "AI推演格式解析失敗"}

    pct_1d_fmt = fmt_pct_str(ai_res.get("pct_1d") or "+0.00%")
    pct_30d_fmt = fmt_pct_str(ai_res.get("pct_30d") or "+0.00%")
    dir_1d = str(ai_res.get("dir_1d") or "震盪").strip()
    dir_30d = str(ai_res.get("dir_30d") or "震盪").strip()
    ref_tag = f"[基準 {tk} ${quote['price']}]"

    combined_analysis = (
        f"{ref_tag} [1D {dir_1d} {pct_1d_fmt}] {ai_res.get('analysis_1d','')} "
        f"|| [30D {dir_30d} {pct_30d_fmt}] {ai_res.get('analysis_30d','')}"
    )
    row_data = {
        "Date": today_et,
        "Ticker": tk,
        "Pre_Pred_Dir": dir_1d,
        "Pre_Pred_Pct": f"'{pct_1d_fmt}",
        "Pre_Analysis": combined_analysis,
        "Updated_At": get_hkt_time_str(),
        "Status": "PRE_DONE"
    }
    q_gas_post({"sheet": "Stock_Logs", "action": "append", "data": row_data})
    return {"ok": True, "ticker": tk, "ref_price": quote["price"], "prediction": ai_res}
# === END: quant_engine.py (第 3 段 - 開市前推演引擎：三層規則 + 基準價格 + 即日與30D預測) ===


# === START: quant_engine.py (第 4 段 - 收市覆盤：8小時突發新聞、判定[新聞催化]/[技術面]與L3驗證次數累加) ===
def run_post_market_reflection(q_gas_get, q_gas_post, ticker, asset_category="STOCK"):
    today_et = get_et_date_str()
    tk = str(ticker or "").strip().upper()
    cfg, _ = load_quant_config(q_gas_get)
    all_rules = load_quant_rules(q_gas_get)

    quote = fetch_quote_and_technicals(tk)
    if not quote.get("ok"):
        return {"ok": False, "error": "收市報價失敗"}

    logs = q_gas_get("Stock_Logs") or []
    target_row = next((r for r in reversed(logs) if str(r.get("Date", ""))[:10] == today_et and str(r.get("Ticker", "")).upper() == tk), None)
    pre_pct_clean = fmt_pct_str(target_row.get("Pre_Pred_Pct", "")) if target_row else ""
    pre_info = f"方向:{target_row.get('Pre_Pred_Dir','無')} | 幅度:{pre_pct_clean} | 依據:{target_row.get('Pre_Analysis','無')}" if target_row else "今日無開市前紀錄"

    intraday_news = get_news_bundle(cfg, ticker=tk, intraday=True)
    l3_candidates = [r for r in all_rules if r["layer"] == "L3" and r["target"] == tk]
    l3_list_txt = "\n".join([f"- {r['id']}: {r['content']} (目前驗證:{r['verify_count']}次)" for r in l3_candidates]) or "目前無第三層候選規則"
    hours = cfg.get("news_lookback_hours") or "8"

    prompt = (
        f"今日美東：{today_et} | 標的：{tk} | 收市價：${quote['price']} | 實際收市漲跌：{quote['change_pct_str']}\n"
        f"【1. 開市前基準價格與預期】\n{pre_info}\n"
        f"【2. 盤中過去 {hours} 小時突發新聞頭條】\n{intraday_news}\n"
        f"【3. 目前 {tk} 第三層(L3)待驗證規律清單】\n{l3_list_txt}\n"
        "請執行收市三維覆盤：\n"
        "A. 比對開市前預期與實際收市表現，分析差異原因，並嚴格判定主導原因為「新聞催化」或「技術面」。\n"
        "B. 檢查上述 L3 待驗證規律在今日走勢中是否應驗，輸出 verified_rule_ids（今日應驗的 RuleID 陣列）。\n"
        "C. 若今日出現可複用的價格/技術規律（非一次性突發新聞），提煉成一條精簡規則放入 new_l3_rule（否則留空字串）。\n"
        '只輸出純 JSON：{"driver":"新聞催化 或 技術面","post_analysis":"比對預期與實際收市的差異原因(含收市價參考)","lesson":"一句核心覆盤結論","verified_rule_ids":["R123"],"new_l3_rule":""}'
    )
    ai_res = safe_json_extract(ask_ai(prompt, system_prompt="你是量化三維覆盤引擎，只輸出合法JSON物件，全部使用繁體中文。", json_mode=True).get("text", ""))
    if not isinstance(ai_res, dict):
        return {"ok": False, "error": "覆盤JSON解析失敗"}

    driver_tag = "新聞催化" if "新聞" in str(ai_res.get("driver") or "") else "技術面"
    actual_str = quote["change_pct_str"]
    upd_data = {
        "Post_Actual_Pct": f"'{actual_str}",
        "Post_Analysis": f"[收市 ${quote['price']}] [{driver_tag}] {ai_res.get('post_analysis','')}",
        "Reflection_Lesson": ai_res.get("lesson", ""),
        "Updated_At": get_hkt_time_str(),
        "Status": "POST_DONE"
    }
    if target_row and int(target_row.get("_row") or 0) >= 2:
        q_gas_post({"sheet": "Stock_Logs", "action": "update", "row": int(target_row["_row"]), "data": upd_data})
    else:
        upd_data.update({"Date": today_et, "Ticker": tk})
        q_gas_post({"sheet": "Stock_Logs", "action": "append", "data": upd_data})

    verified_ids = set(ai_res.get("verified_rule_ids") or [])
    for r in l3_candidates:
        if r["id"] in verified_ids:
            save_quant_rule(
                q_gas_get, q_gas_post,
                rule_id=r["id"], layer="L3", target=tk,
                content=r["content"], verify_count=r["verify_count"] + 1, status="active"
            )

    new_l3 = str(ai_res.get("new_l3_rule") or "").strip()
    if new_l3:
        save_quant_rule(
            q_gas_get, q_gas_post,
            rule_id="", layer="L3", target=tk,
            content=new_l3, verify_count=1, status="active"
        )

    return {"ok": True, "ticker": tk, "close_price": quote["price"], "actual_pct": actual_str, "driver": driver_tag, "reflection": ai_res}

def run_quant_cron(q_gas_get, q_gas_post, mode="pre"):
    results = []
    if mode == "pre":
        results.append({"calendar_sync": sync_online_calendar_engine(q_gas_get, q_gas_post, trigger_label="開市前自動排程")})
    for w in (q_gas_get("Watchlist") or []):
        tk = str(w.get("Ticker") or "").strip().upper()
        if tk:
            cat = str(w.get("Asset_Type") or "STOCK").upper()
            fn = run_pre_market_prediction if mode == "pre" else run_post_market_reflection
            results.append(fn(q_gas_get, q_gas_post, tk, asset_category=cat))
    return {"ok": True, "mode": mode, "count": len(results), "details": results}
# === END: quant_engine.py (第 4 段 - 收市覆盤：8小時突發新聞、判定[新聞催化]/[技術面]與L3驗證次數累加) ===
