# === START: quant_engine.py (第 1 段 - 雙源即時報價、技術指標 RSI/MA20/MA50 與手續費計算引擎) ===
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
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)

def fetch_quote_and_technicals(ticker):
    t = str(ticker or "").strip().upper()
    if not t:
        return {"ok": False, "ticker": t, "error": "Empty ticker"}

    closes = []
    cur_price = None
    prev_close = None
    source = "yahoo"

    try:
        y_host = "query1.finance." + "yahoo.com"
        url = f"https://{y_host}/v8/finance/chart/{t}?range=3mo&interval=1d"
        headers = {"User-Agent": "Mozilla/5.0"}
        res = requests.get(url, headers=headers, timeout=12)
        data = res.json()
        result = data.get("chart", {}).get("result", [])
        if result:
            meta = result[0].get("meta", {})
            cur_price = meta.get("regularMarketPrice")
            prev_close = meta.get("chartPreviousClose") or meta.get("previousClose")
            raw_closes = result[0].get("indicators", {}).get("quote", [{}])[0].get("close", [])
            closes = [float(c) for c in raw_closes if c is not None]
    except Exception:
        pass

    finnhub_key = os.environ.get("FINNHUB_API_KEY", "").strip()
    if (cur_price is None or not closes) and finnhub_key and "=" not in t:
        try:
            f_host = "finnhub." + "io"
            q_res = requests.get(
                f"https://{f_host}/api/v1/quote?symbol={t}&token={finnhub_key}",
                timeout=10
            ).json()
            if q_res.get("c"):
                cur_price = float(q_res["c"])
                prev_close = float(q_res.get("pc") or cur_price)
                source = "finnhub"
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
    rsi14 = calc_rsi(closes, 14)

    return {
        "ok": True,
        "ticker": t,
        "price": cur_price,
        "prev_close": prev_close,
        "change_pct": chg_pct,
        "ma20": ma20,
        "ma50": ma50,
        "rsi14": rsi14,
        "source": source
    }

def calc_us_trade_fee(broker, asset_type, action, qty, price):
    b = str(broker or "Futu").strip().lower()
    atype = str(asset_type or "STOCK").strip().upper()
    act = str(action or "BUY").strip().upper()
    q = abs(float(qty or 0))
    p = abs(float(price or 0))
    if q <= 0:
        return 0.0

    if "firstrade" in b or "ft" == b:
        return 0.0

    if atype == "OPTION":
        comm = max(0.99, round(0.65 * q, 2))
        platform = round(0.30 * q, 2)
        orf = round(0.03 * q, 2)
        sec_taf = round(0.002 * q, 2) if act in ("SELL", "STO", "STC") else 0.0
        return round(comm + platform + orf + sec_taf, 2)

    comm = max(0.99, round(0.0049 * q, 2))
    platform = max(1.00, round(0.005 * q, 2))
    gross = q * p
    sec_fee = round(gross * 0.0000278, 2) if act == "SELL" else 0.0
    taf_fee = min(8.30, round(0.000166 * q, 2)) if act == "SELL" else 0.0
    return round(comm + platform + sec_fee + taf_fee, 2)
# === END: quant_engine.py (第 1 段 - 雙源即時報價、技術指標 RSI/MA20/MA50 與手續費計算引擎) ===


# === START: quant_engine.py (第 2A 段 - 帶實質指數價格的開市前方向預測引擎) ===
from shared_core import ask_ai, safe_json_extract

def _collect_past_lessons(log_dicts, ticker=None, limit=5):
    lessons = []
    if not log_dicts:
        return "暫無歷史覆盤教訓。"
    for r in reversed(log_dicts):
        if ticker and str(r.get("Ticker") or "").strip().upper() != ticker.upper():
            continue
        lesson = str(r.get("Reflection_Lesson") or "").strip()
        if lesson and str(r.get("Status") or "").upper() == "COMPLETED":
            dt = str(r.get("Date") or "")[:10]
            lessons.append(f"- [{dt}] {lesson}")
            if len(lessons) >= limit:
                break
    return "\n".join(lessons) if lessons else "暫無歷史覆盤教訓。"

