# === START: quant_engine.py (第 1 段 - 雙源報價、RSI/MA20/MA50/MA200 技術指標與手續費計算) ===
import os
import json
import requests
from datetime import datetime, timedelta, timezone

ET_TZ = timezone(timedelta(hours=-5))

def get_et_date_str():
    return datetime.now(ET_TZ).strftime("%Y-%m-%d")

def get_et_time_str():
    return datetime.now(ET_TZ).strftime("%Y-%m-%d %H:%M")

def calc_rsi(closes, period=14):
    if len(closes) < period + 1:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0
    return round(100.0 - (100.0 / (1.0 + (avg_gain / avg_loss))), 2)

def fetch_quote_and_technicals(ticker):
    t = str(ticker or "").strip().upper()
    if not t:
        return {"ok": False, "ticker": t, "error": "Empty ticker"}
    closes = []
    cur_price, prev_close, source = None, None, "yahoo"
    try:
        y_host = "query1.finance." + "yahoo.com"
        url = f"https://{y_host}/v8/finance/chart/{t}?range=1y&interval=1d"
        res = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12).json()
        result = res.get("chart", {}).get("result", [])
        if result:
            meta = result[0].get("meta", {})
            cur_price = meta.get("regularMarketPrice")
            prev_close = meta.get("chartPreviousClose") or meta.get("previousClose")
            raw_closes = result[0].get("indicators", {}).get("quote", [{}])[0].get("close", [])
            closes = [float(c) for c in raw_closes if c is not None]
    except Exception:
        pass

    if cur_price is None and closes:
        cur_price = closes[-1]
    if prev_close is None and len(closes) >= 2:
        prev_close = closes[-2]
    elif prev_close is None:
        prev_close = cur_price
    if cur_price is None:
        return {"ok": False, "ticker": t, "error": "無法取得報價"}

    cur_price = round(float(cur_price), 2)
    prev_close = round(float(prev_close), 2)
    chg_pct = round(((cur_price - prev_close) / prev_close) * 100, 2) if prev_close else 0.0
    ma20 = round(sum(closes[-20:]) / len(closes[-20:]), 2) if len(closes) >= 5 else cur_price
    ma50 = round(sum(closes[-50:]) / len(closes[-50:]), 2) if len(closes) >= 10 else ma20
    ma200 = round(sum(closes[-200:]) / len(closes[-200:]), 2) if len(closes) >= 30 else ma50
    hi30 = round(max(closes[-22:]), 2) if closes else cur_price
    lo30 = round(min(closes[-22:]), 2) if closes else cur_price

    return {
        "ok": True, "ticker": t, "price": cur_price, "prev_close": prev_close,
        "change_pct": chg_pct, "ma20": ma20, "ma50": ma50, "ma200": ma200,
        "range_30d": f"${lo30}-${hi30}", "rsi14": calc_rsi(closes, 14), "source": source
    }

def calc_us_trade_fee(broker, asset_type, action, qty, price):
    b = str(broker or "Futu").strip().lower()
    atype = str(asset_type or "STOCK").strip().upper()
    act = str(action or "BUY").strip().upper()
    q, p = abs(float(qty or 0)), abs(float(price or 0))
    if q <= 0 or "firstrade" in b or b == "ft":
        return 0.0
    if atype == "OPTION":
        return round(max(0.99, 0.65 * q) + 0.30 * q + 0.03 * q + (0.002 * q if act in ("SELL", "STO", "STC") else 0.0), 2)
    sec_fee = round(q * p * 0.0000278, 2) if act == "SELL" else 0.0
    taf_fee = min(8.30, round(0.000166 * q, 2)) if act == "SELL" else 0.0
    return round(max(0.99, 0.0049 * q) + max(1.00, 0.005 * q) + sec_fee + taf_fee, 2)
# === END: quant_engine.py (第 1 段 - 雙源報價、RSI/MA20/MA50/MA200 技術指標與手續費計算) ===


# === START: quant_engine.py (第 2A 段 - 遞歸累積教訓讀取、重要日曆篩選與閉環規則助手) ===
from shared_core import ask_ai, safe_json_extract

DEFAULT_QUANT_RULES = (
    "1. 必須優先檢查【重要日曆】未來7日/30日內的財報(Earnings)、FOMC議息或CPI事件，遇重大催化劑須提醒波幅放大。\n"
    "2. 必須嚴格遵守【累積覆盤鐵律】，不可重複犯過去已總結的偏差錯誤。\n"
    "3. 1D即日預測著重盤前動能、RSI超買超賣與MA20支撐阻力；30D波段預測著重MA50/MA200趨勢結構與30日區間位置。\n"
    "4. 收市覆盤時，須結合當日日曆事件判斷偏差原因，並將新發現融合進原有的累積鐵律中（精煉保留3-5條長期有效原則）。"
)

