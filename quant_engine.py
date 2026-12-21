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

# === START: quant_engine.py (第 2 段 - 開市前方向預測與收市後自動覆盤閉環引擎) ===
from shared_core import ask_ai, safe_json_extract

def _collect_past_lessons(log_rows, ticker=None, limit=5):
    lessons = []
    if not log_rows or len(log_rows) < 2:
        return "暫無歷史覆盤教訓。"
    headers = [str(h).strip() for h in log_rows[0]]
    for row in reversed(log_rows[1:]):
        r = {headers[i]: (row[i] if i < len(row) else "") for i in range(len(headers))}
        if ticker and str(r.get("Ticker") or "").strip().upper() != ticker.upper():
            continue
        lesson = str(r.get("Reflection_Lesson") or "").strip()
        if lesson and str(r.get("Status") or "").upper() == "COMPLETED":
            dt = str(r.get("Date") or "")[:10]
            lessons.append(f"- [{dt}] {lesson}")
            if len(lessons) >= limit:
                break
    return "\n".join(lessons) if lessons else "暫無歷史覆盤教訓。"

def run_pre_market_cycle(quant_gas):
    today_et = get_et_date_str()
    sheets = quant_gas.read_multi_sheets(["Watchlist", "Market_Logs", "Stock_Logs"], use_cache=False)
    mkt_logs = sheets.get("Market_Logs", [])
    stk_logs = sheets.get("Stock_Logs", [])
    watchlist = sheets.get("Watchlist", [])

    spy_q = fetch_quote_and_technicals("SPY")
    qqq_q = fetch_quote_and_technicals("QQQ")
    gold_q = fetch_quote_and_technicals("GC=F")
    mkt_lessons = _collect_past_lessons(mkt_logs, limit=5)

    mkt_prompt = (
        f"美東開市前日期：{today_et}\n"
        f"SPY 報價與技術面：{json.dumps(spy_q, ensure_ascii=False)}\n"
        f"QQQ 報價與技術面：{json.dumps(qqq_q, ensure_ascii=False)}\n"
        f"黃金 GC=F 報價與技術面：{json.dumps(gold_q, ensure_ascii=False)}\n"
        f"過去覆盤教訓：\n{mkt_lessons}\n"
        "請輸出 JSON 預測今日大市與黃金走勢："
        "{\"spy_dir\":\"UP|DOWN|FLAT\",\"spy_pct\":\"如+0.6%\",\"qqq_dir\":\"UP|DOWN|FLAT\",\"qqq_pct\":\"如+0.8%\","
        "\"gold_dir\":\"UP|DOWN|FLAT\",\"gold_pct\":\"如+0.4%\",\"logic\":\"簡潔核心推演邏輯(100字內)\"}"
    )
    mkt_ai = ask_ai(mkt_prompt, system_prompt="你是美股與大宗商品量化分析師，只輸出純 JSON。", json_mode=True)
    mkt_parsed = safe_json_extract(mkt_ai.get("text", "")) or {}

    if mkt_parsed:
        mkt_row = [
            today_et,
            spy_q.get("price", ""),
            mkt_parsed.get("spy_dir", ""),
            mkt_parsed.get("spy_pct", ""),
            "",
            qqq_q.get("price", ""),
            mkt_parsed.get("qqq_dir", ""),
            mkt_parsed.get("qqq_pct", ""),
            "",
            gold_q.get("price", ""),
            mkt_parsed.get("gold_dir", ""),
            mkt_parsed.get("gold_pct", ""),
            "",
            mkt_parsed.get("logic", ""),
            "",
            "PENDING"
        ]
        quant_gas.post_json({"sheet": "Market_Logs", "action": "append", "rows": [mkt_row]})

    stk_rows_to_add = []
    if len(watchlist) >= 2:
        w_headers = [str(h).strip() for h in watchlist[0]]
        for r in watchlist[1:]:
            item = {w_headers[i]: (r[i] if i < len(r) else "") for i in range(len(w_headers))}
            tk = str(item.get("Ticker") or "").strip().upper()
            if not tk or tk in ("SPY", "QQQ", "GC=F"):
                continue
            q_data = fetch_quote_and_technicals(tk)
            if not q_data.get("ok"):
                continue
            past_l = _collect_past_lessons(stk_logs, ticker=tk, limit=4)
            s_prompt = (
                f"美東日期：{today_et}，標的：{tk}\n"
                f"報價與技術指標：{json.dumps(q_data, ensure_ascii=False)}\n"
                f"該股歷史覆盤教訓：\n{past_l}\n"
                "請輸出純 JSON：{\"dir\":\"UP|DOWN|FLAT\",\"pct\":\"如+1.2%\",\"logic\":\"核心推演理由(80字內)\"}"
            )
            s_ai = ask_ai(s_prompt, system_prompt="你是美股個股量化研究員，只輸出純 JSON。", json_mode=True)
            s_p = safe_json_extract(s_ai.get("text", "")) or {}
            if s_p:
                stk_rows_to_add.append([
                    today_et,
                    tk,
                    q_data.get("price", ""),
                    s_p.get("dir", ""),
                    s_p.get("pct", ""),
                    "",
                    "",
                    s_p.get("logic", ""),
                    "",
                    "PENDING"
                ])

    if stk_rows_to_add:
        quant_gas.post_json({"sheet": "Stock_Logs", "action": "append", "rows": stk_rows_to_add})

    return {"ok": True, "date": today_et, "market_logged": bool(mkt_parsed), "stocks_logged": len(stk_rows_to_add)}