def run_pre_market_cycle(q_gas_get, q_gas_post):
    today_et = get_et_date_str()
    now_et = get_et_time_str()
    watchlist = q_gas_get("Watchlist")
    mkt_logs = q_gas_get("Market_Logs")
    stk_logs = q_gas_get("Stock_Logs")

    spy_q = fetch_quote_and_technicals("SPY")
    qqq_q = fetch_quote_and_technicals("QQQ")
    gold_q = fetch_quote_and_technicals("GC=F")
    mkt_lessons = _collect_past_lessons(mkt_logs, limit=5)

    idx_price_prefix = f"【開市前基準】SPY ${spy_q.get('price','-')} / QQQ ${qqq_q.get('price','-')}｜"
    gold_price_prefix = f"【開市前基準】GC=F ${gold_q.get('price','-')}｜"

    mkt_prompt = (
        f"美東開市前日期：{today_et}\n"
        f"SPY 報價與技術面：{json.dumps(spy_q, ensure_ascii=False)}\n"
        f"QQQ 報價與技術面：{json.dumps(qqq_q, ensure_ascii=False)}\n"
        f"黃金 GC=F 報價與技術面：{json.dumps(gold_q, ensure_ascii=False)}\n"
        f"過去覆盤教訓：\n{mkt_lessons}\n"
        "請輸出純 JSON 預測今日大市與黃金走勢（百分比請寫如 +0.60% 字串）："
        "{\"index_dir\":\"升|跌|震盪\",\"index_pct\":\"如+0.60%\",\"index_analysis\":\"SPY/QQQ 簡潔推演邏輯(100字內)\","
        "\"gold_dir\":\"升|跌|震盪\",\"gold_pct\":\"如+0.40%\",\"gold_analysis\":\"黃金簡潔推演邏輯(80字內)\"}"
    )
    mkt_ai = ask_ai(mkt_prompt, system_prompt="你是美股與大宗商品量化分析師，只輸出純 JSON。", json_mode=True)
    mkt_p = safe_json_extract(mkt_ai.get("text", "")) or {}

    if mkt_p:
        q_gas_post({
            "sheet": "Market_Logs",
            "action": "append",
            "data": [
                {
                    "Date": today_et,
                    "Category": "INDEX (SPY/QQQ)",
                    "Pre_Pred_Dir": mkt_p.get("index_dir", ""),
                    "Pre_Pred_Pct": mkt_p.get("index_pct", ""),
                    "Pre_Analysis": idx_price_prefix + str(mkt_p.get("index_analysis", "")).strip(),
                    "Post_Actual_Pct": "",
                    "Post_Analysis": "",
                    "Reflection_Lesson": "",
                    "Updated_At": now_et,
                    "Status": "PENDING"
                },
                {
                    "Date": today_et,
                    "Category": "GOLD (GC=F)",
                    "Pre_Pred_Dir": mkt_p.get("gold_dir", ""),
                    "Pre_Pred_Pct": mkt_p.get("gold_pct", ""),
                    "Pre_Analysis": gold_price_prefix + str(mkt_p.get("gold_analysis", "")).strip(),
                    "Post_Actual_Pct": "",
                    "Post_Analysis": "",
                    "Reflection_Lesson": "",
                    "Updated_At": now_et,
                    "Status": "PENDING"
                }
            ]
        })

    stk_rows = []
    for item in watchlist:
        tk = str(item.get("Ticker") or "").strip().upper()
        if not tk or tk in ("SPY", "QQQ", "GC=F"):
            continue
        q_data = fetch_quote_and_technicals(tk)
        if not q_data.get("ok"):
            continue
        past_l = _collect_past_lessons(stk_logs, ticker=tk, limit=4)
        stk_prefix = f"【開市前基準】${q_data.get('price','-')}｜"
        s_prompt = (
            f"美東日期：{today_et}，標的：{tk}\n"
            f"報價與技術指標：{json.dumps(q_data, ensure_ascii=False)}\n"
            f"該股歷史覆盤教訓：\n{past_l}\n"
            "請輸出純 JSON：{\"dir\":\"升|跌|震盪\",\"pct\":\"如+1.20%\",\"logic\":\"核心推演理由(80字內)\"}"
        )
        s_ai = ask_ai(s_prompt, system_prompt="你是美股個股量化研究員，只輸出純 JSON。", json_mode=True)
        s_p = safe_json_extract(s_ai.get("text", "")) or {}
        if s_p:
            stk_rows.append({
                "Date": today_et,
                "Ticker": tk,
                "Pre_Pred_Dir": s_p.get("dir", ""),
                "Pre_Pred_Pct": s_p.get("pct", ""),
                "Pre_Analysis": stk_prefix + str(s_p.get("logic", "")).strip(),
                "Post_Actual_Pct": "",
                "Post_Analysis": "",
                "Reflection_Lesson": "",
                "Updated_At": now_et,
                "Status": "PENDING"
            })

    if stk_rows:
        q_gas_post({"sheet": "Stock_Logs", "action": "append", "data": stk_rows})

    return {"ok": True, "date": today_et, "market_logged": bool(mkt_p), "stocks_logged": len(stk_rows)}
# === END: quant_engine.py (第 2A 段 - 帶實質指數價格的開市前方向預測引擎) ===