def get_latest_cumulative_lesson(log_dicts, ticker=None, horizon="1D"):
    for r in reversed(log_dicts or []):
        if ticker and str(r.get("Ticker") or "").strip().upper() != ticker.upper():
            continue
        ana = str(r.get("Pre_Analysis") or "")
        is_30d = "[30D" in ana
        if (horizon == "30D" and not is_30d) or (horizon == "1D" and is_30d):
            continue
        lesson = str(r.get("Reflection_Lesson") or "").strip()
        if lesson and str(r.get("Status") or "").upper() == "COMPLETED":
            return lesson
    return "（尚無歷史累積教訓，今日為初始基準日）"

def get_upcoming_catalysts(cal_rows, ticker="MACRO", days_ahead=7):
    today_dt = datetime.now(ET_TZ).date()
    end_dt = today_dt + timedelta(days=days_ahead)
    matched = []
    for r in (cal_rows or []):
        d_str = str(r.get("Date") or "")[:10]
        try:
            ev_dt = datetime.strptime(d_str, "%Y-%m-%d").date()
        except Exception:
            continue
        if not (today_dt - timedelta(days=1) <= ev_dt <= end_dt):
            continue
        tk = str(r.get("Ticker") or "MACRO").strip().upper()
        if tk in ("MACRO", ticker.upper()):
            diff_d = (ev_dt - today_dt).days
            tag = "今日" if diff_d == 0 else ("昨日" if diff_d < 0 else f"{diff_d}日後")
            matched.append(f"- [{d_str} ({tag})] {tk} {r.get('Event_Type','')}: {r.get('Title','')} ({r.get('Impact_Note','')})")
    return "\n".join(matched) if matched else "未來區間內暫無已登記重大日曆事件。"

def get_quant_rules_from_notes(q_gas_get):
    notes = q_gas_get("notes")
    for r in notes:
        if str(r.get("主題名稱") or "").strip() == "🧠 閉環規則":
            p = str(r.get("置頂重點") or "").strip()
            if p:
                return p
    return DEFAULT_QUANT_RULES
# === END: quant_engine.py (第 2A 段 - 遞歸累積教訓讀取、重要日曆篩選與閉環規則助手) ===