def run_post_market_cycle(quant_gas):
    sheets = quant_gas.read_multi_sheets(["Market_Logs", "Stock_Logs"], use_cache=False)
    mkt_logs = sheets.get("Market_Logs", [])
    stk_logs = sheets.get("Stock_Logs", [])
    updated_mkt, updated_stk = 0, 0

    if len(mkt_logs) >= 2:
        for idx, row in enumerate(mkt_logs[1:], start=2):
            cur = list(row)
            while len(cur) < 16:
                cur.append("")
            if str(cur[15]).strip().upper() != "PENDING":
                continue
            spy_q = fetch_quote_and_technicals("SPY")
            qqq_q = fetch_quote_and_technicals("QQQ")
            gold_q = fetch_quote_and_technicals("GC=F")
            cur[4] = f"{spy_q.get('price','')} ({spy_q.get('change_pct','')}%)"
            cur[8] = f"{qqq_q.get('price','')} ({qqq_q.get('change_pct','')}%)"
            cur[12] = f"{gold_q.get('price','')} ({gold_q.get('change_pct','')}%)"

            ref_prompt = (
                f"開市前預測邏輯：{cur[13]}\n"
                f"預測方向：SPY={cur[2]}({cur[3]}), QQQ={cur[6]}({cur[7]}), 黃金={cur[10]}({cur[11]})\n"
                f"實際收市結果：SPY={cur[4]}, QQQ={cur[8]}, 黃金={cur[12]}\n"
                "請用 1-2 句話總結今日預測誤差原因與可復用的修正教訓（Reflection_Lesson）。"
            )
            ref_ai = ask_ai(ref_prompt, system_prompt="你是嚴謹的量化覆盤教練，直接輸出精煉教訓總結。")
            cur[14] = str(ref_ai.get("text") or "已完成收市核對").strip()[:300]
            cur[15] = "COMPLETED"
            quant_gas.post_json({"sheet": "Market_Logs", "action": "update", "row_index": idx, "row": cur[:16]})
            updated_mkt += 1

    if len(stk_logs) >= 2:
        for idx, row in enumerate(stk_logs[1:], start=2):
            cur = list(row)
            while len(cur) < 10:
                cur.append("")
            if str(cur[9]).strip().upper() != "PENDING":
                continue
            tk = str(cur[1]).strip().upper()
            q_data = fetch_quote_and_technicals(tk)
            if not q_data.get("ok"):
                continue
            cur[5] = q_data.get("price", "")
            cur[6] = f"{q_data.get('change_pct', 0)}%"
            ref_prompt = (
                f"標的：{tk}，開市前預測：{cur[3]} ({cur[4]})，邏輯：{cur[7]}\n"
                f"實際收市價：{cur[5]}（漲跌幅 {cur[6]}）\n"
                "請用 1 句話總結偏差原因與下次預測該標的的修正教訓。"
            )
            ref_ai = ask_ai(ref_prompt, system_prompt="你是量化覆盤教練，直接輸出精煉教訓。")
            cur[8] = str(ref_ai.get("text") or "已完成收市核對").strip()[:250]
            cur[9] = "COMPLETED"
            quant_gas.post_json({"sheet": "Stock_Logs", "action": "update", "row_index": idx, "row": cur[:10]})
            updated_stk += 1

    return {"ok": True, "updated_market": updated_mkt, "updated_stocks": updated_stk}
# === END: quant_engine.py (第 2 段 - 開市前方向預測與收市後自動覆盤閉環引擎) ===