# === START: quant_engine.py (第 2B 段 - 帶實質收市指數價格的收市後自動覆盤閉環引擎) ===
def run_post_market_cycle(q_gas_get, q_gas_post):
    now_et = get_et_time_str()
    mkt_logs = q_gas_get("Market_Logs")
    stk_logs = q_gas_get("Stock_Logs")
    updated_mkt, updated_stk = 0, 0

    for r in mkt_logs:
        st = str(r.get("Status") or "").strip().upper()
        if st not in ("PENDING", "PRE_DONE"):
            continue
        row_num = int(r.get("_row") or 0)
        if not row_num:
            continue
        cat = str(r.get("Category") or "").upper()
        if "GOLD" in cat:
            g_q = fetch_quote_and_technicals("GC=F")
            g_chg = g_q.get("change_pct", 0)
            g_sign = "+" if float(g_chg or 0) >= 0 else ""
            actual_str = f"GC=F ${g_q.get('price','-')} ({g_sign}{g_chg}%)"
        else:
            s_q = fetch_quote_and_technicals("SPY")
            q_q = fetch_quote_and_technicals("QQQ")
            s_chg = s_q.get("change_pct", 0)
            q_chg = q_q.get("change_pct", 0)
            s_sign = "+" if float(s_chg or 0) >= 0 else ""
            q_sign = "+" if float(q_chg or 0) >= 0 else ""
            actual_str = f"SPY ${s_q.get('price','-')} ({s_sign}{s_chg}%) · QQQ ${q_q.get('price','-')} ({q_sign}{q_chg}%)"

        ref_prompt = (
            f"類別：{cat}，開市前預測：{r.get('Pre_Pred_Dir','')} ({r.get('Pre_Pred_Pct','')})\n"
            f"開市前推演：{r.get('Pre_Analysis','')}\n"
            f"實際收市表現：{actual_str}\n"
            "請輸出純 JSON：{\"post_analysis\":\"一句話點評實際走勢\",\"lesson\":\"一句話提煉下次預測修正教訓\"}"
        )
        ref_ai = ask_ai(ref_prompt, system_prompt="你是量化覆盤教練，只輸出純 JSON。", json_mode=True)
        ref_p = safe_json_extract(ref_ai.get("text", "")) or {}
        q_gas_post({
            "sheet": "Market_Logs",
            "action": "update",
            "row": row_num,
            "data": {
                "Post_Actual_Pct": actual_str,
                "Post_Analysis": ref_p.get("post_analysis", "已完成收市核對"),
                "Reflection_Lesson": ref_p.get("lesson", "持續觀察成交量與技術面背離"),
                "Updated_At": now_et,
                "Status": "COMPLETED"
            }
        })
        updated_mkt += 1

    for r in stk_logs:
        st = str(r.get("Status") or "").strip().upper()
        if st not in ("PENDING", "PRE_DONE"):
            continue
        row_num = int(r.get("_row") or 0)
        tk = str(r.get("Ticker") or "").strip().upper()
        if not row_num or not tk:
            continue
        q_data = fetch_quote_and_technicals(tk)
        if not q_data.get("ok"):
            continue
        chg = q_data.get("change_pct", 0)
        sign = "+" if float(chg or 0) >= 0 else ""
        actual_str = f"${q_data.get('price','-')} ({sign}{chg}%)"
        ref_prompt = (
            f"標的：{tk}，開市前預測：{r.get('Pre_Pred_Dir','')} ({r.get('Pre_Pred_Pct','')})\n"
            f"開市前推演：{r.get('Pre_Analysis','')}\n"
            f"實際收市：{actual_str}\n"
            "請輸出純 JSON：{\"post_analysis\":\"一句話點評收市表現\",\"lesson\":\"一句話提煉下次預測修正教訓\"}"
        )
        ref_ai = ask_ai(ref_prompt, system_prompt="你是量化覆盤教練，只輸出純 JSON。", json_mode=True)
        ref_p = safe_json_extract(ref_ai.get("text", "")) or {}
        q_gas_post({
            "sheet": "Stock_Logs",
            "action": "update",
            "row": row_num,
            "data": {
                "Post_Actual_Pct": actual_str,
                "Post_Analysis": ref_p.get("post_analysis", "已完成收市核對"),
                "Reflection_Lesson": ref_p.get("lesson", "注意大市情緒與個股波動率配合"),
                "Updated_At": now_et,
                "Status": "COMPLETED"
            }
        })
        updated_stk += 1

    return {"ok": True, "updated_market": updated_mkt, "updated_stocks": updated_stk}
# === END: quant_engine.py (第 2B 段 - 帶實質收市指數價格的收市後自動覆盤閉環引擎) ===