# === START: quant_engine.py (第 2B 段 - 1D 即日與 30D 波段雙軌開市前預測引擎) ===
def run_pre_market_cycle(q_gas_get, q_gas_post, force_30d=False, only_ticker=""):
    today_et = get_et_date_str()
    now_et = get_et_time_str()
    is_monday = (datetime.now(ET_TZ).weekday() == 0)
    run_30d = force_30d or is_monday
    target_30d_date = (datetime.now(ET_TZ).date() + timedelta(days=30)).strftime("%Y-%m-%d")

    watchlist = q_gas_get("Watchlist")
    mkt_logs = q_gas_get("Market_Logs")
    stk_logs = q_gas_get("Stock_Logs")
    cal_rows = q_gas_get("Catalyst_Calendar")
    rules_txt = get_quant_rules_from_notes(q_gas_get)

    mkt_added, stk_added = 0, 0
    if not only_ticker:
        spy_q = fetch_quote_and_technicals("SPY")
        qqq_q = fetch_quote_and_technicals("QQQ")
        gold_q = fetch_quote_and_technicals("GC=F")
        cal_7d = get_upcoming_catalysts(cal_rows, "MACRO", 7)
        idx_lesson = get_latest_cumulative_lesson(mkt_logs, horizon="1D")
        gold_logs = [r for r in mkt_logs if "GOLD" in str(r.get("Category", "")).upper()]
        gold_lesson = get_latest_cumulative_lesson(gold_logs, horizon="1D")

        mkt_p = safe_json_extract(ask_ai(
            f"日期：{today_et}\n【思考準則】\n{rules_txt}\n【未來7日重要日曆】\n{cal_7d}\n"
            f"【大市累積覆盤鐵律】\n{idx_lesson}\n【黃金累積覆盤鐵律】\n{gold_lesson}\n"
            f"SPY：{json.dumps(spy_q, ensure_ascii=False)}\nQQQ：{json.dumps(qqq_q, ensure_ascii=False)}\n黃金：{json.dumps(gold_q, ensure_ascii=False)}\n"
            "輸出純JSON：{\"idx_dir\":\"升|跌|震盪\",\"idx_pct\":\"+0.50%\",\"idx_ana\":\"100字內邏輯\","
            "\"gold_dir\":\"升|跌|震盪\",\"gold_pct\":\"+0.40%\",\"gold_ana\":\"80字內邏輯\"}",
            system_prompt="你是嚴謹的量化策略師，只輸出純JSON。", json_mode=True
        ).get("text", "")) or {}

        if mkt_p:
            rows = [
                {"Date": today_et, "Category": "INDEX (SPY/QQQ)", "Pre_Pred_Dir": mkt_p.get("idx_dir", ""), "Pre_Pred_Pct": mkt_p.get("idx_pct", ""),
                 "Pre_Analysis": f"[1D] SPY ${spy_q.get('price','-')} / QQQ ${qqq_q.get('price','-')}｜{mkt_p.get('idx_ana','')}",
                 "Post_Actual_Pct": "", "Post_Analysis": "", "Reflection_Lesson": "", "Updated_At": now_et, "Status": "PENDING"},
                {"Date": today_et, "Category": "GOLD (GC=F)", "Pre_Pred_Dir": mkt_p.get("gold_dir", ""), "Pre_Pred_Pct": mkt_p.get("gold_pct", ""),
                 "Pre_Analysis": f"[1D] GC=F ${gold_q.get('price','-')}｜{mkt_p.get('gold_ana','')}",
                 "Post_Actual_Pct": "", "Post_Analysis": "", "Reflection_Lesson": "", "Updated_At": now_et, "Status": "PENDING"}
            ]
            if run_30d:
                cal_30d = get_upcoming_catalysts(cal_rows, "MACRO", 30)
                idx_l30 = get_latest_cumulative_lesson(mkt_logs, horizon="30D")
                p30 = safe_json_extract(ask_ai(
                    f"日期：{today_et}，30日波段展望（目標：{target_30d_date}）\n【思考準則】\n{rules_txt}\n【未來30日日曆】\n{cal_30d}\n【30D累積鐵律】\n{idx_l30}\n"
                    f"SPY(MA50={spy_q.get('ma50')},MA200={spy_q.get('ma200')},30日區間={spy_q.get('range_30d')})，黃金(MA50={gold_q.get('ma50')},30日區間={gold_q.get('range_30d')})\n"
                    "輸出純JSON：{\"idx_dir\":\"升|跌|震盪\",\"idx_pct\":\"+3.20%\",\"idx_ana\":\"30日波段邏輯\",\"gold_dir\":\"升|跌|震盪\",\"gold_pct\":\"+2.50%\",\"gold_ana\":\"黃金30日邏輯\"}",
                    system_prompt="你是中期波段量化分析師，只輸出純JSON。", json_mode=True
                ).get("text", "")) or {}
                if p30:
                    rows.append({"Date": today_et, "Category": "INDEX (SPY/QQQ)", "Pre_Pred_Dir": p30.get("idx_dir", ""), "Pre_Pred_Pct": p30.get("idx_pct", ""),
                                 "Pre_Analysis": f"[30D→{target_30d_date}] SPY ${spy_q.get('price','-')} / QQQ ${qqq_q.get('price','-')}｜{p30.get('idx_ana','')}",
                                 "Post_Actual_Pct": "", "Post_Analysis": "", "Reflection_Lesson": "", "Updated_At": now_et, "Status": "PENDING"})
                    rows.append({"Date": today_et, "Category": "GOLD (GC=F)", "Pre_Pred_Dir": p30.get("gold_dir", ""), "Pre_Pred_Pct": p30.get("gold_pct", ""),
                                 "Pre_Analysis": f"[30D→{target_30d_date}] GC=F ${gold_q.get('price','-')}｜{p30.get('gold_ana','')}",
                                 "Post_Actual_Pct": "", "Post_Analysis": "", "Reflection_Lesson": "", "Updated_At": now_et, "Status": "PENDING"})
            q_gas_post({"sheet": "Market_Logs", "action": "append", "data": rows})
            mkt_added = len(rows)

    for item in watchlist:
        tk = str(item.get("Ticker") or "").strip().upper()
        if not tk or tk in ("SPY", "QQQ", "GC=F") or (only_ticker and tk != only_ticker.upper()):
            continue
        q_d = fetch_quote_and_technicals(tk)
        if not q_d.get("ok"):
            continue
        cal_s = get_upcoming_catalysts(cal_rows, tk, 30 if run_30d else 7)
        l_1d = get_latest_cumulative_lesson(stk_logs, ticker=tk, horizon="1D")
        sp = safe_json_extract(ask_ai(
            f"日期：{today_et}，標的：{tk}\n【準則】\n{rules_txt}\n【日曆】\n{cal_s}\n【{tk}累積鐵律】\n{l_1d}\n技術面：{json.dumps(q_d, ensure_ascii=False)}\n"
            "輸出純JSON：{\"dir\":\"升|跌|震盪\",\"pct\":\"+1.20%\",\"logic\":\"80字內邏輯\"}",
            system_prompt="你是美股個股量化研究員，只輸出純JSON。", json_mode=True
        ).get("text", "")) or {}
        s_rows = []
        if sp:
            s_rows.append({"Date": today_et, "Ticker": tk, "Pre_Pred_Dir": sp.get("dir", ""), "Pre_Pred_Pct": sp.get("pct", ""),
                           "Pre_Analysis": f"[1D] ${q_d.get('price','-')}｜{sp.get('logic','')}",
                           "Post_Actual_Pct": "", "Post_Analysis": "", "Reflection_Lesson": "", "Updated_At": now_et, "Status": "PENDING"})
        if run_30d:
            l_30 = get_latest_cumulative_lesson(stk_logs, ticker=tk, horizon="30D")
            sp30 = safe_json_extract(ask_ai(
                f"日期：{today_et}，標的：{tk} 30日波段展望（目標：{target_30d_date}）\n【日曆】\n{cal_s}\n【30D累積鐵律】\n{l_30}\n技術面：{json.dumps(q_d, ensure_ascii=False)}\n"
                "輸出純JSON：{\"dir\":\"升|跌|震盪\",\"pct\":\"+6.50%\",\"logic\":\"80字內波段邏輯\"}",
                system_prompt="你是美股波段量化研究員，只輸出純JSON。", json_mode=True
            ).get("text", "")) or {}
            if sp30:
                s_rows.append({"Date": today_et, "Ticker": tk, "Pre_Pred_Dir": sp30.get("dir", ""), "Pre_Pred_Pct": sp30.get("pct", ""),
                               "Pre_Analysis": f"[30D→{target_30d_date}] ${q_d.get('price','-')}｜{sp30.get('logic','')}",
                               "Post_Actual_Pct": "", "Post_Analysis": "", "Reflection_Lesson": "", "Updated_At": now_et, "Status": "PENDING"})
        if s_rows:
            q_gas_post({"sheet": "Stock_Logs", "action": "append", "data": s_rows})
            stk_added += len(s_rows)

    return {"ok": True, "date": today_et, "run_30d": run_30d, "market_logged": mkt_added, "stocks_logged": stk_added}
# === END: quant_engine.py (第 2B 段 - 1D 即日與 30D 波段雙軌開市前預測引擎) ===

# === START: quant_engine.py (第 2C 段 - 遞歸融合式收市覆盤引擎：融合昨日累積鐵律 + 重要日曆 + 30D 到期核對) ===
import re

def _is_30d_due(pre_analysis, today_et):
    m = re.search(r"\[30D→(\d{4}-\d{2}-\d{2})\]", str(pre_analysis or ""))
    if not m:
        return True
    return today_et >= m.group(1)

def run_post_market_cycle(q_gas_get, q_gas_post):
    today_et = get_et_date_str()
    now_et = get_et_time_str()
    mkt_logs = q_gas_get("Market_Logs")
    stk_logs = q_gas_get("Stock_Logs")
    cal_rows = q_gas_get("Catalyst_Calendar")
    rules_txt = get_quant_rules_from_notes(q_gas_get)
    updated_mkt, updated_stk = 0, 0

    for r in mkt_logs:
        if str(r.get("Status") or "").strip().upper() not in ("PENDING", "PRE_DONE"):
            continue
        ana = str(r.get("Pre_Analysis") or "")
        is_30d = "[30D" in ana
        if is_30d and not _is_30d_due(ana, today_et):
            continue
        row_num = int(r.get("_row") or 0)
        if not row_num:
            continue

        cat = str(r.get("Category") or "").upper()
        is_gold = "GOLD" in cat
        if is_gold:
            g_q = fetch_quote_and_technicals("GC=F")
            g_s = "+" if float(g_q.get("change_pct") or 0) >= 0 else ""
            actual_str = f"GC=F ${g_q.get('price','-')} ({g_s}{g_q.get('change_pct',0)}%)"
        else:
            s_q = fetch_quote_and_technicals("SPY")
            q_q = fetch_quote_and_technicals("QQQ")
            s_s = "+" if float(s_q.get("change_pct") or 0) >= 0 else ""
            q_s = "+" if float(q_q.get("change_pct") or 0) >= 0 else ""
            actual_str = f"SPY ${s_q.get('price','-')} ({s_s}{s_q.get('change_pct',0)}%) · QQQ ${q_q.get('price','-')} ({q_s}{q_q.get('change_pct',0)}%)"

        sub_logs = [x for x in mkt_logs if ("GOLD" in str(x.get("Category", "")).upper()) == is_gold]
        prev_cum_lesson = get_latest_cumulative_lesson(sub_logs, horizon="30D" if is_30d else "1D")
        cal_ctx = get_upcoming_catalysts(cal_rows, "MACRO", 1)

        ref_p = safe_json_extract(ask_ai(
            f"類別：{cat}（{'30D波段' if is_30d else '1D即日'}）\n【覆盤準則】\n{rules_txt}\n"
            f"【截至昨日的累積鐵律（必須保留並融合更新）】\n{prev_cum_lesson}\n"
            f"【當日/昨日重要日曆事件】\n{cal_ctx}\n"
            f"開市前預測：{r.get('Pre_Pred_Dir','')} ({r.get('Pre_Pred_Pct','')})｜推演：{ana}\n"
            f"實際表現：{actual_str}\n"
            "請輸出純JSON：{\"post_analysis\":\"一句話點評實際走勢與日曆影響\",\"cumulative_lesson\":\"融合昨日鐵律與今日新發現的最新累積版鐵律(精煉3-5條，總字數180字內)\"}",
            system_prompt="你是量化覆盤教練，負責維護遞歸累積的交易鐵律，只輸出純JSON。", json_mode=True
        ).get("text", "")) or {}

        q_gas_post({
            "sheet": "Market_Logs",
            "action": "update",
            "row": row_num,
            "data": {
                "Post_Actual_Pct": actual_str,
                "Post_Analysis": ref_p.get("post_analysis", "已完成收市核對"),
                "Reflection_Lesson": ref_p.get("cumulative_lesson", prev_cum_lesson),
                "Updated_At": now_et,
                "Status": "COMPLETED"
            }
        })
        updated_mkt += 1

    for r in stk_logs:
        if str(r.get("Status") or "").strip().upper() not in ("PENDING", "PRE_DONE"):
            continue
        ana = str(r.get("Pre_Analysis") or "")
        is_30d = "[30D" in ana
        if is_30d and not _is_30d_due(ana, today_et):
            continue
        row_num = int(r.get("_row") or 0)
        tk = str(r.get("Ticker") or "").strip().upper()
        if not row_num or not tk:
            continue
        q_d = fetch_quote_and_technicals(tk)
        if not q_d.get("ok"):
            continue

        sign = "+" if float(q_d.get("change_pct") or 0) >= 0 else ""
        actual_str = f"${q_d.get('price','-')} ({sign}{q_d.get('change_pct',0)}%)"
        prev_cum_lesson = get_latest_cumulative_lesson(stk_logs, ticker=tk, horizon="30D" if is_30d else "1D")
        cal_ctx = get_upcoming_catalysts(cal_rows, tk, 1)

        ref_p = safe_json_extract(ask_ai(
            f"標的：{tk}（{'30D波段' if is_30d else '1D即日'}）\n【覆盤準則】\n{rules_txt}\n"
            f"【截至昨日的{tk}累積鐵律（必須保留並融合更新）】\n{prev_cum_lesson}\n"
            f"【當日/昨日重要日曆事件】\n{cal_ctx}\n"
            f"開市前預測：{r.get('Pre_Pred_Dir','')} ({r.get('Pre_Pred_Pct','')})｜推演：{ana}\n"
            f"實際表現：{actual_str}\n"
            "請輸出純JSON：{\"post_analysis\":\"一句話點評收市表現\",\"cumulative_lesson\":\"融合昨日鐵律與今日新發現的最新累積版鐵律(精煉3-5條，總字數180字內)\"}",
            system_prompt="你是量化覆盤教練，負責維護遞歸累積的個股鐵律，只輸出純JSON。", json_mode=True
        ).get("text", "")) or {}

        q_gas_post({
            "sheet": "Stock_Logs",
            "action": "update",
            "row": row_num,
            "data": {
                "Post_Actual_Pct": actual_str,
                "Post_Analysis": ref_p.get("post_analysis", "已完成收市核對"),
                "Reflection_Lesson": ref_p.get("cumulative_lesson", prev_cum_lesson),
                "Updated_At": now_et,
                "Status": "COMPLETED"
            }
        })
        updated_stk += 1

    return {"ok": True, "updated_market": updated_mkt, "updated_stocks": updated_stk}
# === END: quant_engine.py (第 2C 段 - 遞歸融合式收市覆盤引擎：融合昨日累積鐵律 + 重要日曆 + 30D 到期核對) ===
